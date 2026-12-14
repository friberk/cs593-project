"""The engine's composition on real adapters: `build_engine_app`'s lifespan (SQLite, the event
feed, the run store, the index record store, the JSON graph store, the index worker, the
watcher, the indexers, the browser and the DBOS runner) in a temp data folder, through the API.

Each test enters the real lifespan in its own event loop, so each DBOS lifetime sits inside one
loop, and the lifespan's exit stops it. The data folder and the repositories are sibling folders
of `tmp_path`. Every wait polls the API with a deadline.
"""

import asyncio
import hashlib
import logging
import os
import sys
import unicodedata
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from mage_core.index.indexers import Indexers
from mage_core.jobs import Flow, JobDefinition
from mage_core.repositories import Repository
from mage_core.testing.index.graph import write_small_repository
from mage_core.usecases import AppPorts, ReconcileReport, follow_derive_endings, reconcile_runs
from mage_core.usecases.repositories import start_repositories
from mage_engine import services
from mage_engine.api.factory import build_engine_app
from mage_engine.runtime.paths import EnginePaths
from mage_engine.settings import EngineSettings
from mage_infra.agents.acp import AcpSessions
from mage_infra.db.migrate import upgrade_database
from mage_infra.db.sqlite import SqliteDatabase
from mage_infra.fs.layout import RepoMageLayout
from mage_infra.index.graph_store import JsonGraphStore
from mage_infra.jobs.dbos_runner import DbosJobRunner
from mage_infra.mcp.server import PATH
from mage_infra.sysml.opensysml import OpenSysmlTool
from mage_infra.testing.acp_harness import piece
from mage_infra.testing.jobs import DBOS_POLLING_S
from pydantic import SecretStr

TOKEN = "services-token-0123456789-abcdefghijklmnopq"
PORT = 43177
WAIT_S = 60.0
POLL_S = 0.02

type Json = dict[str, Any]


def engine_paths(data_dir: Path) -> EnginePaths:
    return EnginePaths.resolve("prod", None, data_dir)


@asynccontextmanager
async def running_app(data_dir: Path) -> AsyncGenerator[tuple[httpx.AsyncClient, FastAPI]]:
    """The engine's app, migrated and through its real lifespan, a client holding its token, and
    the app, whose state holds the ports its lifespan wired."""
    settings = EngineSettings(
        data_dir=data_dir,
        engine_token=SecretStr(TOKEN),
        web_dist=None,
        jobs_polling_interval_s=DBOS_POLLING_S,
    )
    paths = engine_paths(data_dir)
    paths.data_dir.mkdir(parents=True, exist_ok=True)
    upgrade_database(paths.database, paths.backups)  # `run_engine` migrates before it serves
    app = build_engine_app(settings, paths, TOKEN, PORT)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=f"http://127.0.0.1:{PORT}",
            headers={"Authorization": f"Bearer {TOKEN}"},
        ) as client,
    ):
        yield client, app


@asynccontextmanager
async def running_engine(data_dir: Path) -> AsyncGenerator[httpx.AsyncClient]:
    async with running_app(data_dir) as (client, _app):
        yield client


def ports_of(app: FastAPI) -> AppPorts:
    ports: AppPorts = app.state.ports
    return ports


async def until[T](condition: Callable[[], Awaitable[T | None]], what: str) -> T:
    """Poll `condition` until it returns something other than None or False, with a deadline."""
    try:
        async with asyncio.timeout(WAIT_S):
            while True:
                result = await condition()
                if result is not None and result is not False:
                    return result
                await asyncio.sleep(POLL_S)
    except TimeoutError:
        raise AssertionError(f"timed out after {WAIT_S}s waiting for {what}") from None


def ok_json(response: httpx.Response, status: int = 200) -> Any:
    assert response.status_code == status, response.text
    return response.json()


