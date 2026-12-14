"""What the tests of `AcpSessions` share: the scripted ACP agent as an agent's record, pieces of
work registered with MAGE's MCP server, and the sessions of an adapter whose agent processes are
all gone, checked by their process ids, when a test ends.

Run as `python -m mage_infra.testing.acp_harness <folder>`, it is an engine: it opens a session
of the scripted agent with the script `the_profile` wrote in the folder, prompts it with
`ENGINE_MESSAGE`, and waits for the prompt, for a test that kills it."""

import asyncio
import json
import os
import signal
import sys
from collections.abc import AsyncGenerator, Awaitable, Callable, Iterable, Mapping, Sequence
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from mage_core.agents import TurnRequest
from pydantic import BaseModel

from mage_infra.agents import image
from mage_infra.agents.acp import AcpSessions
from mage_infra.agents.acp_process import Deadlines
from mage_infra.agents.profiles import AgentProfile
from mage_infra.agents.record import Record
from mage_infra.agents.sessions import (
    AgentUnavailable,
    Asked,
    Session,
    SessionObserver,
    ToolServer,
    Wanted,
)
from mage_infra.agents.work import Functions, Work, WorkRegistry
from mage_infra.mcp.bridge import TOKEN_VARIABLE, URL_VARIABLE, command
from mage_infra.mcp.server import SERVER_NAME, app, listening, work_callers
from mage_infra.mcp.tools import WORK_TOOLS
from mage_infra.testing.agent_script import LOGIN_FILE, Script, Step

DEADLINE_S = 30.0  # a ceiling on every wait: the processes start in a second or two
GONE_S = 5.0  # how long the processes of a test are given to go, once they were ended
POLL_S = 0.01  # how often a wait for processes to go looks again
HOME_VARIABLE = "SCRIPTED_AGENT_HOME"  # not a `MAGE_` name: those never reach an agent
ENGINE_MESSAGE = "behavior/Shop/behavior.after.0"


class Summary(BaseModel):
    summary: str


async def within[T](awaitable: Awaitable[T]) -> T:
    async with asyncio.timeout(DEADLINE_S):
        return await awaitable


def a_prompt(*steps: Step) -> Sequence[Step]:
    return steps


def the_profile(root: Path, script: Script, *flags: str) -> AgentProfile:
    """The scripted agent as an agent's record: it records every request it gets in
    `root/calls.jsonl`."""
    script_file = root / "script.json"
    script_file.write_text(json.dumps(script))
    return AgentProfile(
        name="scripted",
        command=(
            sys.executable,
            "-m",
            "mage_infra.testing.acp_agent",
            str(script_file),
            "--calls",
            str(root / "calls.jsonl"),
            "--home-variable",
            HOME_VARIABLE,
            *flags,
        ),
        model_option="model",
        effort_option="effort",
        mode_option="mode",
        mode="workspace-write",
        dev_home_variable=HOME_VARIABLE,
        dev_auth_method="api-key",
        dev_login_file=LOGIN_FILE,
    )


def calls_of(root: Path, method: str | None = None) -> list[dict[str, Any]]:
    file = root / "calls.jsonl"
    lines = file.read_text().splitlines() if file.exists() else []
    calls = [json.loads(line) for line in lines]
    return [c for c in calls if method is None or c["method"] == method]


def homes_in(folder: Path) -> list[Path]:
    """The dev homes in `folder`, the test's own temporary folder."""
    return sorted(folder.glob("mage-agent-home-*"))


def agents_of(root: Path) -> set[int]:
    """The process ids of the agents started in `root`'s test, each its process group's id."""
    return {c["pid"] for c in calls_of(root, "initialize")}


def pids_of(root: Path) -> set[int]:
    """Every process id the agents of `root`'s test recorded: theirs and their children's."""
    calls = calls_of(root)
    return {c["pid"] for c in calls} | {c["child"] for c in calls if "child" in c}


def is_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def group_left(pgid: int) -> bool:
    """Whether a process of the group `pgid` is left."""
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # a member not yet reaped by its new parent (macOS says so): still one
        return True
    return True


def left_of(pids: Iterable[int]) -> list[int]:
    """The agents of `pids` that are still running, or whose group still has a process."""
    return sorted(pid for pid in pids if is_running(pid) or group_left(pid))


