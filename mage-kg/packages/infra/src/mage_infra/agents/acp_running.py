"""A coding agent's process under ACP, for `AcpSessions`: started in a process group of its own
and initialized (`start`), then ended once, to its end (`stop`).

A regular run makes no sign-in call and sets no settings folder: the agent runs as the user has
set it up. With `dev_home` (the dev script's smoke tests only) the process gets a settings
folder of MAGE's own (`dev_home`), signed in once with the profile's `dev_auth_method` after
`initialize`, and removed when the process ends."""

import asyncio
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from acp import PROTOCOL_VERSION
from acp.client.connection import ClientSideConnection
from acp.interfaces import Client
from acp.schema import ClientCapabilities, Implementation

from mage_infra.agents.acp_answers import additional_directories, closes_sessions
from mage_infra.agents.acp_client import AcpClient
from mage_infra.agents.acp_process import Deadlines, end, kill_group, spawn
from mage_infra.agents.dev_home import fresh_home, remove_home
from mage_infra.agents.profiles import AgentProfile
from mage_infra.agents.sessions import AgentUnavailable

__all__ = ["Running", "kill", "start", "stop"]

logger = logging.getLogger(__name__)

OWN_PREFIX = "MAGE_"
"""MAGE's own variables (the engine's token under `--reload`, its port, its data folder): never
in an agent's environment. What a session's tools need reaches them through the session's own
tool server (`ToolServer.env`), not through the agent."""


def _not_mages_own(env: Mapping[str, str]) -> dict[str, str]:
    return {name: value for name, value in env.items() if not name.startswith(OWN_PREFIX)}


@dataclass(eq=False)  # one process, known by itself
class Running:
    """The agent's process, its connection and, with the dev home, its settings folder; `live`
    holds it, with the other processes of its adapter, until its ending has ended."""

    process: asyncio.subprocess.Process
    connection: ClientSideConnection
    client: AcpClient
    home: Path | None
    live: set[Running]
    closes: bool = False  # whether the agent offers `session/close`
    supports_additional_directories: bool = False
    ending: asyncio.Task[None] | None = None  # once it is being ended (`stop`, `kill`)

    @property
    def alive(self) -> bool:
        return self.ending is None and self.process.returncode is None


async def start(
    profile: AgentProfile,
    env: Mapping[str, str],
    *,
    dev_home: bool,
    deadlines: Deadlines,
    logged: set[str],
    live: set[Running],
) -> Running:
    """The agent's process, started with `env` but MAGE's own variables (`OWN_PREFIX`), with
    `MAGE_INTERNAL_SESSION="1"` injected right before spawn (and the dev home's variable with
    `dev_home`), once it has answered `initialize`, and the sign-in with the dev home, within
    `start_s`. A start that fails is `AgentUnavailable`; one that fails or is cancelled leaves no
    process and no settings folder. `logged` holds the client methods logged as missing, for
    every process of one adapter; `live` holds its processes from their spawn to the end of their
    ending, so that a `kill` reaches one still starting too."""
    name, command = profile.name, profile.command
    home: Path | None = None
    added: dict[str, str] = {"MAGE_INTERNAL_SESSION": "1"}
    if dev_home:
        variable, home = fresh_home(profile)
        added[variable] = str(home)
    try:
        process = await spawn(command, {**_not_mages_own(env), **added})
    except Exception as error:  # not only `OSError`: an empty command, a null byte in it
        logger.warning("the agent %s could not be started: %s", name, type(error).__name__)
        remove_home(home)
        raise AgentUnavailable(_not_spawned(name, command, error)) from None
    assert process.stdin is not None  # both are pipes (`acp_process.spawn`)
    assert process.stdout is not None
    client = AcpClient(name, logged)
    connection = ClientSideConnection(
        cast(Client, client), process.stdin, process.stdout, use_unstable_protocol=True
    )
    running = Running(process, connection, client, home, live)
    live.add(running)
    start_s = deadlines.start_s
    try:
        async with asyncio.timeout(start_s):
            initialized = await connection.initialize(
                protocol_version=PROTOCOL_VERSION,
                client_capabilities=ClientCapabilities(),
                client_info=Implementation(name="mage", version="0"),
            )
            if home is not None and profile.dev_auth_method is not None:
                await connection.authenticate(method_id=profile.dev_auth_method)
    except BaseException as error:
        await stop(running, deadlines)  # a cancelled start leaves no process either
        if not isinstance(error, Exception):
            raise
        logger.warning("the agent %s did not start: %s", name, type(error).__name__)
        timed_out = isinstance(error, TimeoutError)
        did_not = f"answer within {start_s:g} s" if timed_out else "answer as an ACP agent"
        raise AgentUnavailable(
            f"MAGE could not start the agent {name}: it did not {did_not}. Check that "
            f"`{command[0]}` is its ACP command, and look at the agent's own log."
        ) from None
    if home is not None and not _signed_in_there(profile, home):
        logger.warning("the agent %s did not sign in in the settings folder it was given", name)
        kill(running, deadlines)  # at once: it may be signed in as the user
        await stop(running, deadlines)
        raise AgentUnavailable(
            f"MAGE ended the agent {name}: its sign-in left no `{profile.dev_login_file}` in the "
            f"settings folder MAGE gave it ({profile.dev_home_variable}), so it did not use the "
            "settings folder it was given, and it may have written the login into your own "
            f"settings folder of {name}. Look there before you start again."
        )
    running.closes = closes_sessions(initialized)
    running.supports_additional_directories = additional_directories(initialized)
    return running


