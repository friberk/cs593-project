"""Drop the tree, observation, stat-cache and index tables, and the run's tree column; forget the
`scan` runs and the events of the scan era.

The scan, the trees it recorded and the index rows built on them are replaced by the graphify
index, which lives in files under each repository's folder of the data folder, so nothing reads or
writes a tree node, a tree, an observation, a file stat or an index row any more, and no run names
a tree. The tables go with their rows, children before the trees they cascade from, in the order
0003 and 0005's downgrades removed them.

`scan` is no run kind any more, so every `scan` run goes with its steps and events, and so does
every `repository.tree_changed` event and every `repository.index_changed` event that names a tree
(a graphify one names a version label): neither type can be read back. Foreign keys are off during
a migration, so `ON DELETE CASCADE` does nothing here: the children are deleted first, explicitly
(as 0004 did for `sync` runs), and the tables are dropped in the order the downgrades used.
`runs.tree_id` goes by native `ALTER TABLE ... DROP COLUMN`, never in batch mode, which would
rebuild `runs` and lose its partial index.

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-17

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0010"
down_revision: str | Sequence[str] | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.execute("DELETE FROM run_events WHERE run_id IN (SELECT id FROM runs WHERE kind = 'scan')")
    op.execute("DELETE FROM run_steps WHERE run_id IN (SELECT id FROM runs WHERE kind = 'scan')")
    op.execute("DELETE FROM runs WHERE kind = 'scan'")
    op.execute(
        "DELETE FROM run_events WHERE type = 'repository.tree_changed'"
        " OR (type = 'repository.index_changed' AND json_type(payload, '$.tree_id') IS NOT NULL)"
    )
    op.drop_index("uq_indexes_tree_id", table_name="indexes")
    op.drop_table("indexes")
    op.drop_table("file_stats")
    op.drop_index("ix_observations_tree_id", table_name="observations")
    op.drop_index("ix_observations_repository_id_id", table_name="observations")
    op.drop_table("observations")
    op.drop_index("ix_trees_repository_id", table_name="trees")
    op.drop_table("trees")
    op.drop_table("tree_nodes")
    op.execute("ALTER TABLE runs DROP COLUMN tree_id")


def downgrade() -> None:
    """Downgrade schema (refused: the tables and their rows are not recreated)."""
    raise NotImplementedError("0010 is one-way")
