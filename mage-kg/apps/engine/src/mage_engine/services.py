"""`open_services`: the engine's adapters wired into `IndexPorts`, the `Indexers` and `AppPorts`,
in the start-up order crash recovery depends on.

1. Build, in order: the database, the event feed, the run store, the recorder, the repository
   store, the index record store (`FsIndexStore`), the graph store (`JsonGraphStore`), the SysML
   tool (`OpenSysmlTool`, one helper process, closed after the jobs stop), the index worker
   (`SubprocessIndexWorker`), the watcher, the indexers, the model store (`SqliteModelStore`), the
   agent's sessions (those given, or `agent_sessions_for(settings)`, whose process starts when a
   derivation first needs it; closed after the jobs stop), the DBOS runner, the derivation's ports
   (`DerivePorts`: the run files, `FsRunFiles`, the agent runner, `SessionRunner` over the
   sessions and the work tools `work` reaches, and the TLA+ checker, `spec_checker`, which looks
   for Java and the jar only when a check runs), the derivation's two flows and its `derive` job
   defined on the runner (`derive_flows` over `STAGES` and `RECIPE`, with no `on_finished`: see
   step 4), and the ports. Each `close` is registered on the exit stack as soon as its owner
   exists.
2. Start the DBOS runner, which launches and starts resuming this version's unfinished jobs, a
   derivation's part jobs included.
3. Reconcile MAGE's active runs with their jobs. Job states are read through DBOS, so this
   follows the launch; a job that finishes meanwhile is harmless, because every recorder
   transition is idempotent. Then cancel every job another version left unfinished that the
   reconcile did not reach (its run is gone, as an upgrade's migration may delete it).
4. Follow the endings of derivations (`follow_derive_endings`, a task for the engine's life): it
   starts the derivation a request waited for once the active one has ended and been recorded,
   which a job cannot do for itself.
5. Start the repositories (`start_repositories`): for each, load the graph its index record names
   (a record whose `graph.json` is missing or unreadable is removed, so the repository counts as
   not indexed), then start its indexer, which watches the folder and asks for a fresh index.

Shutdown unwinds in reverse: the follower stops first (no derivation starts while the runner
stops), then the runner (from then on anything a job raises is the stop's doing), then the agent's
sessions (every process of the agent killed at once, within 1 s), then the indexers close (each
worker stopped with its process group and awaited, each watch stopped), then the SysML tool, then
the graph store, then the database.
"""

