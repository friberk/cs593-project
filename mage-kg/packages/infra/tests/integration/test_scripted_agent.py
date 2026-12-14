"""The scripted ACP agent (`python -m mage_infra.testing.acp_agent <script.json>`), started as a
process and driven by the `acp` library's own client, against a real MCP server with registered
pieces of work whose checks are the test's own: the client side here is small on purpose (MAGE's
adapter is a later task's)."""

import asyncio
import json
import os
import sys
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, cast

import pytest
from acp import PROTOCOL_VERSION, RequestError, spawn_agent_process
from acp.client.connection import ClientSideConnection
from acp.interfaces import Client
from acp.schema import (
    AllowedOutcome,
    DeniedOutcome,
    EnvVariable,
    McpServerStdio,
    NewSessionResponse,
    PermissionOption,
    RequestPermissionResponse,
    TextContentBlock,
    ToolCallProgress,
    ToolCallStart,
    ToolCallUpdate,
)
from mage_core.testing.agents import a_request
from mage_infra.agents import image
from mage_infra.agents.record import Record
from mage_infra.agents.work import Functions, Work, WorkRegistry
from mage_infra.mcp.bridge import TOKEN_VARIABLE, URL_VARIABLE, command
from mage_infra.mcp.server import SERVER_NAME, app, listening, work_callers
from mage_infra.mcp.tools import WORK_TOOLS
from mage_infra.testing.agent_script import (
    Script,
    Step,
    ask,
    die,
    edit,
    end,
    fail,
    hang,
    submit,
    tool,
    write,
)
from pydantic import BaseModel

DEADLINE_S = 30.0  # a ceiling on every wait: the processes start in a second or two


class Summary(BaseModel):
    summary: str


async def says_good(folder: Path) -> str:
    """The test's own checks: the folder's `model.txt` must say `good`."""
    model = folder / "model.txt"
    return "0 problems" if model.exists() and "good" in model.read_text() else "say good"


@dataclass(frozen=True)
class Piece:
    message_id: str
    work: Work
    token: str


def piece(root: Path, registry: WorkRegistry, message_id: str) -> Piece:
    folder = root / message_id.replace("/", "-")
    folder.mkdir(parents=True)
    request = replace(a_request(folder, message_id=message_id), result_type=Summary)
    work = Work(
        request,
        Functions(says_good, None, None),
        Record(request.message_id, request.thread_id),
        before=image.take(request.checkout),
        tool_wait_s=45.0,
    )
    return Piece(message_id, work, registry.register(work))


def checkout_of(given: Piece) -> Path:
    return given.work._request.checkout  # pyright: ignore[reportPrivateUsage]


class Recording:
    """The client's side of a session: it records what the agent reports and decides each
    permission request by the tool call's kind."""

    def __init__(self, allow: Callable[[ToolCallUpdate], bool] = lambda _call: True) -> None:
        self._allow = allow
        self.log: list[tuple[str, str]] = []  # ("announced" | "asked", tool call id), in order
        self.announced: dict[str, ToolCallStart] = {}
        self.asked: list[ToolCallUpdate] = []
        self.offered: list[list[PermissionOption]] = []
        self.a_tool_call_ended = asyncio.Event()

    async def session_update(self, session_id: str, update: Any, **kwargs: Any) -> None:
        if isinstance(update, ToolCallStart):
            self.announced[update.tool_call_id] = update
            self.log.append(("announced", update.tool_call_id))
        elif isinstance(update, ToolCallProgress) and update.status == "completed":
            self.a_tool_call_ended.set()

    async def request_permission(
        self,
        session_id: str,
        tool_call: ToolCallUpdate,
        options: list[PermissionOption],
        **kwargs: Any,
    ) -> RequestPermissionResponse:
        self.log.append(("asked", tool_call.tool_call_id))
        self.asked.append(tool_call)
        self.offered.append(options)
        wanted = "allow_once" if self._allow(tool_call) else "reject_once"
        chosen = next((o for o in options if o.kind == wanted), None)
        if chosen is None:
            return RequestPermissionResponse(outcome=DeniedOutcome())
        return RequestPermissionResponse(outcome=AllowedOutcome(option_id=chosen.option_id))


