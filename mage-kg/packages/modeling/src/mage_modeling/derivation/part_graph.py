"""What the frozen code graph says of the parts of a model: a part's own test files, the pairs
and the separations of its pieces, the crossings of its boundary, the ways into its code
and the reach of the test files. Each is the one builder of its value: the runner, the dev
script and the toy's replay call them.
"""

from collections.abc import Mapping, Sequence

from mage_core.index.excerpt import FileReader
from mage_core.runfiles import FrozenIndex, RunFiles
from mage_core.sysml import ModelFacts, SysmlDocument

from mage_modeling.cases import part_files, parts_of_their_own, whose_test
from mage_modeling.crossings import PartCrossings
from mage_modeling.derivation.errors import read_verified_texts
from mage_modeling.derivation.model_files import realized
from mage_modeling.derivation.names import SUFFIX
from mage_modeling.evidence import boundary_groups, render_pieces, render_shape, singletons, totals
from mage_modeling.owed_ways import PartWays, holds_ways, owed_files, part_ways
from mage_modeling.ties import PartPairs, Separations, heaviest, parts_with_pieces, piece_files


async def part_own_tests(
    files: RunFiles,
    owner: str | None,
    documents: Sequence[SysmlDocument],
    facts: ModelFacts,
    frozen: FrozenIndex,
) -> list[str]:
    """The test files whose part is `owner` (`cases.whose_test`; None: the root, whose test files
    reach no part), sorted. The one builder of a part's own test files: the runner and the toy's
    replay call it."""
    model_files = frozenset(document.path for document in documents)
    parts = part_files(facts, model_files, frozen.code, frozen.tests)
    reach = await reach_of_tests(files, frozen, parts)
    return [test for test in sorted(reach) if whose_test(reach[test], parts) == owner]


async def part_pairs(
    files: RunFiles,
    facts: ModelFacts,
    model_files: frozenset[str],
    frozen: FrozenIndex,
    *,
    only: str | None,
    within: frozenset[str] | None = None,
) -> tuple[PartPairs, ...]:
    """For each part with pieces (only the part whose definition is `only`, when given), the
    relations the frozen graph has between those of its pieces that have code files: of every
    code file but the test files (a piece's pattern may match one, which counts for no pair), or
    only of those in `within`, when given. The one builder of a part's pairs: the
    runner, the dev script and the toy's test call it."""
    found: list[PartPairs] = []
    for part, pieces in parts_with_pieces(facts, model_files).items():
        if only is not None and part != only:
            continue
        groups = piece_files(facts, pieces, frozen.code - frozen.tests)
        if within is not None:
            groups = {piece: held & within for piece, held in groups.items() if held & within}
        relations = await files.relations(frozen, groups)
        found.append(PartPairs(part, tuple(sorted(groups)), relations))
    return tuple(found)


async def pieces_text(
    files: RunFiles,
    facts: ModelFacts,
    model_files: frozenset[str],
    frozen: FrozenIndex,
    definition: str,
    *,
    caps: dict[str, int] | None = None,
) -> str:
    """How the graph relates the pieces of the part `definition` (the system when its file is the
    one at the model's top), before any tie, the test files left out: the pairs and the totals
    over the part's own code files alone, then the pairs that need a reason why they are separate
    pieces, with what the model states for each (`render_pieces`). The one builder of it: the
    runner and the toy's test call it."""
    declared = parts_with_pieces(facts, model_files).get(definition, ())
    if not declared:
        return render_pieces((), None, None)
    untested = frozen.code - frozen.tests
    tops = {
        e.qualified_name for e in facts.elements if e.kind == "part def" and "/" not in e.document
    }
    code = untested if definition in tops else realized(facts, definition, untested)
    reach = piece_files(facts, declared, untested)
    held = {piece: held & code for piece, held in reach.items() if held & code}
    (separations,) = await part_separations(files, facts, model_files, frozen, only=definition)
    found = totals(await files.relations(frozen, singletons(code)), held, code)
    outside = [piece for piece, held in reach.items() if held - code]
    return render_pieces(
        declared,
        separations.part,
        found,
        outside=outside,
        needed=separations.needed,
        separations=facts.separations,
        caps=caps,
    )


async def code_shape(
    files: RunFiles,
    frozen: FrozenIndex,
    code: frozenset[str],
    *,
    caps: dict[str, int] | None = None,
) -> str:
    """The shape of the code graph over `code`, a part's code files without the test files
    (`render_shape`): the graph's nodes of every code file but the tests, the relations and the
    uses between the files of `code` each alone. The one builder of the shape: the runner and the
    toy's test call it."""
    each = singletons(code)
    untested = frozen.code - frozen.tests
    nodes = tuple(held for held in await files.nodes(frozen) if held.file in untested)
    return render_shape(
        code,
        nodes,
        await files.relations(frozen, each),
        await files.uses(frozen, each),
        caps=caps,
    )