import asyncio
import logging
import os
import sys
import unicodedata
from collections.abc import AsyncGenerator, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from mage_core.agents import AgentRunner
from mage_core.browse import Place
from mage_core.health import HealthProbe
from mage_core.index.indexers import Indexers, IndexPorts
from mage_core.jobs import JobDefinition
from mage_core.json import JsonValue
from mage_core.modelstore import ModelVersion
from mage_core.recorder import RunRecorder
from mage_core.repositories import Repository, RepositoryId, RepositoryNotFound
from mage_core.runfiles import FrozenIndex, FrozenIndexMismatchError
from mage_core.runs import WORKFLOW_REVISION
from mage_core.sysml import ModelFacts, SysmlInvalid, SysmlProblem
from mage_core.usecases import AppPorts, DriftSummary, follow_derive_endings, reconcile_runs
from mage_core.usecases.repositories import start_repositories
from mage_infra.agents.acp import AcpSessions
from mage_infra.agents.permissions import permit
from mage_infra.agents.piece import RunnerSettings
from mage_infra.agents.profiles import AgentProfile, profile_for
from mage_infra.agents.runner import SessionRunner, steps_for
from mage_infra.agents.sessions import AgentSessions, ToolServer, Wanted
from mage_infra.agents.work import WorkRegistry
from mage_infra.db.migrate import head_revision
from mage_infra.db.probe import SqliteDatabaseProbe
from mage_infra.db.sqlite import open_sqlite
from mage_infra.events.feed import InProcessEventFeed
from mage_infra.fs.browser import FsDirectoryBrowser
from mage_infra.fs.layout import FsRepositoryFolders, RepoMageLayout, WorkLayout
from mage_infra.fs.reading import FsFileReader
from mage_infra.fs.watching import WatchfilesWatcher
from mage_infra.index.graph_store import JsonGraphStore
from mage_infra.index.store import FsIndexStore
from mage_infra.index.subprocess import SubprocessIndexWorker
from mage_infra.jobs.dbos_runner import DbosJobRunner
from mage_infra.jobs.probe import JobRunnerProbe
from mage_infra.mcp import conformance_service
from mage_infra.mcp.names import SERVER_NAME
from mage_infra.modelstore.sqlite import SqliteModelStore
from mage_infra.runfiles.fs import FsRunFiles
from mage_infra.skills import canonical_skill_names
from mage_infra.specs import LocatedSpecChecker
from mage_infra.stores.events import SqliteRunEventLog
from mage_infra.stores.repositories import SqliteRepositoryStore
from mage_infra.stores.runs import SqliteRunStore
from mage_infra.stores.viewstate import SqliteCodeMapViewStore
from mage_infra.sysml.opensysml import OpenSysmlTool
from mage_infra.system import SystemClock, UlidIds
from mage_modeling.conformance import check_conformance as run_pure_conformance
from mage_modeling.derivation.names import ROOT_FLOW
from mage_modeling.derivation.run import DerivePorts, derive_flows
from mage_modeling.specs.checked import PROFILES, CheckDeadlines
from mage_modeling.stages import RECIPE, STAGES

from mage_engine.runtime.paths import EnginePaths
from mage_engine.settings import EngineSettings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class WorkAccess:
    """How a session reaches MAGE's work tools, made by whoever serves the MCP app: the pieces of
    work the app answers for (`registry`), where it is served (`url`), and the command of the
    stdio bridge a session is given to reach it (`bridge`)."""

    registry: WorkRegistry
    url: str
    bridge: tuple[str, ...]


def agent_sessions_for(settings: EngineSettings) -> AcpSessions:
    """The sessions of the coding agent the settings name, in the engine's environment less
    MAGE's own variables (the engine's token, port and data folder: `acp_running.OWN_PREFIX`).
    Its process starts when a derivation first needs it, not here."""
    return AcpSessions(profile_for(settings.agent, settings.agent_command), env=os.environ)


def runner_settings(settings: EngineSettings, profile: AgentProfile) -> RunnerSettings:
    """What a piece of work runs with: the engine's settings, and from the agent's record how long
    a tool call may wait and the mode in which its reviewer cannot write."""
    return RunnerSettings(
        writer=Wanted(settings.agent_model, settings.agent_effort),
        reviewer=Wanted(settings.review_model, settings.review_effort, profile.review_mode),
        sessions_at_once=settings.agent_sessions,
        tool_wait_s=profile.tool_wait_s,
        work_limit_s=settings.work_limit_s,
        spec_work_limit_s=settings.spec_work_limit_s,
        rate_limit_patience_s=settings.rate_limit_patience_s,
        review=settings.review,
        acp_additional_dirs=settings.acp_additional_dirs,
        stage_effort=dict(settings.stage_effort),
    )


def work_tools(work: WorkAccess) -> Callable[[str], ToolServer]:
    """The tool server a session of one token is given: the bridge, with the engine's route and
    the token in its environment, and the engine's `PATH`."""
    # imported here: `mage ui` and `mage status` never load the bridge (test_cli_is_light.py)
    from mage_infra.mcp.bridge import TOKEN_VARIABLE, URL_VARIABLE

    path = {"PATH": os.environ["PATH"]} if "PATH" in os.environ else {}

    def tools(token: str) -> ToolServer:
        return ToolServer(
            SERVER_NAME, work.bridge, {**path, URL_VARIABLE: work.url, TOKEN_VARIABLE: token}
        )

    return tools


