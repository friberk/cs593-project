import asyncio
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from mage_infra.testing import agent_script as s


class Calls:
    def __init__(self, answer: str = "accepted") -> None:
        self.answer = answer
        self.tools: list[tuple[str, Mapping[str, Any]]] = []
        self.asked: list[Mapping[str, Any]] = []
        self.allow = False

    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> str:
        self.tools.append((name, arguments))
        return self.answer

    async def ask_permission(self, step: Mapping[str, Any]) -> bool:
        self.asked.append(step)
        return self.allow


async def run(steps: Sequence[s.Step], cwd: Path, calls: Calls) -> str:
    return await s.play(
        steps, cwd=cwd, call_tool=calls.call_tool, ask_permission=calls.ask_permission
    )


async def test_edit_changes_the_file_under_cwd(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("one two")
    await run([s.edit("a.txt", "two", "three")], tmp_path, Calls())
    assert (tmp_path / "a.txt").read_text() == "one three"


async def test_edit_of_a_text_not_in_the_file_names_the_step(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("one")
    with pytest.raises(s.StepFailed, match=r"step 1 \(edit\)"):
        await run([s.write("b", ""), s.edit("a.txt", "zzz", "y")], tmp_path, Calls())


async def test_write_creates_the_file(tmp_path: Path) -> None:
    await run([s.write("d/b.txt", "hi")], tmp_path, Calls())
    assert (tmp_path / "d" / "b.txt").read_text() == "hi"


async def test_read_reads_a_relative_and_an_absolute_path(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("x")
    await run([s.read("a.txt"), s.read(str(tmp_path / "a.txt"))], tmp_path, Calls())


async def test_read_of_a_missing_file_names_the_step(tmp_path: Path) -> None:
    with pytest.raises(s.StepFailed, match=r"step 0 \(read\)"):
        await run([s.read("nope")], tmp_path, Calls())


async def test_tool_passes_its_name_and_arguments(tmp_path: Path) -> None:
    calls = Calls()
    await run([s.tool("list_files", folder="src")], tmp_path, calls)
    assert calls.tools == [("list_files", {"folder": "src"})]


async def test_tool_holds_its_answer_to_expect(tmp_path: Path) -> None:
    calls = Calls("a problem")
    with pytest.raises(s.StepFailed, match=r"step 0 \(tool\)"):
        await run([s.tool("x", expect="accepted")], tmp_path, calls)


async def test_submit_expects_accepted_by_default(tmp_path: Path) -> None:
    calls = Calls("refused: a problem")
    with pytest.raises(s.StepFailed, match=r"step 0 \(tool\)"):
        await run([s.submit({"k": 1})], tmp_path, calls)
    assert calls.tools == [("submit", {"result": {"k": 1}})]


async def test_submit_may_expect_a_refusal(tmp_path: Path) -> None:
    await run([s.submit({}, expect="problem")], tmp_path, Calls("a problem"))


async def test_ask_holds_the_answer_to_expect(tmp_path: Path) -> None:
    calls = Calls()
    await run([s.ask("shell", "ls", expect="refused")], tmp_path, calls)
    assert calls.asked[0]["target"] == "ls"
    with pytest.raises(s.StepFailed, match=r"step 0 \(ask\)"):
        await run([s.ask("shell", "ls", expect="allowed")], tmp_path, calls)
    calls.allow = True
    await run([s.ask("read", "a", expect="allowed")], tmp_path, calls)


async def test_end_gives_the_stop_reason_and_nothing_after_it_plays(
    tmp_path: Path,
) -> None:
    calls = Calls()
    stop = await run([s.end("max_tokens"), s.tool("x")], tmp_path, calls)
    assert stop == "max_tokens"
    assert calls.tools == []


async def test_steps_that_run_out_end_the_prompt(tmp_path: Path) -> None:
    assert await run([], tmp_path, Calls()) == "end_turn"


async def test_hang_waits_until_cancelled(tmp_path: Path) -> None:
    task = asyncio.create_task(run([s.hang()], tmp_path, Calls()))
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert not task.done()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_a_hold_writes_its_marker_and_waits_until_cancelled(tmp_path: Path) -> None:
    marker = tmp_path / "held"
    calls = Calls()
    task = asyncio.create_task(run([s.hold(str(marker)), s.tool("x")], tmp_path, calls))
    async with asyncio.timeout(5):
        while not marker.exists():  # noqa: ASYNC110 - the step's own file, written once
            await asyncio.sleep(0.01)
    assert not task.done()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert calls.tools == []


async def test_a_hold_whose_marker_is_there_goes_on_at_once(tmp_path: Path) -> None:
    """A hold holds once over every process that plays it: the agent of the next engine
    carries on."""
    marker = tmp_path / "held"
    marker.write_text("")
    calls = Calls()

    assert await run([s.hold(str(marker)), s.tool("x")], tmp_path, calls) == "end_turn"
    assert calls.tools == [("x", {})]


async def test_fail_raises_the_prompts_error(tmp_path: Path) -> None:
    with pytest.raises(s.PromptFailed, match="rate limit hit"):
        await run([s.fail("rate limit hit")], tmp_path, Calls())


async def test_fail_may_carry_data_for_the_error(tmp_path: Path) -> None:
    with pytest.raises(s.PromptFailed, match="too many") as info:
        await run([s.fail("too many", data={"status": 429})], tmp_path, Calls())
    assert info.value.data == {"status": 429}


async def test_deaf_raises_what_stops_the_agents_reading(tmp_path: Path) -> None:
    calls = Calls()
    with pytest.raises(s.Deaf):
        await run([s.deaf(), s.tool("x")], tmp_path, calls)
    assert calls.tools == []


async def test_die_raises_what_becomes_an_exit(tmp_path: Path) -> None:
    with pytest.raises(s.Died) as info:
        await run([s.die(3)], tmp_path, Calls())
    assert info.value.code == 3


async def test_an_unknown_step_kind_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(s.StepFailed, match=r"step 0 \(bogus\)"):
        await run([{"kind": "bogus"}], tmp_path, Calls())


def test_every_step_is_plain_json() -> None:
    steps = [
        s.edit("a", "b", "c"),
        s.write("a", "b"),
        s.read("a"),
        s.tool("t", x=1),
        s.submit({"a": 1}),
        s.ask("web", "u", expect="refused"),
        s.ask("tool", "mage-work/submit", expect="allowed"),
        s.ask("read", "a", expect="refused", announced=False),
        s.end(),
        s.hang(),
        s.hold("/a/marker"),
        s.die(2),
        s.fail("m"),
        s.fail("m", data={"status": 429}),
        s.deaf(),
    ]
    assert json.loads(json.dumps(steps)) == steps


def test_sessions_imports_nothing_of_acp_or_mcp() -> None:
    import mage_infra.agents.sessions as sessions

    text = Path(sessions.__file__).read_text()
    assert "import acp" not in text
    assert "from acp" not in text
    assert "import mcp" not in text
    assert "from mcp" not in text
