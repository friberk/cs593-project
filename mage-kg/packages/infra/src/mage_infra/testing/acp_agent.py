"""A scripted ACP agent, as a process:
`python -m mage_infra.testing.acp_agent <script.json> [flags]`.

It is a real ACP agent written with the `acp` library, so a test of the runner drives the same
protocol it drives a coding agent with. On `session/new` it starts the one MCP server it is given
(a stdio server, as ACP hands one to a real agent) and keeps a client to it. On `session/prompt`
it finds its message id in the prompt's line `Piece of work: <message id>` (a later prompt of the
same session may leave the line out) and plays that id's next prompt's steps
(`mage_infra.testing.agent_script`). A prompt with the line `Review of the piece of work: <message
id>`, a reviewer's, plays the entry `<message id>#review` instead, counted apart from the writer's.
An entry the script does not have, or has no more prompts of, fails the prompt with an error that
says so: a review's entry as an unknown id's. One process serves many sessions.

What the steps become on the wire:
- a `tool` step is announced as a tool call (kind `other`, its `raw_input` the server, the tool and
  the arguments), then called on the session's MCP server; the tool call then ends;
- an `ask` step is announced as a tool call of the kind its words stand for (`shell` is `execute`,
  `web` is `fetch`, `agent` is `other`, `read` is `read`, `write` is `edit`; the last two with the
  target as their location), then asked for by its id, offering "allow once" and "reject once":
  the step's answer is whether the client chose "allow once". A `tool` ask is an MCP tool call as
  Codex's adapter makes one: announced with kind `execute`, the title `<server>: <tool>` and the
  raw input `{"server", "tool", "arguments"}`, and asked for by its id alone. An ask that is not
  `announced` sends no start, and asks with the call's whole description;
- a step whose expectation is not met, and a `fail` step, answer the prompt with an error that
  carries the message of the step (and a `fail` step's data); a `die` step ends the process with
  its code at once; a `hang` step waits for `session/cancel`, and the prompt then answers the stop
  reason `cancelled`; a `hold` step does too, once over every process, after writing its marker
  file (a hold that finds its marker goes on); a `deaf` step puts `/dev/null` in place of its
  input, so that a client's writes find no reader, records `deaf` and waits until the process is
  killed; an `end` step whose stop reason ACP does not have is answered as it is, as a garbled
  agent would.

Each prompt reports `USAGE`. The config options are `model`, `effort` and `mode` (`OPTIONS`).
A session may be given no MCP server (a session of `ready`, which plays no tool step), and never
more than one. It advertises `session/close` (`--no-close`: it does not).

The flags after the script's path change what it is, for the tests of the client (`Flags`):
- `--calls <file>`: one JSON line appended for each request it gets (`initialize`,
  `authenticate`, `session/new`, `session/set_config_option`, `session/prompt`, `session/cancel`,
  `session/close`),
  with its process id and what the request asked, and one for each permission it asked for
  (`session/request_permission`), with the option the client chose (`null`: none); the
  `initialize` line also holds the names of its environment's variables (`variables`), never
  their values;
- `--home-variable <name>`: the `initialize` line holds that variable of its environment, and
  `authenticate` writes its login file (`LOGIN_FILE`) in the folder it names;
- `--signs-in-elsewhere`: `authenticate` writes no login file in that folder, as an agent that
  did not use the settings folder it was given;
- `--auth-required`: it answers every `session/new` "auth required";
- `--keeps-options`: it answers `session/set_config_option` without changing the option;
- `--refuses-options`: it answers `session/set_config_option` with an error;
- `--allow-only`: a permission request offers "allow once" alone;
- `--offers-always`: a permission request also offers "always allow" and "always reject", first;
- `--no-close`: it does not advertise `session/close` (it still answers one);
- `--no-additional-directories`: it does not advertise `additionalDirectories`;
- `--ask-client`: on each `session/new` it asks the client for `fs/read_text_file` and records the
  answer's error code (`null` when it answered);
- `--stderr <text>`: it writes the text to its standard error when it starts;
- `--ignores-cancel`: a `session/cancel` does not end the prompt;
- `--hangs-at <method>`: on that request (`initialize`, `session/new`,
  `session/set_config_option`, `session/prompt` or `session/close`), once it is recorded, it
  records `hung` and stops reading for good, its input left open: the whole process waits,
  blocked, until it is killed (a hung agent, where a `deaf` one has no input left);
- `--deaf-after <method>` (`session/set_config_option`): it answers that request, then puts
  `/dev/null` in place of its input as a `deaf` step does, and records `deaf`: the client's next
  write finds no reader;
- `--refuses-close`: it answers `session/close` with an error that holds its own words;
- `--outlives-its-input`: when its input ends, it records `input-ended` and waits until it is
  killed;
- `--leaves-a-child`: on `initialize` it starts a process in the agent's process group (not one
  of its own) that lives until it is killed, and records it (`child`, with its process id);
- `--leaves-a-holder`: on `initialize` it starts a process in a session of its own that keeps
  the agent's input open and lives until it is killed, and records it (`holder`, with its process
  id): ending the agent's group does not reach it, nor break the agent's input, so the test that
  asks for it ends it;
- `--deaf-to-sigterm`: it ignores SIGTERM, and on `initialize` starts a process in its group
  that ignores it too and holds the agent's input and output, and records it (`child`, with its
  process id): only SIGKILL ends them, and asyncio sees the agent end only once the child has."""

