"""Integration tests for `check_conformance`, `validate_model`, and `check_spec` MCP tools.

Exercises:
- `validate_model` through the MCP server against real `OpenSysmlTool`
- `check_spec` through the MCP server against real `LocatedSpecChecker` and pinned TLC
- `check_conformance` through the MCP server against real `FsRunFiles` and on-disk code
- Offline `mcp_bridge` returning `is_error=True` on all three structured tools
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import httpx2
import mcp_types as types
import pytest
from mage_core.index.model import Index, IndexCounts, IndexDiagnostics, VersionLabel
from mage_core.repositories import Repository, RepositoryId
from mage_core.sysml import SysmlDocument
from mage_core.testing.app import FakeApp, fake_app
from mage_core.testing.specs import FIXTURES
from mage_core.usecases import AppPorts
from mage_indexing.graphify_adapter import GRAPH_FILE, REPORT_FILE, build_index
from mage_infra.fs.layout import RepoMageLayout, ensure_mage_gitignore
from mage_infra.fs.reading import FsFileReader
from mage_infra.index.graph_store import JsonGraphStore
from mage_infra.index.store import FsIndexStore
from mage_infra.mcp.model_tools import ANSWER_LIMIT, model_listing, model_tools
from mage_infra.mcp.schemas import (
    ConformanceReportOutput,
    ModelValidationReportOutput,
    SpecCheckReportOutput,
)
from mage_infra.mcp.server import app, listening
from mage_infra.mcp.tools import Caller
from mage_infra.runfiles.fs import DIGESTS_FILE, FsRunFiles
from mage_infra.specs import LocatedSpecChecker, default_jar
from mage_infra.sysml.opensysml import OpenSysmlTool
from mage_infra.testing.toy_model import the_toys_finished_model
from mage_infra.testing.toy_repo import write_toy_repo
from mcp import Client, StdioServerParameters
from mcp.client.streamable_http import streamable_http_client

MODEL_TOKEN = "model-token"
REPOSITORY_ROOT = Path(__file__).resolve().parents[4]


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


def _spec_checker(tmp_path: Path) -> LocatedSpecChecker:
    java = _java()
    env = {**os.environ, "PATH": f"{java.parent}{os.pathsep}{os.environ.get('PATH', '')}"}
    return LocatedSpecChecker(tmp_path / "tlc-work", heap_mb=512, environ=env)


@asynccontextmanager
async def served_ports(ports_factory: Callable[[], AppPorts]) -> AsyncGenerator[str]:
    callers = {MODEL_TOKEN: Caller("model", None)}
    async with listening(app(model_tools(ports_factory, limit=ANSWER_LIMIT), callers.get)) as url:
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


async def test_validate_model_accepts_standalone_sysml_and_rejects_syntax_and_form_errors(
    world: FakeApp, sysml: OpenSysmlTool, tmp_path: Path
) -> None:
    ports = replace(world.ports, sysml=sysml, specs=_spec_checker(tmp_path))
    toy_docs = [
        {"path": path, "content": text}
        for path, text in the_toys_finished_model().items()
        if path != "Mage.sysml"
    ]
    missing_doc_model = [
        {
            "path": "DraftCounter.sysml",
            "content": (
                "package DraftCounter {\n"
                "    private import Mage::*;\n"
                "    part def Counter {\n"
                '        @Mage::Realization { path = "services/does_not_exist.py"; }\n'
                "    }\n"
                "}\n"
            ),
        }
    ]
    broken_syntax = [{"path": "Broken.sysml", "content": "package Broken { part def Bad ;;; }"}]

    async with served_ports(lambda: ports) as url, connected(url) as client:
        listed = {t.name: t for t in (await client.list_tools()).tools}
        assert {"check_conformance", "validate_model", "check_spec"}.issubset(listed)
        for name in ("check_conformance", "validate_model", "check_spec"):
            tool_def = listed[name]
            assert tool_def.output_schema is not None
            assert tool_def.annotations is not None
            assert tool_def.annotations.read_only_hint is True
            assert tool_def.annotations.idempotent_hint is True

        # Standalone full SysML model passes with zero false pattern/coverage/source errors
        valid_res = await client.call_tool("validate_model", {"documents": toy_docs})
        assert not valid_res.is_error, _text_of(valid_res)
        valid_out = ModelValidationReportOutput.model_validate(valid_res.structured_content)
        assert valid_out.valid is True
        assert valid_out.problems == []

        # Missing doc on a part def fails form validation
        form_res = await client.call_tool("validate_model", {"documents": missing_doc_model})
        assert not form_res.is_error, _text_of(form_res)
        form_out = ModelValidationReportOutput.model_validate(form_res.structured_content)
        assert form_out.valid is False
        codes = {p.code for p in form_out.problems}
        assert "doc-missing" in codes
        assert "pattern-matches-nothing" not in codes
        assert "not-covered" not in codes

        # Syntax error returns valid=False with structured SysML problem
        syntax_res = await client.call_tool("validate_model", {"documents": broken_syntax})
        assert not syntax_res.is_error, _text_of(syntax_res)
        syntax_out = ModelValidationReportOutput.model_validate(syntax_res.structured_content)
        assert syntax_out.valid is False
        assert len(syntax_out.problems) >= 1
        assert syntax_out.problems[0].path == "Broken.sysml"
        assert syntax_out.problems[0].line >= 1

        # Path traversal & >512 KiB payload fail with clean MCP error
        bad_path_res = await client.call_tool(
            "validate_model",
            {"documents": [{"path": "../escape.sysml", "content": "package Escape {}"}]},
        )
        assert bad_path_res.is_error

        oversized_res = await client.call_tool(
            "validate_model",
            {"documents": [{"path": "Big.sysml", "content": "a" * (512 * 1024 + 1)}]},
        )
        assert oversized_res.is_error

    # Completely stateless: touched zero repository/model state
    assert await ports.repositories.list_all() == []


async def test_check_spec_runs_real_tlc_for_holds_violated_sany_error_and_timeout(
    world: FakeApp, sysml: OpenSysmlTool, tmp_path: Path
) -> None:
    ports = replace(world.ports, sysml=sysml, specs=_spec_checker(tmp_path))
    counter = FIXTURES["Counter"]
    hold_files = [
        *[{"path": f"specs/{Path(doc.path).name}", "content": doc.text} for doc in counter.files],
        {"path": "specs/Counter.cfg", "content": counter.config.text},
    ]

    violated_files = [
        {
            "path": "specs/BadCounter.tla",
            "content": (
                "---- MODULE BadCounter ----\n"
                "EXTENDS Naturals\n"
                "VARIABLE x\n"
                "Init == x = 0\n"
                "Next == x' = x + 1\n"
                "Spec == Init /\\ [][Next]_x\n"
                "AlwaysSmall == x < 2\n"
                "====\n"
            ),
        },
        {
            "path": "specs/BadCounter.cfg",
            "content": "SPECIFICATION Spec\nINVARIANT AlwaysSmall\n",
        },
    ]

    sany_bad_files = [
        {
            "path": "specs/SyntaxBad.tla",
            "content": (
                "---- MODULE SyntaxBad ----\n"
                "EXTENDS Naturals\n"
                "VARIABLE x\n"
                "Init == x = unknown_symbol\n"
                "====\n"
            ),
        },
        {
            "path": "specs/SyntaxBad.cfg",
            "content": "INIT Init\n",
        },
    ]

    # Large finite exploration taking > 1s on 1 TLC worker so deadline_s=1 times out cleanly
    slow_files = [
        {
            "path": "specs/SlowSpec.tla",
            "content": (
                "---- MODULE SlowSpec ----\n"
                "EXTENDS Naturals, FiniteSets\n"
                "VARIABLE s, n\n"
                "Init == s = {} /\\ n = 0\n"
                "Add == n < 24 /\\ s' = s \\cup {n} /\\ n' = n + 1\n"
                "Flip == \\E k \\in 1..20 :\n"
                "    s' = (IF k \\in s THEN s \\ {k} ELSE s \\cup {k}) /\\ UNCHANGED n\n"
                "Next == Add \\/ Flip\n"
                "Spec == Init /\\ [][Next]_<<s, n>>\n"
                "Bounded == n <= 24\n"
                "====\n"
            ),
        },
        {
            "path": "specs/SlowSpec.cfg",
            "content": "SPECIFICATION Spec\nINVARIANT Bounded\n",
        },
    ]

    async with served_ports(lambda: ports) as url, connected(url) as client:
        # 1. Holds
        hold_res = await client.call_tool(
            "check_spec",
            {
                "files": hold_files,
                "module": "Counter",
                "config": "specs/Counter.cfg",
                "timeout_s": 30,
            },
        )
        assert not hold_res.is_error, _text_of(hold_res)
        hold_out = SpecCheckReportOutput.model_validate(hold_res.structured_content)
        assert hold_out.sany_valid is True
        assert hold_out.sany_problems == []
        assert hold_out.timed_out is False
        assert len(hold_out.verdicts) == 1
        assert hold_out.verdicts[0].result == "hold"
        assert hold_out.verdicts[0].states == 4
        assert hold_out.verdicts[0].trace == []

        # 2. Violated invariant with counterexample trace
        violated_res = await client.call_tool(
            "check_spec",
            {
                "files": violated_files,
                "module": "BadCounter",
                "config": "BadCounter",
                "timeout_s": 30,
            },
        )
        assert not violated_res.is_error, _text_of(violated_res)
        violated_out = SpecCheckReportOutput.model_validate(violated_res.structured_content)
        assert violated_out.sany_valid is True
        assert violated_out.timed_out is False
        assert len(violated_out.verdicts) == 1
        verdict = violated_out.verdicts[0]
        assert verdict.property == "AlwaysSmall"
        assert verdict.result == "violated"
        assert len(verdict.trace) == 3
        assert verdict.trace[-1].state["x"] == "2"

        # 3. SANY parse/semantic error
        sany_res = await client.call_tool(
            "check_spec",
            {
                "files": sany_bad_files,
                "module": "SyntaxBad",
                "config": "SyntaxBad.cfg",
            },
        )
        assert not sany_res.is_error, _text_of(sany_res)
        sany_out = SpecCheckReportOutput.model_validate(sany_res.structured_content)
        assert sany_out.sany_valid is False
        assert len(sany_out.sany_problems) >= 1
        assert sany_out.sany_problems[0].path == "specs/SyntaxBad.tla"
        assert sany_out.verdicts == []
        assert sany_out.timed_out is False

        # 4. Timeout at deadline_s=1 (even if clamped from 0)
        slow_res = await client.call_tool(
            "check_spec",
            {
                "files": slow_files,
                "module": "SlowSpec",
                "config": "SlowSpec",
                "timeout_s": 0,
            },
        )
        assert not slow_res.is_error, _text_of(slow_res)
        slow_out = SpecCheckReportOutput.model_validate(slow_res.structured_content)
        assert slow_out.sany_valid is True
        assert slow_out.timed_out is True
        assert len(slow_out.verdicts) == 1
        assert slow_out.verdicts[0].property == "Bounded"
        assert slow_out.verdicts[0].result == "unchecked"

        # 5. Rejects traversal, bad extension, and >512 KiB
        assert (
            await client.call_tool(
                "check_spec",
                {
                    "files": [{"path": "../Bad.tla", "content": "x"}],
                    "module": "Bad",
                    "config": "Bad",
                },
            )
        ).is_error
        assert (
            await client.call_tool(
                "check_spec",
                {
                    "files": [{"path": "Bad.py", "content": "x"}],
                    "module": "Bad",
                    "config": "Bad",
                },
            )
        ).is_error
        assert (
            await client.call_tool(
                "check_spec",
                {
                    "files": [{"path": "Big.tla", "content": "x" * (512 * 1024 + 1)}],
                    "module": "Big",
                    "config": "Big",
                },
            )
        ).is_error


async def _write_and_index_toy_repo(
    repo_root: Path,
    repo_id: RepositoryId,
    idx_store: FsIndexStore,
    graph_store: JsonGraphStore,
) -> str:
    mage_layout = RepoMageLayout(repo_root)
    mage_layout.root.mkdir(exist_ok=True)
    ensure_mage_gitignore(mage_layout.root)
    index_dir = mage_layout.index
    index_dir.mkdir(exist_ok=True)
    report = build_index(repo_root, index_dir, on_phase=lambda _phase: None)
    digests_sha = hashlib.sha256((index_dir / DIGESTS_FILE).read_bytes()).hexdigest()
    await idx_store.put(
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


async def _write_real_repo_and_frozen_model(
    tmp_path: Path,
    world: FakeApp,
    sysml: OpenSysmlTool,
) -> tuple[AppPorts, Repository, Path, FsIndexStore, JsonGraphStore]:
    repo_root = tmp_path / "toy-repo"
    write_toy_repo(repo_root)
    repo = Repository(
        id=world.ports.ids.new("repo"),
        name="toy-repo",
        path=str(repo_root),
        added_at=world.ports.clock.now(),
    )
    await world.ports.repositories.add(repo)

    async def _repo_dir(_repository_id: RepositoryId) -> Path:
        return repo_root

    idx_store = FsIndexStore(_repo_dir)
    graph_store = JsonGraphStore()
    runfiles = FsRunFiles(tmp_path / "work", idx_store, repo_dir=_repo_dir)
    code_version = await _write_and_index_toy_repo(repo_root, repo.id, idx_store, graph_store)

    run_id = "run_1"
    await runfiles.freeze(repo.id, run_id)

    docs = [SysmlDocument(path, text) for path, text in the_toys_finished_model().items()]
    await world.ports.models.begin_run(repo.id, run_id, seed=docs)
    await world.ports.models.publish(
        repo.id,
        run_id,
        "structure",
        code_version=code_version,
    )

    ports = replace(
        world.ports,
        sysml=sysml,
        indexes=idx_store,
        runfiles=runfiles,
        graphs=graph_store,
        files=FsFileReader(),
    )
    return ports, repo, repo_root, idx_store, graph_store


@pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")
async def test_check_conformance_end_to_end_via_mcp_with_real_runfiles_and_filters(
    world: FakeApp, sysml: OpenSysmlTool, tmp_path: Path
) -> None:
    ports, repo, repo_root, idx_store, graph_store = await _write_real_repo_and_frozen_model(
        tmp_path, world, sysml
    )

    try:
        async with served_ports(lambda: ports) as url, connected(url) as client:
            listed = {t.name: t for t in (await client.list_tools()).tools}
            check_schema = listed["check_conformance"].output_schema
            assert check_schema is not None
            assert check_schema.get("type") == "object"
            assert "anyOf" not in check_schema

            # 1. Missing repository and unpublished repository fail cleanly (is_error=True)
            missing_repo = await client.call_tool(
                "check_conformance", {"repository": "no-such-repo"}
            )
            assert missing_repo.is_error
            assert "RepositoryNotFound" in _text_of(missing_repo)

            unpublished = Repository(
                id=ports.ids.new("repo"),
                name="unpublished-repo",
                path=str(tmp_path / "unpublished"),
                added_at=ports.clock.now(),
            )
            await ports.repositories.add(unpublished)
            no_model = await client.call_tool("check_conformance", {"repository": unpublished.id})
            assert no_model.is_error
            assert "ModelNotPublished" in _text_of(no_model)

            # 2. Clean matching frozen baseline
            clean_res = await client.call_tool("check_conformance", {"repository": repo.id})
            assert not clean_res.is_error, _text_of(clean_res)
            clean_out = ConformanceReportOutput.model_validate(clean_res.structured_content)
            assert clean_out.untrusted_repo_text is True
            assert clean_out.stale is False
            assert clean_out.summary_status == "clean"
            assert clean_out.changed_files == []
            assert clean_out.drifted_parts == []
            assert {entry.check for entry in clean_out.ledger} == {
                "realizations",
                "ways_in",
                "exits",
                "crossings",
                "ties",
                "observations",
            }

            # 3. Internal-only edit (keeping index fresh) -> changed_files non-empty, clean
            currency_path = repo_root / "services/payments/currency.py"
            currency_text = currency_path.read_text(encoding="utf-8")
            currency_path.write_text(
                f"# harmless internal comment\n{currency_text}", encoding="utf-8"
            )
            await _write_and_index_toy_repo(repo_root, repo.id, idx_store, graph_store)

            internal_res = await client.call_tool("check_conformance", {"repository": repo.id})
            assert not internal_res.is_error, _text_of(internal_res)
            internal_out = ConformanceReportOutput.model_validate(internal_res.structured_content)
            assert internal_out.changed_files == ["services/payments/currency.py"]
            assert internal_out.findings == []
            assert internal_out.summary_status == "clean"
            assert internal_out.untrusted_repo_text is True

            # 4. Real boundary violation: deleting realized file triggers pattern-matches-nothing
            (repo_root / "services/billing.py").unlink()
            await _write_and_index_toy_repo(repo_root, repo.id, idx_store, graph_store)

            violated_res = await client.call_tool(
                "check_conformance",
                {"repository": repo.id, "paths": ["services/billing.py"]},
            )
            assert not violated_res.is_error, _text_of(violated_res)
            violated_out = ConformanceReportOutput.model_validate(violated_res.structured_content)
            assert violated_out.untrusted_repo_text is True
            assert violated_out.stale is True
            assert violated_out.changed_files == ["services/billing.py"]
            assert violated_out.summary_status == "violated"
            pattern_findings = [
                f for f in violated_out.findings if f.code == "pattern-matches-nothing"
            ]
            assert pattern_findings
            assert "Billing::Billing" in violated_out.drifted_parts
            assert any(f.affected_requirements or f.affected_cases for f in pattern_findings)

            # Invalid path in `paths` fails cleanly
            bad_paths = await client.call_tool(
                "check_conformance",
                {"repository": repo.id, "paths": ["../escape.py"]},
            )
            assert bad_paths.is_error
    finally:
        await graph_store.close()


@pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")
async def test_check_conformance_reports_incomplete_when_frozen_baseline_or_sysml_invalid(
    world: FakeApp, sysml: OpenSysmlTool, tmp_path: Path
) -> None:
    ports, repo, _repo_root, _idx_store, graph_store = await _write_real_repo_and_frozen_model(
        tmp_path, world, sysml
    )

    try:
        # 1. Published model pointing to a run without frozen baseline -> "incomplete"
        await ports.models.begin_run(
            repo.id,
            "run_unfrozen",
            seed=[SysmlDocument(p, t) for p, t in the_toys_finished_model().items()],
        )
        await ports.models.publish(repo.id, "run_unfrozen", "structure", code_version="rev-1")

        async with served_ports(lambda: ports) as url, connected(url) as client:
            unfrozen_res = await client.call_tool("check_conformance", {"repository": repo.id})
            assert not unfrozen_res.is_error, _text_of(unfrozen_res)
            unfrozen_out = ConformanceReportOutput.model_validate(unfrozen_res.structured_content)
            assert unfrozen_out.summary_status == "incomplete"
            assert all(entry.status == "skipped" for entry in unfrozen_out.ledger)
            assert unfrozen_out.untrusted_repo_text is True

        # 2. Published model with unparseable SysML -> "incomplete" with parse error reason
        await ports.models.begin_run(
            repo.id,
            "run_1",
            seed=[SysmlDocument("Broken.sysml", "package Broken { part def Oops ;;; }")],
        )
        await ports.models.publish(repo.id, "run_1", "structure", code_version="rev-1")

        async with served_ports(lambda: ports) as url, connected(url) as client:
            invalid_res = await client.call_tool("check_conformance", {"repository": repo.id})
            assert not invalid_res.is_error, _text_of(invalid_res)
            invalid_out = ConformanceReportOutput.model_validate(invalid_res.structured_content)
            assert invalid_out.summary_status == "incomplete"
            assert all(entry.status == "skipped" for entry in invalid_out.ledger)
            assert invalid_out.untrusted_repo_text is True
    finally:
        await graph_store.close()


_OFFLINE_BRIDGE_HARNESS = """
import asyncio
from mage_infra.mcp.bridge import serve
from mage_infra.mcp.model_tools import model_listing

