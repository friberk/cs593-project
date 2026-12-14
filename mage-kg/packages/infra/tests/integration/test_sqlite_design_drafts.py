"""Contract & SQLite-specific integration tests for `SqliteModelStore` design drafts."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import pytest
from mage_core.drafts import (
    DesignDraftId,
    DesignDraftStore,
    DraftCheckReceipt,
    DraftConflict,
    DraftNotFound,
    DraftScope,
    tree_sha256,
)
from mage_core.json import JsonValue
from mage_core.modelstore import ModelStore, ModelVersionId
from mage_core.repositories import RepositoryId, RepositoryNotFound
from mage_core.sysml import SysmlDocument
from mage_core.testing.clock import FakeClock
from mage_core.testing.drafts import (
    DRAFT_1,
    DRAFT_2,
    NOW,
    VIEWS,
    DesignDraftStoreContract,
)
from mage_core.testing.modelstore import (
    BOOKSHOP,
    PAYMENTS,
    REPO,
    RUN,
    SEED,
    put,
)
from mage_infra.fs.layout import RepoMageLayout
from mage_infra.fs.lock import repo_lock
from mage_infra.modelstore import SqliteModelStore

type StartStore = Callable[[], SqliteModelStore]


def _make_store(
    tmp_path: Path, *, repo_name: str = REPO, clock: FakeClock | None = None
) -> SqliteModelStore:
    repos_root = tmp_path / "repos"
    work_root = tmp_path / "work"

    async def resolve_repo(repository_id: RepositoryId) -> Path:
        if repository_id == "missing":
            raise RepositoryNotFound(repository_id)
        folder = repos_root / (repo_name if repository_id == REPO else repository_id)
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    return SqliteModelStore(
        repo_dir=resolve_repo,
        work_dir=lambda repository_id: work_root / repository_id,
        clock=clock or FakeClock(NOW),
    )


def _write_meta(
    meta_path: Path,
    *,
    version_id: str,
    run_id: str,
    pass_name: str,
    code_version: str,
    published_at: str,
) -> None:
    payload = {
        "id": version_id,
        "run_id": run_id,
        "pass_name": pass_name,
        "code_version": code_version,
        "published_at": published_at,
    }
    meta_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _tree_and_blobs(documents: list[SysmlDocument]) -> tuple[dict[str, str], dict[str, bytes]]:
    tree: dict[str, str] = {}
    blobs: dict[str, bytes] = {}
    for doc in documents:
        data = doc.text.encode("utf-8")
        sha = hashlib.sha256(data).hexdigest()
        tree[doc.path] = sha
        blobs[sha] = data
    return tree, blobs


@pytest.fixture
def start(tmp_path: Path) -> StartStore:
    def _start() -> SqliteModelStore:
        return _make_store(tmp_path)

    return _start


class TestSqliteDesignDraftStoreContract(DesignDraftStoreContract):
    @pytest.fixture
    def sqlite_store(self, tmp_path: Path) -> SqliteModelStore:
        return _make_store(tmp_path)

    @pytest.fixture
    def draft_store(self, sqlite_store: SqliteModelStore) -> DesignDraftStore:
        return sqlite_store

    @pytest.fixture
    def model_store(self, sqlite_store: SqliteModelStore) -> ModelStore:
        return sqlite_store


async def test_schema_creates_design_drafts_table_and_non_unique_active_index(
    tmp_path: Path, start: StartStore
) -> None:
    store = start()
    await store.open_draft(REPO, DRAFT_1, title="One", seed=[SEED], branch_name="feat/x")
    await store.open_draft(REPO, DRAFT_2, title="Two", seed=[BOOKSHOP], branch_name="feat/x")

    layout = RepoMageLayout(tmp_path / "repos" / REPO)
    assert layout.gitignore.is_file()
    assert not (layout.root / "history.sqlite3-wal").exists()

    with closing(sqlite3.connect(layout.history)) as conn:
        journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        cols = {row[1] for row in conn.execute("PRAGMA table_info(design_drafts)").fetchall()}
        indexes = {
            row[1]: row[2] for row in conn.execute("PRAGMA index_list(design_drafts)").fetchall()
        }

    assert journal_mode == "delete"
    assert cols == {
        "draft_id",
        "base_version_id",
        "base_tree_json",
        "branch_name",
        "title",
        "status",
        "tree_json",
        "planned_scope_json",
        "last_check_json",
        "approved_tree_sha",
        "approved_at",
        "approved_by",
        "created_at",
        "updated_at",
    }
    assert "idx_design_drafts_active" in indexes
    assert indexes["idx_design_drafts_active"] == 0  # non-unique partial index


async def test_read_paths_handle_missing_history_without_writing(
    tmp_path: Path, start: StartStore
) -> None:
    store = start()
    repo_root = tmp_path / "repos" / REPO
    repo_root.mkdir(parents=True)
    layout = RepoMageLayout(repo_root)

    # Fresh repository without history.sqlite3
    assert await store.list_drafts(REPO) == ()
    assert await store.get_draft(REPO, DRAFT_1) is None
    with pytest.raises(DraftNotFound):
        await store.read_draft_documents(REPO, DRAFT_1)
    with pytest.raises(DraftNotFound):
        await store.draft_workspace(REPO, DRAFT_1)
    assert not layout.history.exists()
    assert not layout.root.exists()


async def test_repository_not_found_propagates_without_disk_writes(
    tmp_path: Path, start: StartStore
) -> None:
    store = start()

    with pytest.raises(RepositoryNotFound):
        await store.open_draft("missing", DRAFT_1, title="Missing", seed=[SEED])
    with pytest.raises(RepositoryNotFound):
        await store.list_drafts("missing")
    with pytest.raises(RepositoryNotFound):
        await store.get_draft("missing", DRAFT_1)
    assert not (tmp_path / "repos" / "missing").exists()


async def test_fresh_clone_base_tree_json_works_without_published_versions_history(
    tmp_path: Path, start: StartStore
) -> None:
    store = start()
    repo_root = tmp_path / "repos" / REPO
    layout = RepoMageLayout(repo_root)
    layout.model.mkdir(parents=True)
    (layout.model / SEED.path).write_text(SEED.text, encoding="utf-8")
    (layout.model / BOOKSHOP.path).write_text(BOOKSHOP.text, encoding="utf-8")
    cloned_vid = ModelVersionId("cloned-version-sha")
    _write_meta(
        layout.meta,
        version_id=cloned_vid,
        run_id="remote-run",
        pass_name="views",
        code_version="cv-remote",
        published_at=NOW.isoformat(),
    )
    assert not layout.history.exists()

    opened = await store.open_draft(
        REPO,
        DRAFT_1,
        title="Fresh clone adjust",
        seed=[SEED, BOOKSHOP],
        base_version_id=cloned_vid,
        branch_name="feat/clone-adjust",
    )
    assert opened.base_version_id == cloned_vid

    workspace = await store.draft_workspace(REPO, DRAFT_1)
    assert workspace == tmp_path / "work" / REPO / "drafts" / DRAFT_1
    put(workspace, PAYMENTS)
    edited = await store.save_draft_snapshot(REPO, DRAFT_1)

    # Base documents still come from base_tree_json even though published_versions is empty
    assert await store.read_draft_documents(REPO, DRAFT_1, base=True) == (BOOKSHOP, SEED)
    assert await store.read_draft_documents(REPO, DRAFT_1, base=False) == (
        BOOKSHOP,
        PAYMENTS,
        SEED,
    )
    assert await store.list_versions(REPO) == ()

    await store.record_draft_check(
        REPO,
        DRAFT_1,
        receipt=DraftCheckReceipt(
            tree_sha256=tree_sha256(edited.tree),
            valid=True,
            problems_count=0,
            tlc_violated=0,
            tlc_unchecked=0,
            checked_at=NOW,
            summary_json="{}",
        ),
        planned_scope=DraftScope(added_targets=("services/payments.py",)),
    )
    await store.approve_draft(
        REPO,
        DRAFT_1,
        approved_tree_sha=tree_sha256(edited.tree),
        approved_by="alice",
    )

    merged_tree, new_blobs = _tree_and_blobs([SEED, BOOKSHOP, PAYMENTS, VIEWS])
    reconciled, version = await store.commit_reconcile(
        REPO,
        DRAFT_1,
        merged_tree=merged_tree,
        new_blobs=new_blobs,
        code_version="cv-2",
        checked_version_id=cloned_vid,
    )
    assert reconciled.status == "reconciled"
    current = await store.current(REPO)
    assert current is not None
    assert current.version == version
    assert current.documents == (BOOKSHOP, PAYMENTS, VIEWS, SEED)


async def test_workspace_cache_auto_regenerates_skips_symlinks_and_confines_paths(
    tmp_path: Path, start: StartStore
) -> None:
    store = start()
    outside = tmp_path / "secret.txt"
    outside.write_text("SECRET", encoding="utf-8")

    await store.open_draft(REPO, DRAFT_1, title="Cache", seed=[SEED, BOOKSHOP])
    workspace = await store.draft_workspace(REPO, DRAFT_1)
    assert workspace == tmp_path / "work" / REPO / "drafts" / DRAFT_1

    # Dotted files and symlinks inside workspace are ignored by save_draft_snapshot
    (workspace / ".DS_Store").write_text("junk", encoding="utf-8")
    (workspace / ".git").mkdir()
    (workspace / ".git" / "config").write_text("git", encoding="utf-8")
    os.symlink(outside, workspace / "Escape.sysml")
    put(workspace, PAYMENTS)

    snap = await store.save_draft_snapshot(REPO, DRAFT_1)
    assert set(snap.tree) == {SEED.path, BOOKSHOP.path, PAYMENTS.path}

    # Removing entire work folder (e.g., remove_repository or switching work root) regenerates
    shutil.rmtree(tmp_path / "work" / REPO)
    assert not workspace.exists()
    regenerated = await start().draft_workspace(REPO, DRAFT_1)
    assert regenerated == workspace
    assert (regenerated / PAYMENTS.path).read_text(encoding="utf-8") == PAYMENTS.text

    # Traversal draft_id stays confined inside work/<repo>/drafts/
    escaped = await store.open_draft(REPO, DesignDraftId("../escape"), title="Safe", seed=[SEED])
    escaped_ws = await store.draft_workspace(REPO, escaped.draft_id)
    assert escaped_ws.parent == tmp_path / "work" / REPO / "drafts"
    assert not escaped_ws.name.startswith(".")

    # Unsafe document path in seed/snapshot is rejected
    with pytest.raises(ValueError, match="Unsafe"):
        await store.open_draft(
            REPO,
            DesignDraftId("bad-path"),
            title="Bad",
            seed=[SysmlDocument("../outside.sysml", "package Bad;\n")],
        )


async def test_commit_reconcile_writes_and_clears_realizations_and_refuses_disk_conflict(
    tmp_path: Path, start: StartStore
) -> None:
    store = start()
    layout = RepoMageLayout(tmp_path / "repos" / REPO)
    await store.begin_run(REPO, RUN, seed=[SEED])
    await store.write(REPO, RUN, [BOOKSHOP], message="system")
    v1 = await store.publish(REPO, RUN, "system", code_version="cv-1")

    opened = await store.open_draft(
        REPO, DRAFT_1, title="Realize", seed=[SEED, BOOKSHOP], base_version_id=v1.id
    )
    await store.record_draft_check(
        REPO,
        DRAFT_1,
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
    await store.approve_draft(
        REPO, DRAFT_1, approved_tree_sha=tree_sha256(opened.tree), approved_by="alice"
    )

    # Simulate another publish landing on disk while draft was preparing reconcile
    await store.write(REPO, RUN, [PAYMENTS], message="structure")
    v2 = await store.publish(REPO, RUN, "structure", code_version="cv-1")

    merged_tree, blobs = _tree_and_blobs([SEED, BOOKSHOP, PAYMENTS, VIEWS])
    with pytest.raises(DraftConflict):
        await store.commit_reconcile(
            REPO,
            DRAFT_1,
            merged_tree=merged_tree,
            new_blobs=blobs,
            code_version="cv-2",
            checked_version_id=v1.id,  # stale vs disk v2!
        )
    draft_after_conflict = await store.get_draft(REPO, DRAFT_1)
    assert draft_after_conflict is not None
    assert draft_after_conflict.status == "approved"

    # Committing with updated checked_version_id=v2 succeeds and writes realizations.json
    parts: dict[str, JsonValue] = {
        "Payments::Payments": {
            "patterns": ["services/payments/**"],
            "requirements_count": 1,
            "verification_cases": [],
            "violated_verdicts": [],
        }
    }
    _, v3 = await store.commit_reconcile(
        REPO,
        DRAFT_1,
        merged_tree=merged_tree,
        new_blobs=blobs,
        code_version="cv-2",
        realizations=parts,
        checked_version_id=v2.id,
    )
    assert layout.realizations.is_file()
    assert json.loads(layout.realizations.read_text(encoding="utf-8")) == {
        "version_id": str(v3.id),
        "parts": parts,
    }
    assert json.loads(layout.meta.read_text(encoding="utf-8"))["id"] == str(v3.id)

    # Subsequent reconcile without realizations removes stale realizations.json
    d2 = await store.open_draft(
        REPO, DRAFT_2, title="Clear real", seed=[SEED, BOOKSHOP, PAYMENTS], base_version_id=v3.id
    )
    await store.record_draft_check(
        REPO,
        DRAFT_2,
        receipt=DraftCheckReceipt(
            tree_sha256=tree_sha256(d2.tree),
            valid=True,
            problems_count=0,
            tlc_violated=0,
            tlc_unchecked=0,
            checked_at=NOW,
            summary_json="{}",
        ),
        planned_scope=DraftScope(),
    )
    await store.approve_draft(
        REPO, DRAFT_2, approved_tree_sha=tree_sha256(d2.tree), approved_by="alice"
    )
    _, v4 = await store.commit_reconcile(
        REPO,
        DRAFT_2,
        merged_tree=merged_tree,
        new_blobs=blobs,
        code_version="cv-3",
        realizations=None,
        checked_version_id=v3.id,
    )
    assert v4 != v3
    assert not layout.realizations.exists()


async def test_commit_reconcile_crash_recovery_swaps_only_when_still_newest(
    tmp_path: Path, start: StartStore
) -> None:
    store = start()
    layout = RepoMageLayout(tmp_path / "repos" / REPO)
    await store.begin_run(REPO, RUN, seed=[SEED])
    await store.write(REPO, RUN, [BOOKSHOP], message="system")
    v1 = await store.publish(REPO, RUN, "system", code_version="cv-1")

    opened = await store.open_draft(
        REPO, DRAFT_1, title="Crash recovery", seed=[SEED, BOOKSHOP], base_version_id=v1.id
    )
    await store.record_draft_check(
        REPO,
        DRAFT_1,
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
    await store.approve_draft(
        REPO, DRAFT_1, approved_tree_sha=tree_sha256(opened.tree), approved_by="alice"
    )

    merged_tree, blobs = _tree_and_blobs([SEED, BOOKSHOP, PAYMENTS, VIEWS])
    parts: dict[str, JsonValue] = {
        "Payments::Payments": {
            "patterns": ["services/payments/**"],
            "requirements_count": 2,
            "verification_cases": [],
            "violated_verdicts": [],
        }
    }
    reconciled, v_rec = await store.commit_reconcile(
        REPO,
        DRAFT_1,
        merged_tree=merged_tree,
        new_blobs=blobs,
        code_version="cv-2",
        realizations=parts,
        checked_version_id=v1.id,
    )

    # Case 1: Simulate crash between DB commit and disk swap (disk still holds v1, no realizations)
    _write_meta(
        layout.meta,
        version_id=v1.id,
        run_id=RUN,
        pass_name="system",
        code_version="cv-1",
        published_at=NOW.isoformat(),
    )
    (layout.model / PAYMENTS.path).unlink()
    (layout.model / VIEWS.path).unlink()
    layout.realizations.unlink()

    recovered_draft, recovered_version = await start().commit_reconcile(
        REPO,
        DRAFT_1,
        merged_tree=merged_tree,
        new_blobs=blobs,
        code_version="cv-2",
        realizations=parts,
        checked_version_id=v1.id,
    )
    assert recovered_draft == reconciled
    assert recovered_version == v_rec
    current = await store.current(REPO)
    assert current is not None
    assert current.version == v_rec
    assert current.documents == (BOOKSHOP, PAYMENTS, VIEWS, SEED)
    assert json.loads(layout.realizations.read_text(encoding="utf-8")) == {
        "version_id": str(v_rec.id),
        "parts": parts,
    }

    # Case 2: Another publication lands AFTER v_rec; retrying DRAFT_1 must NOT overwrite newer disk
    await store.write(REPO, RUN, [BOOKSHOP], message="newer")
    v_newer = await store.publish(REPO, RUN, "structure", code_version="cv-3")
    retried_draft, retried_version = await start().commit_reconcile(
        REPO,
        DRAFT_1,
        merged_tree=merged_tree,
        new_blobs=blobs,
        code_version="cv-2",
        realizations=parts,
        checked_version_id=v1.id,
    )
    assert retried_draft == reconciled
    assert retried_version == v_rec
    latest = await store.current(REPO)
    assert latest is not None
    assert latest.version == v_newer
    assert not layout.realizations.exists()


async def test_commit_reconcile_rolls_back_atomically_on_missing_blob_and_reads_skip_lock(
    tmp_path: Path, start: StartStore
) -> None:
    store = start()
    repo_root = tmp_path / "repos" / REPO
    opened = await store.open_draft(REPO, DRAFT_1, title="Atomic", seed=[SEED])
    await store.record_draft_check(
        REPO,
        DRAFT_1,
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
    await store.approve_draft(
        REPO, DRAFT_1, approved_tree_sha=tree_sha256(opened.tree), approved_by="alice"
    )

    # Missing blob SHA in merged_tree triggers rollback: new_blobs not kept, status still approved
    with pytest.raises(KeyError):
        await store.commit_reconcile(
            REPO,
            DRAFT_1,
            merged_tree={"Missing.sysml": "deadbeef" * 8},
            new_blobs={"abcd" * 16: b"unused"},
            code_version="cv-1",
            checked_version_id=None,
        )
    draft_after = await store.get_draft(REPO, DRAFT_1)
    assert draft_after is not None
    assert draft_after.status == "approved"
    assert await store.list_versions(REPO) == ()

    # Read-only queries succeed even while repo_lock is held
    with repo_lock(repo_root, blocking=True):
        assert len(await store.list_drafts(REPO)) == 1
        assert await store.get_draft(REPO, DRAFT_1) == draft_after
        assert await store.read_draft_documents(REPO, DRAFT_1) == (SEED,)


async def test_commit_reconcile_rejects_published_version_ahead_of_disk_meta_json(
    tmp_path: Path, start: StartStore
) -> None:
    store = start()
    layout = RepoMageLayout(tmp_path / "repos" / REPO)

    # 1. Greenfield draft (checked_version_id=None) with concurrent publish row ahead of meta.json
    green_draft = await store.open_draft(REPO, DRAFT_1, title="Green race", seed=[SEED])
    await store.record_draft_check(
        REPO,
        DRAFT_1,
        receipt=DraftCheckReceipt(
            tree_sha256=tree_sha256(green_draft.tree),
            valid=True,
            problems_count=0,
            tlc_violated=0,
            tlc_unchecked=0,
            checked_at=NOW,
            summary_json="{}",
        ),
        planned_scope=DraftScope(),
    )
    await store.approve_draft(
        REPO, DRAFT_1, approved_tree_sha=tree_sha256(green_draft.tree), approved_by="alice"
    )

    with closing(sqlite3.connect(layout.history)) as conn:
        conn.execute(
            """
            INSERT INTO published_versions(
                id, run_id, pass_name, code_version, published_at, tree_json, checkpoint_json
            )
            VALUES ('v-ahead-green', 'run_concurrent', 'system', 'cv-1', ?, ?, NULL)
            """,
            (NOW.isoformat(), json.dumps(green_draft.tree, sort_keys=True)),
        )
        conn.commit()
    assert not layout.meta.exists()

    merged_tree, new_blobs = _tree_and_blobs([SEED, BOOKSHOP, VIEWS])
    with pytest.raises(DraftConflict):
        await store.commit_reconcile(
            REPO,
            DRAFT_1,
            merged_tree=merged_tree,
            new_blobs=new_blobs,
            code_version="cv-1",
            checked_version_id=None,
        )
    still_approved_green = await store.get_draft(REPO, DRAFT_1)
    assert still_approved_green is not None
    assert still_approved_green.status == "approved"

    # 2. Brownfield draft (checked_version_id=v1.id) where newer row v2 is in DB ahead of disk v1
    await store.begin_run(REPO, RUN, seed=[SEED, BOOKSHOP])
    v1 = await store.publish(REPO, RUN, "system", code_version="cv-1")
    brown_draft = await store.open_draft(
        REPO, DRAFT_2, title="Brown race", seed=[SEED, BOOKSHOP], base_version_id=v1.id
    )
    await store.record_draft_check(
        REPO,
        DRAFT_2,
        receipt=DraftCheckReceipt(
            tree_sha256=tree_sha256(brown_draft.tree),
            valid=True,
            problems_count=0,
            tlc_violated=0,
            tlc_unchecked=0,
            checked_at=NOW,
            summary_json="{}",
        ),
        planned_scope=DraftScope(),
    )
    await store.approve_draft(
        REPO, DRAFT_2, approved_tree_sha=tree_sha256(brown_draft.tree), approved_by="alice"
    )

    # Simulate _publish inserting v2 into published_versions before acquiring repo_lock to swap disk
    with closing(sqlite3.connect(layout.history)) as conn:
        conn.execute(
            """
            INSERT INTO published_versions(
                id, run_id, pass_name, code_version, published_at, tree_json, checkpoint_json
            )
            VALUES ('v-ahead-brown', 'run_concurrent_2', 'structure', 'cv-1', ?, ?, NULL)
            """,
            (NOW.isoformat(), json.dumps(brown_draft.tree, sort_keys=True)),
        )
        conn.commit()
    assert json.loads(layout.meta.read_text(encoding="utf-8"))["id"] == v1.id

    with pytest.raises(DraftConflict):
        await store.commit_reconcile(
            REPO,
            DRAFT_2,
            merged_tree=merged_tree,
            new_blobs=new_blobs,
            code_version="cv-2",
            checked_version_id=v1.id,
        )
    still_approved_brown = await store.get_draft(REPO, DRAFT_2)
    assert still_approved_brown is not None
    assert still_approved_brown.status == "approved"
    assert json.loads(layout.meta.read_text(encoding="utf-8"))["id"] == v1.id
