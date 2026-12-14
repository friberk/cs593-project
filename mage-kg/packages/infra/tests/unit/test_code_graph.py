"""Unit tests for neutral `mage_infra.code_graph`: path confinement, `digests.json` loading,
`verify_kept_source` vs `verify_digest_entry`, verified node snippets, and import neutrality."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import tomllib
from dataclasses import replace
from pathlib import Path

import pytest
from mage_core.index.graph import GraphNode, LoadedGraph
from mage_core.index.model import VersionLabel
from mage_core.testing.agents import a_request
from mage_infra.code_graph import (
    SourceCheckResult,
    code_path,
    dotted,
    kept_file,
    load_frozen_digests,
    verified_node_snippet,
    verify_digest_entry,
    verify_kept_source,
)

_ROOT = Path(__file__).resolve().parents[4]
_CODE_GRAPH_SRC = _ROOT / "packages" / "infra" / "src" / "mage_infra" / "code_graph.py"
_PYPROJECT = _ROOT / "pyproject.toml"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_dotted_identifies_any_dot_prefixed_segment() -> None:
    assert dotted(".env")
    assert dotted(".github/ci.yml")
    assert dotted("services/.hidden/key.py")
    assert dotted("/.git")
    assert not dotted("services/billing.py")
    assert not dotted("./services/billing.py")
    assert not dotted("")


def test_code_path_normalizes_all_cited_spellings(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    billing = repo / "services" / "billing.py"

    assert code_path("services/billing.py", repo) == "services/billing.py"
    assert code_path("./services/billing.py", repo) == "services/billing.py"
    assert code_path("/services/billing.py", repo) == "services/billing.py"
    assert code_path("/repo/services/billing.py", repo) == "services/billing.py"
    assert code_path("`services/billing.py:10-20`", repo) == "services/billing.py"
    assert code_path(f"{billing}:12", repo) == "services/billing.py"

    linked = tmp_path / "linked-repo"
    linked.symlink_to(repo, target_is_directory=True)
    assert code_path(str(linked / "services" / "billing.py"), repo) == "services/billing.py"


def test_kept_file_supports_request_and_repo_overloads_and_refuses_escapes(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "services").mkdir(parents=True)
    billing = repo / "services" / "billing.py"
    billing.write_text("def bill():\n    return 1\n", encoding="utf-8")
    (repo / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (repo / "services" / "ignored.py").write_text("x = 1\n", encoding="utf-8")
    outside = tmp_path / "outside.py"
    outside.write_text("outside = True\n", encoding="utf-8")
    (repo / "services" / "escape.py").symlink_to(outside)
    (repo / "services" / "dotlink.py").symlink_to(repo / ".env")
    (repo / "services" / "alias.py").symlink_to("billing.py")

    kept = frozenset(
        {"services/billing.py", "services/escape.py", "services/dotlink.py", "services/alias.py"}
    )
    assert kept_file(repo, kept, "services/billing.py") == billing.resolve()
    assert kept_file(repo, kept, "./services/billing.py") == billing.resolve()
    assert kept_file(repo, kept, "/services/billing.py") == billing.resolve()
    assert kept_file(repo, kept, str(billing)) == billing.resolve()
    assert kept_file(repo, kept, "services/alias.py") == billing.resolve()
    assert kept_file(repo, kept, "services/ignored.py") is None
    assert kept_file(repo, kept, ".env") is None
    assert kept_file(repo, kept, "../outside.py") is None
    assert kept_file(repo, kept, "services/escape.py") is None
    assert kept_file(repo, kept, "services/dotlink.py") is None

    req = replace(a_request(tmp_path, message_id="m"), repository=repo, kept=kept)
    assert kept_file(req, "services/billing.py") == billing.resolve()
    assert kept_file(req, "services/escape.py") is None


def test_verify_kept_source_distinguishes_ok_changed_unavailable_and_dotted_refusal(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    (repo / "services").mkdir(parents=True)
    (repo / ".github").mkdir(parents=True)
    billing = repo / "services" / "billing.py"
    ci_yml = repo / ".github" / "ci.yml"
    billing_bytes = b"def bill():\n    return 1\n"
    ci_bytes = b"name: ci\n"
    billing.write_bytes(billing_bytes)
    ci_yml.write_bytes(ci_bytes)

    outside = tmp_path / "outside.py"
    outside.write_text("SECRET = 1\n", encoding="utf-8")
    (repo / "services" / "escape.py").symlink_to(outside)
    (repo / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (repo / "services" / "dotlink.py").symlink_to(repo / ".env")

    kept = frozenset(
        {
            "services/billing.py",
            ".github/ci.yml",
            "services/escape.py",
            "services/dotlink.py",
        }
    )
    digests = {
        "services/billing.py": _sha256(billing_bytes),
        ".github/ci.yml": _sha256(ci_bytes),
        "services/escape.py": _sha256(b"SECRET = 1\n"),
        "services/dotlink.py": _sha256(b"SECRET=1\n"),
    }

    ok = verify_kept_source(repo, kept, digests, "./services/billing.py")
    assert ok == SourceCheckResult(
        status="ok",
        path="services/billing.py",
        text="def bill():\n    return 1\n",
        lines=("def bill():", "    return 1"),
    )

    # Policy refusal: dotted paths (even in kept + digests) are refused by verify_kept_source
    assert verify_kept_source(repo, kept, digests, ".github/ci.yml").status == "source_unavailable"
    assert (
        verify_kept_source(repo, kept, digests, "services/dotlink.py").status
        == "source_unavailable"
    )
    assert (
        verify_kept_source(repo, kept, digests, "services/escape.py").status == "source_unavailable"
    )
    assert (
        verify_kept_source(repo, kept, digests, "services/unkept.py").status == "source_unavailable"
    )
    assert (
        verify_kept_source(repo, kept, None, "services/billing.py").status == "source_unavailable"
    )
    assert verify_kept_source(repo, kept, {}, "services/billing.py").status == "source_unavailable"

    # Live bytes changed -> source_changed
    billing.write_bytes(b"def bill():\n    return 2\n")
    changed = verify_kept_source(repo, kept, digests, "services/billing.py")
    assert changed.status == "source_changed"
    assert changed.text is None
    assert changed.lines == ()


def test_verify_digest_entry_verifies_dotted_kept_files_and_enforces_root_confinement(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    (repo / ".github").mkdir(parents=True)
    (repo / "services").mkdir(parents=True)

    ci_yml = repo / ".github" / "ci.yml"
    contrib = repo / ".github" / "CONTRIBUTING.md"
    billing = repo / "services" / "billing.py"
    ci_bytes = b"name: ci\non: [push]\n"
    contrib_bytes = b"# Contributing\n"
    billing_bytes = b"ok \xff end\n"
    ci_yml.write_bytes(ci_bytes)
    contrib.write_bytes(contrib_bytes)
    billing.write_bytes(billing_bytes)

    outside = tmp_path / "outside.py"
    outside.write_text("SECRET = 1\n", encoding="utf-8")
    (repo / "services" / "escape.py").symlink_to(outside)

    digests = {
        ".github/ci.yml": _sha256(ci_bytes),
        ".github/CONTRIBUTING.md": _sha256(contrib_bytes),
        "services/billing.py": _sha256(billing_bytes),
        "services/escape.py": _sha256(b"SECRET = 1\n"),
        "services": _sha256(b""),  # directory entry must never pass S_ISREG
    }

    # Dotted paths verify cleanly when present in digests without kept_file's dotted exclusion
    ci_res = verify_digest_entry(repo, digests, ".github/ci.yml")
    assert ci_res == SourceCheckResult(
        status="ok",
        path=".github/ci.yml",
        text="name: ci\non: [push]\n",
        lines=("name: ci", "on: [push]"),
    )
    contrib_res = verify_digest_entry(repo, digests, "./.github/CONTRIBUTING.md")
    assert contrib_res.status == "ok"
    assert contrib_res.text == "# Contributing\n"

    # Non-UTF-8 bytes decode with replacement from the exact single-read hashed bytes
    billing_res = verify_digest_entry(repo, digests, "services/billing.py")
    assert billing_res.status == "ok"
    assert billing_res.text == "ok \ufffd end\n"

    # Digest mismatch -> source_changed
    ci_yml.write_bytes(b"name: tampered\n")
    changed = verify_digest_entry(repo, digests, ".github/ci.yml")
    assert changed.status == "source_changed"
    assert changed.text is None

    # Security / availability failures -> source_unavailable
    assert verify_digest_entry(repo, None, ".github/CONTRIBUTING.md").status == "source_unavailable"
    assert verify_digest_entry(repo, digests, "services/missing.py").status == "source_unavailable"
    assert verify_digest_entry(repo, digests, "services/escape.py").status == "source_unavailable"
    assert verify_digest_entry(repo, digests, "../outside.py").status == "source_unavailable"
    assert verify_digest_entry(repo, digests, "/etc/passwd").status == "source_unavailable"
    assert (
        verify_digest_entry(repo, digests, str(contrib)).status == "source_unavailable"
    )  # absolute paths refused like FsFileReader
    assert verify_digest_entry(repo, digests, "services").status == "source_unavailable"
    assert verify_digest_entry(repo, digests, "").status == "source_unavailable"
    assert verify_digest_entry(repo, digests, "services\x00.py").status == "source_unavailable"

    if hasattr(os, "mkfifo"):
        fifo = repo / "services" / "pipe"
        os.mkfifo(fifo)
        digests_with_fifo = digests | {"services/pipe": _sha256(b"")}
        assert (
            verify_digest_entry(repo, digests_with_fifo, "services/pipe").status
            == "source_unavailable"
        )


def test_load_frozen_digests_loads_valid_sidecar_and_fails_closed_when_missing_or_invalid(
    tmp_path: Path,
) -> None:
    index_dir = tmp_path / "run" / "index"
    index_dir.mkdir(parents=True)
    graph_file = index_dir / "graph.json"
    graph_file.write_text("{}", encoding="utf-8")

    # Missing digests.json -> fails closed (None)
    assert load_frozen_digests(graph_file) is None

    # Invalid JSON -> fails closed (None)
    digests_file = index_dir / "digests.json"
    digests_file.write_text("{broken", encoding="utf-8")
    assert load_frozen_digests(graph_file) is None

    # Non-dict JSON -> fails closed (None)
    digests_file.write_text('["a.py"]', encoding="utf-8")
    assert load_frozen_digests(graph_file) is None

    # Non-string value -> fails closed (None)
    digests_file.write_text('{"a.py": 123}', encoding="utf-8")
    assert load_frozen_digests(graph_file) is None

    # Valid sidecar loads cleanly and ignores caller mutation of returned dict
    payload = {"services/a.py": "abc123", ".github/ci.yml": "def456"}
    raw = json.dumps(payload, sort_keys=True).encode("utf-8")
    digests_file.write_bytes(raw)
    loaded = load_frozen_digests(graph_file)
    assert loaded == payload
    assert loaded is not None
    loaded["services/a.py"] = "mutated"
    assert load_frozen_digests(graph_file) == payload

    # expected_sha256 mismatch fails closed, matching sha succeeds
    assert load_frozen_digests(graph_file, expected_sha256="0" * 64) is None
    assert load_frozen_digests(graph_file, expected_sha256=_sha256(raw)) == payload

    # Deleting digests.json later fails closed cleanly (no stale cache hit)
    digests_file.unlink()
    assert load_frozen_digests(graph_file) is None


def test_verified_node_snippet_serves_verified_lines_and_reports_drift_or_unavailable(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    (repo / "services").mkdir(parents=True)
    pay = repo / "services" / "pay.py"
    code = b"def charge(x):\n    return x + 1\n\ndef other():\n    return 0\n"
    pay.write_bytes(code)
    kept = frozenset({"services/pay.py"})
    digests = {"services/pay.py": _sha256(code)}
    graph = LoadedGraph(
        VersionLabel("v1"),
        nodes=(
            GraphNode("fn_charge", "charge()", "function", "python", "services/pay.py", 1, 2),
            GraphNode("fn_other", "other()", "function", "python", "services/pay.py", 4, 5),
        ),
        relations=(),
    )

    sym = verified_node_snippet(
        repo, kept, digests, graph, "fn_charge", "services/pay.py", is_file=False
    )
    assert sym is not None
    assert sym.startswith("Source (services/pay.py:1-2):\n")
    assert "1\tdef charge(x):" in sym
    assert "2\t    return x + 1" in sym
    assert "other()" not in sym

    whole = verified_node_snippet(
        repo, kept, digests, graph, "fn_charge", "services/pay.py", is_file=True, max_chars=25
    )
    assert whole is not None
    assert "... (truncated)" in whole

    # Missing digests -> source_unavailable (never reads unverified live bytes)
    unavail = verified_node_snippet(
        repo, kept, None, graph, "fn_charge", "services/pay.py", is_file=False
    )
    assert unavail is not None
    assert "source_unavailable" in unavail
    assert "def charge" not in unavail

    # Mutated file -> source_changed (never serves changed live bytes)
    pay.write_bytes(b"def charge(x):\n    return 999\n")
    changed = verified_node_snippet(
        repo, kept, digests, graph, "fn_charge", "services/pay.py", is_file=False
    )
    assert changed is not None
    assert "source_changed" in changed
    assert "999" not in changed


def test_code_graph_is_strictly_neutral_and_import_linter_contract_is_declared() -> None:
    tree = ast.parse(_CODE_GRAPH_SRC.read_text(encoding="utf-8"), filename=str(_CODE_GRAPH_SRC))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.add(node.module)

    forbidden = [
        name
        for name in imported
        if name == "mage_infra.agents"
        or name.startswith("mage_infra.agents.")
        or name == "mage_infra.mcp"
        or name.startswith("mage_infra.mcp.")
    ]
    assert forbidden == []

    config = tomllib.loads(_PYPROJECT.read_text(encoding="utf-8"))
    contracts = config["tool"]["importlinter"]["contracts"]
    neutral = [
        c
        for c in contracts
        if c.get("type") == "forbidden"
        and c.get("source_modules") == ["mage_infra.code_graph"]
        and set(c.get("forbidden_modules", [])) == {"mage_infra.agents", "mage_infra.mcp"}
    ]
    assert len(neutral) == 1
    assert any(c.get("name") == "The agents never import the MCP server" for c in contracts)


@pytest.mark.parametrize("bad_rel", [".", "..", "../x", "/abs/x", "a/../../x"])
def test_verify_digest_entry_rejects_traversal_and_invalid_paths(
    tmp_path: Path, bad_rel: str
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    assert verify_digest_entry(repo, {bad_rel: "0" * 64}, bad_rel).status == "source_unavailable"
