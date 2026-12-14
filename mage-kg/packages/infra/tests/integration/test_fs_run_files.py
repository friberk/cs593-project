"""`FsRunFiles` beyond the contract: what is on disk, what a kill leaves, and how `uses` reads.

A kill is made by an audit hook that raises `Killed` before the nth file operation under a folder,
so every state a kill between two file operations can leave is reached, with no seam in the
adapter.
"""

import asyncio
import hashlib
import json
import os
import sys
import threading
from collections.abc import Awaitable, Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import cast

import pytest
from mage_core.index.model import Index, VersionLabel
from mage_core.index.store import IndexStore
from mage_core.modelstore import ModelVersionId
from mage_core.repositories import RepositoryId
from mage_core.runfiles import FrozenIndex, FrozenIndexMismatchError, PairRelations, RelationExample
from mage_core.testing.index.store import an_index
from mage_core.testing.runfiles import SeededIndex
from mage_indexing.graphify_adapter import GRAPH_FILE, REPORT_FILE, read_graph
from mage_infra.fs.layout import RepoMageLayout, WorkLayout, ensure_mage_gitignore
from mage_infra.index.store import FsIndexStore
from mage_infra.runfiles.fs import FsRunFiles

REPO = "r1"

type SeedIndex = Callable[[Path, str, SeededIndex], Awaitable[None]]

V1 = SeededIndex(
    version_label="v1",
    kept=frozenset({"src/a.py", "src/b.py", "README.md"}),
    graphed=frozenset({"src/a.py", "src/b.py"}),
    relations=(("src/a.py", "src/b.py", "imports"),),
    manifest={"src/a.py": "sha256:0a"},
    report="# Report of v1\n",
)
V2 = SeededIndex(
    version_label="v2",
    kept=frozenset({"src/c.py"}),
    graphed=frozenset({"src/c.py"}),
    manifest={"src/c.py": "sha256:0c"},
    report="# Report of v2\n",
)


def files_in(folder: Path) -> set[str]:
    return {path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file()}


def names_in(folder: Path) -> set[str]:
    return {path.name for path in folder.iterdir()}


def _repo_dir_path(root: Path, repository_id: RepositoryId = REPO) -> Path:
    return root / "repos" / repository_id


def _repo_dir(root: Path) -> Callable[[RepositoryId], Awaitable[Path]]:
    async def resolve(repository_id: RepositoryId) -> Path:
        return _repo_dir_path(root, repository_id)

    return resolve


def run_files(root: Path, indexes: IndexStore | None = None) -> FsRunFiles:
    repo_dir = _repo_dir(root)
    return FsRunFiles(root / "work", indexes or FsIndexStore(repo_dir), repo_dir=repo_dir)


def assert_is_the_freezing_of(frozen: FrozenIndex, seed: SeededIndex) -> None:
    assert frozen.version_label == seed.version_label
    assert frozen.kept == seed.kept
    assert frozen.code == seed.code
    assert frozen.tests == seed.tests & seed.code
    assert frozen.manifest == seed.manifest
    assert frozen.graph_file.read_text(encoding="utf-8") == seed.graph_text
    assert frozen.report_file.read_text(encoding="utf-8") == seed.report


class Killed(BaseException):
    """The engine was killed: no `except Exception` of the adapter may clean up after it."""


@dataclass
class _Kill:
    root: str | None = None
    at: int = 0
    seen: int = 0


_KILL = _Kill()
_KILL_LOCK = threading.Lock()
_WRITES = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND


def _target_of(event: str, args: tuple[object, ...]) -> object | None:
    """The path a file operation changes, or `None` for an event that changes nothing."""
    match event:
        case "os.rename":
            return args[0] if args[1] is None else (args[0], args[1])
        case "os.mkdir" | "os.remove" | "os.rmdir" | "shutil.rmtree":
            return args[0]
        case "shutil.copyfile":
            return args[1]
        case "open" if isinstance(args[2], int) and args[2] & _WRITES:
            return args[0]
        case _:
            return None


def _is_under(target: object, root: str) -> bool:
    ends = cast("tuple[object, ...]", target) if isinstance(target, tuple) else (target,)
    return any(str(end).startswith(root) for end in ends if isinstance(end, str | Path))


def _audit(event: str, args: tuple[object, ...]) -> None:
    root = _KILL.root
    if root is None:
        return
    target = _target_of(event, args)
    if target is None or not _is_under(target, root):
        return
    with _KILL_LOCK:
        _KILL.seen += 1
        if _KILL.seen == _KILL.at:
            raise Killed(f"before file operation {_KILL.at}: {event}")


sys.addaudithook(_audit)


@contextmanager
def kill_before_operation(root: Path, at: int) -> Generator[None]:
    """Raise `Killed` before the `at`th file operation under `root` made inside the block."""
    _KILL.root, _KILL.at, _KILL.seen = f"{root}{os.sep}", at, 0
    try:
        yield
    finally:
        _KILL.root = None


