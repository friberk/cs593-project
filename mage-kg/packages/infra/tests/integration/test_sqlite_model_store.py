"""Adapter-specific integration tests for `SqliteModelStore` and read-only SQLite helpers."""

import hashlib
import json
import os
import shutil
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

import pytest
from mage_core.json import JsonValue
from mage_core.modelstore import (
    CheckpointMetadata,
    ModelVersionId,
    TurnConflict,
    views_projection_pass,
)
from mage_core.repositories import RepositoryId, RepositoryNotFound
from mage_core.specs import SPEC_SUFFIXES
from mage_core.sysml import SysmlDocument
from mage_core.testing.clock import FakeClock
from mage_core.testing.modelstore import (
    BILLING,
    BOOKSHOP,
    CONFIG,
    FILL,
    NOW,
    PAYMENTS,
    REPO,
    RUN,
    SEED,
    TRACE,
    checkout_files,
    model_files,
    put,
)
from mage_infra.fs.layout import RepoMageLayout
from mage_infra.fs.lock import repo_lock
from mage_infra.modelstore import SqliteModelStore
from mage_infra.modelstore.sqlite import files_at, versions

type StartStore = Callable[[], SqliteModelStore]


def _make_store(tmp_path: Path, *, repo_name: str = REPO) -> SqliteModelStore:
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
        clock=FakeClock(NOW),
    )


def _write_meta(
    meta_path: Path,
    *,
    version_id: str,
    run_id: str,
    pass_name: str,
    code_version: str,
    published_at: str,
    checkpoint: dict[str, object] | None = None,
) -> None:
    payload: dict[str, object] = {
        "id": version_id,
        "run_id": run_id,
        "pass_name": pass_name,
        "code_version": code_version,
        "published_at": published_at,
    }
    if checkpoint is not None:
        payload["checkpoint"] = checkpoint
    meta_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


@pytest.fixture
def start(tmp_path: Path) -> StartStore:
    def _start() -> SqliteModelStore:
        return _make_store(tmp_path)

    return _start


async def test_schema_uses_default_rollback_journal_busy_timeout_and_five_tables(
    tmp_path: Path, start: StartStore
) -> None:
    store = start()
    await store.begin_run(REPO, RUN, seed=[SEED])
    await store.write(REPO, RUN, [BOOKSHOP], message="system")
    await store.publish(REPO, RUN, "system", code_version="v1")

    layout = RepoMageLayout(tmp_path / "repos" / REPO)
    assert layout.history.is_file()
    assert not (layout.root / "history.sqlite3-wal").exists()
    assert not (layout.root / "history.sqlite3-shm").exists()

    with closing(sqlite3.connect(layout.history)) as conn:
        journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        published_cols = {
            row[1] for row in conn.execute("PRAGMA table_info(published_versions)").fetchall()
        }

    assert journal_mode == "delete"
    assert tables == {"blobs", "draft_commits", "turns", "published_versions", "design_drafts"}
    assert published_cols == {
        "id",
        "run_id",
        "pass_name",
        "code_version",
        "published_at",
        "tree_json",
        "checkpoint_json",
    }


async def test_async_resolver_propagates_repository_not_found_without_disk_writes(
    tmp_path: Path, start: StartStore
) -> None:
    store = start()

    with pytest.raises(RepositoryNotFound):
        await store.begin_run("missing", RUN, seed=[SEED])

    with pytest.raises(RepositoryNotFound):
        await store.current("missing")

    assert not (tmp_path / "repos" / "missing").exists()


