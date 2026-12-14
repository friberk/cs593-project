"""Test support for the `DesignDraftStore` port: `FakeDesignDraftStore` and its contract.

Each adapter's tests subclass `DesignDraftStoreContract` as `Test<Adapter>Contract` and override
the `draft_store` and `model_store` fixtures (whose clocks read `NOW`).
"""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Final
from urllib.parse import quote

import pytest

from mage_core.clock import Clock
from mage_core.drafts import (
    DesignDraft,
    DesignDraftId,
    DesignDraftStore,
    DraftCheckReceipt,
    DraftConflict,
    DraftNotFound,
    DraftScope,
    DraftStatus,
    tree_sha256,
)
from mage_core.json import JsonValue
from mage_core.modelstore import ModelStore, ModelVersion, ModelVersionId
from mage_core.repositories import RepositoryId
from mage_core.sysml import SysmlDocument
from mage_core.testing.modelstore import (
    BOOKSHOP,
    FILL,
    PAYMENTS,
    REPO,
    RUN,
    SEED,
    FakeModelStore,
    put,
)

NOW: Final = datetime(2026, 12, 7, 14, 0, tzinfo=UTC)
OTHER_REPO: Final = "repo_b"
DRAFT_1: Final = DesignDraftId("draft-1")
DRAFT_2: Final = DesignDraftId("draft-2")
DRAFT_3: Final = DesignDraftId("draft-3")
VIEWS: Final = SysmlDocument("Bookshop/Views.sysml", "package BookshopViews {}\n")
_DRAFT_FILE_SUFFIXES: Final[frozenset[str]] = frozenset({".sysml", ".tla", ".cfg"})


def _segment(value: str) -> str:
    quoted = quote(value, safe="@")
    if quoted.startswith("."):
        return "%2E" + quoted[1:]
    return quoted or "%"


def _validate_rel_path(rel_path: str) -> PurePosixPath:
    pure = PurePosixPath(rel_path)
    if (
        not rel_path
        or pure.is_absolute()
        or not pure.parts
        or ".." in pure.parts
        or "." in pure.parts
    ):
        raise ValueError(f"Unsafe relative model path: {rel_path!r}")
    return pure


def _tree_and_blobs(documents: Sequence[SysmlDocument]) -> tuple[dict[str, str], dict[str, bytes]]:
    tree: dict[str, str] = {}
    blobs: dict[str, bytes] = {}
    for doc in documents:
        _validate_rel_path(doc.path)
        data = doc.text.encode("utf-8")
        sha = hashlib.sha256(data).hexdigest()
        tree[doc.path] = sha
        blobs[sha] = data
    return tree, blobs


def _read_regular_files(root: Path) -> dict[str, bytes]:
    found: dict[str, bytes] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        here = Path(dirpath)
        dirnames[:] = sorted(
            name for name in dirnames if not name.startswith(".") and not (here / name).is_symlink()
        )
        for name in sorted(filenames):
            if name.startswith("."):
                continue
            if PurePosixPath(name).suffix.lower() not in _DRAFT_FILE_SUFFIXES:
                continue
            entry = here / name
            try:
                mode = entry.lstat().st_mode
            except OSError:
                continue
            if not stat.S_ISREG(mode):
                continue
            found[entry.relative_to(root).as_posix()] = entry.read_bytes()
    return found


