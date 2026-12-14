"""MAGE's one adapter of a coding agent's sessions (`AgentSessions`), over ACP.

One process of the agent serves every session (`acp_running`). It is started on the first
`ready` or `open`, in a process group of its own and with the environment it is given but MAGE's
own variables (`acp_running.OWN_PREFIX`, `acp_process`), and started again whenever it has
ended, but for a third start in a row with no prompt answered between them (a crash loop),
which is given up on until the next `ready`; calls at once wait for one start. Each wait on it
has a deadline (`Deadlines`): its start, and each request and each send
(`AcpSessions.answered`), but a prompt, which its caller bounds by cancelling it. An agent that
does not answer in time is ended, which also frees a send it has stopped reading. Its standard
error goes nowhere: what the agent prints there may hold a secret, so no reason and no log line
quotes it, nor any error the agent answers with.

A session answers the agent's permission requests from the tool calls it kept and the `permit`
it was opened with (`acp_client`). A prompt's error is a `RateLimit` when it holds one of the
profile's `rate_limit_marks`, and `AgentUnavailable` otherwise. Only a broken connection (a
`ConnectionError`) and a deadline the agent did not meet end the process with its group, which
every session shares; the next `ready` or `open` starts another. Any other error fails its own
call alone. With `dev_home` (the dev script's smoke tests only), each process gets a settings
folder of MAGE's own (`acp_running`)."""

import asyncio
import logging
import shutil
import tempfile
from collections.abc import Awaitable, Mapping, Sequence
from pathlib import Path
from typing import Any, cast

from acp import RequestError
from acp.schema import EnvVariable, McpServerStdio, NewSessionResponse, TextContentBlock
from acp.schema import Usage as AcpUsage

from mage_infra.agents.acp_answers import (
    STOPS,
    Options,
    current,
    described,
    holds_a_mark,
    offered,
)
from mage_infra.agents.acp_client import Permit, SessionCalls
from mage_infra.agents.acp_process import Deadlines
from mage_infra.agents.acp_running import Running, kill, start, stop
from mage_infra.agents.profiles import AgentProfile
from mage_infra.agents.session_options import check_offered, not_set, not_taken, settings_of
from mage_infra.agents.sessions import (
    AgentUnavailable,
    Asked,
    Prompted,
    RateLimit,
    Session,
    SessionObserver,
    ToolServer,
    Usage,
    Wanted,
)

__all__ = ["AcpSessions"]

logger = logging.getLogger(__name__)

AUTH_REQUIRED = -32000  # ACP's error code for "authentication required"
READY_PREFIX = "mage-agent-ready-"


class AcpSession:
    """One session of the agent's process (`Session`). Its tool calls and the answers to its
    permission requests are its `SessionCalls`, decided by `permit`."""

    def __init__(
        self,
        owner: AcpSessions,
        running: Running,
        session_id: str,
        permit: Permit,
        *,
        tools_name: str | None = None,
        observer: SessionObserver | None = None,
    ) -> None:
        self._owner = owner
        self._running = running
        self._id = session_id
        self._calls = SessionCalls(
            permit,
            session_id=session_id,
            tools_name=tools_name,
            observer=observer,
        )
        self._prompting: asyncio.Future[Any] | None = None
        self._closed = False
        running.client.sessions[session_id] = self._calls

    async def prompt(self, text: str) -> Prompted:
        self._calls.started = 0  # the tool calls of this prompt
        prompting = asyncio.ensure_future(
            self._running.connection.prompt(
                session_id=self._id, prompt=[TextContentBlock(type="text", text=text)]
            )
        )
        self._prompting = prompting
        try:
            answer = await prompting
        except asyncio.CancelledError:
            if _cancelled_by_its_caller():
                raise
            raise self._owner.prompt_cut() from None  # its send, once its process was ended
        except Exception as error:
            raise await self._owner.prompt_failed(self._running, error) from None
        self._owner.prompt_answered(self._running)
        return Prompted(stop=STOPS[answer.stop_reason], usage=self._usage(answer.usage))

    def _usage(self, reported: AcpUsage | None) -> Usage:
        if reported is None:
            return Usage(prompts=1, tool_calls=self._calls.started)
        tokens = cast("int | None", reported.total_tokens)
        cached_tokens = reported.cached_read_tokens
        output_tokens = cast("int | None", reported.output_tokens)
        input_tokens = cast("int | None", reported.input_tokens)
        fresh_input_tokens = (
            None
            if input_tokens is None or cached_tokens is None
            else max(0, input_tokens - cached_tokens)
        )
        return Usage(
            prompts=1,
            tool_calls=self._calls.started,
            tokens=tokens,
            cached_tokens=cached_tokens,
            output_tokens=output_tokens,
            fresh_input_tokens=fresh_input_tokens,
        )

    async def cancel(self) -> None:
        """Returns once the prompt has settled (`AcpSessions.cancelled`)."""
        prompting = self._prompting
        if prompting is not None and not prompting.done():
            await self._owner.cancelled(self._running, self._id, prompting)

    async def close(self) -> None:
        """Closes the session once, and never raises: what the agent answers with, or a deadline
        it did not meet, is logged by its class alone, so that it cannot replace the error a
        caller cleans up after, nor bring the agent's words into a log. A broken connection ends
        the process, as at `open` (`AcpSessions.ended_if_broken`)."""
        if self._closed:
            return
        self._closed = True
        running = self._running
        running.client.sessions.pop(self._id, None)
        if not (running.closes and running.alive):
            return
        closing = running.connection.close_session(session_id=self._id)
        try:
            await self._owner.answered(running, "close a session", closing)
        except AgentUnavailable:
            pass  # its process was ended, and that was logged
        except Exception as error:
            name = self._owner.name
            logger.warning(
                "a session of the agent %s was not closed: %s", name, type(error).__name__
            )
            await self._owner.ended_if_broken(running, error)


