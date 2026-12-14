import json
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path

import pytest
from mage_core.index.model import VersionLabel
from mage_core.index.store import IndexStore
from mage_core.repositories import RepositoryId
from mage_core.testing.index.store import IndexStoreContract, an_index
from mage_infra.fs.layout import RepoMageLayout
from mage_infra.index.store import FsIndexStore


def _resolver(
    root: Path, *, existing: tuple[str, ...] = ("r1", "r2")
) -> Callable[[RepositoryId], Awaitable[Path]]:
    for repo_id in existing:
        (root / repo_id).mkdir(exist_ok=True)

    async def repo_dir(repository_id: RepositoryId) -> Path:
        return root / repository_id

    return repo_dir


class TestFsIndexStoreContract(IndexStoreContract):
    @pytest.fixture
    def store(self, tmp_path: Path) -> IndexStore:
        return FsIndexStore(repo_dir=_resolver(tmp_path))


async def test_round_trips_four_artifact_digests(tmp_path: Path) -> None:
    store = FsIndexStore(repo_dir=_resolver(tmp_path))
    index = replace(
        an_index(),
        report_sha256="1" * 64,
        manifest_sha256="2" * 64,
        digests_sha256="3" * 64,
        graph_sha256="4" * 64,
    )

    await store.put(index)

    loaded = await store.get("r1")
    assert loaded == index


async def test_reads_legacy_index_json_without_artifact_digests_as_none(tmp_path: Path) -> None:
    store = FsIndexStore(repo_dir=_resolver(tmp_path))
    await store.put(an_index())
    record = RepoMageLayout(tmp_path / "r1").record
    raw = json.loads(record.read_text(encoding="utf-8"))
    for key in ("report_sha256", "manifest_sha256", "digests_sha256", "graph_sha256"):
        raw.pop(key, None)
    record.write_text(json.dumps(raw), encoding="utf-8")

    loaded = await store.get("r1")

    assert loaded is not None
    assert loaded.version_label == VersionLabel("v1")
    assert (
        loaded.report_sha256,
        loaded.manifest_sha256,
        loaded.digests_sha256,
        loaded.graph_sha256,
    ) == (None, None, None, None)


async def test_index_json_omits_repository_id_and_get_populates_from_caller(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()

    async def same_repo(_repository_id: RepositoryId) -> Path:
        return repo

    store = FsIndexStore(repo_dir=same_repo)
    await store.put(an_index("repo_orig"))

    record = RepoMageLayout(repo).record
    raw = json.loads(record.read_text(encoding="utf-8"))
    assert "repository_id" not in raw

    loaded = await store.get("repo_readded")
    assert loaded is not None
    assert loaded.repository_id == "repo_readded"


async def test_put_creates_mage_gitignore_once_and_refuses_missing_repo_folder(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    store = FsIndexStore(repo_dir=_resolver(tmp_path, existing=("repo",)))

    await store.put(an_index("repo"))

    layout = RepoMageLayout(repo)
    assert layout.gitignore.is_file()
    assert not list(layout.index.glob("*.tmp"))
    layout.gitignore.write_text("# custom\nindex/\n", encoding="utf-8")

    await store.put(an_index("repo", "v2"))
    assert layout.gitignore.read_text(encoding="utf-8") == "# custom\nindex/\n"

    missing_store = FsIndexStore(repo_dir=_resolver(tmp_path, existing=()))
    with pytest.raises(FileNotFoundError):
        await missing_store.put(an_index("gone"))
    assert not (tmp_path / "gone").exists()
