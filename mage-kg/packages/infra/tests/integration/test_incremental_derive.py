"""Real `SqliteModelStore` + `ScriptedSessions` end-to-end tests for part-scoped incremental
derivation (`wf25`).

Exercises:
- Real `SqliteModelStore`, `SqliteRunStore`, `SqliteRepositoryStore`, `SqliteRunEventLog`
- Real `FsRunFiles`, `FsIndexStore`, `FsFileReader`, `build_index`
- Real `OpenSysmlTool` + real `LocatedSpecChecker` (TLC/SANY)
- Real `SessionRunner` + `WorkRegistry` + `ScriptedSessions` playing `SCRIPT` (`v1`) and
  `INCREMENTAL_SCRIPT` (`v2`)
- Real `start_derive` + conformance-based `DriftCheck` (including `DeriveNoDrift`)
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import pytest
from mage_core.browse import Place
from mage_core.index.indexers import Indexers, IndexPorts
from mage_core.index.model import VersionLabel
from mage_core.jobs import Flow, JobDefinition
from mage_core.modelstore import CheckpointMetadata, ModelVersion
from mage_core.recorder import RunRecorder
from mage_core.repositories import Repository, RepositoryId, RepositoryNotFound
from mage_core.runfiles import FrozenIndex, FrozenIndexMismatchError
from mage_core.runs import WORKFLOW_REVISION, DeriveRequest, RunStatus
from mage_core.sysml import ModelFacts, SysmlDocument, SysmlInvalid, SysmlProblem
from mage_core.testing.clock import FakeClock
from mage_core.testing.events import FakeEventFeed
from mage_core.testing.ids import FakeIds
from mage_core.testing.index.store import an_index
from mage_core.testing.index.worker import FakeIndexWorker
from mage_core.testing.jobs import FakeJobRunner
from mage_core.testing.watching import FakeFolderWatcher
from mage_core.usecases.derive import (
    DeriveBaselineUnavailable,
    DeriveNoDrift,
    DeriveRequestInvalid,
    start_derive,
)
from mage_core.usecases.ports import AppPorts, DriftSummary
from mage_indexing.graphify_adapter import build_index
from mage_infra.agents.permissions import permit
from mage_infra.agents.piece import RunnerSettings
from mage_infra.agents.runner import SessionRunner, steps_for
from mage_infra.agents.sessions import AgentSessions, ToolServer
from mage_infra.agents.work import WorkRegistry
from mage_infra.db.migrate import upgrade_database
from mage_infra.db.sqlite import open_sqlite
from mage_infra.fs.browser import FsDirectoryBrowser
from mage_infra.fs.layout import (
    FsRepositoryFolders,
    RepoMageLayout,
    WorkLayout,
    ensure_mage_gitignore,
)
from mage_infra.fs.reading import FsFileReader
from mage_infra.index.graph_store import JsonGraphStore
from mage_infra.index.store import FsIndexStore
from mage_infra.mcp import conformance_service
from mage_infra.modelstore import SqliteModelStore
from mage_infra.runfiles.fs import FsRunFiles
from mage_infra.specs import LocatedSpecChecker
from mage_infra.stores.events import SqliteRunEventLog
from mage_infra.stores.repositories import SqliteRepositoryStore
from mage_infra.stores.runs import SqliteRunStore
from mage_infra.stores.viewstate import SqliteCodeMapViewStore
from mage_infra.sysml import OpenSysmlTool
from mage_infra.testing.sessions import TOKEN_VARIABLE, ScriptedSessions
from mage_infra.testing.toy_derivation import (
    INCREMENTAL_PAYMENTS_GUARD_NEW,
    INCREMENTAL_PAYMENTS_GUARD_OLD,
    INCREMENTAL_SCRIPT,
    SCRIPT,
    placed,
)
from mage_infra.testing.toy_repo import write_toy_repo
from mage_modeling.conformance import check_conformance as run_pure_conformance
from mage_modeling.derivation.names import ROOT_FLOW
from mage_modeling.derivation.run import DerivePorts, derive_flows
from mage_modeling.specs.checked import FULL
from mage_modeling.stages import RECIPE, STAGES

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

REPO = "repo_toy"
T0 = datetime(2026, 12, 7, 10, 0, tzinfo=UTC)
WORKTREE_ROOT = Path(__file__).resolve().parents[4]
SKILLS = frozenset({"mage-spec-generation", "mage-code-analysis"})


def _java() -> Path:
    found = subprocess.run(
        ["mise", "which", "java"], cwd=WORKTREE_ROOT, capture_output=True, text=True, check=True
    )
    return Path(found.stdout.strip())


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _tools_for(token: str) -> ToolServer:
    return ToolServer("mage", ("mage", "mcp"), {TOKEN_VARIABLE: token})


class _InfraDriftCheck:
    """`DriftCheck` implementation over real infra ports and `mage_modeling.conformance`."""

    def __init__(self, ports_getter: Callable[[], AppPorts]) -> None:
        self._ports_getter = ports_getter

    async def check_drift(
        self, repository_id: RepositoryId, baseline: ModelVersion
    ) -> DriftSummary:
        ports = self._ports_getter()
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
        return DriftSummary(drifted_parts=report.drifted_parts, requires_full=requires_full)


class _SwitchingSessions:
    """Delegates `ready`/`open`/`close` to whichever `ScriptedSessions` is currently active."""

    def __init__(self, current: ScriptedSessions) -> None:
        self.current = current

    async def ready(self, wanted: object) -> None:
        await self.current.ready(wanted)  # type: ignore[arg-type]

    async def open(self, **kwargs: object) -> object:
        return await self.current.open(**kwargs)  # type: ignore[arg-type]

    async def close(self) -> None:
        await self.current.close()


async def _index_repo(repo_dir: Path, indexes: FsIndexStore, label: str) -> None:
    layout = RepoMageLayout(repo_dir)
    layout.root.mkdir(exist_ok=True)
    ensure_mage_gitignore(layout.root)
    if layout.index.exists():
        shutil.rmtree(layout.index)
    layout.index.mkdir(parents=True)
    report = build_index(repo_dir, layout.index, on_phase=lambda _phase: None)
    record = replace(
        an_index(REPO),
        version_label=VersionLabel(label),
        kept=tuple(sorted(report.walk.kept)),
        report_sha256=_sha256(layout.report.read_bytes()),
        manifest_sha256=_sha256(layout.manifest.read_bytes()),
        digests_sha256=_sha256(layout.digests.read_bytes()),
        graph_sha256=_sha256(layout.graph.read_bytes()),
    )
    await indexes.put(record)


def _prompted_ids(sessions: ScriptedSessions) -> list[str]:
    found: list[str] = []
    for session in sessions.opened:
        for prompt in session.prompts:
            for line in prompt.splitlines():
                if line.startswith("Piece of work: "):
                    found.append(line.removeprefix("Piece of work: ").strip())
                    break
                if line.startswith("Review of the piece of work: "):
                    found.append(line.removeprefix("Review of the piece of work: ").strip())
                    break
    return found


async def test_incremental_derive_end_to_end_on_real_sqlite_model_store(tmp_path: Path) -> None:
    repo_dir = tmp_path / "toy-repo"
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True)
    write_toy_repo(repo_dir)

    upgrade_database(data_dir / "mage.sqlite3", data_dir / "backups")
    database = open_sqlite(data_dir / "mage.sqlite3")
    sysml = await OpenSysmlTool.start()
    try:
        clock = FakeClock(T0)
        ids = FakeIds()
        feed = FakeEventFeed()
        events = SqliteRunEventLog(database, feed)
        runs = SqliteRunStore(database)
        repositories = SqliteRepositoryStore(database)
        recorder = RunRecorder(runs, events, clock)

        async def repo_dir_of(repository_id: RepositoryId) -> Path:
            if repository_id != REPO:
                raise RepositoryNotFound(repository_id)
            return repo_dir

        indexes = FsIndexStore(repo_dir=repo_dir_of)
        await _index_repo(repo_dir, indexes, "v1")
        models = SqliteModelStore(
            repo_dir=repo_dir_of,
            work_dir=lambda repository_id: WorkLayout(data_dir / "work", repository_id).root,
            clock=clock,
        )
        runfiles = FsRunFiles(data_dir / "work", indexes, repo_dir=repo_dir_of)
        reader = FsFileReader()
        specs = LocatedSpecChecker(tmp_path / "specs", java=_java())
        registry = WorkRegistry()
        settings = RunnerSettings(review="all")

        sessions_v1 = ScriptedSessions(placed(SCRIPT, repo_dir), registry)
        switching = _SwitchingSessions(sessions_v1)
        steps = steps_for(
            settings,
            cast(AgentSessions, switching),
            registry,
            _tools_for,
            permit,
            "read-only",
        )
        runner = SessionRunner(
            cast(AgentSessions, switching),
            registry,
            settings,
            tools=_tools_for,
            permits=permit,
            steps=steps,
        )
        jobs = FakeJobRunner(recorder)

        derive_ports = DerivePorts(
            repositories=repositories,
            agents=runner,
            models=models,
            sysml=sysml,
            files=runfiles,
            reader=reader,
            recorder=recorder,
            ids=ids,
            specs=specs,
        )
        for flow in derive_flows(
            derive_ports,
            STAGES,
            RECIPE,
            skills=SKILLS,
            deadlines=FULL,
            workflow_revision=WORKFLOW_REVISION,
        ):
            await jobs.define_flow(Flow(flow.name, flow.body))
        await jobs.define(JobDefinition("derive", root=ROOT_FLOW))

        app_ports: AppPorts | None = None
        graphs = JsonGraphStore()
        indexers = Indexers(
            IndexPorts(
                repositories=repositories,
                indexes=indexes,
                graphs=graphs,
                worker=FakeIndexWorker(),
                watcher=FakeFolderWatcher(),
                announcer=recorder,
                clock=clock,
                ids=ids,
                index_dir=lambda repo: RepoMageLayout(Path(repo.path)).index,
                own_folders=(),
            )
        )
        drift_check = _InfraDriftCheck(lambda: cast(AppPorts, app_ports))
        app_ports = AppPorts(
            repositories=repositories,
            runs=runs,
            events=events,
            feed=feed,
            jobs=jobs,
            browser=FsDirectoryBrowser(start=tmp_path, places=(Place("Tmp", str(tmp_path)),)),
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
            folders=FsRepositoryFolders(data_dir / "work"),
            code_map_views=SqliteCodeMapViewStore(database),
            runfiles=runfiles,
            specs=specs,
            drift_check=drift_check,
        )
        await repositories.add(Repository(REPO, "bookshop", str(repo_dir), T0))
        await jobs.start()
        try:
            # --- 1. Full baseline derivation (`v1`, `wf25`) ---
            r1 = await start_derive(app_ports, REPO, DeriveRequest(scope="full"))
            await jobs.wait(r1.id, timeout_s=180)
            run1 = await runs.get(r1.id)
            assert run1 is not None
            assert run1.status is RunStatus.SUCCEEDED, run1.error

            v1_versions = [
                v
                for v in await models.list_versions(REPO, include_projections=True)
                if v.run_id == run1.id
            ]
            v1_verdicts = next(v for v in v1_versions if v.pass_name == "verdicts")
            assert v1_verdicts.checkpoint is not None
            assert v1_verdicts.checkpoint.workflow_revision == 25

            # --- 2. Edit 1 behavior exit in `services/payments/api.py` and re-index ---
            api_path = repo_dir / "services" / "payments" / "api.py"
            api_text = api_path.read_text(encoding="utf-8")
            assert INCREMENTAL_PAYMENTS_GUARD_OLD in api_text
            api_path.write_text(
                api_text.replace(INCREMENTAL_PAYMENTS_GUARD_OLD, INCREMENTAL_PAYMENTS_GUARD_NEW, 1),
                encoding="utf-8",
            )
            await _index_repo(repo_dir, indexes, "v2")

            # Switch script to incremental second-run turns ONLY (no Billing/Gateway turns!).
            sessions_v2 = ScriptedSessions(placed(INCREMENTAL_SCRIPT, repo_dir), registry)
            switching.current = sessions_v2

            r2 = await start_derive(app_ports, REPO, DeriveRequest(scope="drifted"))
            await jobs.wait(r2.id, timeout_s=180)
            run2 = await runs.get(r2.id)
            assert run2 is not None
            assert run2.status is RunStatus.SUCCEEDED, run2.error

            # 2a. Unaffected parts (`Billing`, `Gateway`) had ZERO ACP sessions opened!
            opened_v2 = _prompted_ids(sessions_v2)
            assert opened_v2
            assert not any(
                "/Bookshop/Billing/" in pid or "/Bookshop/Payments/Gateway/" in pid
                for pid in opened_v2
            ), opened_v2
            assert any(pid.startswith("structure/Bookshop/Payments/") for pid in opened_v2)
            assert any(pid.startswith("behavior/Bookshop/Payments/") for pid in opened_v2)
            assert any(pid.startswith("verification/Bookshop/Payments/") for pid in opened_v2)
            assert any(pid.startswith("specification/Bookshop/Payments/") for pid in opened_v2)
            assert any(pid.startswith("requirements/Bookshop/") for pid in opened_v2)

            # 2b. `system` inherited from v1 verdicts; cone & downstream steps ran.
            assert run2.step("system").inherited is True
            assert run2.step("system").seed_version == v1_verdicts.id
            for step_name in (
                "structure",
                "behavior",
                "verification",
                "requirements",
                "specification",
                "verdicts",
                "views",
            ):
                assert run2.step(step_name).inherited is False, step_name

            # 2c. Preserved callee verdicts were persisted for re-run callers.
            callee_dir = await runfiles.run_dir(REPO, run2.id) / "callee-verdicts"
            assert callee_dir.is_dir()
            assert any(callee_dir.iterdir())

            # 2d. `CheckpointMetadata` recorded ONLY on `verdicts` (None on earlier passes & views).
            v2_versions = [
                v
                for v in await models.list_versions(REPO, include_projections=True)
                if v.run_id == run2.id
            ]
            by_pass = {v.pass_name: v for v in v2_versions}
            for pass_name in (
                "structure",
                "behavior",
                "verification",
                "requirements",
                "specification",
                "views",
            ):
                assert by_pass[pass_name].checkpoint is None, pass_name
            v2_verdicts = by_pass["verdicts"]
            assert v2_verdicts.checkpoint is not None
            assert v2_verdicts.checkpoint.workflow_revision == 25
            assert tuple(v2_verdicts.checkpoint.completed_stages) == tuple(
                p.name for p in RECIPE.passes if p.name != "views"
            )

            # 2e. Published `v2` updated `Payments`, `Requirements`, `Specifications`, `Views`.
            published_v2 = await models.current(REPO)
            assert published_v2 is not None
            docs_v2 = {doc.path: doc.text for doc in published_v2.documents}
            assert 'line = 21; symbol = "charge_order"' in docs_v2["Bookshop/Payments.sysml"]
            assert "Positive-total orders" in docs_v2["Bookshop/Requirements.sysml"]
            assert "Bookshop/Specifications.sysml" in docs_v2
            assert "Bookshop/Views.sysml" in docs_v2

            # --- 3. Zero-drift follow-up raises `DeriveNoDrift` cleanly ---
            with pytest.raises(DeriveNoDrift):
                await start_derive(app_ports, REPO, DeriveRequest(scope="drifted"))

            # --- 4. Explicit `parts` drifted run advances baseline cleanly on `v2` ---
            # Keep Payment's exits / Fills intact; test that `v2_verdicts` is selected as seed!
            # Note: `behavior/Bookshop/Payments/behavior.after.0` and `requirements` in
            # `INCREMENTAL_SCRIPT` expect `v1` text unless already updated; strip edits
            # so `run_3` cleanly verifies seeding from `v2`!
            placed_v3 = dict(placed(INCREMENTAL_SCRIPT, repo_dir))
            placed_v3["behavior/Bookshop/Payments/behavior.after.0"] = [
                [s for s in prompt if s["kind"] != "edit"]
                for prompt in placed_v3["behavior/Bookshop/Payments/behavior.after.0"]
            ]
            placed_v3["requirements/Bookshop/requirements.after.0"] = [
                [s for s in prompt if s["kind"] != "edit"]
                for prompt in placed_v3["requirements/Bookshop/requirements.after.0"]
            ]
            sessions_v3 = ScriptedSessions(placed_v3, registry)
            switching.current = sessions_v3

            r3 = await start_derive(
                app_ports,
                REPO,
                DeriveRequest(scope="drifted", parts=("Payments::Payments",)),
            )
            await jobs.wait(r3.id, timeout_s=180)
            run3 = await runs.get(r3.id)
            assert run3 is not None
            assert run3.status is RunStatus.SUCCEEDED, run3.error
            assert run3.step("system").inherited is True
            assert run3.step("system").seed_version == v2_verdicts.id
        finally:
            await jobs.stop()
            await indexers.close()
            await graphs.close()
    finally:
        await sysml.close()
        await database.dispose()


async def test_incremental_start_derive_guards_reconcile_and_context_parts_on_real_stores(
    tmp_path: Path,
) -> None:
    from mage_modeling.library import MAGE_FILE, MAGE_SYSML

    repo_dir = tmp_path / "toy-repo"
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True)
    write_toy_repo(repo_dir)

    upgrade_database(data_dir / "mage.sqlite3", data_dir / "backups")
    database = open_sqlite(data_dir / "mage.sqlite3")
    sysml = await OpenSysmlTool.start()
    try:
        clock = FakeClock(T0)
        ids = FakeIds()
        feed = FakeEventFeed()
        events = SqliteRunEventLog(database, feed)
        runs = SqliteRunStore(database)
        repositories = SqliteRepositoryStore(database)
        recorder = RunRecorder(runs, events, clock)

        async def repo_dir_of(repository_id: RepositoryId) -> Path:
            if repository_id != REPO:
                raise RepositoryNotFound(repository_id)
            return repo_dir

        indexes = FsIndexStore(repo_dir=repo_dir_of)
        await _index_repo(repo_dir, indexes, "v1")
        models = SqliteModelStore(
            repo_dir=repo_dir_of,
            work_dir=lambda repository_id: WorkLayout(data_dir / "work", repository_id).root,
            clock=clock,
        )
        runfiles = FsRunFiles(data_dir / "work", indexes, repo_dir=repo_dir_of)
        reader = FsFileReader()
        specs = LocatedSpecChecker(tmp_path / "specs", java=_java())
        jobs = FakeJobRunner(recorder)
        graphs = JsonGraphStore()
        indexers = Indexers(
            IndexPorts(
                repositories=repositories,
                indexes=indexes,
                graphs=graphs,
                worker=FakeIndexWorker(),
                watcher=FakeFolderWatcher(),
                announcer=recorder,
                clock=clock,
                ids=ids,
                index_dir=lambda repo: RepoMageLayout(Path(repo.path)).index,
                own_folders=(),
            )
        )
        app_ports: AppPorts | None = None
        drift_check = _InfraDriftCheck(lambda: cast(AppPorts, app_ports))
        app_ports = AppPorts(
            repositories=repositories,
            runs=runs,
            events=events,
            feed=feed,
            jobs=jobs,
            browser=FsDirectoryBrowser(start=tmp_path, places=(Place("Tmp", str(tmp_path)),)),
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
            folders=FsRepositoryFolders(data_dir / "work"),
            code_map_views=SqliteCodeMapViewStore(database),
            runfiles=runfiles,
            specs=specs,
            drift_check=drift_check,
        )
        await repositories.add(Repository(REPO, "bookshop", str(repo_dir), T0))
        seed_docs = (
            SysmlDocument(MAGE_FILE, MAGE_SYSML),
            SysmlDocument(
                "Bookshop.sysml",
                "package Bookshop {\n    part def Bookshop {\n        doc /* Shop. */\n    }\n}\n",
            ),
            SysmlDocument(
                "Bookshop/Context.sysml",
                "package BookshopContext {\n    part def Customer {\n        doc /* Buyer. */\n"
                "    }\n}\n",
            ),
        )
        await models.begin_run(REPO, "run_full", seed=seed_docs)
        checkpoint = CheckpointMetadata(
            last_semantic_stage="verdicts",
            completed_stages=tuple(p.name for p in RECIPE.passes if p.name != "views"),
            code_version="v1",
            digests_sha256="d" * 64,
            graph_sha256="g" * 64,
            workflow_revision=WORKFLOW_REVISION,
            effective_policies={},
        )
        v_full = await models.publish(
            REPO, "run_full", "verdicts", code_version="v1", checkpoint=checkpoint
        )

        try:
            with pytest.raises(DeriveRequestInvalid) as invalid_exc:
                await start_derive(
                    app_ports,
                    REPO,
                    DeriveRequest(scope="drifted", parts=("BookshopContext::Customer",)),
                )
            assert invalid_exc.value.reason == "unknown-parts"
            assert "BookshopContext::Customer" in invalid_exc.value.detail

            await models.begin_run_from(REPO, "run_reconcile", v_full.id)
            await models.publish(REPO, "run_reconcile", "reconcile", code_version="v1")

            with pytest.raises(DeriveBaselineUnavailable):
                await start_derive(app_ports, REPO, DeriveRequest(scope="drifted"))
        finally:
            await indexers.close()
            await graphs.close()
    finally:
        await sysml.close()
        await database.dispose()