class ProfiledSessions(AgentSessions, Protocol):
    """An agent's sessions that know the agent's record."""

    @property
    def profile(self) -> AgentProfile: ...


def agent_runner(
    settings: EngineSettings, sessions: ProfiledSessions, work: WorkAccess
) -> AgentRunner:
    """The runner of a derivation's pieces of work: one session of the agent each, with the review
    after an accepted one as the settings have it, and with how
    the sessions' own agent names a tool and asks for a reviewer."""
    profile = sessions.profile
    ran = runner_settings(settings, profile)
    tools = work_tools(work)
    return SessionRunner(
        sessions,
        work.registry,
        ran,
        tools=tools,
        permits=permit,
        steps=steps_for(ran, sessions, work.registry, tools, permit, profile.review_mode),
        tool_name=profile.tool_name,
    )


@dataclass(frozen=True)
class EngineServices:
    """What the API serves: the ports its routes use, and its health probes in order."""

    ports: AppPorts
    probes: list[HealthProbe]


async def _stop(task: asyncio.Task[None]) -> None:
    """Cancels `task` and waits for it to end; a cancellation of the caller itself goes on."""
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        current = asyncio.current_task()
        if current is not None and current.cancelling():
            raise


def canonical_folder(folder: Path) -> str:
    """`folder` as the watcher names paths: absolute, with `..` and symlinks resolved, and in NFC
    on macOS (where file names are NFC, so an NFD own folder would never match one)."""
    canonical = os.path.realpath(folder)
    return unicodedata.normalize("NFC", canonical) if sys.platform == "darwin" else canonical


def spec_checker(settings: EngineSettings, paths: EnginePaths) -> LocatedSpecChecker:
    """The TLA+ checker the derivation's `specification` and `verdicts` passes use. Building it
    finds nothing and starts nothing: Java and the jar are looked for when a check first runs, and
    a derivation fails there, saying what to set, when either is missing (ruling R12).
    Each check runs in a folder of its own under `<data>/tlc` and writes raw TLC stdout/stderr logs
    per run under `<run_dir>/tlc/<piece_slug>/<cfg>__<attempt_id>.log` via `LocatedSpecChecker`'s
    default run-scoped log sink."""
    return LocatedSpecChecker(
        paths.data_dir / "tlc",
        java=settings.java,
        jar=settings.tla_jar,
        heap_mb=settings.tla_heap_mb,
        log_sink=None,
    )


def spec_deadlines(settings: EngineSettings) -> CheckDeadlines:
    """The deadlines of the derivation's specification checks: the profile the settings name."""
    return PROFILES[settings.spec_checks]


