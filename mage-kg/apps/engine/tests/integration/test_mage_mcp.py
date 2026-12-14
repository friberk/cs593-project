"""`mage mcp`, the stdio bridge of the user's own agent, on a temp data folder, driven by the MCP
SDK's own client: with no engine it starts one (a real `mage daemon`, detached), which outlives
the bridge; a second bridge finds the same engine; a listing starts none; two bridges at once end
with one engine; with a work token it never starts one. Every engine a test started is ended by
the test."""

import asyncio
import os
import signal
import subprocess
import sys
from collections.abc import AsyncGenerator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path

import mcp_types as types
import pytest
from mage_engine.runtime.discovery import Discovery, engine_is_alive, read_discovery
from mage_engine.testing.daemon import wait_for
from mage_infra.agents.work import OVER
from mage_infra.mcp.bridge import TOKEN_VARIABLE
from mage_infra.mcp.names import MODEL_TOOL_NAMES
from mcp import Client
from mcp.client.stdio import StdioServerParameters

NO_REPOSITORIES = "MAGE has no repositories yet."
STOP_S = 10.0


def daemons(data_dir: Path) -> list[int]:
    """The pids of the `mage daemon` processes on `data_dir`, as `ps` lists them."""
    listed = subprocess.run(
        ["ps", "-Ao", "pid=,command="], capture_output=True, text=True, check=True
    ).stdout
    found: list[int] = []
    for line in listed.splitlines():
        pid, _, command = line.strip().partition(" ")
        if "mage_engine daemon" in command and str(data_dir) in command:
            found.append(int(pid))
    return found


def _end(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        wait_for(lambda: pid not in daemons_of_any(), f"engine {pid} to stop", STOP_S)
    except AssertionError:
        os.kill(pid, signal.SIGKILL)


def daemons_of_any() -> set[int]:
    listed = subprocess.run(
        ["ps", "-Ao", "pid=,command="], capture_output=True, text=True, check=True
    ).stdout
    return {int(line.split()[0]) for line in listed.splitlines() if "mage_engine daemon" in line}


@pytest.fixture
def data_dir(tmp_path: Path) -> Iterator[Path]:
    """A data folder no engine runs on; every engine on it is ended at teardown."""
    folder = tmp_path / "data"
    try:
        yield folder
    finally:
        for pid in daemons(folder):
            _end(pid)


def _environment(**extra: str) -> dict[str, str]:
    """The test's environment without any ambient MAGE_*: the engine makes its own token."""
    env = {name: value for name, value in os.environ.items() if not name.startswith("MAGE_")}
    return {**env, **extra}


@asynccontextmanager
async def mage_mcp(data_dir: Path, **env: str) -> AsyncGenerator[Client]:
    bridge = StdioServerParameters(
        command=sys.executable,
        args=["-m", "mage_engine", "mcp", "--data-dir", str(data_dir)],
        env=_environment(**env),
    )
    async with Client(bridge) as client:
        yield client


def text_of(result: types.CallToolResult) -> str:
    (content,) = result.content
    assert isinstance(content, types.TextContent)
    return content.text


def running(data_dir: Path) -> Discovery:
    discovery = read_discovery(data_dir / "engine.json")
    assert discovery is not None
    assert engine_is_alive(discovery)
    return discovery


async def test_with_no_engine_a_call_starts_one_that_a_second_bridge_finds(
    data_dir: Path,
) -> None:
    async with mage_mcp(data_dir) as client:
        first = await client.call_tool("repositories", {})
    started = running(data_dir)  # it outlives the bridge that started it

    async with mage_mcp(data_dir) as client:
        second = await client.call_tool("repositories", {})

    assert text_of(first) == text_of(second) == NO_REPOSITORIES
    assert running(data_dir).pid == started.pid
    assert daemons(data_dir) == [started.pid]


async def test_listing_the_tools_starts_no_engine_and_looks_for_none(data_dir: Path) -> None:
    async with mage_mcp(data_dir) as client:
        listed = [tool.name for tool in (await client.list_tools()).tools]

    assert tuple(listed) == MODEL_TOOL_NAMES
    assert daemons(data_dir) == []
    assert not (data_dir / "engine.json").exists()


async def test_the_server_announces_itself_to_the_users_agent_as_mage(data_dir: Path) -> None:
    async with mage_mcp(data_dir) as client:
        assert client.server_info is not None
        assert client.server_info.name == "mage"


async def test_two_bridges_at_once_end_with_one_engine_that_both_find(data_dir: Path) -> None:
    async with mage_mcp(data_dir) as one, mage_mcp(data_dir) as other:
        answers = await asyncio.gather(
            one.call_tool("repositories", {}), other.call_tool("repositories", {})
        )

    assert [text_of(answer) for answer in answers] == [NO_REPOSITORIES, NO_REPOSITORIES]
    engine = running(data_dir)
    wait_for(lambda: daemons(data_dir) == [engine.pid], "the one engine to be left")


async def test_with_a_work_token_and_no_engine_the_work_is_over_and_nothing_starts(
    data_dir: Path,
) -> None:
    async with mage_mcp(data_dir, **{TOKEN_VARIABLE: "an-old-token"}) as client:
        answer = await client.call_tool("submit", {"result": {}})

    assert text_of(answer) == OVER
    assert daemons(data_dir) == []
    assert not (data_dir / "engine.json").exists()
