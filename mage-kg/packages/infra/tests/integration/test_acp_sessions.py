"""`AcpSessions`, MAGE's one adapter of a coding agent's sessions, driving the scripted ACP agent
(`python -m mage_infra.testing.acp_agent`) as a real process, with MAGE's MCP server as the
session's tool server."""

import asyncio
import json
import logging
import os
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from mage_infra.agents.sessions import (
    ContextUsageSnapshot,
    ObservedToolCall,
    Prompted,
    ToolServer,
    Usage,
    Wanted,
)
from mage_infra.agents.work import WorkRegistry
from mage_infra.mcp.server import SERVER_NAME
from mage_infra.testing.acp_harness import (
    HOME_VARIABLE,
    a_prompt,
    calls_of,
    homes_in,
    opened,
    piece,
    refuse,
    served,
    sessions_of,
    text_of,
    the_profile,
    unavailable,
    within,
)
from mage_infra.testing.agent_script import (
    LOGIN_FILE,
    LOGIN_SECRET,
    Script,
    ask,
    die,
    end,
    tool,
)

STDERR_LINE = "the scripted agent's own words on stderr"


def exists(path: str | Path) -> bool:
    return Path(path).exists()


async def test_a_session_plays_a_prompt_and_reports_its_usage(tmp_path: Path) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "structure/Shop/structure.before.0")
    script: Script = {given.message_id: [a_prompt(tool("check"), tool("check"), end())]}

    async with served(registry) as url, sessions_of(tmp_path, the_profile(tmp_path, script)) as s:
        session = await opened(s, url, given)
        answered = await within(session.prompt(text_of(given)))
        await within(session.close())

    assert answered == Prompted(
        stop="ended",
        usage=Usage(
            prompts=1,
            tool_calls=2,
            tokens=100,
            cached_tokens=80,
            output_tokens=10,
            fresh_input_tokens=10,
        ),
    )
    assert [c["method"] for c in calls_of(tmp_path)][-1] == "session/close"


async def test_two_sessions_share_one_process(tmp_path: Path) -> None:
    registry = WorkRegistry()
    first = piece(tmp_path, registry, "structure/Shop/structure.before.0")
    second = piece(tmp_path, registry, "structure/Shop/structure.after.0")
    script: Script = {first.message_id: [a_prompt(end())], second.message_id: [a_prompt(end())]}

    async with served(registry) as url, sessions_of(tmp_path, the_profile(tmp_path, script)) as s:
        sessions = [await opened(s, url, first), await opened(s, url, second)]
        answers = await within(
            asyncio.gather(sessions[0].prompt(text_of(first)), sessions[1].prompt(text_of(second)))
        )

    assert [a.stop for a in answers] == ["ended", "ended"]
    assert len(calls_of(tmp_path, "initialize")) == 1
    assert len({c["pid"] for c in calls_of(tmp_path, "session/new")}) == 1
    assert [c["cwd"] for c in calls_of(tmp_path, "session/new")] == [
        str(first.checkout),
        str(second.checkout),
    ]


async def test_ready_opens_one_session_in_an_empty_folder_and_closes_it_with_no_prompt(
    tmp_path: Path,
) -> None:
    async with sessions_of(tmp_path, the_profile(tmp_path, {})) as s:
        await within(s.ready([Wanted(model="large", effort="high", mode="read-only")]))

    assert [c["method"] for c in calls_of(tmp_path)] == [
        "initialize",
        "session/new",
        "session/close",
    ]
    (new,) = calls_of(tmp_path, "session/new")
    assert new["servers"] == []
    assert Path(new["cwd"]).name.startswith("mage-agent-ready-")  # a folder of its own,
    assert not exists(new["cwd"])  # removed after


