"""The run files port: a derivation run's frozen index, its folder, the agents' notes, and the
model files of a checkout (spec sections 7, 9.1 and 11.3). No IO.

A run works from a copy of the index frozen at its first step, so the same version of the code
gives the same files however the repository changes while the run works. Every call is safe to
make again after the engine was killed inside it.
"""

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Protocol

from mage_core.agents import TurnEnding
from mage_core.errors import DomainError
from mage_core.index.graph import CodeGraph
from mage_core.json import JsonValue
from mage_core.modelstore import ModelVersionId
from mage_core.repositories import RepositoryId
from mage_core.runs import RunId
from mage_core.specs import SpecFile
from mage_core.sysml import SysmlDocument


@dataclass(frozen=True)
class FrozenIndex:
    version_label: str
    kept: frozenset[str]  # every file the index's walk kept, repository-relative
    code: frozenset[str]  # the kept code files that have graph nodes
    graph_file: Path
    report_file: Path
    manifest: Mapping[str, JsonValue]
    tests: frozenset[str] = frozenset()  # the files of `code` marked as tests
    digests: Mapping[str, str] | None = None
    graph_sha256: str | None = None


@dataclass(eq=False)
class NotesSnapshotNotFound(DomainError):
    """No immutable `memory/` snapshot exists for `version_id`."""

    repository_id: RepositoryId
    version_id: ModelVersionId


@dataclass(eq=False)
class FrozenIndexMismatchError(DomainError):
    """The live index changed across every freeze retry, so no consistent snapshot was frozen."""

    repository_id: RepositoryId
    run_id: RunId
    attempts: int


NOT_USES: frozenset[str] = frozenset({"contains", "method"})
"""Relations that are no use of one file by another."""

MAX_EXAMPLES = 5


@dataclass(frozen=True)
class RelationExample:
    """One relation of the graph, between two files, as the graph names its ends."""

    source_file: str  # repository-relative
    source: str  # the graph's own label of the source node
    relation: str
    target_file: str
    target: str
    target_kind: str = field(default="", compare=False)
    """The target node's kind (`file`, `class`, `function`, `symbol`); left out of equality, so
    two readings of one relation are one example whatever the reader knew of the kinds."""


@dataclass(frozen=True)
class PairRelations:
    """The relations between two groups of files: their counts by kind and a few examples."""

    one: str  # a group's name; one < other
    other: str
    counts: tuple[tuple[str, int], ...]  # (relation kind, count), most frequent first, then by kind
    examples: tuple[RelationExample, ...]  # at most MAX_EXAMPLES, one of each kind first


@dataclass(frozen=True)
class Crossing:
    """The relations between a set of files and one group outside it, in one direction."""

    other: str  # the outside group's name
    outward: bool  # True: the source's file is inside (the inside uses `other`)
    counts: tuple[tuple[str, int], ...]  # (kind, count), most frequent first, then by kind
    examples: tuple[RelationExample, ...]  # as `PairRelations.examples`
    inside_files: tuple[str, ...] = ()  # every inside file a relation of the crossing has an end in
    used: tuple[tuple[str, str, str], ...] = ()
    """`(file, label, kind)` of the target end of every relation of the crossing, distinct, sorted:
    the other side's symbols for an outward crossing, the inside's for an inward one."""


@dataclass(frozen=True)
class PaginatedExamples:
    """One page of deduplicated `RelationExample` witnesses upstream of `MAX_EXAMPLES`."""

    examples: tuple[RelationExample, ...]
    total_count: int
    omitted_count: int
    next_offset: int | None


@dataclass(frozen=True)
class FileNodes:
    """The graph nodes of one code file, counted: what `RunFiles.nodes` gives for the file."""

    file: str  # repository-relative
    kinds: tuple[tuple[str, int], ...]  # (node kind, count), most first, then by kind; no `file`
    communities: tuple[int, ...]  # graphify's communities of the file's nodes, distinct, sorted