import argparse
import asyncio
import contextlib
import json
import os
import re
import signal
import subprocess
import sys
import threading
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast, get_args

import mcp_types as types
from acp import PROTOCOL_VERSION, RequestError, run_agent
from acp.interfaces import Agent, Client
from acp.schema import (
    AcpMcpServer,
    AgentCapabilities,
    AllowedOutcome,
    AuthenticateResponse,
    ClientCapabilities,
    HttpMcpServer,
    Implementation,
    InitializeResponse,
    InitialSessionConfigOption1,
    InitialSessionConfigOption2,
    McpServerStdio,
    NewSessionResponse,
    PermissionOption,
    PromptResponse,
    SessionAdditionalDirectoriesCapabilities,
    SessionCapabilities,
    SessionCloseCapabilities,
    SessionConfigOptionBoolean,
    SessionConfigOptionSelect,
    SessionConfigSelectOption,
    SetSessionConfigOptionResponse,
    SseMcpServer,
    StopReason,
    SystemPrompt,
    TextContentBlock,
    ToolCallLocation,
    ToolCallProgress,
    ToolCallStart,
    ToolCallUpdate,
    Usage,
    UsageUpdate,
)
from mcp import Client as McpClient
from mcp.client.stdio import StdioServerParameters

from mage_infra.testing.agent_script import (
    LOGIN_FILE,
    LOGIN_SECRET,
    REVIEW_KEY,
    Deaf,
    Died,
    PromptFailed,
    Script,
    Step,
    StepFailed,
    play,
)

USAGE = Usage(total_tokens=100, input_tokens=90, output_tokens=10, cached_read_tokens=80)
"""What each prompt reports: 100 tokens, of which 80 were read from the cache, 10 of output."""


OPTIONS: Mapping[str, tuple[str, ...]] = {
    "model": ("small", "large"),
    "effort": ("low", "medium", "high"),
    "mode": ("read-only", "workspace-write"),
}
"""The config options and their values; the first value is the one a session starts with."""

PIECE_LINE = re.compile(r"^Piece of work: (.+)$", re.MULTILINE)
REVIEW_LINE = re.compile(r"^Review of the piece of work: (.+)$", re.MULTILINE)
ALLOW = "allow"
REJECT = "reject"
ALWAYS_ALLOW = "always-allow"
ALWAYS_REJECT = "always-reject"
HANGS_AT = (
    "initialize",
    "session/new",
    "session/set_config_option",
    "session/prompt",
    "session/close",
)
KINDS = {
    "shell": "execute",
    "web": "fetch",
    "agent": "other",
    "read": "read",
    "write": "edit",
    "tool": "execute",
}


