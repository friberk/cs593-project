"""Ready code-graph indexes, one row per repository.

Additive: one table. The row is the commit point of an index, so a crash mid-index leaves nothing to
reconcile; its cascades remove it with its repository or its tree.

Revision ID: 0005
Revises: 0004
Create Date: 2026-10-31

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "indexes",
        sa.Column("repository_id", sa.Text(), nullable=False),
        sa.Column("tree_id", sa.Text(), nullable=False),
        sa.Column("indexer_version", sa.Text(), nullable=False),
        sa.Column("fidelity", sa.JSON(), nullable=False),
        sa.Column("counts", sa.JSON(), nullable=False),
        sa.Column("payload", sa.LargeBinary(), nullable=False),
        sa.Column("indexed_at", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tree_id"], ["trees.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("repository_id"),
    )
    op.create_index("uq_indexes_tree_id", "indexes", ["tree_id"], unique=True)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("uq_indexes_tree_id", table_name="indexes")
    op.drop_table("indexes")