async def test_the_model_then_the_effort_then_the_mode_are_set_and_their_answers_checked(
    tmp_path: Path,
) -> None:
    registry = WorkRegistry()
    first = piece(tmp_path, registry, "structure/Shop/structure.before.0")
    second = piece(tmp_path, registry, "structure/Shop/structure.after.0")

    async with served(registry) as url, sessions_of(tmp_path, the_profile(tmp_path, {})) as s:
        await opened(s, url, first, Wanted(model="large", effort="high"))
        await opened(s, url, second, Wanted(effort="low", mode="read-only"))

    assert [
        (c["config_id"], c["value"]) for c in calls_of(tmp_path, "session/set_config_option")
    ] == [
        ("model", "large"),
        ("effort", "high"),
        ("mode", "workspace-write"),  # the profile's, when none is wanted
        ("effort", "low"),  # no model wanted: the agent's own default stays
        ("mode", "read-only"),
    ]


async def test_an_answer_that_does_not_take_the_value_set_is_unavailable(tmp_path: Path) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "structure/Shop/structure.before.0")
    profile = the_profile(tmp_path, {}, "--keeps-options")

    async with served(registry) as url, sessions_of(tmp_path, profile) as s:
        reason = await unavailable(opened(s, url, given, Wanted(model="large")))

    assert "did not take the model `large`" in reason


async def test_a_session_is_not_closed_in_an_agent_that_does_not_offer_it(tmp_path: Path) -> None:
    async with sessions_of(tmp_path, the_profile(tmp_path, {}, "--no-close")) as s:
        await within(s.ready([Wanted()]))

    assert [c["method"] for c in calls_of(tmp_path)] == ["initialize", "session/new"]


async def test_a_session_closed_twice_is_closed_once_and_raises_nothing(tmp_path: Path) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "structure/Shop/structure.before.0")

    async with served(registry) as url, sessions_of(tmp_path, the_profile(tmp_path, {})) as s:
        session = await opened(s, url, given)
        await within(session.close())
        await within(session.close())

    assert len(calls_of(tmp_path, "session/close")) == 1


async def test_a_close_the_agent_answers_with_an_error_raises_nothing_and_quotes_nothing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "structure/Shop/structure.before.0")
    profile = the_profile(tmp_path, {}, "--refuses-close")
    caplog.set_level(logging.DEBUG, logger="mage_infra")

    async with served(registry) as url, sessions_of(tmp_path, profile) as s:
        session = await opened(s, url, given)
        await within(session.close())

    assert calls_of(tmp_path, "session/close") != []  # it was asked, and refused
    assert "RequestError" in caplog.text
    assert "own words" not in caplog.text


async def test_an_open_or_a_ready_after_close_is_unavailable_and_starts_nothing(
    tmp_path: Path,
) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "structure/Shop/structure.before.0")

    async with served(registry) as url, sessions_of(tmp_path, the_profile(tmp_path, {})) as s:
        await within(s.ready([Wanted()]))
        await within(s.close())
        reasons = [await unavailable(opened(s, url, given)), await unavailable(s.ready([Wanted()]))]

    assert all("closed" in reason for reason in reasons)
    assert len(calls_of(tmp_path, "initialize")) == 1


async def test_a_command_that_is_not_on_the_path_is_unavailable(tmp_path: Path) -> None:
    profile = replace(the_profile(tmp_path, {}), command=("mage-no-such-agent-acp", "--stdio"))

    async with sessions_of(tmp_path, profile) as s:
        reason = await unavailable(s.ready([Wanted()]))

    assert "`mage-no-such-agent-acp`" in reason
    assert "install" in reason.lower()


@pytest.mark.parametrize(
    "command", [(), ("an-agent\0acp",)], ids=["no command", "a null byte in the command"]
)
async def test_a_command_that_cannot_be_spawned_for_any_reason_is_unavailable(
    tmp_path: Path, command: tuple[str, ...]
) -> None:
    """Not only an `OSError`: whatever the spawn raises is `AgentUnavailable`, with its reason,
    so that the run fails as `agent-unavailable`, never as `turn-failed`."""
    profile = replace(the_profile(tmp_path, {}), command=command)

    async with sessions_of(tmp_path, profile) as s:
        reason = await unavailable(s.ready([Wanted()]))

    assert "could not start the agent scripted" in reason
    assert "MAGE_AGENT_COMMAND" in reason