async def test_a_run_keeps_its_frozen_index_and_its_report_in_folders_of_their_own(
    tmp_path: Path, seed_index: SeedIndex
) -> None:
    await seed_index(_repo_dir_path(tmp_path), REPO, V1)
    files = run_files(tmp_path)

    await files.freeze(REPO, "run_1")

    run = WorkLayout(tmp_path / "work", REPO).run("run_1").root
    assert files_in(run / "index") == {"graph.json", "manifest.json", "digests.json", "frozen.json"}
    assert files_in(run / "overview") == {"report.md"}
    assert names_in(run) == {"index", "overview"}


async def test_a_run_writes_only_under_its_repositorys_folder_in_the_work_folder(
    tmp_path: Path, seed_index: SeedIndex
) -> None:
    await seed_index(_repo_dir_path(tmp_path), REPO, V1)
    files = run_files(tmp_path)

    await files.freeze(REPO, "run_1")
    await files.fresh_notes(REPO, "run_1")

    assert names_in(tmp_path / "work") == {REPO}


async def test_each_run_keeps_its_own_notes_under_work_without_aside_dirs(
    tmp_path: Path,
) -> None:
    files = run_files(tmp_path)
    notes_1 = await files.fresh_notes(REPO, "run_1")
    (notes_1 / "AGENTS.md").write_text("learnt", encoding="utf-8")

    notes_2 = await files.fresh_notes(REPO, "run_2")
    notes_3 = await files.fresh_notes(REPO, "run_3")

    work = WorkLayout(tmp_path / "work", REPO)
    assert notes_1 == work.run("run_1").memory
    assert notes_2 == work.run("run_2").memory
    assert notes_3 == work.run("run_3").memory
    assert (notes_1 / "AGENTS.md").read_text("utf-8") == "learnt"
    assert list(notes_2.iterdir()) == []
    assert list(notes_3.iterdir()) == []
    assert not (notes_1.with_name("memory.before-run_2")).exists()
    assert not (work.run("run_1").root / "notes-started").exists()
    assert not (work.run("run_2").root / "notes-started").exists()


async def test_fresh_notes_for_a_repository_with_no_notes_makes_an_empty_folder(
    tmp_path: Path,
) -> None:
    notes = await run_files(tmp_path).fresh_notes(REPO, "run_1")

    assert notes == WorkLayout(tmp_path / "work", REPO).run("run_1").memory
    assert notes.is_dir()
    assert list(notes.iterdir()) == []
    assert names_in(notes.parent) == {"memory"}


@pytest.mark.parametrize("had_earlier_run", [True, False])
async def test_fresh_notes_killed_before_any_file_operation_is_made_good_by_the_next_call(
    tmp_path: Path, had_earlier_run: bool
) -> None:
    at = 0
    while True:
        at += 1
        root = tmp_path / f"kill-{at}"
        work = WorkLayout(root / "work", REPO)
        earlier_notes = work.run("run_1").memory
        expected = work.run("run_2").memory
        if had_earlier_run:
            earlier_notes.mkdir(parents=True)
            (earlier_notes / "AGENTS.md").write_text("old", encoding="utf-8")
        with kill_before_operation(root, at):
            try:
                await run_files(root).fresh_notes(REPO, "run_2")
            except Killed:
                pass
            else:
                break  # no operation left to kill before

        fresh = await run_files(root).fresh_notes(REPO, "run_2")

        assert fresh == expected
        assert list(fresh.iterdir()) == [], f"killed before operation {at}"
        if had_earlier_run:
            assert (earlier_notes / "AGENTS.md").read_text(encoding="utf-8") == "old"
        (fresh / "AGENTS.md").write_text("new", encoding="utf-8")
        assert (await run_files(root).fresh_notes(REPO, "run_2") / "AGENTS.md").read_text(
            "utf-8"
        ) == "new"
    assert at > 2  # the hook saw the directory creation


async def test_a_freeze_killed_before_any_file_operation_is_made_good_by_the_next_freeze(
    tmp_path: Path, seed_index: SeedIndex
) -> None:
    at = 0
    while True:
        at += 1
        root = tmp_path / f"kill-{at}"
        await seed_index(_repo_dir_path(root), REPO, V1)
        with kill_before_operation(root, at):
            try:
                await run_files(root).freeze(REPO, "run_1")
            except Killed:
                pass
            else:
                break  # no operation left to kill before

        committed = (WorkLayout(root / "work", REPO).run("run_1").root / "index").exists()
        # a later index lands while the engine is down
        await seed_index(_repo_dir_path(root), REPO, V2)
        files = run_files(root)

        again = await files.freeze(REPO, "run_1")

        # a copy the kill left whole stays the first; one it cut short is made again, whole
        assert_is_the_freezing_of(again, V1 if committed else V2)
        assert await files.freeze(REPO, "run_1") == again
    assert at > 4  # the hook saw the copies and the renames


async def test_a_staging_folder_the_kill_left_half_written_is_replaced(
    tmp_path: Path, seed_index: SeedIndex
) -> None:
    await seed_index(_repo_dir_path(tmp_path), REPO, V1)
    run = WorkLayout(tmp_path / "work", REPO).run("run_1").root
    (run / ".freezing" / "index").mkdir(parents=True)
    (run / ".freezing" / "index" / GRAPH_FILE).write_text('{"nodes": [', encoding="utf-8")

    frozen = await run_files(tmp_path).freeze(REPO, "run_1")

    assert_is_the_freezing_of(frozen, V1)
    assert not (run / ".freezing").exists()


