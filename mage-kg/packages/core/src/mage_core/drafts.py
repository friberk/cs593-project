"""Model-first design drafts port and domain types (`design_drafts`). No IO."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal, NewType, Protocol

from mage_core.errors import DomainError
from mage_core.json import JsonValue
from mage_core.modelstore import ModelVersion, ModelVersionId
from mage_core.repositories import RepositoryId
from mage_core.sysml import SysmlDocument

DesignDraftId = NewType("DesignDraftId", str)
DraftStatus = Literal["drafting", "approved", "reconciled", "abandoned"]


@dataclass(frozen=True)
class DraftScope:
    """Planned and impacted repository target scope computed from `draft_diff`."""

    added_targets: tuple[str, ...] = ()
    modified_targets: tuple[str, ...] = ()
    removed_targets: tuple[str, ...] = ()
    touched_parts: tuple[str, ...] = ()


@dataclass(frozen=True)
class DraftCheckReceipt:
    """Validation and SANY/TLC verification receipt bound to a snapshot's `tree_sha256`."""

    tree_sha256: str
    valid: bool
    problems_count: int
    tlc_violated: int
    tlc_unchecked: int
    checked_at: datetime
    summary_json: str


@dataclass(frozen=True)
class DesignDraft:
    """A durable model-first design draft persisted in `<repo>/.mage/history.sqlite3`."""

    draft_id: DesignDraftId
    base_version_id: ModelVersionId | None
    base_tree: Mapping[str, str]
    branch_name: str | None
    title: str
    status: DraftStatus
    tree: Mapping[str, str]
    planned_scope: DraftScope
    last_check: DraftCheckReceipt | None
    approved_tree_sha: str | None
    approved_at: datetime | None
    approved_by: str | None
    created_at: datetime
    updated_at: datetime


@dataclass(eq=False)
class DraftNotFound(DomainError):
    """The named design draft does not exist for `repository_id`."""

    repository_id: RepositoryId
    draft_id: DesignDraftId


@dataclass(eq=False)
class DraftConflict(DomainError):
    """A lifecycle, approval-hash, or reconcile-merge conflict on a design draft."""

    draft_id: DesignDraftId
    reason: str
    paths: tuple[str, ...] = ()


def tree_sha256(tree: Mapping[str, str]) -> str:
    """Deterministic SHA-256 hex digest of a canonical `{path: blob_sha256}` tree."""
    payload = json.dumps(dict(tree), sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


class DesignDraftStore(Protocol):
    """Durable persistence and atomic reconcile primitive for model-first design drafts."""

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
        """Create a draft in `drafting` status from `seed`, recording `base_tree` and `tree`
        and materializing its editable workspace."""
        ...

    async def list_drafts(
        self,
        repository_id: RepositoryId,
        *,
        status: DraftStatus | None = None,
        branch: str | None = None,
    ) -> tuple[DesignDraft, ...]:
        """List drafts for `repository_id`, optionally filtered by `status` and `branch`."""
        ...

    async def get_draft(
        self, repository_id: RepositoryId, draft_id: DesignDraftId
    ) -> DesignDraft | None:
        """Return `draft_id` for `repository_id`, or `None` if unknown."""
        ...

    async def draft_workspace(self, repository_id: RepositoryId, draft_id: DesignDraftId) -> Path:
        """Return the editable workspace folder, regenerating missing files from `tree`."""
        ...

    async def read_draft_documents(
        self,
        repository_id: RepositoryId,
        draft_id: DesignDraftId,
        *,
        base: bool = False,
        tree: Mapping[str, str] | None = None,
    ) -> tuple[SysmlDocument, ...]:
        """Read the stored documents from an explicit `tree`, `base_tree` (`base=True`), or
        current `tree` (`base=False`), sorted by path, without requiring `published_versions`."""
        ...

    async def save_draft_snapshot(
        self,
        repository_id: RepositoryId,
        draft_id: DesignDraftId,
        documents: Sequence[SysmlDocument] | None = None,
    ) -> DesignDraft:
        """Persist `documents` (or snapshot the draft workspace when `None`) into `blobs` and
        update `tree` and `updated_at`."""
        ...

    async def record_draft_check(
        self,
        repository_id: RepositoryId,
        draft_id: DesignDraftId,
        *,
        receipt: DraftCheckReceipt,
        planned_scope: DraftScope,
    ) -> DesignDraft:
        """Record `receipt` (`last_check`) and refreshed `planned_scope` on the draft."""
        ...

    async def approve_draft(
        self,
        repository_id: RepositoryId,
        draft_id: DesignDraftId,
        *,
        approved_tree_sha: str,
        approved_by: str,
    ) -> DesignDraft:
        """Transition an eligible checked draft to `approved`, binding `approved_tree_sha`."""
        ...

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
        """Atomically publish `merged_tree` (`run_id=draft_id, pass_name="reconcile"`), mark the
        draft `reconciled`, and swap `<repo>/.mage/model/`, `realizations.json`, and `meta.json`
        under `repo_lock`. Supports idempotent crash-recovery retries when already reconciled."""
        ...

    async def abandon_draft(
        self, repository_id: RepositoryId, draft_id: DesignDraftId
    ) -> DesignDraft:
        """Mark a non-reconciled draft `abandoned` without publishing."""
        ...
