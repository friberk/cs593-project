"""End-to-end integration tests for `mage hook` against real `SqliteModelStore.publish`."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import threading
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast

import pytest
from mage_core.index.model import Index, IndexCounts, IndexDiagnostics, VersionLabel
from mage_core.repositories import RepositoryId
from mage_core.sysml import (
    Case,
    ModelElement,
    ModelFacts,
    Satisfaction,
    SysmlDocument,
)
from mage_core.testing.clock import FakeClock
from mage_infra.fs.layout import RepoMageLayout
from mage_infra.index.store import FsIndexStore
from mage_infra.modelstore import SqliteModelStore
from mage_infra.testing.fixture_repos import Commit, Entry, FixtureRepoSpec, build_fixture_repo
from mage_modeling.realizations import build_realizations
from mage_modeling.specs.verdicts import Verdict

pytestmark = pytest.mark.integration

_PUBLISHED_AT = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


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


def _receipt_path(data_dir: Path, *, host: str, conversation_id: str) -> Path:
    digest = hashlib.sha256(conversation_id.encode("utf-8")).hexdigest()[:16]
    return data_dir / "sessions" / f"{host}-{digest}.json"


@contextmanager
def _stub_conformance_engine(
    data_dir: Path,
    repo_root: Path,
    *,
    conformance_payload: dict[str, Any],
    token: str = "test-engine-token",
    repo_id: str = "shop-repo-id",
) -> Generator[None]:
    """Start a local loopback stub HTTP server and write `<data_dir>/engine.json`."""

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


def _violated_conformance_report() -> dict[str, Any]:
    return {
        "model_version_id": "ver-1",
        "code_version": "verlabel-shop-v1",
        "stale": True,
        "summary_status": "violated",
        "changed_files": ["services/payments/charge.py"],
        "ledger": [
            {"check": "realizations", "status": "verified", "reason": None},
            {"check": "ways_in", "status": "violated", "reason": None},
        ],
        "findings": [
            {
                "code": "way-in-unmodelled",
                "part": "Shop::Payments",
                "path": "services/payments/charge.py",
                "message": "Function charge_order drifted from modeled action.",
                "affected_requirements": ["Reqs::ChargeOnce"],
                "affected_cases": ["Verify::VerifyChargeOrder"],
                "affected_specs": ["Payments"],
            }
        ],
        "drifted_parts": ["Shop::Payments"],
        "untrusted_repo_text": True,
    }


async def _publish_temp_git_repo(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "shop-repo"
    build_fixture_repo(
        repo,
        FixtureRepoSpec(
            kind="history",
            checkout=True,
            commits=(
                Commit(
                    "Initial shop repository",
                    (
                        Entry(
                            "services/payments/charge.py",
                            b"def charge_order(amount: float) -> bool:\n    return amount > 0\n",
                        ),
                        Entry(
                            "services/billing/invoice.py",
                            b"def issue_invoice(order_id: str) -> str:\n    return order_id\n",
                        ),
                        Entry(
                            "services/unmodeled.py",
                            b"def helper() -> int:\n    return 1\n",
                        ),
                        Entry("README.md", b"# Shop\n"),
                    ),
                ),
            ),
        ),
    )

    code_version = "verlabel-shop-v1"
    repo_id: RepositoryId = "shop-repo-id"
    work_root = tmp_path / "store-work"

    async def resolve_repo(rid: RepositoryId) -> Path:
        assert rid == repo_id
        return repo

    index_store = FsIndexStore(resolve_repo)
    await index_store.put(
        Index(
            repository_id=repo_id,
            version_label=VersionLabel(code_version),
            graphify_version="0.1.0",
            indexed_at=_PUBLISHED_AT,
            counts=IndexCounts(
                files=3,
                code_files=3,
                nodes=6,
                relations=0,
                relations_dropped=0,
                rationale_stripped=0,
                failed_sources=0,
                skipped_sources=0,
            ),
            diagnostics=IndexDiagnostics(
                unclassified=(),
                sensitive=(),
                ignored=(),
                pruned_dirs=(),
                walk_errors=(),
            ),
            kept=(
                "services/payments/charge.py",
                "services/billing/invoice.py",
                "services/unmodeled.py",
            ),
        )
    )
    layout = RepoMageLayout(repo)
    layout.manifest.write_text(
        json.dumps(
            {
                "services/payments/charge.py": {"ast_hash": "h-charge"},
                "services/billing/invoice.py": {"ast_hash": "h-invoice"},
                "services/unmodeled.py": {"ast_hash": "h-unmodeled"},
            }
        ),
        encoding="utf-8",
    )

    facts = ModelFacts(
        elements=(
            ModelElement("Shop::Bookshop", "part def", "Bookshop.sysml", None, None, (), ()),
            ModelElement(
                "Shop::Payments",
                "part def",
                "Bookshop/Payments.sysml",
                None,
                None,
                ("services/payments/**/*.py",),
                (),
            ),
            ModelElement(
                "Shop::Billing",
                "part def",
                "Bookshop/Billing.sysml",
                None,
                None,
                ("services/billing/*.py",),
                (),
            ),
        ),
        libraries=frozenset(),
        satisfactions=(
            Satisfaction("Reqs::ChargeOnce", "Shop::Payments", "Shop::Bookshop"),
            Satisfaction("Reqs::DeclineZero", "Shop::Payments", "Shop::Bookshop"),
            Satisfaction("Reqs::InvoiceEveryOrder", "Shop::Billing", "Shop::Bookshop"),
        ),
        cases=(
            Case(
                "Verify::VerifyChargeOrder",
                "verification",
                "Bookshop/PaymentsVerification.sysml",
                "Shop::Payments",
                (),
                ("Reqs::ChargeOnce",),
                (),
            ),
            Case(
                "Verify::VerifyInvoice",
                "verification",
                "Bookshop/BillingVerification.sysml",
                "Shop::Billing",
                (),
                ("Reqs::InvoiceEveryOrder",),
                (),
            ),
        ),
    )
    verdicts = (
        Verdict(
            part="Shop::Payments",
            module="Payments",
            config="Payments.cfg",
            scenario="base",
            assumptions=(),
            property="InvoiceRace",
            result="violated",
            states=12,
            trace=(),
        ),
    )
    realizations_parts = build_realizations(facts, verdicts)

    docs = (
        SysmlDocument("Bookshop.sysml", "package Shop { part def Bookshop; }\n"),
        SysmlDocument(
            "Bookshop/Payments.sysml",
            "package Shop {\n"
            "  part def Payments {\n"
            '    @Mage::RealizedBy { patterns = "services/payments/**/*.py"; }\n'
            "  }\n"
            "}\n",
        ),
        SysmlDocument(
            "Bookshop/Billing.sysml",
            "package Shop {\n"
            "  part def Billing {\n"
            '    @Mage::RealizedBy { patterns = "services/billing/*.py"; }\n'
            "  }\n"
            "}\n",
        ),
    )
    store = SqliteModelStore(
        repo_dir=resolve_repo,
        work_dir=lambda rid: work_root / rid,
        clock=FakeClock(_PUBLISHED_AT),
    )
    await store.begin_run(repo_id, "run-1", seed=docs)
    await store.write(repo_id, "run-1", docs, message="publish shop model")
    version = await store.publish(
        repo_id,
        "run-1",
        "views",
        code_version=code_version,
        realizations=realizations_parts,
    )

    assert layout.model.is_dir()
    assert (layout.model / "Bookshop.sysml").is_file()
    assert layout.meta.is_file()
    assert layout.realizations.is_file()
    realizations_payload = json.loads(layout.realizations.read_text(encoding="utf-8"))
    assert realizations_payload["version_id"] == version.id
    assert realizations_payload["parts"]["Shop::Payments"] == {
        "patterns": ["services/payments/**/*.py"],
        "requirements_count": 2,
        "verification_cases": ["Verify::VerifyChargeOrder"],
        "violated_verdicts": ["Payments::InvoiceRace"],
    }
    return repo, version.id


async def test_claude_hook_end_to_end_lifecycle_with_published_realizations(
    tmp_path: Path,
) -> None:
    repo, version_id = await _publish_temp_git_repo(tmp_path)
    home_dir = tmp_path / "isolated-home"
    home_dir.mkdir()
    # Leave MAGE_DATA_DIR unset so hooks resolve ~/.mage/ under isolated HOME.
    env = _clean_env(HOME=str(home_dir))
    data_dir = home_dir / ".mage"
    sid = "claude-e2e-session-1"

    # 1. session-start (startup + compact)
    start_out = _run_hook_cli(
        "session-start",
        "claude",
        {"session_id": sid, "cwd": str(repo), "source": "startup"},
        env=env,
        cwd=repo,
    )
    banner = start_out["hookSpecificOutput"]["additionalContext"]
    assert version_id in banner
    assert "up to date" in banner
    assert "Modeled parts: 3" in banner
    assert "violated specification verdicts: 1" in banner
    assert "Model-Map-First" in banner

    compact_out = _run_hook_cli(
        "session-start",
        "claude",
        {"session_id": sid, "cwd": str(repo), "source": "compact"},
        env=env,
        cwd=repo,
    )
    assert version_id in compact_out["hookSpecificOutput"]["additionalContext"]

    # 2. pre-read: README.md is silent; modeled charge.py nudges once, never blocks
    readme_read = _run_hook_cli(
        "pre-read",
        "claude",
        {
            "session_id": sid,
            "cwd": str(repo),
            "tool_name": "Read",
            "tool_input": {"file_path": str(repo / "README.md")},
        },
        env=env,
        cwd=repo,
    )
    assert readme_read == {}

    first_read = _run_hook_cli(
        "pre-read",
        "claude",
        {
            "session_id": sid,
            "cwd": str(repo),
            "tool_name": "Read",
            "tool_input": {"file_path": "services/payments/charge.py"},
        },
        env=env,
        cwd=repo,
    )
    assert "permissionDecision" not in first_read["hookSpecificOutput"]
    assert first_read["hookSpecificOutput"]["hookEventName"] == "PreToolUse"
    read_ctx = first_read["hookSpecificOutput"]["additionalContext"]
    assert "Model-Map-First" in read_ctx
    assert "Shop::Payments" in read_ctx
    assert "inspect_code" in read_ctx

    second_read = _run_hook_cli(
        "pre-read",
        "claude",
        {
            "session_id": sid,
            "cwd": str(repo),
            "tool_name": "Read",
            "tool_input": {"file_path": "services/payments/charge.py"},
        },
        env=env,
        cwd=repo,
    )
    assert second_read == {}

    # 3. pre-edit in default guided mode: hard-deny .mage/meta.json store edit
    store_edit = _run_hook_cli(
        "pre-edit",
        "claude",
        {
            "session_id": sid,
            "cwd": str(repo),
            "tool_name": "Edit",
            "tool_input": {"file_path": ".mage/meta.json"},
        },
        env=env,
        cwd=repo,
    )
    assert store_edit["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert ".mage/" in store_edit["hookSpecificOutput"]["permissionDecisionReason"]

    # 4. pre-edit on modeled charge.py: 1st edit denied with recovery command, 2nd allowed
    first_edit = _run_hook_cli(
        "pre-edit",
        "claude",
        {
            "session_id": sid,
            "cwd": str(repo),
            "tool_name": "Edit",
            "tool_input": {"file_path": "services/payments/charge.py"},
        },
        env=env,
        cwd=repo,
    )
    assert first_edit["hookSpecificOutput"]["permissionDecision"] == "deny"
    deny_reason = first_edit["hookSpecificOutput"]["permissionDecisionReason"]
    assert 'inspect_code(target="services/payments/charge.py")' in deny_reason
    assert "Shop::Payments" in deny_reason

    second_edit = _run_hook_cli(
        "pre-edit",
        "claude",
        {
            "session_id": sid,
            "cwd": str(repo),
            "tool_name": "Edit",
            "tool_input": {"file_path": "services/payments/charge.py"},
        },
        env=env,
        cwd=repo,
    )
    assert "permissionDecision" not in second_edit["hookSpecificOutput"]
    assert second_edit["hookSpecificOutput"]["hookEventName"] == "PreToolUse"
    assert "Advisory:" in second_edit["hookSpecificOutput"]["additionalContext"]

    # 5. post-tool inspect_code unlocks clean 1st edit on services/billing/invoice.py
    inspect_post = _run_hook_cli(
        "post-tool",
        "claude",
        {
            "session_id": sid,
            "cwd": str(repo),
            "tool_name": "mcp__mage__inspect_code",
            "tool_input": {"target": "services/billing/invoice.py"},
        },
        env=env,
        cwd=repo,
    )
    assert inspect_post == {}

    inspected_edit = _run_hook_cli(
        "pre-edit",
        "claude",
        {
            "session_id": sid,
            "cwd": str(repo),
            "tool_name": "Edit",
            "tool_input": {"file_path": "services/billing/invoice.py"},
        },
        env=env,
        cwd=repo,
    )
    assert inspected_edit == {}

    # Unmodeled code file passes pre-edit cleanly without deny or advisory
    unmodeled_edit = _run_hook_cli(
        "pre-edit",
        "claude",
        {
            "session_id": sid,
            "cwd": str(repo),
            "tool_name": "Edit",
            "tool_input": {"file_path": "services/unmodeled.py"},
        },
        env=env,
        cwd=repo,
    )
    assert unmodeled_edit == {}

    # 6. post-tool Edit records edited_files in ~/.mage/sessions/ and reminds of verification case
    edit_post = _run_hook_cli(
        "post-tool",
        "claude",
        {
            "session_id": sid,
            "cwd": str(repo),
            "tool_name": "Edit",
            "tool_input": {"file_path": "services/payments/charge.py"},
        },
        env=env,
        cwd=repo,
    )
    assert "Verify::VerifyChargeOrder" in edit_post["hookSpecificOutput"]["additionalContext"]

    rpath = _receipt_path(data_dir, host="claude", conversation_id=sid)
    assert rpath.is_file()
    receipt_data = json.loads(rpath.read_text(encoding="utf-8"))
    assert receipt_data["model_map_consulted"] is True
    assert "services/billing/invoice.py" in receipt_data["inspected_files"]
    assert "services/payments/charge.py" in receipt_data["denied_once_files"]
    assert "services/payments/charge.py" in receipt_data["edited_files"]

    # 7. stop queries engine conformance and emits blast-radius summary once when violated
    with _stub_conformance_engine(
        data_dir, repo, conformance_payload=_violated_conformance_report()
    ):
        stop_first = _run_hook_cli(
            "stop",
            "claude",
            {"session_id": sid, "cwd": str(repo), "stop_hook_active": False},
            env=env,
            cwd=repo,
        )
        assert stop_first["decision"] == "block"
        assert "Shop::Payments" in stop_first["reason"]
        assert "Verify::VerifyChargeOrder" in stop_first["reason"]
        assert "Payments::InvoiceRace" in stop_first["reason"]
        assert "Model Impact Summary" in stop_first["reason"]

        stop_second = _run_hook_cli(
            "stop",
            "claude",
            {"session_id": sid, "cwd": str(repo), "stop_hook_active": False},
            env=env,
            cwd=repo,
        )
        assert stop_second == {}

        sid_active = "claude-e2e-session-stop-active"
        _run_hook_cli(
            "post-tool",
            "claude",
            {
                "session_id": sid_active,
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": "services/payments/charge.py"},
            },
            env=env,
            cwd=repo,
        )
        stop_active = _run_hook_cli(
            "stop",
            "claude",
            {"session_id": sid_active, "cwd": str(repo), "stop_hook_active": True},
            env=env,
            cwd=repo,
        )
        assert stop_active == {}


async def test_agy_hook_end_to_end_lifecycle_with_published_realizations(
    tmp_path: Path,
) -> None:
    repo, version_id = await _publish_temp_git_repo(tmp_path)
    data_dir = tmp_path / "agy-data"
    env = _clean_env(MAGE_DATA_DIR=str(data_dir))
    cid = "agy-e2e-conv-1"

    # 1. session-start
    start_out = _run_hook_cli(
        "session-start",
        "agy",
        {"conversationId": cid, "workspacePaths": [str(repo)]},
        env=env,
        cwd=repo,
    )
    banner = start_out["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert version_id in banner
    assert "Modeled parts: 3" in banner
    assert "Model-Map-First" in banner

    # 2. pre-read: README silent; modeled charge.py omits decision="allow" and records nudge once
    assert (
        _run_hook_cli(
            "pre-read",
            "agy",
            {
                "conversationId": cid,
                "cwd": str(repo),
                "toolCall": {
                    "id": "r0",
                    "name": "view_file",
                    "args": {"AbsolutePath": str(repo / "README.md")},
                },
            },
            env=env,
            cwd=repo,
        )
        == {}
    )
    first_read = _run_hook_cli(
        "pre-read",
        "agy",
        {
            "conversationId": cid,
            "cwd": str(repo),
            "toolCall": {
                "id": "r1",
                "name": "view_file",
                "args": {"AbsolutePath": str(repo / "services/payments/charge.py")},
            },
        },
        env=env,
        cwd=repo,
    )
    assert first_read == {}
    assert "decision" not in first_read
    agy_receipt = json.loads(
        _receipt_path(data_dir, host="agy", conversation_id=cid).read_text(encoding="utf-8")
    )
    assert agy_receipt["map_nudged_once"] is True
    assert "services/payments/charge.py" in agy_receipt["nudged_files"]

    assert (
        _run_hook_cli(
            "pre-read",
            "agy",
            {
                "conversationId": cid,
                "cwd": str(repo),
                "toolCall": {
                    "id": "r2",
                    "name": "view_file",
                    "args": {"AbsolutePath": str(repo / "services/payments/charge.py")},
                },
            },
            env=env,
            cwd=repo,
        )
        == {}
    )

    # 3. pre-edit: .mage/meta.json hard-denied; modeled invoice.py denied 1st time; inspect unlocks
    store_deny = _run_hook_cli(
        "pre-edit",
        "agy",
        {
            "conversationId": cid,
            "cwd": str(repo),
            "toolCall": {
                "id": "e0",
                "name": "write_to_file",
                "args": {"TargetFile": ".mage/meta.json"},
            },
        },
        env=env,
        cwd=repo,
    )
    assert store_deny["decision"] == "deny"
    assert ".mage/" in store_deny["reason"]

    first_deny = _run_hook_cli(
        "pre-edit",
        "agy",
        {
            "conversationId": cid,
            "cwd": str(repo),
            "toolCall": {
                "id": "e1",
                "name": "edit_file",
                "args": {"Path": "services/billing/invoice.py"},
            },
        },
        env=env,
        cwd=repo,
    )
    assert first_deny["decision"] == "deny"
    assert 'inspect_code(target="services/billing/invoice.py")' in first_deny["reason"]

    _run_hook_cli(
        "post-tool",
        "agy",
        {
            "conversationId": cid,
            "cwd": str(repo),
            "toolCall": {
                "id": "m1",
                "name": "mcp__plugin_mage_mage__inspect_code",
                "args": {"target": "services/billing/invoice.py"},
            },
        },
        env=env,
        cwd=repo,
    )
    assert (
        _run_hook_cli(
            "pre-edit",
            "agy",
            {
                "conversationId": cid,
                "cwd": str(repo),
                "toolCall": {
                    "id": "e2",
                    "name": "edit_file",
                    "args": {"Path": "services/billing/invoice.py"},
                },
            },
            env=env,
            cwd=repo,
        )
        == {}
    )

    # 4. post-tool edit records into sessions/ and stop emits continue once
    assert (
        _run_hook_cli(
            "post-tool",
            "agy",
            {
                "conversationId": cid,
                "cwd": str(repo),
                "toolCall": {
                    "id": "e3",
                    "name": "edit_file",
                    "args": {"Path": "services/payments/charge.py"},
                },
            },
            env=env,
            cwd=repo,
        )
        == {}
    )
    rpath = _receipt_path(data_dir, host="agy", conversation_id=cid)
    assert rpath.is_file()
    receipt_data = json.loads(rpath.read_text(encoding="utf-8"))
    assert "services/payments/charge.py" in receipt_data["edited_files"]

    with _stub_conformance_engine(
        data_dir, repo, conformance_payload=_violated_conformance_report()
    ):
        stop_first = _run_hook_cli(
            "stop",
            "agy",
            {"conversationId": cid, "cwd": str(repo), "continuationActive": False},
            env=env,
            cwd=repo,
        )
        assert stop_first["decision"] == "continue"
        assert "Shop::Payments" in stop_first["reason"]

        assert (
            _run_hook_cli(
                "stop",
                "agy",
                {"conversationId": cid, "cwd": str(repo), "continuationActive": False},
                env=env,
                cwd=repo,
            )
            == {}
        )

        # continuationActive=True suppresses stop even with unprompted edits
        cid_active = "agy-e2e-conv-active"
        _run_hook_cli(
            "post-tool",
            "agy",
            {
                "conversationId": cid_active,
                "cwd": str(repo),
                "toolCall": {
                    "id": "e4",
                    "name": "edit_file",
                    "args": {"Path": "services/payments/charge.py"},
                },
            },
            env=env,
            cwd=repo,
        )
        assert (
            _run_hook_cli(
                "stop",
                "agy",
                {"conversationId": cid_active, "cwd": str(repo), "continuationActive": True},
                env=env,
                cwd=repo,
            )
            == {}
        )


async def test_acp_session_bypass_via_work_dir_and_internal_env(tmp_path: Path) -> None:
    repo, _ = await _publish_temp_git_repo(tmp_path)
    data_dir = tmp_path / "acp-data"
    acp_turn_dir = data_dir / "work" / "shop-repo-id" / "run-1" / "turns" / "turn-1"
    acp_turn_dir.mkdir(parents=True)

    # 1. cwd under <data_dir>/**/work/ bypasses even without MAGE_INTERNAL_SESSION
    work_env = _clean_env(MAGE_DATA_DIR=str(data_dir))
    assert (
        _run_hook_cli(
            "session-start",
            "claude",
            {"session_id": "acp-1", "cwd": str(acp_turn_dir)},
            env=work_env,
            cwd=acp_turn_dir,
        )
        == {}
    )
    assert (
        _run_hook_cli(
            "pre-edit",
            "agy",
            {
                "conversationId": "acp-1",
                "cwd": str(acp_turn_dir),
                "toolCall": {"id": "t1", "name": "edit_file", "args": {"Path": "Bookshop.sysml"}},
            },
            env=work_env,
            cwd=acp_turn_dir,
        )
        == {}
    )

    # 2. MAGE_INTERNAL_SESSION=1 bypasses inside repo root for both hosts
    internal_env = _clean_env(MAGE_DATA_DIR=str(data_dir), MAGE_INTERNAL_SESSION="1")
    assert (
        _run_hook_cli(
            "session-start",
            "claude",
            {"session_id": "acp-2", "cwd": str(repo)},
            env=internal_env,
            cwd=repo,
        )
        == {}
    )
    assert (
        _run_hook_cli(
            "pre-edit",
            "claude",
            {
                "session_id": "acp-2",
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": "services/payments/charge.py"},
            },
            env=internal_env,
            cwd=repo,
        )
        == {}
    )
    assert (
        _run_hook_cli(
            "pre-edit",
            "agy",
            {
                "conversationId": "acp-2",
                "cwd": str(repo),
                "toolCall": {
                    "id": "t2",
                    "name": "edit_file",
                    "args": {"Path": "services/payments/charge.py"},
                },
            },
            env=internal_env,
            cwd=repo,
        )
        == {}
    )
    assert not (data_dir / "sessions").exists()


async def test_mismatched_realizations_version_fails_open_while_store_guard_holds(
    tmp_path: Path,
) -> None:
    repo, _ = await _publish_temp_git_repo(tmp_path)
    layout = RepoMageLayout(repo)
    payload = json.loads(layout.realizations.read_text(encoding="utf-8"))
    payload["version_id"] = "stale-other-version-id"
    layout.realizations.write_text(json.dumps(payload), encoding="utf-8")

    data_dir = tmp_path / "stale-data"
    env = _clean_env(MAGE_DATA_DIR=str(data_dir))
    sid = "stale-realizations-1"

    start_out = _run_hook_cli(
        "session-start",
        "claude",
        {"session_id": sid, "cwd": str(repo)},
        env=env,
        cwd=repo,
    )
    banner = start_out["hookSpecificOutput"]["additionalContext"]
    assert "Modeled parts: unavailable" in banner
    assert "violated specification verdicts: unavailable" in banner

    assert (
        _run_hook_cli(
            "pre-read",
            "claude",
            {
                "session_id": sid,
                "cwd": str(repo),
                "tool_name": "Read",
                "tool_input": {"file_path": "services/payments/charge.py"},
            },
            env=env,
            cwd=repo,
        )
        == {}
    )
    assert (
        _run_hook_cli(
            "pre-edit",
            "claude",
            {
                "session_id": sid,
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": "services/payments/charge.py"},
            },
            env=env,
            cwd=repo,
        )
        == {}
    )

    # Store guard still hard-denies .mage/ edits even when realizations are unavailable.
    store_deny = _run_hook_cli(
        "pre-edit",
        "claude",
        {
            "session_id": sid,
            "cwd": str(repo),
            "tool_name": "Edit",
            "tool_input": {"file_path": ".mage/realizations.json"},
        },
        env=env,
        cwd=repo,
    )
    assert store_deny["hookSpecificOutput"]["permissionDecision"] == "deny"

    # Invalid glob pattern in matching-version realizations.json fails open and logs to hooks.log.
    meta = json.loads(layout.meta.read_text(encoding="utf-8"))
    layout.realizations.write_text(
        json.dumps(
            {
                "version_id": meta["id"],
                "parts": {
                    "Shop::Broken": {
                        "patterns": ["../outside.py"],
                        "requirements_count": 0,
                        "verification_cases": [],
                        "violated_verdicts": [],
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    broken_edit = _run_hook_cli(
        "pre-edit",
        "claude",
        {
            "session_id": sid,
            "cwd": str(repo),
            "tool_name": "Edit",
            "tool_input": {"file_path": "services/payments/charge.py"},
        },
        env=env,
        cwd=repo,
    )
    assert broken_edit == {}
    hooks_log = data_dir / "logs" / "hooks.log"
    assert hooks_log.is_file()
    assert "invalid realization pattern" in hooks_log.read_text(encoding="utf-8")
