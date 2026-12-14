"""MAGE's MCP server (spec section 9): the work tools of a piece of work, for the session that
does it or reviews it, and the model tools, for the user's own agent.

A caller is known by the bearer token of each request, never by a session: the server is
stateless, a token nobody registered is answered 401 before any MCP message is read, and a
caller lists and calls only the tools of its audience (a tool outside it is a tool the server
does not have). A handler's own failure is the SDK's tool error: the answer names the tool only,
never the exception, which may hold a path."""

import asyncio
import hmac
import json
import logging
from collections.abc import AsyncGenerator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Any

import mcp_types as types
import uvicorn
from mage_core.errors import DomainError
from mage_core.runs import RunFailure
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel import Server
from pydantic import ValidationError
from starlette.datastructures import Headers
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from mage_infra.agents.work import FATAL_SOURCE_ERRORS, WorkRegistry
from mage_infra.mcp.names import PATH as PATH
from mage_infra.mcp.names import SERVER_NAME as SERVER_NAME
from mage_infra.mcp.tools import SOURCE_FAILED, Caller, StructuredResult, Tool, refusal

START_LIMIT_S = 10.0  # how long `listening` waits for the server to be up

_log = logging.getLogger(__name__)


def work_callers(registry: WorkRegistry) -> Callable[[str], Caller | None]:
    """The caller a token stands for: the writer's or the reviewer's of its piece of work; none
    for a token nobody registered."""

    def callers(token: str) -> Caller | None:
        found = registry.find(token)
        if found is None:
            return None
        work, reviewer = found
        return Caller("review" if reviewer else "work", work)

    return callers


def engine_callers(engine_token: str, registry: WorkRegistry) -> Callable[[str], Caller | None]:
    """The caller a token stands for at the engine's route: the engine's own token is the model
    audience (compared in constant time, as the API's check does), any other a work token's."""
    work = work_callers(registry)

    def callers(token: str) -> Caller | None:
        if hmac.compare_digest(token.encode(), engine_token.encode()):
            return Caller("model", None)
        return work(token)

    return callers


def _caller(headers: Mapping[str, str], callers: Callable[[str], Caller | None]) -> Caller | None:
    """The caller of a request: its `Authorization: Bearer <token>`, looked up."""
    scheme, _, token = headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return callers(token.strip())


class _Authenticated:
    """The ASGI app that answers 401 to a request whose token no caller stands for, and hands
    every other request on."""

    def __init__(self, inner: ASGIApp, callers: Callable[[str], Caller | None]) -> None:
        self._inner = inner
        self._callers = callers

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and _caller(Headers(scope=scope), self._callers) is None:
            unknown = PlainTextResponse(
                "MAGE does not know this token.",
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
            await unknown(scope, receive, send)
            return
        await self._inner(scope, receive, send)


def listed(tools: Sequence[Tool], caller: Caller) -> list[types.Tool]:
    """The tools a caller may list, as the server lists them: their names, descriptions and
    schemas. The bridge of the user's own agent lists the model tools from its own copy of this,
    with no engine."""
    return [
        types.Tool(
            name=t.name,
            description=t.description if t.described is None else t.described(caller),
            input_schema=t.schema(),
            output_schema=t.output_schema(),
            annotations=t.annotations,
        )
        for t in tools
        if caller.audience in t.audiences
    ]


def _failure(text: str) -> types.CallToolResult:
    return types.CallToolResult(content=[types.TextContent(type="text", text=text)], is_error=True)


def app(tools: Sequence[Tool], callers: Callable[[str], Caller | None]) -> ASGIApp:
    """The MCP server of `tools` as an ASGI app on `PATH`, for the callers `callers` knows by
    token."""

    def caller_of(ctx: ServerRequestContext[Any, Any]) -> Caller | None:
        request = ctx.request
        return None if request is None else _caller(request.headers, callers)

    async def list_tools(
        ctx: ServerRequestContext[Any, Any], _params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        caller = caller_of(ctx)
        if caller is None:
            return types.ListToolsResult(tools=[])
        return types.ListToolsResult(tools=listed(tools, caller))

    async def call_tool(
        ctx: ServerRequestContext[Any, Any], params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        caller = caller_of(ctx)
        tool = next(
            (
                t
                for t in tools
                if t.name == params.name and caller is not None and caller.audience in t.audiences
            ),
            None,
        )
        if caller is None or tool is None:
            return _failure(f"Unknown tool: {params.name}")
        try:
            arguments = tool.arguments.model_validate(params.arguments or {})
        except ValidationError as error:
            return _failure(refusal(tool, error))
        reported = 0

        async def progress() -> None:
            nonlocal reported
            reported += 1
            await ctx.session.report_progress(reported, message="MAGE is still checking.")

        try:
            answer = await tool.handler(replace(caller, progress=progress), arguments)
        except RunFailure as failure:
            if caller.work is not None and failure.error.type in FATAL_SOURCE_ERRORS:
                caller.work.fail(failure)
                return _failure(f"{SOURCE_FAILED} ({failure.error.type}: {failure.error.detail})")
            _log.exception("the tool %s failed", tool.name)
            return _failure(f"Error executing tool {tool.name}")
        except (DomainError, ValueError) as exc:
            return _failure(f"{tool.name}: {exc}")
        except Exception:
            _log.exception("the tool %s failed", tool.name)
            return _failure(f"Error executing tool {tool.name}")
        if isinstance(answer, StructuredResult):
            payload = answer.payload.model_dump(mode="json")
            text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=text)],
                structured_content=payload,
            )
        return types.CallToolResult(content=[types.TextContent(type="text", text=answer)])

    server = Server(SERVER_NAME, on_list_tools=list_tools, on_call_tool=call_tool)
    return _Authenticated(server.streamable_http_app(stateless_http=True), callers)


@asynccontextmanager
async def listening(application: ASGIApp) -> AsyncGenerator[str]:
    """`application` served on 127.0.0.1, on a port the OS picks, while the block runs: the URL
    of its MCP endpoint."""
    config = uvicorn.Config(
        application,
        host="127.0.0.1",
        port=0,
        log_level="warning",
        timeout_graceful_shutdown=1,
    )
    server = uvicorn.Server(config)
    serving = asyncio.create_task(server.serve())
    try:
        async with asyncio.timeout(START_LIMIT_S):
            while not server.started:
                if serving.done():
                    await serving  # raises what stopped it
                    raise RuntimeError("the server ended before it started")
                await asyncio.sleep(0.01)
        port = server.servers[0].sockets[0].getsockname()[1]
        yield f"http://127.0.0.1:{port}{PATH}"
    finally:
        server.should_exit = True
        await serving