def _stopped_answering(name: str) -> AgentUnavailable:
    return AgentUnavailable(
        f"The agent {name} stopped answering during a piece of work, and its process was ended. "
        "Look at the agent's own log, then start again."
    )


def _cancelled_by_its_caller() -> bool:
    """Whether the task that runs this is being cancelled, rather than a future it awaits."""
    task = asyncio.current_task()
    return task is not None and task.cancelling() > 0


async def _settled_once_ended(prompting: asyncio.Future[Any]) -> None:
    """Waits for a prompt whose process was ended. Closing the connection settles a prompt that
    waits for its answer, and the end of the process one blocked in its send, unless a process
    outside the agent's group holds the agent's input: so a prompt not settled by then is
    cancelled, and the wait is bounded."""
    if not prompting.done():
        prompting.cancel()
    await asyncio.wait({prompting})


def _refuse_all(_asked: Asked) -> bool:
    return False


class AcpSessions:
    """A coding agent's sessions over ACP (`AgentSessions`), for one agent's record. `env` is the
    environment the agent's process is started with, less MAGE's own variables (`MAGE_*`); it is
    never logged nor quoted."""

    def __init__(
        self,
        profile: AgentProfile,
        *,
        env: Mapping[str, str],
        dev_home: bool = False,
        deadlines: Deadlines = Deadlines(),  # noqa: B008 - frozen, so one default is safe
    ) -> None:
        self._profile = profile
        self._env = dict(env)
        self._dev_home = dev_home
        self._deadlines = deadlines
        self._running: Running | None = None
        self._live: set[Running] = set()  # every process from its spawn to its ending's end
        self._starting = asyncio.Lock()  # one start (or restart) at a time
        self._starts = 0  # in a row, with no prompt answered between them
        self._closed = False
        self._logged: set[str] = set()  # the client methods logged as missing

    @property
    def name(self) -> str:
        """The agent's name, as its record gives it."""
        return self._profile.name

    @property
    def profile(self) -> AgentProfile:
        """The agent's record."""
        return self._profile

    async def ready(self, wanted: Sequence[Wanted]) -> None:
        """Opens one session in an empty folder of its own, checks that the agent offers every
        value wanted, and closes it; no prompt is sent. A new run asks afresh: the starts in a row
        are counted from nothing."""
        self._starts = 0
        running = await self._started()
        folder = Path(tempfile.mkdtemp(prefix=READY_PREFIX))
        try:
            opened = await self._new_session(running, folder, [])
            session = AcpSession(self, running, opened.session_id, _refuse_all)
            try:
                values = offered(opened.config_options)
                for one in wanted:
                    check_offered(self._profile.name, values, settings_of(self._profile, one))
            finally:
                await session.close()
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    async def open(
        self,
        *,
        cwd: Path,
        tools: ToolServer,
        wanted: Wanted,
        permit: Permit,
        additional_directories: Sequence[Path] = (),
        observer: SessionObserver | None = None,
    ) -> Session:
        running = await self._started()
        server = McpServerStdio(
            name=tools.name,
            command=tools.command[0],
            args=list(tools.command[1:]),
            env=[EnvVariable(name=name, value=value) for name, value in tools.env.items()],
        )
        opened = await self._new_session(
            running, cwd, [server], additional_directories=additional_directories
        )
        session = AcpSession(
            self,
            running,
            opened.session_id,
            permit,
            tools_name=tools.name,
            observer=observer,
        )
        try:
            await self._configure(running, opened.session_id, opened.config_options, wanted)
        except BaseException:
            await session.close()
            raise
        return session

    async def close(self) -> None:
        """Kills every process of the agent at once, for good, and returns within `killed_s`: an
        `open` or a `ready` after it is `AgentUnavailable`, and starts nothing. It is the engine's
        stop, after its jobs have stopped, so nothing is owed to the agent: no step comes before
        the kill (not the end of its input, nor SIGTERM: `stop`), every process is killed
        together, one still starting or already being ended too, and no lock is waited for.
        What of a process outlives the bound (its pipes held outside its group) is logged, and
        ends in the background; a kill that raises is logged and keeps no other from being
        killed. It may be called again."""
        self._closed = True
        self._running = None
        endings: list[asyncio.Task[None]] = []
        for running in list(self._live):
            try:
                endings.append(kill(running, self._deadlines))
            except Exception as error:  # never keeps the others from being killed
                logger.warning(
                    "a process of the agent %s could not be killed: %s",
                    self._profile.name,
                    type(error).__name__,
                )
        if not endings:
            return
        _, late = await asyncio.wait(endings, timeout=self._deadlines.killed_s)
        if late:
            logger.warning(
                "%d process(es) of the agent %s had not ended %g s after they were killed",
                len(late),
                self._profile.name,
                self._deadlines.killed_s,
            )

    async def prompt_failed(self, running: Running, error: Exception) -> Exception:
        """What a prompt's error is raised as, with words that quote nothing of the agent's: an
        error the agent answered that holds a mark of the profile's `rate_limit_marks` is a
        `RateLimit`; one that holds a mark of its `quota_marks` (checked first) is an
        `AgentUnavailable` that says the account is out of quota; any other is
        `AgentUnavailable`. A broken connection also ends the process (`ended_if_broken`); an
        answer MAGE cannot read (a stop reason ACP does not have, which the library refuses as it
        reads it) fails that prompt alone."""
        name = self._profile.name
        if isinstance(error, RequestError) and holds_a_mark(error, self._profile.quota_marks):
            logger.warning("a prompt of the agent %s met its quota: %s", name, described(error))
            return AgentUnavailable(
                f"The agent {name}'s account is out of quota, so it took no work. Check the plan "
                "and billing of the account the agent is signed in with, then start again."
            )
        if isinstance(error, RequestError) and holds_a_mark(error, self._profile.rate_limit_marks):
            logger.warning(
                "a prompt of the agent %s met its rate limit: %s", name, described(error)
            )
            return RateLimit(f"The agent {name} met its rate limit.")
        if isinstance(error, RequestError):
            logger.warning("a prompt of the agent %s failed: %s", name, described(error))
            return AgentUnavailable(
                f"The agent {name} answered a piece of work with an error (code {error.code}). "
                "Look at the engine's log for what it said, then start again."
            )
        logger.warning("a prompt of the agent %s failed: %s", name, type(error).__name__)
        if await self.ended_if_broken(running, error):
            return _stopped_answering(name)
        return AgentUnavailable(
            f"The agent {name} answered a piece of work in a form MAGE cannot read. Look at the "
            "agent's own log, then start again."
        )

    def prompt_cut(self) -> AgentUnavailable:
        """What a prompt whose send MAGE cancelled once it had ended the process
        (`_settled_once_ended`) is raised as: as one the ending settled."""
        return _stopped_answering(self._profile.name)

    async def cancelled(
        self, running: Running, session_id: str, prompting: asyncio.Future[Any]
    ) -> None:
        """Asks the agent to cancel the session's prompt, and returns once the prompt has
        settled. A cancel whose send and settling take more than `cancel_s` together, or that the
        connection cannot carry, ends the process and raises `AgentUnavailable`; the prompt has
        settled by then too (`_settled_once_ended`)."""

        async def settled() -> None:
            await running.connection.cancel(session_id=session_id)
            await asyncio.wait({prompting})

        name = self._profile.name
        try:
            await self.answered(
                running, "stop a piece of work", settled(), within_s=self._deadlines.cancel_s
            )
        except AgentUnavailable:  # its process was ended
            await _settled_once_ended(prompting)
            raise
        except Exception as error:
            logger.warning(
                "the agent %s could not be asked to cancel: %s", name, type(error).__name__
            )
            await self.end_process(running)
            await _settled_once_ended(prompting)
            raise AgentUnavailable(
                f"MAGE could not ask the agent {name} to stop a piece of work, and ended its "
                "process. Look at the agent's own log, then start again."
            ) from None

    async def answered[T](
        self, running: Running, doing: str, asked: Awaitable[T], *, within_s: float | None = None
    ) -> T:
        """What the agent answers `asked`, a request or a send to it, within `within_s` (by
        default `answer_s`). Past it the process is ended, which also frees a send the agent no
        longer reads unless a process outside its group holds the agent's input
        (`_settled_once_ended`), and the call is `AgentUnavailable`, worded by what the agent was
        `doing`."""
        seconds = self._deadlines.answer_s if within_s is None else within_s
        try:
            async with asyncio.timeout(seconds):
                return await asked
        except TimeoutError:
            name = self._profile.name
            logger.warning(
                "the agent %s did not %s within %g s: its process is ended", name, doing, seconds
            )
            await self.end_process(running)
            raise AgentUnavailable(
                f"The agent {name} did not {doing} within {seconds:g} s, and MAGE ended its "
                "process. Look at the agent's own log, then start again."
            ) from None

    def prompt_answered(self, running: Running) -> None:
        """A prompt of `running` was answered: if it is the process in use, the starts in a row
        are counted from nothing again."""
        if running is self._running:
            self._starts = 0

    async def end_process(self, running: Running) -> None:
        """Ends `running` with its group, and forgets it if it is still the process in use: the
        next `ready` or `open` starts another."""
        async with self._starting:
            if self._running is running:
                self._running = None
            await stop(running, self._deadlines)

    async def ended_if_broken(self, running: Running, error: Exception) -> bool:
        """Whether `error` means that the connection broke, and if so the process is ended
        (`end_process`) and the next `ready` or `open` starts another. Only a `ConnectionError`
        does: the connection raises one once the agent's input or output has closed, or once it
        was closed itself."""
        broken = isinstance(error, ConnectionError)
        if broken:
            await self.end_process(running)
        return broken

    async def _configure(
        self, running: Running, session_id: str, options: Options, wanted: Wanted
    ) -> None:
        """Sets each value through the session's config options, in order, and checks that the
        agent's answer holds it."""
        name, settings = self._profile.name, settings_of(self._profile, wanted)
        check_offered(name, offered(options), settings)
        for setting in settings:
            assert setting.option is not None  # check_offered refused a setting with no option
            setting_it = running.connection.set_config_option(
                config_id=setting.option, session_id=session_id, value=setting.value
            )
            try:
                answer = await self.answered(running, "set an option", setting_it)
            except AgentUnavailable:
                raise
            except Exception as error:
                logger.warning("the agent %s set no option: %s", name, type(error).__name__)
                await self.ended_if_broken(running, error)
                raise not_set(name, setting) from None
            if current(answer.config_options, setting.option) != setting.value:
                raise not_taken(name, setting)

    async def _new_session(
        self,
        running: Running,
        cwd: Path,
        servers: list[McpServerStdio],
        *,
        additional_directories: Sequence[Path] = (),
    ) -> NewSessionResponse:
        name = self._profile.name
        extra_dirs = (
            [str(path) for path in additional_directories]
            if running.supports_additional_directories and additional_directories
            else None
        )
        opening = running.connection.new_session(
            cwd=str(cwd),
            additional_directories=extra_dirs,
            mcp_servers=list(servers),
        )
        try:
            return await self.answered(running, "open a session", opening)
        except AgentUnavailable:
            raise
        except Exception as error:
            logger.warning("the agent %s opened no session: %s", name, type(error).__name__)
            await self.ended_if_broken(running, error)
            if isinstance(error, RequestError) and error.code == AUTH_REQUIRED:
                raise AgentUnavailable(
                    f"The agent {name} asks to be signed in: sign in to the agent {name} as you "
                    "usually do, outside MAGE, then start again."
                ) from None
            raise AgentUnavailable(
                f"The agent {name} could not open a session. Look at the agent's own log, then "
                "start again."
            ) from None

    async def _started(self) -> Running:
        """The running process: started on the first call, and started again after it ended,
        but for a third start in a row; none once the adapter is closed. Calls at once wait for
        one start."""
        async with self._starting:
            if self._closed:
                raise self._closed_for_good()
            running = self._running
            if running is not None and running.alive:
                return running
            if running is not None:
                self._running = None
                await stop(running, self._deadlines)
            if self._starts >= 2:
                name, command = self._profile.name, self._profile.command[0]
                raise AgentUnavailable(
                    f"The agent {name} ended twice in a row before it answered a piece of work, "
                    f"so MAGE does not start it again. Check that `{command}` runs and is signed "
                    "in outside MAGE, look at the agent's own log, then start again."
                )
            started = await start(
                self._profile,
                self._env,
                dev_home=self._dev_home,
                deadlines=self._deadlines,
                logged=self._logged,
                live=self._live,
            )
            if self._closed:  # closed while it started: killed now, if `close` did not reach it
                kill(started, self._deadlines)
                await stop(started, self._deadlines)
                raise self._closed_for_good()
            self._running = started
            self._starts += 1
            return started

    def _closed_for_good(self) -> AgentUnavailable:
        return AgentUnavailable(
            f"MAGE has closed its sessions of the agent {self._profile.name}, and starts it no "
            "more."
        )