async def within[T](awaitable: Awaitable[T]) -> T:
    async with asyncio.timeout(DEADLINE_S):
        return await awaitable


@asynccontextmanager
async def served(registry: WorkRegistry) -> AsyncGenerator[str]:
    async with listening(app(WORK_TOOLS, work_callers(registry))) as url:
        yield url


@asynccontextmanager
async def agent_of(
    root: Path, script: Script, client: Recording
) -> AsyncGenerator[tuple[ClientSideConnection, asyncio.subprocess.Process]]:
    """The agent as a process, initialised, playing `script`."""
    script_file = root / "script.json"
    script_file.write_text(json.dumps(script))
    async with spawn_agent_process(
        cast(Client, client),
        sys.executable,
        "-m",
        "mage_infra.testing.acp_agent",
        str(script_file),
        transport_kwargs={"stderr": None},
    ) as (connection, process):
        await within(connection.initialize(protocol_version=PROTOCOL_VERSION))
        yield connection, process


async def opened_of(connection: ClientSideConnection, url: str, given: Piece) -> NewSessionResponse:
    """A session in the piece's checkout, with MAGE's MCP server as ACP gives one: a stdio server
    (the bridge) and the two variables in its `env`."""
    server = McpServerStdio(
        name=SERVER_NAME,
        command=command()[0],
        args=list(command()[1:]),
        env=[
            EnvVariable(name="PATH", value=os.environ["PATH"]),
            EnvVariable(name=URL_VARIABLE, value=url),
            EnvVariable(name=TOKEN_VARIABLE, value=given.token),
        ],
    )
    return await within(connection.new_session(cwd=str(checkout_of(given)), mcp_servers=[server]))


async def session_of(connection: ClientSideConnection, url: str, given: Piece) -> str:
    return (await opened_of(connection, url, given)).session_id


def text_of(given: Piece, first: str = "Do the work.") -> str:
    return f"{first}\nPiece of work: {given.message_id}\n"


def prompting(connection: ClientSideConnection, session_id: str, text: str) -> Awaitable[Any]:
    return within(
        connection.prompt(session_id=session_id, prompt=[TextContentBlock(type="text", text=text)])
    )


def a_prompt(*steps: Step) -> Sequence[Step]:
    return steps


async def test_a_prompt_edits_is_refused_repairs_and_is_accepted(tmp_path: Path) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "structure/Shop/structure.before.0")
    script: Script = {
        given.message_id: [
            a_prompt(
                write("model.txt", "bad"),
                submit({"summary": "first"}, expect="say good"),
                edit("model.txt", "bad", "good"),
                submit({"summary": "second"}),
                end(),
            )
        ]
    }

    async with (
        served(registry) as url,
        agent_of(tmp_path, script, Recording()) as (connection, _process),
    ):
        session_id = await session_of(connection, url, given)
        answered = await prompting(connection, session_id, text_of(given))

    assert answered.stop_reason == "end_turn"
    await given.work.settle()
    outcome = given.work.outcome()
    assert outcome.kind == "accepted"
    assert outcome.result == {"summary": "second"}
    assert (checkout_of(given) / "model.txt").read_text() == "good"


async def test_a_prompt_reports_its_usage_and_announces_each_tool_call(tmp_path: Path) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "structure/Shop/structure.before.0")
    script: Script = {
        given.message_id: [a_prompt(tool("check", expect="say good"), tool("check"), end())]
    }
    client = Recording()

    async with (
        served(registry) as url,
        agent_of(tmp_path, script, client) as (connection, _process),
    ):
        session_id = await session_of(connection, url, given)
        answered = await prompting(connection, session_id, text_of(given))

    assert answered.usage is not None
    assert (
        answered.usage.total_tokens,
        answered.usage.cached_read_tokens,
        answered.usage.output_tokens,
    ) == (100, 80, 10)
    calls = list(client.announced.values())
    assert [(c.kind, c.raw_input) for c in calls] == [
        ("other", {"server": SERVER_NAME, "tool": "check", "arguments": {}})
    ] * 2