def fold_file_nodes(
    nodes: Iterable[tuple[str, str, int | None]], code: frozenset[str]
) -> tuple[FileNodes, ...]:
    """The graph's nodes folded onto its code files: what `RunFiles.nodes` answers, given every
    node as `(file, kind, community)` (a node with no file is left out by the caller). A file not
    in `code` gets no entry; the file's own node counts for its communities and for no kind."""
    kinds: dict[str, Counter[str]] = {}
    communities: dict[str, set[int]] = {}
    for file, kind, community in nodes:
        if file not in code:
            continue
        counted = kinds.setdefault(file, Counter())
        if kind != "file":
            counted[kind] += 1
        found = communities.setdefault(file, set())
        if community is not None:
            found.add(community)
    return tuple(
        FileNodes(
            file,
            tuple(sorted(kinds[file].items(), key=lambda item: (-item[1], item[0]))),
            tuple(sorted(communities[file])),
        )
        for file in sorted(kinds)
    )


def relation_examples(graph: CodeGraph) -> tuple[RelationExample, ...]:
    """Every cross-file non-structural relation in `graph` as a `RelationExample`, free of
    source locations."""
    node_of = {node.id: node for node in graph.nodes}
    found: list[RelationExample] = []
    for relation in graph.relations:
        source = node_of.get(relation.source)
        target = node_of.get(relation.target)
        if (
            relation.relation not in NOT_USES
            and source is not None
            and target is not None
            and source.file is not None
            and target.file is not None
            and source.file != target.file
        ):
            found.append(
                RelationExample(
                    source.file,
                    source.label,
                    relation.relation,
                    target.file,
                    target.label,
                    target.kind,
                )
            )
    return tuple(found)


def fold_relations(
    relations: Iterable[RelationExample], groups: Mapping[str, frozenset[str]]
) -> tuple[PairRelations, ...]:
    """The graph's relations between files folded onto groups of files: what `RunFiles.relations`
    answers, given every relation of the graph between two files (the caller leaves out those in
    `NOT_USES`)."""
    found = _collect_pair_relations(relations, groups)
    return tuple(_pair_relations(one, other, found[one, other]) for one, other in sorted(found))


def paginated_pair_examples(
    relations: Iterable[RelationExample],
    groups: Mapping[str, frozenset[str]],
    one: str,
    other: str,
    *,
    offset: int = 0,
    limit: int | None = None,
) -> PaginatedExamples:
    """Collect and slice all deduplicated examples for pair `(one, other)` upstream of
    `MAX_EXAMPLES`, in canonical `fold_relations` order."""
    if one == other:
        return _paginate_examples((), offset=offset, limit=limit)
    pair = (min(one, other), max(one, other))
    found = _collect_pair_relations(relations, groups).get(pair, [])
    _, ordered = _ordered_examples(found)
    return _paginate_examples(ordered, offset=offset, limit=limit)


def fold_crossings(
    relations: Iterable[RelationExample],
    inside: frozenset[str],
    outside: Mapping[str, frozenset[str]],
) -> tuple[Crossing, ...]:
    """The graph's relations between files folded onto what crosses a set of files' boundary, by
    group and direction: what `RunFiles.crossings` answers, given every relation of the graph
    between two files (the caller leaves out those in `NOT_USES`). A relation counts for the
    group `g` when one end's file is in `inside` and not in `outside[g]`, and the other end's file
    is in `outside[g]` and not in `inside`; a file in two groups counts for each."""
    found = _collect_crossing_relations(relations, inside, outside)
    crossings: list[Crossing] = []
    for (group, outward), group_found in sorted(found.items(), key=_crossing_order):
        counts, examples = _counts_and_examples(group_found)
        inside_files = tuple(
            sorted({r.source_file if outward else r.target_file for r in group_found})
        )
        used = tuple(sorted({(r.target_file, r.target, r.target_kind) for r in group_found}))
        crossings.append(Crossing(group, outward, counts, examples, inside_files, used))
    return tuple(crossings)


