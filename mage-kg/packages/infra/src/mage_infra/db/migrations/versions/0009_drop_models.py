"""Drop the Phase 5A and 5B model tables.

The workbench model format, the clerk and the derive job that wrote these tables are removed, and a
later plan rebuilds model derivation on new ground, so nothing reads or writes a revision, draft,
element, finding, audit entry, derive record or cached step any more. The tables go with their rows,
in the order 0008's downgrade removed them: children before the revisions they cascade from.

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-17

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0009"
down_revision: str | Sequence[str] | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.drop_table("step_cache")
    op.drop_index("ix_derive_records_repository_id", table_name="derive_records")
    op.drop_table("derive_records")
    op.drop_index("ix_model_audit_repository_id", table_name="model_audit")
    op.drop_index("ix_model_audit_run_id", table_name="model_audit")
    op.drop_table("model_audit")
    op.drop_table("model_findings")
    op.drop_table("model_elements")
    op.drop_index("ix_model_drafts_repository_id", table_name="model_drafts")
    op.drop_table("model_drafts")
    op.drop_index("ux_model_revisions_order", table_name="model_revisions")
    op.drop_index("ux_model_revisions_run_id", table_name="model_revisions")
    op.drop_table("model_revisions")


def downgrade() -> None:
    """Downgrade schema (refused: the tables and their rows are not recreated)."""
    raise NotImplementedError("0009 is one-way")
