"""Stored engineering models: revisions, drafts, records, audit, derive records and the step cache.

Additive: seven tables, each removed with its repository (a revision's elements and findings go with
their revision). A revision's `tree_id` is plain text with no foreign key, because a revision
outlives the tree retention prunes (ADR 0026).

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-03

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0008"
down_revision: str | Sequence[str] | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _repository_key() -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE")


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "model_revisions",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("repository_id", sa.Text(), nullable=False),
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("parent_id", sa.Text(), nullable=True),
        sa.Column("concern", sa.Text(), nullable=False),
        sa.Column("level", sa.Integer(), nullable=False),
        sa.Column("tree_id", sa.Text(), nullable=False),
        sa.Column("base", sa.Text(), nullable=False),
        sa.Column("model", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        _repository_key(),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ux_model_revisions_run_id", "model_revisions", ["run_id"], unique=True)
    op.create_index(
        "ux_model_revisions_order",
        "model_revisions",
        ["repository_id", "concern", "seq"],
        unique=True,
    )
    op.create_table(
        "model_drafts",
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("repository_id", sa.Text(), nullable=False),
        sa.Column("concern", sa.Text(), nullable=False),
        sa.Column("level", sa.Integer(), nullable=False),
        sa.Column("parent_id", sa.Text(), nullable=True),
        sa.Column("tree_id", sa.Text(), nullable=False),
        sa.Column("model", sa.LargeBinary(), nullable=False),
        sa.Column("elements", sa.JSON(), nullable=False),
        sa.Column("findings", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        _repository_key(),
        sa.PrimaryKeyConstraint("run_id"),
    )
    op.create_index("ix_model_drafts_repository_id", "model_drafts", ["repository_id"])
    op.create_table(
        "model_elements",
        sa.Column("revision_id", sa.Text(), nullable=False),
        sa.Column("element_id", sa.Text(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column("intent_source", sa.Text(), nullable=False),
        sa.Column("basis", sa.Text(), nullable=False),
        sa.Column("uncertainty", sa.Float(), nullable=True),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("review_status", sa.Text(), nullable=True),
        sa.Column("review_reviewer", sa.Text(), nullable=True),
        sa.Column("review_reviewed_at", sa.Text(), nullable=True),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["revision_id"], ["model_revisions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("revision_id", "element_id"),
    )
    op.create_table(
        "model_findings",
        sa.Column("revision_id", sa.Text(), nullable=False),
        sa.Column("finding_id", sa.Text(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("subjects", sa.JSON(), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("oracle", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["revision_id"], ["model_revisions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("revision_id", "finding_id"),
    )
    op.create_table(
        "model_audit",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("repository_id", sa.Text(), nullable=False),
        sa.Column("session", sa.Text(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("operation", sa.JSON(), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("rule", sa.Text(), nullable=True),
        sa.Column("hint", sa.Text(), nullable=True),
        sa.Column("base", sa.Text(), nullable=False),
        sa.Column("at", sa.Text(), nullable=False),
        _repository_key(),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_model_audit_run_id", "model_audit", ["run_id"])
    op.create_index("ix_model_audit_repository_id", "model_audit", ["repository_id"])
    op.create_table(
        "derive_records",
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("repository_id", sa.Text(), nullable=False),
        sa.Column("tree_id", sa.Text(), nullable=False),
        sa.Column("concern", sa.Text(), nullable=False),
        sa.Column("level", sa.Integer(), nullable=False),
        sa.Column("ruleset_version", sa.Integer(), nullable=False),
        sa.Column("clerk_version", sa.Integer(), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("llm", sa.Boolean(), nullable=False),
        sa.Column("revision_id", sa.Text(), nullable=True),
        _repository_key(),
        sa.PrimaryKeyConstraint("run_id"),
    )
    op.create_index("ix_derive_records_repository_id", "derive_records", ["repository_id"])
    op.create_table(
        "step_cache",
        sa.Column("repository_id", sa.Text(), nullable=False),
        sa.Column("digest", sa.Text(), nullable=False),
        sa.Column("value", sa.JSON(), nullable=False),
        _repository_key(),
        sa.PrimaryKeyConstraint("repository_id", "digest"),
    )


def downgrade() -> None:
    """Downgrade schema (the model data is dropped with its tables)."""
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