async def test_a_model_the_agent_does_not_offer_is_unavailable_and_the_reason_lists_its_models(
    tmp_path: Path,
) -> None:
    profile = the_profile(tmp_path, {}, "--stderr", STDERR_LINE)

    async with sessions_of(tmp_path, profile) as s:
        reason = await unavailable(s.ready([Wanted(model="small"), Wanted(model="huge")]))

    assert "model `huge`" in reason
    assert "small, large" in reason
    assert STDERR_LINE not in reason


async def test_an_agent_that_asks_to_be_signed_in_is_unavailable_and_the_reason_says_sign_in(
    tmp_path: Path,
) -> None:
    profile = the_profile(tmp_path, {}, "--auth-required", "--stderr", STDERR_LINE)

    async with sessions_of(tmp_path, profile) as s:
        reason = await unavailable(s.ready([Wanted()]))

    assert "sign in to the agent scripted" in reason.lower()
    assert STDERR_LINE not in reason
    assert "Authentication required" not in reason  # the agent's own words


async def test_a_setting_the_agents_record_has_no_option_for_is_unavailable(
    tmp_path: Path,
) -> None:
    profile = replace(the_profile(tmp_path, {}), effort_option=None)

    async with sessions_of(tmp_path, profile) as s:
        reason = await unavailable(s.ready([Wanted(effort="high")]))

    assert "no setting for the effort" in reason


async def test_a_command_that_is_no_acp_agent_is_unavailable(tmp_path: Path) -> None:
    profile = replace(the_profile(tmp_path, {}), command=(sys.executable, "-c", "print('hi')"))

    async with sessions_of(tmp_path, profile) as s:
        reason = await unavailable(s.ready([Wanted()]))

    assert "could not start" in reason
    assert "hi" not in reason.split()


async def test_a_session_the_agent_cannot_open_is_unavailable(tmp_path: Path) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "structure/Shop/structure.before.0")
    broken = ToolServer(name=SERVER_NAME, command=("mage-no-such-mcp-server",), env={})

    async with sessions_of(tmp_path, the_profile(tmp_path, {})) as s:
        reason = await unavailable(
            s.open(cwd=given.checkout, tools=broken, wanted=Wanted(), permit=refuse)
        )

    assert "could not open a session" in reason
    assert "mage-no-such-mcp-server" not in reason  # the agent's own words name it


@pytest.mark.parametrize("flags", [(), ("--allow-only",)], ids=["reject once", "cancelled"])
async def test_every_permission_request_is_refused(tmp_path: Path, flags: tuple[str, ...]) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "structure/Shop/structure.before.0")
    script: Script = {given.message_id: [a_prompt(ask("shell", "ls", expect="refused"), end())]}

    async with (
        served(registry) as url,
        sessions_of(tmp_path, the_profile(tmp_path, script, *flags)) as s,
    ):
        session = await opened(s, url, given)
        answered = await within(session.prompt(text_of(given)))

    assert answered.stop == "ended"  # the step's expectation, `refused`, was met
    assert answered.usage.tool_calls == 1


async def test_a_client_method_it_does_not_have_is_answered_method_not_found_and_logged_once(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="mage_infra.agents.acp_client")

    async with sessions_of(tmp_path, the_profile(tmp_path, {}, "--ask-client")) as s:
        await within(s.ready([Wanted()]))
        await within(s.ready([Wanted()]))

    assert [c["error"] for c in calls_of(tmp_path, "fs/read_text_file")] == [-32601, -32601]
    assert len([r for r in caplog.records if "fs/read_text_file" in r.getMessage()]) == 1


async def test_an_exited_process_is_started_again_once(tmp_path: Path) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "structure/Shop/structure.before.0")
    script: Script = {given.message_id: [a_prompt(die(3))]}  # each process dies on it

    async with served(registry) as url, sessions_of(tmp_path, the_profile(tmp_path, script)) as s:
        first = await opened(s, url, given)
        await unavailable(first.prompt(text_of(given)))
        await within(first.close())  # a session of an ended process closes quietly
        second = await opened(s, url, given)  # a new process
        await unavailable(second.prompt(text_of(given)))
        reason = await unavailable(opened(s, url, given))

    assert len({c["pid"] for c in calls_of(tmp_path, "initialize")}) == 2
    assert "ended twice in a row" in reason
    assert "signed in" in reason  # what a person can do


async def test_ready_starts_the_agent_again_after_it_was_given_up(tmp_path: Path) -> None:
    """A new run asks afresh: `ready` counts the starts in a row from nothing."""
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "structure/Shop/structure.before.0")
    script: Script = {given.message_id: [a_prompt(die(3))]}  # each process dies on it

    async with served(registry) as url, sessions_of(tmp_path, the_profile(tmp_path, script)) as s:
        for _ in range(2):
            session = await opened(s, url, given)
            await unavailable(session.prompt(text_of(given)))
        await unavailable(opened(s, url, given))  # given up
        await within(s.ready([Wanted()]))

    assert len({c["pid"] for c in calls_of(tmp_path, "initialize")}) == 3


async def test_no_sign_in_call_is_made_without_the_dev_home(
    tmp_path: Path, temp_folder: Path
) -> None:
    async with sessions_of(tmp_path, the_profile(tmp_path, {})) as s:
        await within(s.ready([Wanted()]))

    assert calls_of(tmp_path, "authenticate") == []
    assert [c["home"] for c in calls_of(tmp_path, "initialize")] == [None]
    assert homes_in(temp_folder) == []


async def test_the_dev_home_is_signed_in_once_and_removed_at_close(
    tmp_path: Path, temp_folder: Path
) -> None:
    async with sessions_of(tmp_path, the_profile(tmp_path, {}), dev_home=True) as s:
        await within(s.ready([Wanted()]))
        await within(s.ready([Wanted()]))
        (home,) = [c["home"] for c in calls_of(tmp_path, "initialize")]
        there = exists(home)

    assert there
    assert Path(home).parent == temp_folder
    assert Path(home).name.startswith("mage-agent-home-")
    assert [c["method_id"] for c in calls_of(tmp_path, "authenticate")] == ["api-key"]
    assert [c["method"] for c in calls_of(tmp_path)][:2] == ["initialize", "authenticate"]
    assert not exists(home)


async def test_a_dev_sign_in_that_landed_in_the_dev_home_is_taken(
    tmp_path: Path, temp_folder: Path
) -> None:
    async with sessions_of(tmp_path, the_profile(tmp_path, {}), dev_home=True) as s:
        await within(s.ready([Wanted()]))
        (home,) = [c["home"] for c in calls_of(tmp_path, "initialize")]
        signed_in = (Path(home) / LOGIN_FILE).is_file()

    assert signed_in
    assert len(calls_of(tmp_path, "session/new")) == 1


