"""`fake_app` wires the fakes the way the engine and the SQLite schema tie them together."""

from mage_core.specs import SpecConfig
from mage_core.sysml import SysmlDocument
from mage_core.testing.app import PLAIN_FOLDER, REPOSITORY, WAIT_S, HeldJob, fake_app, start_run
from mage_core.testing.specs import FakeSpecChecker


async def test_removing_a_repository_row_cascades_to_its_runs_and_their_events() -> None:
    async with fake_app() as app:
        held = HeldJob()
        await app.ports.jobs.define(held.definition)
        held.release()
        gone = await app.store()
        kept = await app.store(PLAIN_FOLDER)
        runs = [await start_run(app.ports, repository.id) for repository in (gone, kept)]
        for run in runs:
            await app.ports.jobs.wait(run.id, timeout_s=WAIT_S)

        await app.ports.repositories.remove(gone.id)

        assert await app.ports.runs.list_all(repository_id=gone.id) == []
        assert [run.id for run in await app.ports.runs.list_all()] == [runs[1].id]
        remaining = await app.ports.events.after(0)
        assert {e.run_id for e in remaining if e.run_id is not None} == {runs[1].id}


async def test_an_engine_opened_after_another_keeps_its_index_records_and_graph_files() -> None:
    async with fake_app() as first:
        repository = await first.index(REPOSITORY)
        index = await first.indexes.get(repository.id)

    async with fake_app(after=first) as second:
        assert await second.indexes.get(repository.id) == index
        assert second.stores.graph_files == first.stores.graph_files
        assert await second.graphs.version(repository.id) is None  # its memory starts empty


async def test_fake_app_wires_runfiles_onto_app_ports() -> None:
    async with fake_app() as app:
        assert app.ports.runfiles is not None
        assert await app.ports.runfiles.frozen("repo_x", "run_x") is None


async def test_fake_app_wires_specs_onto_app_ports() -> None:
    async with fake_app() as app:
        assert isinstance(app.ports.specs, FakeSpecChecker)
        run = await app.ports.specs.check(
            [SysmlDocument("A.tla", "---- MODULE A ----\n====")],
            "A",
            SpecConfig("A", ""),
            deadline_s=5.0,
        )
        assert run.outcome == "holds"


async def test_fake_app_wires_drafts_paired_with_models_onto_app_ports() -> None:
    from mage_core.drafts import DesignDraftId, DraftCheckReceipt, DraftScope, tree_sha256
    from mage_core.testing.drafts import NOW, FakeDesignDraftStore

    async with fake_app() as first:
        assert isinstance(first.ports.drafts, FakeDesignDraftStore)
        opened = await first.ports.drafts.open_draft(
            "repo_x",
            DesignDraftId("draft-x"),
            title="Add X",
            seed=[SysmlDocument("Mage.sysml", "package Mage;\n")],
        )
        await first.ports.drafts.record_draft_check(
            "repo_x",
            opened.draft_id,
            receipt=DraftCheckReceipt(
                tree_sha256=tree_sha256(opened.tree),
                valid=True,
                problems_count=0,
                tlc_violated=0,
                tlc_unchecked=0,
                checked_at=NOW,
                summary_json="{}",
            ),
            planned_scope=DraftScope(),
        )
        await first.ports.drafts.approve_draft(
            "repo_x",
            opened.draft_id,
            approved_tree_sha=tree_sha256(opened.tree),
            approved_by="alice",
        )
        _, version = await first.ports.drafts.commit_reconcile(
            "repo_x",
            opened.draft_id,
            merged_tree=opened.tree,
            code_version="cv-1",
            checked_version_id=None,
        )
        current = await first.ports.models.current("repo_x")
        assert current is not None
        assert current.version == version

    async with fake_app(after=first) as second:
        reloaded = await second.ports.drafts.get_draft("repo_x", DesignDraftId("draft-x"))
        assert reloaded is not None
        assert reloaded.status == "reconciled"


async def test_fake_app_wires_drift_check_onto_app_ports() -> None:
    from datetime import UTC, datetime

    from mage_core.modelstore import ModelVersion, ModelVersionId
    from mage_core.testing.drift import FakeDriftCheck
    from mage_core.usecases.ports import DriftSummary

    async with fake_app() as app:
        assert isinstance(app.ports.drift_check, FakeDriftCheck)
        baseline = ModelVersion(
            id=ModelVersionId("v1"),
            repository_id="repo_x",
            run_id="run_1",
            pass_name="verdicts",
            code_version="cv-1",
            published_at=datetime(2026, 12, 7, 10, 0, tzinfo=UTC),
        )
        summary = await app.ports.drift_check.check_drift("repo_x", baseline)
        assert summary == DriftSummary(drifted_parts=(), requires_full=False)
