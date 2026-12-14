"""The client's side of ACP for MAGE's sessions: what the agent asks of MAGE.

A permission request names its tool call by id only (Codex's leaves its title and raw input
null), so each session keeps its tool calls by id, as its updates gave them: the start, and each
later update of the same id, which replaces what it carries (ACP's rule); a second start of the
same id is such an update. A request is decided on
what was kept, never on the request's own fields, and a request for a call whose start the session
never saw is asked with no kind, which `permissions.permit` refuses. It is answered with the
option the agent offers for once only: allow once, or reject once; never "always".

Whether a call is an MCP call is decided by its start alone: its raw input has exactly the shape
of one (`mcp_call`), and an update may keep that shape, server and tool, or end it, never give it.
So a call whose start carries no raw input and gets one only in an update is never an MCP call:
it is decided by its kind. That fails closed; an agent that announces its MCP calls so needs a
rule of its own when it gets a profile."""

import inspect
import logging
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, cast

from acp import RequestError
from acp.interfaces import Client
from acp.schema import (
    AllowedOutcome,
    DeniedOutcome,
    PermissionOption,
    RequestPermissionResponse,
    ToolCallLocation,
    ToolCallProgress,
    ToolCallStart,
    ToolCallUpdate,
    UsageUpdateBase,
)

from mage_infra.agents.sessions import (
    Asked,
    ContextUsageSnapshot,
    ObservedToolCall,
    SessionObserver,
    ToolCallServer,
)

__all__ = ["AcpClient", "Permit", "SessionCalls", "mcp_call"]

logger = logging.getLogger(__name__)

Permit = Callable[[Asked], bool]
ANSWERED = frozenset({"request_permission", "session_update"})  # what `AcpClient` answers itself
MCP_KEYS = frozenset({"server", "tool", "arguments"})  # an MCP call's raw input has no other key
TERMINAL_STATUSES = frozenset({"completed", "failed"})
NATIVE_KINDS = frozenset(
    {
        "read",
        "edit",
        "delete",
        "move",
        "search",
        "execute",
        "think",
        "fetch",
        "switch_mode",
    }
)


def _unanswered() -> Mapping[str, tuple[str, str]]:
    """Each method of ACP's client `AcpClient` does not have: its attribute, and its method and
    kind (`request` or `notification`) on the wire."""
    found: dict[str, tuple[str, str]] = {}
    for attribute, member in inspect.getmembers(Client):
        route = getattr(member, "__route__", None)
        if route is not None and attribute not in ANSWERED:
            found[attribute] = (str(route.method), str(route.kind))
    return found


UNANSWERED = _unanswered()


def mcp_call(raw_input: object) -> tuple[str, str] | None:
    """The server and the tool of an MCP tool call, from a raw input of exactly its shape: a
    mapping whose keys are a string `server`, a string `tool` and, when given, `arguments`, and
    nothing else (Codex's adapter sends `{"server", "tool", "arguments"}`); None for any other raw
    input, since a server and a tool beside other keys may be any call. A title is never read: an
    agent titles a shell call with its command, which may look like anything."""
    if not isinstance(raw_input, Mapping):
        return None
    given = cast(Mapping[str, object], raw_input)
    if not {"server", "tool"} <= given.keys() <= MCP_KEYS:
        return None
    server, tool = given["server"], given["tool"]
    if isinstance(server, str) and isinstance(tool, str):
        return server, tool
    return None


@dataclass(frozen=True)
class _Kept:
    kind: str
    locations: tuple[str, ...]
    mcp: tuple[str, str] | None  # the server and tool of an MCP call, from its start (`keep`)
    name: str | None
    status: str
    started_at: float
    started_mono: float


def _locations(given: Sequence[ToolCallLocation] | None) -> tuple[str, ...] | None:
    return None if given is None else tuple(location.path for location in given)


def _updated(kept: _Kept, update: ToolCallStart | ToolCallProgress) -> _Kept:
    """`kept` with what `update` carries in place of what it had (ACP's rule); a raw input other
    than an MCP call's with the same server and tool ends its being one."""
    locations = _locations(update.locations)
    changed = update.raw_input is not None and mcp_call(update.raw_input) != kept.mcp
    return replace(
        kept,
        kind=update.kind or kept.kind,
        locations=kept.locations if locations is None else locations,
        mcp=None if changed else kept.mcp,
        name=kept.name if update.name is None else update.name,
        status=update.status or kept.status,
    )


def _classify(kept: _Kept, tools_name: str | None) -> tuple[ToolCallServer, str]:
    """Server identity and safe tool name for an observed ACP tool call."""
    if kept.mcp is not None:
        server, tool = kept.mcp
        if tools_name is not None and server == tools_name:
            return "mage", tool
        return "unknown", f"{server}:{tool}"
    if kept.kind in NATIVE_KINDS:
        return "agent", kept.name or kept.kind
    return "unknown", kept.name or "other"


def _path(location: str) -> Path:
    """The location resolved when it is absolute; as given otherwise, or when it cannot be
    resolved (`permit` refuses both)."""
    path = Path(location)
    if not path.is_absolute():
        return path
    try:
        return path.resolve()
    except OSError, RuntimeError, ValueError:
        return path