async def test_an_overview_the_kill_left_without_its_index_is_replaced(
    tmp_path: Path, seed_index: SeedIndex
) -> None:
    await seed_index(_repo_dir_path(tmp_path), REPO, V1)
    run = WorkLayout(tmp_path / "work", REPO).run("run_1").root
    (run / "overview").mkdir(parents=True)
    (run / "overview" / "report.md").write_text("# an older report\n", encoding="utf-8")

    frozen = await run_files(tmp_path).freeze(REPO, "run_1")

    assert_is_the_freezing_of(frozen, V1)


async def test_freezing_after_the_index_was_removed_still_gives_the_first_copy(
    tmp_path: Path, seed_index: SeedIndex
) -> None:
    await seed_index(_repo_dir_path(tmp_path), REPO, V1)
    files = run_files(tmp_path)
    first = await files.freeze(REPO, "run_1")

    await FsIndexStore(_repo_dir(tmp_path)).remove(REPO)

    assert await files.freeze(REPO, "run_1") == first


class _GatedIndexes:
    """An `IndexStore` whose `get` waits for the test, and counts its calls."""

    def __init__(self, inner: IndexStore) -> None:
        self._inner = inner
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.gets = 0

    async def get(self, repository_id: RepositoryId) -> Index | None:
        self.gets += 1
        self.entered.set()
        await self.release.wait()
        return await self._inner.get(repository_id)

    async def put(self, index: Index) -> None:
        await self._inner.put(index)

    async def remove(self, repository_id: RepositoryId) -> None:
        await self._inner.remove(repository_id)


async def test_freezes_of_one_run_at_the_same_time_make_one_copy(
    tmp_path: Path, seed_index: SeedIndex
) -> None:
    await seed_index(_repo_dir_path(tmp_path), REPO, V1)
    indexes = _GatedIndexes(FsIndexStore(_repo_dir(tmp_path)))
    files = run_files(tmp_path, indexes)

    calls = asyncio.gather(*(files.freeze(REPO, "run_1") for _ in range(3)))
    await indexes.entered.wait()
    for _ in range(5):
        await asyncio.sleep(0)  # let the others run as far as they can
    indexes.release.set()
    frozen = await calls

    assert indexes.gets == 1
    assert frozen[0] == frozen[1] == frozen[2]
    assert_is_the_freezing_of(frozen[0], V1)


async def write_graph(root: Path, links: list[dict[str, str]]) -> None:
    folder = RepoMageLayout(_repo_dir_path(root)).index
    folder.mkdir(parents=True, exist_ok=True)
    nodes = [
        {"id": "a", "label": "a.py", "source_file": "a.py"},
        {"id": "b", "label": "b.py", "source_file": "b.py"},
        {"id": "os", "label": "os"},
    ]
    graph_bytes = json.dumps({"nodes": nodes, "links": links}).encode("utf-8")
    (folder / GRAPH_FILE).write_bytes(graph_bytes)
    store = FsIndexStore(_repo_dir(root))
    existing = await store.get(REPO)
    if existing is not None:
        await store.put(replace(existing, graph_sha256=_sha256_bytes(graph_bytes)))


async def test_uses_follow_a_relation_in_its_true_direction(
    tmp_path: Path, seed_index: SeedIndex
) -> None:
    await seed_index(_repo_dir_path(tmp_path), REPO, V1)
    # graphify stores an undirected edge in sorted order and keeps the true ends in _src and _tgt
    await write_graph(
        tmp_path,
        [{"source": "a", "target": "b", "relation": "calls", "_src": "b", "_tgt": "a"}],
    )
    files = run_files(tmp_path)
    frozen = await files.freeze(REPO, "run_1")

    uses = await files.uses(frozen, {"A": frozenset({"a.py"}), "B": frozenset({"b.py"})})

    assert uses == frozenset({("B", "A")})


async def test_uses_leave_out_relations_to_a_node_with_no_file(
    tmp_path: Path, seed_index: SeedIndex
) -> None:
    await seed_index(_repo_dir_path(tmp_path), REPO, V1)
    await write_graph(tmp_path, [{"source": "a", "target": "os", "relation": "imports"}])
    files = run_files(tmp_path)
    frozen = await files.freeze(REPO, "run_1")

    uses = await files.uses(frozen, {"A": frozenset({"a.py"}), "Os": frozenset({"os"})})

    assert uses == frozenset()


async def test_uses_read_the_frozen_graph_and_not_the_one_the_index_has_become(
    tmp_path: Path, seed_index: SeedIndex
) -> None:
    await seed_index(_repo_dir_path(tmp_path), REPO, V1)
    files = run_files(tmp_path)
    frozen = await files.freeze(REPO, "run_1")
    await seed_index(_repo_dir_path(tmp_path), REPO, V2)

    uses = await files.uses(frozen, {"A": frozenset({"src/a.py"}), "B": frozenset({"src/b.py"})})

    assert uses == frozenset({("A", "B")})


