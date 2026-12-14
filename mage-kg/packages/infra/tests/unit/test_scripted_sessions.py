"""The stand-in for a coding agent's sessions (`mage_infra.testing.sessions.ScriptedSessions`): how
it finds, by a prompt's first line, which entry of its script a prompt plays."""

import json
from dataclasses import replace
from pathlib import Path

import pytest
from mage_core.testing.agents import a_request
from mage_infra.agents import image
from mage_infra.agents.record import Record
from mage_infra.agents.sessions import (
    Asked,
    ContextUsageSnapshot,
    ObservedToolCall,
    ToolServer,
    Wanted,
)
from mage_infra.agents.work import Functions, Work, WorkRegistry
from mage_infra.testing.agent_script import Script, StepFailed, ask, end, tool, write
from mage_infra.testing.sessions import TOKEN_VARIABLE, ScriptedSession, ScriptedSessions


def anything(_asked: Asked) -> bool:
    return True


async def opened(sessions: ScriptedSessions, cwd: Path) -> ScriptedSession:
    tools = ToolServer("mage-work", ("mage", "mcp"), {TOKEN_VARIABLE: "unused"})
    return await sessions.open(cwd=cwd, tools=tools, wanted=Wanted(), permit=anything)


async def test_a_review_prompt_plays_the_review_entry_counted_apart_from_the_writers(
    tmp_path: Path,
) -> None:
    script: Script = {
        "piece": [[write("writer.txt", "first"), end()], [write("writer.txt", "second"), end()]],
        "piece#review": [[write("reviewer.txt", "reviewed"), end()]],
    }
    sessions = ScriptedSessions(script, WorkRegistry())
    writer, reviewer = await opened(sessions, tmp_path), await opened(sessions, tmp_path)

    await writer.prompt("Piece of work: piece\n\nDo the work.")
    await reviewer.prompt("Review of the piece of work: piece\n\nReview the work.")
    await writer.prompt("Piece of work: piece\n\nRevise it.")

    assert (tmp_path / "writer.txt").read_text() == "second"
    assert (tmp_path / "reviewer.txt").read_text() == "reviewed"


async def test_a_review_prompt_the_script_has_no_entry_for_fails_as_an_unknown_id(
    tmp_path: Path,
) -> None:
    sessions = ScriptedSessions({"piece": [[end()]]}, WorkRegistry())
    reviewer = await opened(sessions, tmp_path)

    with pytest.raises(StepFailed, match="the script has no prompt 1 for piece#review"):
        await reviewer.prompt("Review of the piece of work: piece\n\nReview the work.")


async def test_scripted_sessions_record_additional_directories_when_supported(
    tmp_path: Path,
) -> None:
    extra = tmp_path / "extra"
    sessions = ScriptedSessions({}, WorkRegistry())
    tools = ToolServer("mage-work", ("mage", "mcp"), {TOKEN_VARIABLE: "unused"})

    with_none = await sessions.open(cwd=tmp_path, tools=tools, wanted=Wanted(), permit=anything)
    with_extra = await sessions.open(
        cwd=tmp_path,
        tools=tools,
        wanted=Wanted(),
        permit=anything,
        additional_directories=(extra,),
    )

    assert with_none.additional_directories == ()
    assert with_extra.additional_directories == (extra,)


async def test_scripted_sessions_drop_additional_directories_when_unsupported(
    tmp_path: Path,
) -> None:
    extra = tmp_path / "extra"
    sessions = ScriptedSessions({}, WorkRegistry(), supports_additional_directories=False)
    tools = ToolServer("mage-work", ("mage", "mcp"), {TOKEN_VARIABLE: "unused"})

    session = await sessions.open(
        cwd=tmp_path,
        tools=tools,
        wanted=Wanted(),
        permit=anything,
        additional_directories=(extra,),
    )

    assert session.additional_directories == ()


class _Observer:
    def __init__(self) -> None:
        self.tool_calls: list[ObservedToolCall] = []
        self.usage_updates: list[ContextUsageSnapshot] = []

    def on_tool_call(self, event: ObservedToolCall) -> None:
        self.tool_calls.append(event)

    def on_usage_update(self, snapshot: ContextUsageSnapshot) -> None:
        self.usage_updates.append(snapshot)