async def part_ways_of(
    files: RunFiles,
    reader: FileReader,
    facts: ModelFacts | None,
    frozen: FrozenIndex,
    held: frozenset[str],
    folder: str,
    *,
    only: str | None,
) -> tuple[PartWays, ...] | None:
    """What the code says of the ways into each part with a file of its own (`only` that part,
    when given), test files left out, its files read from the repository's `folder`: the one
    builder of `CheckInput.ways`, the runner's and the toy's replay's. None before the duty that
    holds them, or without the model's facts."""
    if facts is None or not holds_ways(held):
        return None
    parts = (only,) if only is not None else parts_of_their_own(facts)
    return await ways_of_parts(files, reader, facts, frozen, folder, parts)


async def ways_of_parts(
    files: RunFiles,
    reader: FileReader,
    facts: ModelFacts,
    frozen: FrozenIndex,
    folder: str,
    parts: Sequence[str],
) -> tuple[PartWays, ...]:
    """What the code says of the ways into each of `parts` (definitions), test files left out;
    none when no part's patterns match a code file."""
    code = frozen.code - frozen.tests
    owing = {part: owed_files(facts, part, code) for part in parts}
    if not any(owing.values()):
        return ()
    graph = await files.code_graph(frozen)
    texts = await read_verified_texts(
        reader, folder, frozenset[str]().union(*owing.values()), frozen.digests
    )
    return tuple(part_ways(graph, files_of, texts, part) for part, files_of in owing.items())


async def part_crossings(
    files: RunFiles,
    facts: ModelFacts,
    model_files: frozenset[str],
    frozen: FrozenIndex,
    *,
    only: str | None,
) -> tuple[PartCrossings, ...]:
    """For each part with a file of its own (only the part whose definition is `only`, when
    given), what crosses its boundary, as its boundary evidence folds it (`boundary_groups`,
    test files left out; none when its patterns match no code file), and its pieces with files of
    their own directly under its folder, each with its code files. The one builder of a part's
    crossings: the runner, the dev script and the toy's test call it."""
    untested = frozen.code - frozen.tests
    documents = {e.qualified_name: e.document for e in facts.elements if e.kind == "part def"}
    pieces_of = parts_with_pieces(facts, model_files)
    found: list[PartCrossings] = []
    for part in parts_of_their_own(facts):
        if only is not None and part != only:
            continue
        path = documents[part].removesuffix(SUFFIX)
        own, outside = boundary_groups(facts, model_files, part, untested)
        crossings = await files.crossings(frozen, own, outside) if own else ()
        folder = f"{path}/"
        own_pieces = [
            piece
            for piece in pieces_of.get(part, ())
            if (document := documents.get(piece, "")).startswith(folder)
            and "/" not in document.removeprefix(folder)
        ]
        own_agent = piece_files(facts, own_pieces, untested)
        found.append(PartCrossings(part, path, crossings, own_agent))
    return tuple(found)


async def reach_of_tests(
    files: RunFiles, frozen: FrozenIndex, groups: Mapping[str, frozenset[str]]
) -> dict[str, dict[str, int]]:
    """For each test file of the frozen index, the number of the graph's relations between it
    and each group of `groups` it reaches, both ways (`RunFiles.crossings`, the test file
    inside): `CheckInput.test_reach`, over `cases.reach_groups` or `cases.part_files`. A group
    it does not reach is left out. The one builder of it: the runner and the dev script call
    it."""
    reach: dict[str, dict[str, int]] = {}
    for test in sorted(frozen.tests):
        counts: dict[str, int] = {}
        for crossing in await files.crossings(frozen, frozenset({test}), groups):
            relations = sum(count for _, count in crossing.counts)
            counts[crossing.other] = counts.get(crossing.other, 0) + relations
        reach[test] = counts
    return reach


async def part_separations(
    files: RunFiles,
    facts: ModelFacts,
    model_files: frozenset[str],
    frozen: FrozenIndex,
    *,
    only: str | None,
) -> tuple[Separations, ...]:
    """For each part with pieces (only the part whose definition is `only`, when given), the pairs
    of its pieces that need a reason why they are separate pieces (`ties.heaviest`), over the code
    as the pieces text takes it: all the untested code at the system (the part whose definition
    is the one file at the model's top), the part's own realized untested code below it. The one
    builder of them: the runner, the dev script and the replay call it."""
    untested = frozen.code - frozen.tests
    tops = {
        e.qualified_name for e in facts.elements if e.kind == "part def" and "/" not in e.document
    }
    found: list[Separations] = []
    for part, pieces in parts_with_pieces(facts, model_files).items():
        if only is not None and part != only:
            continue
        code = untested if part in tops else realized(facts, part, untested)
        (pairs,) = await part_pairs(files, facts, model_files, frozen, only=part, within=code)
        held = {
            piece: held & code
            for piece, held in piece_files(facts, pieces, untested).items()
            if held & code
        }
        counted = totals(await files.relations(frozen, singletons(code)), held, code)
        found.append(Separations(pairs, heaviest(pairs, counted.between)))
    return tuple(found)
