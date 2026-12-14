"""Trees, their nodes, observations and the stat cache; a run's tree and trigger.

Additive: nothing from 0002 is dropped (the snapshot table and `runs.snapshot_id` go in 0004).

Revision ID: 0003
Revises: 0002
Create Date: 2026-10-29

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "tree_nodes",
        sa.Column("repository_id", sa.Text(), nullable=False),
        sa.Column("hash", sa.Text(), nullable=False),
        sa.Column("body", sa.LargeBinary(), nullable=False),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("repository_id", "hash"),
    )
    op.create_table(
        "trees",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("repository_id", sa.Text(), nullable=False),
        sa.Column("root_hash", sa.Text(), nullable=False),
        sa.Column("file_count", sa.Integer(), nullable=False),
        sa.Column("total_bytes", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_trees_repository_id", "trees", ["repository_id"])
    op.create_table(
        "observations",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("repository_id", sa.Text(), nullable=False),
        sa.Column("tree_id", sa.Text(), nullable=True),
        sa.Column("observed_at", sa.Text(), nullable=False),
        sa.Column("git_commit", sa.Text(), nullable=True),
        sa.Column("git_branch", sa.Text(), nullable=True),
        sa.Column("git_dirty", sa.Boolean(), nullable=True),
        sa.Column("skipped", sa.JSON(), nullable=False),
        sa.Column("error_type", sa.Text(), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tree_id"], ["trees.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_observations_repository_id_id", "observations", ["repository_id", "id"])
    op.create_index("ix_observations_tree_id", "observations", ["tree_id"])
    op.create_table(
        "file_stats",
        sa.Column("repository_id", sa.Text(), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("mtime_ns", sa.BigInteger(), nullable=False),
        sa.Column("ctime_ns", sa.BigInteger(), nullable=False),
        sa.Column("ino", sa.BigInteger(), nullable=False),
        sa.Column("dev", sa.BigInteger(), nullable=False),
        sa.Column("mode", sa.Integer(), nullable=False),
        sa.Column("hash", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("repository_id", "path"),
    )
    op.add_column("runs", sa.Column("tree_id", sa.Text(), nullable=True))
    op.add_column("runs", sa.Column("trigger", sa.Text(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    # Native `ALTER TABLE ... DROP COLUMN`, not batch mode: batch would rebuild `runs` and lose
    # its partial index.
    op.execute('ALTER TABLE runs DROP COLUMN "trigger"')
    op.execute("ALTER TABLE runs DROP COLUMN tree_id")
    op.drop_table("file_stats")
    op.drop_index("ix_observations_tree_id", table_name="observations")
    op.drop_index("ix_observations_repository_id_id", table_name="observations")
    op.drop_table("observations")
    op.drop_index("ix_trees_repository_id", table_name="trees")
    op.drop_table("trees")
    op.drop_table("tree_nodes")