async def test_an_unmet_expectation_fails_the_prompt_and_names_the_step(tmp_path: Path) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "structure/Shop/structure.before.0")
    script: Script = {
        given.message_id: [
            a_prompt(write("model.txt", "good"), submit({"summary": "x"}, expect="nope"))
        ]
    }

    async with (
        served(registry) as url,
        agent_of(tmp_path, script, Recording()) as (connection, _process),
    ):
        session_id = await session_of(connection, url, given)
        with pytest.raises(RequestError) as failed:
            await prompting(connection, session_id, text_of(given))

    assert str(failed.value).startswith("step 1 (tool): expected 'nope'")


async def test_a_fail_step_answers_the_prompt_with_its_message(tmp_path: Path) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "structure/Shop/structure.before.0")
    script: Script = {given.message_id: [a_prompt(fail("rate limit: try again in 5 minutes"))]}

    async with (
        served(registry) as url,
        agent_of(tmp_path, script, Recording()) as (connection, _process),
    ):
        session_id = await session_of(connection, url, given)
        with pytest.raises(RequestError) as failed:
            await prompting(connection, session_id, text_of(given))

    assert str(failed.value) == "rate limit: try again in 5 minutes"


async def test_a_die_step_ends_the_process_with_its_code(tmp_path: Path) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "structure/Shop/structure.before.0")
    script: Script = {given.message_id: [a_prompt(die(3))]}

    async with (
        served(registry) as url,
        agent_of(tmp_path, script, Recording()) as (connection, process),
    ):
        session_id = await session_of(connection, url, given)
        with pytest.raises((ConnectionError, RequestError)):
            await prompting(connection, session_id, text_of(given))
        code = await within(process.wait())

    assert code == 3


async def test_two_sessions_on_one_process_each_play_their_own_message_id(
    tmp_path: Path,
) -> None:
    registry = WorkRegistry()
    first = piece(tmp_path, registry, "structure/Shop/structure.before.0")
    second = piece(tmp_path, registry, "structure/Shop/structure.after.0")
    script: Script = {
        first.message_id: [
            a_prompt(write("model.txt", "good: the first"), submit({"summary": "one"}), end())
        ],
        second.message_id: [
            a_prompt(write("model.txt", "good: the second"), submit({"summary": "two"}), end())
        ],
    }

    async with (
        served(registry) as url,
        agent_of(tmp_path, script, Recording()) as (connection, _process),
    ):
        first_session = await session_of(connection, url, first)
        second_session = await session_of(connection, url, second)
        answers = await asyncio.gather(
            prompting(connection, second_session, text_of(second)),
            prompting(connection, first_session, text_of(first)),
        )

    assert [a.stop_reason for a in answers] == ["end_turn", "end_turn"]
    for given, said in ((first, "the first"), (second, "the second")):
        await given.work.settle()
        assert given.work.outcome().kind == "accepted"
        assert (checkout_of(given) / "model.txt").read_text() == f"good: {said}"


async def test_a_later_prompt_of_a_session_plays_the_next_prompt_of_its_message_id(
    tmp_path: Path,
) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "structure/Shop/structure.before.0")
    script: Script = {
        given.message_id: [
            a_prompt(write("model.txt", "bad"), end()),
            a_prompt(edit("model.txt", "bad", "good"), submit({"summary": "x"}), end()),
        ]
    }

    async with (
        served(registry) as url,
        agent_of(tmp_path, script, Recording()) as (connection, _process),
    ):
        session_id = await session_of(connection, url, given)
        await prompting(connection, session_id, text_of(given))
        reminded = await prompting(connection, session_id, "You have not finished: submit.")

    assert reminded.stop_reason == "end_turn"
    await given.work.settle()
    assert given.work.outcome().kind == "accepted"


async def test_a_review_prompt_plays_the_review_entry_counted_apart_from_the_writers(
    tmp_path: Path,
) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "behavior/Shop/behavior.after.0")
    review_line = f"Review of the piece of work: {given.message_id}"
    script: Script = {
        given.message_id: [
            a_prompt(write("writer.txt", "first"), end()),
            a_prompt(write("writer.txt", "second"), end()),
        ],
        f"{given.message_id}#review": [
            a_prompt(write("reviewer.txt", "first"), end()),
            a_prompt(write("reviewer.txt", "second"), end()),
        ],
    }

    async with (
        served(registry) as url,
        agent_of(tmp_path, script, Recording()) as (connection, _process),
    ):
        writer = await session_of(connection, url, given)
        reviewer = await session_of(connection, url, given)
        await prompting(connection, writer, text_of(given))
        await prompting(connection, reviewer, f"{review_line}\n\nReview the work.")
        await prompting(connection, reviewer, "Your verdict, please.")  # still the review's
        await prompting(connection, writer, text_of(given, "Revise it."))

    assert (checkout_of(given) / "writer.txt").read_text() == "second"
    assert (checkout_of(given) / "reviewer.txt").read_text() == "second"


