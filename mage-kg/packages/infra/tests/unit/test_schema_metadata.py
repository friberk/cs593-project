from mage_infra.db.schema import metadata
from sqlalchemy import Table


def _lookup_columns(table: Table) -> set[str]:
    """The columns a delete of a parent row can find children by: the first column of the primary
    key and of every index that holds all rows (a partial index cannot serve the lookup)."""
    first_columns = {next(iter(table.primary_key.columns)).name}
    for index in table.indexes:
        if index.dialect_options["sqlite"]["where"] is None:
            first_columns.add(next(iter(index.columns)).name)
    return first_columns


def test_every_foreign_key_column_leads_an_index() -> None:
    """Removing a repository or a run finds its children by index, not by scanning their tables."""
    unindexed = [
        f"{table.name}.{column.name}"
        for table in metadata.sorted_tables
        for constraint in table.foreign_key_constraints
        for column in constraint.columns
        if column.name not in _lookup_columns(table)
    ]

    assert unindexed == []
