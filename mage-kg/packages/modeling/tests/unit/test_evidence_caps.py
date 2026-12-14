"""Tests for structured prose evidence cap recording (`evidence` and `crossings`)."""

from mage_core.runfiles import (
    MAX_EXAMPLES,
    Crossing,
    FileNodes,
    RelationExample,
    fold_crossings,
    fold_relations,
)
from mage_core.sysml import ModelElement, ModelFacts, SysmlDocument
from mage_modeling.crossings import MAX_USED, PartCrossings, render_crossings
from mage_modeling.evidence import (
    FOLDER_EXAMPLES,
    MAX_COMMUNITY_FILES,
    MAX_CYCLES,
    MAX_DOCUMENTS,
    MAX_EXIT_TEXT,
    MAX_EXIT_WAYS,
    MAX_FOLDER_PAIRS,
    MAX_OBSERVATIONS,
    MAX_PIECE_PAIRS,
    MAX_SHAPE_COMMUNITIES,
    MAX_SHAPE_FILES,
    MAX_SPEC_CALLS,
    RenderedEvidence,
    folders_of,
    render_boundary,
    render_documents,
    render_exits,
    render_folders,
    render_generated,
    render_observations,
    render_owed_exits,
    render_pieces,
    render_shape,
    render_specification,
    singletons,
    totals,
)
from mage_modeling.observations import Observation
from mage_modeling.owed_ways import PartWays
from mage_modeling.specs.context import Call, CallEnd, CodeFile, SpecContext, Symbol
from mage_modeling.specs.exits import Exit, SymbolExits
from mage_modeling.ties import PartPairs


def _call(src_file: str, src_sym: str, dst_file: str, dst_sym: str) -> RelationExample:
    return RelationExample(src_file, src_sym, "calls", dst_file, dst_sym)


def test_caps_fired_returns_empty_when_no_cap_fires() -> None:
    files = {"a/f1.py", "b/f2.py"}
    rels = [_call("a/f1.py", "f1()", "b/f2.py", "f2()")]
    folders = folders_of(files)
    caps: dict[str, int] = {}
    text = render_folders(
        folders,
        fold_relations(rels, folders),
        fold_relations(rels, singletons(files)),
        caps=caps,
    )

    assert text
    assert caps == {}
    assert RenderedEvidence(text, caps) == RenderedEvidence(text, {})


def test_caps_fired_detects_max_folder_pairs_and_folder_examples() -> None:
    # 31 distinct folder pairs, and the first pair has 3 distinct calls (> FOLDER_EXAMPLES = 2).
    rels: list[RelationExample] = [
        _call("f00/a.py", f"a{i}()", "f01/b.py", f"b{i}()") for i in range(FOLDER_EXAMPLES + 1)
    ]
    files = {"f00/a.py", "f01/b.py"}
    for i in range(2, MAX_FOLDER_PAIRS + 2):
        one = f"f{i:02d}/a.py"
        other = f"g{i:02d}/b.py"
        files |= {one, other}
        rels.append(_call(one, "a()", other, "b()"))
    folders = folders_of(files)
    caps: dict[str, int] = {}
    text = render_folders(
        folders,
        fold_relations(rels, folders),
        fold_relations(rels, singletons(files)),
        caps=caps,
    )

    assert "not shown" in text
    assert caps == {"MAX_FOLDER_PAIRS": 1, "FOLDER_EXAMPLES": 1}


def test_caps_fired_detects_max_piece_pairs_and_max_examples() -> None:
    pieces = {f"P{i}::P{i}": frozenset({f"p{i}.py"}) for i in range(MAX_PIECE_PAIRS + 2)}
    rels: list[RelationExample] = [
        _call("p0.py", f"f{k}()", "p1.py", f"g{k}()") for k in range(MAX_EXAMPLES + 1)
    ]
    for i in range(2, MAX_PIECE_PAIRS + 2):
        rels.append(_call("p0.py", "f()", f"p{i}.py", "g()"))
    files = frozenset(f"p{i}.py" for i in range(MAX_PIECE_PAIRS + 2))
    part = PartPairs("Shop::Shop", tuple(sorted(pieces)), fold_relations(rels, pieces))
    found = totals(fold_relations(rels, singletons(files)), pieces, files)

    caps: dict[str, int] = {}
    text = render_pieces(tuple(sorted(pieces)), part, found, caps=caps)

    assert "not shown" in text
    assert caps == {"MAX_PIECE_PAIRS": 1, "MAX_EXAMPLES": 1}