async def test_uses_read_a_frozen_graph_once_however_many_groups_ask(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seed_index: SeedIndex
) -> None:
    await seed_index(_repo_dir_path(tmp_path), REPO, V1)
    files = run_files(tmp_path)
    frozen = await files.freeze(REPO, "run_1")
    reads: list[Path] = []

    def counting(graph_file: Path):
        reads.append(graph_file)
        return read_graph(graph_file)

    monkeypatch.setattr("mage_infra.runfiles.fs.read_graph", counting)

    await files.uses(frozen, {"A": frozenset({"src/a.py"}), "B": frozenset({"src/b.py"})})
    await files.uses(frozen, {"X": frozenset({"src/a.py"}), "Y": frozenset({"src/b.py"})})

    assert reads == [frozen.graph_file]


async def test_relations_follow_a_relation_in_its_true_direction_with_the_graphs_labels(
    tmp_path: Path, seed_index: SeedIndex
) -> None:
    await seed_index(_repo_dir_path(tmp_path), REPO, V1)
    await write_graph(
        tmp_path,
        [{"source": "a", "target": "b", "relation": "calls", "_src": "b", "_tgt": "a"}],
    )
    files = run_files(tmp_path)
    frozen = await files.freeze(REPO, "run_1")

    relations = await files.relations(frozen, {"A": frozenset({"a.py"}), "B": frozenset({"b.py"})})

    assert relations == (
        PairRelations(
            "A",
            "B",
            (("calls", 1),),
            (RelationExample("b.py", "b.py", "calls", "a.py", "a.py"),),
        ),
    )


async def test_relations_leave_out_relations_to_a_node_with_no_file(
    tmp_path: Path, seed_index: SeedIndex
) -> None:
    await seed_index(_repo_dir_path(tmp_path), REPO, V1)
    await write_graph(tmp_path, [{"source": "a", "target": "os", "relation": "imports"}])
    files = run_files(tmp_path)
    frozen = await files.freeze(REPO, "run_1")

    relations = await files.relations(frozen, {"A": frozenset({"a.py"}), "Os": frozenset({"os"})})

    assert relations == ()


async def test_uses_and_relations_read_a_frozen_graph_once_between_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seed_index: SeedIndex
) -> None:
    await seed_index(_repo_dir_path(tmp_path), REPO, V1)
    files = run_files(tmp_path)
    frozen = await files.freeze(REPO, "run_1")
    reads: list[Path] = []

    def counting(graph_file: Path):
        reads.append(graph_file)
        return read_graph(graph_file)

    monkeypatch.setattr("mage_infra.runfiles.fs.read_graph", counting)
    groups = {"A": frozenset({"src/a.py"}), "B": frozenset({"src/b.py"})}

    await files.uses(frozen, groups)
    await files.relations(frozen, groups)

    assert reads == [frozen.graph_file]


async def test_freezing_writes_test_files_into_frozen_json(
    tmp_path: Path, seed_index: SeedIndex
) -> None:
    seed = SeededIndex(
        version_label="v1",
        kept=frozenset({"services/billing.py", "tests/test_billing.py", "README.md"}),
        graphed=frozenset({"services/billing.py", "tests/test_billing.py"}),
    )
    await seed_index(_repo_dir_path(tmp_path), REPO, seed)
    files = run_files(tmp_path)

    frozen = await files.freeze(REPO, "run_1")

    frozen_json = WorkLayout(tmp_path / "work", REPO).run("run_1").root / "index" / "frozen.json"
    facts = json.loads(frozen_json.read_text(encoding="utf-8"))
    assert facts["tests"] == ["tests/test_billing.py"]
    assert frozen.tests == frozenset({"tests/test_billing.py"})
    assert frozen.code == frozenset({"services/billing.py", "tests/test_billing.py"})


async def test_a_frozen_json_without_the_tests_key_reads_as_no_tests(
    tmp_path: Path, seed_index: SeedIndex
) -> None:
    seed = SeededIndex(
        version_label="v1",
        kept=frozenset({"services/billing.py", "tests/test_billing.py"}),
        graphed=frozenset({"services/billing.py", "tests/test_billing.py"}),
    )
    await seed_index(_repo_dir_path(tmp_path), REPO, seed)
    files = run_files(tmp_path)
    await files.freeze(REPO, "run_1")
    frozen_json = WorkLayout(tmp_path / "work", REPO).run("run_1").root / "index" / "frozen.json"
    facts = json.loads(frozen_json.read_text(encoding="utf-8"))
    facts.pop("tests", None)
    frozen_json.write_text(json.dumps(facts), encoding="utf-8")

    reread = await files.freeze(REPO, "run_1")

    assert reread.tests == frozenset()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class _IndexWithDigests(Index):
    report_sha256: str | None = None
    manifest_sha256: str | None = None
    digests_sha256: str | None = None
    graph_sha256: str | None = None