def _signed_in_there(profile: AgentProfile, home: Path) -> bool:
    """Whether the dev home holds the login file the profile names; never what it holds. With no
    sign-in, or no file named, there is nothing to look for."""
    if profile.dev_auth_method is None or profile.dev_login_file is None:
        return True
    return (home / profile.dev_login_file).is_file()


def _not_spawned(name: str, command: tuple[str, ...], error: Exception) -> str:
    if not command:
        return (
            f"MAGE could not start the agent {name}: it was given no command. Give MAGE its ACP "
            "command (MAGE_AGENT_COMMAND)."
        )
    if isinstance(error, OSError):
        return (
            f"MAGE could not start the agent {name}: its command `{command[0]}` could not be "
            "run. Install the agent, or give MAGE its ACP command (MAGE_AGENT_COMMAND)."
        )
    return (
        f"MAGE could not start the agent {name}: its command could not be run "
        f"({type(error).__name__}). Give MAGE its ACP command (MAGE_AGENT_COMMAND)."
    )


async def stop(running: Running, deadlines: Deadlines) -> None:
    """Closes the connection, which settles every request still waiting for an answer, ends the
    process with its group (`acp_process.end`), and removes its settings folder: once, in a task
    of its own that every caller waits for to its end, a cancelled caller too, before its
    cancellation goes on; so a cancel never leaves the process, its group or its folder behind."""
    await _to_its_end(_ending(running, deadlines))


def kill(running: Running, deadlines: Deadlines) -> asyncio.Task[None]:
    """Kills the process's group at once (SIGKILL, with no step before it, as at the engine's
    stop, when nothing is owed to the agent), and returns the task of its ending, which then
    finds it killed and clears the rest (its connection, its settings folder), as `stop`'s does:
    the one already under way, if there is one. The caller bounds its own wait for it."""
    if running.ending is None or not running.ending.done():
        kill_group(running.process)
    return _ending(running, deadlines)


def _ending(running: Running, deadlines: Deadlines) -> asyncio.Task[None]:
    """The task of the process's ending, made once; once it has ended, `live` lets the process
    go, and its error, if any, counts as seen (a `stop` raises it)."""
    if running.ending is None:
        ending = asyncio.create_task(_ended(running, deadlines))
        ending.add_done_callback(lambda done: _forget(running, done))
        running.ending = ending
    return running.ending


def _forget(running: Running, ended: asyncio.Task[None]) -> None:
    running.live.discard(running)
    error = None if ended.cancelled() else ended.exception()
    if error is not None:
        logger.warning("the ending of the agent's process raised %s", type(error).__name__)


async def _ended(running: Running, deadlines: Deadlines) -> None:
    try:
        await running.connection.close()
    finally:
        try:
            await end(running.process, deadlines)
        finally:
            remove_home(running.home)


async def _to_its_end(task: asyncio.Task[None]) -> None:
    """Waits for `task` to end, even when the caller is cancelled meanwhile: the cancellation is
    raised once `task` has ended."""
    cancelled: asyncio.CancelledError | None = None
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError as error:
            cancelled = error
    if cancelled is not None:
        raise cancelled
    task.result()
