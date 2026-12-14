"""Drop the snapshots and the `sync` runs that named them.

The contract step of Phase 3.5's expand-then-contract: 0003 added trees and observations beside the
snapshots; nothing reads a snapshot any more. A `sync` run (Phase 3) has no meaning without its
snapshot, and the engine no longer defines the kind, so its runs, steps and events go too.

Revision ID: 0004
Revises: 0003
Create Date: 2026-10-29

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0004"
down_revision: str | Sequence[str] | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # Foreign keys are off during a migration (`mage_infra.db.migrate` checks them afterwards), so
    # `ON DELETE CASCADE` does nothing here: delete the children first, explicitly.
    op.execute("DELETE FROM run_events WHERE run_id IN (SELECT id FROM runs WHERE kind = 'sync')")
    op.execute("DELETE FROM run_steps WHERE run_id IN (SELECT id FROM runs WHERE kind = 'sync')")
    op.execute("DELETE FROM runs WHERE kind = 'sync'")
    op.drop_index("ix_snapshots_repository_id", table_name="snapshots")
    op.drop_table("snapshots")
    # Native `ALTER TABLE ... DROP COLUMN`, not batch mode: batch would rebuild `runs` and lose
    # its partial index.
    op.execute("ALTER TABLE runs DROP COLUMN snapshot_id")


def downgrade() -> None:
    """Downgrade schema (the deleted `sync` runs do not come back; the table is empty)."""
    op.add_column("runs", sa.Column("snapshot_id", sa.Text(), nullable=True))
    op.create_table(
        "snapshots",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("repository_id", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("commit_sha", sa.Text(), nullable=False),
        sa.Column("materialised_at", sa.Text(), nullable=False),
        sa.Column("file_count", sa.Integer(), nullable=False),
        sa.Column("total_bytes", sa.Integer(), nullable=False),
        sa.Column("skipped", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_snapshots_repository_id", "snapshots", ["repository_id"])
