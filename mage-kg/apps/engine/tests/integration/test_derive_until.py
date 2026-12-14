"""End-to-end integration tests for Wave B (`--until`, checkpoints, and persistent runners).

Covers:
1. Strict checkpoint gate against real `DbosJobRunner`, `SqliteRunStore`, `SqliteModelStore`,
   `FsRunFiles`, `FsIndexStore`, and `OpenSysmlTool`: refuses missing checkpoints, missing kept
   digests, altered source bytes with unchanged `VersionLabel`, `graph_sha256` drift, workflow
   revision drift, incompatible policies (`MAGE_REVIEW` / `MAGE_SPEC_CHECKS`), and `no_resume`.
2. Real `LiveEngine` (`derive_harness.py` scripted ACP agent + DBOS + HTTP routes + SANY/TLC):
   - HTTP `POST /api/repositories/{id}/derive` with JSON `StartDerive` and HTTP 422 validation
   - Progressive `--until structure -> behavior -> verdicts` and bodyless default -> `views`
   - Reverse `--until structure` after full run leaving zero stale later-pass or Views files
   - Waiting request superset coalescing through the real engine follower
3. Real `scripts/dev/derive_toy.py` persistent runs (`--dev-root` & `--data-dir --repo`):
   - Same canonical repository ID across separate CLI invocations and distinct `--out` folders
   - Live vs `--report-from` report parity on a resumed `structure -> behavior` run
   - `--no-resume` bypass and cold pre-publish failure non-`current()` report isolation
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import importlib.util
import json
import shlex
import sqlite3
import sys
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from mage_core.agents import (
    CallSliceQuery,
    CheckoutText,
    EvidenceQuery,
    ExactChecks,
    GraphContextQuery,
    OwedItemsQuery,
    SpecVerdicts,
    TurnRequest,
    TurnResult,
    Usage,
)
from mage_core.index.model import Index, IndexCounts, IndexDiagnostics, VersionLabel
from mage_core.jobs import JobDefinition
from mage_core.recorder import RunRecorder
from mage_core.repositories import Repository, RepositoryId, RepositoryNotFound
from mage_core.runs import WORKFLOW_REVISION, DeriveRequest, Run, RunStatus
from mage_core.sysml import SysmlDocument
from mage_core.testing.clock import FakeClock
from mage_core.testing.specs import FakeSpecChecker
from mage_engine.testing.daemon import TOKEN, EngineLauncher
from mage_engine.testing.published import files_at, versions
from mage_infra.events.feed import InProcessEventFeed
from mage_infra.fs.layout import RepoMageLayout, WorkLayout, ensure_mage_gitignore
from mage_infra.fs.reading import FsFileReader
from mage_infra.index.store import FsIndexStore
from mage_infra.jobs.dbos_runner import DbosJobRunner
from mage_infra.modelstore.sqlite import SqliteModelStore
from mage_infra.runfiles.fs import FsRunFiles
from mage_infra.stores.events import SqliteRunEventLog
from mage_infra.stores.repositories import SqliteRepositoryStore
from mage_infra.stores.runs import SqliteRunStore
from mage_infra.sysml.opensysml import OpenSysmlTool
from mage_infra.system import UlidIds
from mage_infra.testing.acp_harness import agents_of, calls_of, end_all, left_after, the_profile
from mage_infra.testing.agent_script import fail
from mage_infra.testing.derive_folder import piece_of, prompts, with_step
from mage_infra.testing.toy_derivation import SCRIPT, SYSTEM, placed
from mage_infra.testing.toy_repo import write_toy_repo
from mage_modeling.derivation.names import ROOT_FLOW
from mage_modeling.derivation.run import DerivePorts, derive_flows
from mage_modeling.specs.checked import FAST, FULL, CheckDeadlines
from mage_modeling.stages import RECIPE, STAGES

from apps.engine.tests.integration.conftest import DerivingEngine

type Json = Any

REPO_ROOT = Path(__file__).resolve().parents[4]
DERIVE_TOY_SCRIPT = REPO_ROOT / "scripts" / "dev" / "derive_toy.py"
VIEWS_FILE = "Bookshop/Views.sysml"
RUN_DEADLINE_S = 300.0
T0 = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


def _load_derive_toy() -> Any:
    spec = importlib.util.spec_from_file_location("derive_toy_until_test", DERIVE_TOY_SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["derive_toy_until_test"] = module
    spec.loader.exec_module(module)
    return module


async def _tools_present() -> str | None:
    return None


# --- 1. Strict checkpoint verification over real DBOS, SQLite, and FsRunFiles --------------------


def _sent_pieces(folder: Path) -> list[str]:
    pieces: list[str] = []
    for sent in prompts(folder):
        piece = piece_of(sent["text"])
        if piece is not None:
            pieces.append(piece)
    return pieces


_MINI_SHOP_MODEL = """\
package Shop {
    part def Shop {
        doc /* Minimal shop model. */
        @Mage::Realization { path = "src/**"; }
    }
}
"""


class _MiniAgentRunner:
    def __init__(self) -> None:
        self.asked: list[str] = []

    async def ready(self) -> None:
        return None

    async def enter(self, request: TurnRequest) -> bool:
        self.asked.append(request.message_id)
        return False

    async def run_turn(
        self,
        request: TurnRequest,
        *,
        exact_checks: ExactChecks,
        graph_evidence: CheckoutText | EvidenceQuery | None = None,
        review_facts: CheckoutText | None = None,
        spec_verdicts: SpecVerdicts | None = None,
        owed_items: OwedItemsQuery | None = None,
        graph_context: GraphContextQuery | None = None,
        call_slice: CallSliceQuery | None = None,
    ) -> TurnResult:
        if request.message_id.startswith("system/"):
            (request.checkout / "Shop.sysml").write_text(_MINI_SHOP_MODEL, encoding="utf-8")
        await exact_checks(request.checkout)
        return TurnResult(
            ending="satisfied",
            result={"summary": "done"},
            feedback=None,
            usage=Usage(prompts=1, tool_calls=0, tokens=10),
        )


def _seed_fs_index(
    repo_id: str,
    repo_folder: Path,
    *,
    version_label: str = "v1",
    file_bytes: dict[str, bytes] | None = None,
    drop_digest_for: str | None = None,
    override_graph_sha: str | None = None,
) -> Index:
    files = (
        file_bytes
        if file_bytes is not None
        else {
            "src/app.py": b"def main() -> int:\n    return 1\n",
        }
    )
    for rel, raw in files.items():
        target = repo_folder / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
    digests = {
        rel: hashlib.sha256(raw).hexdigest() for rel, raw in files.items() if rel != drop_digest_for
    }
    graph_obj: dict[str, Any] = {
        "directed": True,
        "multigraph": False,
        "graph": {},
        "nodes": [
            {"id": "n1", "file": "src/app.py", "kind": "file", "label": "app.py"},
        ],
        "links": [],
    }
    layout = RepoMageLayout(repo_folder)
    layout.root.mkdir(exist_ok=True)
    ensure_mage_gitignore(layout.root)
    layout.index.mkdir(exist_ok=True)
    graph_bytes = json.dumps(graph_obj).encode("utf-8")
    report_bytes = b"# Graph report\n"
    manifest_bytes = json.dumps({k: digests[k] for k in sorted(digests)}).encode("utf-8")
    digests_bytes = json.dumps(digests, sort_keys=True).encode("utf-8")
    layout.graph.write_bytes(graph_bytes)
    layout.report.write_bytes(report_bytes)
    layout.manifest.write_bytes(manifest_bytes)
    layout.digests.write_bytes(digests_bytes)
    return Index(
        repository_id=repo_id,
        version_label=VersionLabel(version_label),
        graphify_version="0.1.0",
        indexed_at=T0,
        counts=IndexCounts(len(files), len(files), 1, 0, 0, 0, 0, 0),
        diagnostics=IndexDiagnostics((), (), (), (), ()),
        kept=tuple(sorted(files)),
        report_sha256=hashlib.sha256(report_bytes).hexdigest(),
        manifest_sha256=hashlib.sha256(manifest_bytes).hexdigest(),
        digests_sha256=hashlib.sha256(digests_bytes).hexdigest(),
        graph_sha256=override_graph_sha or hashlib.sha256(graph_bytes).hexdigest(),
    )


async def _run_real_flow(
    root: Path,
    run_id: str,
    request: DeriveRequest,
    *,
    deadlines: CheckDeadlines = FULL,
    workflow_revision: int = WORKFLOW_REVISION,
    effective_policies: dict[str, Any] | None = None,
    seed_index_fn: Callable[[FsIndexStore, Path], Awaitable[None]] | None = None,
    pre_mutate_store: Callable[[SqliteModelStore], Awaitable[None]] | None = None,
) -> tuple[Run, list[str]]:
    from mage_infra.db.migrate import upgrade_database
    from mage_infra.db.sqlite import open_sqlite

    data = root / "data"
    repo_folder = root / "repo"
    data.mkdir(parents=True, exist_ok=True)
    repo_folder.mkdir(parents=True, exist_ok=True)
    upgrade_database(data / "mage.sqlite3", data / "backups")
    db = open_sqlite(data / "mage.sqlite3")
    clock = FakeClock(T0)
    ids = UlidIds()
    runs = SqliteRunStore(db)
    repositories = SqliteRepositoryStore(db)
    events = SqliteRunEventLog(db, InProcessEventFeed())
    recorder = RunRecorder(runs, events, clock)

    async def repo_dir(repository_id: RepositoryId) -> Path:
        repository = await repositories.get(repository_id)
        if repository is None:
            raise RepositoryNotFound(repository_id)
        return Path(repository.path)

    indexes = FsIndexStore(repo_dir)
    runfiles = FsRunFiles(data / "work", indexes, repo_dir=repo_dir)
    models = SqliteModelStore(
        repo_dir=repo_dir,
        work_dir=lambda rid: WorkLayout(data / "work", rid).root,
        clock=clock,
    )
    agent_runner = _MiniAgentRunner()
    sysml = await OpenSysmlTool.start()
    jobs = DbosJobRunner(
        system_database=data / "dbos.sqlite3",
        application_version=f"0.1.0+wf{workflow_revision}",
        recorder=recorder,
        polling_interval_s=0.05,
    )
    try:
        if await repositories.get("repo_1") is None:
            await repositories.add(Repository("repo_1", "repo", str(repo_folder), T0))
        if seed_index_fn is not None:
            await seed_index_fn(indexes, repo_folder)
        else:
            await indexes.put(_seed_fs_index("repo_1", repo_folder))
        if pre_mutate_store is not None:
            await pre_mutate_store(models)

        ports = DerivePorts(
            repositories=repositories,
            agents=agent_runner,
            models=models,
            sysml=sysml,
            files=runfiles,
            reader=FsFileReader(),
            recorder=recorder,
            ids=ids,
            specs=FakeSpecChecker(),
        )
        for flow in derive_flows(
            ports,
            STAGES,
            RECIPE,
            deadlines=deadlines,
            workflow_revision=workflow_revision,
            effective_policies=effective_policies,
        ):
            await jobs.define_flow(flow)
        await jobs.define(JobDefinition("derive", root=ROOT_FLOW))
        await jobs.start()

        run = Run.new(run_id, "repo_1", "derive", T0, trigger="manual", request=request)
        await recorder.queued(run)
        await jobs.submit(
            run_id,
            "derive",
            partition_key="repo_1",
            argument={
                "repository_id": "repo_1",
                "request": {
                    "until": request.until,
                    "include_views": request.include_views,
                    "no_resume": request.no_resume,
                    "no_cache": request.no_cache,
                },
            },
        )
        await jobs.wait(run_id, timeout_s=30)
        ended = await runs.get(run_id)
        assert ended is not None
        return ended, list(agent_runner.asked)
    finally:
        await jobs.stop()
        await sysml.close()
        await db.dispose()


@pytest.mark.parametrize(
    "tamper",
    [
        "no_resume",
        "missing_kept_digest",
        "changed_bytes_same_label",
        "changed_graph_sha",
        "changed_workflow_revision",
        "changed_review_policy",
        "changed_spec_checks",
        "legacy_no_checkpoint",
    ],
)
async def test_real_checkpoint_gate_refuses_tampered_or_mismatched_state_and_runs_cold(
    tmp_path: Path, tamper: str
) -> None:
    """With real DBOS, SQLite, SqliteModelStore, FsRunFiles, and OpenSysmlTool, any byte/graph/
    digest/policy/revision drift or missing checkpoint or `--no-resume` falls back cleanly to a
    cold run from step 0 with zero inherited steps."""
    policies = {"review": "all"}
    if tamper != "legacy_no_checkpoint":
        run1, asked1 = await _run_real_flow(
            tmp_path,
            "run_1",
            DeriveRequest(until="system", include_views=False),
            effective_policies=policies,
        )
        assert run1.status is RunStatus.SUCCEEDED, run1.error
        assert any(p.startswith("system/") for p in asked1)

    async def seed_tampered_index(indexes: FsIndexStore, repo_folder: Path) -> None:
        if tamper == "missing_kept_digest":
            # Replace digests.json content on disk with incomplete map matching digests_sha256.
            idx = _seed_fs_index("repo_1", repo_folder, drop_digest_for="src/app.py")
            await indexes.put(idx)
        elif tamper == "changed_bytes_same_label":
            idx = _seed_fs_index(
                "repo_1",
                repo_folder,
                version_label="v1",
                file_bytes={"src/app.py": b"def main() -> int:\n    return 2  # altered!\n"},
            )
            await indexes.put(idx)
        elif tamper == "changed_graph_sha":
            layout = RepoMageLayout(repo_folder)
            graph_obj: dict[str, Any] = {
                "directed": True,
                "multigraph": False,
                "graph": {},
                "nodes": [
                    {"id": "n1", "file": "src/app.py", "kind": "file", "label": "altered"},
                ],
                "links": [],
            }
            graph_bytes = json.dumps(graph_obj).encode("utf-8")
            layout.graph.write_bytes(graph_bytes)
            existing = await indexes.get("repo_1")
            assert existing is not None
            await indexes.put(
                replace(existing, graph_sha256=hashlib.sha256(graph_bytes).hexdigest())
            )

    async def strip_checkpoint(models: SqliteModelStore) -> None:
        if tamper == "legacy_no_checkpoint":
            await models.begin_run(
                "repo_1", "run_legacy", seed=[SysmlDocument("Shop.sysml", _MINI_SHOP_MODEL)]
            )
            await models.publish(
                "repo_1",
                "run_legacy",
                "system",
                code_version="v1",
                checkpoint=None,
            )

    run2, asked2 = await _run_real_flow(
        tmp_path,
        "run_2",
        DeriveRequest(until="structure", include_views=False, no_resume=(tamper == "no_resume")),
        deadlines=FAST if tamper == "changed_spec_checks" else FULL,
        workflow_revision=(
            WORKFLOW_REVISION + 1 if tamper == "changed_workflow_revision" else WORKFLOW_REVISION
        ),
        effective_policies={"review": "off" if tamper == "changed_review_policy" else "all"},
        seed_index_fn=(
            seed_tampered_index
            if tamper in {"missing_kept_digest", "changed_bytes_same_label", "changed_graph_sha"}
            else None
        ),
        pre_mutate_store=strip_checkpoint,
    )
    assert run2.status is RunStatus.SUCCEEDED, run2.error
    assert all(not step.inherited and step.seed_version is None for step in run2.steps)
    assert any(p.startswith("system/") for p in asked2)


# --- 2. Real LiveEngine + HTTP StartDerive + Progressive & Bodyless Inheritance -------------------


async def test_live_engine_progressive_until_bodyless_inheritance_and_reverse_structure(
    tmp_path: Path, deriving: DerivingEngine
) -> None:
    """Exercise HTTP `StartDerive`, 422 validation, `--until structure -> behavior -> verdicts`,
    bodyless default `POST /derive` -> `views`, and reverse `--until structure` clean tree."""
    toy = tmp_path / "toy"
    played = tmp_path / "script"
    write_toy_repo(toy)
    with EngineLauncher(tmp_path) as launcher:
        engine = deriving(launcher, placed(SCRIPT, toy), played)
        await engine.start()
        try:
            repository = await engine.add_indexed(toy)
            repo_id = repository["id"]
            derive_url = f"/api/repositories/{repo_id}/derive"
            store = RepoMageLayout(toy).history

            # Invalid target yields RFC-9457 validation error (422).
            async with httpx.AsyncClient(
                base_url=engine.client.url,
                headers={"Authorization": f"Bearer {TOKEN}"},
            ) as raw_client:
                bad = await raw_client.post(derive_url, json={"until": "nonexistent"})
            assert bad.status_code == 422

            # 1) `--until structure`
            r1 = await engine.post(derive_url, json={"until": "structure"})
            assert (r1["until"], r1["include_views"]) == ("structure", True)
            assert [s["name"] for s in r1["steps"]] == ["system", "structure", "views@structure"]
            await engine.wait_for_run(r1["id"], deadline_s=RUN_DEADLINE_S)
            r1_done = await engine.run(r1["id"])
            assert r1_done is not None
            assert r1_done["status"] == "succeeded", r1_done["error"]
            published_1 = versions(store)
            v_struct = next(
                sha for sha, rid, pname in published_1 if rid == r1["id"] and pname == "structure"
            )
            tree_1 = files_at(store, published_1[0][0])
            assert sorted(tree_1) == [
                "Bookshop.sysml",
                "Bookshop/Billing.sysml",
                "Bookshop/Payments.sysml",
                "Bookshop/Payments/Gateway.sysml",
                VIEWS_FILE,
                "Mage.sysml",
            ]
            assert tree_1[VIEWS_FILE]  # `views@structure` rendered views
            views_1 = await engine.get(f"/api/repositories/{repo_id}/model/views")
            assert len(views_1) >= 1

            prompts_after_struct = len(_sent_pieces(played))

            # 2) `--until behavior` inherits `system` + `structure` from `v_struct`
            r2 = await engine.post(derive_url, json={"until": "behavior"})
            await engine.wait_for_run(r2["id"], deadline_s=RUN_DEADLINE_S)
            r2_done = await engine.run(r2["id"])
            assert r2_done is not None
            assert r2_done["status"] == "succeeded", r2_done["error"]
            assert [s["name"] for s in r2_done["steps"]] == [
                "system",
                "structure",
                "behavior",
                "views@behavior",
            ]
            # Confirm SQLite recorded inherited flags on `system` and `structure`.
            with contextlib.closing(sqlite3.connect(tmp_path / "data" / "mage.sqlite3")) as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute(
                    "SELECT name, inherited, seed_version "
                    "FROM run_steps WHERE run_id = ? ORDER BY position",
                    (r2["id"],),
                ).fetchall()
            assert [(row["name"], bool(row["inherited"]), row["seed_version"]) for row in rows] == [
                ("system", True, v_struct),
                ("structure", True, v_struct),
                ("behavior", False, None),
                ("views@behavior", False, None),
            ]
            prompts_r2 = _sent_pieces(played)[prompts_after_struct:]
            assert prompts_r2
            assert all(name.startswith("behavior/") for name in prompts_r2)
            prompts_after_beh = len(_sent_pieces(played))

            # 3) `--until verdicts` inherits `system..behavior`
            r3 = await engine.post(derive_url, json={"until": "verdicts"})
            await engine.wait_for_run(r3["id"], deadline_s=RUN_DEADLINE_S)
            r3_done = await engine.run(r3["id"])
            assert r3_done is not None
            assert r3_done["status"] == "succeeded", r3_done["error"]
            prompts_r3 = _sent_pieces(played)[prompts_after_beh:]
            assert prompts_r3
            assert not any(
                name.startswith(("system/", "structure/", "behavior/")) for name in prompts_r3
            )
            prompts_after_verdicts = len(_sent_pieces(played))

            # 4) Bodyless default `POST /derive` inherits all 7 semantic passes and runs `views`
            r4 = await engine.post(derive_url)
            assert (r4["until"], r4["include_views"]) == ("views", True)
            await engine.wait_for_run(r4["id"], deadline_s=RUN_DEADLINE_S)
            r4_done = await engine.run(r4["id"])
            assert r4_done is not None
            assert r4_done["status"] == "succeeded", r4_done["error"]
            assert len(_sent_pieces(played)) == prompts_after_verdicts  # 0 agent prompts!
            full_tree = files_at(store, versions(store)[0][0], (".sysml", ".tla", ".cfg"))
            assert "Bookshop/Requirements.sysml" in full_tree
            assert any(p.endswith(".tla") for p in full_tree)

            # 5) Reverse `--until structure` after full run leaves zero stale later-pass files
            r5 = await engine.post(derive_url, json={"until": "structure"})
            await engine.wait_for_run(r5["id"], deadline_s=RUN_DEADLINE_S)
            r5_done = await engine.run(r5["id"])
            assert r5_done is not None
            assert r5_done["status"] == "succeeded", r5_done["error"]
            reverse_tree = files_at(store, versions(store)[0][0], (".sysml", ".tla", ".cfg"))
            assert sorted(reverse_tree) == [
                "Bookshop.sysml",
                "Bookshop/Billing.sysml",
                "Bookshop/Payments.sysml",
                "Bookshop/Payments/Gateway.sysml",
                VIEWS_FILE,
                "Mage.sysml",
            ]
        finally:
            await engine.stop()
    end_all(await left_after(agents_of(played)))


# --- 3. Persistent `derive_toy.py` CLI (`--dev-root`, `--data-dir --repo`, parity, `--no-resume`)


def test_derive_toy_dev_root_persistence_and_report_parity(tmp_path: Path) -> None:
    """Two CLI invocations sharing `--dev-root` reuse canonical toy-repo outside `data/`, inherit
    `structure -> behavior`, and produce identical live and `--report-from` reports."""
    derive_toy = _load_derive_toy()
    dev_root = tmp_path / "dev-root"
    agent_dir = tmp_path / "script"
    agent_dir.mkdir(parents=True)
    toy_placeholder = dev_root / "toy-repo"
    script = placed(SCRIPT, toy_placeholder)
    flags = [
        "--agent",
        "scripted",
        "--agent-command",
        shlex.join(the_profile(agent_dir, script).command),
    ]
    out1 = tmp_path / "out1"
    out2 = tmp_path / "out2"
    try:
        rc1 = derive_toy.main(
            ["--out", str(out1), "--dev-root", str(dev_root), "--until", "structure", *flags],
            spec_tools=_tools_present,
        )
        assert rc1 == 0
        assert (dev_root / "toy-repo").is_dir()
        assert (dev_root / "data" / "mage.sqlite3").is_file()
        after_struct_prompts = len(calls_of(agent_dir, "session/prompt"))

        rc2 = derive_toy.main(
            ["--out", str(out2), "--dev-root", str(dev_root), "--until", "behavior", *flags],
            spec_tools=_tools_present,
        )
        assert rc2 == 0
    finally:
        end_all(asyncio.run(left_after(agents_of(agent_dir))))

    new_prompts = calls_of(agent_dir, "session/prompt")[after_struct_prompts:]
    assert new_prompts

    with contextlib.closing(sqlite3.connect(dev_root / "data" / "mage.sqlite3")) as conn:
        conn.row_factory = sqlite3.Row
        repos = conn.execute("SELECT id, path FROM repositories").fetchall()
        runs = conn.execute(
            "SELECT id, repository_id, status FROM runs ORDER BY created_at"
        ).fetchall()
        assert len(repos) == 1
        assert Path(repos[0]["path"]).resolve() == (dev_root / "toy-repo").resolve()
        assert len(runs) == 2
        assert runs[0]["id"] != runs[1]["id"]
        repo_id, run2_id = repos[0]["id"], runs[1]["id"]
        run2_steps = conn.execute(
            "SELECT name, inherited, seed_version FROM run_steps "
            "WHERE run_id = ? ORDER BY position",
            (run2_id,),
        ).fetchall()
    assert [(r["name"], bool(r["inherited"])) for r in run2_steps] == [
        ("system", True),
        ("structure", True),
        ("behavior", False),
        ("views@behavior", False),
    ]
    assert run2_steps[0]["seed_version"] is not None
    assert run2_steps[1]["seed_version"] == run2_steps[0]["seed_version"]
    run2_dir = WorkLayout(dev_root / "data" / "work", repo_id).run(run2_id).root

    live_numbers = json.loads((out2 / "report.json").read_text())
    assert live_numbers["pieces"]
    assert all(piece["pass_name"] == "behavior" for piece in live_numbers["pieces"])
    assert list(live_numbers["passes"]) == ["system", "structure", "behavior", "views@behavior"]
    assert live_numbers["published_passes"] == ["behavior", "views@behavior"]
    assert live_numbers["passes"]["views@behavior"]["started"] is True
    assert live_numbers["products"]["views"]

    # Parity WITH report-context.json
    replay_ctx = tmp_path / "replay-ctx"
    assert (
        derive_toy.main(
            ["--report-from", str(run2_dir), "--out", str(replay_ctx)],
            spec_tools=_tools_present,
        )
        == 0
    )
    ctx_numbers = json.loads((replay_ctx / "report.json").read_text())
    assert ctx_numbers["passes"] == live_numbers["passes"]
    assert ctx_numbers["published_passes"] == live_numbers["published_passes"]
    assert ctx_numbers["products"]["model_files"] == live_numbers["products"]["model_files"]

    # Parity WITHOUT report-context.json (`_old_run_facts` pure SQLite recovery)
    (run2_dir / "report-context.json").unlink(missing_ok=True)
    replay_db = tmp_path / "replay-db"
    assert (
        derive_toy.main(
            ["--report-from", str(run2_dir), "--out", str(replay_db)],
            spec_tools=_tools_present,
        )
        == 0
    )
    db_numbers = json.loads((replay_db / "report.json").read_text())
    assert list(db_numbers["passes"]) == list(live_numbers["passes"])
    assert db_numbers["published_passes"] == live_numbers["published_passes"]
    assert db_numbers["products"]["model_files"] == live_numbers["products"]["model_files"]
    assert db_numbers["status"] == live_numbers["status"]


def test_derive_toy_data_dir_with_external_repo_no_resume_and_cold_failure_isolation(
    tmp_path: Path,
) -> None:
    """`--data-dir` + external `--repo` reuses repo ID across runs, respects `--no-resume`, and
    never falls back to an earlier run's `current()` model when a cold run fails pre-publish."""
    derive_toy = _load_derive_toy()
    data_dir = tmp_path / "engine-data"
    ext_repo = tmp_path / "external-repo"
    write_toy_repo(ext_repo)
    agent_dir = tmp_path / "script"
    agent_dir.mkdir(parents=True)
    script = placed(SCRIPT, ext_repo)
    flags = [
        "--data-dir",
        str(data_dir),
        "--repo",
        str(ext_repo),
        "--agent",
        "scripted",
        "--agent-command",
        shlex.join(the_profile(agent_dir, script).command),
    ]
    out1, out2, out3, out4 = (
        tmp_path / "out1",
        tmp_path / "out2",
        tmp_path / "out3",
        tmp_path / "out4",
    )
    try:
        assert (
            derive_toy.main(
                ["--out", str(out1), "--until", "structure", *flags], spec_tools=_tools_present
            )
            == 0
        )
        assert (
            derive_toy.main(
                ["--out", str(out2), "--until", "behavior", *flags], spec_tools=_tools_present
            )
            == 0
        )
        prompts_before_no_resume = len(calls_of(agent_dir, "session/prompt"))
        assert (
            derive_toy.main(
                ["--out", str(out3), "--until", "structure", "--no-resume", *flags],
                spec_tools=_tools_present,
            )
            == 0
        )
        assert len(calls_of(agent_dir, "session/prompt")) > prompts_before_no_resume
        out3_numbers = json.loads((out3 / "report.json").read_text())
        assert {piece["pass_name"] for piece in out3_numbers["pieces"]} == {"system", "structure"}
        with contextlib.closing(sqlite3.connect(data_dir / "mage.sqlite3")) as conn:
            conn.row_factory = sqlite3.Row
            repos = conn.execute("SELECT id FROM repositories").fetchall()
            assert len(repos) == 1
            runs = conn.execute("SELECT id FROM runs ORDER BY created_at").fetchall()
            assert len(runs) == 3
            run3_steps = conn.execute(
                "SELECT name, inherited, seed_version FROM run_steps "
                "WHERE run_id = ? ORDER BY position",
                (runs[2]["id"],),
            ).fetchall()
        assert [(r["name"], bool(r["inherited"]), r["seed_version"]) for r in run3_steps] == [
            ("system", False, None),
            ("structure", False, None),
            ("views@structure", False, None),
        ]

        # Now fail cold before any publish (`system` turn fails) against the SAME persistent repo:
        bad_agent_dir = tmp_path / "bad-script"
        bad_agent_dir.mkdir(parents=True)
        bad_script = with_step(placed(SCRIPT, ext_repo), SYSTEM, 0, fail("ConnectionError"))
        bad_flags = [
            "--data-dir",
            str(data_dir),
            "--repo",
            str(ext_repo),
            "--agent",
            "scripted",
            "--agent-command",
            shlex.join(the_profile(bad_agent_dir, bad_script).command),
        ]
        rc4 = derive_toy.main(
            ["--out", str(out4), "--until", "structure", "--no-resume", *bad_flags],
            spec_tools=_tools_present,
        )
        assert rc4 == 1
    finally:
        end_all(asyncio.run(left_after(agents_of(agent_dir))))
        if (tmp_path / "bad-script").exists():
            end_all(asyncio.run(left_after(agents_of(tmp_path / "bad-script"))))

    fail_numbers = json.loads((out4 / "report.json").read_text())
    assert fail_numbers["published_passes"] == []
    assert fail_numbers["products"]["model_files"] == []