async def test_a_review_prompt_the_script_has_no_entry_for_fails_as_an_unknown_id(
    tmp_path: Path,
) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "behavior/Shop/behavior.after.0")
    script: Script = {given.message_id: [a_prompt(end())]}

    async with (
        served(registry) as url,
        agent_of(tmp_path, script, Recording()) as (connection, _process),
    ):
        reviewer = await session_of(connection, url, given)
        with pytest.raises(RequestError) as failed:
            await prompting(
                connection, reviewer, f"Review of the piece of work: {given.message_id}\n"
            )

    assert f"the script has no prompt 1 for {given.message_id}#review" in str(failed.value)


async def test_a_permission_step_gets_the_clients_answer_after_the_tool_call_is_announced(
    tmp_path: Path,
) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "structure/Shop/structure.before.0")
    script: Script = {
        given.message_id: [
            a_prompt(
                ask("shell", "ls", expect="allowed"),
                ask("web", "https://example.com", expect="allowed"),
                ask("agent", "helper", expect="allowed"),
                ask("read", "/repo/a.py", expect="allowed"),
                ask("write", "/repo/b.py", expect="refused"),
                end(),
            )
        ]
    }
    client = Recording(allow=lambda call: call.kind != "edit")

    async with (
        served(registry) as url,
        agent_of(tmp_path, script, client) as (connection, _process),
    ):
        session_id = await session_of(connection, url, given)
        answered = await prompting(connection, session_id, text_of(given))

    assert answered.stop_reason == "end_turn"
    assert [c.kind for c in client.asked] == ["execute", "fetch", "other", "read", "edit"]
    located = {c.kind: [loc.path for loc in c.locations or []] for c in client.asked}
    assert located["read"] == ["/repo/a.py"]
    assert located["edit"] == ["/repo/b.py"]
    assert [(o.kind, o.name) for o in client.offered[0]] == [
        ("allow_once", "Allow once"),
        ("reject_once", "Reject once"),
    ]
    for call in client.asked:  # announced first, then asked for by its id
        assert client.log.index(("announced", call.tool_call_id)) < client.log.index(
            ("asked", call.tool_call_id)
        )


async def test_a_hang_step_waits_until_cancelled_and_then_answers_cancelled(
    tmp_path: Path,
) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "structure/Shop/structure.before.0")
    script: Script = {given.message_id: [a_prompt(tool("check"), hang())]}
    client = Recording()

    async with (
        served(registry) as url,
        agent_of(tmp_path, script, client) as (connection, _process),
    ):
        session_id = await session_of(connection, url, given)
        waiting = asyncio.ensure_future(prompting(connection, session_id, text_of(given)))
        await within(client.a_tool_call_ended.wait())  # the step before the hang is done
        assert not waiting.done()
        await connection.cancel(session_id=session_id)
        answered = await waiting

    assert answered.stop_reason == "cancelled"


async def test_a_session_offers_the_model_effort_and_mode_options_and_sets_them(
    tmp_path: Path,
) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "structure/Shop/structure.before.0")
    script: Script = {given.message_id: [a_prompt(end())]}

    async with (
        served(registry) as url,
        agent_of(tmp_path, script, Recording()) as (connection, _process),
    ):
        opened = await opened_of(connection, url, given)
        changed = await within(
            connection.set_config_option(
                config_id="model", session_id=opened.session_id, value="large"
            )
        )

    def values(options: Sequence[Any] | None) -> Mapping[str, tuple[str, list[str]]]:
        return {
            o.id: (o.current_value, [choice.value for choice in o.options]) for o in options or []
        }

    initial = values(opened.config_options)
    assert initial["model"] == ("small", ["small", "large"])
    assert set(initial) == {"model", "effort", "mode"}
    assert values(changed.config_options)["model"] == ("large", ["small", "large"])