def _write_live_index_files(
    root: Path,
    repo: str,
    seed: SeededIndex,
    digests: dict[str, str] | None = None,
) -> _IndexWithDigests:
    repo_dir = _repo_dir_path(root, repo)
    repo_dir.mkdir(parents=True, exist_ok=True)
    layout = RepoMageLayout(repo_dir)
    layout.root.mkdir(exist_ok=True)
    ensure_mage_gitignore(layout.root)
    layout.index.mkdir(exist_ok=True)
    graph_bytes = seed.graph_text.encode("utf-8")
    report_bytes = seed.report.encode("utf-8")
    manifest_bytes = json.dumps(seed.manifest).encode("utf-8")
    layout.graph.write_bytes(graph_bytes)
    layout.report.write_bytes(report_bytes)
    layout.manifest.write_bytes(manifest_bytes)
    digests_sha: str | None = None
    if digests is not None:
        digests_bytes = json.dumps(digests).encode("utf-8")
        layout.digests.write_bytes(digests_bytes)
        digests_sha = _sha256_bytes(digests_bytes)
    base = an_index(repo)
    return _IndexWithDigests(
        repository_id=base.repository_id,
        version_label=VersionLabel(seed.version_label),
        graphify_version=base.graphify_version,
        indexed_at=base.indexed_at,
        counts=base.counts,
        diagnostics=base.diagnostics,
        kept=tuple(sorted(seed.kept)),
        report_sha256=_sha256_bytes(report_bytes),
        manifest_sha256=_sha256_bytes(manifest_bytes),
        digests_sha256=digests_sha,
        graph_sha256=_sha256_bytes(graph_bytes),
    )


async def test_frozen_returns_none_without_creating_folders_when_missing_or_incomplete(
    tmp_path: Path, seed_index: SeedIndex
) -> None:
    await seed_index(_repo_dir_path(tmp_path), REPO, V1)
    files = run_files(tmp_path)

    assert await files.frozen(REPO, "run_missing") is None
    assert not WorkLayout(tmp_path / "work", REPO).run("run_missing").root.exists()

    # Incomplete frozen copy (missing report.md) returns None without writing or copying live index
    await files.freeze(REPO, "run_incomplete")
    report_file = (
        WorkLayout(tmp_path / "work", REPO).run("run_incomplete").root / "overview" / REPORT_FILE
    )
    report_file.unlink()
    assert await files.frozen(REPO, "run_incomplete") is None
    assert not report_file.exists()


async def test_freeze_retries_on_artifact_sha256_mismatch_and_succeeds(tmp_path: Path) -> None:
    stale_record = _write_live_index_files(tmp_path, REPO, V1, digests={"src/a.py": "aa" * 32})
    # Mutate live graph.json so attempt 1 & 2 mismatch stale_record, then attempt 3 gets fresh
    fresh_record = _write_live_index_files(tmp_path, REPO, V2, digests={"src/c.py": "cc" * 32})

    class _RetryingIndexes:
        def __init__(self) -> None:
            self.calls = 0

        async def get(self, repository_id: RepositoryId) -> Index | None:
            self.calls += 1
            return stale_record if self.calls < 3 else fresh_record

        async def put(self, index: Index) -> None:
            pass

        async def remove(self, repository_id: RepositoryId) -> None:
            pass

    indexes = _RetryingIndexes()
    files = run_files(tmp_path, indexes)

    frozen = await files.freeze(REPO, "run_1")

    assert indexes.calls == 3
    assert frozen.version_label == "v2"
    assert frozen.digests == {"src/c.py": "cc" * 32}
    assert await files.frozen(REPO, "run_1") == frozen


async def test_freeze_raises_mismatch_error_after_three_failed_attempts(tmp_path: Path) -> None:
    stale_record = _write_live_index_files(tmp_path, REPO, V1, digests={"src/a.py": "aa" * 32})
    _write_live_index_files(tmp_path, REPO, V2, digests={"src/c.py": "cc" * 32})

    class _AlwaysStaleIndexes:
        def __init__(self) -> None:
            self.calls = 0

        async def get(self, repository_id: RepositoryId) -> Index | None:
            self.calls += 1
            return stale_record

        async def put(self, index: Index) -> None:
            pass

        async def remove(self, repository_id: RepositoryId) -> None:
            pass

    indexes = _AlwaysStaleIndexes()
    files = run_files(tmp_path, indexes)

    with pytest.raises(FrozenIndexMismatchError) as caught:
        await files.freeze(REPO, "run_1")

    assert indexes.calls == 3
    assert caught.value.repository_id == REPO
    assert caught.value.run_id == "run_1"
    run = WorkLayout(tmp_path / "work", REPO).run("run_1").root
    assert not (run / ".freezing").exists()
    assert not (run / "index").exists()


async def test_freeze_fails_closed_when_index_lacks_digests_sha256(
    tmp_path: Path, seed_index: SeedIndex
) -> None:
    await seed_index(_repo_dir_path(tmp_path), REPO, V1)
    # Even if digests.json is present on disk, an Index lacking digests_sha256 fails closed.
    legacy = _IndexWithDigests(
        repository_id=REPO,
        version_label=VersionLabel("v1"),
        graphify_version="0.9.105",
        indexed_at=an_index(REPO).indexed_at,
        counts=an_index(REPO).counts,
        diagnostics=an_index(REPO).diagnostics,
        kept=tuple(sorted(V1.kept)),
    )
    RepoMageLayout(_repo_dir_path(tmp_path)).digests.write_text(
        '{"src/a.py": "abc"}', encoding="utf-8"
    )

    class _LegacyIndexes:
        async def get(self, repository_id: RepositoryId) -> Index | None:
            return replace(legacy)

        async def put(self, index: Index) -> None:
            pass

        async def remove(self, repository_id: RepositoryId) -> None:
            pass

    files = run_files(tmp_path, _LegacyIndexes())
    with pytest.raises(FrozenIndexMismatchError) as caught:
        await files.freeze(REPO, "run_1")

    assert caught.value.repository_id == REPO
    assert caught.value.run_id == "run_1"
    run = WorkLayout(tmp_path / "work", REPO).run("run_1").root
    assert not (run / ".freezing").exists()
    assert not (run / "index").exists()