def _rmtree_or_unlink(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink(missing_ok=True)
    elif path.is_dir():
        shutil.rmtree(path, ignore_errors=True)


def _replace_workspace(
    drafts_dir: Path, segment: str, tree: Mapping[str, str], blobs: Mapping[str, bytes]
) -> Path:
    drafts_dir.mkdir(parents=True, exist_ok=True)
    workspace = drafts_dir / segment
    opening = drafts_dir / f"{segment}.opening"
    old = drafts_dir / f"{segment}.old"
    _rmtree_or_unlink(opening)
    _rmtree_or_unlink(old)
    opening.mkdir(parents=True)
    for rel_path, sha in sorted(tree.items()):
        pure = _validate_rel_path(rel_path)
        target = opening.joinpath(*pure.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(blobs[sha])
    if workspace.exists() or workspace.is_symlink():
        workspace.rename(old)
    os.rename(opening, workspace)
    _rmtree_or_unlink(old)
    return workspace


def _copy_draft(draft: DesignDraft) -> DesignDraft:
    return replace(
        draft,
        base_tree=dict(draft.base_tree),
        tree=dict(draft.tree),
    )


@dataclass
class _StoredDraft:
    draft: DesignDraft
    seq: int


@dataclass
class _RepoDrafts:
    drafts: dict[DesignDraftId, _StoredDraft] = field(
        default_factory=dict[DesignDraftId, _StoredDraft]
    )
    blobs: dict[str, bytes] = field(default_factory=dict[str, bytes])
    next_seq: int = 1


class FakeDesignDraftStore:
    """In-memory `DesignDraftStore` with regenerable workspaces under `folder`."""

    def __init__(
        self,
        folder: Path,
        *,
        clock: Clock,
        models: FakeModelStore | None = None,
    ) -> None:
        self._folder = folder
        self._clock = clock
        self._models = models or FakeModelStore(folder / "_models", clock=clock)
        self._repositories: dict[RepositoryId, _RepoDrafts] = {}

    def _workspace_dir(self, repository_id: RepositoryId) -> Path:
        return self._folder / quote(repository_id, safe="") / "drafts"

    def _require_entry(
        self, repository_id: RepositoryId, draft_id: DesignDraftId
    ) -> tuple[_RepoDrafts, _StoredDraft]:
        repo = self._repositories.get(repository_id)
        entry = repo.drafts.get(draft_id) if repo is not None else None
        if repo is None or entry is None:
            raise DraftNotFound(repository_id=repository_id, draft_id=draft_id)
        return repo, entry

    async def open_draft(
        self,
        repository_id: RepositoryId,
        draft_id: DesignDraftId,
        *,
        title: str,
        seed: Sequence[SysmlDocument],
        base_version_id: ModelVersionId | None = None,
        branch_name: str | None = None,
    ) -> DesignDraft:
        tree, blobs = _tree_and_blobs(seed)
        repo = self._repositories.setdefault(repository_id, _RepoDrafts())
        if draft_id in repo.drafts:
            raise DraftConflict(draft_id=draft_id, reason=f"draft {draft_id!r} already exists")
        now = self._clock.now()
        draft = DesignDraft(
            draft_id=draft_id,
            base_version_id=base_version_id,
            base_tree=dict(tree),
            branch_name=branch_name,
            title=title,
            status="drafting",
            tree=dict(tree),
            planned_scope=DraftScope(),
            last_check=None,
            approved_tree_sha=None,
            approved_at=None,
            approved_by=None,
            created_at=now,
            updated_at=now,
        )
        repo.blobs.update(blobs)
        seq = repo.next_seq
        repo.next_seq += 1
        repo.drafts[draft_id] = _StoredDraft(draft=draft, seq=seq)
        _replace_workspace(self._workspace_dir(repository_id), _segment(draft_id), tree, repo.blobs)
        return _copy_draft(draft)

    async def list_drafts(
        self,
        repository_id: RepositoryId,
        *,
        status: DraftStatus | None = None,
        branch: str | None = None,
    ) -> tuple[DesignDraft, ...]:
        repo = self._repositories.get(repository_id)
        if repo is None:
            return ()
        entries = [
            entry
            for entry in repo.drafts.values()
            if (status is None or entry.draft.status == status)
            and (branch is None or entry.draft.branch_name == branch)
        ]
        entries.sort(key=lambda item: (item.draft.updated_at, item.seq), reverse=True)
        return tuple(_copy_draft(entry.draft) for entry in entries)

    async def get_draft(
        self, repository_id: RepositoryId, draft_id: DesignDraftId
    ) -> DesignDraft | None:
        repo = self._repositories.get(repository_id)
        if repo is None:
            return None
        entry = repo.drafts.get(draft_id)
        return _copy_draft(entry.draft) if entry is not None else None

    async def draft_workspace(self, repository_id: RepositoryId, draft_id: DesignDraftId) -> Path:
        repo, entry = self._require_entry(repository_id, draft_id)
        drafts_dir = self._workspace_dir(repository_id)
        segment = _segment(draft_id)
        workspace = drafts_dir / segment
        if workspace.is_symlink() or (workspace.exists() and not workspace.is_dir()):
            raise ValueError(f"Unsafe draft workspace path: {workspace}")
        if not workspace.exists():
            _replace_workspace(drafts_dir, segment, entry.draft.tree, repo.blobs)
        return workspace

    async def read_draft_documents(
        self,
        repository_id: RepositoryId,
        draft_id: DesignDraftId,
        *,
        base: bool = False,
        tree: Mapping[str, str] | None = None,
    ) -> tuple[SysmlDocument, ...]:
        repo, entry = self._require_entry(repository_id, draft_id)
        target_tree = (
            dict(tree)
            if tree is not None
            else (entry.draft.base_tree if base else entry.draft.tree)
        )
        return tuple(
            SysmlDocument(path, repo.blobs[target_tree[path]].decode("utf-8"))
            for path in sorted(target_tree)
        )

    async def save_draft_snapshot(
        self,
        repository_id: RepositoryId,
        draft_id: DesignDraftId,
        documents: Sequence[SysmlDocument] | None = None,
    ) -> DesignDraft:
        repo, entry = self._require_entry(repository_id, draft_id)
        if entry.draft.status in ("reconciled", "abandoned"):
            raise DraftConflict(
                draft_id=draft_id, reason=f"cannot modify {entry.draft.status} draft"
            )
        drafts_dir = self._workspace_dir(repository_id)
        segment = _segment(draft_id)
        workspace = drafts_dir / segment
        if documents is not None:
            new_tree, new_blobs = _tree_and_blobs(documents)
            repo.blobs.update(new_blobs)
            _replace_workspace(drafts_dir, segment, new_tree, repo.blobs)
        elif not workspace.exists():
            _replace_workspace(drafts_dir, segment, entry.draft.tree, repo.blobs)
            new_tree = dict(entry.draft.tree)
        elif workspace.is_symlink() or not workspace.is_dir():
            raise ValueError(f"Unsafe draft workspace path: {workspace}")
        else:
            files = _read_regular_files(workspace)
            new_tree = {path: hashlib.sha256(data).hexdigest() for path, data in files.items()}
            for path, data in files.items():
                repo.blobs[new_tree[path]] = data

        entry.draft = replace(entry.draft, tree=new_tree, updated_at=self._clock.now())
        return _copy_draft(entry.draft)

    async def record_draft_check(
        self,
        repository_id: RepositoryId,
        draft_id: DesignDraftId,
        *,
        receipt: DraftCheckReceipt,
        planned_scope: DraftScope,
    ) -> DesignDraft:
        _, entry = self._require_entry(repository_id, draft_id)
        if entry.draft.status in ("reconciled", "abandoned"):
            raise DraftConflict(
                draft_id=draft_id, reason=f"cannot record check on {entry.draft.status} draft"
            )
        entry.draft = replace(
            entry.draft,
            last_check=receipt,
            planned_scope=planned_scope,
            updated_at=self._clock.now(),
        )
        return _copy_draft(entry.draft)

    async def approve_draft(
        self,
        repository_id: RepositoryId,
        draft_id: DesignDraftId,
        *,
        approved_tree_sha: str,
        approved_by: str,
    ) -> DesignDraft:
        _, entry = self._require_entry(repository_id, draft_id)
        draft = entry.draft
        if draft.status not in ("drafting", "approved"):
            raise DraftConflict(draft_id=draft_id, reason=f"cannot approve {draft.status} draft")
        current_sha = tree_sha256(draft.tree)
        if approved_tree_sha != current_sha:
            raise DraftConflict(
                draft_id=draft_id, reason="approved_tree_sha does not match current draft tree"
            )
        receipt = draft.last_check
        if receipt is None or receipt.tree_sha256 != current_sha:
            raise DraftConflict(
                draft_id=draft_id, reason="draft has no matching check receipt for current tree"
            )
        if not receipt.valid or receipt.problems_count != 0 or receipt.tlc_violated != 0:
            raise DraftConflict(
                draft_id=draft_id, reason="draft check receipt has errors or TLC violations"
            )
        now = self._clock.now()
        entry.draft = replace(
            draft,
            status="approved",
            approved_tree_sha=approved_tree_sha,
            approved_at=now,
            approved_by=approved_by,
            updated_at=now,
        )
        return _copy_draft(entry.draft)

    async def commit_reconcile(
        self,
        repository_id: RepositoryId,
        draft_id: DesignDraftId,
        *,
        merged_tree: Mapping[str, str],
        new_blobs: Mapping[str, bytes] | None = None,
        code_version: str,
        realizations: Mapping[str, JsonValue] | None = None,
        checked_version_id: ModelVersionId | None = None,
    ) -> tuple[DesignDraft, ModelVersion]:
        for path in merged_tree:
            _validate_rel_path(path)
        repo, entry = self._require_entry(repository_id, draft_id)
        draft = entry.draft
        if draft.status == "reconciled":
            existing = self._models.find_published(repository_id, str(draft_id), "reconcile")
            if existing is None:
                raise DraftConflict(
                    draft_id=draft_id,
                    reason="draft is marked reconciled without a published version",
                )
            return _copy_draft(draft), existing

        if draft.status != "approved":
            raise DraftConflict(
                draft_id=draft_id, reason=f"draft status is {draft.status!r}, expected 'approved'"
            )
        if draft.approved_tree_sha is None or tree_sha256(draft.tree) != draft.approved_tree_sha:
            raise DraftConflict(
                draft_id=draft_id, reason="draft tree changed since approval (approved_tree_sha)"
            )
        current = await self._models.current(repository_id)
        disk_vid = current.version.id if current is not None else None
        versions = self._models.versions(repository_id)
        newest_vid = versions[0] if versions else None
        if disk_vid != checked_version_id or (
            newest_vid is not None and newest_vid != checked_version_id
        ):
            raise DraftConflict(
                draft_id=draft_id,
                reason="published model version changed before reconcile commit",
            )

        combined_blobs = dict(repo.blobs)
        if new_blobs:
            combined_blobs.update(new_blobs)
        files = {path: combined_blobs[sha].decode("utf-8") for path, sha in merged_tree.items()}
        if new_blobs:
            repo.blobs.update(new_blobs)

        version = self._models.publish_tree(
            repository_id,
            str(draft_id),
            "reconcile",
            files=files,
            code_version=code_version,
            checkpoint=None,
            realizations=realizations,
        )
        entry.draft = replace(draft, status="reconciled", updated_at=version.published_at)
        return _copy_draft(entry.draft), version

    async def abandon_draft(
        self, repository_id: RepositoryId, draft_id: DesignDraftId
    ) -> DesignDraft:
        _, entry = self._require_entry(repository_id, draft_id)
        if entry.draft.status == "reconciled":
            raise DraftConflict(draft_id=draft_id, reason="cannot abandon a reconciled draft")
        if entry.draft.status == "abandoned":
            return _copy_draft(entry.draft)
        entry.draft = replace(entry.draft, status="abandoned", updated_at=self._clock.now())
        return _copy_draft(entry.draft)


def _valid_receipt(
    tree: Mapping[str, str],
    *,
    tlc_unchecked: int = 0,
    summary_json: str = '{"status":"ok"}',
) -> DraftCheckReceipt:
    return DraftCheckReceipt(
        tree_sha256=tree_sha256(tree),
        valid=True,
        problems_count=0,
        tlc_violated=0,
        tlc_unchecked=tlc_unchecked,
        checked_at=NOW,
        summary_json=summary_json,
    )


class DesignDraftStoreContract:
    """Behaviour every `DesignDraftStore` must show."""

    @pytest.fixture
    def draft_store(self) -> DesignDraftStore:
        raise NotImplementedError("override with the draft store under test, clock reading NOW")

    @pytest.fixture
    def model_store(self) -> ModelStore:
        raise NotImplementedError("override with the paired model store under test")

    async def test_empty_repo_has_no_drafts_and_missing_draft_raises_not_found(
        self, draft_store: DesignDraftStore
    ) -> None:
        assert await draft_store.list_drafts(REPO) == ()
        assert await draft_store.get_draft(REPO, DRAFT_1) is None

        with pytest.raises(DraftNotFound) as ws_exc:
            await draft_store.draft_workspace(REPO, DRAFT_1)
        assert (ws_exc.value.repository_id, ws_exc.value.draft_id) == (REPO, DRAFT_1)

        with pytest.raises(DraftNotFound):
            await draft_store.read_draft_documents(REPO, DRAFT_1)

        with pytest.raises(DraftNotFound):
            await draft_store.save_draft_snapshot(REPO, DRAFT_1)

        with pytest.raises(DraftNotFound):
            await draft_store.record_draft_check(
                REPO,
                DRAFT_1,
                receipt=_valid_receipt({}),
                planned_scope=DraftScope(),
            )

        with pytest.raises(DraftNotFound):
            await draft_store.approve_draft(
                REPO,
                DRAFT_1,
                approved_tree_sha=tree_sha256({}),
                approved_by="alice",
            )

        with pytest.raises(DraftNotFound):
            await draft_store.commit_reconcile(
                REPO,
                DRAFT_1,
                merged_tree={},
                code_version="v1",
            )

        with pytest.raises(DraftNotFound):
            await draft_store.abandon_draft(REPO, DRAFT_1)

    async def test_open_draft_persists_base_and_current_trees_and_materializes_workspace(
        self, draft_store: DesignDraftStore
    ) -> None:
        opened = await draft_store.open_draft(
            REPO,
            DRAFT_1,
            title="Add payments",
            seed=[BOOKSHOP, SEED, FILL],
            base_version_id=ModelVersionId("cloned-v1"),
            branch_name="feat/payments",
        )

        assert opened.draft_id == DRAFT_1
        assert opened.base_version_id == ModelVersionId("cloned-v1")
        assert opened.base_tree == opened.tree
        assert opened.branch_name == "feat/payments"
        assert opened.title == "Add payments"
        assert opened.status == "drafting"
        assert opened.planned_scope == DraftScope()
        assert opened.last_check is None
        assert opened.approved_tree_sha is None
        assert opened.approved_at is None
        assert opened.approved_by is None
        assert opened.created_at == NOW
        assert opened.updated_at == NOW

        assert await draft_store.get_draft(REPO, DRAFT_1) == opened
        workspace = await draft_store.draft_workspace(REPO, DRAFT_1)
        assert (workspace / BOOKSHOP.path).read_text(encoding="utf-8") == BOOKSHOP.text
        assert (workspace / SEED.path).read_text(encoding="utf-8") == SEED.text
        assert (workspace / FILL.path).read_text(encoding="utf-8") == FILL.text
        assert await draft_store.read_draft_documents(REPO, DRAFT_1, base=True) == (
            BOOKSHOP,
            FILL,
            SEED,
        )
        assert await draft_store.read_draft_documents(REPO, DRAFT_1, base=False) == (
            BOOKSHOP,
            FILL,
            SEED,
        )

    async def test_open_draft_supports_greenfield_seed_rejects_duplicate_and_isolates_repos(
        self, draft_store: DesignDraftStore
    ) -> None:
        greenfield = await draft_store.open_draft(
            REPO,
            DRAFT_1,
            title="Greenfield design",
            seed=[],
            base_version_id=None,
            branch_name=None,
        )

        assert greenfield.base_version_id is None
        assert greenfield.base_tree == {}
        assert greenfield.tree == {}
        workspace = await draft_store.draft_workspace(REPO, DRAFT_1)
        assert workspace.is_dir()
        assert list(workspace.rglob("*")) == []

        with pytest.raises(DraftConflict) as dup:
            await draft_store.open_draft(REPO, DRAFT_1, title="Duplicate", seed=[SEED])
        assert dup.value.draft_id == DRAFT_1
        assert await draft_store.get_draft(REPO, DRAFT_1) == greenfield

        other = await draft_store.open_draft(OTHER_REPO, DRAFT_1, title="Other repo", seed=[SEED])
        assert other.title == "Other repo"
        assert await draft_store.read_draft_documents(OTHER_REPO, DRAFT_1) == (SEED,)
        assert await draft_store.read_draft_documents(REPO, DRAFT_1) == ()

    async def test_list_drafts_filters_by_status_and_branch_across_concurrent_drafts(
        self, draft_store: DesignDraftStore
    ) -> None:
        d1 = await draft_store.open_draft(
            REPO, DRAFT_1, title="One", seed=[SEED], branch_name="feat/a"
        )
        d2 = await draft_store.open_draft(
            REPO, DRAFT_2, title="Two", seed=[BOOKSHOP], branch_name="feat/a"
        )
        await draft_store.open_draft(
            REPO, DRAFT_3, title="Three", seed=[PAYMENTS], branch_name="feat/b"
        )
        await draft_store.open_draft(
            OTHER_REPO, DRAFT_1, title="Other", seed=[SEED], branch_name="feat/a"
        )

        d2_checked = await draft_store.record_draft_check(
            REPO,
            DRAFT_2,
            receipt=_valid_receipt(d2.tree),
            planned_scope=DraftScope(added_targets=("services/billing.py",)),
        )
        d2_approved = await draft_store.approve_draft(
            REPO,
            DRAFT_2,
            approved_tree_sha=tree_sha256(d2_checked.tree),
            approved_by="alice",
        )
        d3_abandoned = await draft_store.abandon_draft(REPO, DRAFT_3)

        all_repo = await draft_store.list_drafts(REPO)
        assert {d.draft_id for d in all_repo} == {DRAFT_1, DRAFT_2, DRAFT_3}
        assert await draft_store.list_drafts(REPO, status="drafting") == (d1,)
        assert await draft_store.list_drafts(REPO, status="approved") == (d2_approved,)
        assert await draft_store.list_drafts(REPO, status="abandoned") == (d3_abandoned,)
        assert {d.draft_id for d in await draft_store.list_drafts(REPO, branch="feat/a")} == {
            DRAFT_1,
            DRAFT_2,
        }
        assert await draft_store.list_drafts(REPO, status="drafting", branch="feat/a") == (d1,)
        assert await draft_store.list_drafts(REPO, status="approved", branch="feat/b") == ()

    async def test_read_draft_documents_reads_base_and_snapshot_even_when_workspace_deleted(
        self, draft_store: DesignDraftStore
    ) -> None:
        await draft_store.open_draft(REPO, DRAFT_1, title="Adjust", seed=[SEED, BOOKSHOP, FILL])
        workspace = await draft_store.draft_workspace(REPO, DRAFT_1)
        edited_bookshop = SysmlDocument(BOOKSHOP.path, "package Bookshop { part payments; }\n")
        put(workspace, edited_bookshop)
        put(workspace, PAYMENTS)
        (workspace / FILL.path).unlink()

        updated = await draft_store.save_draft_snapshot(REPO, DRAFT_1)
        assert set(updated.tree) == {BOOKSHOP.path, PAYMENTS.path, SEED.path}

        shutil.rmtree(workspace)
        assert await draft_store.read_draft_documents(REPO, DRAFT_1, base=True) == (
            BOOKSHOP,
            FILL,
            SEED,
        )
        assert await draft_store.read_draft_documents(REPO, DRAFT_1, base=False) == (
            edited_bookshop,
            PAYMENTS,
            SEED,
        )

    async def test_workspace_preserves_unsaved_edits_and_regenerates_on_deletion(
        self, draft_store: DesignDraftStore
    ) -> None:
        await draft_store.open_draft(REPO, DRAFT_1, title="Workspace cache", seed=[SEED, BOOKSHOP])
        workspace = await draft_store.draft_workspace(REPO, DRAFT_1)
        put(workspace, PAYMENTS)

        # Repeated draft_workspace keeps unsaved files on disk
        assert await draft_store.draft_workspace(REPO, DRAFT_1) == workspace
        assert (workspace / PAYMENTS.path).read_text(encoding="utf-8") == PAYMENTS.text

        saved = await draft_store.save_draft_snapshot(REPO, DRAFT_1)
        assert set(saved.tree) == {BOOKSHOP.path, PAYMENTS.path, SEED.path}

        # Deleting workspace and asking for workspace or snapshotting regenerates from SQLite
        shutil.rmtree(workspace)
        assert not workspace.exists()
        regenerated = await draft_store.draft_workspace(REPO, DRAFT_1)
        assert regenerated == workspace
        assert (regenerated / PAYMENTS.path).read_text(encoding="utf-8") == PAYMENTS.text

        shutil.rmtree(workspace)
        after_missing_snapshot = await draft_store.save_draft_snapshot(REPO, DRAFT_1)
        assert after_missing_snapshot.tree == saved.tree
        assert (workspace / BOOKSHOP.path).read_text(encoding="utf-8") == BOOKSHOP.text

    async def test_save_draft_snapshot_with_explicit_documents_updates_tree_and_workspace(
        self, draft_store: DesignDraftStore
    ) -> None:
        opened = await draft_store.open_draft(
            REPO, DRAFT_1, title="Explicit", seed=[SEED, BOOKSHOP]
        )
        workspace = await draft_store.draft_workspace(REPO, DRAFT_1)

        updated = await draft_store.save_draft_snapshot(REPO, DRAFT_1, [SEED, PAYMENTS])

        assert updated.base_tree == opened.base_tree
        assert await draft_store.read_draft_documents(REPO, DRAFT_1, base=True) == (BOOKSHOP, SEED)
        assert await draft_store.read_draft_documents(REPO, DRAFT_1, base=False) == (PAYMENTS, SEED)
        assert not (workspace / BOOKSHOP.path).exists()
        assert (workspace / PAYMENTS.path).read_text(encoding="utf-8") == PAYMENTS.text

    async def test_record_draft_check_and_approve_draft_enforce_check_eligibility(
        self, draft_store: DesignDraftStore
    ) -> None:
        opened = await draft_store.open_draft(REPO, DRAFT_1, title="Checks", seed=[SEED, BOOKSHOP])
        sha = tree_sha256(opened.tree)
        scope = DraftScope(
            added_targets=("services/new.py",),
            modified_targets=("services/bookshop.py",),
            removed_targets=("services/old.py",),
            touched_parts=("Bookshop::Bookshop",),
        )

        # Unchecked draft cannot be approved
        with pytest.raises(DraftConflict):
            await draft_store.approve_draft(
                REPO, DRAFT_1, approved_tree_sha=sha, approved_by="alice"
            )

        # Invalid or problem-bearing checks cannot be approved
        await draft_store.record_draft_check(
            REPO,
            DRAFT_1,
            receipt=DraftCheckReceipt(
                tree_sha256=sha,
                valid=False,
                problems_count=2,
                tlc_violated=0,
                tlc_unchecked=0,
                checked_at=NOW,
                summary_json='{"problems":2}',
            ),
            planned_scope=scope,
        )
        with pytest.raises(DraftConflict):
            await draft_store.approve_draft(
                REPO, DRAFT_1, approved_tree_sha=sha, approved_by="alice"
            )

        # TLC-violated check cannot be approved
        await draft_store.record_draft_check(
            REPO,
            DRAFT_1,
            receipt=DraftCheckReceipt(
                tree_sha256=sha,
                valid=True,
                problems_count=0,
                tlc_violated=1,
                tlc_unchecked=0,
                checked_at=NOW,
                summary_json='{"tlc_violated":1}',
            ),
            planned_scope=scope,
        )
        with pytest.raises(DraftConflict):
            await draft_store.approve_draft(
                REPO, DRAFT_1, approved_tree_sha=sha, approved_by="alice"
            )

        # Stale check hash cannot be approved
        await draft_store.record_draft_check(
            REPO,
            DRAFT_1,
            receipt=_valid_receipt({"other": "abc"}),
            planned_scope=scope,
        )
        with pytest.raises(DraftConflict):
            await draft_store.approve_draft(
                REPO, DRAFT_1, approved_tree_sha=sha, approved_by="alice"
            )

        # Clean check (even with tlc_unchecked > 0) allows approval only with exact sha
        clean_receipt = _valid_receipt(opened.tree, tlc_unchecked=1, summary_json='{"ok":true}')
        checked = await draft_store.record_draft_check(
            REPO, DRAFT_1, receipt=clean_receipt, planned_scope=scope
        )
        assert checked.last_check == clean_receipt
        assert checked.planned_scope == scope

        with pytest.raises(DraftConflict):
            await draft_store.approve_draft(
                REPO, DRAFT_1, approved_tree_sha="0" * 64, approved_by="alice"
            )

        approved = await draft_store.approve_draft(
            REPO, DRAFT_1, approved_tree_sha=sha, approved_by="alice"
        )
        assert approved.status == "approved"
        assert approved.approved_tree_sha == sha
        assert approved.approved_at == NOW
        assert approved.approved_by == "alice"
        assert approved.planned_scope == scope
        assert approved.last_check == clean_receipt

    async def test_post_approval_edit_refuses_reconcile_until_rechecked_and_reapproved(
        self, draft_store: DesignDraftStore, model_store: ModelStore
    ) -> None:
        opened = await draft_store.open_draft(REPO, DRAFT_1, title="Reapprove", seed=[SEED])
        sha1 = tree_sha256(opened.tree)
        await draft_store.record_draft_check(
            REPO, DRAFT_1, receipt=_valid_receipt(opened.tree), planned_scope=DraftScope()
        )
        await draft_store.approve_draft(REPO, DRAFT_1, approved_tree_sha=sha1, approved_by="alice")

        # Post-approval snapshot edit invalidates approved_tree_sha at reconcile time
        edited = await draft_store.save_draft_snapshot(REPO, DRAFT_1, [SEED, BOOKSHOP])
        merged_tree, blobs = _tree_and_blobs([SEED, BOOKSHOP, VIEWS])

        with pytest.raises(DraftConflict):
            await draft_store.commit_reconcile(
                REPO,
                DRAFT_1,
                merged_tree=merged_tree,
                new_blobs=blobs,
                code_version="cv-1",
                checked_version_id=None,
            )
        assert await model_store.current(REPO) is None

        # Re-check + re-approve with new hash succeeds and allows reconcile
        sha2 = tree_sha256(edited.tree)
        await draft_store.record_draft_check(
            REPO, DRAFT_1, receipt=_valid_receipt(edited.tree), planned_scope=DraftScope()
        )
        reapproved = await draft_store.approve_draft(
            REPO, DRAFT_1, approved_tree_sha=sha2, approved_by="bob"
        )
        assert reapproved.approved_tree_sha == sha2
        assert reapproved.approved_by == "bob"

        reconciled, version = await draft_store.commit_reconcile(
            REPO,
            DRAFT_1,
            merged_tree=merged_tree,
            new_blobs=blobs,
            code_version="cv-1",
            checked_version_id=None,
        )
        assert reconciled.status == "reconciled"
        assert version.run_id == DRAFT_1
        assert version.pass_name == "reconcile"

    async def test_abandon_draft_marks_non_reconciled_abandoned_and_blocks_mutations(
        self, draft_store: DesignDraftStore, model_store: ModelStore
    ) -> None:
        d1 = await draft_store.open_draft(REPO, DRAFT_1, title="Drafting", seed=[SEED])
        abandoned_1 = await draft_store.abandon_draft(REPO, DRAFT_1)
        assert abandoned_1.status == "abandoned"
        assert await draft_store.abandon_draft(REPO, DRAFT_1) == abandoned_1

        d2 = await draft_store.open_draft(REPO, DRAFT_2, title="Approved", seed=[SEED])
        await draft_store.record_draft_check(
            REPO, DRAFT_2, receipt=_valid_receipt(d2.tree), planned_scope=DraftScope()
        )
        await draft_store.approve_draft(
            REPO, DRAFT_2, approved_tree_sha=tree_sha256(d2.tree), approved_by="alice"
        )
        abandoned_2 = await draft_store.abandon_draft(REPO, DRAFT_2)
        assert abandoned_2.status == "abandoned"
        assert await model_store.current(REPO) is None

        with pytest.raises(DraftConflict):
            await draft_store.save_draft_snapshot(REPO, DRAFT_1, [SEED, BOOKSHOP])
        with pytest.raises(DraftConflict):
            await draft_store.record_draft_check(
                REPO, DRAFT_1, receipt=_valid_receipt(d1.tree), planned_scope=DraftScope()
            )
        with pytest.raises(DraftConflict):
            await draft_store.approve_draft(
                REPO, DRAFT_1, approved_tree_sha=tree_sha256(d1.tree), approved_by="alice"
            )
        with pytest.raises(DraftConflict):
            await draft_store.commit_reconcile(
                REPO,
                DRAFT_2,
                merged_tree=d2.tree,
                code_version="v1",
                checked_version_id=None,
            )

    async def test_commit_reconcile_publishes_checks_version_id_and_is_idempotent_on_retry(
        self, draft_store: DesignDraftStore, model_store: ModelStore
    ) -> None:
        await model_store.begin_run(REPO, RUN, seed=[SEED])
        await model_store.write(REPO, RUN, [BOOKSHOP], message="system")
        v1 = await model_store.publish(REPO, RUN, "system", code_version="cv-1")

        opened = await draft_store.open_draft(
            REPO,
            DRAFT_1,
            title="Add payments",
            seed=[SEED, BOOKSHOP],
            base_version_id=v1.id,
        )

        # Drafting status cannot reconcile
        merged_tree, new_blobs = _tree_and_blobs([SEED, BOOKSHOP, PAYMENTS, VIEWS])
        with pytest.raises(DraftConflict):
            await draft_store.commit_reconcile(
                REPO,
                DRAFT_1,
                merged_tree=merged_tree,
                new_blobs=new_blobs,
                code_version="cv-2",
                checked_version_id=v1.id,
            )

        await draft_store.record_draft_check(
            REPO, DRAFT_1, receipt=_valid_receipt(opened.tree), planned_scope=DraftScope()
        )
        await draft_store.approve_draft(
            REPO, DRAFT_1, approved_tree_sha=tree_sha256(opened.tree), approved_by="alice"
        )

        # Stale or missing checked_version_id is refused without mutating state
        for wrong_vid in (None, ModelVersionId("stale-version")):
            with pytest.raises(DraftConflict):
                await draft_store.commit_reconcile(
                    REPO,
                    DRAFT_1,
                    merged_tree=merged_tree,
                    new_blobs=new_blobs,
                    code_version="cv-2",
                    checked_version_id=wrong_vid,
                )
        still_approved = await draft_store.get_draft(REPO, DRAFT_1)
        assert still_approved is not None
        assert still_approved.status == "approved"
        current_before = await model_store.current(REPO)
        assert current_before is not None
        assert current_before.version == v1

        # Reuses existing blobs from open_draft (only pass newly added blobs in new_blobs)
        views_tree, views_blobs = _tree_and_blobs([VIEWS])
        pay_tree, pay_blobs = _tree_and_blobs([PAYMENTS])
        partial_merged_tree = {**opened.tree, **pay_tree, **views_tree}
        partial_new_blobs = {**pay_blobs, **views_blobs}

        parts: dict[str, JsonValue] = {
            "Payments::Payments": {
                "patterns": ["services/payments/**"],
                "requirements_count": 1,
                "verification_cases": [],
                "violated_verdicts": [],
            }
        }
        reconciled, version = await draft_store.commit_reconcile(
            REPO,
            DRAFT_1,
            merged_tree=partial_merged_tree,
            new_blobs=partial_new_blobs,
            code_version="cv-2",
            realizations=parts,
            checked_version_id=v1.id,
        )
        parts["Payments::Payments"] = "mutated"

        assert reconciled.status == "reconciled"
        assert version.repository_id == REPO
        assert version.run_id == DRAFT_1
        assert version.pass_name == "reconcile"
        assert version.code_version == "cv-2"
        assert version.checkpoint is None
        assert version.published_at == NOW

        current_after = await model_store.current(REPO)
        assert current_after is not None
        assert current_after.version == version
        assert current_after.documents == (BOOKSHOP, PAYMENTS, VIEWS, SEED)
        assert await model_store.published(REPO, version.id) == current_after
        assert await model_store.list_versions(REPO) == (version, v1)

        # Reconciled draft refuses further mutations / abandon
        with pytest.raises(DraftConflict):
            await draft_store.abandon_draft(REPO, DRAFT_1)
        with pytest.raises(DraftConflict):
            await draft_store.save_draft_snapshot(REPO, DRAFT_1, [SEED])
        with pytest.raises(DraftConflict):
            await draft_store.record_draft_check(
                REPO, DRAFT_1, receipt=_valid_receipt(opened.tree), planned_scope=DraftScope()
            )
        with pytest.raises(DraftConflict):
            await draft_store.approve_draft(
                REPO, DRAFT_1, approved_tree_sha=tree_sha256(opened.tree), approved_by="alice"
            )

        # Crash-recovery retry when reconciled is idempotent and does not duplicate versions
        retried_draft, retried_version = await draft_store.commit_reconcile(
            REPO,
            DRAFT_1,
            merged_tree=merged_tree,
            new_blobs=new_blobs,
            code_version="cv-2",
            realizations=parts,
            checked_version_id=v1.id,
        )
        assert retried_draft == reconciled
        assert retried_version == version
        assert await model_store.list_versions(REPO) == (version, v1)

        # If a newer version publishes afterwards, retrying reconcile never clobbers it
        await model_store.begin_run(REPO, "run_later", seed=[SEED])
        v_later = await model_store.publish(REPO, "run_later", "system", code_version="cv-3")
        older_draft, older_version = await draft_store.commit_reconcile(
            REPO,
            DRAFT_1,
            merged_tree=merged_tree,
            new_blobs=new_blobs,
            code_version="cv-2",
            realizations=None,
            checked_version_id=v1.id,
        )
        assert older_draft == reconciled
        assert older_version == version
        latest_current = await model_store.current(REPO)
        assert latest_current is not None
        assert latest_current.version == v_later

    async def test_read_draft_documents_reads_explicit_tree_across_concurrent_snapshots(
        self, draft_store: DesignDraftStore
    ) -> None:
        first = await draft_store.open_draft(REPO, DRAFT_1, title="Explicit tree", seed=[SEED])
        workspace = await draft_store.draft_workspace(REPO, DRAFT_1)
        put(workspace, BOOKSHOP)
        snap1 = await draft_store.save_draft_snapshot(REPO, DRAFT_1)

        # Concurrent snapshot replaces workspace with different documents
        await draft_store.save_draft_snapshot(REPO, DRAFT_1, [SEED, PAYMENTS])

        assert await draft_store.read_draft_documents(REPO, DRAFT_1, tree=first.tree) == (SEED,)
        assert await draft_store.read_draft_documents(REPO, DRAFT_1, tree=snap1.tree) == (
            BOOKSHOP,
            SEED,
        )

    async def test_save_draft_snapshot_ignores_non_model_backup_and_binary_files(
        self, draft_store: DesignDraftStore
    ) -> None:
        await draft_store.open_draft(REPO, DRAFT_1, title="Suffix filter", seed=[SEED])
        workspace = await draft_store.draft_workspace(REPO, DRAFT_1)

        put(workspace, BOOKSHOP)
        upper_sysml = SysmlDocument("Bookshop/Upper.SYSML", "package Upper {}\n")
        tla_doc = SysmlDocument("Bookshop/Spec.tla", "---- MODULE Spec ----\n====\n")
        cfg_doc = SysmlDocument("Bookshop/Spec.cfg", "SPECIFICATION Spec\n")
        put(workspace, upper_sysml)
        put(workspace, tla_doc)
        put(workspace, cfg_doc)

        # Editor backups, scratch text, and binary artifacts must be ignored
        (workspace / "Bookshop.sysml~").write_text("backup", encoding="utf-8")
        (workspace / "Bookshop.sysml.swp").write_bytes(b"\x00\xff\xfe")
        (workspace / "artifact.bin").write_bytes(b"\xff\xfe\xfd\x00")
        (workspace / "notes.md").write_text("notes", encoding="utf-8")

        snap = await draft_store.save_draft_snapshot(REPO, DRAFT_1)
        assert set(snap.tree) == {
            SEED.path,
            BOOKSHOP.path,
            upper_sysml.path,
            tla_doc.path,
            cfg_doc.path,
        }
        docs = await draft_store.read_draft_documents(REPO, DRAFT_1)
        assert docs == (BOOKSHOP, cfg_doc, tla_doc, upper_sysml, SEED)