def _answer(options: Sequence[PermissionOption], allowed: bool) -> RequestPermissionResponse:
    """The agent's allow-once option, or its reject-once option; the request cancelled when it
    offers none for once."""
    wanted = "allow_once" if allowed else "reject_once"
    chosen = next((o for o in options if o.kind == wanted), None)
    if chosen is None:
        return RequestPermissionResponse(outcome=DeniedOutcome(outcome="cancelled"))
    return RequestPermissionResponse(
        outcome=AllowedOutcome(outcome="selected", option_id=chosen.option_id)
    )


class SessionCalls:
    """One session's tool calls, kept by id, and its answers to the agent's permission requests,
    decided by `permit`."""

    def __init__(
        self,
        permit: Permit,
        *,
        session_id: str = "",
        tools_name: str | None = None,
        observer: SessionObserver | None = None,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], float] = time.time,
    ) -> None:
        self.permit = permit
        self.started = 0  # tool calls announced
        self._session_id = session_id
        self._tools_name = tools_name
        self._observer = observer
        self._clock = clock
        self._now = now
        self._kept: dict[str, _Kept] = {}
        self._emitted: set[tuple[str, str]] = set()

    def keep(self, update: object) -> None:
        """Keeps what a session update says of a tool call or context usage; any other update is
        not kept. A call is an MCP call when its start's raw input has the shape of one
        (`mcp_call`), for as long as every raw input an update gives it has that shape with the
        same server and tool. A second start of a kept id is an update of it, not a new call."""
        if isinstance(update, UsageUpdateBase):
            cost = update.cost
            self._observe_usage_update(
                ContextUsageSnapshot(
                    used=update.used,
                    size=update.size,
                    cost_amount=None if cost is None else cost.amount,
                    cost_currency=None if cost is None else cost.currency,
                    timestamp=self._now(),
                )
            )
            return
        if not isinstance(update, ToolCallStart | ToolCallProgress):
            return
        call_id = update.tool_call_id
        kept = self._kept.get(call_id)
        if kept is not None:
            current = _updated(kept, update)
            self._kept[call_id] = current
        elif isinstance(update, ToolCallStart):
            self.started += 1
            current = _Kept(
                kind=update.kind or "other",
                locations=_locations(update.locations) or (),
                mcp=mcp_call(update.raw_input),
                name=update.name,
                status=update.status or "pending",
                started_at=self._now(),
                started_mono=self._clock(),
            )
            self._kept[call_id] = current
        else:
            return

        dedup_key = (self._session_id, call_id)
        if current.status in TERMINAL_STATUSES and dedup_key not in self._emitted:
            self._emitted.add(dedup_key)
            server, tool_name = _classify(current, self._tools_name)
            total_ms = max(0.0, (self._clock() - current.started_mono) * 1000.0)
            self._observe_tool_call(
                ObservedToolCall(
                    call_id=call_id,
                    server=server,
                    tool_name=tool_name,
                    status=current.status,
                    started_at=current.started_at,
                    total_ms=total_ms,
                    locations=current.locations,
                )
            )

    def _observe_tool_call(self, event: ObservedToolCall) -> None:
        if self._observer is None:
            return
        try:
            self._observer.on_tool_call(event)
        except Exception:
            logger.exception("observing a tool call failed")

    def _observe_usage_update(self, snapshot: ContextUsageSnapshot) -> None:
        if self._observer is None:
            return
        try:
            self._observer.on_usage_update(snapshot)
        except Exception:
            logger.exception("observing a usage update failed")

    def answer(
        self, call_id: str, options: Sequence[PermissionOption]
    ) -> RequestPermissionResponse:
        try:
            allowed = self.permit(self._asked(call_id))
        except Exception:
            logger.exception("deciding a permission request failed: it is refused")
            allowed = False
        return _answer(options, allowed)

    def _asked(self, call_id: str) -> Asked:
        kept = self._kept.get(call_id)
        if kept is None:
            return Asked(kind=None, paths=(), server=None, tool=None)
        return Asked(
            kind=kept.kind,
            paths=tuple(_path(location) for location in kept.locations),
            server=None if kept.mcp is None else kept.mcp[0],
            tool=None if kept.mcp is None else kept.mcp[1],
        )


class AcpClient:
    """The client's side of a process's one connection: each session's updates and permission
    requests go to its `SessionCalls`, by the session's id. A method of ACP's client it does not
    have is answered "method not found", and logged once."""

    def __init__(self, agent: str, logged: set[str]) -> None:
        self.sessions: dict[str, SessionCalls] = {}
        self._agent = agent
        self._logged = logged
        for attribute, (method, kind) in UNANSWERED.items():
            setattr(self, attribute, self._unanswered(method, kind))

    def _unanswered(self, method: str, kind: str) -> Callable[..., Awaitable[None]]:
        async def answer(*_args: Any, **_kwargs: Any) -> None:
            if method not in self._logged:
                self._logged.add(method)
                logger.info(
                    "the agent %s called %s, which MAGE does not offer: answered method not found",
                    self._agent,
                    method,
                )
            if kind == "request":
                raise RequestError.method_not_found(method)

        return answer

    async def session_update(self, session_id: str, update: Any, **kwargs: Any) -> None:
        calls = self.sessions.get(session_id)
        if calls is not None:
            calls.keep(update)

    async def request_permission(
        self,
        session_id: str,
        tool_call: ToolCallUpdate,
        options: list[PermissionOption],
        **kwargs: Any,
    ) -> RequestPermissionResponse:
        calls = self.sessions.get(session_id)
        if calls is None:
            return _answer(options, allowed=False)
        return calls.answer(tool_call.tool_call_id, options)
