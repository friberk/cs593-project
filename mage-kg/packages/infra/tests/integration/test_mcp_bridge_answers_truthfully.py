"""What the stdio bridge answers when the engine is there but does not answer as it should: a
timeout is not an absent engine (and starts no second one), a 401 after an engine restart is the
end of a session's piece of work, and a 5xx is the engine's failure. Driven over stdio by the MCP
SDK's own client; the engine is a stand-in ASGI app that answers one thing."""

import asyncio
import os
import sys
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import mcp_types as types
import pytest
from mage_infra.mcp.bridge import (
    ENGINE_FAILED,
    NO_ANSWER,
    REFUSED,
    TOO_SLOW,
    WORK_OVER,
)
from mage_infra.mcp.server import listening
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from starlette.responses import PlainTextResponse
from starlette.types import Receive, Scope, Send

ABSENT = "No engine came: start one with `mage daemon`."
CALL_S = 0.5

HARNESS = """
import asyncio, sys
from pathlib import Path
from mage_infra.mcp.bridge import Engine, Starting, serve

folder, url, kind = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
starts = folder / "starts"

def start():
    with starts.open("a") as written:
        written.write("start\\n")

kwargs = {}
locate = lambda: Engine(url, "a-token")
if kind == "busy":
    from mage_infra.mcp.bridge import Slow
    locate = lambda: Slow()
    kwargs = {"starting": Starting(start, wait_s=0.2)}
elif kind == "work":
    from mage_infra.mcp.bridge import WORK_OVER
    kwargs = {"refused": WORK_OVER}
else:
    kwargs = {"starting": Starting(start, wait_s=0.2)}
asyncio.run(
    serve(locate, absent=sys.argv[4], call_s=float(sys.argv[5]), **kwargs)
)
"""


async def never(scope: Scope, receive: Receive, send: Send) -> None:
    """An engine that takes the request and never answers it."""
    del receive, send
    if scope["type"] == "http":
        await asyncio.Event().wait()


@asynccontextmanager
async def bridged(
    folder: Path, url: str, *, session: bool = False, busy: bool = False
) -> AsyncGenerator[Client]:
    harness = StdioServerParameters(
        command=sys.executable,
        args=[
            "-c",
            HARNESS,
            str(folder),
            url,
            "work" if session else "busy" if busy else "user",
            ABSENT,
            str(CALL_S),
        ],
        env={"PATH": os.environ["PATH"]},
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


async def test_an_engine_that_does_not_answer_in_time_is_slow_not_absent_and_no_second_starts(
    tmp_path: Path,
) -> None:
    async with listening(never) as url, bridged(tmp_path, url) as client:
        answer = await client.call_tool("repositories", {})

    assert text_of(answer) == TOO_SLOW
    assert answer.is_error is True
    assert starts(tmp_path) == 0


async def test_a_401_from_the_engine_ends_a_sessions_piece_of_work(tmp_path: Path) -> None:
    async def refusing(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            await PlainTextResponse("MAGE does not know this token.", status_code=401)(
                scope, receive, send
            )

    async with listening(refusing) as url, bridged(tmp_path, url, session=True) as client:
        answer = await client.call_tool("submit", {"result": {}})

    assert text_of(answer) == WORK_OVER
    assert starts(tmp_path) == 0


async def test_a_401_for_the_users_agent_says_the_token_was_not_accepted(tmp_path: Path) -> None:
    async def refusing(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            await PlainTextResponse("MAGE does not know this token.", status_code=401)(
                scope, receive, send
            )

    async with listening(refusing) as url, bridged(tmp_path, url) as client:
        answer = await client.call_tool("repositories", {})

    assert text_of(answer) == REFUSED
    assert starts(tmp_path) == 0


@pytest.mark.parametrize("status", [500, 502, 503])
async def test_a_5xx_from_the_engine_is_the_engines_failure(tmp_path: Path, status: int) -> None:
    async def failing(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            await PlainTextResponse("boom", status_code=status)(scope, receive, send)

    async with listening(failing) as url, bridged(tmp_path, url) as client:
        answer = await client.call_tool("repositories", {})

    assert text_of(answer) == ENGINE_FAILED
    assert answer.is_error is True
    assert starts(tmp_path) == 0


async def test_an_engine_that_is_gone_is_still_absent_and_the_answers_are_told_apart(
    tmp_path: Path,
) -> None:
    async with listening(never) as url:
        pass  # the server has stopped: the URL leads nowhere
    async with bridged(tmp_path, url) as client:
        answer = await client.call_tool("repositories", {})

    assert text_of(answer) == ABSENT
    assert len({ABSENT, TOO_SLOW, REFUSED, ENGINE_FAILED, NO_ANSWER, WORK_OVER}) == 6


async def test_a_locate_that_finds_a_live_engine_too_slow_answers_slow_and_starts_none(
    tmp_path: Path,
) -> None:
    async with bridged(tmp_path, "http://127.0.0.1:1", busy=True) as client:
        answer = await client.call_tool("repositories", {})

    assert text_of(answer) == TOO_SLOW
    assert answer.is_error is True
    assert starts(tmp_path) == 0