asyncio.run(serve(lambda: None, absent="MAGE is offline", listing=model_listing()))
"""


async def test_offline_mcp_bridge_returns_is_error_true_for_conformance_and_draft_tools() -> None:
    by_name = {t.name: t for t in model_listing()}
    for name in ("check_conformance", "validate_model", "check_spec"):
        assert by_name[name].output_schema is not None
        annotations = by_name[name].annotations
        assert annotations is not None
        assert annotations.read_only_hint is True

    harness = StdioServerParameters(
        command=sys.executable,
        args=["-c", _OFFLINE_BRIDGE_HARNESS],
        env={"PATH": os.environ["PATH"]},
    )
    async with Client(harness) as client:
        conf_res = await client.call_tool("check_conformance", {"repository": "repo-1"})
        val_res = await client.call_tool(
            "validate_model",
            {"documents": [{"path": "Toy.sysml", "content": "package Toy {}"}]},
        )
        spec_res = await client.call_tool(
            "check_spec",
            {
                "files": [
                    {"path": "Counter.tla", "content": "---- MODULE Counter ----\n===="},
                    {"path": "Counter.cfg", "content": "INIT Init\n"},
                ],
                "module": "Counter",
                "config": "Counter",
            },
        )

    for result in (conf_res, val_res, spec_res):
        assert result.is_error is True
        assert _text_of(result) == "MAGE is offline"


@pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")
async def test_check_conformance_paths_scope_excludes_unrelated_part_drift_and_catches_new_files(
    world: FakeApp, sysml: OpenSysmlTool, tmp_path: Path
) -> None:
    repo_root = tmp_path / "toy-repo"
    write_toy_repo(repo_root)
    # Create an ignored file before indexing so its mtime is older than graph.json
    (repo_root / ".graphifyignore").write_text("ignored_notes.md\n", encoding="utf-8")
    ignored_file = repo_root / "ignored_notes.md"
    ignored_file.write_text("old notes\n", encoding="utf-8")

    repo = Repository(
        id=world.ports.ids.new("repo"),
        name="toy-repo",
        path=str(repo_root),
        added_at=world.ports.clock.now(),
    )
    await world.ports.repositories.add(repo)

    async def _repo_dir(_repository_id: RepositoryId) -> Path:
        return repo_root

    idx_store = FsIndexStore(_repo_dir)
    graph_store = JsonGraphStore()
    runfiles = FsRunFiles(tmp_path / "work", idx_store, repo_dir=_repo_dir)
    code_version = await _write_and_index_toy_repo(repo_root, repo.id, idx_store, graph_store)
    await runfiles.freeze(repo.id, "run_1")

    # Force ignored_notes.md to be strictly older than graph.json for deterministic mtime testing
    graph_mtime_ns = (repo_root / ".mage" / "index" / GRAPH_FILE).stat().st_mtime_ns
    os.utime(ignored_file, ns=(graph_mtime_ns - 5_000_000_000, graph_mtime_ns - 5_000_000_000))

    docs = [SysmlDocument(path, text) for path, text in the_toys_finished_model().items()]
    await world.ports.models.begin_run(repo.id, "run_1", seed=docs)
    await world.ports.models.publish(repo.id, "run_1", "structure", code_version=code_version)

    ports = replace(
        world.ports,
        sysml=sysml,
        indexes=idx_store,
        runfiles=runfiles,
        graphs=graph_store,
        files=FsFileReader(),
    )

    try:
        async with served_ports(lambda: ports) as url, connected(url) as client:
            # 1. Old ignored file older than graph.json must NOT mark the repo incomplete
            ignored_res = await client.call_tool(
                "check_conformance",
                {"repository": repo.id, "paths": ["ignored_notes.md"]},
            )
            assert not ignored_res.is_error, _text_of(ignored_res)
            ignored_out = ConformanceReportOutput.model_validate(ignored_res.structured_content)
            assert ignored_out.summary_status == "clean"
            assert ignored_out.changed_files == []

            # 2. Break Billing (unlink services/billing.py) while Payments remains clean
            (repo_root / "services/billing.py").unlink()
            await _write_and_index_toy_repo(repo_root, repo.id, idx_store, graph_store)

            # Scoping to Payments file must NOT report Billing's violation
            pay_res = await client.call_tool(
                "check_conformance",
                {"repository": repo.id, "paths": ["services/payments/currency.py"]},
            )
            assert not pay_res.is_error, _text_of(pay_res)
            pay_out = ConformanceReportOutput.model_validate(pay_res.structured_content)
            assert pay_out.summary_status == "clean"
            assert pay_out.findings == []
            assert pay_out.drifted_parts == []
            assert all(entry.status == "verified" for entry in pay_out.ledger)

            # Scoping to Billing reports Billing's violation
            bill_res = await client.call_tool(
                "check_conformance",
                {"repository": repo.id, "paths": ["services/billing.py"]},
            )
            assert not bill_res.is_error, _text_of(bill_res)
            bill_out = ConformanceReportOutput.model_validate(bill_res.structured_content)
            assert bill_out.summary_status == "violated"
            assert bill_out.drifted_parts == ["Billing::Billing"]

            # 3. New unindexed file created after live index triggers `incomplete` (not `clean`)
            new_pay_file = repo_root / "services/payments/new_handler.py"
            new_pay_file.write_text("def handle_new():\n    return 1\n", encoding="utf-8")
            latest_graph_ns = (repo_root / ".mage" / "index" / GRAPH_FILE).stat().st_mtime_ns
            future_ns = latest_graph_ns + 5_000_000_000
            os.utime(new_pay_file, ns=(future_ns, future_ns))

            new_res = await client.call_tool(
                "check_conformance",
                {"repository": repo.id, "paths": ["services/payments/new_handler.py"]},
            )
            assert not new_res.is_error, _text_of(new_res)
            new_out = ConformanceReportOutput.model_validate(new_res.structured_content)
            assert new_out.summary_status == "incomplete"
            assert new_out.stale is True
            assert "services/payments/new_handler.py" in new_out.changed_files
            by_family = {entry.check: entry for entry in new_out.ledger}
            assert by_family["ways_in"].status == "skipped"
            assert by_family["exits"].status == "skipped"
            assert by_family["crossings"].status == "skipped"
    finally:
        await graph_store.close()


async def test_check_spec_reports_unchecked_without_invariants_and_preserves_all_caps_typeok(
    world: FakeApp, sysml: OpenSysmlTool, tmp_path: Path
) -> None:
    ports = replace(world.ports, sysml=sysml, specs=_spec_checker(tmp_path))
    tla_doc = {
        "path": "specs/CapsCheck.tla",
        "content": (
            "---- MODULE CapsCheck ----\n"
            "EXTENDS Naturals\n"
            "VARIABLE x\n"
            "Init == x = 0\n"
            "Next == x' = IF x < 2 THEN x + 1 ELSE x\n"
            "Spec == Init /\\ [][Next]_x\n"
            "TYPEOK == x \\in 0..2\n"
            "====\n"
        ),
    }

    async with served_ports(lambda: ports) as url, connected(url) as client:
        # 1. No INVARIANT or PROPERTY declared -> must NOT falsely claim deadlock-freedom holds
        no_props_res = await client.call_tool(
            "check_spec",
            {
                "files": [
                    tla_doc,
                    {"path": "specs/NoProps.cfg", "content": "SPECIFICATION Spec\n"},
                ],
                "module": "CapsCheck",
                "config": "NoProps",
            },
        )
        assert not no_props_res.is_error, _text_of(no_props_res)
        no_props_out = SpecCheckReportOutput.model_validate(no_props_res.structured_content)
        assert no_props_out.sany_valid is True
        assert no_props_out.timed_out is False
        assert len(no_props_out.verdicts) == 1
        verdict = no_props_out.verdicts[0]
        assert verdict.property == "specification"
        assert verdict.result == "unchecked"
        assert verdict.reason == (
            "no INVARIANT or PROPERTY declared in .cfg; deadlock checking disabled (-deadlock)"
        )
        assert verdict.trace == []

        # 2. ALL-CAPS property name TYPEOK must be extracted and reported as hold
        typeok_res = await client.call_tool(
            "check_spec",
            {
                "files": [
                    tla_doc,
                    {
                        "path": "specs/TypeOk.cfg",
                        "content": "SPECIFICATION Spec\nINVARIANT TYPEOK\n",
                    },
                ],
                "module": "CapsCheck",
                "config": "TypeOk",
            },
        )
        assert not typeok_res.is_error, _text_of(typeok_res)
        typeok_out = SpecCheckReportOutput.model_validate(typeok_res.structured_content)
        assert len(typeok_out.verdicts) == 1
        assert typeok_out.verdicts[0].property == "TYPEOK"
        assert typeok_out.verdicts[0].result == "hold"
        assert typeok_out.verdicts[0].reason is None