async def add_indexed(client: httpx.AsyncClient, path: Path) -> Json:
    """Adds the folder at `path` and waits for its first index; returns the repository as the
    API then shows it."""
    added: Json = ok_json(await client.post("/api/repositories", json={"path": str(path)}), 201)

    async def ready() -> Json | None:
        found: Json = ok_json(await client.get(f"/api/repositories/{added['id']}"))
        index = found["index"]
        return found if index is not None and index["status"] == "ready" else None

    return await until(ready, f"the index of {path}")


def fingerprint(root: Path) -> dict[str, tuple[str, int]]:
    """Every path under `root` outside `.mage/` (excluding `root` itself, whose mtime changes when
    `.mage/` is created): for each path its content hash (a symlink's target, a folder's nothing)
    and its modification time in nanoseconds."""
    found: dict[str, tuple[str, int]] = {}
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if ".mage" in rel.parts:
            continue
        if path.is_symlink():
            content = os.readlink(path)
        elif path.is_file():
            content = hashlib.sha256(path.read_bytes()).hexdigest()
        else:
            content = ""
        found[str(rel)] = (content, path.lstat().st_mtime_ns)
    return found


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return write_small_repository(tmp_path / "repo")


# --- start-up, shut-down and health -------------------------------------------------------------


async def test_startup_runs_in_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The derivation's two flows and its job, defined before DBOS's launch, then the reconcile,
    then the cancelling of the jobs another version left, then the follower of derivations'
    endings, then the repositories (their graphs loaded, their indexers started)."""
    happened: list[str] = []
    launch = DbosJobRunner.start
    cancel_not_resumable = DbosJobRunner.cancel_not_resumable
    define, define_flow = DbosJobRunner.define, DbosJobRunner.define_flow

    async def defining(runner: DbosJobRunner, job: JobDefinition) -> None:
        happened.append(f"define the job {job.kind} run by {job.root}")
        await define(runner, job)

    async def defining_flow(runner: DbosJobRunner, flow: Flow) -> None:
        happened.append(f"define the flow {flow.name}")
        await define_flow(runner, flow)

    async def following(ports: AppPorts) -> None:
        happened.append("follow the endings of derivations")
        await follow_derive_endings(ports)

    async def launching(runner: DbosJobRunner) -> None:
        happened.append("launch dbos")
        await launch(runner)

    async def reconciling(ports: AppPorts) -> ReconcileReport:
        happened.append("reconcile runs")
        return await reconcile_runs(ports)

    async def cancelling(runner: DbosJobRunner) -> int:
        happened.append("cancel not resumable jobs")
        return await cancel_not_resumable(runner)

    async def starting(ports: AppPorts, graph_file: Callable[[Repository], Path]) -> None:
        happened.append("start repositories")
        await start_repositories(ports, graph_file)

    monkeypatch.setattr(DbosJobRunner, "define", defining)
    monkeypatch.setattr(DbosJobRunner, "define_flow", defining_flow)
    monkeypatch.setattr(DbosJobRunner, "start", launching)
    monkeypatch.setattr(services, "reconcile_runs", reconciling)
    monkeypatch.setattr(DbosJobRunner, "cancel_not_resumable", cancelling)
    monkeypatch.setattr(services, "follow_derive_endings", following)
    monkeypatch.setattr(services, "start_repositories", starting)

    async with running_engine(tmp_path / "data"):
        pass

    assert happened[:6] == [
        "define the flow derive",
        "define the flow derive.part",
        "define the job derive run by derive",
        "launch dbos",
        "reconcile runs",
        "cancel not resumable jobs",
    ]
    # the follower is a task of its own, started before the repositories: it runs from the
    # first await on, which may come inside `start_repositories`
    assert sorted(happened[6:]) == ["follow the endings of derivations", "start repositories"]


async def test_the_engine_starts_with_no_java_and_no_tla_jar(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the specification passes need them: a derivation fails there, and nothing else of
    the engine depends on them (ruling R12)."""
    monkeypatch.setenv("MAGE_JAVA", str(tmp_path / "no-java"))
    monkeypatch.setenv("MAGE_TLA_JAR", str(tmp_path / "no.jar"))

    async with running_engine(tmp_path / "data") as client:
        health = ok_json(await client.get("/api/health"))

    assert health["status"] == "ok"


async def test_shutdown_runs_in_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The follower of derivations' endings stops first (no run starts while the jobs stop), then
    the runner, then the agent's sessions (a piece of work settles until the runner stops), then
    the indexers close (each worker stopped and awaited), then the SysML tool (a
    job may read a model until the runner stops), then the graph store, then the database."""
    happened: list[str] = []

    async def following(ports: AppPorts) -> None:
        try:
            await follow_derive_endings(ports)
        finally:
            happened.append("stop following the endings of derivations")

    monkeypatch.setattr(services, "follow_derive_endings", following)

    def spy(owner: type, name: str, what: str) -> None:
        real = getattr(owner, name)

        async def spied(self: object) -> None:
            happened.append(what)
            await real(self)

        monkeypatch.setattr(owner, name, spied)

    spy(DbosJobRunner, "stop", "stop jobs")
    spy(AcpSessions, "close", "close the agent's sessions")
    spy(Indexers, "close", "close indexers")
    spy(OpenSysmlTool, "close", "close the sysml tool")
    spy(JsonGraphStore, "close", "close graph store")
    spy(SqliteDatabase, "dispose", "dispose database")

    async with running_engine(tmp_path / "data"):
        pass

    assert happened == [
        "stop following the endings of derivations",
        "stop jobs",
        "close the agent's sessions",
        "close indexers",
        "close the sysml tool",
        "close graph store",
        "dispose database",
    ]


@pytest.mark.parametrize(
    ("cancelled", "logged"),
    [(2, ["cancelled 2 unfinished jobs another version of MAGE left"]), (0, [])],
    ids=["some", "none"],
)
async def test_startup_logs_how_many_jobs_of_another_version_it_cancelled(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    cancelled: int,
    logged: list[str],
) -> None:
    async def cancelling(_runner: DbosJobRunner) -> int:
        return cancelled

    monkeypatch.setattr(DbosJobRunner, "cancel_not_resumable", cancelling)

    with caplog.at_level(logging.INFO, logger="mage_engine.services"):
        async with running_engine(tmp_path / "data"):
            pass

    assert [
        record.getMessage()
        for record in caplog.records
        if record.name == "mage_engine.services" and "another version" in record.getMessage()
    ] == logged


async def test_a_sessions_token_lists_the_work_tools_at_the_engines_mcp_route(
    tmp_path: Path,
) -> None:
    """The route the bridge reaches is served by the engine's own app, with its MCP server's
    lifespan run; the token of a piece of work lists that work's tools."""
    async with running_app(tmp_path / "data") as (client, app):
        given = piece(tmp_path / "work", app.state.work.registry, "behavior/Shop/behavior.after.0")
        answer = await client.post(
            PATH,
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={
                "Authorization": f"Bearer {given.token}",
                "Accept": "application/json, text/event-stream",
            },
        )

    assert answer.status_code == 200, answer.text
    assert '"name":"submit"' in answer.text.replace(" ", "")


async def test_probes_are_database_and_jobs(tmp_path: Path) -> None:
    async with running_engine(tmp_path / "data") as client:
        health = ok_json(await client.get("/api/health"))

    assert health["status"] == "ok"
    assert [(c["name"], c["ok"]) for c in health["components"]] == [
        ("database", True),
        ("jobs", True),
    ]


@pytest.mark.skipif(sys.platform != "darwin", reason="names are NFC on macOS only")
async def test_own_folders_are_canonical_and_nfc(tmp_path: Path) -> None:
    """A data folder named in NFD, reached through a symlink, is still never watched nor added:
    the watcher names paths in NFC."""
    real = tmp_path / unicodedata.normalize("NFD", "café")
    real.mkdir()
    (tmp_path / "alias").symlink_to(real, target_is_directory=True)
    data_dir = tmp_path / "alias" / "data"

    async with running_app(data_dir) as (_client, app):
        own = ports_of(app).indexers.own_folders

    canonical = nfc_realpath(real / "data")
    assert own == (Path(canonical), Path(canonical) / "logs")
    assert canonical != str(real / "data")  # the case is real: the name was NFD


def nfc_realpath(path: Path) -> str:
    return unicodedata.normalize("NFC", os.path.realpath(path))


async def test_a_reconcile_that_fails_after_the_launch_leaves_no_dbos_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    launched: list[bool] = []

    async def failing_reconcile(ports: AppPorts) -> None:
        launched.append(isinstance(ports.jobs, DbosJobRunner) and ports.jobs.running)
        raise RuntimeError("reconciliation failed")

    with monkeypatch.context() as patched:
        patched.setattr(services, "reconcile_runs", failing_reconcile)
        with pytest.raises(RuntimeError, match="reconciliation failed"):
            async with running_engine(tmp_path / "first"):
                pass

    async with running_engine(tmp_path / "second") as client:
        health = ok_json(await client.get("/api/health"))

    assert launched == [True]
    assert [(c["name"], c["ok"]) for c in health["components"]][-1] == ("jobs", True)


async def test_a_second_engine_in_the_process_fails_without_stopping_the_first(
    tmp_path: Path, repo: Path
) -> None:
    async with running_engine(tmp_path / "first") as client:
        with pytest.raises(RuntimeError, match="already running"):
            async with running_engine(tmp_path / "second"):
                pass

        health = ok_json(await client.get("/api/health"))
        found = await add_indexed(client, repo)

    assert [(c["name"], c["ok"]) for c in health["components"]][-1] == ("jobs", True)
    assert found["index"]["status"] == "ready"


async def test_browsing_a_nul_path_answers_a_problem(tmp_path: Path) -> None:
    async with running_engine(tmp_path / "data") as client:
        response = await client.get("/api/browse?path=%00")

    assert 400 <= response.status_code < 500, response.text
    assert response.headers["content-type"] == "application/problem+json"


# --- the index, end to end in the process -------------------------------------------------------


async def test_an_index_is_kept_in_the_repositorys_dot_mage_folder(
    tmp_path: Path, repo: Path
) -> None:
    data_dir = tmp_path / "Application Support %x" / "MAGE 100%"

    async with running_engine(data_dir) as client:
        found = await add_indexed(client, repo)

    index_folder = RepoMageLayout(repo).index
    assert {"graph.json", "index.json"} <= {entry.name for entry in index_folder.iterdir()}
    assert found["index"]["counts"]["code_files"] == 3


async def test_the_repository_stays_byte_identical_through_add_index_and_removal(
    tmp_path: Path, repo: Path
) -> None:
    before = fingerprint(repo)
    data_dir = tmp_path / "data"

    async with running_engine(data_dir) as client:
        found = await add_indexed(client, repo)
        assert fingerprint(repo) == before
        removed = await client.delete(f"/api/repositories/{found['id']}")
        assert removed.status_code == 204, removed.text

    assert fingerprint(repo) == before
    assert RepoMageLayout(repo).record.is_file()
    assert not (engine_paths(data_dir).work / found["id"]).exists()


async def test_a_restart_lists_the_same_repositories_and_their_last_index(
    tmp_path: Path, repo: Path
) -> None:
    data_dir = tmp_path / "data"
    async with running_engine(data_dir) as client:
        found = await add_indexed(client, repo)

    async with running_engine(data_dir) as client:
        again: Json = ok_json(await client.get(f"/api/repositories/{found['id']}"))
        label = found["index"]["version_label"]
        code_map: Json = ok_json(
            await client.get(f"/api/repositories/{found['id']}/code-map", params={"version": label})
        )

    assert again["index"]["version_label"] == label
    assert code_map["version_label"] == label