async def test_a_dev_sign_in_that_did_not_land_in_the_dev_home_ends_the_agent_at_once(
    tmp_path: Path, temp_folder: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """An agent that did not use the settings folder it was given may have written the login
    into the user's own: it is ended before any session, and the reason says both. Nothing reads
    or prints a login file."""
    caplog.set_level(logging.DEBUG)
    profile = the_profile(tmp_path, {}, "--signs-in-elsewhere")

    async with sessions_of(tmp_path, profile, dev_home=True) as s:
        reason = await unavailable(s.ready([Wanted()]))
        homes = homes_in(temp_folder)

    assert "did not use the settings folder" in reason
    assert "your own" in reason
    assert calls_of(tmp_path, "session/new") == []
    assert homes == []
    assert LOGIN_SECRET not in reason + caplog.text


async def test_the_agent_sees_no_variable_of_mages_own_and_the_dev_homes_key_and_folder(
    tmp_path: Path, temp_folder: Path
) -> None:
    """What the engine's own environment holds under `--reload` (its token, its port, its data
    folder) never reaches the agent; `MAGE_INTERNAL_SESSION="1"` is injected after stripping
    parent `MAGE_*` variables, and the key the dev home signs in with and its folder reach it."""
    env = {
        "PATH": os.environ["PATH"],
        "MAGE_ENGINE_TOKEN": "the-engines-token",
        "MAGE_PORT": "4100",
        "MAGE_DATA_DIR": str(tmp_path / "data"),
        "MAGE_INTERNAL_SESSION": "0",
        "THE_AGENTS_KEY": "a-key",
    }

    async with sessions_of(tmp_path, the_profile(tmp_path, {}), dev_home=True, env=env) as s:
        await within(s.ready([Wanted()]))

    (seen,) = [c["variables"] for c in calls_of(tmp_path, "initialize")]
    assert [name for name in seen if name.startswith("MAGE_")] == ["MAGE_INTERNAL_SESSION"]
    assert {"PATH", "THE_AGENTS_KEY", HOME_VARIABLE} <= set(seen)


async def test_regular_session_without_dev_home_receives_mage_internal_session_marker(
    tmp_path: Path,
) -> None:
    env = {"PATH": os.environ["PATH"], "MAGE_ENGINE_TOKEN": "secret-token"}

    async with sessions_of(tmp_path, the_profile(tmp_path, {}), dev_home=False, env=env) as s:
        await within(s.ready([Wanted()]))

    (seen,) = [c["variables"] for c in calls_of(tmp_path, "initialize")]
    assert [name for name in seen if name.startswith("MAGE_")] == ["MAGE_INTERNAL_SESSION"]


async def test_a_dev_home_left_behind_is_removed_at_the_next_start(
    tmp_path: Path, temp_folder: Path
) -> None:
    left = temp_folder / "mage-agent-home-left"
    left.mkdir()
    (left / "auth.json").write_text("{}")
    other = temp_folder / "another-folder"
    other.mkdir()

    async with sessions_of(tmp_path, the_profile(tmp_path, {}), dev_home=True) as s:
        await within(s.ready([Wanted()]))
        gone = not exists(left)

    assert gone
    assert exists(other)


async def test_a_dev_home_for_an_agent_with_no_settings_variable_is_unavailable(
    tmp_path: Path, temp_folder: Path
) -> None:
    profile = replace(the_profile(tmp_path, {}), dev_home_variable=None)

    async with sessions_of(tmp_path, profile, dev_home=True) as s:
        reason = await unavailable(s.ready([Wanted()]))

    assert "no settings folder" in reason
    assert calls_of(tmp_path) == []  # nothing was started, so nothing was signed in


async def test_open_forwards_additional_directories_when_agent_supports_them(
    tmp_path: Path,
) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "structure/Shop/structure.before.0")
    extra_one = tmp_path / "extra-one"
    extra_two = tmp_path / "extra-two"

    async with served(registry) as url, sessions_of(tmp_path, the_profile(tmp_path, {})) as s:
        await within(s.ready([Wanted()]))
        await opened(s, url, given)
        await opened(s, url, given, additional_directories=(extra_one, extra_two))

    ready_call, empty_open, with_extras = calls_of(tmp_path, "session/new")
    assert ready_call["additional_directories"] is None
    assert empty_open["additional_directories"] is None
    assert with_extras["additional_directories"] == [str(extra_one), str(extra_two)]


