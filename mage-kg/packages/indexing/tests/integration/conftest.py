"""Fixtures for the graphify adapter's tests: the small repository the store contract also loads
(`mage_core.testing.index.graph.SMALL_REPOSITORY`), written into a temporary folder, and its
index."""

from pathlib import Path

import pytest
from mage_core.testing.index.graph import write_small_repository
from mage_indexing.graphify_adapter import GRAPH_FILE, build_index


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return write_small_repository(tmp_path / "repo")


@pytest.fixture
def indexed(repo: Path, tmp_path: Path) -> Path:
    """The `graph.json` of `repo`'s index."""
    build_index(repo, tmp_path / "out", on_phase=lambda phase: None)
    return tmp_path / "out" / GRAPH_FILE