class ConformanceDriftCheck:
    """`DriftCheck` backed by `mage_modeling.conformance` and `conformance_service`."""

    def __init__(self, ports: AppPorts | None = None) -> None:
        self._ports = ports

    def bind(self, ports: AppPorts) -> None:
        """Bind `AppPorts` once the composition root constructs it."""
        self._ports = ports

    async def check_drift(
        self, repository_id: RepositoryId, baseline: ModelVersion
    ) -> DriftSummary:
        ports = self._ports
        if ports is None:
            raise RuntimeError("ConformanceDriftCheck is not bound to AppPorts")
        repo = await ports.repositories.get(repository_id)
        if repo is None:
            raise RepositoryNotFound(repository_id)
        published = await ports.models.published(repository_id, baseline.id)
        if published is None:
            return DriftSummary(drifted_parts=(), requires_full=True)

        facts: ModelFacts | None = None
        sysml_errors: tuple[SysmlProblem, ...] = ()
        try:
            facts = await ports.sysml.facts(published.documents)
        except SysmlInvalid as exc:
            sysml_errors = exc.problems

        frozen_index: FrozenIndex | None = None
        try:
            frozen_index = await ports.runfiles.frozen(repository_id, published.version.run_id)
        except FrozenIndexMismatchError, OSError:
            frozen_index = None
        frozen_graph = await conformance_service.safe_code_graph(ports, frozen_index)
        live_index = await ports.runfiles.live_index(repository_id)
        live_graph = await conformance_service.safe_code_graph(ports, live_index)
        frozen_digests = conformance_service.resolve_frozen_digests(frozen_index)
        all_changed, texts, working_digests = await conformance_service.collect_working_tree(
            ports=ports,
            repo_path=repo.path,
            facts=facts,
            published=published,
            frozen_index=frozen_index,
            live_index=live_index,
            frozen_digests=frozen_digests,
        )
        report = await run_pure_conformance(
            ports.runfiles,
            published,
            facts=facts,
            changed_files=all_changed,
            texts=texts,
            live_index=live_index,
            live_graph=live_graph,
            frozen_graph=frozen_graph,
            frozen_index=frozen_index,
            working_digests=working_digests,
            sysml_errors=sysml_errors,
        )
        requires_full = report.summary_status == "incomplete" or any(
            finding.part is None for finding in report.findings
        )
        return DriftSummary(
            drifted_parts=report.drifted_parts,
            requires_full=requires_full,
        )


