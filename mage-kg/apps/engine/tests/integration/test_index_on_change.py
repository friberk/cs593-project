"""The engine on the new index, as a real `mage daemon` on a temporary data folder: graphify in a
worker, the graph served from `graph.json` by repository and version label.

A restart that must catch start-up before its fresh index ends runs the daemon whose index
attempts are held (`held_worker.py`): the test sees the attempt's `hold.fifo` in the index
folder and opens it to let the attempt go. Every wait is on an event or a file, with a deadline.
"""

from pathlib import Path
from typing import Any

import pytest
from mage_core.testing.index.graph import write_small_repository
from mage_engine.testing.client import LiveEngine
from mage_engine.testing.daemon import wait_for
from mage_infra.fs.layout import RepoMageLayout

type Json = dict[str, Any]

INDEX_CHANGED = "repository.index_changed"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """The small repository (two Python files, a TypeScript file, files the walk drops), a
    sibling of the engine's data folder."""
    return write_small_repository(tmp_path / "repo")


async def _add(engine: LiveEngine, folder: Path) -> Json:
    added: Json = await engine.post("/api/repositories", json={"path": str(folder)})
    return added


def _release(index_folder: Path) -> None:
    """Lets the held attempt in `index_folder` go, once it is held."""
    wait_for(lambda: (index_folder / "hold.fifo").exists() or None, "the attempt to be held")
    with (index_folder / "hold.fifo").open("wb"):
        pass


async def _code_map(engine: LiveEngine, repository_id: str, version: str) -> Json:
    code_map: Json = await engine.get(
        f"/api/repositories/{repository_id}/code-map", params={"version": version}
    )
    return code_map


async def test_adding_a_folder_indexes_it_and_an_edit_gives_a_new_version(
    engine: LiveEngine, repo: Path
) -> None:
    added = await _add(engine, repo)
    first = await engine.wait_for_event(INDEX_CHANGED, state="ready")
    code_map = await _code_map(engine, added["id"], first["version_label"])
    assert "app/pay.py" in {n["file"] for n in code_map["nodes"] if n["kind"] == "file"}

    (repo / "app" / "pay.py").write_text("def charge():\n    return 3\n", encoding="utf-8")
    second = first
    while second["version_label"] == first["version_label"]:
        second = await engine.wait_for_event(INDEX_CHANGED, state="ready", after=second)

    stale = await engine.get_raw(
        f"/api/repositories/{added['id']}/code-map", params={"version": first["version_label"]}
    )
    assert stale.status_code == 409
    assert stale.json()["current"] == second["version_label"]


async def test_a_restarted_engine_serves_the_last_index_and_asks_for_a_fresh_one(
    engine: LiveEngine, repo: Path, held_daemon: dict[str, Any]
) -> None:
    added = await _add(engine, repo)
    first = await engine.wait_for_event(INDEX_CHANGED, state="ready")

    await engine.restart(**held_daemon)

    # the fresh index is held, so what is served is the graph the first engine left
    code_map = await _code_map(engine, added["id"], first["version_label"])
    assert code_map["version_label"] == first["version_label"]
    _release(engine_index_folder(repo))
    fresh = await engine.wait_for_event(INDEX_CHANGED, after=first)
    assert fresh["state"] == "ready"
    assert fresh["attempt_id"] != first["attempt_id"]
    assert fresh["version_label"] == first["version_label"]


async def test_a_half_written_graph_is_never_served(
    engine: LiveEngine, repo: Path, held_daemon: dict[str, Any]
) -> None:
    added = await _add(engine, repo)
    first = await engine.wait_for_event(INDEX_CHANGED, state="ready")
    await engine.stop()
    # an engine stopped in the middle of writing: the graph is gone, and the half written in its
    # place was never renamed
    index_folder = engine_index_folder(repo)
    graph = index_folder / "graph.json"
    whole = graph.read_bytes()
    (index_folder / ".writing-graph.json").write_bytes(whole[: len(whole) // 2])
    graph.unlink()

    await engine.start(**held_daemon)

    unserved = await engine.get_raw(
        f"/api/repositories/{added['id']}/code-map", params={"version": first["version_label"]}
    )
    assert unserved.status_code == 409
    assert unserved.json()["type"] == "urn:magetk:problem:repository-not-indexed"
    _release(index_folder)
    fresh = await engine.wait_for_event(INDEX_CHANGED, after=first)
    assert fresh["state"] == "ready"
    code_map = await _code_map(engine, added["id"], fresh["version_label"])
    assert "app/pay.py" in {n["file"] for n in code_map["nodes"]}
    assert not (index_folder / ".writing-graph.json").exists()


async def test_a_folder_with_no_code_has_an_empty_code_map(
    engine: LiveEngine, tmp_path: Path
) -> None:
    folder = tmp_path / "notes"
    folder.mkdir()
    (folder / "README.md").write_text("# notes\n", encoding="utf-8")
    added = await _add(engine, folder)
    ready = await engine.wait_for_event(INDEX_CHANGED, state="ready")

    code_map = await _code_map(engine, added["id"], ready["version_label"])

    assert code_map["nodes"] == []
    assert code_map["folders"] == []
    assert code_map["imports"] == []


def engine_index_folder(repo: Path) -> Path:
    """The index folder of `repo` under `<repo>/.mage/index`."""
    return RepoMageLayout(repo).index
