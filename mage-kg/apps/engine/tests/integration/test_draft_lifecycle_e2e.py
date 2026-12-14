"""End-to-end integration tests for the model-first draft lifecycle across MCP, CLI, and hooks.

Drives real `SqliteModelStore`, `OpenSysmlTool`, `LocatedSpecChecker` (SANY/TLC),
`mage_infra.mcp.draft_tools` over streamable HTTP MCP, `mageIndexing` (`build_index`),
`mage hook` CLI/runner (`claude` and `agy`), and `mage draft approve` CLI.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
from collections.abc import AsyncGenerator, Callable, Generator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast

import httpx2
import mcp_types as types
import pytest
from mage_core.drafts import DesignDraftId
from mage_core.index.model import Index, IndexCounts, IndexDiagnostics, VersionLabel
from mage_core.modelstore import ModelVersionId
from mage_core.repositories import Repository, RepositoryId
from mage_core.sysml import SysmlDocument
from mage_core.testing.app import FakeApp, fake_app
from mage_core.usecases import AppPorts
from mage_engine import cli as cli_module
from mage_engine.cli import app as cli_app
from mage_engine.runtime.paths import EnginePaths
from mage_indexing.graphify_adapter import GRAPH_FILE, REPORT_FILE, build_index
from mage_infra.fs.layout import RepoMageLayout, ensure_mage_gitignore
from mage_infra.fs.reading import FsFileReader
from mage_infra.index.graph_store import JsonGraphStore
from mage_infra.index.store import FsIndexStore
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
from mage_infra.testing.fixture_repos import Commit, Entry, FixtureRepoSpec, build_fixture_repo
from mage_modeling.library import MAGE_FILE, MAGE_SYSML
from mage_modeling.realizations import build_realizations
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from typer.testing import CliRunner

MODEL_TOKEN = "model-e2e-token"
REPOSITORY_ROOT = Path(__file__).resolve().parents[4]

pytestmark = [
    pytest.mark.integration,
    pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning"),
]

_LEDGER_SPEC_TLA = """---- MODULE LedgerSpec ----
EXTENDS Naturals
VARIABLE entries
Init == entries = 0
Next == entries' = IF entries < 3 THEN entries + 1 ELSE entries
Bounded == entries <= 3
====
"""

_LEDGER_SPEC_CFG = """INIT Init
NEXT Next
INVARIANT Bounded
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


def _clean_env(**overrides: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("MAGE_")}
    env.update(overrides)
    return env


def _run_hook_cli(
    event: str,
    host: str,
    payload: dict[str, object],
    *,
    env: dict[str, str],
    cwd: Path,
) -> dict[str, Any]:
    done = subprocess.run(
        [sys.executable, "-m", "mage_engine.cli", "hook", event, "--host", host],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        cwd=cwd,
        check=False,
    )
    assert done.returncode == 0, (
        f"mage hook {event} --host {host} exited {done.returncode}: "
        f"stdout={done.stdout!r} stderr={done.stderr!r}"
    )
    assert done.stdout.strip(), (
        f"mage hook {event} --host {host} produced empty stdout (stderr={done.stderr!r})"
    )
    parsed: object = json.loads(done.stdout)
    assert isinstance(parsed, dict)
    return cast("dict[str, Any]", parsed)


def _text_of(result: types.CallToolResult) -> str:
    (content,) = result.content
    assert isinstance(content, types.TextContent)
    return content.text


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
async def _served_ports(ports_factory: Callable[[], AppPorts]) -> AsyncGenerator[str]:
    callers = {MODEL_TOKEN: Caller("model", None)}
    server_app = mcp_app(model_tools(ports_factory, limit=ANSWER_LIMIT), callers.get)
    async with listening(server_app) as url:
        yield url


@asynccontextmanager
async def _connected(url: str) -> AsyncGenerator[Client]:
    headers = {"Authorization": f"Bearer {MODEL_TOKEN}"}
    async with (
        httpx2.AsyncClient(headers=headers, timeout=httpx2.Timeout(60.0)) as http,
        Client(streamable_http_client(url, http_client=http)) as client,
    ):
        yield client