async def test_freeze_and_frozen_fail_closed_when_existing_frozen_folder_lacks_digests_json(
    tmp_path: Path, seed_index: SeedIndex
) -> None:
    await seed_index(_repo_dir_path(tmp_path), REPO, V1)
    files = run_files(tmp_path)
    await files.freeze(REPO, "run_1")
    (WorkLayout(tmp_path / "work", REPO).run("run_1").root / "index" / "digests.json").unlink()

    with pytest.raises(FrozenIndexMismatchError):
        await files.freeze(REPO, "run_1")

    with pytest.raises(FrozenIndexMismatchError):
        await files.frozen(REPO, "run_1")


async def test_lru_graph_cache_hits_across_two_distinct_graph_paths_and_invalidates_on_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seed_index: SeedIndex
) -> None:
    await seed_index(_repo_dir_path(tmp_path), REPO, V1)
    files = run_files(tmp_path)
    frozen_1 = await files.freeze(REPO, "run_1")
    await seed_index(_repo_dir_path(tmp_path), REPO, V2)
    frozen_2 = await files.freeze(REPO, "run_2")

    reads: list[Path] = []

    def counting(graph_file: Path):
        reads.append(graph_file)
        return read_graph(graph_file)

    monkeypatch.setattr("mage_infra.runfiles.fs.read_graph", counting)

    groups_1 = {"A": frozenset({"src/a.py"}), "B": frozenset({"src/b.py"})}
    groups_2 = {"C": frozenset({"src/c.py"})}

    await files.uses(frozen_1, groups_1)
    await files.uses(frozen_2, groups_2)
    await files.relations(frozen_1, groups_1)
    await files.code_graph(frozen_2)
    await files.code_graph(frozen_1)

    assert reads == [frozen_1.graph_file, frozen_2.graph_file]

    # Mutating the file on disk (new size / mtime) invalidates its cache slot
    frozen_2.graph_file.write_text(V1.graph_text, encoding="utf-8")
    await files.code_graph(frozen_2)
    assert len(reads) == 3


async def test_freeze_persists_and_verifies_graph_sha256(
    tmp_path: Path, seed_index: SeedIndex
) -> None:
    await seed_index(_repo_dir_path(tmp_path), REPO, V1)
    files = run_files(tmp_path)

    frozen = await files.freeze(REPO, "run_1")

    expected_sha = _sha256_bytes(V1.graph_text.encode("utf-8"))
    frozen_json = WorkLayout(tmp_path / "work", REPO).run("run_1").root / "index" / "frozen.json"
    facts = json.loads(frozen_json.read_text(encoding="utf-8"))
    assert facts["graph_sha256"] == expected_sha
    assert frozen.graph_sha256 == expected_sha
    read_back = await files.frozen(REPO, "run_1")
    assert read_back == frozen


async def test_freeze_retries_on_graph_sha256_mismatch_and_succeeds(tmp_path: Path) -> None:
    stale_record = _write_live_index_files(tmp_path, REPO, V1, digests={"src/a.py": "aa" * 32})
    mismatched_graph_record = replace(stale_record, graph_sha256="0" * 64)
    fresh_record = _write_live_index_files(tmp_path, REPO, V1, digests={"src/a.py": "aa" * 32})

    class _RetryingGraphShaIndexes:
        def __init__(self) -> None:
            self.calls = 0

        async def get(self, repository_id: RepositoryId) -> Index | None:
            self.calls += 1
            return mismatched_graph_record if self.calls == 1 else fresh_record

        async def put(self, index: Index) -> None:
            pass

        async def remove(self, repository_id: RepositoryId) -> None:
            pass

    indexes = _RetryingGraphShaIndexes()
    files = run_files(tmp_path, indexes)

    frozen = await files.freeze(REPO, "run_1")

    assert indexes.calls == 2
    assert frozen.graph_sha256 == fresh_record.graph_sha256


async def test_freeze_fails_closed_when_index_lacks_graph_sha256(tmp_path: Path) -> None:
    record = _write_live_index_files(tmp_path, REPO, V1, digests={"src/a.py": "aa" * 32})
    without_graph_sha = replace(record, graph_sha256=None)

    class _NoGraphShaIndexes:
        async def get(self, repository_id: RepositoryId) -> Index | None:
            return without_graph_sha

        async def put(self, index: Index) -> None:
            pass

        async def remove(self, repository_id: RepositoryId) -> None:
            pass

    files = run_files(tmp_path, _NoGraphShaIndexes())

    with pytest.raises(FrozenIndexMismatchError):
        await files.freeze(REPO, "run_1")


