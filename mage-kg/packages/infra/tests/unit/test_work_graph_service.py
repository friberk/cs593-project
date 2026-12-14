"""Unit tests for `mage_infra.mcp.work_graph_service` (`kept_file` confinement wrapper)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path

from mage_core.runfiles import FrozenIndex
from mage_core.sysml import ModelElement, ModelFacts
from mage_infra.mcp.work_graph_service import (
    SLICE_SOURCE_LIMIT,
    load_call_slice,
    load_work_context,
)


def _write_graph(
    graph_file: Path,
    nodes: list[dict[str, object]],
    links: list[dict[str, object]],
) -> None:
    graph_file.parent.mkdir(parents=True, exist_ok=True)
    graph_file.write_text(
        json.dumps({"directed": True, "multigraph": True, "nodes": nodes, "links": links}),
        encoding="utf-8",
    )


def _setup_repo(tmp_path: Path) -> tuple[Path, Path, FrozenIndex, ModelFacts]:
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = tmp_path / "outside_secret.py"
    outside.write_text("SECRET = 'top-secret-outside'\n", encoding="utf-8")

    (repo / ".env").write_text("API_KEY=do-not-leak\n", encoding="utf-8")
    (repo / "services").mkdir()
    pay_py = repo / "services" / "pay.py"
    pay_py.write_text(
        "def charge(amount):\n"
        "    if amount <= 0:\n"
        "        raise ValueError('bad')\n"
        "    return validate(amount)\n\n"
        "def validate(amount):\n"
        "    return amount > 0\n",
        encoding="utf-8",
    )
    bill_py = repo / "services" / "billing.py"
    bill_py.write_text("def issue_invoice():\n    return 'inv'\n", encoding="utf-8")
    ignored_py = repo / "services" / "ignored.py"
    ignored_py.write_text("IGNORED_SECRET = 'unkept'\n", encoding="utf-8")

    # Symlinks: one valid alias to a kept file, two escapes (outside repo and to .env)
    (repo / "services" / "alias.py").symlink_to(bill_py)
    (repo / "services" / "escape.py").symlink_to(outside)
    (repo / "services" / "dotlink.py").symlink_to(repo / ".env")

    graph_file = tmp_path / "run" / "index" / "graph.json"
    report_file = tmp_path / "run" / "overview" / "report.md"
    report_file.parent.mkdir(parents=True, exist_ok=True)
    report_file.write_text("", encoding="utf-8")

    nodes: list[dict[str, object]] = [
        {
            "id": "fn_charge",
            "label": "charge()",
            "source_file": "services/pay.py",
            "source_location": "L1",
            "end_line": 4,
            "exits": [
                {"line": 3, "kind": "throw", "text": "raise ValueError('bad')"},
                {"line": 4, "kind": "return", "text": "return validate(amount)"},
            ],
            "_callable": True,
        },
        {
            "id": "fn_val",
            "label": "validate()",
            "source_file": "services/pay.py",
            "source_location": "L6",
            "end_line": 7,
            "exits": [{"line": 7, "kind": "return", "text": "return amount > 0"}],
            "_callable": True,
        },
        {
            "id": "fn_bill",
            "label": "issue_invoice()",
            "source_file": "services/billing.py",
            "source_location": "L1",
            "end_line": 2,
            "exits": [{"line": 2, "kind": "return", "text": "return 'inv'"}],
            "_callable": True,
        },
        {
            "id": "fn_escape",
            "label": "leak()",
            "source_file": "services/escape.py",
            "source_location": "L1",
            "_callable": True,
        },
        {
            "id": "fn_ignored",
            "label": "hidden()",
            "source_file": "services/ignored.py",
            "source_location": "L1",
            "_callable": True,
        },
        {
            "id": "fn_env",
            "label": "env_val()",
            "source_file": ".env",
            "source_location": "L1",
            "_callable": True,
        },
    ]
    links: list[dict[str, object]] = [
        {
            "source": "fn_charge",
            "target": "fn_val",
            "relation": "calls",
            "confidence": "EXTRACTED",
            "confidence_score": 1.0,
            "source_location": "services/pay.py:4",
        },
        {
            "source": "fn_val",
            "target": "fn_bill",
            "relation": "calls",
            "confidence": "AMBIGUOUS",
            "confidence_score": 0.4,
            "source_location": "services/pay.py:7",
        },
        {
            "source": "fn_charge",
            "target": "fn_escape",
            "relation": "calls",
            "confidence": "EXTRACTED",
            "source_location": "services/pay.py:2",
        },
        {
            "source": "fn_charge",
            "target": "fn_ignored",
            "relation": "calls",
            "confidence": "EXTRACTED",
            "source_location": "services/pay.py:3",
        },
        {
            "source": "fn_charge",
            "target": "fn_env",
            "relation": "calls",
            "confidence": "EXTRACTED",
            "source_location": ".env:1",
        },
    ]
    _write_graph(graph_file, nodes, links)

    # Deliberately include escape.py and dotlink.py in `kept` to verify symlink target confinement
    kept = frozenset(
        {
            "services/pay.py",
            "services/billing.py",
            "services/alias.py",
            "services/escape.py",
            "services/dotlink.py",
        }
    )
    code = frozenset({"services/pay.py", "services/billing.py"})
    digests = {
        path: hashlib.sha256((repo / path).read_bytes()).hexdigest() for path in sorted(kept)
    }
    frozen = FrozenIndex(
        version_label="v1",
        kept=kept,
        code=code,
        graph_file=graph_file,
        report_file=report_file,
        manifest={},
        digests=digests,
    )
    facts = ModelFacts(
        elements=(
            ModelElement(
                "Payments::Payments",
                "part def",
                "Shop/Payments.sysml",
                None,
                None,
                ("services/pay.py",),
                (),
            ),
            ModelElement(
                "Billing::Billing",
                "part def",
                "Shop/Billing.sysml",
                None,
                None,
                ("services/billing.py",),
                (),
            ),
        ),
        libraries=frozenset(),
    )
    return repo, tmp_path, frozen, facts


async def test_load_work_context_serves_kept_files_and_filters_unkept_or_escaped_neighbors(
    tmp_path: Path,
) -> None:
    repo, _, frozen, facts = _setup_repo(tmp_path)

    text = await load_work_context(
        repo, frozen, facts, "services/pay.py#charge", depth=2, include_source=True
    )
    assert "charge()" in text
    assert "validate()" in text
    assert "issue_invoice()" in text  # AMBIGUOUS edge included by default ("all")
    assert "raise ValueError('bad')" in text  # source snippet included for kept file
    # Escaped symlink, unkept file, and dotted file must NEVER appear in edges/output
    assert "leak()" not in text
    assert "services/escape.py" not in text
    assert "hidden()" not in text
    assert "services/ignored.py" not in text
    assert "env_val()" not in text
    assert ".env" not in text


async def test_load_work_context_refuses_dotted_unkept_traversal_and_symlink_escapes(
    tmp_path: Path,
) -> None:
    repo, _, frozen, facts = _setup_repo(tmp_path)

    for bad_target in (
        ".env",
        "../outside_secret.py",
        "services/escape.py",
        "services/escape.py#leak",
        "services/dotlink.py",
        "services/ignored.py",
        "services/ignored.py#hidden",
    ):
        text = await load_work_context(repo, frozen, facts, bad_target, include_source=True)
        assert "top-secret-outside" not in text
        assert "do-not-leak" not in text
        assert "unkept" not in text
        assert "does not serve" in text

    # Valid symlink to a kept file inside repo resolves cleanly
    alias_text = await load_work_context(
        repo, frozen, facts, "services/alias.py#issue_invoice", include_source=True
    )
    assert "issue_invoice()" in alias_text
    assert "return 'inv'" in alias_text


async def test_load_call_slice_attaches_kept_exits_stops_at_part_and_refuses_escapes(
    tmp_path: Path,
) -> None:
    repo, _, frozen, facts = _setup_repo(tmp_path)

    text = await load_call_slice(
        repo,
        frozen,
        facts,
        "charge",
        part="Payments::Payments",
        include_exits=True,
    )
    assert "charge()" in text
    assert "validate()" in text
    assert "raise ValueError('bad')" in text  # AST/regex exit attached from kept file
    assert "issue_invoice()" in text
    assert "Billing::Billing" in text
    assert "leak()" not in text
    assert "hidden()" not in text
    assert "env_val()" not in text

    escaped = await load_call_slice(
        repo,
        frozen,
        facts,
        "services/escape.py#leak",
        part="Payments::Payments",
        include_source=True,
    )
    assert "top-secret-outside" not in escaped
    assert "does not serve" in escaped

    # Symbol-only lookup inside an escaped/unkept file is refused too
    sym_escaped = await load_work_context(repo, frozen, facts, "leak", include_source=True)
    assert "top-secret-outside" not in sym_escaped
    assert "does not serve" in sym_escaped

    # Explicit min_confidence="EXTRACTED" filters out the AMBIGUOUS crossing
    strict_slice = await load_call_slice(
        repo,
        frozen,
        facts,
        "charge",
        part="Payments::Payments",
        min_confidence="EXTRACTED",
    )
    assert "issue_invoice()" not in strict_slice
    assert "Hidden by confidence filter: 1 edge(s)." in strict_slice


async def test_work_graph_snippets_fail_closed_on_missing_digests_and_source_drift(
    tmp_path: Path,
) -> None:
    repo, _, frozen, facts = _setup_repo(tmp_path)

    # Missing digests on FrozenIndex AND missing digests.json sidecar -> source_unavailable
    no_digests = replace(frozen, digests=None)
    ctx_unavail = await load_work_context(
        repo, no_digests, facts, "services/pay.py#charge", include_source=True
    )
    assert "charge()" in ctx_unavail
    assert "source_unavailable" in ctx_unavail
    assert "raise ValueError('bad')" not in ctx_unavail

    # Mutate live bytes on disk -> source_changed on both graph_context and call_slice
    (repo / "services" / "pay.py").write_text(
        "def charge(amount):\n    return 'TAMPERED'\n", encoding="utf-8"
    )
    ctx_changed = await load_work_context(
        repo, frozen, facts, "services/pay.py#charge", include_source=True
    )
    assert "charge()" in ctx_changed
    assert "source_changed" in ctx_changed
    assert "TAMPERED" not in ctx_changed

    slice_changed = await load_call_slice(
        repo,
        frozen,
        facts,
        "charge",
        part="Payments::Payments",
        include_source=True,
    )
    assert "charge()" in slice_changed
    assert "source_changed" in slice_changed
    assert "TAMPERED" not in slice_changed


async def test_work_graph_preserves_deleted_kept_files_and_locations_while_unkept_stripped(
    tmp_path: Path,
) -> None:
    repo, _, frozen, facts = _setup_repo(tmp_path)
    # Add a kept regular file used only as a non-endpoint source_location, then delete it + pay.py
    ghost_loc_file = repo / "services" / "caller_loc.py"
    ghost_loc_file.write_text("def wrapper():\n    return 1\n", encoding="utf-8")
    kept = frozen.kept | {"services/caller_loc.py"}
    code = frozen.code | {"services/caller_loc.py"}
    digests = dict(frozen.digests or {})
    digests["services/caller_loc.py"] = hashlib.sha256(ghost_loc_file.read_bytes()).hexdigest()
    graph_data = json.loads(frozen.graph_file.read_text(encoding="utf-8"))
    graph_data["links"].append(
        {
            "source": "fn_val",
            "target": "fn_bill",
            "relation": "calls",
            "confidence": "EXTRACTED",
            "source_location": "services/caller_loc.py:2",
        }
    )
    frozen.graph_file.write_text(json.dumps(graph_data), encoding="utf-8")
    frozen = replace(frozen, kept=kept, code=code, digests=digests)

    # Delete both kept regular files from disk
    (repo / "services" / "pay.py").unlink()
    ghost_loc_file.unlink()

    # Default include_source=True works without passing include_source explicitly
    ctx = await load_work_context(repo, frozen, facts, "services/pay.py#charge", depth=2)
    assert "charge()" in ctx
    assert "validate()" in ctx
    assert "issue_invoice()" in ctx
    assert "services/caller_loc.py:2" in ctx
    assert ".env:1" not in ctx
    assert "services/ignored.py" not in ctx
    assert "source_unavailable" in ctx

    # part=None with explicit part_files (matching mcp/tools.py:368) preserves deleted entry + edges
    slc = await load_call_slice(
        repo,
        frozen,
        facts,
        "charge",
        part=None,
        part_files=frozenset({"services/pay.py", "services/caller_loc.py"}),
    )
    assert "charge()" in slc
    assert "validate()" in slc
    assert "issue_invoice()" in slc
    assert "services/caller_loc.py:2" in slc
    assert "source_unavailable" in slc


async def test_work_graph_paginates_sources_at_slice_source_limit_without_loss_or_overlap(
    tmp_path: Path,
) -> None:
    import re

    repo = tmp_path / "repo"
    (repo / "services").mkdir(parents=True)
    # Build two functions whose combined source exceeds SLICE_SOURCE_LIMIT (24_000 chars)
    line_a = "    x = '" + ("a" * 80) + "'\n"
    line_b = "    y = '" + ("b" * 80) + "'\n"
    count_a = 180
    count_b = 180
    big_a = "def alpha():\n" + "".join(f"    v{i} = '{'a' * 70}'\n" for i in range(1, count_a + 1))
    big_b = "def beta():\n" + "".join(f"    w{i} = '{'b' * 70}'\n" for i in range(1, count_b + 1))
    del line_a, line_b
    (repo / "services" / "a.py").write_text(big_a, encoding="utf-8")
    (repo / "services" / "b.py").write_text(big_b, encoding="utf-8")
    graph_file = tmp_path / "run" / "index" / "graph.json"
    _write_graph(
        graph_file,
        [
            {
                "id": "fn_a",
                "label": "alpha()",
                "source_file": "services/a.py",
                "source_location": "L1",
                "end_line": count_a + 1,
                "_callable": True,
            },
            {
                "id": "fn_b",
                "label": "beta()",
                "source_file": "services/b.py",
                "source_location": "L1",
                "end_line": count_b + 1,
                "_callable": True,
            },
        ],
        [
            {
                "source": "fn_a",
                "target": "fn_b",
                "relation": "calls",
                "confidence": "EXTRACTED",
                "source_location": "services/a.py:2",
            }
        ],
    )
    kept = frozenset({"services/a.py", "services/b.py"})
    digests = {p: hashlib.sha256((repo / p).read_bytes()).hexdigest() for p in sorted(kept)}
    frozen = FrozenIndex(
        version_label="v1",
        kept=kept,
        code=kept,
        graph_file=graph_file,
        report_file=tmp_path / "report.md",
        manifest={},
        digests=digests,
    )

    pages: list[str] = []
    cursor: str | None = None
    for _ in range(10):
        page = await load_call_slice(
            repo,
            frozen,
            None,
            "alpha()",
            part_files=kept,
            cursor=cursor,
        )
        pages.append(page)
        matched = re.search(r"cursor='([^']+)'", page)
        if matched is None:
            break
        cursor = matched.group(1)

    assert len(pages) >= 2
    assert SLICE_SOURCE_LIMIT == 24_000
    combined = "\n".join(pages)
    for i in range(1, count_a + 1):
        assert combined.count(f"v{i} = ") == 1
    for i in range(1, count_b + 1):
        assert combined.count(f"w{i} = ") == 1

    # Graph context cursor pagination works identically
    ctx_page1 = await load_work_context(repo, frozen, None, "services/a.py#alpha()", depth=1)
    ctx_cur = re.search(r"cursor='([^']+)'", ctx_page1)
    assert ctx_cur is not None
    ctx_page2 = await load_work_context(
        repo, frozen, None, "services/a.py#alpha()", depth=1, cursor=ctx_cur.group(1)
    )
    assert "beta()" in ctx_page1 or "beta()" in ctx_page2
    assert f"w{count_b} = " in (ctx_page1 + ctx_page2)
