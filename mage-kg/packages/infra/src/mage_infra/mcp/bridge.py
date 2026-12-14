"""The stdio bridge to MAGE's MCP server: an MCP server on stdin and stdout that holds nothing,
and passes each list and each call, with progress, to the engine's server over HTTP with a token
as `Authorization: Bearer`. Nothing but MCP is written to stdout, and the token is never printed,
logged or put in an answer.

Two run it. A session MAGE started runs this module, with its piece of work's URL and token in
`MAGE_MCP_URL` and `MAGE_WORK_TOKEN` (`main`); with no engine to reach, its work is over. The
user's own agent runs `mage mcp`, which finds the engine of its profile again at each call and,
with none alive, starts one (`Starting`), waits for it, and goes on; with none come,
each tool answers how to start one. It lists the model tools itself, from their own table, so a
listing never looks for an engine nor starts one. The bridge always answers the handshake."""

import asyncio
import logging
import os
import sys
from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import Any, cast

import httpx2
import mcp_types as types
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from mage_infra.mcp.names import SERVER_NAME

TOKEN_VARIABLE = "MAGE_WORK_TOKEN"
URL_VARIABLE = "MAGE_MCP_URL"

WORK_OVER = "This piece of work has ended: stop, and change nothing more."
"""What a session's tools answer with no engine to reach: the same words as the work's own
`OVER` (`mage_infra.agents.work`, which this light module does not import; a test holds the
two together)."""
NO_ANSWER = "MAGE's engine could not answer this call."
TOO_SLOW = "MAGE's engine is running but did not answer in time: it may be busy. Ask again."
ENGINE_FAILED = "MAGE's engine failed while answering this call: its log says why."
REFUSED = "MAGE's engine did not accept this bridge's token: it may have restarted. Ask again."
CONNECT_S = 5.0
CALL_S = 120.0  # past the longest wait of a tool call (45 s), with room for the engine's answer
START_WAIT_S = 30.0
"""How long the bridge waits for an engine it started to be found."""
FIND_EVERY_S = 0.1

_log = logging.getLogger(__name__)


def not_running(command: str, log: str) -> str:
    """What each tool answers when MAGE's engine is not running and none could be started: how to
    start one by hand (`command`), and where its log is."""
    return (
        f"MAGE's engine is not running, and it could not be started: start it with `{command}` "
        f"in a terminal, and look in its log, {log}, for why it did not start."
    )


@dataclass(frozen=True)
class Engine:
    """Where MAGE's MCP server is, and the token it is reached with."""

    url: str
    token: str = field(repr=False)


@dataclass(frozen=True)
class Slow:
    """What `locate` answers when an engine is there (its process is alive) but its health probe
    only timed out: it is busy, not absent, so none is started and the call is told to ask again."""


@dataclass(frozen=True)
class Starting:
    """How the bridge starts an engine when it finds none: `start` launches one, detached, and
    the bridge looks for it every `every_s` until `wait_s` has passed."""

    start: Callable[[], None]
    wait_s: float = START_WAIT_S
    every_s: float = FIND_EVERY_S


@dataclass
class _Answered:
    """The first status of 400 or more the engine answered a request with: the MCP client turns
    every such answer into one error that no longer names it."""

    status: int | None = None

    async def note(self, response: httpx2.Response) -> None:
        if response.status_code >= 400 and self.status is None:
            self.status = response.status_code


@asynccontextmanager
async def _engine(
    engine: Engine, answered: _Answered, call_s: float = CALL_S
) -> AsyncGenerator[Client]:
    headers = {"Authorization": f"Bearer {engine.token}"}
    timeout = httpx2.Timeout(call_s, connect=CONNECT_S)
    async with (
        # The engine is on this machine: no proxy setting of the environment may see its token.
        httpx2.AsyncClient(
            headers=headers,
            timeout=timeout,
            trust_env=False,
            event_hooks={"response": [answered.note]},
        ) as http,
        Client(streamable_http_client(engine.url, http_client=http)) as client,
    ):
        yield client


def _timed_out(error: BaseException) -> bool:
    """Whether `error` is only the engine being too slow to answer (inside a group, as below)."""
    if isinstance(error, BaseExceptionGroup):
        group = cast("BaseExceptionGroup[BaseException]", error)
        return all(_timed_out(inner) for inner in group.exceptions)
    return isinstance(error, httpx2.TimeoutException)


def _unreachable(error: BaseException) -> bool:
    """Whether `error` is only the engine being out of reach (the client's task group raises it
    inside a group)."""
    if isinstance(error, BaseExceptionGroup):
        group = cast("BaseExceptionGroup[BaseException]", error)
        return all(_unreachable(inner) for inner in group.exceptions)
    return isinstance(error, httpx2.TransportError | OSError)