async def test_freeze_and_frozen_fail_closed_when_graph_sha256_missing_or_graph_tampered(
    tmp_path: Path, seed_index: SeedIndex
) -> None:
    await seed_index(_repo_dir_path(tmp_path), REPO, V1)
    files = run_files(tmp_path)
    frozen = await files.freeze(REPO, "run_1")
    frozen_json = WorkLayout(tmp_path / "work", REPO).run("run_1").root / "index" / "frozen.json"

    # Case 1: tampered frozen graph.json bytes mismatch recorded graph_sha256
    frozen.graph_file.write_text('{"nodes": [], "links": []}', encoding="utf-8")
    with pytest.raises(FrozenIndexMismatchError):
        await files.frozen(REPO, "run_1")
    with pytest.raises(FrozenIndexMismatchError):
        await files.freeze(REPO, "run_1")

    # Restore valid graph.json, then remove graph_sha256 from frozen.json (historical freeze)
    frozen.graph_file.write_text(V1.graph_text, encoding="utf-8")
    facts = json.loads(frozen_json.read_text(encoding="utf-8"))
    facts.pop("graph_sha256", None)
    frozen_json.write_text(json.dumps(facts), encoding="utf-8")
    with pytest.raises(FrozenIndexMismatchError):
        await files.frozen(REPO, "run_1")
    with pytest.raises(FrozenIndexMismatchError):
        await files.freeze(REPO, "run_1")


async def test_frozen_and_already_frozen_freeze_do_not_require_repo_dir(
    tmp_path: Path, seed_index: SeedIndex
) -> None:
    await seed_index(_repo_dir_path(tmp_path), REPO, V1)
    first = await run_files(tmp_path).freeze(REPO, "run_1")

    async def failing_repo_dir(repository_id: RepositoryId) -> Path:
        raise AssertionError(f"repo_dir should not be resolved once frozen ({repository_id})")

    detached = FsRunFiles(
        tmp_path / "work", FsIndexStore(failing_repo_dir), repo_dir=failing_repo_dir
    )
    assert await detached.frozen(REPO, "run_1") == first
    assert await detached.freeze(REPO, "run_1") == first


async def test_snapshot_notes_and_seed_notes_isolate_from_live_memory_edits(tmp_path: Path) -> None:
    files = run_files(tmp_path)
    notes_1 = await files.fresh_notes(REPO, "run_1")
    (notes_1 / "AGENTS.md").write_text("v1 note", encoding="utf-8")
    (notes_1 / "Bookshop").mkdir()
    (notes_1 / "Bookshop" / "Payments.md").write_text("payments v1", encoding="utf-8")

    await files.snapshot_notes(REPO, "run_1", ModelVersionId("ver_1"))

    # Live edits after publication must never contaminate the ver_1 snapshot
    (notes_1 / "AGENTS.md").write_text("mutated later", encoding="utf-8")
    (notes_1 / "Later.md").write_text("stale later note", encoding="utf-8")
    (notes_1 / "Bookshop" / "Payments.md").unlink()
    await files.snapshot_notes(REPO, "run_1", ModelVersionId("ver_1"))

    seeded = await files.seed_notes(REPO, "run_2", ModelVersionId("ver_1"))
    work = WorkLayout(tmp_path / "work", REPO)
    assert seeded == work.run("run_2").memory
    assert seeded != notes_1
    assert await files.notes_files(seeded) == ("AGENTS.md", "Bookshop/Payments.md")
    assert (seeded / "AGENTS.md").read_text(encoding="utf-8") == "v1 note"
    assert (seeded / "Bookshop" / "Payments.md").read_text(encoding="utf-8") == "payments v1"
    assert (notes_1 / "AGENTS.md").read_text(encoding="utf-8") == "mutated later"
    assert (notes_1 / "Later.md").read_text(encoding="utf-8") == "stale later note"
    assert (work.root / "memory-snapshots" / "v-ver_1").is_dir()


async def test_snapshot_notes_killed_before_any_file_operation_is_made_good_by_the_next_call(
    tmp_path: Path,
) -> None:
    at = 0
    ver = ModelVersionId("ver_1")
    while True:
        at += 1
        root = tmp_path / f"kill-{at}"
        notes = WorkLayout(root / "work", REPO).run("run_1").memory
        notes.mkdir(parents=True)
        (notes / "AGENTS.md").write_text("snap v1", encoding="utf-8")
        (notes / "Bookshop").mkdir()
        (notes / "Bookshop" / "Billing.md").write_text("billing v1", encoding="utf-8")
        with kill_before_operation(root, at):
            try:
                await run_files(root).snapshot_notes(REPO, "run_1", ver)
            except Killed:
                pass
            else:
                break

        # Mutate live notes if snapshot already finished, or keep before retrying
        files = run_files(root)
        await files.snapshot_notes(REPO, "run_1", ver)
        (notes / "AGENTS.md").write_text("after crash", encoding="utf-8")
        seeded = await files.seed_notes(REPO, "run_2", ver)
        assert await files.notes_files(seeded) == ("AGENTS.md", "Bookshop/Billing.md")
        assert (seeded / "AGENTS.md").read_text(encoding="utf-8") == "snap v1"
        assert (seeded / "Bookshop" / "Billing.md").read_text(encoding="utf-8") == "billing v1"
    assert at > 2