async def test_scripted_sessions_forward_observer_and_emit_events(tmp_path: Path) -> None:
    request = a_request(tmp_path, message_id="piece")
    registry = WorkRegistry()

    async def no_problems(_checkout: Path) -> str:
        return "0 problems"

    work = Work(
        request,
        Functions(no_problems, None, None),
        Record(request.message_id, request.thread_id),
        before=image.take(request.checkout),
        tool_wait_s=45.0,
    )
    token = registry.register(work)
    script: Script = {
        "piece": [
            [
                {
                    "kind": "usage_update",
                    "used": 450,
                    "size": 2000,
                    "cost_amount": 0.02,
                    "cost_currency": "USD",
                },
                tool("check"),
                ask("read", "notes.md", expect="allowed"),
                ask("agent", "internal", expect="allowed"),
                end(),
            ]
        ]
    }
    sessions = ScriptedSessions(script, registry)
    tools = ToolServer("mage-work", ("mage", "mcp"), {TOKEN_VARIABLE: token})
    observer = _Observer()

    session = await sessions.open(
        cwd=request.checkout, tools=tools, wanted=Wanted(), permit=anything, observer=observer
    )
    assert session.observer is observer
    await session.prompt("Piece of work: piece\n\nGo.")

    assert len(observer.usage_updates) == 1
    assert observer.usage_updates[0].used == 450
    assert observer.usage_updates[0].size == 2000
    assert observer.usage_updates[0].cost_amount == 0.02
    assert observer.usage_updates[0].cost_currency == "USD"
    assert [(e.server, e.tool_name, e.status, e.locations) for e in observer.tool_calls] == [
        ("mage", "check", "completed", ()),
        ("agent", "read", "completed", ("notes.md",)),
        ("unknown", "other", "completed", ()),
    ]


async def test_scripted_sessions_reviewer_token_paginates_manifest_and_blocks_writer_tools(
    tmp_path: Path,
) -> None:
    code_files = tuple(f"services/mod_{i:03d}_{'y' * 40}.py" for i in range(100))
    read_files = tuple(f"tests/test_{i:03d}.py" for i in range(5))
    other_files = tuple(f"docs/guide_{i:03d}_{'x' * 40}.md" for i in range(120))
    request = replace(
        a_request(tmp_path, message_id="behavior/Shop/behavior.after.0"),
        kept=frozenset((*code_files, *read_files, *other_files)),
        code_files=code_files,
        read_files=read_files,
        other_kept_files=other_files,
        other_kept_total=len(other_files),
    )
    registry = WorkRegistry()

    async def no_problems(_checkout: Path) -> str:
        return "0 problems"

    work = Work(
        request,
        Functions(no_problems, None, None),
        Record(request.message_id, request.thread_id),
        before=image.take(request.checkout),
        tool_wait_s=45.0,
    )
    await work.submit({"summary": "ok"})
    assert work.state == "accepted"
    reviewer_token = registry.register(work, reviewer=True)

    sessions = ScriptedSessions({}, registry)
    # Writer-only tool is refused for reviewer token
    assert await sessions.call(reviewer_token, "check", {}) == "There is no tool `check`."

    # Reviewer paginates all other_kept entries <= 5_120 UTF-8 B per page without omission/overlap
    collected_other: list[str] = []
    offset = 0
    while True:
        raw_page = await sessions.call(
            reviewer_token, "other_kept", {"offset": offset, "limit": 100}
        )
        assert len(raw_page.encode("utf-8")) <= 5_120
        page = json.loads(raw_page)
        collected_other.extend(page["paths"])
        if page["next_offset"] is None:
            break
        assert page["next_offset"] == offset + len(page["paths"])
        offset = page["next_offset"]
    assert collected_other == list(other_files)

    # Reviewer can paginate code files via list_files
    collected_code: list[str] = []
    offset = 0
    while True:
        raw_page = await sessions.call(
            reviewer_token, "list_files", {"section": "code", "offset": offset, "limit": 100}
        )
        assert len(raw_page.encode("utf-8")) <= 5_120
        page = json.loads(raw_page)
        collected_code.extend(page["paths"])
        if page["next_offset"] is None:
            break
        assert page["next_offset"] == offset + len(page["paths"])
        offset = page["next_offset"]
    assert collected_code == list(request.code_files)


async def test_scripted_sessions_config_options_validate_ready_and_open(tmp_path: Path) -> None:
    from mage_core.agents import AgentUnavailable

    sessions = ScriptedSessions(
        {},
        WorkRegistry(),
        config_options={
            "effort": ("low", "medium", "high"),
            "mode": ("read-only", "workspace-write"),
        },
    )
    tools = ToolServer("mage-work", ("mage", "mcp"), {TOKEN_VARIABLE: "unused"})

    await sessions.ready([Wanted(effort="low"), Wanted(effort="high", mode="read-only")])
    session = await sessions.open(
        cwd=tmp_path, tools=tools, wanted=Wanted(effort="medium"), permit=anything
    )
    assert session.wanted == Wanted(effort="medium")

    with pytest.raises(AgentUnavailable, match="max"):
        await sessions.ready([Wanted(effort="max")])

    with pytest.raises(AgentUnavailable, match="max"):
        await sessions.open(cwd=tmp_path, tools=tools, wanted=Wanted(effort="max"), permit=anything)