@contextmanager
def _stub_conformance_engine(
    data_dir: Path,
    repo_root: Path,
    *,
    repo_id: str,
    conformance_payload: dict[str, Any],
    token: str = "e2e-engine-token",
) -> Generator[None]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def _check_auth(self) -> bool:
            if self.headers.get("Authorization") != f"Bearer {token}":
                self.send_response(401)
                self.end_headers()
                return False
            return True

        def do_GET(self) -> None:
            if not self._check_auth():
                return
            if self.path == "/api/repositories":
                body = json.dumps(
                    [{"id": repo_id, "name": repo_root.name, "path": str(repo_root)}]
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self) -> None:
            if not self._check_auth():
                return
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length > 0:
                self.rfile.read(length)
            if self.path == f"/api/repositories/{repo_id}/conformance":
                body = json.dumps(conformance_payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

    data_dir.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    engine_file = data_dir / "engine.json"
    engine_file.write_text(
        json.dumps(
            {
                "url": f"http://127.0.0.1:{port}",
                "port": port,
                "pid": os.getpid(),
                "token": token,
                "version": "0.1.0",
                "started_at": "2026-12-07T00:00:00Z",
                "repo_root": None,
                "profile": "prod",
            }
        ),
        encoding="utf-8",
    )
    try:
        yield
    finally:
        engine_file.unlink(missing_ok=True)
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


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


async def _setup_real_repo_ports(
    tmp_path: Path,
    world: FakeApp,
    sysml: OpenSysmlTool,
    *,
    name: str,
    entries: tuple[Entry, ...],
    publish_docs: list[SysmlDocument] | None = None,
    do_index: bool = True,
) -> tuple[
    AppPorts,
    Repository,
    Path,
    Path,
    SqliteModelStore,
    FsIndexStore,
    JsonGraphStore,
]:
    repo_root = tmp_path / name
    build_fixture_repo(
        repo_root,
        FixtureRepoSpec(
            kind="history",
            checkout=True,
            commits=(Commit(f"Initial {name}", entries),),
        ),
    )

    data_dir = tmp_path / "mage-data"
    data_dir.mkdir(parents=True, exist_ok=True)
    engine_paths = EnginePaths.resolve("prod", None, data_dir)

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

    idx_store = FsIndexStore(_repo_dir)
    graph_store = JsonGraphStore()
    runfiles = FsRunFiles(engine_paths.work, idx_store, repo_dir=_repo_dir)
    sqlite_store = SqliteModelStore(
        repo_dir=_repo_dir,
        work_dir=lambda repository_id: engine_paths.work / repository_id,
        clock=world.ports.clock,
    )

    code_version = "unindexed"
    if do_index:
        code_version = await _index_repo(repo_root, repo.id, idx_store, graph_store)

    if publish_docs is not None:
        run_id = "seed_run"
        await sqlite_store.begin_run(repo.id, run_id, seed=publish_docs)
        docs_for_facts = (
            publish_docs
            if any(doc.path == MAGE_FILE for doc in publish_docs)
            else [SysmlDocument(MAGE_FILE, MAGE_SYSML), *publish_docs]
        )
        facts = await sysml.facts(docs_for_facts)
        realizations = build_realizations(facts, ())
        await sqlite_store.publish(
            repo.id,
            run_id,
            "views",
            code_version=code_version,
            realizations=realizations,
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
    return ports, repo, repo_root, data_dir, sqlite_store, idx_store, graph_store


async def test_greenfield_add_draft_lifecycle_end_to_end(
    world: FakeApp,
    sysml: OpenSysmlTool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (
        ports,
        repo,
        repo_root,
        data_dir,
        sqlite_store,
        idx_store,
        graph_store,
    ) = await _setup_real_repo_ports(
        tmp_path,
        world,
        sysml,
        name="Ledger",
        entries=(
            Entry("README.md", b"# Ledger\n"),
            Entry("docs/spec.md", b"Every invoice is recorded in the ledger.\n"),
        ),
        publish_docs=None,
        do_index=False,
    )
    layout = RepoMageLayout(repo_root)
    assert not layout.meta.exists()
    assert not layout.model.exists()

    sid = "claude-greenfield-e2e"
    guided_env = _clean_env(MAGE_DATA_DIR=str(data_dir), MAGE_HOOK_PROFILE="guided")
    strict_env = _clean_env(MAGE_DATA_DIR=str(data_dir), MAGE_HOOK_PROFILE="strict")
    agy_env = _clean_env(MAGE_DATA_DIR=str(data_dir), MAGE_HOOK_PROFILE="guided")

    async with _served_ports(lambda: ports) as url, _connected(url) as client:
        # 1. draft_open(base="greenfield") creates history.sqlite3 without meta.json/model/
        open_res = await client.call_tool(
            "draft_open",
            {"repository": repo.id, "title": "Add Billing ledger", "base": "greenfield"},
        )
        assert not open_res.is_error, _text_of(open_res)
        open_out = DraftOpenOutput.model_validate(open_res.structured_content)
        assert open_out.base_version_id is None
        assert open_out.status == "drafting"
        ws = Path(open_out.workspace_path)
        assert await asyncio.to_thread(ws.is_dir)
        assert not await asyncio.to_thread(layout.meta.exists)
        assert not await asyncio.to_thread(layout.model.exists)

        # Hook session-start sees greenfield active draft from history.sqlite3 (no meta.json)
        start_out = _run_hook_cli(
            "session-start",
            "claude",
            {"session_id": sid, "cwd": str(repo_root), "source": "startup"},
            env=guided_env,
            cwd=repo_root,
        )
        assert open_out.draft_id in start_out["hookSpecificOutput"]["additionalContext"]
        assert "drafting" in start_out["hookSpecificOutput"]["additionalContext"]

        # 2. Write new part + requirement + @Mage::Planned + TLA+ spec in draft workspace
        (ws / "Ledger").mkdir(parents=True, exist_ok=True)
        (ws / "Ledger.sysml").write_text(
            "package Ledger {\n"
            "    private import Mage::*;\n"
            "    private import Billing::Billing;\n"
            "    part def Ledger {\n"
            "        doc /* Root ledger system. */\n"
            "        part billing : Billing;\n"
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        (ws / "Ledger/Billing.sysml").write_text(
            "package Billing {\n"
            "    private import Mage::*;\n"
            "    part def Billing {\n"
            "        doc /* Ledger billing subsystem. */\n"
            '        @Mage::Planned { target = "services/billing.py"; '
            'reason = "Record every invoice"; }\n'
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        (ws / "Ledger/Requirements.sysml").write_text(
            "package LedgerRequirements {\n"
            "    private import Mage::*;\n"
            "    private import Ledger::Ledger;\n"
            '    @Mage::NoRequirements { path = "README.md"; reason = "Project title only"; }\n'
            "    requirement def InvoiceRecordedDef {\n"
            "        doc /* Every invoice is recorded in the ledger. */\n"
            '        @Mage::Planned { target = "services/billing.py"; '
            'reason = "Enforce recording"; }\n'
            '        @Mage::Source { path = "docs/spec.md"; '
            'quote = "Every invoice is recorded in the ledger."; }\n'
            "    }\n"
            "    requirement invoiceRecorded : InvoiceRecordedDef;\n"
            "    satisfy invoiceRecorded by Ledger::billing;\n"
            "}\n",
            encoding="utf-8",
        )
        (ws / "Ledger/LedgerSpec.tla").write_text(_LEDGER_SPEC_TLA, encoding="utf-8")
        (ws / "Ledger/LedgerSpec.cfg").write_text(_LEDGER_SPEC_CFG, encoding="utf-8")

        # 3. draft_check passes with zero code grounding + real SANY/TLC pass
        chk_res = await client.call_tool(
            "draft_check",
            {"repository": repo.id, "draft_id": open_out.draft_id, "run_tlc": True},
        )
        assert not chk_res.is_error, _text_of(chk_res)
        chk_out = DraftCheckOutput.model_validate(chk_res.structured_content)
        assert chk_out.valid is True, chk_out.problems
        assert chk_out.problems == []
        assert chk_out.tlc_violated == 0
        assert len(chk_out.spec_reports) == 1
        assert chk_out.spec_reports[0].sany_valid is True
        assert chk_out.spec_reports[0].verdicts[0].result == "hold"
        assert "services/billing.py" in chk_out.planned_scope.added_targets

        # 4. draft_diff returns added_targets, added parts/requirements/tla/planned
        diff_res = await client.call_tool(
            "draft_diff", {"repository": repo.id, "draft_id": open_out.draft_id}
        )
        assert not diff_res.is_error, _text_of(diff_res)
        diff_out = DraftDiffOutput.model_validate(diff_res.structured_content)
        assert "services/billing.py" in diff_out.planned_scope.added_targets
        assert "Billing::Billing" in diff_out.parts.added
        assert "LedgerRequirements::InvoiceRecordedDef" in diff_out.requirements.added
        assert "LedgerSpec::Bounded" in diff_out.tla_properties.added
        assert any(item.qualified_name == "Billing::Billing" for item in diff_out.planned.added)

        # Bind active draft in session receipt via post-tool draft_diff
        _run_hook_cli(
            "post-tool",
            "claude",
            {
                "session_id": sid,
                "cwd": str(repo_root),
                "tool_name": "mcp__mage__draft_diff",
                "tool_input": {"repository": repo.id, "draft_id": open_out.draft_id},
                "tool_response": {"structuredContent": diff_out.model_dump()},
            },
            env=guided_env,
            cwd=repo_root,
        )

        # 5. Hooks in `drafting` state: hard-deny new & existing code edits in guided & strict
        for env in (guided_env, strict_env):
            new_code_deny = _run_hook_cli(
                "pre-edit",
                "claude",
                {
                    "session_id": sid,
                    "cwd": str(repo_root),
                    "tool_name": "Write",
                    "tool_input": {"file_path": "services/billing.py"},
                },
                env=env,
                cwd=repo_root,
            )
            assert new_code_deny["hookSpecificOutput"]["permissionDecision"] == "deny"

            other_code_deny = _run_hook_cli(
                "pre-edit",
                "claude",
                {
                    "session_id": sid,
                    "cwd": str(repo_root),
                    "tool_name": "Edit",
                    "tool_input": {"file_path": "services/existing.py"},
                },
                env=env,
                cwd=repo_root,
            )
            assert other_code_deny["hookSpecificOutput"]["permissionDecision"] == "deny"

        # Editing inside draft workspace is allowed while drafting
        ws_edit_ok = _run_hook_cli(
            "pre-edit",
            "claude",
            {
                "session_id": sid,
                "cwd": str(repo_root),
                "tool_name": "Edit",
                "tool_input": {"file_path": str(ws / "Ledger/Billing.sysml")},
            },
            env=strict_env,
            cwd=repo_root,
        )
        assert ws_edit_ok == {}

        # 6. PreToolUse on mcp__mage__draft_approve returns ask (claude) / force_ask (agy)
        claude_ask = _run_hook_cli(
            "pre-edit",
            "claude",
            {
                "session_id": sid,
                "cwd": str(repo_root),
                "tool_name": "mcp__mage__draft_approve",
                "tool_input": {"repository": repo.id, "draft_id": open_out.draft_id},
            },
            env=guided_env,
            cwd=repo_root,
        )
        assert claude_ask["hookSpecificOutput"]["permissionDecision"] == "ask"
        assert open_out.draft_id in claude_ask["hookSpecificOutput"]["permissionDecisionReason"]

        agy_ask = _run_hook_cli(
            "pre-edit",
            "agy",
            {
                "conversationId": "agy-greenfield-1",
                "cwd": str(repo_root),
                "toolCall": {
                    "id": "call-approve",
                    "name": "mcp__plugin_mage_mage__draft_approve",
                    "args": {"repository": repo.id, "draft_id": open_out.draft_id},
                },
            },
            env=agy_env,
            cwd=repo_root,
        )
        assert agy_ask["decision"] == "force_ask"
        assert open_out.draft_id in agy_ask["reason"]

        # 7. Approve via real TTY CLI `mage draft approve`
        monkeypatch.setattr(cli_module, "_stdin_is_tty", lambda: True)
        cli_approve = CliRunner().invoke(
            cli_app,
            [
                "draft",
                "approve",
                open_out.draft_id,
                "--repository",
                str(repo_root),
                "--data-dir",
                str(data_dir),
                "--note",
                "greenfield tty approved",
            ],
            input="y\n",
        )
        assert cli_approve.exit_code == 0, cli_approve.output
        approved_draft = await sqlite_store.get_draft(repo.id, DesignDraftId(open_out.draft_id))
        assert approved_draft is not None
        assert approved_draft.status == "approved"

        # 8. Hooks in `approved` state: in-scope creation allowed; out-of-scope warn/deny
        in_scope_create = _run_hook_cli(
            "pre-edit",
            "claude",
            {
                "session_id": sid,
                "cwd": str(repo_root),
                "tool_name": "Write",
                "tool_input": {"file_path": "services/billing.py"},
            },
            env=strict_env,
            cwd=repo_root,
        )
        assert in_scope_create == {}

        out_scope_guided = _run_hook_cli(
            "pre-edit",
            "claude",
            {
                "session_id": sid,
                "cwd": str(repo_root),
                "tool_name": "Write",
                "tool_input": {"file_path": "services/unrelated.py"},
            },
            env=guided_env,
            cwd=repo_root,
        )
        assert "permissionDecision" not in out_scope_guided["hookSpecificOutput"]
        out_scope_ctx = out_scope_guided["hookSpecificOutput"]["additionalContext"]
        assert "outside approved draft" in out_scope_ctx

        out_scope_strict = _run_hook_cli(
            "pre-edit",
            "claude",
            {
                "session_id": sid,
                "cwd": str(repo_root),
                "tool_name": "Write",
                "tool_input": {"file_path": "services/unrelated.py"},
            },
            env=strict_env,
            cwd=repo_root,
        )
        assert out_scope_strict["hookSpecificOutput"]["permissionDecision"] == "deny"

        # Record edit to services/billing.py and verify Stop blocks once in strict until reconciled
        _run_hook_cli(
            "post-tool",
            "claude",
            {
                "session_id": sid,
                "cwd": str(repo_root),
                "tool_name": "Write",
                "tool_input": {"file_path": "services/billing.py"},
            },
            env=strict_env,
            cwd=repo_root,
        )
        stop_first = _run_hook_cli(
            "stop",
            "claude",
            {"session_id": sid, "cwd": str(repo_root), "stop_hook_active": False},
            env=strict_env,
            cwd=repo_root,
        )
        assert stop_first["decision"] == "block"
        assert "closure check blocked stop" in stop_first["reason"]
        assert "services/billing.py (present/edited)" in stop_first["reason"]
        assert "draft_reconcile" in stop_first["reason"]

        stop_second = _run_hook_cli(
            "stop",
            "claude",
            {"session_id": sid, "cwd": str(repo_root), "stop_hook_active": False},
            env=strict_env,
            cwd=repo_root,
        )
        assert stop_second == {}

        # 9. Write realizing code, replace @Mage::Planned -> @Mage::Realization, re-check/approve
        (repo_root / "services").mkdir(parents=True, exist_ok=True)
        (repo_root / "services/billing.py").write_text(
            'def record_invoice(order_id: str) -> str:\n    return f"inv:{order_id}"\n',
            encoding="utf-8",
        )

        # Editing approved draft workspace warns about approved_tree_sha invalidation
        ws_approved_warn = _run_hook_cli(
            "pre-edit",
            "claude",
            {
                "session_id": sid,
                "cwd": str(repo_root),
                "tool_name": "Edit",
                "tool_input": {"file_path": str(ws / "Ledger/Billing.sysml")},
            },
            env=strict_env,
            cwd=repo_root,
        )
        assert "approved_tree_sha" in ws_approved_warn["hookSpecificOutput"]["additionalContext"]

        (ws / "Ledger/Billing.sysml").write_text(
            "package Billing {\n"
            "    private import Mage::*;\n"
            "    part def Billing {\n"
            "        doc /* Ledger billing subsystem. */\n"
            '        @Mage::Realization { path = "services/billing.py"; }\n'
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        (ws / "Ledger/Requirements.sysml").write_text(
            "package LedgerRequirements {\n"
            "    private import Mage::*;\n"
            "    private import Ledger::Ledger;\n"
            '    @Mage::NoRequirements { path = "README.md"; reason = "Project title only"; }\n'
            "    requirement def InvoiceRecordedDef {\n"
            "        doc /* Every invoice is recorded in the ledger. */\n"
            '        @Mage::Source { path = "docs/spec.md"; '
            'quote = "Every invoice is recorded in the ledger."; }\n'
            "    }\n"
            "    requirement invoiceRecorded : InvoiceRecordedDef;\n"
            "    satisfy invoiceRecorded by Ledger::billing;\n"
            "}\n",
            encoding="utf-8",
        )

        recheck = DraftCheckOutput.model_validate(
            (
                await client.call_tool(
                    "draft_check",
                    {"repository": repo.id, "draft_id": open_out.draft_id, "run_tlc": False},
                )
            ).structured_content
        )
        assert recheck.valid is True, recheck.problems
        reapprove = await client.call_tool(
            "draft_approve",
            {
                "repository": repo.id,
                "draft_id": open_out.draft_id,
                "note": "realized @Mage::Planned items",
            },
        )
        assert not reapprove.is_error, _text_of(reapprove)

        # 10. Run graphify live index and draft_reconcile -> publishes v1 cleanly
        code_ver = await _index_repo(repo_root, repo.id, idx_store, graph_store)
        rec_res = await client.call_tool(
            "draft_reconcile",
            {"repository": repo.id, "draft_id": open_out.draft_id},
        )
        assert not rec_res.is_error, _text_of(rec_res)
        rec_out = DraftReconcileOutput.model_validate(rec_res.structured_content)
        assert rec_out.status == "reconciled"
        assert rec_out.model_version_id is not None
        assert rec_out.code_version == code_ver

        # Verify .mage/model/, meta.json, realizations.json, and history.sqlite3
        assert layout.meta.is_file()
        meta_json = json.loads(layout.meta.read_text(encoding="utf-8"))
        assert meta_json["id"] == rec_out.model_version_id
        assert meta_json["code_version"] == code_ver
        assert (layout.model / "Ledger.sysml").is_file()
        assert (layout.model / "Ledger/Billing.sysml").is_file()
        assert (layout.model / "Ledger/Requirements.sysml").is_file()
        assert (layout.model / "Ledger/Views.sysml").is_file()
        assert layout.realizations.is_file()
        realizations_json = json.loads(layout.realizations.read_text(encoding="utf-8"))
        assert realizations_json["version_id"] == rec_out.model_version_id
        assert "Billing::Billing" in realizations_json["parts"]
        assert realizations_json["parts"]["Billing::Billing"]["patterns"] == ["services/billing.py"]

        stored_final = await sqlite_store.get_draft(repo.id, DesignDraftId(open_out.draft_id))
        assert stored_final is not None
        assert stored_final.status == "reconciled"
        assert rec_out.model_version_id is not None
        pub_final = await sqlite_store.published(repo.id, ModelVersionId(rec_out.model_version_id))
        assert pub_final is not None
        assert pub_final.version.pass_name == "reconcile"

        # post-tool on draft_reconcile clears active_draft_id from session receipt
        _run_hook_cli(
            "post-tool",
            "claude",
            {
                "session_id": sid,
                "cwd": str(repo_root),
                "tool_name": "mcp__mage__draft_reconcile",
                "tool_input": {"repository": repo.id, "draft_id": open_out.draft_id},
                "tool_response": {"structuredContent": rec_out.model_dump()},
            },
            env=strict_env,
            cwd=repo_root,
        )
        after_reconcile_edit = _run_hook_cli(
            "pre-edit",
            "claude",
            {
                "session_id": sid,
                "cwd": str(repo_root),
                "tool_name": "Edit",
                "tool_input": {"file_path": "services/unrelated.py"},
            },
            env=strict_env,
            cwd=repo_root,
        )
        assert after_reconcile_edit == {}


async def test_brownfield_adjust_and_remove_draft_lifecycle_end_to_end(
    world: FakeApp,
    sysml: OpenSysmlTool,
    tmp_path: Path,
) -> None:
    initial_entries = (
        Entry(
            "app/alpha.py",
            b'def alpha(x: int) -> int:\n    """Return incremented integer."""\n    return x + 1\n',
        ),
        Entry(
            "app/beta.py",
            b'def beta(x: int) -> int:\n    """Return doubled integer."""\n    return x * 2\n',
        ),
        Entry(
            "app/gamma.py",
            b'def gamma(x: int) -> int:\n    """Return identity integer."""\n    return x\n',
        ),
        Entry(
            "tests/test_app.py",
            (
                b"from app.alpha import alpha\n"
                b"from app.beta import beta\n"
                b"from app.gamma import gamma\n\n"
                b"def test_app() -> None:\n"
                b"    assert alpha(1) == 2\n"
                b"    assert beta(2) == 4\n"
                b"    assert gamma(3) == 3\n"
            ),
        ),
    )

    def _widget_docs(gamma_doc: str = "Gamma subsystem.") -> list[SysmlDocument]:
        return [
            SysmlDocument(MAGE_FILE, MAGE_SYSML),
            SysmlDocument(
                "Widget.sysml",
                "package Widget {\n"
                "    private import Mage::*;\n"
                "    private import Alpha::Alpha;\n"
                "    private import Beta::Beta;\n"
                "    private import Gamma::Gamma;\n"
                "    part def Widget {\n"
                "        doc /* Widget application root. */\n"
                "        part alpha : Alpha;\n"
                "        part beta : Beta;\n"
                "        part gamma : Gamma;\n"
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
                "    }\n"
                "}\n",
            ),
            SysmlDocument(
                "Widget/Beta.sysml",
                "package Beta {\n"
                "    private import Mage::*;\n"
                "    part def Beta {\n"
                "        doc /* Legacy beta subsystem. */\n"
                '        @Mage::Realization { path = "app/beta.py"; }\n'
                "    }\n"
                "}\n",
            ),
            SysmlDocument(
                "Widget/Gamma.sysml",
                "package Gamma {\n"
                "    private import Mage::*;\n"
                "    part def Gamma {\n"
                f"        doc /* {gamma_doc} */\n"
                '        @Mage::Realization { path = "app/gamma.py"; }\n'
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
                "    }\n"
                "}\n",
            ),
        ]

    (
        ports,
        repo,
        repo_root,
        data_dir,
        sqlite_store,
        idx_store,
        graph_store,
    ) = await _setup_real_repo_ports(
        tmp_path,
        world,
        sysml,
        name="Widget",
        entries=initial_entries,
        publish_docs=_widget_docs(),
        do_index=True,
    )
    layout = RepoMageLayout(repo_root)
    initial_pub = await sqlite_store.current(repo.id)
    assert initial_pub is not None
    v1_id = initial_pub.version.id

    guided_env = _clean_env(MAGE_DATA_DIR=str(data_dir), MAGE_HOOK_PROFILE="guided")
    cid = "agy-brownfield-e2e"

    async with _served_ports(lambda: ports) as url, _connected(url) as client:
        # 1. draft_open(base="current")
        open_out = DraftOpenOutput.model_validate(
            (
                await client.call_tool(
                    "draft_open",
                    {
                        "repository": repo.id,
                        "title": "Adjust Alpha, remove Beta, plan Cache",
                        "base": "current",
                    },
                )
            ).structured_content
        )
        assert open_out.base_version_id == v1_id
        assert open_out.status == "drafting"
        ws = Path(open_out.workspace_path)

        # 2. Adjust Alpha + add planned Cache + remove Beta
        (ws / "Widget.sysml").write_text(
            "package Widget {\n"
            "    private import Mage::*;\n"
            "    private import Alpha::Alpha;\n"
            "    private import Cache::Cache;\n"
            "    private import Gamma::Gamma;\n"
            "    part def Widget {\n"
            "        doc /* Widget application root. */\n"
            "        part alpha : Alpha;\n"
            "        part cache : Cache;\n"
            "        part gamma : Gamma;\n"
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        (ws / "Widget/Alpha.sysml").write_text(
            "package Alpha {\n"
            "    private import Mage::*;\n"
            "    part def Alpha {\n"
            "        doc /* Alpha subsystem with offset adjustment. */\n"
            '        @Mage::Realization { path = "app/alpha.py"; }\n'
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        (ws / "Widget/Cache.sysml").write_text(
            "package Cache {\n"
            "    private import Mage::*;\n"
            "    part def Cache {\n"
            "        doc /* Deferred Phase-2 cache subsystem. */\n"
            '        @Mage::Planned { target = "app/cache.py"; reason = "Phase 2 rollout"; }\n'
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        (ws / "Widget/WidgetVerification.sysml").write_text(
            "package WidgetVerification {\n"
            "    private import Mage::*;\n"
            "    private import VerificationCases::*;\n"
            "    private import Widget::Widget;\n"
            "    verification def AppTest {\n"
            "        doc /* Verifies adjusted widget behavior without legacy beta. */\n"
            "        subject s : Widget;\n"
            '        @Mage::Realization { path = "tests/test_app.py"; }\n'
            '        @Mage::Source { path = "tests/test_app.py"; '
            'quote = "assert alpha(1) == 3"; }\n'
            '        @Mage::Source { path = "tests/test_app.py"; '
            'quote = "assert gamma(3) == 3"; }\n'
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        (ws / "Widget/Beta.sysml").unlink()

        # 3. draft_check passes cleanly before code/test edits
        chk_out = DraftCheckOutput.model_validate(
            (
                await client.call_tool(
                    "draft_check",
                    {"repository": repo.id, "draft_id": open_out.draft_id, "run_tlc": False},
                )
            ).structured_content
        )
        assert chk_out.valid is True, chk_out.problems
        assert "app/cache.py" in chk_out.planned_scope.added_targets
        assert "app/alpha.py" in chk_out.planned_scope.modified_targets
        assert "app/beta.py" in chk_out.planned_scope.removed_targets

        # 4. draft_diff reports modified_targets, removed_targets, added_targets
        diff_out = DraftDiffOutput.model_validate(
            (
                await client.call_tool(
                    "draft_diff", {"repository": repo.id, "draft_id": open_out.draft_id}
                )
            ).structured_content
        )
        assert "Alpha::Alpha" in diff_out.parts.modified
        assert "Beta::Beta" in diff_out.parts.removed
        assert "Cache::Cache" in diff_out.parts.added
        assert "app/alpha.py" in diff_out.planned_scope.modified_targets
        assert "app/beta.py" in diff_out.planned_scope.removed_targets
        assert "app/cache.py" in diff_out.planned_scope.added_targets

        # Bind active draft for agy session via post-tool
        _run_hook_cli(
            "post-tool",
            "agy",
            {
                "conversationId": cid,
                "cwd": str(repo_root),
                "toolCall": {
                    "id": "m-diff",
                    "name": "mcp__plugin_mage_mage__draft_diff",
                    "args": {"repository": repo.id, "draft_id": open_out.draft_id},
                },
                "toolResponse": {"structuredContent": diff_out.model_dump()},
            },
            env=guided_env,
            cwd=repo_root,
        )

        # 5. Approve via MCP after agy force_ask hook check
        agy_ask = _run_hook_cli(
            "pre-edit",
            "agy",
            {
                "conversationId": cid,
                "cwd": str(repo_root),
                "toolCall": {
                    "id": "m-approve",
                    "name": "mcp__plugin_mage_mage__draft_approve",
                    "args": {"repository": repo.id, "draft_id": open_out.draft_id},
                },
            },
            env=guided_env,
            cwd=repo_root,
        )
        assert agy_ask["decision"] == "force_ask"
        assert "Alpha::Alpha" in agy_ask["reason"] or open_out.draft_id in agy_ask["reason"]

        app_res = await client.call_tool(
            "draft_approve",
            {
                "repository": repo.id,
                "draft_id": open_out.draft_id,
                "note": "approved adjust + remove",
            },
        )
        assert not app_res.is_error, _text_of(app_res)
        app_out = DraftApproveOutput.model_validate(app_res.structured_content)
        assert app_out.status == "approved"

        # 6. Update code/tests within approved scope + verify hooks & stop closure
        assert (
            _run_hook_cli(
                "pre-edit",
                "agy",
                {
                    "conversationId": cid,
                    "cwd": str(repo_root),
                    "toolCall": {
                        "id": "e-alpha",
                        "name": "edit_file",
                        "args": {"Path": "app/alpha.py"},
                    },
                },
                env=guided_env,
                cwd=repo_root,
            )
            == {}
        )
        _run_hook_cli(
            "post-tool",
            "agy",
            {
                "conversationId": cid,
                "cwd": str(repo_root),
                "toolCall": {
                    "id": "e-alpha-post",
                    "name": "edit_file",
                    "args": {"Path": "app/alpha.py"},
                },
            },
            env=guided_env,
            cwd=repo_root,
        )

        (repo_root / "app/alpha.py").write_text(
            'def alpha(x: int) -> int:\n    """Return shifted integer."""\n    return x + 2\n',
            encoding="utf-8",
        )
        (repo_root / "app/beta.py").unlink()
        (repo_root / "tests/test_app.py").write_text(
            "from app.alpha import alpha\n"
            "from app.gamma import gamma\n\n"
            "def test_app() -> None:\n"
            "    assert alpha(1) == 3\n"
            "    assert gamma(3) == 3\n",
            encoding="utf-8",
        )

        violated_payload: dict[str, Any] = {
            "model_version_id": v1_id,
            "code_version": "stale",
            "stale": True,
            "summary_status": "violated",
            "changed_files": ["app/alpha.py", "app/beta.py"],
            "ledger": [{"check": "realizations", "status": "violated", "reason": None}],
            "findings": [
                {
                    "code": "pattern-matches-nothing",
                    "part": "Beta::Beta",
                    "path": "app/beta.py",
                    "message": "Removed app/beta.py pending reconcile.",
                    "affected_requirements": [],
                    "affected_cases": [],
                    "affected_specs": [],
                }
            ],
            "drifted_parts": ["Beta::Beta"],
            "untrusted_repo_text": True,
        }
        with _stub_conformance_engine(
            data_dir,
            repo_root,
            repo_id=repo.id,
            conformance_payload=violated_payload,
        ):
            stop_out = _run_hook_cli(
                "stop",
                "agy",
                {"conversationId": cid, "cwd": str(repo_root), "continuationActive": False},
                env=guided_env,
                cwd=repo_root,
            )
            assert stop_out["decision"] == "continue"
            assert "app/alpha.py (edited)" in stop_out["reason"]
            assert "app/beta.py (removed)" in stop_out["reason"]
            assert "Live conformance violations:" in stop_out["reason"]
            assert (
                _run_hook_cli(
                    "stop",
                    "agy",
                    {"conversationId": cid, "cwd": str(repo_root), "continuationActive": False},
                    env=guided_env,
                    cwd=repo_root,
                )
                == {}
            )

        # 7. Re-index and publish a concurrent non-overlapping update to untouched Gamma
        new_code_ver = await _index_repo(repo_root, repo.id, idx_store, graph_store)
        concurrent_docs = _widget_docs(gamma_doc="Gamma subsystem concurrently updated.")
        await sqlite_store.begin_run(repo.id, "concurrent_gamma_run", seed=concurrent_docs)
        await sqlite_store.publish(
            repo.id,
            "concurrent_gamma_run",
            "views",
            code_version=new_code_ver,
        )

        # 8. draft_reconcile with allow_remaining_planned=True publishes v(N+1) cleanly
        rec_res = await client.call_tool(
            "draft_reconcile",
            {
                "repository": repo.id,
                "draft_id": open_out.draft_id,
                "allow_remaining_planned": True,
            },
        )
        assert not rec_res.is_error, _text_of(rec_res)
        rec_out = DraftReconcileOutput.model_validate(rec_res.structured_content)
        assert rec_out.status == "reconciled"
        assert rec_out.model_version_id is not None
        assert rec_out.model_version_id != v1_id
        assert any("Cache::Cache" in item for item in rec_out.planned_unimplemented)

        published = await sqlite_store.current(repo.id)
        assert published is not None
        assert published.version.id == rec_out.model_version_id
        pub_docs = {d.path: d.text for d in published.documents}
        assert "Widget/Beta.sysml" not in pub_docs
        assert not (layout.model / "Widget/Beta.sysml").exists()
        assert "Gamma subsystem concurrently updated." in pub_docs["Widget/Gamma.sysml"]
        assert "Alpha subsystem with offset adjustment." in pub_docs["Widget/Alpha.sysml"]
        assert "Widget/Views.sysml" in pub_docs

        realizations = json.loads(layout.realizations.read_text(encoding="utf-8"))
        assert realizations["version_id"] == rec_out.model_version_id
        assert "Beta::Beta" not in realizations["parts"]
        assert "Alpha::Alpha" in realizations["parts"]
        assert "Gamma::Gamma" in realizations["parts"]

        # findings tool surfaces remaining @Mage::Planned under planned-unimplemented
        findings_res = await client.call_tool("findings", {"repository": repo.id})
        assert not findings_res.is_error, _text_of(findings_res)
        assert "planned-unimplemented" in _text_of(findings_res)
        assert "Cache::Cache" in _text_of(findings_res)

        # 9. Abandon sanity check: abandoned draft does not modify published v(N+1)
        abandon_open = DraftOpenOutput.model_validate(
            (
                await client.call_tool(
                    "draft_open",
                    {"repository": repo.id, "title": "Abandon test", "base": "current"},
                )
            ).structured_content
        )
        abandon_res = await client.call_tool(
            "draft_reconcile",
            {"repository": repo.id, "draft_id": abandon_open.draft_id, "abandon": True},
        )
        assert not abandon_res.is_error, _text_of(abandon_res)
        abandon_out = DraftReconcileOutput.model_validate(abandon_res.structured_content)
        assert abandon_out.status == "abandoned"
        still_current = await sqlite_store.current(repo.id)
        assert still_current is not None
        assert still_current.version.id == rec_out.model_version_id