@dataclass(frozen=True)
class Flags:
    """What the command line after the script's path asks of the agent (the module's docstring)."""

    calls: Path | None = None
    home_variable: str | None = None
    auth_required: bool = False
    keeps_options: bool = False
    refuses_options: bool = False
    allow_only: bool = False
    offers_always: bool = False
    no_close: bool = False
    no_additional_directories: bool = False
    ask_client: bool = False
    stderr: str | None = None
    ignores_cancel: bool = False
    leaves_a_child: bool = False
    leaves_a_holder: bool = False
    hangs_at: str | None = None
    deaf_after: str | None = None
    refuses_close: bool = False
    outlives_its_input: bool = False
    deaf_to_sigterm: bool = False
    signs_in_elsewhere: bool = False
    usage: str | None = None
    usage_updates: tuple[str, ...] = ()
    duplicate_tool_updates: bool = False


def parse(arguments: Sequence[str]) -> tuple[Path, Flags]:
    parser = argparse.ArgumentParser(prog="mage_infra.testing.acp_agent")
    parser.add_argument("script", type=Path)
    parser.add_argument("--calls", type=Path)
    parser.add_argument("--home-variable")
    parser.add_argument("--auth-required", action="store_true")
    parser.add_argument("--keeps-options", action="store_true")
    parser.add_argument("--refuses-options", action="store_true")
    parser.add_argument("--allow-only", action="store_true")
    parser.add_argument("--offers-always", action="store_true")
    parser.add_argument("--no-close", action="store_true")
    parser.add_argument("--no-additional-directories", action="store_true")
    parser.add_argument("--ask-client", action="store_true")
    parser.add_argument("--stderr")
    parser.add_argument("--ignores-cancel", action="store_true")
    parser.add_argument("--leaves-a-child", action="store_true")
    parser.add_argument("--leaves-a-holder", action="store_true")
    parser.add_argument("--hangs-at", choices=HANGS_AT)
    parser.add_argument("--deaf-after", choices=("session/set_config_option",))
    parser.add_argument("--refuses-close", action="store_true")
    parser.add_argument("--outlives-its-input", action="store_true")
    parser.add_argument("--deaf-to-sigterm", action="store_true")
    parser.add_argument("--signs-in-elsewhere", action="store_true")
    parser.add_argument("--usage")
    parser.add_argument("--usage-update", action="append", default=[])
    parser.add_argument("--duplicate-tool-updates", action="store_true")
    given = parser.parse_args(arguments)
    return given.script, Flags(
        calls=given.calls,
        home_variable=given.home_variable,
        auth_required=given.auth_required,
        keeps_options=given.keeps_options,
        refuses_options=given.refuses_options,
        allow_only=given.allow_only,
        offers_always=given.offers_always,
        no_close=given.no_close,
        no_additional_directories=given.no_additional_directories,
        ask_client=given.ask_client,
        stderr=given.stderr,
        ignores_cancel=given.ignores_cancel,
        leaves_a_child=given.leaves_a_child,
        leaves_a_holder=given.leaves_a_holder,
        hangs_at=given.hangs_at,
        deaf_after=given.deaf_after,
        refuses_close=given.refuses_close,
        outlives_its_input=given.outlives_its_input,
        deaf_to_sigterm=given.deaf_to_sigterm,
        signs_in_elsewhere=given.signs_in_elsewhere,
        usage=given.usage,
        usage_updates=tuple(given.usage_update),
        duplicate_tool_updates=given.duplicate_tool_updates,
    )


@dataclass
class _Session:
    cwd: Path
    server: McpServerStdio | None
    options: dict[str, str]
    owner: asyncio.Task[None] | None
    tools: McpClient | None
    closing: asyncio.Event = field(default_factory=asyncio.Event)
    cancelled: asyncio.Event = field(default_factory=asyncio.Event)
    message_id: str | None = None


async def _own(
    server: McpServerStdio, opened: asyncio.Future[McpClient], closing: asyncio.Event
) -> None:
    """Holds a session's MCP client open in one task: the SDK's client must be entered and left by
    the same task, and each ACP request runs in a task of its own."""
    parameters = StdioServerParameters(
        command=server.command,
        args=list(server.args),
        env={variable.name: variable.value for variable in server.env},
    )
    try:
        async with McpClient(parameters) as client:
            opened.set_result(client)
            await closing.wait()
    except BaseException as error:
        if not opened.done():
            opened.set_exception(error)
        else:
            raise


