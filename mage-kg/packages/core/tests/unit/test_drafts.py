"""Unit tests for core design-draft domain types, errors, and canonical tree hashing."""

from __future__ import annotations

import pickle
from datetime import UTC, datetime

import pytest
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
from mage_core.errors import DomainError
from mage_core.modelstore import ModelVersionId

NOW = datetime(2026, 12, 7, 14, 0, tzinfo=UTC)


def test_tree_sha256_is_order_independent_and_sensitive_to_path_or_blob_changes() -> None:
    tree_a = {"Bookshop.sysml": "aaa", "Bookshop/Payments.sysml": "bbb"}
    tree_b = {"Bookshop/Payments.sysml": "bbb", "Bookshop.sysml": "aaa"}
    tree_c = {"Bookshop/Payments.sysml": "ccc", "Bookshop.sysml": "aaa"}

    assert tree_sha256(tree_a) == tree_sha256(tree_b)
    assert tree_sha256(tree_a) != tree_sha256(tree_c)


def test_draft_value_objects_and_status_values() -> None:
    status: DraftStatus = "drafting"
    scope = DraftScope(
        added_targets=("services/billing.py",),
        modified_targets=("services/payments/api.py",),
        removed_targets=("services/legacy.py",),
        touched_parts=("Payments::Payments", "Billing::Billing"),
    )
    receipt = DraftCheckReceipt(
        tree_sha256=tree_sha256({"Bookshop.sysml": "aaa"}),
        valid=True,
        problems_count=0,
        tlc_violated=0,
        tlc_unchecked=0,
        checked_at=NOW,
        summary_json="{}",
    )
    draft = DesignDraft(
        draft_id=DesignDraftId("draft-1"),
        base_version_id=ModelVersionId("v1"),
        base_tree={"Bookshop.sysml": "aaa"},
        branch_name="feat/billing",
        title="Add billing",
        status=status,
        tree={"Bookshop.sysml": "aaa", "Bookshop/Billing.sysml": "bbb"},
        planned_scope=scope,
        last_check=receipt,
        approved_tree_sha=None,
        approved_at=None,
        approved_by=None,
        created_at=NOW,
        updated_at=NOW,
    )

    assert draft.draft_id == "draft-1"
    assert draft.planned_scope.added_targets == ("services/billing.py",)
    assert draft.last_check == receipt


def test_draft_domain_errors_carry_fields_and_pickle_cleanly() -> None:
    conflict = DraftConflict(
        draft_id=DesignDraftId("draft-1"),
        reason="overlapping model edits",
        paths=("Bookshop/Payments.sysml",),
    )
    missing = DraftNotFound(repository_id="repo-1", draft_id=DesignDraftId("draft-2"))

    assert isinstance(conflict, DomainError)
    assert isinstance(missing, DomainError)

    round_tripped_conflict = pickle.loads(pickle.dumps(conflict))
    round_tripped_missing = pickle.loads(pickle.dumps(missing))
    assert round_tripped_conflict.draft_id == "draft-1"
    assert round_tripped_conflict.paths == ("Bookshop/Payments.sysml",)
    assert round_tripped_missing.repository_id == "repo-1"
    assert round_tripped_missing.draft_id == "draft-2"


def test_design_draft_store_protocol_defines_expected_lifecycle_methods() -> None:
    expected = {
        "open_draft",
        "list_drafts",
        "get_draft",
        "draft_workspace",
        "read_draft_documents",
        "save_draft_snapshot",
        "record_draft_check",
        "approve_draft",
        "commit_reconcile",
        "abandon_draft",
    }
    assert expected <= set(dir(DesignDraftStore))
    with pytest.raises(TypeError):
        DesignDraftStore()  # type: ignore[misc]
