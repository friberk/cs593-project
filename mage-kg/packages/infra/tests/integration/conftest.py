"""Fixtures for the infra integration tests.

- Database stores: a migrated database, and parent rows for contracts that need them.
- The DBOS job runner: runners recording through a `RunRecorder` over the core fakes
  (`dbos_runs`, `dbos_recorder`), each on the system database it is given, stopped at teardown;
  and `dbos_harness`, which runs `dbos_harness.py` in subprocesses on `tmp_path`, for the tests
  that kill an engine.
- The agent runner: `toy_index`, the toy repository indexed once per test module, and `toy`, that
  index with a real OpenSysML tool (`mage_infra.testing.toy_model`).
- The ACP adapter: `temp_folder`, the test's own temporary folder, where the dev home is made.
"""

import hashlib
import json
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from mage_core.index.model import Index, VersionLabel
from mage_core.jobs import JobDefinition
from mage_core.recorder import RunRecorder
from mage_core.testing.clock import FakeClock
from mage_core.testing.events import FakeEventFeed, FakeRunEventLog
from mage_core.testing.index.store import an_index
from mage_core.testing.runfiles import SeededIndex
from mage_core.testing.runs import FakeRunStore
from mage_infra.db.migrate import upgrade_database
from mage_infra.db.schema import repositories, runs
from mage_infra.db.sqlite import SqliteDatabase, open_sqlite
from mage_infra.fs.layout import RepoMageLayout, ensure_mage_gitignore
from mage_infra.index.store import FsIndexStore
from mage_infra.jobs.dbos_runner import DbosJobRunner
from mage_infra.sysml import OpenSysmlTool
from mage_infra.testing.jobs import T0, DbosHarness, StartDbosRunner, make_dbos_runner
from mage_infra.testing.toy_model import Toy
from mage_infra.testing.toy_repo import ToyIndex, index_toy_repo
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncConnection

_SEEDED_AT = datetime(2026, 10, 28, 8, 0, tzinfo=UTC)


@pytest.fixture
async def migrated_database(tmp_path: Path) -> AsyncIterator[SqliteDatabase]:
    """A database in a temp folder, migrated to the head revision and opened."""
    path = tmp_path / "mage.sqlite3"
    upgrade_database(path, tmp_path / "backups")
    database = open_sqlite(path)
    try:
        yield database
    finally:
        await database.dispose()


async def _insert_repository(connection: AsyncConnection, repository_id: str) -> None:
    await connection.execute(
        insert(repositories)
        .values(
            id=repository_id,
            name=repository_id,
            path=f"/seeded/{repository_id}",
            added_at=_SEEDED_AT,
        )
        .on_conflict_do_nothing()
    )


@pytest.fixture
def insert_repository(
    migrated_database: SqliteDatabase,
) -> Callable[[str], Awaitable[None]]:
    """Inserts a bare repository row, as the parent a run row needs. Idempotent."""

    async def seed(repository_id: str) -> None:
        async with migrated_database.writer.begin() as connection:
            await _insert_repository(connection, repository_id)

    return seed


@pytest.fixture
def insert_run(
    migrated_database: SqliteDatabase,
) -> Callable[[str, str], Awaitable[None]]:
    """Inserts a bare queued run (and its repository if absent), the parent an event needs."""

    async def seed(run_id: str, repository_id: str) -> None:
        async with migrated_database.writer.begin() as connection:
            await _insert_repository(connection, repository_id)
            await connection.execute(
                insert(runs).values(
                    id=run_id,
                    repository_id=repository_id,
                    kind="derive",
                    status="queued",
                    created_at=_SEEDED_AT,
                )
            )

    return seed


@pytest.fixture
def dbos_runs() -> FakeRunStore:
    """The record of runs the DBOS runner's tests read back."""
    return FakeRunStore()


@pytest.fixture
def dbos_recorder(dbos_runs: FakeRunStore) -> RunRecorder:
    return RunRecorder(dbos_runs, FakeRunEventLog(FakeEventFeed()), FakeClock(T0))


@pytest.fixture
async def start_dbos_runner(dbos_recorder: RunRecorder) -> AsyncIterator[StartDbosRunner]:
    """Makes and starts a runner on a system database; stops each at teardown."""
    started: list[DbosJobRunner] = []

    async def start(system_database: Path, job: JobDefinition) -> DbosJobRunner:
        runner = make_dbos_runner(system_database, dbos_recorder)
        await runner.define(job)
        await runner.start()
        started.append(runner)
        return runner

    yield start
    for runner in reversed(started):
        await runner.stop()


@pytest.fixture
def dbos_harness(tmp_path: Path) -> DbosHarness:
    """The harness process on `tmp_path`: its `dbos.sqlite3` is `tmp_path / "dbos.sqlite3"`."""
    return DbosHarness(Path(__file__).with_name("dbos_harness.py"), tmp_path)


@pytest.fixture(scope="module")
def toy_index(tmp_path_factory: pytest.TempPathFactory) -> ToyIndex:
    """The toy repository, indexed by graphify once per test module (`index_toy_repo`)."""
    return index_toy_repo(tmp_path_factory.mktemp("toy"))


@pytest.fixture
async def toy(toy_index: ToyIndex, tmp_path: Path) -> AsyncIterator[Toy]:
    """The toy's index and a real OpenSysML tool, for the tests that change the toy's graph."""
    tool = await OpenSysmlTool.start()
    try:
        yield Toy(toy_index, tmp_path, tool)
    finally:
        await tool.close()


type SeedIndex = Callable[[Path, str, SeededIndex], Awaitable[None]]


def _write_seeded_index(repo_root: Path, repository_id: str, seeded: SeededIndex) -> Index:
    repo_root.mkdir(parents=True, exist_ok=True)
    layout = RepoMageLayout(repo_root)
    layout.root.mkdir(exist_ok=True)
    ensure_mage_gitignore(layout.root)
    layout.index.mkdir(exist_ok=True)
    graph_bytes = seeded.graph_text.encode("utf-8")
    report_bytes = seeded.report.encode("utf-8")
    manifest_bytes = json.dumps(seeded.manifest).encode("utf-8")
    digests_bytes = json.dumps(seeded.resolved_digests, sort_keys=True).encode("utf-8")
    layout.graph.write_bytes(graph_bytes)
    layout.report.write_bytes(report_bytes)
    layout.manifest.write_bytes(manifest_bytes)
    layout.digests.write_bytes(digests_bytes)
    return replace(
        an_index(repository_id),
        version_label=VersionLabel(seeded.version_label),
        kept=tuple(sorted(seeded.kept)),
        report_sha256=hashlib.sha256(report_bytes).hexdigest(),
        manifest_sha256=hashlib.sha256(manifest_bytes).hexdigest(),
        digests_sha256=hashlib.sha256(digests_bytes).hexdigest(),
        graph_sha256=hashlib.sha256(graph_bytes).hexdigest(),
    )


@pytest.fixture
def seed_index() -> SeedIndex:
    """Makes a `SeededIndex` the repository's current index under `<repo>/.mage/index`: its
    files, then its record last, as the engine writes them."""

    async def seed(repo_root: Path, repository_id: str, seeded: SeededIndex) -> None:
        record = _write_seeded_index(repo_root, repository_id, seeded)

        async def resolve(_: str) -> Path:
            return repo_root

        await FsIndexStore(resolve).put(record)

    return seed


@pytest.fixture
def temp_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The test's own temporary folder, where `tempfile` makes the dev home."""
    folder = tmp_path / "temp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder
