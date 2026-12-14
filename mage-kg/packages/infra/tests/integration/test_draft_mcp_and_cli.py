"""Integration tests for the 5 model-first draft MCP tools and `mage draft approve` CLI."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
from collections.abc import AsyncGenerator, Callable, Mapping
from contextlib import asynccontextmanager, closing
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx2
import mcp_types as types
import pytest
import typer
from mage_core.drafts import DesignDraftId, DraftConflict, tree_sha256
from mage_core.index.model import Index, IndexCounts, IndexDiagnostics, VersionLabel
from mage_core.repositories import Repository, RepositoryId
from mage_core.runs import DeriveRequest, Run, RunId
from mage_core.specs import SpecRun
from mage_core.sysml import SysmlDocument
from mage_core.testing.app import FakeApp, fake_app
from mage_core.testing.clock import FakeClock
from mage_core.usecases import AppPorts
from mage_engine import cli as cli_module
from mage_engine.cli import app as cli_app
from mage_engine.runtime.paths import EnginePaths
from mage_indexing.graphify_adapter import GRAPH_FILE, REPORT_FILE, build_index
from mage_infra.fs.layout import RepoMageLayout, ensure_mage_gitignore
from mage_infra.fs.reading import FsFileReader
from mage_infra.index.graph_store import JsonGraphStore
from mage_infra.index.store import FsIndexStore
from mage_infra.mcp.draft_tools import approve_draft_for_cli, inspect_draft_for_cli
from mage_infra.mcp.model_tools import ANSWER_LIMIT, model_tools
from mage_infra.mcp.schemas import (
    DraftApproveOutput,
    DraftCheckOutput,
    DraftDiffOutput,
    DraftOpenOutput,
    DraftReconcileOutput,
)
from mage_infra.mcp.server import app as mcp_app
from mage_infra.mcp.server import listening
from mage_infra.mcp.tools import Caller
from mage_infra.modelstore import SqliteModelStore
from mage_infra.runfiles.fs import DIGESTS_FILE, FsRunFiles
from mage_infra.specs import LocatedSpecChecker, default_jar
from mage_infra.sysml.opensysml import OpenSysmlTool
from mage_infra.testing.toy_model import the_toys_finished_model
from mage_infra.testing.toy_repo import write_toy_repo
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from typer.testing import CliRunner

MODEL_TOKEN = "model-token"
REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

VALID_SPEC_TLA = """---- MODULE SimpleSpec ----
EXTENDS Naturals
VARIABLE x
Init == x = 0
Next == x' = IF x < 3 THEN x + 1 ELSE x
Bounded == x <= 3
====
"""

VALID_SPEC_CFG = """INIT Init
NEXT Next
INVARIANT Bounded
"""

VIOLATED_SPEC_CFG = """INIT Init
NEXT Next
INVARIANT AlwaysZero
"""

VIOLATED_SPEC_TLA = """---- MODULE ViolatedSpec ----
EXTENDS Naturals
VARIABLE x
Init == x = 0
Next == x' = x + 1
AlwaysZero == x = 0
====
"""

BROKEN_SPEC_TLA = """---- MODULE BrokenSpec ----
EXTENDS Naturals
VARIABLE x
Init == UndefinedOperator
====
"""

BROKEN_SPEC_CFG = """INIT Init
"""


def _java() -> Path:
    found = shutil.which("java")
    if found is not None and default_jar().is_file():
        return Path(found)
    located = subprocess.run(
        ["mise", "which", "java"],
        cwd=REPOSITORY_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if located.returncode != 0 or not default_jar().is_file():
        pytest.fail("Java or tla2tools.jar for TLA+ tools is missing: run `mise install` once")
    return Path(located.stdout.strip())


def _spec_checker(tmp_path: Path) -> LocatedSpecChecker:
    java = _java()
    env = {**os.environ, "PATH": f"{java.parent}{os.pathsep}{os.environ.get('PATH', '')}"}
    return LocatedSpecChecker(tmp_path / "tlc-work", heap_mb=512, environ=env)


@pytest.fixture
async def sysml() -> AsyncGenerator[OpenSysmlTool]:
    tool = await OpenSysmlTool.start()
    try:
        yield tool
    finally:
        await tool.close()


@pytest.fixture
async def world() -> AsyncGenerator[FakeApp]:
    async with fake_app() as running:
        yield running


@asynccontextmanager
async def served_ports(ports_factory: Callable[[], AppPorts]) -> AsyncGenerator[str]:
    callers = {MODEL_TOKEN: Caller("model", None)}
    server_app = mcp_app(model_tools(ports_factory, limit=ANSWER_LIMIT), callers.get)
    async with listening(server_app) as url:
        yield url


@asynccontextmanager
async def connected(url: str) -> AsyncGenerator[Client]:
    headers = {"Authorization": f"Bearer {MODEL_TOKEN}"}
    async with (
        httpx2.AsyncClient(headers=headers, timeout=httpx2.Timeout(60.0)) as http,
        Client(streamable_http_client(url, http_client=http)) as client,
    ):
        yield client


def _text_of(result: types.CallToolResult) -> str:
    (content,) = result.content
    assert isinstance(content, types.TextContent)
    return content.text


async def _index_repo(
    repo_root: Path,
    repo_id: RepositoryId,
    index_store: FsIndexStore,
    graph_store: JsonGraphStore,
) -> str:
    mage_layout = RepoMageLayout(repo_root)
    mage_layout.root.mkdir(exist_ok=True)
    ensure_mage_gitignore(mage_layout.root)
    index_dir = mage_layout.index
    index_dir.mkdir(exist_ok=True)
    report = build_index(repo_root, index_dir, on_phase=lambda _phase: None)
    digests_sha = hashlib.sha256((index_dir / DIGESTS_FILE).read_bytes()).hexdigest()
    await index_store.put(
        Index(
            repository_id=repo_id,
            version_label=VersionLabel(report.version_label),
            graphify_version=report.graphify_version,
            indexed_at=datetime.now(UTC),
            counts=IndexCounts(
                files=len(report.walk.kept),
                code_files=len(report.walk.code),
                nodes=report.nodes,
                relations=report.relations,
                relations_dropped=report.relations_dropped,
                rationale_stripped=report.rationale_stripped,
                failed_sources=report.failed_sources,
                skipped_sources=report.skipped_sources,
            ),
            diagnostics=IndexDiagnostics(
                unclassified=report.walk.unclassified,
                sensitive=report.walk.sensitive,
                ignored=report.walk.ignored,
                pruned_dirs=report.walk.pruned_dirs,
                walk_errors=report.walk.walk_errors,
            ),
            kept=report.walk.kept,
            report_sha256=hashlib.sha256((index_dir / REPORT_FILE).read_bytes()).hexdigest(),
            manifest_sha256=report.manifest_sha256,
            digests_sha256=digests_sha,
            graph_sha256=report.graph_sha256,
        )
    )
    await graph_store.load(
        repo_id,
        VersionLabel(report.version_label),
        index_dir / GRAPH_FILE,
        expected_sha256=report.graph_sha256,
    )
    return report.version_label


def _init_git_branch(repo_root: Path, git_branch: str) -> None:
    subprocess.run(["git", "init"], cwd=repo_root, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo_root,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test"],
        cwd=repo_root,
        check=True,
        capture_output=True,
    )
    subprocess.run(["git", "add", "."], cwd=repo_root, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "init", "--allow-empty"],
        cwd=repo_root,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "checkout", "-b", git_branch],
        cwd=repo_root,
        check=True,
        capture_output=True,
    )


async def _setup_sqlite_repo(
    tmp_path: Path,
    world: FakeApp,
    sysml: OpenSysmlTool,
    *,
    name: str = "widget-app",
    files: Mapping[str, str] | None = None,
    use_toy: bool = False,
    git_branch: str | None = None,
    publish_docs: list[SysmlDocument] | None = None,
    work_root: Path | None = None,
) -> tuple[AppPorts, Repository, Path, SqliteModelStore, FsIndexStore, JsonGraphStore]:
    repo_root = tmp_path / name
    repo_root.mkdir(parents=True, exist_ok=True)
    if use_toy:
        write_toy_repo(repo_root)
    if files:
        for rel, content in files.items():
            dest = repo_root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf-8")

    if git_branch is not None:
        await asyncio.to_thread(_init_git_branch, repo_root, git_branch)

    repo = Repository(
        id=world.ports.ids.new("repo"),
        name=name,
        path=str(repo_root),
        added_at=world.ports.clock.now(),
    )
    await world.ports.repositories.add(repo)

    repos_map: dict[RepositoryId, Path] = {repo.id: repo_root}

    async def _repo_dir(repository_id: RepositoryId) -> Path:
        return repos_map[repository_id]

    resolved_work_root = work_root if work_root is not None else tmp_path / "work"
    idx_store = FsIndexStore(_repo_dir)
    graph_store = JsonGraphStore()
    runfiles = FsRunFiles(resolved_work_root, idx_store, repo_dir=_repo_dir)
    sqlite_store = SqliteModelStore(
        repo_dir=_repo_dir,
        work_dir=lambda repository_id: resolved_work_root / repository_id,
        clock=world.ports.clock,
    )
    code_version = await _index_repo(repo_root, repo.id, idx_store, graph_store)

    if publish_docs is not None:
        run_id = "seed_run"
        await sqlite_store.begin_run(repo.id, run_id, seed=publish_docs)
        await sqlite_store.publish(
            repo.id,
            run_id,
            "views",
            code_version=code_version,
        )

    ports = replace(
        world.ports,
        models=sqlite_store,
        drafts=sqlite_store,
        sysml=sysml,
        indexes=idx_store,
        runfiles=runfiles,
        graphs=graph_store,
        files=FsFileReader(),
        specs=_spec_checker(tmp_path),
    )
    return ports, repo, repo_root, sqlite_store, idx_store, graph_store


def _minimal_app_files() -> dict[str, str]:
    return {
        "app/alpha.py": (
            'def alpha(x: int) -> int:\n    """Return incremented integer."""\n    return x + 1\n'
        ),
        "app/beta.py": (
            'def beta(x: int) -> int:\n    """Return doubled integer."""\n    return x * 2\n'
        ),
        "tests/test_app.py": (
            "from app.alpha import alpha\n"
            "from app.beta import beta\n\n"
            "def test_app() -> None:\n"
            "    assert alpha(1) == 2\n"
            "    assert beta(2) == 4\n"
        ),
    }


def _minimal_base_docs(
    *, alpha_extra: str = "", beta_doc: str = "Beta subsystem."
) -> list[SysmlDocument]:
    return [
        SysmlDocument(
            "Widget.sysml",
            "package Widget {\n"
            "    private import Mage::*;\n"
            "    private import Alpha::Alpha;\n"
            "    private import Beta::Beta;\n"
            "    part def Widget {\n"
            "        doc /* Widget application root. */\n"
            "        part alpha : Alpha;\n"
            "        part beta : Beta;\n"
            "    }\n"
            "}\n",
        ),
        SysmlDocument(
            "Widget/Alpha.sysml",
            "package Alpha {\n"
            "    private import Mage::*;\n"
            "    part def Alpha {\n"
            "        doc /* Alpha subsystem. */\n"
            '        @Mage::Realization { path = "app/alpha.py"; }\n'
            f"{alpha_extra}"
            "    }\n"
            "}\n",
        ),
        SysmlDocument(
            "Widget/Beta.sysml",
            "package Beta {\n"
            "    private import Mage::*;\n"
            "    part def Beta {\n"
            f"        doc /* {beta_doc} */\n"
            '        @Mage::Realization { path = "app/beta.py"; }\n'
            "    }\n"
            "}\n",
        ),
        SysmlDocument(
            "Widget/WidgetVerification.sysml",
            "package WidgetVerification {\n"
            "    private import Mage::*;\n"
            "    private import VerificationCases::*;\n"
            "    private import Widget::Widget;\n"
            "    verification def AppTest {\n"
            "        doc /* Verifies widget behavior. */\n"
            "        subject s : Widget;\n"
            '        @Mage::Realization { path = "tests/test_app.py"; }\n'
            '        @Mage::Source { path = "tests/test_app.py"; '
            'quote = "assert alpha(1) == 2"; }\n'
            '        @Mage::Source { path = "tests/test_app.py"; '
            'quote = "assert beta(2) == 4"; }\n'
            "    }\n"
            "}\n",
        ),
    ]


async def test_draft_open_brownfield_and_greenfield_with_git_branch_capture(
    world: FakeApp, sysml: OpenSysmlTool, tmp_path: Path
) -> None:
    toy_docs = [SysmlDocument(path, text) for path, text in the_toys_finished_model().items()]
    ports, repo, repo_root, _sqlite_store, _, _ = await _setup_sqlite_repo(
        tmp_path,
        world,
        sysml,
        name="bookshop-repo",
        use_toy=True,
        git_branch="feat/plan-cache",
        publish_docs=[
            *toy_docs,
            SysmlDocument("Bookshop/Views.sysml", "package BookshopViews {}\n"),
        ],
    )

    green_root = tmp_path / "green-repo"
    green_root.mkdir()
    green_repo = Repository(
        id=ports.ids.new("repo"),
        name="fresh-api",
        path=str(green_root),
        added_at=ports.clock.now(),
    )
    await ports.repositories.add(green_repo)

    async def _green_repo_dir(rid: RepositoryId) -> Path:
        return green_root if rid == green_repo.id else repo_root

    sqlite_green = SqliteModelStore(
        repo_dir=_green_repo_dir,
        work_dir=lambda rid: tmp_path / "work" / rid,
        clock=ports.clock,
    )
    ports = replace(ports, models=sqlite_green, drafts=sqlite_green)

    async with served_ports(lambda: ports) as url, connected(url) as client:
        # Missing repo -> MCP error
        missing = await client.call_tool(
            "draft_open", {"repository": "no-such-repo", "title": "Nope", "base": "greenfield"}
        )
        assert missing.is_error is True

        # Brownfield base="current": copies current minus DEFAULT_SEED_EXCLUDE and git branch
        brown_res = await client.call_tool(
            "draft_open",
            {"repository": repo.id, "title": "Add caching", "base": "current"},
        )
        assert not brown_res.is_error, _text_of(brown_res)
        brown_out = DraftOpenOutput.model_validate(brown_res.structured_content)
        assert brown_out.status == "drafting"
        assert brown_out.branch_name == "feat/plan-cache"
        assert brown_out.base_version_id is not None
        ws_brown = Path(brown_out.workspace_path)
        assert await asyncio.to_thread(ws_brown.is_dir)
        assert await asyncio.to_thread((ws_brown / "Bookshop.sysml").is_file)
        assert not await asyncio.to_thread((ws_brown / "Bookshop/Views.sysml").exists)

        # Greenfield base="greenfield" with optional parts: minimal seed works cleanly
        green_res = await client.call_tool(
            "draft_open",
            {
                "repository": green_repo.id,
                "title": "Bootstrap design",
                "base": "greenfield",
                "parts": ["Auth", "Ledger"],
            },
        )
        assert not green_res.is_error, _text_of(green_res)
        green_out = DraftOpenOutput.model_validate(green_res.structured_content)
        assert green_out.status == "drafting"
        assert green_out.base_version_id is None
        ws_green = Path(green_out.workspace_path)
        assert await asyncio.to_thread((ws_green / "Mage.sysml").is_file)
        sysml_files = await asyncio.to_thread(
            lambda: sorted(p.relative_to(ws_green).as_posix() for p in ws_green.rglob("*.sysml"))
        )
        assert len(sysml_files) >= 2

        green_check_res = await client.call_tool(
            "draft_check",
            {"repository": green_repo.id, "draft_id": green_out.draft_id, "run_tlc": False},
        )
        assert not green_check_res.is_error, _text_of(green_check_res)
        green_check = DraftCheckOutput.model_validate(green_check_res.structured_content)
        assert green_check.valid is True, green_check.problems


async def test_draft_check_tie_free_rules_tlc_and_dangling_crossings(
    world: FakeApp, sysml: OpenSysmlTool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_docs = [
        SysmlDocument(
            "Acme.sysml",
            "package Acme {\n"
            "    private import Mage::*;\n"
            "    private import Billing::Billing;\n"
            "    part def Acme {\n"
            "        doc /* Acme root. */\n"
            '        @Mage::Realization { path = "app/alpha.py"; }\n'
            "        part billing : Billing;\n"
            "    }\n"
            "}\n",
        ),
        SysmlDocument(
            "Acme/Billing.sysml",
            "package Billing {\n"
            "    private import Mage::*;\n"
            "    part def Billing {\n"
            "        doc /* Billing part. */\n"
            '        @Mage::Realization { path = "app/beta.py"; }\n'
            '        @Mage::Crossing { other = "Acme::Acme"; direction = "in"; '
            'reason = "called by root"; }\n'
            "    }\n"
            "}\n",
        ),
    ]
    ports, repo, _, sqlite_store, _, _ = await _setup_sqlite_repo(
        tmp_path,
        world,
        sysml,
        name="acme-repo",
        files=_minimal_app_files(),
        publish_docs=seed_docs,
    )

    async with served_ports(lambda: ports) as url, connected(url) as client:
        # 1. @Mage::Planned on zero code passes tie-free check & computes planned_scope
        open_res = await client.call_tool(
            "draft_open", {"repository": repo.id, "title": "Plan Cache", "base": "current"}
        )
        open_out = DraftOpenOutput.model_validate(open_res.structured_content)
        ws = Path(open_out.workspace_path)
        (ws / "Acme.sysml").write_text(
            "package Acme {\n"
            "    private import Mage::*;\n"
            "    private import Billing::Billing;\n"
            "    private import Cache::Cache;\n"
            "    part def Acme {\n"
            "        doc /* Acme root. */\n"
            '        @Mage::Realization { path = "app/alpha.py"; }\n'
            "        part billing : Billing;\n"
            "        part cache : Cache;\n"
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        (ws / "Acme/Cache.sysml").write_text(
            "package Cache {\n"
            "    private import Mage::*;\n"
            "    part def Cache {\n"
            "        doc /* Planned response cache. */\n"
            '        @Mage::Planned { target = "services/cache/**"; '
            'reason = "Needed for rate limits"; }\n'
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        check_res = await client.call_tool(
            "draft_check",
            {"repository": repo.id, "draft_id": open_out.draft_id, "run_tlc": False},
        )
        assert not check_res.is_error, _text_of(check_res)
        check_out = DraftCheckOutput.model_validate(check_res.structured_content)
        assert check_out.valid is True, check_out.problems
        assert check_out.problems == []
        assert "services/cache/**" in check_out.planned_scope.added_targets
        assert "Cache::Cache" in check_out.planned_scope.touched_parts

        # 2. Combining @Mage::Planned + @Mage::Realization -> planned-already-realized
        (ws / "Acme/Cache.sysml").write_text(
            "package Cache {\n"
            "    private import Mage::*;\n"
            "    part def Cache {\n"
            "        doc /* Planned cache with stray realization. */\n"
            '        @Mage::Planned { target = "services/cache/**"; reason = "Planned"; }\n'
            '        @Mage::Realization { path = "services/cache/store.py"; }\n'
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        conflict_out = DraftCheckOutput.model_validate(
            (
                await client.call_tool(
                    "draft_check",
                    {"repository": repo.id, "draft_id": open_out.draft_id, "run_tlc": False},
                )
            ).structured_content
        )
        assert conflict_out.valid is False
        assert "planned-already-realized" in {p.code for p in conflict_out.problems}

        # 3. Empty @Mage::Planned target or reason -> statement-unread
        (ws / "Acme/Cache.sysml").write_text(
            "package Cache {\n"
            "    private import Mage::*;\n"
            "    part def Cache {\n"
            "        doc /* Planned cache with empty fields. */\n"
            '        @Mage::Planned { target = ""; reason = ""; }\n'
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        empty_planned_out = DraftCheckOutput.model_validate(
            (
                await client.call_tool(
                    "draft_check",
                    {"repository": repo.id, "draft_id": open_out.draft_id, "run_tlc": False},
                )
            ).structured_content
        )
        assert empty_planned_out.valid is False
        assert "statement-unread" in {p.code for p in empty_planned_out.problems}

        # 4. Dangling @Mage::Crossing after removing the target part -> error!
        remove_out = DraftOpenOutput.model_validate(
            (
                await client.call_tool(
                    "draft_open",
                    {"repository": repo.id, "title": "Remove Billing", "base": "current"},
                )
            ).structured_content
        )
        ws_rem = Path(remove_out.workspace_path)
        (ws_rem / "Acme.sysml").write_text(
            "package Acme {\n"
            "    private import Mage::*;\n"
            "    part def Acme {\n"
            "        doc /* Root referencing removed part via crossing. */\n"
            '        @Mage::Realization { path = "app/alpha.py"; }\n'
            '        @Mage::Crossing { other = "Billing::Billing"; direction = "out"; '
            'reason = "stale crossing"; }\n'
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        (ws_rem / "Acme/Billing.sysml").unlink()
        rem_check = DraftCheckOutput.model_validate(
            (
                await client.call_tool(
                    "draft_check",
                    {"repository": repo.id, "draft_id": remove_out.draft_id, "run_tlc": False},
                )
            ).structured_content
        )
        assert rem_check.valid is False
        assert any("Billing::Billing" in p.message for p in rem_check.problems)

        # 5. Real TLC checking: valid spec passes; violated invariant fails with tlc_violated > 0
        spec_out = DraftOpenOutput.model_validate(
            (
                await client.call_tool(
                    "draft_open", {"repository": repo.id, "title": "Spec Draft", "base": "current"}
                )
            ).structured_content
        )
        ws_spec = Path(spec_out.workspace_path)
        (ws_spec / "Acme/SimpleSpec.tla").write_text(VALID_SPEC_TLA, encoding="utf-8")
        (ws_spec / "Acme/SimpleSpec.cfg").write_text(VALID_SPEC_CFG, encoding="utf-8")
        pass_tlc = DraftCheckOutput.model_validate(
            (
                await client.call_tool(
                    "draft_check",
                    {"repository": repo.id, "draft_id": spec_out.draft_id, "run_tlc": True},
                )
            ).structured_content
        )
        assert pass_tlc.valid is True, pass_tlc.problems
        assert pass_tlc.tlc_violated == 0
        assert len(pass_tlc.spec_reports) == 1
        assert pass_tlc.spec_reports[0].verdicts[0].result == "hold"

        (ws_spec / "Acme/SimpleSpec.tla").write_text(
            VIOLATED_SPEC_TLA.replace("ViolatedSpec", "SimpleSpec"), encoding="utf-8"
        )
        (ws_spec / "Acme/SimpleSpec.cfg").write_text(VIOLATED_SPEC_CFG, encoding="utf-8")
        fail_tlc = DraftCheckOutput.model_validate(
            (
                await client.call_tool(
                    "draft_check",
                    {"repository": repo.id, "draft_id": spec_out.draft_id, "run_tlc": True},
                )
            ).structured_content
        )
        assert fail_tlc.valid is False
        assert fail_tlc.tlc_violated == 1

        # Persisted receipt matches latest snapshot sha
        stored = await sqlite_store.get_draft(repo.id, DesignDraftId(spec_out.draft_id))
        assert stored is not None
        assert stored.last_check is not None
        assert stored.last_check.tree_sha256 == fail_tlc.tree_sha256 == tree_sha256(stored.tree)

        # Incomplete/timed-out TLC run produces tlc_unchecked > 0, valid=True, still approvable!
        (ws_spec / "Acme/SimpleSpec.tla").write_text(VALID_SPEC_TLA, encoding="utf-8")
        (ws_spec / "Acme/SimpleSpec.cfg").write_text(VALID_SPEC_CFG, encoding="utf-8")

        async def _timeout_check(*_args: object, **_kwargs: object) -> SpecRun:
            return SpecRun(
                config="SimpleSpec",
                outcome="incomplete",
                violated=None,
                kind=None,
                trace=(),
                coverage={},
                states=42,
                distinct=21,
                depth=4,
                seconds=1.0,
                message="deadline reached",
            )

        with monkeypatch.context() as patched:
            patched.setattr(ports.specs, "check", _timeout_check)
            timeout_out = DraftCheckOutput.model_validate(
                (
                    await client.call_tool(
                        "draft_check",
                        {"repository": repo.id, "draft_id": spec_out.draft_id, "run_tlc": True},
                    )
                ).structured_content
            )
            assert timeout_out.valid is True
            assert timeout_out.tlc_unchecked == 1
            assert timeout_out.tlc_violated == 0
            timeout_app = await client.call_tool(
                "draft_approve",
                {"repository": repo.id, "draft_id": spec_out.draft_id},
            )
            assert not timeout_app.is_error, _text_of(timeout_app)

        # Open fresh draft for SANY syntax error test
        sany_draft = DraftOpenOutput.model_validate(
            (
                await client.call_tool(
                    "draft_open", {"repository": repo.id, "title": "SANY Draft", "base": "current"}
                )
            ).structured_content
        )
        ws_sany = Path(sany_draft.workspace_path)
        (ws_sany / "Acme/SimpleSpec.tla").write_text(
            BROKEN_SPEC_TLA.replace("BrokenSpec", "SimpleSpec"), encoding="utf-8"
        )
        (ws_sany / "Acme/SimpleSpec.cfg").write_text(BROKEN_SPEC_CFG, encoding="utf-8")
        sany_fail = DraftCheckOutput.model_validate(
            (
                await client.call_tool(
                    "draft_check",
                    {"repository": repo.id, "draft_id": sany_draft.draft_id, "run_tlc": True},
                )
            ).structured_content
        )
        assert sany_fail.valid is False
        assert len(sany_fail.spec_reports) == 1
        assert sany_fail.spec_reports[0].sany_valid is False


async def test_draft_diff_approve_gates_and_reconcile_merge_and_lock_order(
    world: FakeApp, sysml: OpenSysmlTool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app_files = _minimal_app_files()
    base_docs = _minimal_base_docs()
    ports, repo, repo_root, sqlite_store, idx_store, _graph_store = await _setup_sqlite_repo(
        tmp_path,
        world,
        sysml,
        name="Widget",
        files=app_files,
        publish_docs=base_docs,
    )

    async with served_ports(lambda: ports) as url, connected(url) as client:
        # 1. Open draft and add a new planned part + TLA+ spec inside Widget/Alpha.sysml
        open_out = DraftOpenOutput.model_validate(
            (
                await client.call_tool(
                    "draft_open", {"repository": repo.id, "title": "Add Cache", "base": "current"}
                )
            ).structured_content
        )
        ws = Path(open_out.workspace_path)
        (ws / "Widget/Alpha.sysml").write_text(
            "package Alpha {\n"
            "    private import Mage::*;\n"
            "    part def Cache {\n"
            "        doc /* Planned response cache. */\n"
            '        @Mage::Planned { target = "app/cache.py"; reason = "Reduce DB load"; }\n'
            "    }\n"
            "    part def Alpha {\n"
            "        doc /* Alpha subsystem. */\n"
            '        @Mage::Realization { path = "app/alpha.py"; }\n'
            "        part cache : Cache;\n"
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        (ws / "Widget/SimpleSpec.tla").write_text(VALID_SPEC_TLA, encoding="utf-8")
        (ws / "Widget/SimpleSpec.cfg").write_text(VALID_SPEC_CFG, encoding="utf-8")

        # Cannot approve before draft_check
        unchecked = await client.call_tool(
            "draft_approve", {"repository": repo.id, "draft_id": open_out.draft_id}
        )
        assert unchecked.is_error is True

        # Check passes and populates draft_diff
        checked_res = await client.call_tool(
            "draft_check", {"repository": repo.id, "draft_id": open_out.draft_id}
        )
        assert not checked_res.is_error, _text_of(checked_res)
        checked = DraftCheckOutput.model_validate(checked_res.structured_content)
        assert checked.valid is True, checked.problems

        diff_res = await client.call_tool(
            "draft_diff", {"repository": repo.id, "draft_id": open_out.draft_id}
        )
        assert not diff_res.is_error, _text_of(diff_res)
        diff_out = DraftDiffOutput.model_validate(diff_res.structured_content)
        assert "Alpha::Cache" in diff_out.parts.added
        assert "SimpleSpec::Bounded" in diff_out.tla_properties.added
        assert any(item.qualified_name == "Alpha::Cache" for item in diff_out.planned.added)
        assert "app/cache.py" in diff_out.planned_scope.added_targets

        # Editing workspace after check invalidates approval until re-checked
        (ws / "Widget/Alpha.sysml").write_text(
            "package Alpha {\n"
            "    private import Mage::*;\n"
            "    part def Cache {\n"
            "        doc /* Modified after check. */\n"
            '        @Mage::Planned { target = "app/cache.py"; reason = "Reduce DB load"; }\n'
            "    }\n"
            "    part def Alpha {\n"
            "        doc /* Alpha subsystem. */\n"
            '        @Mage::Realization { path = "app/alpha.py"; }\n'
            "        part cache : Cache;\n"
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        stale_ws_approve = await client.call_tool(
            "draft_approve", {"repository": repo.id, "draft_id": open_out.draft_id}
        )
        assert stale_ws_approve.is_error is True

        # Re-check and approve cleanly with note
        rechecked = DraftCheckOutput.model_validate(
            (
                await client.call_tool(
                    "draft_check", {"repository": repo.id, "draft_id": open_out.draft_id}
                )
            ).structured_content
        )
        assert rechecked.valid is True, rechecked.problems
        approved_res = await client.call_tool(
            "draft_approve",
            {
                "repository": repo.id,
                "draft_id": open_out.draft_id,
                "note": "design looks sound",
            },
        )
        assert not approved_res.is_error, _text_of(approved_res)
        approved = DraftApproveOutput.model_validate(approved_res.structured_content)
        assert approved.status == "approved"
        assert approved.approved_tree_sha == rechecked.tree_sha256
        assert approved.note == "design looks sound"

        # 2. Reconcile refuses remaining @Mage::Planned unless allow_remaining_planned=True
        refuse_planned = await client.call_tool(
            "draft_reconcile",
            {
                "repository": repo.id,
                "draft_id": open_out.draft_id,
                "allow_remaining_planned": False,
            },
        )
        assert refuse_planned.is_error is True

        # 3. Active derivation run refuses reconcile
        active_run_id: RunId = "run_active_block"
        active_run = Run.new(
            active_run_id,
            repo.id,
            "derive",
            ports.clock.now(),
            trigger="manual",
            request=DeriveRequest(),
        ).start(ports.clock.now())
        await ports.runs.add(active_run)
        blocked_by_run = await client.call_tool(
            "draft_reconcile",
            {"repository": repo.id, "draft_id": open_out.draft_id, "allow_remaining_planned": True},
        )
        assert blocked_by_run.is_error is True
        await ports.runs.save(active_run.cancel(ports.clock.now()))

        # 4. Simulate concurrent newer publication on an UNTOUCHED file (Widget/Beta.sysml)
        newer_docs = _minimal_base_docs(beta_doc="Beta subsystem updated concurrently.")
        current_idx = await idx_store.get(repo.id)
        assert current_idx is not None
        await sqlite_store.begin_run(repo.id, "concurrent_run", seed=newer_docs)
        await sqlite_store.publish(
            repo.id, "concurrent_run", "views", code_version=str(current_idx.version_label)
        )

        # Verify Steps 1-3 execute outside repo_lock by wrapping ports.sysml.facts temporarily
        orig_facts = ports.sysml.facts
        lock_observed_held: list[bool] = []

        async def wrapped_facts(docs: list[SysmlDocument] | tuple[SysmlDocument, ...]) -> Any:
            # Check non-blocking acquire while facts parses: lock file MUST NOT be exclusively held!
            lp = RepoMageLayout(repo_root).lock
            if lp.exists():
                import fcntl

                with lp.open("r+") as handle:
                    try:
                        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                        lock_observed_held.append(False)
                    except BlockingIOError:
                        lock_observed_held.append(True)
            else:
                lock_observed_held.append(False)
            return await orig_facts(docs)

        monkeypatch.setattr(ports.sysml, "facts", wrapped_facts)

        reconcile_res = await client.call_tool(
            "draft_reconcile",
            {"repository": repo.id, "draft_id": open_out.draft_id, "allow_remaining_planned": True},
        )
        assert not reconcile_res.is_error, _text_of(reconcile_res)
        rec_out = DraftReconcileOutput.model_validate(reconcile_res.structured_content)
        assert rec_out.status == "reconciled"
        assert rec_out.model_version_id is not None
        assert any("Alpha::Cache" in item for item in rec_out.planned_unimplemented)
        assert lock_observed_held
        assert not any(lock_observed_held)

        # Untouched concurrent edit preserved + Views.sysml regenerated + realizations.json updated
        published = await sqlite_store.current(repo.id)
        assert published is not None
        pub_by_path = {d.path: d.text for d in published.documents}
        assert "Widget/Beta.sysml" in pub_by_path
        assert "Beta subsystem updated concurrently." in pub_by_path["Widget/Beta.sysml"]
        assert "Widget/Alpha.sysml" in pub_by_path
        assert "Widget/Views.sysml" in pub_by_path
        realizations_path = RepoMageLayout(repo_root).realizations
        realizations = json.loads(realizations_path.read_text(encoding="utf-8"))
        assert "Alpha::Cache" in realizations["parts"]
        assert "Beta::Beta" in realizations["parts"]

        # Crash-recovery idempotent retry on already-reconciled draft
        retry_res = await client.call_tool(
            "draft_reconcile",
            {"repository": repo.id, "draft_id": open_out.draft_id, "allow_remaining_planned": True},
        )
        assert not retry_res.is_error, _text_of(retry_res)
        retry_out = DraftReconcileOutput.model_validate(retry_res.structured_content)
        assert retry_out.status == "reconciled"
        assert retry_out.model_version_id == rec_out.model_version_id


async def test_draft_reconcile_conflicts_stale_index_grounding_and_abandon(
    world: FakeApp, sysml: OpenSysmlTool, tmp_path: Path
) -> None:
    app_files = _minimal_app_files()
    base_docs = _minimal_base_docs()
    ports, repo, repo_root, sqlite_store, idx_store, _graph_store = await _setup_sqlite_repo(
        tmp_path,
        world,
        sysml,
        name="Widget",
        files=app_files,
        publish_docs=base_docs,
    )

    async with served_ports(lambda: ports) as url, connected(url) as client:
        # 1. Abandon workflow
        d_abandon = DraftOpenOutput.model_validate(
            (
                await client.call_tool(
                    "draft_open", {"repository": repo.id, "title": "Discard me", "base": "current"}
                )
            ).structured_content
        )
        ab_res = await client.call_tool(
            "draft_reconcile",
            {"repository": repo.id, "draft_id": d_abandon.draft_id, "abandon": True},
        )
        assert not ab_res.is_error, _text_of(ab_res)
        ab_out = DraftReconcileOutput.model_validate(ab_res.structured_content)
        assert ab_out.status == "abandoned"

        # 2. Overlapping modification on same SysML file refuses with DraftConflict naming the path
        d_overlap = DraftOpenOutput.model_validate(
            (
                await client.call_tool(
                    "draft_open", {"repository": repo.id, "title": "Edit Alpha", "base": "current"}
                )
            ).structured_content
        )
        ws_over = Path(d_overlap.workspace_path)
        (ws_over / "Widget/Alpha.sysml").write_text(
            "package Alpha {\n"
            "    private import Mage::*;\n"
            "    part def Alpha {\n"
            "        doc /* Alpha edited in draft. */\n"
            '        @Mage::Realization { path = "app/alpha.py"; }\n'
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        chk_ov = DraftCheckOutput.model_validate(
            (
                await client.call_tool(
                    "draft_check",
                    {"repository": repo.id, "draft_id": d_overlap.draft_id, "run_tlc": False},
                )
            ).structured_content
        )
        assert chk_ov.valid is True, chk_ov.problems
        app_ov = await client.call_tool(
            "draft_approve",
            {"repository": repo.id, "draft_id": d_overlap.draft_id},
        )
        assert not app_ov.is_error, _text_of(app_ov)

        # Publish a newer version touching the SAME Widget/Alpha.sysml
        newer_docs = _minimal_base_docs(alpha_extra="        /* Concurrent edit. */\n")
        await sqlite_store.begin_run(repo.id, "overlap_run", seed=newer_docs)
        await sqlite_store.publish(
            repo.id,
            "overlap_run",
            "views",
            code_version=str((await idx_store.get(repo.id)).version_label),  # type: ignore[union-attr]
        )
        conflict_overlap = await client.call_tool(
            "draft_reconcile",
            {"repository": repo.id, "draft_id": d_overlap.draft_id},
        )
        assert conflict_overlap.is_error is True
        assert "Widget/Alpha.sysml" in _text_of(conflict_overlap)

        # 3. Post-approval workspace edit & stale live index & missing grounding refusal
        d_gate = DraftOpenOutput.model_validate(
            (
                await client.call_tool(
                    "draft_open", {"repository": repo.id, "title": "Gating", "base": "current"}
                )
            ).structured_content
        )
        ws_gate = Path(d_gate.workspace_path)
        # Missing grounding pattern ("app/does_not_exist.py") passes draft_check (tie-free)
        (ws_gate / "Widget/Alpha.sysml").write_text(
            "package Alpha {\n"
            "    private import Mage::*;\n"
            "    part def Alpha {\n"
            "        doc /* Realizes missing code. */\n"
            '        @Mage::Realization { path = "app/does_not_exist.py"; }\n'
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        chk_gate = DraftCheckOutput.model_validate(
            (
                await client.call_tool(
                    "draft_check",
                    {"repository": repo.id, "draft_id": d_gate.draft_id, "run_tlc": False},
                )
            ).structured_content
        )
        assert chk_gate.valid is True, chk_gate.problems
        app_gate = await client.call_tool(
            "draft_approve", {"repository": repo.id, "draft_id": d_gate.draft_id}
        )
        assert not app_gate.is_error, _text_of(app_gate)

        # Reconcile rejects grounding violation (pattern-matches-nothing / not-covered)
        bad_grounding = await client.call_tool(
            "draft_reconcile",
            {"repository": repo.id, "draft_id": d_gate.draft_id},
        )
        assert bad_grounding.is_error is True

        # Post-approval workspace edit rejects reconcile
        (ws_gate / "Widget/Alpha.sysml").write_text(
            "package Alpha {\n"
            "    private import Mage::*;\n"
            "    part def Alpha {\n"
            "        doc /* Edited after approval! */\n"
            '        @Mage::Realization { path = "app/alpha.py"; }\n'
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        post_edit = await client.call_tool(
            "draft_reconcile",
            {"repository": repo.id, "draft_id": d_gate.draft_id},
        )
        assert post_edit.is_error is True

        # Stale live index (working-tree code edit without re-indexing) rejects reconcile
        d_stale = DraftOpenOutput.model_validate(
            (
                await client.call_tool(
                    "draft_open", {"repository": repo.id, "title": "Stale idx", "base": "current"}
                )
            ).structured_content
        )
        chk_stale = DraftCheckOutput.model_validate(
            (
                await client.call_tool(
                    "draft_check",
                    {"repository": repo.id, "draft_id": d_stale.draft_id, "run_tlc": False},
                )
            ).structured_content
        )
        assert chk_stale.valid is True, chk_stale.problems
        app_stale = await client.call_tool(
            "draft_approve", {"repository": repo.id, "draft_id": d_stale.draft_id}
        )
        assert not app_stale.is_error, _text_of(app_stale)
        (repo_root / "app/alpha.py").write_text(
            "def alpha(x: int) -> int:\n    return x + 2\n", encoding="utf-8"
        )
        stale_rec = await client.call_tool(
            "draft_reconcile",
            {"repository": repo.id, "draft_id": d_stale.draft_id},
        )
        assert stale_rec.is_error is True


async def test_cli_draft_approve_enforces_tty_and_shares_validation(
    world: FakeApp, sysml: OpenSysmlTool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app_files = _minimal_app_files()
    base_docs = _minimal_base_docs()
    data_dir = tmp_path / "engine-data"
    engine_paths = EnginePaths.resolve("dev", None, data_dir)
    ports, repo, repo_root, sqlite_store, _, _ = await _setup_sqlite_repo(
        tmp_path,
        world,
        sysml,
        name="Widget",
        files=app_files,
        publish_docs=base_docs,
        work_root=engine_paths.work,
    )

    async with served_ports(lambda: ports) as url, connected(url) as client:
        draft_out = DraftOpenOutput.model_validate(
            (
                await client.call_tool(
                    "draft_open", {"repository": repo.id, "title": "CLI Draft", "base": "current"}
                )
            ).structured_content
        )
        # Check draft cleanly
        chk_out = DraftCheckOutput.model_validate(
            (
                await client.call_tool(
                    "draft_check",
                    {"repository": repo.id, "draft_id": draft_out.draft_id, "run_tlc": False},
                )
            ).structured_content
        )
        assert chk_out.valid is True

    runner = CliRunner()

    # Non-TTY without --yes MUST refuse and leave status 'drafting'
    monkeypatch.setattr(cli_module, "_stdin_is_tty", lambda: False)
    refused = runner.invoke(
        cli_app,
        [
            "draft",
            "approve",
            draft_out.draft_id,
            "--repository",
            str(repo_root),
            "--data-dir",
            str(data_dir),
        ],
    )
    assert refused.exit_code != 0
    assert "TTY" in refused.output
    draft_after_refuse = await sqlite_store.get_draft(repo.id, DesignDraftId(draft_out.draft_id))
    assert draft_after_refuse is not None
    assert draft_after_refuse.status == "drafting"

    # Non-TTY WITH --yes MUST STILL refuse (headless shells can never bypass TTY confirmation)
    refused_yes = runner.invoke(
        cli_app,
        [
            "draft",
            "approve",
            draft_out.draft_id,
            "--repository",
            str(repo_root),
            "--data-dir",
            str(data_dir),
            "--yes",
        ],
    )
    assert refused_yes.exit_code != 0
    assert "TTY" in refused_yes.output
    still_drafting_yes = await sqlite_store.get_draft(repo.id, DesignDraftId(draft_out.draft_id))
    assert still_drafting_yes is not None
    assert still_drafting_yes.status == "drafting"

    # TTY with --yes approves cleanly without typing `y\n`, including optional note
    monkeypatch.setattr(cli_module, "_stdin_is_tty", lambda: True)

    # Workspace edit after check MUST also be rejected by CLI (shared validation)
    ws = Path(draft_out.workspace_path)
    (ws / "Widget/UntestedEdit.sysml").write_text(
        "package UntestedEdit {\n    part def Extra {\n        doc /* Unchecked */\n    }\n}\n",
        encoding="utf-8",
    )
    stale_cli = runner.invoke(
        cli_app,
        [
            "draft",
            "approve",
            draft_out.draft_id,
            "--repository",
            str(repo_root),
            "--data-dir",
            str(data_dir),
            "--yes",
        ],
    )
    assert stale_cli.exit_code != 0
    assert "draft_check" in stale_cli.output
    (ws / "Widget/UntestedEdit.sysml").unlink()

    ok_yes = runner.invoke(
        cli_app,
        [
            "draft",
            "approve",
            draft_out.draft_id,
            "--repository",
            str(repo_root),
            "--data-dir",
            str(data_dir),
            "--note",
            "approved via flag",
            "--yes",
        ],
    )
    assert ok_yes.exit_code == 0, ok_yes.output
    approved_draft = await sqlite_store.get_draft(repo.id, DesignDraftId(draft_out.draft_id))
    assert approved_draft is not None
    assert approved_draft.status == "approved"
    assert approved_draft.approved_tree_sha == chk_out.tree_sha256
    assert approved_draft.approved_by == "cli: approved via flag"

    # TTY confirmation prompt: decline leaves second draft in 'drafting'; accept approves it
    async with served_ports(lambda: ports) as url, connected(url) as client:
        draft2 = DraftOpenOutput.model_validate(
            (
                await client.call_tool(
                    "draft_open", {"repository": repo.id, "title": "TTY Draft", "base": "current"}
                )
            ).structured_content
        )
        await client.call_tool(
            "draft_check",
            {"repository": repo.id, "draft_id": draft2.draft_id, "run_tlc": False},
        )

    monkeypatch.setattr(cli_module, "_stdin_is_tty", lambda: True)
    declined = runner.invoke(
        cli_app,
        [
            "draft",
            "approve",
            draft2.draft_id,
            "--repository",
            str(repo_root),
            "--data-dir",
            str(data_dir),
        ],
        input="n\n",
    )
    assert declined.exit_code != 0
    d2_still_draft = await sqlite_store.get_draft(repo.id, DesignDraftId(draft2.draft_id))
    assert d2_still_draft is not None
    assert d2_still_draft.status == "drafting"

    accepted = runner.invoke(
        cli_app,
        [
            "draft",
            "approve",
            draft2.draft_id,
            "--repository",
            str(repo_root),
            "--data-dir",
            str(data_dir),
        ],
        input="y\n",
    )
    assert accepted.exit_code == 0, accepted.output
    d2_approved = await sqlite_store.get_draft(repo.id, DesignDraftId(draft2.draft_id))
    assert d2_approved is not None
    assert d2_approved.status == "approved"


async def test_cli_draft_approve_rejects_snapshot_changed_after_preview(
    world: FakeApp, sysml: OpenSysmlTool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app_files = _minimal_app_files()
    base_docs = _minimal_base_docs()
    data_dir = tmp_path / "engine-data"
    engine_paths = EnginePaths.resolve("dev", None, data_dir)
    ports, repo, repo_root, sqlite_store, _, _ = await _setup_sqlite_repo(
        tmp_path,
        world,
        sysml,
        name="Widget",
        files=app_files,
        publish_docs=base_docs,
        work_root=engine_paths.work,
    )

    async with served_ports(lambda: ports) as url, connected(url) as client:
        open_out = DraftOpenOutput.model_validate(
            (
                await client.call_tool(
                    "draft_open",
                    {"repository": repo.id, "title": "Preview race", "base": "current"},
                )
            ).structured_content
        )
        chk1 = DraftCheckOutput.model_validate(
            (
                await client.call_tool(
                    "draft_check",
                    {"repository": repo.id, "draft_id": open_out.draft_id, "run_tlc": False},
                )
            ).structured_content
        )
        assert chk1.valid is True

        preview = await asyncio.to_thread(
            inspect_draft_for_cli,
            open_out.draft_id,
            repository=repo_root,
            engine_db=engine_paths.database,
            work_root=engine_paths.work,
            clock=ports.clock,
        )
        assert preview.tree_sha256 == chk1.tree_sha256

        # Mutate workspace and re-check after preview (concurrent edit before user confirms)
        ws = Path(open_out.workspace_path)
        (ws / "Widget/Beta.sysml").write_text(
            "package Beta {\n"
            "    private import Mage::*;\n"
            "    part def Beta {\n"
            "        doc /* Widened scope after CLI preview. */\n"
            '        @Mage::Realization { path = "app/beta.py"; }\n'
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        chk2 = DraftCheckOutput.model_validate(
            (
                await client.call_tool(
                    "draft_check",
                    {"repository": repo.id, "draft_id": open_out.draft_id, "run_tlc": False},
                )
            ).structured_content
        )
        assert chk2.valid is True
        assert chk2.tree_sha256 != preview.tree_sha256

    with pytest.raises(DraftConflict):
        await asyncio.to_thread(
            approve_draft_for_cli,
            open_out.draft_id,
            repository=repo_root,
            engine_db=engine_paths.database,
            work_root=engine_paths.work,
            clock=ports.clock,
            expected_tree_sha=preview.tree_sha256,
        )

    after = await sqlite_store.get_draft(repo.id, DesignDraftId(open_out.draft_id))
    assert after is not None
    assert after.status == "drafting"

    # Also verify CLI command passes preview.tree_sha256 during TTY confirmation
    monkeypatch.setattr(cli_module, "_stdin_is_tty", lambda: True)

    def _mutate_during_confirm(*_args: object, **_kwargs: object) -> bool:
        (ws / "Widget/Beta.sysml").write_text(
            "package Beta {\n"
            "    private import Mage::*;\n"
            "    part def Beta {\n"
            "        doc /* Modified mid-confirm. */\n"
            '        @Mage::Realization { path = "app/beta.py"; }\n'
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        asyncio.run(sqlite_store.save_draft_snapshot(repo.id, DesignDraftId(open_out.draft_id)))
        return True

    monkeypatch.setattr(typer, "confirm", _mutate_during_confirm)
    res_mid = await asyncio.to_thread(
        CliRunner().invoke,
        cli_app,
        [
            "draft",
            "approve",
            open_out.draft_id,
            "--repository",
            str(repo_root),
            "--data-dir",
            str(data_dir),
        ],
    )
    assert res_mid.exit_code != 0, res_mid.output
    assert "changed since preview" in res_mid.output
    after_mid = await sqlite_store.get_draft(repo.id, DesignDraftId(open_out.draft_id))
    assert after_mid is not None
    assert after_mid.status == "drafting"


async def test_draft_reconcile_rechecks_active_run_before_commit_reconcile(
    world: FakeApp, sysml: OpenSysmlTool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app_files = _minimal_app_files()
    base_docs = _minimal_base_docs()
    ports, repo, _, sqlite_store, _, _ = await _setup_sqlite_repo(
        tmp_path,
        world,
        sysml,
        name="Widget",
        files=app_files,
        publish_docs=base_docs,
    )

    async with served_ports(lambda: ports) as url, connected(url) as client:
        open_out = DraftOpenOutput.model_validate(
            (
                await client.call_tool(
                    "draft_open", {"repository": repo.id, "title": "Race run", "base": "current"}
                )
            ).structured_content
        )
        chk = DraftCheckOutput.model_validate(
            (
                await client.call_tool(
                    "draft_check",
                    {"repository": repo.id, "draft_id": open_out.draft_id, "run_tlc": False},
                )
            ).structured_content
        )
        assert chk.valid is True
        app_res = await client.call_tool(
            "draft_approve", {"repository": repo.id, "draft_id": open_out.draft_id}
        )
        assert not app_res.is_error, _text_of(app_res)

        # Inject an active run right after add_ids finishes (after Step 1, before Step 4 commit)
        orig_add_ids = ports.sysml.add_ids
        injected = False

        async def add_ids_then_start_run(*args: Any, **kwargs: Any) -> Any:
            nonlocal injected
            result = await orig_add_ids(*args, **kwargs)
            if not injected:
                injected = True
                late_run_id: RunId = "run_started_mid_reconcile"
                late_run = Run.new(
                    late_run_id,
                    repo.id,
                    "derive",
                    ports.clock.now(),
                    trigger="manual",
                    request=DeriveRequest(),
                ).start(ports.clock.now())
                await ports.runs.add(late_run)
            return result

        monkeypatch.setattr(ports.sysml, "add_ids", add_ids_then_start_run)
        rec = await client.call_tool(
            "draft_reconcile",
            {"repository": repo.id, "draft_id": open_out.draft_id},
        )
        assert rec.is_error is True
        assert "active" in _text_of(rec).lower()

    draft_after = await sqlite_store.get_draft(repo.id, DesignDraftId(open_out.draft_id))
    assert draft_after is not None
    assert draft_after.status == "approved"


async def test_draft_check_reads_exact_snapshotted_tree_on_concurrent_snapshot(
    world: FakeApp, sysml: OpenSysmlTool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app_files = _minimal_app_files()
    base_docs = _minimal_base_docs()
    ports, repo, _, sqlite_store, _, _ = await _setup_sqlite_repo(
        tmp_path,
        world,
        sysml,
        name="Widget",
        files=app_files,
        publish_docs=base_docs,
    )

    async with served_ports(lambda: ports) as url, connected(url) as client:
        open_out = DraftOpenOutput.model_validate(
            (
                await client.call_tool(
                    "draft_open",
                    {"repository": repo.id, "title": "Snapshot race", "base": "current"},
                )
            ).structured_content
        )
        draft_id = DesignDraftId(open_out.draft_id)
        orig_save = ports.drafts.save_draft_snapshot
        raced = False

        async def save_then_concurrent_mutate(
            repository_id: RepositoryId, did: DesignDraftId, documents: Any = None
        ) -> Any:
            nonlocal raced
            snap = await orig_save(repository_id, did, documents)
            if not raced and documents is None:
                raced = True
                # Concurrent snapshot writes INVALID SysML right after snapshotting `snap.tree`
                await orig_save(
                    repository_id,
                    did,
                    [SysmlDocument("Broken.sysml", "package Broken { invalid syntax !!!\n")],
                )
            return snap

        monkeypatch.setattr(ports.drafts, "save_draft_snapshot", save_then_concurrent_mutate)
        chk_res = await client.call_tool(
            "draft_check",
            {"repository": repo.id, "draft_id": open_out.draft_id, "run_tlc": False},
        )
        assert not chk_res.is_error, _text_of(chk_res)
        chk = DraftCheckOutput.model_validate(chk_res.structured_content)
        # Check MUST match exact `snap.tree` (valid=True), NOT the broken concurrent snapshot!
        assert chk.valid is True, chk.problems
        stored = await sqlite_store.get_draft(repo.id, draft_id)
        assert stored is not None
        assert stored.last_check is not None
        assert stored.last_check.tree_sha256 == chk.tree_sha256
        assert stored.last_check.valid is True


async def test_resolve_git_branch_passes_timeout_and_handles_timeout_expired(
    world: FakeApp, sysml: OpenSysmlTool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app_files = _minimal_app_files()
    base_docs = _minimal_base_docs()
    ports, repo, _, _, _, _ = await _setup_sqlite_repo(
        tmp_path,
        world,
        sysml,
        name="Widget",
        files=app_files,
        publish_docs=base_docs,
    )
    seen_timeouts: list[object] = []

    def fake_run(*_args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen_timeouts.append(kwargs.get("timeout"))
        raise subprocess.TimeoutExpired(cmd=["git"], timeout=2.0)

    async with served_ports(lambda: ports) as url, connected(url) as client:
        monkeypatch.setattr(subprocess, "run", fake_run)
        res = await client.call_tool(
            "draft_open",
            {"repository": repo.id, "title": "Git timeout", "base": "current"},
        )
        assert not res.is_error, _text_of(res)
        out = DraftOpenOutput.model_validate(res.structured_content)
        assert out.branch_name is None
    assert seen_timeouts == [2.0]


async def test_cli_approve_quotes_special_db_path_and_skips_phantom_cli_workspace(
    world: FakeApp, sysml: OpenSysmlTool, tmp_path: Path
) -> None:
    app_files = _minimal_app_files()
    base_docs = _minimal_base_docs()
    special_data = tmp_path / "data #1 with spaces"
    engine_paths = EnginePaths.resolve("prod", None, special_data)
    ports, repo, repo_root, sqlite_store, _, _ = await _setup_sqlite_repo(
        tmp_path,
        world,
        sysml,
        name="Widget",
        files=app_files,
        publish_docs=base_docs,
        work_root=engine_paths.work,
    )

    async with served_ports(lambda: ports) as url, connected(url) as client:
        open_out = DraftOpenOutput.model_validate(
            (
                await client.call_tool(
                    "draft_open", {"repository": repo.id, "title": "URI & CLI", "base": "current"}
                )
            ).structured_content
        )
        chk = DraftCheckOutput.model_validate(
            (
                await client.call_tool(
                    "draft_check",
                    {"repository": repo.id, "draft_id": open_out.draft_id, "run_tlc": False},
                )
            ).structured_content
        )
        assert chk.valid is True

    # 1. Special path with `#` and spaces in engine_db opens cleanly with ?mode=ro and resolves repo
    custom_ws = engine_paths.work / "custom-repo-id" / "drafts" / open_out.draft_id
    shutil.copytree(Path(open_out.workspace_path), custom_ws)
    (custom_ws / "Widget/DirtyCustom.sysml").write_text("package Dirty {}\n", encoding="utf-8")
    special_data.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(engine_paths.database)) as conn:
        conn.execute("CREATE TABLE repositories (id TEXT PRIMARY KEY, path TEXT NOT NULL)")
        conn.execute(
            "INSERT INTO repositories(id, path) VALUES (?, ?)",
            ("custom-repo-id", str(repo_root)),
        )
        conn.commit()
    with pytest.raises(DraftConflict, match="draft_check"):
        await asyncio.to_thread(
            inspect_draft_for_cli,
            open_out.draft_id,
            repository=repo_root,
            engine_db=engine_paths.database,
            work_root=engine_paths.work,
            clock=FakeClock(datetime.now(UTC)),
        )
    assert not (tmp_path / "data ").exists()

    # 2. Without matching engine_db row AND without an existing draft workspace dir,
    #    inspect/approve succeed without creating a phantom `work/cli/` directory!
    engine_paths.database.unlink()
    shutil.rmtree(engine_paths.work)
    preview = await asyncio.to_thread(
        inspect_draft_for_cli,
        open_out.draft_id,
        repository=repo_root,
        engine_db=engine_paths.database,
        work_root=engine_paths.work,
        clock=FakeClock(datetime.now(UTC)),
    )
    assert preview.tree_sha256 == chk.tree_sha256
    assert not (engine_paths.work / "cli").exists()

    approved, _ = await asyncio.to_thread(
        approve_draft_for_cli,
        open_out.draft_id,
        repository=repo_root,
        engine_db=engine_paths.database,
        work_root=engine_paths.work,
        clock=FakeClock(datetime.now(UTC)),
        note="no phantom",
    )
    assert approved.status == "approved"
    assert not (engine_paths.work / "cli").exists()
    stored = await sqlite_store.get_draft(repo.id, DesignDraftId(open_out.draft_id))
    assert stored is not None
    assert stored.status == "approved"