async def test_version_id_matches_canonical_sha256_and_never_creates_dot_git(
    tmp_path: Path, start: StartStore
) -> None:
    store = start()
    await store.begin_run(REPO, RUN, seed=[SEED])
    await store.write(REPO, RUN, [BOOKSHOP, FILL], message="spec")
    version = await store.publish(REPO, RUN, "specification", code_version="cv-1")

    tree = {
        doc.path: hashlib.sha256(doc.text.encode("utf-8")).hexdigest()
        for doc in (SEED, BOOKSHOP, FILL)
    }
    expected_payload = json.dumps(
        [RUN, "specification", "cv-1", tree],
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    expected_id = hashlib.sha256(expected_payload).hexdigest()

    assert version.id == ModelVersionId(expected_id)

    layout = RepoMageLayout(tmp_path / "repos" / REPO)
    assert not (layout.root / ".git").exists()
    assert not (layout.model / ".git").exists()
    assert layout.meta.is_file()
    assert (layout.model / BOOKSHOP.path).read_text(encoding="utf-8") == BOOKSHOP.text
    assert (layout.model / FILL.path).read_text(encoding="utf-8") == FILL.text


async def test_open_turn_places_checkout_under_work_turns_and_recovers_opening_dir(
    tmp_path: Path, start: StartStore
) -> None:
    store = start()
    await store.begin_run(REPO, RUN, seed=[SEED])
    await store.write(REPO, RUN, [BOOKSHOP], message="system")

    turn = "structure/Bookshop/structure.before.0"
    segment = quote(turn, safe="@")
    turns_dir = tmp_path / "work" / REPO / RUN / "turns"
    opening = turns_dir / f"{segment}.opening"
    opening.mkdir(parents=True)
    (opening / "StalePartial.sysml").write_text("stale", encoding="utf-8")

    checkout = await store.open_turn(REPO, RUN, turn)

    assert checkout.folder == turns_dir / segment
    assert not opening.exists()
    assert not (checkout.folder / ".git").exists()
    assert checkout_files(checkout.folder) == {
        BOOKSHOP.path: BOOKSHOP.text,
        SEED.path: SEED.text,
    }


async def test_open_turn_preserves_in_progress_edits_and_merged_turn_materializes_latest_draft(
    start: StartStore,
) -> None:
    store = start()
    await store.begin_run(REPO, RUN, seed=[SEED])
    await store.write(REPO, RUN, [BOOKSHOP], message="system")

    first = await store.open_turn(REPO, RUN, "cut")
    put(first.folder, PAYMENTS)

    reopened = await start().open_turn(REPO, RUN, "cut")
    assert reopened == first
    assert model_files(reopened.folder)[PAYMENTS.path] == PAYMENTS.text

    assert await store.close_turn(REPO, RUN, "cut") is True
    assert not first.folder.exists()

    # Re-entering a merged turn materializes latest draft commits (holding PAYMENTS)
    after_merge = await start().open_turn(REPO, RUN, "cut")
    assert model_files(after_merge.folder)[PAYMENTS.path] == PAYMENTS.text
    assert await start().close_turn(REPO, RUN, "cut") is False
    assert not after_merge.folder.exists()


async def test_close_turn_after_crash_before_folder_removal_cleans_up_and_returns_false(
    start: StartStore,
) -> None:
    store = start()
    await store.begin_run(REPO, RUN, seed=[SEED])
    checkout = await store.open_turn(REPO, RUN, "cut")
    put(checkout.folder, PAYMENTS)
    assert await store.close_turn(REPO, RUN, "cut") is True

    # Simulate a leftover folder if a crash happened after commit and before rmtree
    checkout.folder.mkdir(parents=True)
    put(checkout.folder, PAYMENTS)

    assert await start().close_turn(REPO, RUN, "cut") is False
    assert not checkout.folder.exists()


async def test_turn_conflict_rolls_back_db_and_preserves_checkout_on_disk(
    start: StartStore,
) -> None:
    store = start()
    await store.begin_run(REPO, RUN, seed=[SEED])
    await store.write(REPO, RUN, [BOOKSHOP], message="system")
    t1 = await store.open_turn(REPO, RUN, "t1")
    t2 = await store.open_turn(REPO, RUN, "t2")
    put(t1.folder, SysmlDocument(BOOKSHOP.path, "package Bookshop { part a; }\n"))
    put(t2.folder, SysmlDocument(BOOKSHOP.path, "package Bookshop { part b; }\n"))
    assert await store.close_turn(REPO, RUN, "t1") is True

    draft_before = await store.documents(REPO, RUN)
    with pytest.raises(TurnConflict) as exc_info:
        await store.close_turn(REPO, RUN, "t2")

    assert exc_info.value.turn == "t2"
    assert exc_info.value.paths == (BOOKSHOP.path,)
    assert await store.documents(REPO, RUN) == draft_before
    assert model_files(t2.folder)[BOOKSHOP.path] == "package Bookshop { part b; }\n"


async def test_repair_handles_all_publish_crash_points(tmp_path: Path, start: StartStore) -> None:
    store = start()
    await store.begin_run(REPO, RUN, seed=[SEED])
    await store.write(REPO, RUN, [BOOKSHOP], message="v1")
    v1 = await store.publish(REPO, RUN, "system", code_version="cv1")

    layout = RepoMageLayout(tmp_path / "repos" / REPO)
    publishing = layout.root / ".publishing"
    model_old = layout.root / ".model.old"

    # Crash A: incomplete .publishing/ without meta.json -> begin_run discards .publishing/
    (publishing / "model").mkdir(parents=True)
    (publishing / "model" / "Incomplete.sysml").write_text("broken", encoding="utf-8")
    await start().begin_run(REPO, "run_repair_a", seed=[SEED])
    assert not publishing.exists()
    cur = await store.current(REPO)
    assert cur is not None
    assert cur.version.id == v1.id

    # Crash B: .publishing/meta.json + .publishing/model/ exist alongside old model/ -> promotes new
    (publishing / "model").mkdir(parents=True)
    (publishing / "model" / "Mage.sysml").write_text(SEED.text, encoding="utf-8")
    (publishing / "model" / "Bookshop.sysml").write_text("package PromotedB;\n", encoding="utf-8")
    _write_meta(
        publishing / "meta.json",
        version_id="vid-b",
        run_id="run_b",
        pass_name="structure",
        code_version="cv-b",
        published_at=NOW.isoformat(),
    )
    await start().begin_run(REPO, "run_repair_b", seed=[SEED])
    assert not publishing.exists()
    assert not model_old.exists()
    cur_b = await store.current(REPO)
    assert cur_b is not None
    assert cur_b.version.id == ModelVersionId("vid-b")
    assert (layout.model / "Bookshop.sysml").read_text(encoding="utf-8") == "package PromotedB;\n"

    # Crash C: model/ moved to .model.old/, .publishing/model/ + .publishing/meta.json present
    layout.model.rename(model_old)
    (publishing / "model").mkdir(parents=True)
    (publishing / "model" / "Mage.sysml").write_text("package PromotedC;\n", encoding="utf-8")
    _write_meta(
        publishing / "meta.json",
        version_id="vid-c",
        run_id="run_c",
        pass_name="behavior",
        code_version="cv-c",
        published_at=NOW.isoformat(),
    )
    await start().begin_run(REPO, "run_repair_c", seed=[SEED])
    assert not publishing.exists()
    assert not model_old.exists()
    cur_c = await store.current(REPO)
    assert cur_c is not None
    assert cur_c.version.id == ModelVersionId("vid-c")
    assert (layout.model / "Mage.sysml").read_text(encoding="utf-8") == "package PromotedC;\n"

    # Crash D: .publishing/model/ already moved to model/, .publishing/meta.json not yet replaced
    layout.model.rename(model_old)
    layout.model.mkdir()
    (layout.model / "Mage.sysml").write_text("package PromotedD;\n", encoding="utf-8")
    publishing.mkdir(parents=True)
    _write_meta(
        publishing / "meta.json",
        version_id="vid-d",
        run_id="run_d",
        pass_name="verification",
        code_version="cv-d",
        published_at=NOW.isoformat(),
    )
    await start().begin_run(REPO, "run_repair_d", seed=[SEED])
    assert not publishing.exists()
    assert not model_old.exists()
    cur_d = await store.current(REPO)
    assert cur_d is not None
    assert cur_d.version.id == ModelVersionId("vid-d")

    # Crash E: meta.json already replaced, .model.old/ & empty .publishing/ left behind
    model_old.mkdir()
    (model_old / "Stale.sysml").write_text("stale", encoding="utf-8")
    publishing.mkdir()
    await start().begin_run(REPO, "run_repair_e", seed=[SEED])
    assert not model_old.exists()
    assert not publishing.exists()
    cur_e = await store.current(REPO)
    assert cur_e is not None
    assert cur_e.version.id == ModelVersionId("vid-d")

    # Crash F: .model.old/ present while model/ missing and no .publishing/meta.json -> restores old
    layout.model.rename(model_old)
    (publishing / "model").mkdir(parents=True)
    await start().begin_run(REPO, "run_repair_f", seed=[SEED])
    assert not model_old.exists()
    assert not publishing.exists()
    assert (layout.model / "Mage.sysml").read_text(encoding="utf-8") == "package PromotedD;\n"


async def test_reentering_older_pass_publish_does_not_overwrite_newer_pass_on_disk(
    tmp_path: Path, start: StartStore
) -> None:
    store = start()
    await store.begin_run(REPO, RUN, seed=[SEED])
    await store.write(REPO, RUN, [BOOKSHOP], message="system")
    v_sys = await store.publish(REPO, RUN, "system", code_version="v1")

    await store.write(REPO, RUN, [PAYMENTS], message="structure")
    v_struct = await store.publish(REPO, RUN, "structure", code_version="v1")

    # Re-entering older pass returns its ModelVersion without clobbering disk
    retried_sys = await start().publish(REPO, RUN, "system", code_version="v1")
    assert retried_sys == v_sys

    current = await store.current(REPO)
    assert current is not None
    assert current.version == v_struct
    assert {doc.path for doc in current.documents} == {SEED.path, BOOKSHOP.path, PAYMENTS.path}

    # Conversely, if newest version's model/ was deleted, retrying newest pass restores it
    layout = RepoMageLayout(tmp_path / "repos" / REPO)
    shutil.rmtree(layout.model)
    retried_struct = await start().publish(REPO, RUN, "structure", code_version="v1")
    assert retried_struct == v_struct
    restored = await store.current(REPO)
    assert restored is not None
    assert restored.version == v_struct
    assert {doc.path for doc in restored.documents} == {SEED.path, BOOKSHOP.path, PAYMENTS.path}


async def test_published_and_published_for_run_ignore_disk_edits_and_do_not_create_history_db(
    tmp_path: Path, start: StartStore
) -> None:
    store = start()
    repo_root = tmp_path / "repos" / REPO
    repo_root.mkdir(parents=True)
    layout = RepoMageLayout(repo_root)

    # Fresh repo without history.sqlite3
    assert await store.published(REPO, ModelVersionId("v1")) is None
    assert await store.published_for_run(REPO, RUN) is None
    assert await store.list_versions(REPO) == ()
    assert not layout.history.exists()
    assert not layout.root.exists()

    await store.begin_run(REPO, RUN, seed=[SEED])
    await store.write(REPO, RUN, [BOOKSHOP, FILL], message="spec")
    v1 = await store.publish(REPO, RUN, "specification", code_version="v1")

    # Tamper with disk model/ and meta.json
    (layout.model / BOOKSHOP.path).write_text("package Tampered;\n", encoding="utf-8")
    (layout.model / "Extra.sysml").write_text("package Extra;\n", encoding="utf-8")
    layout.meta.unlink()

    by_run = await store.published_for_run(REPO, RUN)
    by_id = await store.published(REPO, v1.id)
    assert by_run is not None
    assert by_id == by_run
    assert by_run.version == v1
    assert by_run.documents == (BOOKSHOP, SEED)
    assert by_run.texts == (FILL,)


async def test_current_is_strictly_read_only_on_fresh_clone_without_history_or_lock(
    tmp_path: Path, start: StartStore
) -> None:
    store = start()
    repo_root = tmp_path / "repos" / REPO
    layout = RepoMageLayout(repo_root)

    # Returns None cleanly before meta.json / model/ exist
    assert await store.current(REPO) is None

    # Fresh clone: committed .mage/meta.json + .mage/model/ only (no history.sqlite3, no .lock)
    layout.model.mkdir(parents=True)
    (layout.model / "Bookshop").mkdir()
    (layout.model / BOOKSHOP.path).write_text(BOOKSHOP.text, encoding="utf-8")
    (layout.model / FILL.path).write_text(FILL.text, encoding="utf-8")
    cp_dict: dict[str, object] = {
        "last_semantic_stage": "specification",
        "completed_stages": ["system", "structure", "specification"],
        "code_version": "cv-clone",
        "digests_sha256": "a" * 64,
        "graph_sha256": "b" * 64,
        "workflow_revision": 23,
        "effective_policies": {"review": "behavior-specification"},
    }
    _write_meta(
        layout.meta,
        version_id="cloned-vid",
        run_id="cloned-run",
        pass_name="specification",
        code_version="cv-clone",
        published_at=NOW.isoformat(),
        checkpoint=cp_dict,
    )
    # Also verify current() does NOT run _repair() or acquire repo_lock
    stray_publishing = layout.root / ".publishing"
    stray_publishing.mkdir()
    (stray_publishing / "meta.json").write_text("{}", encoding="utf-8")

    with repo_lock(repo_root, blocking=True):
        # Hold repo_lock to verify current() does not acquire it and leaves .publishing untouched
        model = await store.current(REPO)

    assert model is not None
    assert model.version.id == ModelVersionId("cloned-vid")
    assert model.version.repository_id == REPO
    assert model.version.run_id == "cloned-run"
    assert model.version.pass_name == "specification"
    assert model.version.code_version == "cv-clone"
    assert model.version.published_at == NOW
    assert model.version.checkpoint is not None
    assert model.version.checkpoint.last_semantic_stage == "specification"
    assert model.documents == (BOOKSHOP,)
    assert model.texts == (FILL,)
    assert not layout.history.exists()
    assert stray_publishing.exists()

    # Missing model/ or missing meta.json returns None
    shutil.rmtree(layout.model)
    assert await store.current(REPO) is None


async def test_current_and_close_turn_skip_symlinks_and_dotted_files(
    tmp_path: Path, start: StartStore
) -> None:
    store = start()
    outside = tmp_path / "secret.txt"
    outside.write_text("SECRET", encoding="utf-8")
    outside_dir = tmp_path / "secret_dir"
    outside_dir.mkdir()
    (outside_dir / "Leak.sysml").write_text("package Leak;\n", encoding="utf-8")

    await store.begin_run(REPO, RUN, seed=[SEED])
    checkout = await store.open_turn(REPO, RUN, "cut")
    put(checkout.folder, BOOKSHOP)
    (checkout.folder / ".DS_Store").write_text("junk", encoding="utf-8")
    (checkout.folder / ".git").mkdir()
    (checkout.folder / ".git" / "Hidden.sysml").write_text("package Git;\n", encoding="utf-8")
    os.symlink(outside, checkout.folder / "Link.sysml")
    os.symlink(outside_dir, checkout.folder / "linked_dir")

    assert await store.close_turn(REPO, RUN, "cut") is True
    assert await store.documents(REPO, RUN) == (BOOKSHOP, SEED)

    await store.publish(REPO, RUN, "system", code_version="v1")
    layout = RepoMageLayout(tmp_path / "repos" / REPO)
    (layout.model / ".DS_Store").write_text("junk", encoding="utf-8")
    (layout.model / ".hidden").mkdir()
    (layout.model / ".hidden" / "Skip.sysml").write_text("package Skip;\n", encoding="utf-8")
    os.symlink(outside, layout.model / "Escape.sysml")
    os.symlink(outside_dir, layout.model / "escape_dir")

    cur = await store.current(REPO)
    assert cur is not None
    assert cur.documents == (BOOKSHOP, SEED)


async def test_checkpoint_metadata_list_versions_and_begin_run_from(start: StartStore) -> None:
    store = start()
    policies: dict[str, JsonValue] = {
        "review": "behavior-specification",
        "stage_effort": {"structure": "medium"},
    }
    cp = CheckpointMetadata(
        last_semantic_stage="structure",
        completed_stages=("system", "structure"),
        code_version="v1",
        digests_sha256="1" * 64,
        graph_sha256="2" * 64,
        workflow_revision=23,
        effective_policies=policies,
    )

    await store.begin_run(REPO, RUN, seed=[SEED])
    await store.write(REPO, RUN, [BOOKSHOP, PAYMENTS, FILL], message="structure")
    v_struct = await store.publish(REPO, RUN, "structure", code_version="v1", checkpoint=cp)
    policies["review"] = "off"

    assert v_struct.checkpoint is not None
    assert v_struct.checkpoint.effective_policies["review"] == "behavior-specification"

    views_doc = SysmlDocument("Bookshop/Views.sysml", "package Views {}\n")
    await store.write(REPO, RUN, [views_doc], message="views")
    v_proj = await store.publish(REPO, RUN, views_projection_pass("structure"), code_version="v1")

    assert await store.list_versions(REPO) == (v_proj, v_struct)
    assert await store.list_versions(REPO, include_projections=False) == (v_struct,)

    fetched = await store.published(REPO, v_struct.id)
    assert fetched is not None
    assert fetched.version == v_struct
    assert fetched.documents == (BOOKSHOP, PAYMENTS, SEED)
    assert fetched.texts == (FILL,)

    with pytest.raises(ValueError, match="views projection"):
        await store.begin_run_from(REPO, "run_bad_proj", v_proj.id)
    with pytest.raises(ValueError, match="Unknown model version"):
        await store.begin_run_from(REPO, "run_bad_missing", ModelVersionId("missing"))

    await store.begin_run_from(REPO, "run_2", v_struct.id)
    assert await store.documents(REPO, "run_2") == (BOOKSHOP, PAYMENTS, SEED)
    assert await store.texts(REPO, "run_2", suffixes=SPEC_SUFFIXES) == (FILL,)

    # Idempotent retry preserves edits on run_2
    await store.write(REPO, "run_2", [BILLING], message="behavior")
    await store.begin_run_from(REPO, "run_2", v_struct.id)
    assert await store.documents(REPO, "run_2") == (BOOKSHOP, BILLING, PAYMENTS, SEED)


async def test_versions_and_files_at_helpers_are_read_only(
    tmp_path: Path, start: StartStore
) -> None:
    store = start()
    history_db = RepoMageLayout(tmp_path / "repos" / REPO).history

    assert versions(history_db) == []
    assert files_at(history_db, "missing") == {}
    assert not history_db.exists()

    await store.begin_run(REPO, RUN, seed=[SEED])
    await store.write(REPO, RUN, [BOOKSHOP, FILL, CONFIG, TRACE], message="all")
    v_sys = await store.publish(REPO, RUN, "system", code_version="v1")
    await store.write(REPO, RUN, [PAYMENTS], message="struct")
    v_struct = await store.publish(REPO, RUN, "structure", code_version="v1")

    assert versions(history_db) == [
        (v_struct.id, RUN, "structure"),
        (v_sys.id, RUN, "system"),
    ]
    assert files_at(history_db, v_sys.id) == {
        BOOKSHOP.path: BOOKSHOP.text,
        SEED.path: SEED.text,
    }
    assert files_at(history_db, v_struct.id, (".sysml", ".tla", ".cfg")) == {
        BOOKSHOP.path: BOOKSHOP.text,
        PAYMENTS.path: PAYMENTS.text,
        CONFIG.path: CONFIG.text,
        FILL.path: FILL.text,
        SEED.path: SEED.text,
    }
    assert files_at(history_db, "unknown-id") == {}


async def test_sqlite_model_store_supports_paths_with_spaces_and_percent(tmp_path: Path) -> None:
    store = _make_store(tmp_path, repo_name="My Repo %20 #1")
    await store.begin_run(REPO, RUN, seed=[SEED])
    await store.write(REPO, RUN, [BOOKSHOP], message="system")
    v1 = await store.publish(REPO, RUN, "system", code_version="v1")

    history_db = RepoMageLayout(tmp_path / "repos" / "My Repo %20 #1").history
    assert versions(history_db) == [(v1.id, RUN, "system")]
    assert files_at(history_db, v1.id) == {BOOKSHOP.path: BOOKSHOP.text, SEED.path: SEED.text}

    by_run = await store.published_for_run(REPO, RUN)
    cur = await store.current(REPO)
    assert by_run is not None
    assert by_run.version == v1
    assert cur is not None
    assert cur.version == v1


async def test_turn_file_deletion_and_dotted_turn_segment_stay_confined(
    tmp_path: Path, start: StartStore
) -> None:
    store = start()
    await store.begin_run(REPO, RUN, seed=[SEED])
    await store.write(REPO, RUN, [BOOKSHOP, PAYMENTS], message="init")

    # Deleting a file in a turn removes it from the draft upon close_turn
    delete_turn = await store.open_turn(REPO, RUN, "cleanup")
    (delete_turn.folder / PAYMENTS.path).unlink()
    assert await store.close_turn(REPO, RUN, "cleanup") is True
    assert await store.documents(REPO, RUN) == (BOOKSHOP, SEED)

    # Leading dots or traversal components stay confined inside turns/
    turns_dir = tmp_path / "work" / REPO / RUN / "turns"
    dot_turn = await store.open_turn(REPO, RUN, "../escape")
    assert dot_turn.folder.parent == turns_dir
    assert not dot_turn.folder.name.startswith(".")
    assert await store.close_turn(REPO, RUN, "../escape") is False


async def test_publish_writes_realizations_json_stamped_with_version_id_and_layout_path(
    tmp_path: Path, start: StartStore
) -> None:
    store = start()
    repo_root = tmp_path / "repos" / REPO
    layout = RepoMageLayout(repo_root)
    assert layout.realizations == repo_root / ".mage" / "realizations.json"

    await store.begin_run(REPO, RUN, seed=[SEED])
    await store.write(REPO, RUN, [BOOKSHOP, PAYMENTS], message="structure")
    parts: dict[str, JsonValue] = {
        "Payments::Payments": {
            "patterns": ["services/payments/**"],
            "requirements_count": 3,
            "verification_cases": ["VerifyChargeOrder"],
            "violated_verdicts": ["Payments::InvoiceRace"],
        }
    }

    v_struct = await store.publish(REPO, RUN, "structure", code_version="v1", realizations=parts)

    assert layout.realizations.is_file()
    meta = json.loads(layout.meta.read_text(encoding="utf-8"))
    payload = json.loads(layout.realizations.read_text(encoding="utf-8"))
    assert payload == {"version_id": str(v_struct.id), "parts": parts}
    assert payload["version_id"] == meta["id"]

    # Deleting realizations.json on disk and retrying newest pass restores it cleanly
    layout.realizations.unlink()
    retried = await start().publish(REPO, RUN, "structure", code_version="v1", realizations=parts)
    assert retried == v_struct
    assert json.loads(layout.realizations.read_text(encoding="utf-8")) == payload

    # Publishing a newer pass without realizations removes stale earlier realizations.json
    await store.write(REPO, RUN, [BILLING], message="behavior")
    v_beh = await store.publish(REPO, RUN, "behavior", code_version="v1")
    assert v_beh != v_struct
    assert not layout.realizations.exists()


async def test_reentering_older_pass_does_not_overwrite_newer_realizations_json(
    tmp_path: Path, start: StartStore
) -> None:
    store = start()
    layout = RepoMageLayout(tmp_path / "repos" / REPO)
    await store.begin_run(REPO, RUN, seed=[SEED])
    await store.write(REPO, RUN, [BOOKSHOP], message="system")
    old_parts: dict[str, JsonValue] = {
        "Bookshop::Bookshop": {
            "patterns": [],
            "requirements_count": 0,
            "verification_cases": [],
            "violated_verdicts": [],
        }
    }
    v_sys = await store.publish(REPO, RUN, "system", code_version="v1", realizations=old_parts)

    await store.write(REPO, RUN, [PAYMENTS], message="structure")
    new_parts: dict[str, JsonValue] = {
        "Payments::Payments": {
            "patterns": ["services/payments/**"],
            "requirements_count": 1,
            "verification_cases": [],
            "violated_verdicts": [],
        }
    }
    v_struct = await store.publish(
        REPO, RUN, "structure", code_version="v1", realizations=new_parts
    )

    retried = await start().publish(REPO, RUN, "system", code_version="v1", realizations=old_parts)
    assert retried == v_sys
    assert json.loads(layout.realizations.read_text(encoding="utf-8")) == {
        "version_id": str(v_struct.id),
        "parts": new_parts,
    }


async def test_repair_promotes_and_cleans_staged_realizations_json(
    tmp_path: Path, start: StartStore
) -> None:
    store = start()
    layout = RepoMageLayout(tmp_path / "repos" / REPO)
    await store.begin_run(REPO, RUN, seed=[SEED])
    await store.write(REPO, RUN, [BOOKSHOP], message="v1")
    v1_parts: dict[str, JsonValue] = {
        "Bookshop::Bookshop": {
            "patterns": ["bookshop/**"],
            "requirements_count": 0,
            "verification_cases": [],
            "violated_verdicts": [],
        }
    }
    v1 = await store.publish(REPO, RUN, "system", code_version="cv1", realizations=v1_parts)

    publishing = layout.root / ".publishing"
    # Crash before staged meta.json: incomplete .publishing/realizations.json is discarded
    (publishing / "model").mkdir(parents=True)
    (publishing / "realizations.json").write_text(
        json.dumps({"version_id": "incomplete", "parts": {}}),
        encoding="utf-8",
    )
    await start().begin_run(REPO, "run_repair_real_a", seed=[SEED])
    assert not publishing.exists()
    assert json.loads(layout.realizations.read_text(encoding="utf-8"))["version_id"] == v1.id

    # Crash with staged meta.json + staged model + staged realizations.json -> promotes both
    (publishing / "model").mkdir(parents=True)
    (publishing / "model" / "Mage.sysml").write_text(SEED.text, encoding="utf-8")
    promoted_parts = {"Payments::Payments": {"patterns": ["p.py"], "requirements_count": 1}}
    (publishing / "realizations.json").write_text(
        json.dumps({"version_id": "vid-real-b", "parts": promoted_parts}),
        encoding="utf-8",
    )
    _write_meta(
        publishing / "meta.json",
        version_id="vid-real-b",
        run_id="run_b",
        pass_name="structure",
        code_version="cv-b",
        published_at=NOW.isoformat(),
    )
    await start().begin_run(REPO, "run_repair_real_b", seed=[SEED])
    assert not publishing.exists()
    assert json.loads(layout.meta.read_text(encoding="utf-8"))["id"] == "vid-real-b"
    assert json.loads(layout.realizations.read_text(encoding="utf-8")) == {
        "version_id": "vid-real-b",
        "parts": promoted_parts,
    }

    # Crash after staged realizations.json already replaced layout.realizations, before meta.json
    publishing.mkdir(parents=True)
    layout.realizations.write_text(
        json.dumps({"version_id": "vid-real-c", "parts": {}}),
        encoding="utf-8",
    )
    _write_meta(
        publishing / "meta.json",
        version_id="vid-real-c",
        run_id="run_c",
        pass_name="behavior",
        code_version="cv-c",
        published_at=NOW.isoformat(),
    )
    await start().begin_run(REPO, "run_repair_real_c", seed=[SEED])
    assert not publishing.exists()
    assert json.loads(layout.meta.read_text(encoding="utf-8"))["id"] == "vid-real-c"
    assert json.loads(layout.realizations.read_text(encoding="utf-8"))["version_id"] == "vid-real-c"