def paginated_crossing_examples(
    relations: Iterable[RelationExample],
    inside: frozenset[str],
    outside: Mapping[str, frozenset[str]],
    other: str,
    outward: bool,
    *,
    offset: int = 0,
    limit: int | None = None,
) -> PaginatedExamples:
    """Collect and slice all deduplicated examples for crossing `(other, outward)` upstream of
    `MAX_EXAMPLES`, in canonical `fold_crossings` order."""
    found = _collect_crossing_relations(relations, inside, outside).get((other, outward), [])
    _, ordered = _ordered_examples(found)
    return _paginate_examples(ordered, offset=offset, limit=limit)


def _collect_pair_relations(
    relations: Iterable[RelationExample], groups: Mapping[str, frozenset[str]]
) -> dict[tuple[str, str], list[RelationExample]]:
    groups_of: dict[str, frozenset[str]] = {}
    for group, group_files in groups.items():
        for file in group_files:
            groups_of[file] = groups_of.get(file, frozenset()) | {group}
    found: dict[tuple[str, str], list[RelationExample]] = {}
    for relation in relations:
        if relation.source_file == relation.target_file:
            continue
        source_groups = groups_of.get(relation.source_file, frozenset())
        target_groups = groups_of.get(relation.target_file, frozenset())
        for source_group in source_groups - target_groups:
            for target_group in target_groups - source_groups:
                pair = (min(source_group, target_group), max(source_group, target_group))
                found.setdefault(pair, []).append(relation)
    return found


def _collect_crossing_relations(
    relations: Iterable[RelationExample],
    inside: frozenset[str],
    outside: Mapping[str, frozenset[str]],
) -> dict[tuple[str, bool], list[RelationExample]]:
    found: dict[tuple[str, bool], list[RelationExample]] = {}
    for relation in relations:
        source_inside = relation.source_file in inside
        target_inside = relation.target_file in inside
        if source_inside == target_inside:
            continue
        inner_file, outer_file = (
            (relation.source_file, relation.target_file)
            if source_inside
            else (relation.target_file, relation.source_file)
        )
        for group, group_files in outside.items():
            if outer_file in group_files and inner_file not in group_files:
                found.setdefault((group, source_inside), []).append(relation)
    return found


def _crossing_order(item: tuple[tuple[str, bool], object]) -> tuple[str, bool]:
    (group, outward), _ = item
    return group, not outward


def _pair_relations(one: str, other: str, found: list[RelationExample]) -> PairRelations:
    counts, examples = _counts_and_examples(found)
    return PairRelations(one, other, counts, examples)


def _ordered_examples(
    found: Sequence[RelationExample],
) -> tuple[tuple[tuple[str, int], ...], tuple[RelationExample, ...]]:
    """The counts by kind, every relation counted as often as the graph holds it; and all unique
    examples in canonical order: the first of each kind, the kinds in the order of `counts`, then
    the rest, the most frequent kinds' first and then by files and symbols."""
    if not found:
        return (), ()
    counted = Counter(relation.relation for relation in found)
    counts = tuple(sorted(counted.items(), key=lambda item: (-item[1], item[0])))
    ordered = sorted(
        set(found),
        key=lambda r: (
            -counted[r.relation],
            r.relation,
            r.source_file,
            r.source,
            r.target_file,
            r.target,
        ),
    )
    firsts = [next(r for r in ordered if r.relation == kind) for kind, _ in counts]
    rest = [r for r in ordered if r not in firsts]
    return counts, tuple([*firsts, *rest])


def _counts_and_examples(
    found: list[RelationExample],
) -> tuple[tuple[tuple[str, int], ...], tuple[RelationExample, ...]]:
    """The counts by kind and at most `MAX_EXAMPLES` examples in canonical order."""
    counts, ordered = _ordered_examples(found)
    return counts, ordered[:MAX_EXAMPLES]