def test_caps_fired_detects_shape_caps() -> None:
    file_count = MAX_SHAPE_FILES + 2
    files = [f"f{i:02d}.py" for i in range(file_count)]
    # Enough relations so every file appears in related_lines
    rels = [_call(files[i], "a()", files[(i + 1) % file_count], "b()") for i in range(file_count)]
    # 11 communities, community 0 holds MAX_COMMUNITY_FILES + 2 files
    nodes: list[FileNodes] = []
    for idx, f in enumerate(files):
        comms: list[int] = []
        if idx < MAX_COMMUNITY_FILES + 2:
            comms.append(0)
        for c in range(1, MAX_SHAPE_COMMUNITIES + 1):
            if idx in (0, 1):
                comms.append(c)
        nodes.append(FileNodes(f, (("function", 1),), tuple(sorted(comms))))
    # 6 disjoint cycles, first cycle has MAX_COMMUNITY_FILES + 1 files
    uses: list[tuple[str, str]] = []
    cycle_files: list[str] = []
    big = [f"c0_{k}.py" for k in range(MAX_COMMUNITY_FILES + 1)]
    cycle_files.extend(big)
    for k in range(len(big)):
        uses.append((big[k], big[(k + 1) % len(big)]))
    for c in range(1, MAX_CYCLES + 1):
        a, b = f"c{c}_a.py", f"c{c}_b.py"
        cycle_files.extend((a, b))
        uses.extend([(a, b), (b, a)])

    all_files = [*files, *cycle_files]
    caps: dict[str, int] = {}
    text = render_shape(all_files, nodes, fold_relations(rels, singletons(files)), uses, caps=caps)

    assert "not shown" in text
    assert caps == {
        "MAX_SHAPE_FILES": 1,
        "MAX_SHAPE_COMMUNITIES": 1,
        "MAX_COMMUNITY_FILES": 2,
        "MAX_CYCLES": 1,
    }


def test_caps_fired_detects_max_observations_and_max_documents() -> None:
    obs = [
        Observation("tests/test_a.py", i + 1, "test_one", "assert", f"assert x == {i}")
        for i in range(MAX_OBSERVATIONS + 5)
    ]
    docs = [f"docs/doc_{i:03d}.md" for i in range(MAX_DOCUMENTS + 3)]

    obs_caps: dict[str, int] = {}
    docs_caps: dict[str, int] = {}
    obs_text = render_observations(obs, caps=obs_caps)
    docs_text = render_documents(docs, caps=docs_caps)

    assert "not listed" in obs_text
    assert "not shown" in docs_text
    assert obs_caps == {"MAX_OBSERVATIONS": 1}
    assert docs_caps == {"MAX_DOCUMENTS": 1}


def test_caps_fired_detects_spec_calls_and_omits_removed_spec_symbols() -> None:
    from mage_modeling import evidence as evidence_mod

    assert not hasattr(evidence_mod, "MAX_SPEC_SYMBOLS")
    assert not hasattr(evidence_mod, "_symbols_lines")
    syms_a = tuple(Symbol(f"sym_a_{i}", i + 1) for i in range(42))
    syms_b = tuple(Symbol(f"sym_b_{i}", i + 1) for i in range(41))
    inside_calls = tuple(
        Call(CallEnd(f"s{i}", "a.py"), CallEnd(f"t{i}", "b.py"), "calls")
        for i in range(MAX_SPEC_CALLS + 4)
    )
    ctx = SpecContext(
        part="Shop::Shop",
        files=(CodeFile("a.py", syms_a), CodeFile("b.py", syms_b)),
        inside=inside_calls,
        into=(),
        out_of=(),
        actions=(),
        ports=(),
        requirements=(),
        tests=(),
        verdicts=(),
    )

    caps: dict[str, int] = {}
    text = render_specification(ctx, caps=caps)

    assert "sym_a_0" not in text
    assert "Its code files, and the symbols" not in text
    assert "more not shown" in text
    assert caps == {"MAX_SPEC_CALLS": 1}


def test_render_generated_emits_checkout_pointers_without_inline_body_caps() -> None:
    tla = SysmlDocument(
        "Shop/Shop.tla",
        "Step1 == UNCHANGED <<v0, v1, v2, v3, v4>>\nStep2 == UNCHANGED <<v0, v1, v2, v3, v4>>\n",
    )

    caps: dict[str, int] = {}
    text = render_generated([tla], [], caps=caps)

    assert "- `/Shop/Shop.tla` (2 lines; generated run module)" in text
    assert "UNCHANGED" not in text
    assert caps == {}