async def test_open_omits_additional_directories_when_agent_does_not_support_them(
    tmp_path: Path,
) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "structure/Shop/structure.before.0")
    extra = tmp_path / "extra"
    profile = the_profile(tmp_path, {}, "--no-additional-directories")

    async with served(registry) as url, sessions_of(tmp_path, profile) as s:
        await opened(s, url, given, additional_directories=(extra,))

    (opened_call,) = calls_of(tmp_path, "session/new")
    assert opened_call["additional_directories"] is None


class _AcpObserver:
    def __init__(self) -> None:
        self.tool_calls: list[ObservedToolCall] = []
        self.usage_updates: list[ContextUsageSnapshot] = []

    def on_tool_call(self, event: ObservedToolCall) -> None:
        self.tool_calls.append(event)

    def on_usage_update(self, snapshot: ContextUsageSnapshot) -> None:
        self.usage_updates.append(snapshot)


async def test_acp_observer_captures_deduplicated_calls_and_usage_updates(tmp_path: Path) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "structure/Shop/structure.before.0")
    (given.checkout / "a.txt").write_text("hi")
    script: Script = {
        given.message_id: [
            a_prompt(
                tool("check"),
                ask("read", str(given.checkout / "a.txt"), expect="allowed"),
                end(),
            )
        ]
    }
    observer = _AcpObserver()
    profile = the_profile(
        tmp_path,
        script,
        "--duplicate-tool-updates",
        "--usage-update",
        json.dumps({"used": 512, "size": 4096, "cost": {"amount": 0.03, "currency": "USD"}}),
    )

    def allow_read_in_checkout(asked: object) -> bool:
        return True

    async with served(registry) as url, sessions_of(tmp_path, profile) as s:
        session = await opened(s, url, given, permit=allow_read_in_checkout, observer=observer)
        await within(session.prompt(text_of(given)))

    assert len(observer.usage_updates) == 1
    assert observer.usage_updates[0].used == 512
    assert observer.usage_updates[0].size == 4096
    assert observer.usage_updates[0].cost_amount == 0.03
    assert observer.usage_updates[0].cost_currency == "USD"
    assert [(e.server, e.tool_name, e.status) for e in observer.tool_calls] == [
        ("mage", "check", "completed"),
        ("agent", "read", "completed"),
    ]
    assert observer.tool_calls[1].locations == (str(given.checkout / "a.txt"),)


@pytest.mark.parametrize(
    ("raw_usage", "expected"),
    [
        (
            "none",
            Usage(
                prompts=1,
                tool_calls=0,
                tokens=None,
                cached_tokens=None,
                output_tokens=None,
                fresh_input_tokens=None,
            ),
        ),
        (
            json.dumps(
                {"total_tokens": 0, "input_tokens": 0, "output_tokens": 0, "cached_read_tokens": 0}
            ),
            Usage(
                prompts=1,
                tool_calls=0,
                tokens=0,
                cached_tokens=0,
                output_tokens=0,
                fresh_input_tokens=0,
            ),
        ),
        (
            json.dumps(
                {
                    "total_tokens": 50,
                    "input_tokens": 40,
                    "output_tokens": 10,
                    "cached_read_tokens": None,
                }
            ),
            Usage(
                prompts=1,
                tool_calls=0,
                tokens=50,
                cached_tokens=None,
                output_tokens=10,
                fresh_input_tokens=None,
            ),
        ),
    ],
    ids=["none-usage", "all-zeros", "missing-cached-read"],
)
async def test_acp_usage_preserves_none_vs_zero_distinctly(
    tmp_path: Path, raw_usage: str, expected: Usage
) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "structure/Shop/structure.before.0")
    script: Script = {given.message_id: [a_prompt(end())]}
    profile = the_profile(tmp_path, script, "--usage", raw_usage)

    async with served(registry) as url, sessions_of(tmp_path, profile) as s:
        session = await opened(s, url, given)
        answered = await within(session.prompt(text_of(given)))

    assert answered.usage == expected