@pytest.mark.parametrize("prior_run_edits", [True, False])
async def test_seed_notes_killed_before_any_file_operation_is_made_good_by_the_next_call(
    tmp_path: Path, prior_run_edits: bool
) -> None:
    at = 0
    ver = ModelVersionId("ver_1")
    while True:
        at += 1
        root = tmp_path / f"kill-{at}"
        setup = run_files(root)
        notes_1 = WorkLayout(root / "work", REPO).run("run_1").memory
        notes_1.mkdir(parents=True)
        (notes_1 / "AGENTS.md").write_text("snap v1", encoding="utf-8")
        await setup.snapshot_notes(REPO, "run_1", ver)
        if prior_run_edits:
            (notes_1 / "AGENTS.md").write_text("old live", encoding="utf-8")
            (notes_1 / "Extra.md").write_text("old extra", encoding="utf-8")
        with kill_before_operation(root, at):
            try:
                await run_files(root).seed_notes(REPO, "run_2", ver)
            except Killed:
                pass
            else:
                break

        recovered = await run_files(root).seed_notes(REPO, "run_2", ver)
        expected = WorkLayout(root / "work", REPO).run("run_2").memory
        assert recovered == expected
        assert await run_files(root).notes_files(recovered) == ("AGENTS.md",), (
            f"killed before operation {at}"
        )
        assert (recovered / "AGENTS.md").read_text(encoding="utf-8") == "snap v1"
        assert not (recovered.parent / ".notes-aside").exists()
        assert not (recovered.parent / "notes-started").exists()
        (recovered / "AGENTS.md").write_text("new in run_2", encoding="utf-8")
        assert (await run_files(root).seed_notes(REPO, "run_2", ver) / "AGENTS.md").read_text(
            encoding="utf-8"
        ) == "new in run_2"
    assert at > 2


async def test_live_index_reads_repo_mage_index_without_copying_or_creating_work_folders(
    tmp_path: Path, seed_index: SeedIndex
) -> None:
    repo_dir = _repo_dir_path(tmp_path)
    seed = SeededIndex(
        version_label="v4",
        kept=frozenset({"README.md", "src/billing.py", "tests/test_billing.py"}),
        graphed=frozenset({"src/billing.py", "tests/test_billing.py"}),
        tests=frozenset({"tests/test_billing.py"}),
        manifest={"src/billing.py": "sha256:0a"},
        report="# Live\n",
    )
    await seed_index(repo_dir, REPO, seed)
    files = run_files(tmp_path)

    live = await files.live_index(REPO)

    layout = RepoMageLayout(repo_dir)
    assert live is not None
    assert live.graph_file == layout.graph
    assert live.report_file == layout.report
    assert live.code == frozenset({"src/billing.py", "tests/test_billing.py"})
    assert live.tests == frozenset({"tests/test_billing.py"})
    assert live.digests == seed.resolved_digests
    assert live.graph_sha256 == seed.resolved_graph_sha256
    assert not (tmp_path / "work").exists()


async def test_live_index_returns_none_when_files_missing_corrupt_or_sha256_mismatches(
    tmp_path: Path, seed_index: SeedIndex
) -> None:
    repo_dir = _repo_dir_path(tmp_path)
    layout = RepoMageLayout(repo_dir)
    files = run_files(tmp_path)

    # Absent index
    assert await files.live_index(REPO) is None

    # Mid-update mismatch on graph.json against index.json
    await seed_index(repo_dir, REPO, V1)
    saved_graph = layout.graph.read_bytes()
    layout.graph.write_bytes(V2.graph_text.encode("utf-8"))
    assert await files.live_index(REPO) is None
    layout.graph.write_bytes(saved_graph)
    assert await files.live_index(REPO) is not None

    # Mid-update mismatch on digests.json against index.json
    saved_digests = layout.digests.read_bytes()
    layout.digests.write_text('{"src/a.py": "ff"}', encoding="utf-8")
    assert await files.live_index(REPO) is None
    layout.digests.write_bytes(saved_digests)

    # Missing digests.json or report.md or manifest.json
    for artifact in (layout.digests, layout.report, layout.manifest):
        saved = artifact.read_bytes()
        artifact.unlink()
        assert await files.live_index(REPO) is None
        artifact.write_bytes(saved)

    # Missing digests_sha256 or graph_sha256 in index.json
    saved_record = layout.record.read_bytes()
    record_json = json.loads(saved_record)
    for key in ("digests_sha256", "graph_sha256"):
        mutated = dict(record_json)
        mutated[key] = None
        layout.record.write_text(json.dumps(mutated), encoding="utf-8")
        assert await files.live_index(REPO) is None
    layout.record.write_bytes(saved_record)
    assert await files.live_index(REPO) is not None

    # Corrupt index.json mid-update
    layout.record.write_text("{not-json", encoding="utf-8")
    assert await files.live_index(REPO) is None