def test_caps_fired_detects_exit_ways_and_exit_text_caps() -> None:
    long_line = "return " + "x" * (MAX_EXIT_TEXT + 10)
    many_ways = [
        SymbolExits(
            "a.py",
            f"fn_{i:02d}",
            i * 10 + 1,
            (
                Exit(i * 10 + 2, "return", long_line if i == 0 else "return 1"),
                Exit(i * 10 + 3, "return", "return 2"),
            ),
        )
        for i in range(MAX_EXIT_WAYS + 2)
    ]
    exits_caps: dict[str, int] = {}
    exits_rendered = render_exits(many_ways, caps=exits_caps)
    assert "not shown" in exits_rendered
    assert exits_caps == {"MAX_EXIT_WAYS": 1, "MAX_EXIT_TEXT": 1}

    owing_ways = PartWays(
        part="Shop::Shop",
        exits={
            **{
                ("a.py", f"owed_{i:02d}"): (
                    Exit(1, "return", long_line if i == 0 else "return 1"),
                    Exit(2, "throw", "raise ValueError()"),
                )
                for i in range(MAX_EXIT_WAYS + 1)
            },
            **{
                ("b.py", f"single_{i:02d}"): (Exit(1, "return", "return 0"),)
                for i in range(MAX_EXIT_WAYS + 1)
            },
        },
        ways=tuple(
            [("a.py", f"owed_{i:02d}") for i in range(MAX_EXIT_WAYS + 1)]
            + [("b.py", f"single_{i:02d}") for i in range(MAX_EXIT_WAYS + 1)]
        ),
    )
    owed_caps: dict[str, int] = {}
    owed_rendered = render_owed_exits(owing_ways, caps=owed_caps)
    assert "not shown" in owed_rendered
    assert owed_caps == {"MAX_EXIT_WAYS": 2, "MAX_EXIT_TEXT": 1}


def test_caps_fired_detects_max_used_and_max_examples_on_crossings() -> None:
    examples = tuple(_call("a.py", f"f{i}()", "b.py", f"g{i}()") for i in range(MAX_EXAMPLES + 1))
    used = tuple(("b.py", f"sym_{i}", "function") for i in range(MAX_USED + 3))
    crossing = Crossing(
        other="Billing::Billing",
        outward=True,
        counts=(("calls", MAX_EXAMPLES + 2),),
        examples=examples[:MAX_EXAMPLES],
        inside_files=("a.py",),
        used=used,
    )
    facts = ModelFacts(
        elements=(
            ModelElement("Shop::Shop", "part def", "Shop.sysml", None, None, (), ()),
            ModelElement("Billing::Billing", "part def", "Billing.sysml", None, None, (), ()),
        ),
        libraries=frozenset(),
    )
    part_crossings = PartCrossings("Shop::Shop", "Shop", (crossing,), {})

    boundary_caps: dict[str, int] = {}
    crossings_caps: dict[str, int] = {}
    boundary_text = render_boundary((crossing,), caps=boundary_caps)
    crossings_text = render_crossings(facts, part_crossings, caps=crossings_caps)

    assert "Billing::Billing" in boundary_text
    assert "what it uses:" in crossings_text
    assert boundary_caps == {"MAX_EXAMPLES": 1}
    assert crossings_caps == {"MAX_EXAMPLES": 1, "MAX_USED": 1}


def test_caps_fired_does_not_false_positive_on_exact_limits_or_identical_calls() -> None:
    # 8 files in a community (exact MAX_COMMUNITY_FILES, not exceeded)
    # 3 identical calls (1 unique example)
    rels = [_call("a/f1.py", "f1()", "b/f2.py", "f2()")] * (MAX_EXAMPLES + 3)
    folders = folders_of({"a/f1.py", "b/f2.py"})
    folder_caps: dict[str, int] = {}
    boundary_caps: dict[str, int] = {}
    shape_caps: dict[str, int] = {}
    folder_text = render_folders(
        folders,
        fold_relations(rels, folders),
        fold_relations(rels, singletons({"a/f1.py", "b/f2.py"})),
        caps=folder_caps,
    )
    crossings = fold_crossings(rels, frozenset({"a/f1.py"}), {"B::B": frozenset({"b/f2.py"})})
    boundary_text = render_boundary(crossings, caps=boundary_caps)

    exact_comm_files = [f"f{i}.py" for i in range(MAX_COMMUNITY_FILES)]
    nodes = [FileNodes(f, (("function", 1),), (0,)) for f in exact_comm_files]
    shape_text = render_shape(exact_comm_files, nodes, (), (), caps=shape_caps)

    assert folder_text
    assert boundary_text
    assert shape_text
    assert folder_caps == {}
    assert boundary_caps == {}
    assert shape_caps == {}