def _answer(text: str, *, failed: bool = False) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=text)], is_error=failed
    )


async def serve(
    locate: Callable[[], Engine | Slow | None],
    *,
    absent: str,
    starting: Starting | None = None,
    listing: Sequence[types.Tool] | None = None,
    refused: str = REFUSED,
    call_s: float = CALL_S,
    name: str = SERVER_NAME,
) -> None:
    """Serve MCP, announced as `name`, on stdio until stdin closes, for the engine `locate` finds
    (asked again at each call, in a thread: it may read a file and ask the engine whether it is
    alive). A call that finds none lets `starting` start one; each tool answers `absent` when no
    engine is reached, `refused` when the engine does not know the token (it restarted), and
    says so when the engine is too slow or fails. A listing never starts an engine: it answers
    `listing` from this process when given (no engine is looked for), else the engine's own list,
    or none when no engine is there. A `locate` that answers `Slow` (an engine whose process is
    alive but did not answer its health probe in time) is a busy engine: the call is answered
    `TOO_SLOW` and nothing is started."""
    finding = asyncio.Lock()  # one start at a time for the calls of this bridge
    structured: set[str] = (
        {tool.name for tool in listing if tool.output_schema is not None}
        if listing is not None
        else set()
    )

    async def found() -> Engine | Slow | None:
        async with finding:
            engine = await asyncio.to_thread(locate)
            if engine is not None or starting is None:
                return engine  # a busy engine is there: none is started for it
            await asyncio.to_thread(starting.start)
            loop = asyncio.get_running_loop()
            deadline = loop.time() + starting.wait_s
            while (engine := await asyncio.to_thread(locate)) is None:
                if loop.time() >= deadline:
                    return None
                await asyncio.sleep(starting.every_s)
            return engine

    async def list_tools(
        _ctx: ServerRequestContext[Any, Any], _params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        if listing is not None:
            return types.ListToolsResult(tools=list(listing))
        engine = await asyncio.to_thread(locate)
        if not isinstance(engine, Engine):
            return types.ListToolsResult(tools=[])
        try:
            async with _engine(engine, _Answered(), call_s) as client:
                tools = (await client.list_tools()).tools
                structured.update(tool.name for tool in tools if tool.output_schema is not None)
                return types.ListToolsResult(tools=tools)
        except Exception as error:
            if not _unreachable(error):
                _log.exception("the engine could not list its tools")
            return types.ListToolsResult(tools=[])

    async def call_tool(
        ctx: ServerRequestContext[Any, Any], params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        is_structured = params.name in structured
        engine = await found()
        if engine is None:
            return _answer(absent, failed=is_structured)
        if isinstance(engine, Slow):
            return _answer(TOO_SLOW, failed=True)

        async def relay(progress: float, total: float | None, message: str | None) -> None:
            await ctx.session.report_progress(progress, total, message)

        answered = _Answered()
        try:
            async with _engine(engine, answered, call_s) as client:
                return await client.call_tool(
                    params.name, params.arguments, progress_callback=relay
                )
        except Exception as error:
            if _timed_out(error):  # the engine is there: it is not absent, and none is started
                return _answer(TOO_SLOW, failed=True)
            if _unreachable(error):
                return _answer(absent, failed=is_structured)
            if answered.status == HTTPStatus.UNAUTHORIZED:  # an engine that restarted
                return _answer(refused, failed=is_structured)
            if answered.status is not None and answered.status >= HTTPStatus.INTERNAL_SERVER_ERROR:
                _log.error("the engine answered %s to a call of %s", answered.status, params.name)
                return _answer(ENGINE_FAILED, failed=True)
            _log.exception("the engine could not answer a call of %s", params.name)
            return _answer(NO_ANSWER, failed=True)

    server = Server(name, on_list_tools=list_tools, on_call_tool=call_tool)
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


def main() -> None:
    """Serve the bridge of a session MAGE started, for the engine and the token named in the
    environment (what `mage mcp` with a work token and `python -m mage_infra.mcp.bridge` both
    run). It never starts an engine."""
    url, token = os.environ.get(URL_VARIABLE), os.environ.get(TOKEN_VARIABLE)
    given = Engine(url, token) if url and token else None
    asyncio.run(serve(lambda: given, absent=WORK_OVER, refused=WORK_OVER))


def command() -> tuple[str, ...]:
    """The command MAGE gives a session for its bridge: this interpreter, the light module."""
    return (sys.executable, "-m", "mage_infra.mcp.bridge")


if __name__ == "__main__":
    main()
