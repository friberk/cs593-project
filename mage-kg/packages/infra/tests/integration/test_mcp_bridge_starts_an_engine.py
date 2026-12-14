"""The stdio bridge of the user's own agent finds the engine again at each call, starts one when a
call finds none, and waits for it with a deadline; a listing never starts one (it is the bridge's
own, given in), and with none come, each tool answers how to start one. Driven over stdio by the
MCP SDK's own client: a harness process serves the bridge with a stand-in for where the engine is
(a file) and for how one starts (a file that appears)."""

import os
import sys
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import mcp_types as types
from mage_infra.agents.work import ACCEPTED, WorkRegistry
from mage_infra.mcp.names import MODEL_TOOL_NAMES
from mage_infra.mcp.server import app, listening, work_callers
from mage_infra.mcp.tools import WORK_TOOLS
from mage_infra.testing.acp_harness import piece
from mcp import Client
from mcp.client.stdio import StdioServerParameters

ABSENT = "No engine came: start one with `mage daemon`."

HARNESS = """
import asyncio, sys
from pathlib import Path
from mage_infra.mcp.bridge import Engine, Starting, serve

folder, wait_s = Path(sys.argv[1]), float(sys.argv[2])
given = {}
if sys.argv[4] == "listing":
    from mage_infra.mcp.model_tools import model_listing
    given["listing"] = model_listing()
found, coming, starts = folder / "engine", folder / "coming", folder / "starts"

def locate():
    if not found.exists():
        return None
    url, token = found.read_text().split()
    return Engine(url, token)

def start():
    with starts.open("a") as written:
        written.write("start\\n")
    if coming.exists():
        coming.rename(found)

asyncio.run(
    serve(locate, absent=sys.argv[3], starting=Starting(start, wait_s=wait_s), **given)
)
"""


@asynccontextmanager
async def bridged(
    folder: Path,
    wait_s: float = 30.0,
    *,
    listing: bool = False,
    env: dict[str, str] | None = None,
) -> AsyncGenerator[Client]:
    harness = StdioServerParameters(
        command=sys.executable,
        args=["-c", HARNESS, str(folder), str(wait_s), ABSENT, "listing" if listing else "engine"],
        env={"PATH": os.environ["PATH"], **(env or {})},
    )
    async with Client(harness) as client:
        yield client


def text_of(result: types.CallToolResult) -> str:
    (content,) = result.content
    assert isinstance(content, types.TextContent)
    return content.text


def starts(folder: Path) -> int:
    started = folder / "starts"
    return len(started.read_text().splitlines()) if started.exists() else 0


async def test_with_no_engine_a_call_starts_one_and_is_answered(tmp_path: Path) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path / "work", registry, "behavior/Shop/behavior.after.0")

    async with listening(app(WORK_TOOLS, work_callers(registry))) as url:
        (tmp_path / "coming").write_text(f"{url} {given.token}")
        async with bridged(tmp_path) as client:
            first = await client.call_tool("submit", {"result": {"summary": "Done."}})
            started_once = starts(tmp_path)
            listed = (await client.list_tools()).tools

    assert text_of(first) == ACCEPTED
    assert started_once == 1
    assert "submit" in {tool.name for tool in listed}
    assert starts(tmp_path) == 1  # the engine it started is found again: no second start


async def test_when_no_engine_comes_each_call_answers_how_to_start_one(tmp_path: Path) -> None:
    tried: list[int] = []
    async with bridged(tmp_path, wait_s=0.2) as client:
        first = await client.call_tool("repositories", {})
        tried.append(starts(tmp_path))
        second = await client.call_tool("repositories", {})
        tried.append(starts(tmp_path))

    assert text_of(first) == text_of(second) == ABSENT
    assert first.is_error is False
    assert 0 < tried[0] < tried[1]  # each call tries again


async def test_a_session_bridge_announces_itself_as_the_work_server(tmp_path: Path) -> None:
    async with bridged(tmp_path) as client:
        assert client.server_info is not None
        assert client.server_info.name == "mage-work"


async def test_a_listing_with_no_engine_gives_the_model_tools_and_starts_none(
    tmp_path: Path,
) -> None:
    async with bridged(tmp_path, listing=True) as client:
        listed = [tool.name for tool in (await client.list_tools()).tools]
        started = starts(tmp_path)

    assert tuple(listed) == MODEL_TOOL_NAMES
    assert started == 0


async def test_a_listing_with_an_engine_running_is_still_the_bridges_own(tmp_path: Path) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path / "work", registry, "behavior/Shop/behavior.after.0")

    async with listening(app(WORK_TOOLS, work_callers(registry))) as url:
        (tmp_path / "engine").write_text(f"{url} {given.token}")
        async with bridged(tmp_path, listing=True) as client:
            listed = [tool.name for tool in (await client.list_tools()).tools]

    assert tuple(listed) == MODEL_TOOL_NAMES  # not the engine's list: no call was made for it


async def test_without_a_listing_and_no_engine_a_listing_is_empty_and_starts_none(
    tmp_path: Path,
) -> None:
    async with bridged(tmp_path) as client:
        listed = (await client.list_tools()).tools

    assert listed == []
    assert starts(tmp_path) == 0


async def test_the_bridge_ignores_proxy_settings(tmp_path: Path) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path / "work", registry, "behavior/Shop/behavior.after.0")
    dead_proxy = "http://127.0.0.1:1"  # a call through it cannot be answered

    async with listening(app(WORK_TOOLS, work_callers(registry))) as url:
        (tmp_path / "engine").write_text(f"{url} {given.token}")
        env = {"HTTP_PROXY": dead_proxy, "ALL_PROXY": dead_proxy, "NO_PROXY": ""}
        async with bridged(tmp_path, env=env) as client:
            answer = await client.call_tool("submit", {"result": {"summary": "Done."}})
            listed = (await client.list_tools()).tools

    assert text_of(answer) == ACCEPTED
    assert "submit" in {tool.name for tool in listed}


async def test_offline_bridge_returns_is_error_true_on_structured_tools_with_model_listing(
    tmp_path: Path,
) -> None:
    async with bridged(tmp_path, wait_s=0.2, listing=True) as client:
        search_res = await client.call_tool("search", {"repository": "r1", "text": "charge"})
        inspect_res = await client.call_tool(
            "inspect_code", {"repository": "r1", "target": "charge"}
        )

    assert search_res.is_error is True
    assert text_of(search_res) == ABSENT
    assert inspect_res.is_error is True
    assert text_of(inspect_res) == ABSENT