@asynccontextmanager
async def open_services(
    settings: EngineSettings,
    paths: EnginePaths,
    *,
    application_version: str,
    work: WorkAccess,
    agent_sessions: AcpSessions | None = None,
) -> AsyncGenerator[EngineServices]:
    """The engine's services over its data folder, whose database is already migrated. The work
    runs in `agent_sessions` (a test's scripted agent), or in the sessions of the agent the
    settings name, and the runner is built from the record of the agent whose sessions they
    are; `work` is how a session reaches the work tools."""
    async with AsyncExitStack() as stack:
        database = open_sqlite(paths.database)
        stack.push_async_callback(database.dispose)
        feed = InProcessEventFeed()
        events = SqliteRunEventLog(database, feed)
        runs = SqliteRunStore(database)
        clock = SystemClock()
        ids = UlidIds()
        recorder = RunRecorder(runs, events, clock)
        repositories = SqliteRepositoryStore(database)

        async def repo_dir(repository_id: RepositoryId) -> Path:
            repository = await repositories.get(repository_id)
            if repository is None:
                raise RepositoryNotFound(repository_id)
            return Path(repository.path)

        indexes = FsIndexStore(repo_dir=repo_dir)
        graphs = JsonGraphStore()
        stack.push_async_callback(graphs.close)
        # Closed after the jobs stop: a job may still be reading a model.
        sysml = await OpenSysmlTool.start()
        stack.push_async_callback(sysml.close)

        def index_dir(repository: Repository) -> Path:
            return RepoMageLayout(Path(repository.path)).index

        indexers = Indexers(
            IndexPorts(
                repositories=repositories,
                indexes=indexes,
                graphs=graphs,
                worker=SubprocessIndexWorker(),
                watcher=WatchfilesWatcher(),
                announcer=recorder,
                clock=clock,
                ids=ids,
                index_dir=index_dir,
                own_folders=tuple(Path(canonical_folder(f)) for f in paths.own_folders),
            )
        )
        stack.push_async_callback(indexers.close)

        models = SqliteModelStore(
            repo_dir=repo_dir,
            work_dir=lambda repository_id: WorkLayout(paths.work, repository_id).root,
            clock=clock,
        )
        # Closed after the jobs stop and before the SysML tool: a piece of work may still be
        # settling when the jobs are cut off, and a session killed before its job stops would be
        # recorded as a failed piece instead of being run again after the restart. Once the jobs
        # have stopped nothing is owed to the agent, so `close` kills every process of it at once
        # and returns within `Deadlines.killed_s` (1 s). The whole stop's budget: uvicorn's own
        # graceful wait (`timeout_graceful_shutdown`, 1 s), the jobs' (`DbosJobRunner.stop`,
        # 2 s), the sessions' 1 s, then the indexers, the SysML tool, the graph store and the
        # database, which wait on nothing the agent holds: 4 s and those, inside the 4.5 s the
        # process is given (the desktop shell's 5 s grace, `stop_grace`).
        sessions = agent_sessions if agent_sessions is not None else agent_sessions_for(settings)
        stack.push_async_callback(sessions.close)
        reader = FsFileReader()  # excerpts, and the files a requirement cites
        runfiles = FsRunFiles(paths.work, indexes, repo_dir=repo_dir)
        jobs = DbosJobRunner(
            system_database=paths.dbos_database,
            application_version=application_version,
            recorder=recorder,
            polling_interval_s=settings.jobs_polling_interval_s,
        )
        specs = spec_checker(settings, paths)
        derivation = DerivePorts(
            repositories=repositories,
            agents=agent_runner(settings, sessions, work),
            models=models,
            sysml=sysml,
            files=runfiles,
            reader=reader,
            recorder=recorder,
            ids=ids,
            specs=specs,
        )
        effective_policies: dict[str, JsonValue] = {
            "review": settings.review,
            "agent": settings.agent,
            "agent_model": settings.agent_model,
            "agent_effort": settings.agent_effort,
            "review_model": settings.review_model,
            "review_effort": settings.review_effort,
            "stage_effort": dict(settings.stage_effort),
        }
        # the skills a turn may list are the canonical packaged skills (`mage_infra.skills`)
        for flow in derive_flows(
            derivation,
            STAGES,
            RECIPE,
            skills=canonical_skill_names(),
            deadlines=spec_deadlines(settings),
            workflow_revision=WORKFLOW_REVISION,
            effective_policies=effective_policies,
        ):
            await jobs.define_flow(flow)
        await jobs.define(JobDefinition("derive", root=ROOT_FLOW))
        drift_check = ConformanceDriftCheck()
        ports = AppPorts(
            repositories=repositories,
            runs=runs,
            events=events,
            feed=feed,
            jobs=jobs,
            browser=FsDirectoryBrowser(
                start=settings.browse_start or Path.home(),
                places=(Place("Home", canonical_folder(Path.home())),),
            ),
            recorder=recorder,
            clock=clock,
            ids=ids,
            models=models,
            drafts=models,
            sysml=sysml,
            derive_waiting={},
            indexers=indexers,
            indexes=indexes,
            graphs=graphs,
            files=reader,
            folders=FsRepositoryFolders(paths.work),
            code_map_views=SqliteCodeMapViewStore(database),
            runfiles=runfiles,
            specs=specs,
            drift_check=drift_check,
        )
        drift_check.bind(ports)
        # Before `start`: a start that fails part-way has launched DBOS, and `stop` is safe on a
        # runner that never started.
        stack.push_async_callback(jobs.stop)
        await jobs.start()

        reconciled = await reconcile_runs(ports)
        logger.info(
            "reconciled active runs: %d left to resume, %d finalised, %d interrupted",
            reconciled.left,
            reconciled.finalised,
            reconciled.interrupted,
        )
        cancelled = await jobs.cancel_not_resumable()
        if cancelled:
            logger.info("cancelled %d unfinished jobs another version of MAGE left", cancelled)
        # Stopped before the jobs (the exit stack runs last pushed first): no derivation starts
        # for a waiting request while the runner stops.
        follower = asyncio.create_task(follow_derive_endings(ports), name="derive endings")
        stack.push_async_callback(_stop, follower)
        await start_repositories(
            ports, lambda repository: RepoMageLayout(Path(repository.path)).graph
        )
        yield EngineServices(
            ports=ports,
            probes=[
                SqliteDatabaseProbe(database.reader, head_revision()),
                JobRunnerProbe(jobs),
            ],
        )
