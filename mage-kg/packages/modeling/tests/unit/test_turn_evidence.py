"""Unit tests for `Evidence.evidence(..., section=...)` filtering and cap-lifting."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path

from mage_core.index.graph import CodeGraph, GraphNode, GraphRelation, NodeExit, NodeObservation
from mage_core.runfiles import FileNodes, RelationExample
from mage_core.sysml import SysmlDocument
from mage_core.testing.clock import FakeClock
from mage_core.testing.disk import FakeDisk
from mage_core.testing.index.excerpt import FakeFileReader
from mage_core.testing.runfiles import FakeRunFiles
from mage_core.testing.specs import FakeSpecChecker
from mage_core.testing.sysml import FakeSysmlTool
from mage_modeling.derivation.spec_readings import SpecChecks
from mage_modeling.derivation.turn_evidence import Evidence
from mage_modeling.evidence import (
    BOUNDARY_TITLE,
    DOCUMENTS_TITLE,
    EXITS_TITLE,
    FOLDER_EXAMPLES,
    FOLDERS_TITLE,
    MAX_COMMUNITY_FILES,
    MAX_CYCLES,
    MAX_DOCUMENTS,
    MAX_EXIT_TEXT,
    MAX_EXIT_WAYS,
    MAX_FOLDER_PAIRS,
    MAX_OBSERVATIONS,
    MAX_PIECE_PAIRS,
    MAX_SHAPE_COMMUNITIES,
    MAX_SPEC_CALLS,
    OBSERVATIONS_TITLE,
    OWED_EXITS_TITLE,
    PIECES_TITLE,
    SHAPE_TITLE,
    SPECIFICATION_TITLE,
    WAYS_IN_TITLE,
    RenderedEvidence,
)
from mage_modeling.library import MAGE_FILE, MAGE_SYSML
from mage_modeling.recipe import EvidenceKind, PartRef, Turn
from mage_modeling.specs.checked import FAST
from pydantic import BaseModel


class _DummyResult(BaseModel):
    summary: str


def _turn(evidence: tuple[EvidenceKind, ...], *, ties: bool = False) -> Turn:
    return Turn(
        instructions="Model.",
        rubric="Good.",
        result_type=_DummyResult,
        writable=lambda part: (f"/{part.file}",),
        message=lambda part, facts, instr: "",
        evidence=evidence,
        ties=ties,
    )


def _harness(
    tmp_path: Path,
    *,
    kept: list[str] | None = None,
    code: list[str] | None = None,
    tests: list[str] | None = None,
    relations: list[RelationExample] | None = None,
    nodes: list[FileNodes] | None = None,
    uses: list[tuple[str, str]] | None = None,
    graph: CodeGraph | None = None,
    repo_files: dict[str, str] | None = None,
    model_docs: list[SysmlDocument] | None = None,
) -> tuple[Evidence, FakeRunFiles, FakeDisk, Path]:
    disk = FakeDisk(FakeClock(datetime(2026, 1, 1, tzinfo=UTC)))
    repo_folder = "/repo"
    digests: dict[str, str] = {}
    for rel_path in kept or ():
        if rel_path not in (repo_files or {}):
            disk.write(f"{repo_folder}/{rel_path}", b"")
            digests[rel_path] = hashlib.sha256(b"").hexdigest()
    for rel_path, content in (repo_files or {}).items():
        raw = content.encode("utf-8")
        disk.write(f"{repo_folder}/{rel_path}", raw)
        digests[rel_path] = hashlib.sha256(raw).hexdigest()
    files = FakeRunFiles(
        tmp_path / "runfiles",
        kept=kept or (),
        code=code or (),
        tests=tests or (),
        relations=relations or (),
        nodes=nodes or (),
        uses=uses or (),
        graph=graph,
        digests=digests,
    )
    checkout = tmp_path / "checkout"
    checkout.mkdir(parents=True, exist_ok=True)
    docs = [SysmlDocument(MAGE_FILE, MAGE_SYSML), *(model_docs or [])]
    for doc in docs:
        target = checkout / doc.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(doc.text, encoding="utf-8")
    reader = FakeFileReader(disk)
    sysml = FakeSysmlTool()
    spec_checks = SpecChecks(FakeSpecChecker(), files, reader, FAST)
    return Evidence(files, reader, sysml, spec_checks), files, disk, checkout


def _call(src_file: str, src_sym: str, dst_file: str, dst_sym: str) -> RelationExample:
    return RelationExample(src_file, src_sym, "calls", dst_file, dst_sym)


async def test_evidence_section_none_preserves_full_output_and_section_filters_cleanly(
    tmp_path: Path,
) -> None:
    model_docs = [
        SysmlDocument(
            "Shop.sysml",
            "package Shop {\n  part def Shop {\n"
            "    part pay : Payments::Payments;\n    part bill : Billing::Billing;\n  }\n}\n",
        ),
        SysmlDocument(
            "Shop/Payments.sysml",
            "package Payments {\n  part def Payments {\n"
            '    @Mage::Realization { path = "services/pay/**"; }\n  }\n}\n',
        ),
        SysmlDocument(
            "Shop/Billing.sysml",
            "package Billing {\n  part def Billing {\n"
            '    @Mage::Realization { path = "services/bill/**"; }\n  }\n}\n',
        ),
    ]
    rels = [
        _call("services/pay/a.py", f"f{i}()", "services/bill/b.py", f"g{i}()") for i in range(15)
    ]
    ev, files, _, checkout = _harness(
        tmp_path,
        kept=["services/pay/a.py", "services/bill/b.py"],
        code=["services/pay/a.py", "services/bill/b.py"],
        relations=rels,
        model_docs=model_docs,
    )
    frozen = await files.freeze("repo1", "run1")
    turn = _turn(("boundary", "pieces", "owed exits"))
    part = PartRef("Shop/Payments", "Shop/Payments.sysml", is_root=False)

    full = await ev.rendered(turn, part, frozen, "/repo", checkout)
    assert isinstance(full, RenderedEvidence)
    assert await ev.evidence(turn, part, frozen, "/repo", checkout) == full.text
    assert BOUNDARY_TITLE in full.text
    assert PIECES_TITLE in full.text
    assert OWED_EXITS_TITLE in full.text
    assert full.caps_hit.get("MAX_USED") == 1

    only_boundary = await ev.rendered(turn, part, frozen, "/repo", checkout, section="boundary")
    assert BOUNDARY_TITLE in only_boundary.text
    assert PIECES_TITLE not in only_boundary.text
    assert OWED_EXITS_TITLE not in only_boundary.text
    # Cap on MAX_USED (10) lifted when section is explicitly requested
    assert "MAX_USED" not in only_boundary.caps_hit
    assert "g14()" in only_boundary.text


async def test_evidence_section_validates_unknown_and_disallowed_sections(tmp_path: Path) -> None:
    model_docs = [
        SysmlDocument(
            "Shop.sysml",
            "package Shop {\n  part def Shop {}\n}\n",
        )
    ]
    ev, files, _, checkout = _harness(
        tmp_path,
        kept=["a/f.py", "b/g.py"],
        code=["a/f.py", "b/g.py"],
        relations=[_call("a/f.py", "f()", "b/g.py", "g()")],
        model_docs=model_docs,
    )
    frozen = await files.freeze("repo1", "run1")
    root_turn = _turn(("folders", "shape", "boundary"))
    root_part = PartRef("", "", is_root=True)

    bad = await ev.evidence(root_turn, root_part, frozen, "/repo", checkout, section="bogus")
    assert "bogus" in bad
    assert "folders" in bad
    assert "shape" in bad
    assert "all" in bad
    # boundary is skipped at root, so it is NOT offered as a valid section at root
    assert "boundary" not in bad

    root_boundary = await ev.evidence(
        root_turn, root_part, frozen, "/repo", checkout, section="boundary"
    )
    assert "boundary" in root_boundary
    assert "folders" in root_boundary


async def test_evidence_section_lifts_folders_pieces_documents_observations_and_shape_caps(
    tmp_path: Path,
) -> None:
    # Build > MAX_FOLDER_PAIRS folder pairs and > FOLDER_EXAMPLES calls in first pair
    rels: list[RelationExample] = [
        _call("f00/a.py", f"a{i}()", "f01/b.py", f"b{i}()") for i in range(FOLDER_EXAMPLES + 2)
    ]
    code_files = ["f00/a.py", "f01/b.py"]
    for i in range(2, MAX_FOLDER_PAIRS + 3):
        one = f"f{i:02d}/a.py"
        other = f"g{i:02d}/b.py"
        code_files.extend([one, other])
        rels.append(_call(one, "a()", other, "b()"))

    # Add > MAX_DOCUMENTS docs
    docs = [f"docs/doc_{i:03d}.md" for i in range(MAX_DOCUMENTS + 3)]

    # Add > MAX_OBSERVATIONS assertions in a test file
    test_file = "tests/test_many.py"
    test_lines = ["def test_many():\n"] + [
        f"    assert val == {i}\n" for i in range(MAX_OBSERVATIONS + 5)
    ]
    test_src = "".join(test_lines)
    graph = CodeGraph(
        nodes=(
            GraphNode(
                "fn_test",
                "test_many()",
                "function",
                "python",
                test_file,
                1,
                end_line=MAX_OBSERVATIONS + 6,
                observations=tuple(
                    NodeObservation(i + 2, "assert", f"assert val == {i}")
                    for i in range(MAX_OBSERVATIONS + 5)
                ),
            ),
        ),
        relations=(),
    )

    # Shape caps: > MAX_SHAPE_FILES, > MAX_SHAPE_COMMUNITIES, > MAX_COMMUNITY_FILES, > MAX_CYCLES
    shape_nodes: list[FileNodes] = []
    for idx, f in enumerate(code_files):
        comms: list[int] = []
        if idx < MAX_COMMUNITY_FILES + 2:
            comms.append(0)
        if idx in (0, 1):
            comms.extend(range(1, MAX_SHAPE_COMMUNITIES + 2))
        shape_nodes.append(FileNodes(f, (("function", 1),), tuple(sorted(comms))))
    uses: list[tuple[str, str]] = []
    for c in range(MAX_CYCLES + 2):
        a, b = f"f{c:02d}/a.py", f"g{c:02d}/b.py"
        if a in code_files and b in code_files:
            uses.extend([(a, b), (b, a)])

    # Pieces caps: > MAX_PIECE_PAIRS pieces under Shop/
    piece_docs: list[SysmlDocument] = []
    piece_usages: list[str] = []
    for i in range(MAX_PIECE_PAIRS + 2):
        piece_usages.append(f"    part p{i:02d} : P{i:02d}::P{i:02d};")
        piece_docs.append(
            SysmlDocument(
                f"Shop/P{i:02d}.sysml",
                f"package P{i:02d} {{\n"
                f"  part def P{i:02d} {{\n"
                f'    @Mage::Realization {{ path = "f{i:02d}/**"; }}\n'
                f"  }}\n"
                f"}}\n",
            )
        )
        if i >= 1:
            rels.append(_call("f00/a.py", "a()", f"f{i:02d}/a.py", "a()"))

    shop_sysml = "package Shop {\n  part def Shop {\n" + "\n".join(piece_usages) + "\n  }\n}\n"
    ev, files, _, checkout = _harness(
        tmp_path,
        kept=[*code_files, *docs, test_file],
        code=[*code_files, test_file],
        tests=[test_file],
        relations=rels,
        nodes=shape_nodes,
        uses=uses,
        graph=graph,
        repo_files={test_file: test_src},
        model_docs=[SysmlDocument("Shop.sysml", shop_sysml), *piece_docs],
    )
    frozen = await files.freeze("repo1", "run1")
    root_part = PartRef("", "", is_root=True)
    turn = _turn(("folders", "shape", "pieces", "documents", "observations"))

    # Capped baseline fires caps
    capped = await ev.rendered(turn, root_part, frozen, "/repo", checkout)
    fired = capped.caps_hit
    assert "MAX_FOLDER_PAIRS" in fired
    assert "MAX_PIECE_PAIRS" in fired
    assert "MAX_DOCUMENTS" in fired
    assert "MAX_OBSERVATIONS" in fired
    assert "MAX_SHAPE_FILES" in fired

    # Uncapped per-section calls lift caps
    folders_uncapped = await ev.rendered(
        turn, root_part, frozen, "/repo", checkout, section="folders"
    )
    assert FOLDERS_TITLE in folders_uncapped.text
    assert folders_uncapped.caps_hit == {}
    assert f"g{MAX_FOLDER_PAIRS + 2:02d}" in folders_uncapped.text

    pieces_uncapped = await ev.rendered(
        turn, root_part, frozen, "/repo", checkout, section="pieces"
    )
    assert PIECES_TITLE in pieces_uncapped.text
    assert pieces_uncapped.caps_hit == {}
    assert f"P{MAX_PIECE_PAIRS + 1:02d}" in pieces_uncapped.text

    docs_uncapped = await ev.rendered(
        turn, root_part, frozen, "/repo", checkout, section="documents"
    )
    assert DOCUMENTS_TITLE in docs_uncapped.text
    assert docs_uncapped.caps_hit == {}
    assert f"docs/doc_{MAX_DOCUMENTS + 2:03d}.md" in docs_uncapped.text

    obs_uncapped = await ev.rendered(
        turn, root_part, frozen, "/repo", checkout, section="observations"
    )
    assert OBSERVATIONS_TITLE in obs_uncapped.text
    assert obs_uncapped.caps_hit == {}
    assert f"assert val == {MAX_OBSERVATIONS + 4}" in obs_uncapped.text

    shape_uncapped = await ev.rendered(turn, root_part, frozen, "/repo", checkout, section="shape")
    assert SHAPE_TITLE in shape_uncapped.text
    assert shape_uncapped.caps_hit == {}

    all_uncapped = await ev.rendered(turn, root_part, frozen, "/repo", checkout, section="all")
    assert all_uncapped.caps_hit == {}
    assert FOLDERS_TITLE in all_uncapped.text
    assert SHAPE_TITLE in all_uncapped.text
    assert PIECES_TITLE in all_uncapped.text
    assert DOCUMENTS_TITLE in all_uncapped.text
    assert OBSERVATIONS_TITLE in all_uncapped.text


async def test_evidence_section_lifts_exits_owed_exits_and_specification_caps(
    tmp_path: Path,
) -> None:
    # Build > MAX_EXIT_WAYS functions, one with > MAX_EXIT_TEXT line, and > MAX_SPEC_CALLS calls
    from mage_modeling.derivation import turn_evidence as turn_evidence_mod

    assert not hasattr(turn_evidence_mod, "_render_specification_uncapped")
    nodes: list[GraphNode] = []
    rels: list[GraphRelation] = []
    long_expr = "x" * (MAX_EXIT_TEXT + 10)
    a_lines: list[str] = []
    b_lines: list[str] = []
    line_a = 1
    num_a = MAX_EXIT_WAYS + 2
    for i in range(num_a):
        fn_a = f"fn_a_{i:02d}"
        ret_expr = long_expr if i == 0 else str(i)
        nodes.append(
            GraphNode(
                f"a_{i}",
                f"{fn_a}()",
                "function",
                "python",
                "services/pay/a.py",
                line_a,
                end_line=line_a + 3,
                exits=(
                    NodeExit(line_a + 2, "return", f"return {ret_expr}"),
                    NodeExit(line_a + 3, "throw", "raise ValueError('bad')"),
                ),
            )
        )
        a_lines.extend(
            [
                f"def {fn_a}(x):\n",
                "    if x:\n",
                f"        return {ret_expr}\n",
                "    raise ValueError('bad')\n",
            ]
        )
        line_a += 4
    line_b = 1
    for i in range(MAX_SPEC_CALLS + 3):
        fn_b = f"fn_b_{i:02d}"
        nodes.append(
            GraphNode(
                f"b_{i}",
                f"{fn_b}()",
                "function",
                "python",
                "services/pay/b.py",
                line_b,
                end_line=line_b + 1,
                exits=(NodeExit(line_b + 1, "return", "return 1"),),
            )
        )
        b_lines.extend([f"def {fn_b}():\n", "    return 1\n"])
        line_b += 2
        rels.append(GraphRelation(f"a_{i % num_a}", f"b_{i}", "calls", confidence="EXTRACTED"))

    assert len(nodes) > MAX_EXIT_WAYS
    graph = CodeGraph(nodes=tuple(nodes), relations=tuple(rels))
    model_docs = [
        SysmlDocument(
            "Shop.sysml",
            "package Shop {\n  part def Shop {\n    part pay : Payments::Payments;\n  }\n}\n",
        ),
        SysmlDocument(
            "Shop/Payments.sysml",
            "package Payments {\n  part def Payments {\n"
            '    @Mage::Realization { path = "services/pay/**"; }\n  }\n}\n',
        ),
    ]
    ev, files, _, checkout = _harness(
        tmp_path,
        kept=["services/pay/a.py", "services/pay/b.py"],
        code=["services/pay/a.py", "services/pay/b.py"],
        graph=graph,
        repo_files={
            "services/pay/a.py": "".join(a_lines),
            "services/pay/b.py": "".join(b_lines),
        },
        model_docs=model_docs,
    )
    frozen = await files.freeze("repo1", "run1")
    part = PartRef("Shop/Payments", "Shop/Payments.sysml", is_root=False)
    turn = _turn(("specification", "exits", "owed exits"))

    capped = await ev.rendered(turn, part, frozen, "/repo", checkout)
    fired = capped.caps_hit
    assert "MAX_SPEC_SYMBOLS" not in fired
    assert "MAX_SPEC_CALLS" in fired
    assert "MAX_EXIT_WAYS" in fired
    assert "MAX_EXIT_TEXT" in fired

    spec_uncapped = await ev.rendered(
        turn, part, frozen, "/repo", checkout, section="specification"
    )
    assert SPECIFICATION_TITLE in spec_uncapped.text
    assert EXITS_TITLE not in spec_uncapped.text
    assert spec_uncapped.caps_hit == {}
    assert f"fn_b_{MAX_SPEC_CALLS + 2:02d}" in spec_uncapped.text

    exits_uncapped = await ev.rendered(turn, part, frozen, "/repo", checkout, section="exits")
    assert EXITS_TITLE in exits_uncapped.text
    assert exits_uncapped.caps_hit == {}
    assert long_expr in exits_uncapped.text
    assert f"fn_a_{MAX_EXIT_WAYS + 1:02d}" in exits_uncapped.text

    owed_uncapped = await ev.rendered(turn, part, frozen, "/repo", checkout, section="owed exits")
    assert OWED_EXITS_TITLE in owed_uncapped.text
    assert owed_uncapped.caps_hit == {}
    assert long_expr in owed_uncapped.text
    assert f"fn_a_{MAX_EXIT_WAYS + 1:02d}" in owed_uncapped.text


async def test_evidence_section_normalizes_case_and_underscores_for_ways_in(
    tmp_path: Path,
) -> None:
    model_docs = [
        SysmlDocument(
            "Shop.sysml",
            "package Shop {\n  part def Shop {}\n  action def PlaceOrder {}\n}\n",
        )
    ]
    ev, files, _, checkout = _harness(tmp_path, model_docs=model_docs)
    frozen = await files.freeze("repo1", "run1")
    part = PartRef("", "", is_root=True)
    turn = _turn(("ways in",))

    ways_text = await ev.evidence(turn, part, frozen, "/repo", checkout, section="ways_in")
    assert WAYS_IN_TITLE in ways_text
    assert "Shop::PlaceOrder" in ways_text
