"""Host payload parsing and serialization for Claude Code (`claude`) and Antigravity (`agy`)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, cast

HookEvent = Literal["session-start", "pre-read", "pre-edit", "post-tool", "stop"]
HookHost = Literal["claude", "agy"]
HookDecision = Literal["allow", "deny", "ask", "continue"]


@dataclass(frozen=True)
class HookInput:
    """Normalized stdin payload received from a host hook invocation."""

    host: HookHost
    event: HookEvent
    conversation_id: str
    cwd: Path
    source: str | None = None
    tool_name: str = ""
    tool_input: Mapping[str, object] = field(default_factory=dict[str, object])
    tool_response: object = None
    tool_error: str | None = None
    stop_active: bool = False
    malformed: bool = False


@dataclass(frozen=True)
class HookOutcome:
    """Normalized decision returned by the hook runtime."""

    decision: HookDecision = "allow"
    context: str | None = None
    reason: str | None = None


def parse_hook_input(event: HookEvent, host: HookHost, raw_stdin: str) -> HookInput:
    """Parse raw JSON from stdin into a normalized `HookInput`, marking malformed JSON safely."""
    stripped = raw_stdin.strip()
    if not stripped:
        cwd = Path.cwd()
        return HookInput(host=host, event=event, conversation_id=str(cwd), cwd=cwd)
    try:
        loaded: object = json.loads(stripped)
    except json.JSONDecodeError:
        cwd = Path.cwd()
        return HookInput(
            host=host,
            event=event,
            conversation_id=str(cwd),
            cwd=cwd,
            malformed=True,
        )
    if not isinstance(loaded, dict):
        cwd = Path.cwd()
        return HookInput(
            host=host,
            event=event,
            conversation_id=str(cwd),
            cwd=cwd,
            malformed=True,
        )

    data = cast("dict[str, object]", loaded)
    cwd = _extract_cwd(host, data)
    conversation_id = _extract_conversation_id(host, data, fallback=str(cwd))
    source_raw = data.get("source")
    source = source_raw if isinstance(source_raw, str) and source_raw else None
    tool_name, tool_input = _extract_tool_call(data)
    tool_response = _extract_tool_response(data)
    tool_error = _extract_tool_error(data)
    stop_active = bool(data.get("stop_hook_active") or data.get("continuationActive"))
    return HookInput(
        host=host,
        event=event,
        conversation_id=conversation_id,
        cwd=cwd,
        source=source,
        tool_name=tool_name,
        tool_input=tool_input,
        tool_response=tool_response,
        tool_error=tool_error,
        stop_active=stop_active,
    )


def serialize_hook_outcome(
    event: HookEvent, host: HookHost, outcome: HookOutcome
) -> dict[str, object]:
    """Translate a normalized `HookOutcome` into the host's exact JSON stdout contract."""
    if event == "session-start":
        return _serialize_session_start(host, outcome)
    if event in ("pre-read", "pre-edit"):
        return _serialize_pre_tool_use(host, outcome)
    if event == "post-tool":
        return _serialize_post_tool_use(host, outcome)
    return _serialize_stop(host, outcome)


def _serialize_session_start(host: HookHost, outcome: HookOutcome) -> dict[str, object]:
    if not outcome.context:
        return {}
    if host == "claude":
        return {
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": outcome.context,
            }
        }
    return {"injectSteps": [{"systemMessage": {"systemMessage": outcome.context}}]}


def _serialize_pre_tool_use(host: HookHost, outcome: HookOutcome) -> dict[str, object]:
    if outcome.decision == "deny":
        reason = outcome.reason or ""
        if host == "claude":
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            }
        return {"decision": "deny", "reason": reason}

    if outcome.decision == "ask":
        reason = outcome.reason or ""
        if host == "claude":
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "ask",
                    "permissionDecisionReason": reason,
                }
            }
        return {"decision": "force_ask", "reason": reason}

    if host == "claude" and outcome.context:
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "additionalContext": outcome.context,
            }
        }

    return {}


def _serialize_post_tool_use(host: HookHost, outcome: HookOutcome) -> dict[str, object]:
    if host == "claude" and outcome.context:
        return {
            "hookSpecificOutput": {
                "hookEventName": "PostToolUse",
                "additionalContext": outcome.context,
            }
        }
    return {}


def _serialize_stop(host: HookHost, outcome: HookOutcome) -> dict[str, object]:
    if outcome.decision == "continue":
        reason = outcome.reason or ""
        if host == "claude":
            return {"decision": "block", "reason": reason}
        return {"decision": "continue", "reason": reason}
    return {}


def _extract_cwd(host: HookHost, data: Mapping[str, object]) -> Path:
    raw_cwd = data.get("cwd")
    if isinstance(raw_cwd, str) and raw_cwd.strip():
        return Path(raw_cwd)
    if host == "agy":
        workspaces = data.get("workspacePaths")
        if isinstance(workspaces, list):
            for entry in cast("list[object]", workspaces):
                if isinstance(entry, str) and entry.strip():
                    return Path(entry)
    return Path.cwd()


def _extract_conversation_id(host: HookHost, data: Mapping[str, object], *, fallback: str) -> str:
    keys = (
        ("session_id", "conversation_id", "conversationId")
        if host == "claude"
        else ("conversationId", "conversation_id", "session_id")
    )
    for key in keys:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return fallback


def _extract_tool_call(data: Mapping[str, object]) -> tuple[str, dict[str, object]]:
    tool_call = data.get("toolCall")
    if isinstance(tool_call, dict):
        tc = cast("dict[str, object]", tool_call)
        name_raw = tc.get("name")
        args_raw = tc.get("args")
        name = name_raw if isinstance(name_raw, str) else ""
        args = dict(cast("Mapping[str, object]", args_raw)) if isinstance(args_raw, dict) else {}
        return name, args

    name_raw = data.get("tool_name") or data.get("toolName")
    input_raw = data.get("tool_input") or data.get("toolInput")
    name = name_raw if isinstance(name_raw, str) else ""
    tool_input = (
        dict(cast("Mapping[str, object]", input_raw)) if isinstance(input_raw, dict) else {}
    )
    return name, tool_input


def _extract_tool_response(data: Mapping[str, object]) -> object:
    for key in ("tool_response", "toolResponse", "toolResult", "result"):
        if key in data and data[key] is not None:
            return data[key]
    tool_call = data.get("toolCall")
    if isinstance(tool_call, dict):
        tc = cast("dict[str, object]", tool_call)
        for key in ("result", "response", "tool_response"):
            if key in tc and tc[key] is not None:
                return tc[key]
    return None


def _extract_tool_error(data: Mapping[str, object]) -> str | None:
    err = data.get("error")
    if isinstance(err, str) and err.strip():
        return err.strip()
    response = data.get("tool_response")
    if isinstance(response, dict):
        resp_map = cast("dict[str, object]", response)
        if resp_map.get("isError") is True:
            return "tool error"
    return None