def _select(name: str, current: str) -> SessionConfigOptionSelect:
    return SessionConfigOptionSelect(
        id=name,
        name=name,
        current_value=current,
        options=[SessionConfigSelectOption(value=v, name=v) for v in OPTIONS[name]],
    )


def _text_of(result: types.CallToolResult) -> str:
    return "".join(c.text for c in result.content if isinstance(c, types.TextContent))


class ScriptedAgent:
    """The agent: one script, many sessions. It does not subclass the library's `Agent` protocol,
    which asks for all of its methods: the library routes a request to the method of its name, and
    answers `method not found` for one this agent does not have."""

    def __init__(self, script: Script, flags: Flags | None = None) -> None:
        self._script = script
        self._flags = flags or Flags()
        self._played: dict[str, int] = {}  # message id -> how many of its prompts were played
        self._sessions: dict[str, _Session] = {}
        self._opened = 0
        self._calls = 0
        self._client: Client | None = None
        self._children: list[subprocess.Popen[bytes]] = []

    def on_connect(self, conn: Client) -> None:
        self._client = conn

    def _record(self, method: str, **asked: Any) -> None:
        if self._flags.calls is None:
            return
        line = json.dumps({"method": method, "pid": os.getpid(), **asked})
        with self._flags.calls.open("a", encoding="utf-8") as calls:
            calls.write(line + "\n")

    def _hangs_at(self, method: str) -> None:
        """With `--hangs-at <method>`: records `hung`, then blocks the whole process, its input
        left open and unread, until it is killed."""
        if self._flags.hangs_at == method:
            self._record("hung")
            threading.Event().wait()

    def outlive_the_input(self) -> None:
        """With `--outlives-its-input`: records `input-ended`, then waits until it is killed."""
        if self._flags.outlives_its_input:
            self._record("input-ended")
            threading.Event().wait()

    async def initialize(
        self,
        protocol_version: int,
        client_capabilities: ClientCapabilities | None = None,
        client_info: Implementation | None = None,
        **kwargs: Any,
    ) -> InitializeResponse:
        variable = self._flags.home_variable
        self._record(
            "initialize",
            home=None if variable is None else os.environ.get(variable),
            variables=sorted(os.environ),
        )
        self._hangs_at("initialize")
        if self._flags.leaves_a_child:
            self._leave_a_child()
        if self._flags.leaves_a_holder:
            self._leave_a_holder()
        if self._flags.deaf_to_sigterm:
            self._leave_a_deaf_child()
        return InitializeResponse(
            protocol_version=PROTOCOL_VERSION,
            agent_info=Implementation(name="mage-scripted-agent", version="0"),
            agent_capabilities=AgentCapabilities(
                session_capabilities=SessionCapabilities(
                    close=None if self._flags.no_close else SessionCloseCapabilities(),
                    additional_directories=(
                        None
                        if self._flags.no_additional_directories
                        else SessionAdditionalDirectoriesCapabilities()
                    ),
                )
            ),
        )

    def _leave_a_child(self) -> None:
        """A process in this one's group that outlives it: it neither reads its input nor ends."""
        child = subprocess.Popen(
            [sys.executable, "-c", "import signal; signal.pause()"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self._children.append(child)
        self._record("child", child=child.pid)

    def _leave_a_deaf_child(self) -> None:
        """A process in this one's group that holds its input and output (inherited) and, as this
        one does, ignores SIGTERM (an ignored signal stays ignored across `exec`)."""
        child = subprocess.Popen(
            [sys.executable, "-c", "import signal; signal.pause()"], stderr=subprocess.DEVNULL
        )
        self._children.append(child)
        self._record("child", child=child.pid)

    def _leave_a_holder(self) -> None:
        """A process outside this one's group that holds its input (descriptor 0, inherited)."""
        holder = subprocess.Popen(
            [sys.executable, "-c", "import signal; signal.pause()"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        self._children.append(holder)
        self._record("holder", holder=holder.pid)

    async def authenticate(self, method_id: str, **kwargs: Any) -> AuthenticateResponse:
        """Writes its login file (`LOGIN_FILE`, holding `LOGIN_SECRET`) in the settings folder its
        `--home-variable` names, as Codex writes `auth.json` in `CODEX_HOME`; with
        `--signs-in-elsewhere`, it writes none there."""
        self._record("authenticate", method_id=method_id)
        variable = self._flags.home_variable
        home = None if variable is None else os.environ.get(variable)
        if home is not None and not self._flags.signs_in_elsewhere:
            (Path(home) / LOGIN_FILE).write_text(LOGIN_SECRET, encoding="utf-8")
        return AuthenticateResponse()

    async def new_session(
        self,
        cwd: str,
        additional_directories: list[str] | None = None,
        mcp_servers: list[HttpMcpServer | SseMcpServer | AcpMcpServer | McpServerStdio]
        | None = None,
        system_prompt: SystemPrompt | None = None,
        config_options: list[InitialSessionConfigOption1 | InitialSessionConfigOption2]
        | None = None,
        **kwargs: Any,
    ) -> NewSessionResponse:
        given = mcp_servers or []
        self._record(
            "session/new",
            cwd=cwd,
            servers=[s.name for s in given],
            additional_directories=additional_directories,
        )
        self._hangs_at("session/new")
        if self._flags.auth_required:
            raise RequestError.auth_required()
        servers = [s for s in given if isinstance(s, McpServerStdio)]
        if len(servers) != len(given) or len(servers) > 1:
            raise RequestError(-32602, "a session takes at most one MCP server, a stdio one")
        closing = asyncio.Event()
        owner: asyncio.Task[None] | None = None
        tools: McpClient | None = None
        if servers:
            opened: asyncio.Future[McpClient] = asyncio.get_running_loop().create_future()
            owner = asyncio.create_task(_own(servers[0], opened, closing))
            tools = await opened
        self._opened += 1
        session_id = f"session-{self._opened}"
        session = _Session(
            cwd=Path(cwd),
            server=servers[0] if servers else None,
            options={name: values[0] for name, values in OPTIONS.items()},
            owner=owner,
            tools=tools,
            closing=closing,
        )
        self._sessions[session_id] = session
        if self._flags.ask_client:
            await self._ask_client(session_id, session)
        return NewSessionResponse(session_id=session_id, config_options=self._options(session))

    async def _ask_client(self, session_id: str, session: _Session) -> None:
        try:
            await self._connection().read_text_file(
                session_id=session_id, path=str(session.cwd / "anything.txt")
            )
        except RequestError as refused:
            self._record("fs/read_text_file", error=refused.code)
        else:
            self._record("fs/read_text_file", error=None)

    async def set_config_option(
        self, config_id: str, session_id: str, value: str | bool, **kwargs: Any
    ) -> SetSessionConfigOptionResponse:
        self._record("session/set_config_option", config_id=config_id, value=value)
        self._hangs_at("session/set_config_option")
        session = self._session(session_id)
        if self._flags.refuses_options:
            raise RequestError(-32603, "the agent's own words on its options")
        if config_id not in OPTIONS or value not in OPTIONS[config_id]:
            raise RequestError(-32602, f"{config_id} cannot be {value}")
        if not self._flags.keeps_options:
            session.options[config_id] = str(value)
        if self._flags.deaf_after == "session/set_config_option":
            self._deafen()
        return SetSessionConfigOptionResponse(config_options=self._options(session))

    async def prompt(self, prompt: list[Any], session_id: str, **kwargs: Any) -> PromptResponse:
        self._record("session/prompt", session_id=session_id)
        self._hangs_at("session/prompt")
        session = self._session(session_id)
        text = "\n".join(b.text for b in prompt if isinstance(b, TextContentBlock))
        if (review := REVIEW_LINE.search(text)) is not None:
            session.message_id = f"{review.group(1).strip()}{REVIEW_KEY}"
        elif (found := PIECE_LINE.search(text)) is not None:
            session.message_id = found.group(1).strip()
        message_id = session.message_id
        if message_id is None:
            raise RequestError(-32602, "the prompt has no line `Piece of work: <message id>`")
        prompts = self._script.get(message_id, [])
        number = self._played.get(message_id, 0)
        if number >= len(prompts):
            raise RequestError(-32602, f"the script has no prompt {number + 1} for {message_id}")
        self._played[message_id] = number + 1
        for raw_update in self._flags.usage_updates:
            await self._connection().session_update(
                session_id, UsageUpdate.model_validate(json.loads(raw_update))
            )
        stop = await self._play(session_id, session, prompts[number])
        reported_usage = self._reported_usage()
        if stop not in get_args(StopReason):  # sent unchecked, as a garbled agent would
            return PromptResponse.model_construct(
                stop_reason=cast(StopReason, stop), usage=reported_usage
            )
        if reported_usage is None or any(
            getattr(reported_usage, field) is None
            for field in ("total_tokens", "input_tokens", "output_tokens")
        ):
            return PromptResponse.model_construct(
                stop_reason=cast(StopReason, stop), usage=reported_usage
            )
        return PromptResponse(stop_reason=cast(StopReason, stop), usage=reported_usage)

    def _reported_usage(self) -> Usage | None:
        raw = self._flags.usage
        if raw is None:
            return USAGE
        if raw == "none":
            return None
        return Usage.model_construct(**json.loads(raw))

    async def cancel(self, session_id: str, **kwargs: Any) -> None:
        self._record("session/cancel", session_id=session_id)
        if not self._flags.ignores_cancel:
            self._session(session_id).cancelled.set()

    async def close_session(self, session_id: str, **kwargs: Any) -> None:
        self._record("session/close", session_id=session_id)
        self._hangs_at("session/close")
        if self._flags.refuses_close:
            raise RequestError(-32603, "the agent's own words on closing")
        await self._close(self._sessions.pop(session_id))

    async def close_all(self) -> None:
        for session_id in list(self._sessions):
            await self._close(self._sessions.pop(session_id))

    async def _close(self, session: _Session) -> None:
        session.closing.set()
        if session.owner is not None:
            with suppress(Exception):
                await session.owner

    def _session(self, session_id: str) -> _Session:
        session = self._sessions.get(session_id)
        if session is None:
            raise RequestError.resource_not_found(session_id)
        return session

    def _options(
        self, session: _Session
    ) -> list[SessionConfigOptionSelect | SessionConfigOptionBoolean]:
        return [_select(name, session.options[name]) for name in OPTIONS]

    def _connection(self) -> Client:
        assert self._client is not None  # on_connect comes before any request
        return self._client

    def _next_call(self) -> str:
        self._calls += 1
        return f"call-{self._calls}"

    async def _play(self, session_id: str, session: _Session, steps: Sequence[Step]) -> str:
        """The steps, until they end, fail, die or are cancelled."""

        async def call_tool(name: str, arguments: Mapping[str, Any]) -> str:
            return await self._call_tool(session_id, session, name, arguments)

        async def ask_permission(step: Step) -> bool:
            return await self._ask_permission(session_id, step)

        playing = asyncio.ensure_future(
            play(steps, cwd=session.cwd, call_tool=call_tool, ask_permission=ask_permission)
        )
        cancelled = asyncio.ensure_future(session.cancelled.wait())
        try:
            await asyncio.wait({playing, cancelled}, return_when=asyncio.FIRST_COMPLETED)
            if not playing.done():
                playing.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await playing
                return "cancelled"
            return playing.result()
        except PromptFailed as error:
            raise RequestError(-32603, str(error), error.data) from error
        except StepFailed as error:
            raise RequestError(-32603, str(error)) from error
        except Deaf:
            await self._go_deaf()
            raise
        except Died as died:
            sys.stderr.flush()
            os._exit(died.code)
        finally:
            cancelled.cancel()
            session.cancelled.clear()

    async def _go_deaf(self) -> None:
        self._deafen()
        await asyncio.get_running_loop().create_future()  # until the process is killed

    def _deafen(self) -> None:
        """Puts `/dev/null` in place of its input, so that a client's writes find no reader."""
        nothing = os.open(os.devnull, os.O_RDONLY)
        os.dup2(nothing, 0)
        os.close(nothing)
        self._record("deaf")

    async def _call_tool(
        self, session_id: str, session: _Session, name: str, arguments: Mapping[str, Any]
    ) -> str:
        if session.server is None or session.tools is None:
            raise StepFailed(f"the session has no MCP server to call {name} on")
        client, call_id = self._connection(), self._next_call()
        await client.session_update(
            session_id,
            ToolCallStart(
                tool_call_id=call_id,
                title=f"{session.server.name}: {name}",
                kind="other",
                status="in_progress",
                raw_input={
                    "server": session.server.name,
                    "tool": name,
                    "arguments": dict(arguments),
                },
            ),
        )
        result = await session.tools.call_tool(name, dict(arguments))
        terminal = ToolCallProgress(
            tool_call_id=call_id, status="failed" if result.is_error else "completed"
        )
        await client.session_update(session_id, terminal)
        if self._flags.duplicate_tool_updates:
            await client.session_update(session_id, terminal)
        return _text_of(result)

    async def _ask_permission(self, session_id: str, step: Step) -> bool:
        client, call_id = self._connection(), self._next_call()
        wanted, target = step["ask"], step["target"]
        kind = cast(Any, KINDS[wanted])
        locations = [ToolCallLocation(path=target)] if wanted in ("read", "write") else None
        title = f"{wanted} {target}"
        raw_input: dict[str, Any] = {"target": target}
        if wanted == "tool":  # as Codex's adapter announces an MCP tool call
            server, _, name = target.partition("/")
            title = f"{server}: {name}"
            raw_input = {"server": server, "tool": name, "arguments": dict[str, Any]()}
        announced = bool(step.get("announced", True))
        if announced:
            await client.session_update(
                session_id,
                ToolCallStart(
                    tool_call_id=call_id,
                    title=title,
                    kind=kind,
                    status="pending",
                    locations=locations,
                    raw_input=raw_input,
                ),
            )
        asked = ToolCallUpdate(
            tool_call_id=call_id,
            title=title,
            kind=kind,
            locations=locations,
            raw_input=raw_input,
        )
        if wanted == "tool":  # Codex asks for an MCP tool call by its id alone
            asked = ToolCallUpdate(tool_call_id=call_id, kind=kind)
        answer = await client.request_permission(session_id, asked, self._permission_options())
        outcome = answer.outcome
        chose = outcome.option_id if isinstance(outcome, AllowedOutcome) else None
        self._record("session/request_permission", ask=wanted, target=target, chose=chose)
        allowed = chose == ALLOW
        if announced:
            terminal = ToolCallProgress(
                tool_call_id=call_id, status="completed" if allowed else "failed"
            )
            await client.session_update(session_id, terminal)
            if self._flags.duplicate_tool_updates:
                await client.session_update(session_id, terminal)
        return allowed

    def _permission_options(self) -> list[PermissionOption]:
        allow = PermissionOption(option_id=ALLOW, name="Allow once", kind="allow_once")
        reject = PermissionOption(option_id=REJECT, name="Reject once", kind="reject_once")
        always = [
            PermissionOption(option_id=ALWAYS_ALLOW, name="Always allow", kind="allow_always"),
            PermissionOption(option_id=ALWAYS_REJECT, name="Always reject", kind="reject_always"),
        ]
        once = [allow] if self._flags.allow_only else [allow, reject]
        return [*always, *once] if self._flags.offers_always else once


async def main(script: Script, flags: Flags | None = None) -> None:
    flags = flags or Flags()
    if flags.deaf_to_sigterm:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    if flags.stderr is not None:
        print(flags.stderr, file=sys.stderr, flush=True)
    agent = ScriptedAgent(script, flags)
    try:
        await run_agent(cast(Agent, agent))
    finally:
        await agent.close_all()
    agent.outlive_the_input()


if __name__ == "__main__":
    script_file, given_flags = parse(sys.argv[1:])
    asyncio.run(main(json.loads(script_file.read_text()), given_flags))
