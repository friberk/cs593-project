"""Add derivation request and planned steps to `runs`, and checkpoint inheritance metadata to
`run_steps`.

Every column is added with native `ALTER TABLE ... ADD COLUMN` using explicit column defaults so
existing rows upgrade in place without rebuilding `runs`. Downgrade drops them with native
`ALTER TABLE ... DROP COLUMN` (never batch mode, which would rebuild `runs` and lose its partial
index `ux_runs_active_per_repository`).

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-07

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0011"
down_revision: str | Sequence[str] | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DEFAULT_REQUEST = (
    '\'{"until": "views", "include_views": true, "no_resume": false, "no_cache": false}\''
)
_DEFAULT_PLANNED_STEPS = (
    '\'["system", "structure", "behavior", "verification", "requirements", '
    '"specification", "verdicts", "views"]\''
)


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "runs",
        sa.Column("request", sa.JSON(), nullable=False, server_default=sa.text(_DEFAULT_REQUEST)),
    )
    op.add_column(
        "runs",
        sa.Column(
            "planned_steps",
            sa.JSON(),
            nullable=False,
            server_default=sa.text(_DEFAULT_PLANNED_STEPS),
        ),
    )
    op.add_column(
        "run_steps",
        sa.Column("inherited", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "run_steps",
        sa.Column("seed_version", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    """Downgrade schema."""
    # Native `ALTER TABLE ... DROP COLUMN`, not batch mode: batch would rebuild `runs` and lose
    # its partial index `ux_runs_active_per_repository`.
    op.drop_column("run_steps", "seed_version")
    op.drop_column("run_steps", "inherited")
    op.drop_column("runs", "planned_steps")
    op.drop_column("runs", "request")
