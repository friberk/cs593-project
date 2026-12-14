"""Drop the git labels from the observations.

A repository is read as it is now, with no branch or commit label (ADR 0022). Nothing reads
`git_commit`, `git_branch` or `git_dirty` any more, and the labels are not kept for a later design.

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-01

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0007"
down_revision: str | Sequence[str] | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # Native `ALTER TABLE ... DROP COLUMN`, not batch mode: batch would rebuild `observations` and
    # lose its indexes.
    op.execute("ALTER TABLE observations DROP COLUMN git_commit")
    op.execute("ALTER TABLE observations DROP COLUMN git_branch")
    op.execute("ALTER TABLE observations DROP COLUMN git_dirty")


def downgrade() -> None:
    """Downgrade schema (the labels do not come back: the columns are added empty)."""
    op.add_column("observations", sa.Column("git_commit", sa.Text(), nullable=True))
    op.add_column("observations", sa.Column("git_branch", sa.Text(), nullable=True))
    op.add_column("observations", sa.Column("git_dirty", sa.Boolean(), nullable=True))