def _paginate_examples(
    ordered: tuple[RelationExample, ...], *, offset: int, limit: int | None
) -> PaginatedExamples:
    if offset < 0:
        raise ValueError("offset must be non-negative")
    if limit is not None and limit < 0:
        raise ValueError("limit must be non-negative")
    total_count = len(ordered)
    sliced = ordered[offset:] if limit is None else ordered[offset : offset + limit]
    end = min(total_count, offset + len(sliced))
    omitted_count = total_count - end
    next_offset = end if omitted_count > 0 else None
    return PaginatedExamples(
        examples=sliced,
        total_count=total_count,
        omitted_count=omitted_count,
        next_offset=next_offset,
    )


@dataclass(frozen=True)
class TurnObjections:
    """What the grader objected to in one turn, each round's explanation in order, and how the
    turn ended."""

    ending: TurnEnding
    objections: tuple[str, ...]


class RunFiles(Protocol):
    async def frozen(self, repository_id: RepositoryId, run_id: RunId) -> FrozenIndex | None:
        """Read-only view of the run's frozen index, or `None` when missing or incomplete. Never
        creates folders or copies from the live index."""
        ...

    async def live_index(self, repository_id: RepositoryId) -> FrozenIndex | None:
        """Read-only view of the repository's current index, or `None` when missing or
        inconsistent. Never creates folders or copies from the live index."""
        ...

    async def freeze(self, repository_id: RepositoryId, run_id: RunId) -> FrozenIndex:
        """Copy the repository's current index into the run's folder, the first time; every later
        call for the run gives that first copy, whatever the index has become. Raises
        `RepositoryNotIndexed` for a repository with no index and a run with no copy yet."""
        ...

    async def fresh_notes(self, repository_id: RepositoryId, run_id: RunId) -> Path:
        """The run's own notes folder, empty when first created; subsequent calls for the same
        run return the same folder without clearing edits."""
        ...

    async def snapshot_notes(
        self, repository_id: RepositoryId, run_id: RunId, version_id: ModelVersionId
    ) -> None:
        """Capture an immutable snapshot of `run_id`'s notes folder keyed by `version_id`.
        Subsequent edits to the run's notes or repeated calls for the same `version_id` never
        overwrite an existing snapshot."""
        ...

    async def seed_notes(
        self, repository_id: RepositoryId, run_id: RunId, seed_version: ModelVersionId
    ) -> Path:
        """Prepare `run_id`'s notes folder from the immutable snapshot captured for `seed_version`.
        Raises `NotesSnapshotNotFound` if no snapshot exists for `seed_version`. Idempotent once
        `run_id`'s notes folder exists."""
        ...

    async def run_dir(self, repository_id: RepositoryId, run_id: RunId) -> Path:
        """The run's own folder (saved conversations, set-aside files), created if needed."""
        ...

    async def keep_objections(
        self,
        repository_id: RepositoryId,
        run_id: RunId,
        turn: str,
        ending: TurnEnding,
        objections: Sequence[str],
    ) -> None:
        """Keep with the run the grader's objections to `turn` (a turn's message id, a correction
        round's included), in the order of its rounds, and how it ended (ruling R38). Keeping them
        again for the same turn replaces them, so a turn entered twice keeps one record. On disk
        it is the run folder's `objections.json`, by message id:
        `{"<message id>": {"ending": "<ending>", "objections": ["<round 1>", ...]}}`."""
        ...

    async def objections(
        self, repository_id: RepositoryId, run_id: RunId
    ) -> Mapping[str, TurnObjections]:
        """Every turn's objections kept with the run, by turn, in the order of the turns' names;
        `{}` for a run that has none."""
        ...

    async def uses(
        self, frozen: FrozenIndex, groups: Mapping[str, frozenset[str]]
    ) -> frozenset[tuple[str, str]]:
        """Which group of files uses which, from the frozen graph's relations between files:
        `(a, b)` when a file of group `a` uses a file of group `b`. A group's use of itself, and
        a use of a file in no group, are left out."""
        ...

    async def relations(
        self, frozen: FrozenIndex, groups: Mapping[str, frozenset[str]]
    ) -> tuple[PairRelations, ...]:
        """The relations between groups of files, for each pair of groups the frozen graph
        relates, sorted by `(one, other)`. A relation counts for `(a, b)` when one end's file is in
        `a` and not in `b`, and the other end's file is in `b` and not in `a`; a relation in
        `NOT_USES`, one inside a single file and one with an end in no group are left out. The
        examples are one of each kind first, then the rest, in a fixed order, no two equal, at most
        `MAX_EXAMPLES`; the counts count each relation as often as the graph holds it."""
        ...

    async def crossings(
        self, frozen: FrozenIndex, inside: frozenset[str], outside: Mapping[str, frozenset[str]]
    ) -> tuple[Crossing, ...]:
        """What crosses the boundary of a set of files, for each group of files outside it and each
        direction the frozen graph relates, sorted by `(other, not outward)`: for each group the
        outward crossing (the inside uses the group) first. A relation counts for the group `g`
        when one end's file is in `inside` and not in `outside[g]`, and the other end's file is in
        `outside[g]` and not in `inside`; a file in two groups counts for each. A relation in
        `NOT_USES`, one inside a single file and one with an end in neither set are left out. The
        examples are one of each kind first, then the rest, in a fixed order, no two equal, at most
        `MAX_EXAMPLES`; the counts count each relation as often as the graph holds it."""
        ...

    async def nodes(self, frozen: FrozenIndex) -> tuple[FileNodes, ...]:
        """The frozen graph's nodes counted for each code file that has any, by path: the number
        of its nodes of each kind (`function`, `class`, `symbol`; the file's own node is left out),
        most first and then by kind, and the communities graphify put its nodes in, distinct and
        sorted. A node with no file (an external one) and a file that is not in `frozen.code`
        give no entry."""
        ...

    async def notes_files(self, folder: Path) -> tuple[str, ...]:
        """The files under a notes folder, as POSIX paths relative to it, sorted; a file with a
        part of its path that starts with a dot (`.git/`, `.hidden.md`) is left out. An empty or
        missing folder gives `()`."""
        ...

    async def model_files(self, folder: Path) -> tuple[SysmlDocument, ...]:
        """The `.sysml` files under `folder` (a turn's checkout of the model), by POSIX path
        relative to it, in path order."""
        ...

    async def texts(self, folder: Path, suffixes: tuple[str, ...]) -> tuple[SpecFile, ...]:
        """The files under `folder` (a turn's checkout of the model) whose names end in one of
        `suffixes`, by POSIX path relative to it, in path order: the spec files `model_files`
        leaves out. A file whose path has a segment that starts with a dot is left out, as the
        agent cannot see it. No suffix gives `()`."""
        ...

    async def code_graph(self, frozen: FrozenIndex) -> CodeGraph:
        """The frozen graph as it is: every node and every relation, in the graph's order."""
        ...

    async def write_model_files(self, folder: Path, documents: Sequence[SysmlDocument]) -> None:
        """Writes each document at its POSIX path under `folder` (a turn's checkout), replacing
        the file there and making the folders it needs. A path that is absolute or holds `..`
        raises `ValueError`, and then nothing is written."""
        ...


def model_file_targets(
    folder: Path, documents: Sequence[SysmlDocument]
) -> tuple[tuple[Path, str], ...]:
    """Where under `folder` each document is written, with its text. Raises `ValueError`, naming
    the path, for a path that is absolute or holds `..`: a document never lands outside the
    folder."""
    targets: list[tuple[Path, str]] = []
    for document in documents:
        relative = PurePosixPath(document.path)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError(f"The model file {document.path} would lie outside its folder.")
        targets.append((folder.joinpath(*relative.parts), document.text))
    return tuple(targets)