async def left_after(pids: Iterable[int], within_s: float = GONE_S) -> list[int]:
    """The processes of `pids`, and of the groups they lead, still left once they had `within_s`
    to go: looked for again every `POLL_S` until none is left or the deadline has passed."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + within_s
    # an orphan is reaped by init, so nothing here can wait for its exit: poll, with a deadline
    while (left := left_of(pids)) and loop.time() < deadline:  # noqa: ASYNC110 - no event for it
        await asyncio.sleep(POLL_S)
    return left


async def until[T](found: Callable[[], T]) -> T:
    """The first true value of `found`, looked for again every `POLL_S`, within `DEADLINE_S`."""
    async with asyncio.timeout(DEADLINE_S):
        while not (value := found()):  # noqa: ASYNC110 - another process's file has no event
            await asyncio.sleep(POLL_S)
        return value


def end_all(pids: Iterable[int]) -> None:
    """Kills every process left of the agents `pids` and of their groups."""
    for pid in pids:
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(pid, signal.SIGKILL)
        with suppress(ProcessLookupError, PermissionError):
            os.kill(pid, signal.SIGKILL)


@asynccontextmanager
async def sessions_of(
    root: Path,
    profile: AgentProfile,
    *,
    dev_home: bool = False,
    deadlines: Deadlines = Deadlines(),  # noqa: B008 - frozen, so one default is safe
    env: Mapping[str, str] | None = None,
) -> AsyncGenerator[AcpSessions]:
    """The adapter, its agent started with `env` (by default the `PATH` alone), closed at the
    end: by then no process an agent of the test recorded, and no process of their groups, is
    left; whatever is left is killed, whether the test passed or not."""
    sessions = AcpSessions(
        profile,
        env={"PATH": os.environ["PATH"]} if env is None else env,
        dev_home=dev_home,
        deadlines=deadlines,
    )
    try:
        yield sessions
    finally:
        try:
            await within(sessions.close())
        finally:
            left = await left_after(pids_of(root))
            end_all(left)
        assert not left, f"agent processes left after close: {left}"


@dataclass(frozen=True)
class Piece:
    request: TurnRequest
    token: str

    @property
    def message_id(self) -> str:
        return self.request.message_id

    @property
    def checkout(self) -> Path:
        return self.request.checkout


def a_request(folder: Path, message_id: str) -> TurnRequest:
    """A piece of work whose folders all sit under `folder` (its checkout is made)."""
    checkout = folder / "checkout"
    checkout.mkdir(parents=True)
    return TurnRequest(
        thread_id="run_1/part",
        message_id=message_id,
        message="go",
        instructions="instructions",
        review_rules="rubric",
        result_type=Summary,
        checkout=checkout,
        writable=("**",),
        repository=folder / "repository",
        kept=frozenset(),
        graph_file=folder / "graph.json",
        notes_dir=folder / "notes",
        notes_file="notes.md",
        notes_read=(),
        run_dir=folder / "run",
    )


def piece(
    root: Path,
    registry: WorkRegistry,
    message_id: str,
    checks: Callable[[Path], Awaitable[str]] | None = None,
    *,
    repository: Path | None = None,
    kept: frozenset[str] = frozenset(),
) -> Piece:
    """A piece of work registered in `registry`, in a checkout of its own under `root`, over
    `repository` (one of its own, empty, by default) with the files `kept`."""
    request = replace(a_request(root / message_id.replace("/", "-"), message_id), kept=kept)
    if repository is not None:
        request = replace(request, repository=repository)

    async def no_problems(_checkout: Path) -> str:
        return "0 problems"

    work = Work(
        request,
        Functions(checks or no_problems, None, None),
        Record(request.message_id, request.thread_id),
        before=image.take(request.checkout),
        tool_wait_s=45.0,
    )
    return Piece(request, registry.register(work))


def tools_for(url: str) -> Callable[[str], ToolServer]:
    """MAGE's MCP server at `url` for the session of a token, as ACP gives it to the agent: the
    bridge as a stdio command, with the two variables in its environment (a runner's `tools`)."""

    def tools(token: str) -> ToolServer:
        return ToolServer(
            name=SERVER_NAME,
            command=command(),
            env={"PATH": os.environ["PATH"], URL_VARIABLE: url, TOKEN_VARIABLE: token},
        )

    return tools


def tools_of(url: str, given: Piece) -> ToolServer:
    """MAGE's MCP server for the piece's session (`tools_for`)."""
    return tools_for(url)(given.token)


@asynccontextmanager
async def served(registry: WorkRegistry) -> AsyncGenerator[str]:
    async with listening(app(WORK_TOOLS, work_callers(registry))) as url:
        yield url


def refuse(_asked: Asked) -> bool:
    return False


async def opened(
    sessions: AcpSessions,
    url: str,
    given: Piece,
    wanted: Wanted | None = None,
    permit: Callable[[Asked], bool] = refuse,
    additional_directories: Sequence[Path] = (),
    observer: SessionObserver | None = None,
) -> Session:
    return await within(
        sessions.open(
            cwd=given.checkout,
            tools=tools_of(url, given),
            wanted=wanted or Wanted(),
            permit=permit,
            additional_directories=additional_directories,
            observer=observer,
        )
    )


def text_of(given: Piece) -> str:
    return f"Do the work.\nPiece of work: {given.message_id}\n"


async def unavailable(awaitable: Awaitable[Any]) -> str:
    """The reason of the `AgentUnavailable` the call raises."""
    try:
        await within(awaitable)
    except AgentUnavailable as raised:
        return raised.reason
    raise AssertionError("AgentUnavailable was not raised")


async def _engine(root: Path) -> None:
    registry = WorkRegistry()
    given = piece(root, registry, ENGINE_MESSAGE)
    script: Script = json.loads((root / "script.json").read_text())
    async with served(registry) as url:
        sessions = AcpSessions(the_profile(root, script), env={"PATH": os.environ["PATH"]})
        session = await opened(sessions, url, given)
        await session.prompt(text_of(given))


if __name__ == "__main__":
    asyncio.run(_engine(Path(sys.argv[1])))
