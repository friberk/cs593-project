"""Stdio bridge behavior for tools that advertise an `outputSchema`: offline, unreachable, and
401-refused errors return `is_error=True` so the MCP SDK client never runs `outputSchema`
validation against plain-text error answers, while online calls round-trip `structuredContent`."""

import json
import os
import socket
import sys
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import mcp_types as types
from mage_infra.mcp.bridge import REFUSED
from mage_infra.mcp.server import app, listening
from mage_infra.mcp.tools import Caller, NoArguments, StructuredResult, Tool
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from pydantic import BaseModel
from starlette.responses import PlainTextResponse
from starlette.types import Receive, Scope, Send

ABSENT = "No engine came: start one with `mage daemon`."

HARNESS = """
import asyncio, sys
import mcp_types as types
from mage_infra.mcp.bridge import Engine, serve

mode, url = sys.argv[1], sys.argv[2]
listing = [
    types.Tool(
        name="structured",
        description="Structured tool.",
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        output_schema={
            "type": "object",
            "properties": {"count": {"type": "integer"}, "label": {"type": "string"}},
            "required": ["count", "label"],
        },
        annotations=types.ToolAnnotations(read_only_hint=True),
    ),
    types.Tool(
        name="plain",
        description="Plain tool.",
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
    ),
]

locate = (lambda: None) if mode == "offline" else (lambda: Engine(url, "a-token"))
asyncio.run(serve(locate, absent=sys.argv[3], listing=listing))
"""


@asynccontextmanager
async def bridged(mode: str, url: str = "") -> AsyncGenerator[Client]:
    harness = StdioServerParameters(
        command=sys.executable,
        args=["-c", HARNESS, mode, url, ABSENT],
        env={"PATH": os.environ["PATH"]},
    )
    async with Client(harness) as client:
        yield client


def text_of(result: types.CallToolResult) -> str:
    (content,) = result.content
    assert isinstance(content, types.TextContent)
    return content.text


def a_closed_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


async def test_offline_structured_tool_returns_is_error_true_with_absent_message() -> None:
    async with bridged("offline") as client:
        structured = await client.call_tool("structured", {})
        plain = await client.call_tool("plain", {})

    assert structured.is_error is True
    assert text_of(structured) == ABSENT
    assert plain.is_error is False
    assert text_of(plain) == ABSENT


async def test_unreachable_structured_tool_returns_is_error_true_with_absent_message() -> None:
    url = f"http://127.0.0.1:{a_closed_port()}/mcp"
    async with bridged("engine", url) as client:
        answer = await client.call_tool("structured", {})

    assert answer.is_error is True
    assert text_of(answer) == ABSENT


async def test_refused_structured_tool_returns_is_error_true_with_refused_message() -> None:
    async def refusing(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            await PlainTextResponse("MAGE does not know this token.", status_code=401)(
                scope, receive, send
            )

    async with listening(refusing) as url, bridged("engine", url) as client:
        answer = await client.call_tool("structured", {})

    assert answer.is_error is True
    assert text_of(answer) == REFUSED


class _Payload(BaseModel):
    count: int
    label: str


async def test_online_structured_tool_round_trips_through_stdio_bridge() -> None:
    async def handle(_caller: Caller, _arguments: NoArguments) -> StructuredResult:
        return StructuredResult(_Payload(count=2, label="ok"))

    tool = Tool(
        "structured",
        frozenset({"model"}),
        NoArguments,
        "Structured tool.",
        handle,
        output_model=_Payload,
        annotations=types.ToolAnnotations(read_only_hint=True),
    )

    def callers(token: str) -> Caller | None:
        return Caller("model", None) if token == "a-token" else None

    async with listening(app((tool,), callers)) as url, bridged("engine", url) as client:
        listed = (await client.list_tools()).tools
        (emitted,) = (t for t in listed if t.name == "structured")
        assert emitted.output_schema is not None
        assert emitted.annotations == types.ToolAnnotations(read_only_hint=True)

        answer = await client.call_tool("structured", {})

    assert answer.is_error is False
    expected = {"count": 2, "label": "ok"}
    assert answer.structured_content == expected
    assert text_of(answer) == json.dumps(expected, ensure_ascii=False, separators=(",", ":"))
