"""Test support for the `RunFiles` port: `FakeRunFiles`, and `RunFilesContract`, the behaviour
every `RunFiles` shows.

`FakeRunFiles` keeps its folders on disk under a base folder, so agents' notes and a checkout's
model files are real files, and it takes the index it freezes from its own attributes, which a test
may change to stand for a later index.

Each adapter's tests subclass `RunFilesContract` as `Test<Adapter>Contract` and override `files`
and `put_index` (which makes a `SeededIndex` the repository's current index, replacing the last).
"""

import asyncio
import copy
import hashlib
import json
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path, PurePosixPath
from urllib.parse import quote

import pytest

from mage_core.agents import TurnEnding
from mage_core.index.graph import CodeGraph, GraphNode, GraphRelation
from mage_core.json import JsonValue
from mage_core.modelstore import ModelVersionId
from mage_core.repositories import RepositoryId, RepositoryNotIndexed
from mage_core.runfiles import (
    MAX_EXAMPLES,
    NOT_USES,
    Crossing,
    FileNodes,
    FrozenIndex,
    FrozenIndexMismatchError,
    NotesSnapshotNotFound,
    PairRelations,
    RelationExample,
    RunFiles,
    TurnObjections,
    fold_crossings,
    fold_file_nodes,
    fold_relations,
    model_file_targets,
)
from mage_core.runs import RunId
from mage_core.specs import SpecFile
from mage_core.sysml import SysmlDocument


class _AutoGraphSha(Enum):
    TOKEN = 0


_AUTO = _AutoGraphSha.TOKEN


class FakeRunFiles:
    """A `RunFiles` whose index is `kept`, `code`, `tests`, `version_label`, `manifest` and the
    file-level `uses` (`(a, b)`: file `a` uses file `b`), as they are when a run first freezes it.

    `graph_text` and `report_text` are what a freeze writes into the run's folder. `indexed` names
    the repositories that have an index (`None`: every one does); freezing another is
    `RepositoryNotIndexed`.
    `frozen` holds each run's frozen index, by `(repository_id, run_id)`.
    """

    def __init__(
        self,
        folder: Path,
        *,
        kept: Iterable[str] = (),
        code: Iterable[str] = (),
        tests: Iterable[str] = (),
        uses: Iterable[tuple[str, str]] = (),
        relations: Iterable[RelationExample] = (),
        nodes: Iterable[FileNodes] = (),
        graph: CodeGraph | None = None,
        version_label: str = "v1",
        manifest: Mapping[str, JsonValue] | None = None,
        graph_text: str = "{}",
        report_text: str = "",
        indexed: Iterable[RepositoryId] | None = None,
        digests: Mapping[str, str] | None = None,
        graph_sha256: str | _AutoGraphSha | None = _AUTO,
    ) -> None:
        self._folder = folder
        self.graph_text = graph_text
        self.report_text = report_text
        self.indexed = None if indexed is None else set(indexed)
        self.kept = frozenset(kept)
        self.code = frozenset(code)
        self.tests = frozenset(tests)
        self.file_uses = frozenset(uses)
        self.file_relations = tuple(relations)
        self.file_nodes = tuple(nodes)
        self.graph = graph if graph is not None else CodeGraph((), ())
        self.version_label = version_label
        self.manifest: Mapping[str, JsonValue] = dict(manifest or {})
        self.digests: Mapping[str, str] | None = None if digests is None else dict(digests)
        self.graph_sha256: str | _AutoGraphSha | None = graph_sha256
        self.frozen_runs: dict[tuple[RepositoryId, RunId], FrozenIndex] = {}
        self._notes_snapshots: dict[tuple[RepositoryId, ModelVersionId], dict[str, bytes]] = {}
        self._objections: dict[tuple[RepositoryId, RunId], dict[str, TurnObjections]] = {}

    def _expected_graph_sha256(self) -> str | None:
        if isinstance(self.graph_sha256, _AutoGraphSha):
            return hashlib.sha256(self.graph_text.encode("utf-8")).hexdigest()
        return self.graph_sha256

    def _verify_known_frozen(
        self, known: FrozenIndex, repository_id: RepositoryId, run_id: RunId
    ) -> None:
        if (
            known.digests is None
            or not known.graph_sha256
            or not known.graph_file.is_file()
            or hashlib.sha256(known.graph_file.read_bytes()).hexdigest() != known.graph_sha256
        ):
            raise FrozenIndexMismatchError(repository_id=repository_id, run_id=run_id, attempts=1)

    async def frozen(self, repository_id: RepositoryId, run_id: RunId) -> FrozenIndex | None:
        known = self.frozen_runs.get((repository_id, run_id))
        if known is not None:
            self._verify_known_frozen(known, repository_id, run_id)
        return known

    async def live_index(self, repository_id: RepositoryId) -> FrozenIndex | None:
        if self.indexed is not None and repository_id not in self.indexed:
            return None
        actual_graph_sha = hashlib.sha256(self.graph_text.encode("utf-8")).hexdigest()
        expected_graph_sha = self._expected_graph_sha256()
        if self.digests is None or not expected_graph_sha or expected_graph_sha != actual_graph_sha:
            return None
        repo_dir = self._repository(repository_id)
        return FrozenIndex(
            version_label=self.version_label,
            kept=self.kept,
            code=self.code,
            graph_file=repo_dir / "live" / "index" / "graph.json",
            report_file=repo_dir / "live" / "overview" / "report.md",
            manifest=copy.deepcopy(dict(self.manifest)),
            tests=self.tests & self.code,
            digests=dict(self.digests),
            graph_sha256=actual_graph_sha,
        )

    async def freeze(self, repository_id: RepositoryId, run_id: RunId) -> FrozenIndex:
        known = self.frozen_runs.get((repository_id, run_id))
        if known is None:
            if self.indexed is not None and repository_id not in self.indexed:
                raise RepositoryNotIndexed(repository_id=repository_id)
            actual_graph_sha = hashlib.sha256(self.graph_text.encode("utf-8")).hexdigest()
            expected_graph_sha = self._expected_graph_sha256()
            if (
                self.digests is None
                or not expected_graph_sha
                or expected_graph_sha != actual_graph_sha
            ):
                raise FrozenIndexMismatchError(
                    repository_id=repository_id, run_id=run_id, attempts=1
                )
            run_dir = await self.run_dir(repository_id, run_id)
            digests = dict(self.digests)
            known = FrozenIndex(
                version_label=self.version_label,
                kept=self.kept,
                code=self.code,
                graph_file=run_dir / "index" / "graph.json",
                report_file=run_dir / "overview" / "report.md",
                manifest=copy.deepcopy(dict(self.manifest)),
                tests=self.tests & self.code,
                digests=digests,
                graph_sha256=actual_graph_sha,
            )
            for file, text in (
                (known.graph_file, self.graph_text),
                (known.report_file, self.report_text),
            ):
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text(text, encoding="utf-8")
            (run_dir / "index" / "digests.json").write_text(
                json.dumps(digests, sort_keys=True), encoding="utf-8"
            )
            self.frozen_runs[repository_id, run_id] = known
        else:
            self._verify_known_frozen(known, repository_id, run_id)
        return known

    async def fresh_notes(self, repository_id: RepositoryId, run_id: RunId) -> Path:
        notes = (await self.run_dir(repository_id, run_id)) / "memory"
        notes.mkdir(parents=True, exist_ok=True)
        return notes

    async def snapshot_notes(
        self, repository_id: RepositoryId, run_id: RunId, version_id: ModelVersionId
    ) -> None:
        if not version_id:
            raise ValueError("version_id must not be empty")
        key = (repository_id, version_id)
        if key in self._notes_snapshots:
            return
        notes = (await self.run_dir(repository_id, run_id)) / "memory"
        snapshot: dict[str, bytes] = {}
        if notes.is_dir():
            for rel in _notes_files(notes):
                snapshot[rel] = notes.joinpath(*PurePosixPath(rel).parts).read_bytes()
        self._notes_snapshots[key] = snapshot

    async def seed_notes(
        self, repository_id: RepositoryId, run_id: RunId, seed_version: ModelVersionId
    ) -> Path:
        if not seed_version:
            raise ValueError("seed_version must not be empty")
        notes = (await self.run_dir(repository_id, run_id)) / "memory"
        if notes.is_dir():
            return notes
        snapshot = self._notes_snapshots.get((repository_id, seed_version))
        if snapshot is None:
            raise NotesSnapshotNotFound(repository_id=repository_id, version_id=seed_version)
        notes.mkdir(parents=True, exist_ok=True)
        for rel, data in snapshot.items():
            dst = notes.joinpath(*PurePosixPath(rel).parts)
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
        return notes

    async def run_dir(self, repository_id: RepositoryId, run_id: RunId) -> Path:
        folder = self._repository(repository_id) / "runs" / quote(run_id, safe="")
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    async def keep_objections(
        self,
        repository_id: RepositoryId,
        run_id: RunId,
        turn: str,
        ending: TurnEnding,
        objections: Sequence[str],
    ) -> None:
        kept = TurnObjections(ending, tuple(objections))
        self._objections.setdefault((repository_id, run_id), {})[turn] = kept

    async def objections(
        self, repository_id: RepositoryId, run_id: RunId
    ) -> Mapping[str, TurnObjections]:
        return dict(sorted(self._objections.get((repository_id, run_id), {}).items()))

    async def uses(
        self, frozen: FrozenIndex, groups: Mapping[str, frozenset[str]]
    ) -> frozenset[tuple[str, str]]:
        return frozenset(
            (user, used)
            for user_file, used_file in self.file_uses
            for user, user_files in groups.items()
            if user_file in user_files
            for used, used_files in groups.items()
            if used_file in used_files and used != user
        )

    async def relations(
        self, frozen: FrozenIndex, groups: Mapping[str, frozenset[str]]
    ) -> tuple[PairRelations, ...]:
        return fold_relations(
            (r for r in self.file_relations if r.relation not in NOT_USES), groups
        )

    async def crossings(
        self, frozen: FrozenIndex, inside: frozenset[str], outside: Mapping[str, frozenset[str]]
    ) -> tuple[Crossing, ...]:
        return fold_crossings(
            (r for r in self.file_relations if r.relation not in NOT_USES), inside, outside
        )

    async def nodes(self, frozen: FrozenIndex) -> tuple[FileNodes, ...]:
        return tuple(sorted(self.file_nodes, key=lambda nodes: nodes.file))

    async def notes_files(self, folder: Path) -> tuple[str, ...]:
        return _notes_files(folder)

    async def model_files(self, folder: Path) -> tuple[SysmlDocument, ...]:
        return _model_files(folder)

    async def texts(self, folder: Path, suffixes: tuple[str, ...]) -> tuple[SpecFile, ...]:
        return _texts(folder, suffixes)

    async def code_graph(self, frozen: FrozenIndex) -> CodeGraph:
        return self.graph

    async def write_model_files(self, folder: Path, documents: Sequence[SysmlDocument]) -> None:
        for path, text in model_file_targets(folder, documents):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    def _repository(self, repository_id: RepositoryId) -> Path:
        return self._folder / quote(repository_id, safe="")


def _notes_files(folder: Path) -> tuple[str, ...]:
    relatives = (path.relative_to(folder) for path in folder.rglob("*") if path.is_file())
    return tuple(
        sorted(
            relative.as_posix()
            for relative in relatives
            if not any(part.startswith(".") for part in relative.parts)
        )
    )


def _model_files(folder: Path) -> tuple[SysmlDocument, ...]:
    found = {
        path.relative_to(folder).as_posix(): path
        for path in folder.rglob("*.sysml")
        if path.is_file()
    }
    return tuple(
        SysmlDocument(name, found[name].read_text(encoding="utf-8")) for name in sorted(found)
    )


def _texts(folder: Path, suffixes: tuple[str, ...]) -> tuple[SpecFile, ...]:
    found = {
        path.relative_to(folder).as_posix(): path
        for path in folder.rglob("*")
        if path.is_file()
        and path.name.endswith(suffixes)
        and not any(part.startswith(".") for part in path.relative_to(folder).parts)
    }
    return tuple(
        SysmlDocument(name, found[name].read_text(encoding="utf-8")) for name in sorted(found)
    )


@dataclass(frozen=True)
class SeededIndex:
    """An index to seed: what the contract's tests ask a `RunFiles` to freeze.

    Every file of `graphed` and every end of a relation is a graph node whose `source_file` is
    that file; each node is named by its path. `relations` are `(user, used, name)`, in their true
    direction. `labelled_relations` are between nodes of their own, each one file and one label
    (the graph's own label of a symbol); several nodes may share a file. `symbols` are
    `(file, label, kind)`, kind `function`, `class` or `symbol`: one node each, named like the
    labelled relations' nodes. `communities` gives nodes (by their id: a file node's is its path,
    a symbol's `<file>::<label>`) a graphify community.
    """

    version_label: str = "v1"
    kept: frozenset[str] = frozenset()
    graphed: frozenset[str] = frozenset()
    relations: tuple[tuple[str, str, str], ...] = ()
    labelled_relations: tuple[RelationExample, ...] = ()
    manifest: Mapping[str, JsonValue] = field(default_factory=lambda: {"src/a.py": "sha256:0a"})
    report: str = "# Graph report\n"
    tests: frozenset[str] = frozenset()
    symbols: tuple[tuple[str, str, str], ...] = ()
    communities: Mapping[str, int] = field(default_factory=dict[str, int])
    files: Mapping[str, bytes] = field(default_factory=dict[str, bytes])
    digests: Mapping[str, str] | None = None
    graph_sha256: str | None = None

    @property
    def resolved_digests(self) -> dict[str, str]:
        """Per-kept-file SHA-256 hex digests computed from `files` (or deterministic bytes)."""
        if self.digests is not None:
            return dict(self.digests)
        return {
            path: hashlib.sha256(self.files.get(path, f"# seeded {path}\n".encode())).hexdigest()
            for path in sorted(self.kept)
        }

    @property
    def resolved_graph_sha256(self) -> str:
        """SHA-256 hex digest of `graph_text` (or explicit `graph_sha256` override)."""
        if self.graph_sha256 is not None:
            return self.graph_sha256
        return hashlib.sha256(self.graph_text.encode("utf-8")).hexdigest()

    @property
    def node_files(self) -> frozenset[str]:
        return (
            self.graphed
            | {end for user, used, _ in self.relations for end in (user, used)}
            | {end for r in self.labelled_relations for end in (r.source_file, r.target_file)}
            | {file for file, _, _ in self.symbols}
        )

    @property
    def relation_facts(self) -> tuple[RelationExample, ...]:
        """Every relation of the seed, as a file-level fact with the labels of its ends."""
        between_files = tuple(
            RelationExample(user, user, name, used, used, "file")
            for user, used, name in self.relations
        )
        labelled = tuple(
            replace(
                r,
                target_kind=r.target_kind or "symbol",
            )
            for r in self.labelled_relations
        )
        return between_files + labelled

    @property
    def graph_nodes(self) -> tuple[dict[str, str | int | bool], ...]:
        """Every node of `graph.json`, in graphify's shape (its markers for a function and a
        class), with its community when `communities` names one."""
        nodes: list[dict[str, str | int | bool]] = [{"id": "os", "label": "os"}]
        nodes.extend(
            {"id": file, "label": file, "source_file": file} for file in sorted(self.node_files)
        )
        symbols: dict[tuple[str, str], str] = {}
        for r in self.labelled_relations:
            symbols.setdefault((r.source_file, r.source), "")  # kinds come from `symbols`
            symbols[r.target_file, r.target] = r.target_kind
        symbols.update({(file, label): kind for file, label, kind in self.symbols})
        for (file, label), kind in sorted(symbols.items()):
            nodes.append(
                {"id": _node_id(file, label), "label": label, "source_file": file, **_flags(kind)}
            )
        return tuple(
            {**node, "community": self.communities[str(node["id"])]}
            if str(node["id"]) in self.communities
            else node
            for node in nodes
        )

    @property
    def graph_text(self) -> str:
        """The `graph.json` text, in graphify's node-link shape, with one external node."""
        links = [
            {"source": user, "target": used, "relation": name}
            for user, used, name in self.relations
        ] + [
            {
                "source": _node_id(r.source_file, r.source),
                "target": _node_id(r.target_file, r.target),
                "relation": r.relation,
            }
            for r in self.labelled_relations
        ]
        return json.dumps({"directed": True, "nodes": list(self.graph_nodes), "links": links})

    @property
    def file_nodes(self) -> tuple[FileNodes, ...]:
        """What `RunFiles.nodes` answers for this seed once it is frozen."""
        found: list[tuple[str, str, int | None]] = []
        for node in self.graph_nodes:
            file = node.get("source_file")
            if not isinstance(file, str):
                continue
            kind = (
                "class"
                if node.get("_callable_class")
                else "function"
                if node.get("_callable")
                else "file"
                if node["id"] == file
                else "symbol"
            )
            community = node.get("community")
            found.append((file, kind, community if isinstance(community, int) else None))
        return fold_file_nodes(found, self.code)

    @property
    def code(self) -> frozenset[str]:
        return self.kept & self.node_files

    @property
    def code_graph(self) -> CodeGraph:
        """What `RunFiles.code_graph` answers for this seed once it is frozen: every node (the
        external one with no file, a file's own node as `file`, a symbol as its kind) and every
        relation. A node's language and line are left unknown, which no seed can say."""
        nodes = tuple(
            GraphNode(
                id=str(node["id"]),
                label=str(node["label"]),
                kind=(
                    "external"
                    if "source_file" not in node
                    else "class"
                    if node.get("_callable_class")
                    else "function"
                    if node.get("_callable")
                    else "file"
                    if node["id"] == node["source_file"]
                    else "symbol"
                ),
                language=None,
                file=str(node["source_file"]) if "source_file" in node else None,
                line=None,
            )
            for node in self.graph_nodes
        )
        links = json.loads(self.graph_text)["links"]
        return CodeGraph(
            nodes,
            tuple(
                GraphRelation(link["source"], link["target"], link["relation"]) for link in links
            ),
        )


def _flags(kind: str) -> dict[str, bool]:
    """The marks graphify puts on a node of this kind (a `symbol` and a `file` have none)."""
    return {"class": {"_callable_class": True}, "function": {"_callable": True}}.get(kind, {})


def _node_id(file: str, label: str) -> str:
    return f"{file}::{label}"


type PutIndex = Callable[[RepositoryId, SeededIndex], Awaitable[None]]


def _imports(target: str) -> RelationExample:
    return RelationExample("pay.py", "pay", "imports", "bill.py", target)


def _calls(source: str) -> RelationExample:
    return RelationExample("pay.py", source, "calls", "bill.py", "issue_invoice()")


SIX_IMPORTS_AND_FOUR_CALLS = (
    *(_imports(t) for t in ("total", "refund", "issue_invoice", "bill", "Receipt", "Invoice")),
    *(_calls(s) for s in ("void()", "settle()", "refund()", "charge()")),
)
ONE_OF_EACH_KIND_FIRST = (
    _imports("Invoice"),
    _calls("charge()"),
    _imports("Receipt"),
    _imports("bill"),
    _imports("issue_invoice"),
)
GIVEN_TWICE = (_imports("Invoice"), _imports("Invoice"), _imports("bill"))


class RunFilesContract:
    """Behaviour every `RunFiles` must show."""

    @pytest.fixture
    def files(self) -> RunFiles:
        raise NotImplementedError("override with a RunFiles over empty folders")

    @pytest.fixture
    def put_index(self) -> PutIndex:
        raise NotImplementedError("override with a function that makes an index current")

    async def test_freezing_copies_the_graph_the_report_and_the_manifest_into_the_run(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        seed = SeededIndex(
            version_label="v7",
            kept=frozenset({"README.md", "src/a.py"}),
            graphed=frozenset({"src/a.py"}),
            manifest={"src/a.py": "sha256:0a", "README.md": "sha256:0b"},
            report="# Communities\n",
        )
        await put_index("r1", seed)

        frozen = await files.freeze("r1", "run_1")

        assert frozen.graph_file.read_text(encoding="utf-8") == seed.graph_text
        assert frozen.report_file.read_text(encoding="utf-8") == seed.report
        assert frozen.manifest == seed.manifest
        assert (frozen.version_label, frozen.kept) == ("v7", seed.kept)
        run_dir = await files.run_dir("r1", "run_1")
        assert frozen.graph_file.is_relative_to(run_dir)
        assert frozen.report_file.is_relative_to(run_dir)

    async def test_a_later_index_does_not_change_a_frozen_run(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index("r1", SeededIndex(kept=frozenset({"a.py"}), graphed=frozenset({"a.py"})))
        first = await files.freeze("r1", "run_1")
        graph_before = first.graph_file.read_text(encoding="utf-8")

        later = SeededIndex(
            version_label="v2",
            kept=frozenset({"b.py"}),
            graphed=frozenset({"b.py"}),
            manifest={"b.py": "sha256:0b"},
            report="# Changed\n",
        )
        await put_index("r1", later)

        again = await files.freeze("r1", "run_1")
        other = await files.freeze("r1", "run_2")

        assert again == first
        assert first.graph_file.read_text(encoding="utf-8") == graph_before
        assert first.report_file.read_text(encoding="utf-8") == "# Graph report\n"
        assert (other.version_label, other.kept, other.manifest) == (
            "v2",
            later.kept,
            later.manifest,
        )

    async def test_freezing_twice_gives_the_first_copy(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index("r1", SeededIndex(kept=frozenset({"a.py"}), graphed=frozenset({"a.py"})))

        first = await files.freeze("r1", "run_1")
        second = await files.freeze("r1", "run_1")

        assert second == first

    async def test_freezing_a_repository_without_an_index_fails_as_not_indexed(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index("r1", SeededIndex())

        with pytest.raises(RepositoryNotIndexed) as raised:
            await files.freeze("r2", "run_1")

        assert raised.value.repository_id == "r2"

    async def test_code_is_the_kept_code_files_that_have_graph_nodes(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index(
            "r1",
            SeededIndex(
                kept=frozenset({"src/a.py", "src/no_nodes.py", "README.md"}),
                graphed=frozenset({"src/a.py", "vendored/not_kept.py"}),
            ),
        )

        frozen = await files.freeze("r1", "run_1")

        assert frozen.code == frozenset({"src/a.py"})

    async def test_tests_is_the_subset_of_code_marked_as_tests(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index(
            "r1",
            SeededIndex(
                kept=frozenset(
                    {
                        "src/billing.py",
                        "tests/test_billing.py",
                        "tests/no_nodes_test.py",
                        "README.md",
                    }
                ),
                graphed=frozenset(
                    {"src/billing.py", "tests/test_billing.py", "tests/not_kept_test.py"}
                ),
                tests=frozenset(
                    {"tests/test_billing.py", "tests/no_nodes_test.py", "tests/not_kept_test.py"}
                ),
            ),
        )

        frozen = await files.freeze("r1", "run_1")

        assert frozen.tests == frozenset({"tests/test_billing.py"})
        assert frozen.tests <= frozen.code
        assert frozen.code == frozenset({"src/billing.py", "tests/test_billing.py"})

    async def test_tests_of_a_frozen_run_stay_the_same_on_every_call_and_after_a_later_index(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index(
            "r1",
            SeededIndex(
                kept=frozenset({"src/billing.py", "tests/test_billing.py"}),
                graphed=frozenset({"src/billing.py", "tests/test_billing.py"}),
                tests=frozenset({"tests/test_billing.py"}),
            ),
        )
        first = await files.freeze("r1", "run_1")

        await put_index(
            "r1",
            SeededIndex(
                version_label="v2",
                kept=frozenset({"src/other.py", "tests/test_other.py"}),
                graphed=frozenset({"src/other.py", "tests/test_other.py"}),
                tests=frozenset({"tests/test_other.py"}),
            ),
        )
        again = await files.freeze("r1", "run_1")
        other = await files.freeze("r1", "run_2")

        assert again.tests == first.tests == frozenset({"tests/test_billing.py"})
        assert other.tests == frozenset({"tests/test_other.py"})

    async def test_each_run_gets_its_own_empty_notes_folder_leaving_earlier_runs_untouched(
        self, files: RunFiles
    ) -> None:
        notes_1 = await files.fresh_notes("r1", "run_1")
        (notes_1 / "AGENTS.md").write_text("what run 1 learnt", encoding="utf-8")

        notes_2 = await files.fresh_notes("r1", "run_2")

        assert notes_2 != notes_1
        assert list(notes_2.iterdir()) == []
        assert (notes_1 / "AGENTS.md").read_text(encoding="utf-8") == "what run 1 learnt"
        assert not (notes_1.with_name("memory.before-run_2")).exists()

    async def test_fresh_notes_twice_for_one_run_moves_nothing_the_second_time(
        self, files: RunFiles
    ) -> None:
        notes = await files.fresh_notes("r1", "run_1")
        (notes / "AGENTS.md").write_text("written during run 1", encoding="utf-8")

        again = await files.fresh_notes("r1", "run_1")

        assert again == notes
        assert (again / "AGENTS.md").read_text(encoding="utf-8") == "written during run 1"

    async def test_each_run_has_a_folder_of_its_own(self, files: RunFiles) -> None:
        first, second = await files.run_dir("r1", "run_1"), await files.run_dir("r1", "run_2")

        assert first.is_dir()
        assert second.is_dir()
        assert first != second
        assert await files.run_dir("r1", "run_1") == first

    async def test_kept_objections_read_back_by_their_turn_with_its_ending(
        self, files: RunFiles
    ) -> None:
        await files.keep_objections(
            "r1", "run_1", "structure/Bookshop.before.0", "unsatisfied", ("No doc.", "Still none.")
        )
        await files.keep_objections(
            "r1", "run_1", "behavior/@root/behavior.after.0", "satisfied", ("No port.",)
        )

        assert await files.objections("r1", "run_1") == {
            "behavior/@root/behavior.after.0": TurnObjections("satisfied", ("No port.",)),
            "structure/Bookshop.before.0": TurnObjections(
                "unsatisfied", ("No doc.", "Still none.")
            ),
        }

    async def test_a_run_with_no_objection_has_none(self, files: RunFiles) -> None:
        assert await files.objections("r1", "run_1") == {}

    async def test_objections_kept_twice_for_one_turn_are_kept_once(self, files: RunFiles) -> None:
        for _ in range(2):  # a turn entered again after a kill
            await files.keep_objections("r1", "run_1", "turn#verify1", "failed", ("No doc.",))

        assert await files.objections("r1", "run_1") == {
            "turn#verify1": TurnObjections("failed", ("No doc.",))
        }

    async def test_objections_of_one_run_are_not_anothers(self, files: RunFiles) -> None:
        await files.keep_objections("r1", "run_1", "turn", "unsatisfied", ("No doc.",))

        assert await files.objections("r1", "run_2") == {}
        assert await files.objections("r2", "run_1") == {}

    async def test_objections_kept_at_the_same_time_are_all_kept(self, files: RunFiles) -> None:
        turns = [f"behavior/Bookshop/Part{n}/behavior.after.0" for n in range(8)]

        await asyncio.gather(
            *(
                files.keep_objections("r1", "run_1", turn, "satisfied", (f"objection {turn}",))
                for turn in turns
            )
        )

        assert await files.objections("r1", "run_1") == {
            t: TurnObjections("satisfied", (f"objection {t}",)) for t in turns
        }

    async def test_uses_says_which_group_of_files_uses_which(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index(
            "r1",
            SeededIndex(
                relations=(
                    ("services/payments/api.py", "services/billing.py", "imports"),
                    ("services/payments/api.py", "services/payments/gateway.py", "calls"),
                    ("services/billing.py", "lib/unplaced.py", "imports"),
                    ("lib/unplaced.py", "services/billing.py", "imports"),
                )
            ),
        )
        frozen = await files.freeze("r1", "run_1")

        uses = await files.uses(
            frozen,
            {
                "Billing": frozenset({"services/billing.py"}),
                "Payments": frozenset({"services/payments/api.py", "services/payments/gateway.py"}),
            },
        )

        assert uses == frozenset({("Payments", "Billing")})

    async def test_uses_leaves_out_contains_and_method_relations(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index(
            "r1",
            SeededIndex(
                relations=(
                    ("a.py", "b.py", "contains"),
                    ("a.py", "c.py", "method"),
                    ("b.py", "c.py", "calls"),
                )
            ),
        )
        frozen = await files.freeze("r1", "run_1")

        uses = await files.uses(
            frozen,
            {"A": frozenset({"a.py"}), "B": frozenset({"b.py"}), "C": frozenset({"c.py"})},
        )

        assert uses == frozenset({("B", "C")})

    async def test_relations_give_each_related_pair_its_counts_and_examples(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index(
            "r1",
            SeededIndex(
                labelled_relations=(
                    RelationExample("pay.py", "charge()", "calls", "bill.py", "issue()"),
                    RelationExample("pay.py", "pay", "imports", "bill.py", "bill"),
                    RelationExample("pay.py", "pay", "imports", "bill.py", "Invoice"),
                    RelationExample("bill.py", "Invoice", "contains", "bill.py", "total()"),
                )
            ),
        )
        frozen = await files.freeze("r1", "run_1")

        relations = await files.relations(
            frozen,
            {"Payments": frozenset({"pay.py"}), "Billing": frozenset({"bill.py"})},
        )

        assert relations == (
            PairRelations(
                "Billing",
                "Payments",
                (("imports", 2), ("calls", 1)),
                (
                    RelationExample("pay.py", "pay", "imports", "bill.py", "Invoice"),
                    RelationExample("pay.py", "charge()", "calls", "bill.py", "issue()"),
                    RelationExample("pay.py", "pay", "imports", "bill.py", "bill"),
                ),
            ),
        )

    async def test_relations_leave_out_contains_and_method(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index(
            "r1",
            SeededIndex(
                relations=(
                    ("a.py", "b.py", "contains"),
                    ("a.py", "c.py", "method"),
                    ("b.py", "c.py", "calls"),
                )
            ),
        )
        frozen = await files.freeze("r1", "run_1")

        relations = await files.relations(
            frozen,
            {"A": frozenset({"a.py"}), "B": frozenset({"b.py"}), "C": frozenset({"c.py"})},
        )

        assert [(r.one, r.other, r.counts) for r in relations] == [("B", "C", (("calls", 1),))]

    async def test_relations_ignore_a_file_that_belongs_to_both_groups(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index("r1", SeededIndex(relations=(("shared.py", "b.py", "imports"),)))
        frozen = await files.freeze("r1", "run_1")

        relations = await files.relations(
            frozen,
            {"A": frozenset({"a.py", "shared.py"}), "B": frozenset({"b.py", "shared.py"})},
        )

        assert relations == ()

    async def test_relations_give_at_most_five_examples_in_a_fixed_order(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        calls = tuple(
            RelationExample("a.py", f"call{n}", "calls", "b.py", "target") for n in range(1, 8)
        )
        groups = {"A": frozenset({"a.py"}), "B": frozenset({"b.py"})}
        await put_index("r1", SeededIndex(labelled_relations=calls))
        first = await files.relations(await files.freeze("r1", "run_1"), groups)
        await put_index("r1", SeededIndex(labelled_relations=tuple(reversed(calls))))
        second = await files.relations(await files.freeze("r1", "run_2"), groups)

        assert MAX_EXAMPLES == 5
        assert first == second
        assert [r.counts for r in first] == [(("calls", 7),)]
        assert first[0].examples == calls[:5]

    async def test_examples_show_one_of_each_kind_first_for_relations(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index("r1", SeededIndex(labelled_relations=SIX_IMPORTS_AND_FOUR_CALLS))
        frozen = await files.freeze("r1", "run_1")

        relations = await files.relations(
            frozen, {"Payments": frozenset({"pay.py"}), "Billing": frozenset({"bill.py"})}
        )

        assert [(r.counts, r.examples) for r in relations] == [
            ((("imports", 6), ("calls", 4)), ONE_OF_EACH_KIND_FIRST)
        ]

    async def test_no_two_examples_are_equal_for_relations(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index("r1", SeededIndex(labelled_relations=GIVEN_TWICE))
        frozen = await files.freeze("r1", "run_1")

        relations = await files.relations(
            frozen, {"Payments": frozenset({"pay.py"}), "Billing": frozenset({"bill.py"})}
        )

        assert [(r.counts, r.examples) for r in relations] == [
            ((("imports", 3),), (GIVEN_TWICE[0], GIVEN_TWICE[2]))
        ]

    async def test_relations_of_unrelated_groups_are_empty(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index(
            "r1",
            SeededIndex(
                relations=(("a.py", "a2.py", "calls"), ("a.py", "lib/unplaced.py", "imports"))
            ),
        )
        frozen = await files.freeze("r1", "run_1")

        relations = await files.relations(
            frozen,
            {"A": frozenset({"a.py", "a2.py"}), "B": frozenset({"b.py"})},
        )

        assert relations == ()

    async def test_uses_and_relations_agree_on_which_pairs_exist_for_groups_that_share_no_file(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index(
            "r1",
            SeededIndex(
                relations=(
                    ("a.py", "b.py", "imports"),
                    ("b.py", "c.py", "calls"),
                    ("c.py", "d.py", "contains"),
                    ("d.py", "a.py", "method"),
                    ("a.py", "a2.py", "inherits"),
                    ("c.py", "e.py", "uses"),
                    ("e.py", "lib/unplaced.py", "imports"),
                )
            ),
        )
        frozen = await files.freeze("r1", "run_1")
        groups = {
            "A": frozenset({"a.py", "a2.py"}),
            "B": frozenset({"b.py"}),
            "C": frozenset({"c.py"}),
            "D": frozenset({"d.py"}),
            "E": frozenset({"e.py"}),
        }

        uses = await files.uses(frozen, groups)
        relations = await files.relations(frozen, groups)

        assert uses
        assert {frozenset(pair) for pair in uses} == {
            frozenset((r.one, r.other)) for r in relations
        }

    async def test_with_a_shared_file_uses_keeps_its_answer_and_relations_gives_no_pair(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index("r1", SeededIndex(relations=(("shared.py", "b.py", "imports"),)))
        frozen = await files.freeze("r1", "run_1")
        groups = {
            "A": frozenset({"a.py", "shared.py"}),
            "B": frozenset({"b.py", "shared.py"}),
        }

        assert await files.uses(frozen, groups) == frozenset({("A", "B")})
        assert await files.relations(frozen, groups) == ()

    async def test_crossings_keep_the_two_directions_apart(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index(
            "r1",
            SeededIndex(
                labelled_relations=(
                    RelationExample("pay.py", "charge()", "calls", "bill.py", "issue()"),
                    RelationExample("pay.py", "pay", "imports", "bill.py", "bill"),
                    RelationExample("pay.py", "pay", "imports", "bill.py", "Invoice"),
                )
            ),
        )
        frozen = await files.freeze("r1", "run_1")
        examples = (
            RelationExample("pay.py", "pay", "imports", "bill.py", "Invoice"),
            RelationExample("pay.py", "charge()", "calls", "bill.py", "issue()"),
            RelationExample("pay.py", "pay", "imports", "bill.py", "bill"),
        )

        outward = await files.crossings(
            frozen, frozenset({"pay.py"}), {"Billing": frozenset({"bill.py"})}
        )
        inward = await files.crossings(
            frozen, frozenset({"bill.py"}), {"Payments": frozenset({"pay.py"})}
        )

        counts = (("imports", 2), ("calls", 1))
        used = (
            ("bill.py", "Invoice", "symbol"),
            ("bill.py", "bill", "symbol"),
            ("bill.py", "issue()", "symbol"),
        )
        assert outward == (Crossing("Billing", True, counts, examples, ("pay.py",), used),)
        assert inward == (Crossing("Payments", False, counts, examples, ("bill.py",), used),)

    async def test_crossings_are_sorted_by_group_with_the_outward_one_first(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index(
            "r1",
            SeededIndex(
                relations=(
                    ("a.py", "z.py", "calls"),
                    ("z.py", "a.py", "calls"),
                    ("b.py", "a.py", "imports"),
                    ("a.py", "b.py", "imports"),
                )
            ),
        )
        frozen = await files.freeze("r1", "run_1")

        crossings = await files.crossings(
            frozen,
            frozenset({"a.py"}),
            {"Zed": frozenset({"z.py"}), "Bee": frozenset({"b.py"})},
        )

        assert [(c.other, c.outward) for c in crossings] == [
            ("Bee", True),
            ("Bee", False),
            ("Zed", True),
            ("Zed", False),
        ]

    async def test_crossings_leave_out_contains_and_method(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index(
            "r1",
            SeededIndex(
                relations=(
                    ("a.py", "b.py", "contains"),
                    ("a.py", "b.py", "method"),
                    ("a.py", "b.py", "calls"),
                )
            ),
        )
        frozen = await files.freeze("r1", "run_1")

        crossings = await files.crossings(frozen, frozenset({"a.py"}), {"B": frozenset({"b.py"})})

        assert [(c.other, c.outward, c.counts) for c in crossings] == [("B", True, (("calls", 1),))]

    async def test_crossings_ignore_a_file_that_is_inside_and_in_the_group(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index(
            "r1",
            SeededIndex(
                relations=(
                    ("shared.py", "b.py", "imports"),
                    ("a.py", "shared.py", "calls"),
                    ("a.py", "b.py", "uses"),
                )
            ),
        )
        frozen = await files.freeze("r1", "run_1")

        crossings = await files.crossings(
            frozen,
            frozenset({"a.py", "shared.py"}),
            {"B": frozenset({"b.py", "shared.py"})},
        )

        assert [(c.other, c.outward, c.counts) for c in crossings] == [("B", True, (("uses", 1),))]

    async def test_a_file_in_two_outside_groups_counts_for_each(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index("r1", SeededIndex(relations=(("a.py", "x.py", "imports"),)))
        frozen = await files.freeze("r1", "run_1")

        crossings = await files.crossings(
            frozen,
            frozenset({"a.py"}),
            {"G1": frozenset({"x.py"}), "G2": frozenset({"x.py"})},
        )

        assert [(c.other, c.outward, c.counts) for c in crossings] == [
            ("G1", True, (("imports", 1),)),
            ("G2", True, (("imports", 1),)),
        ]

    async def test_crossings_give_at_most_five_examples_in_a_fixed_order(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        calls = tuple(
            RelationExample("a.py", f"call{n}", "calls", "b.py", "target") for n in range(1, 8)
        )
        inside, outside = frozenset({"a.py"}), {"B": frozenset({"b.py"})}
        await put_index("r1", SeededIndex(labelled_relations=calls))
        first = await files.crossings(await files.freeze("r1", "run_1"), inside, outside)
        await put_index("r1", SeededIndex(labelled_relations=tuple(reversed(calls))))
        second = await files.crossings(await files.freeze("r1", "run_2"), inside, outside)

        assert first == second
        assert [c.counts for c in first] == [(("calls", 7),)]
        assert first[0].examples == calls[:MAX_EXAMPLES]

    async def test_examples_show_one_of_each_kind_first_for_crossings(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index("r1", SeededIndex(labelled_relations=SIX_IMPORTS_AND_FOUR_CALLS))
        frozen = await files.freeze("r1", "run_1")

        crossings = await files.crossings(
            frozen, frozenset({"pay.py"}), {"Billing::Billing": frozenset({"bill.py"})}
        )

        assert crossings == (
            Crossing(
                "Billing::Billing",
                True,
                (("imports", 6), ("calls", 4)),
                ONE_OF_EACH_KIND_FIRST,
                ("pay.py",),
                tuple(
                    sorted(
                        ("bill.py", t, "symbol")
                        for t in (
                            "total",
                            "refund",
                            "issue_invoice",
                            "bill",
                            "Receipt",
                            "Invoice",
                            "issue_invoice()",
                        )
                    )
                ),
            ),
        )

    async def test_no_two_examples_are_equal_for_crossings(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index("r1", SeededIndex(labelled_relations=GIVEN_TWICE))
        frozen = await files.freeze("r1", "run_1")

        crossings = await files.crossings(
            frozen, frozenset({"bill.py"}), {"Payments::Payments": frozenset({"pay.py"})}
        )

        assert crossings == (
            Crossing(
                "Payments::Payments",
                False,
                (("imports", 3),),
                (GIVEN_TWICE[0], GIVEN_TWICE[2]),
                ("bill.py",),
                (("bill.py", "Invoice", "symbol"), ("bill.py", "bill", "symbol")),
            ),
        )

    async def test_crossings_of_unrelated_files_are_empty(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index(
            "r1",
            SeededIndex(
                relations=(("a.py", "a2.py", "calls"), ("a.py", "lib/unplaced.py", "imports"))
            ),
        )
        frozen = await files.freeze("r1", "run_1")

        crossings = await files.crossings(
            frozen, frozenset({"a.py", "a2.py"}), {"B": frozenset({"b.py"})}
        )

        assert crossings == ()

    async def test_a_crossing_lists_the_inside_files_of_every_relation_not_only_of_its_examples(
        self, files: RunFiles, put_index: PutIndex, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("mage_core.runfiles.MAX_EXAMPLES", 2)
        await put_index(
            "r1",
            SeededIndex(
                labelled_relations=(
                    RelationExample("a1.py", "one()", "calls", "b.py", "target()"),
                    RelationExample("a2.py", "two()", "calls", "b.py", "target()"),
                    RelationExample("a3.py", "three()", "calls", "b.py", "target()"),
                )
            ),
        )
        frozen = await files.freeze("r1", "run_1")

        crossings = await files.crossings(
            frozen, frozenset({"a3.py", "a1.py", "a2.py"}), {"B": frozenset({"b.py"})}
        )

        assert len(crossings[0].examples) == 2
        assert crossings[0].inside_files == ("a1.py", "a2.py", "a3.py")

    async def test_an_outward_crossing_uses_the_other_sides_symbols_each_once(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index(
            "r1",
            SeededIndex(
                labelled_relations=(
                    RelationExample("pay.py", "a()", "calls", "bill.py", "Invoice", "class"),
                    RelationExample("pay.py", "b()", "calls", "bill.py", "Invoice", "class"),
                    RelationExample("pay.py", "a()", "calls", "bill.py", "issue()", "function"),
                )
            ),
        )
        frozen = await files.freeze("r1", "run_1")

        crossings = await files.crossings(
            frozen, frozenset({"pay.py"}), {"Billing": frozenset({"bill.py"})}
        )

        assert crossings[0].used == (
            ("bill.py", "Invoice", "class"),
            ("bill.py", "issue()", "function"),
        )

    async def test_an_inward_crossing_uses_the_insides_symbols(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index(
            "r1",
            SeededIndex(
                labelled_relations=(
                    RelationExample("pay.py", "a()", "calls", "bill.py", "issue()", "function"),
                    RelationExample("pay.py", "pay", "imports", "bill.py", "Invoice", "class"),
                )
            ),
        )
        frozen = await files.freeze("r1", "run_1")

        crossings = await files.crossings(
            frozen, frozenset({"bill.py"}), {"Payments": frozenset({"pay.py"})}
        )

        assert crossings[0].outward is False
        assert crossings[0].inside_files == ("bill.py",)
        assert crossings[0].used == (
            ("bill.py", "Invoice", "class"),
            ("bill.py", "issue()", "function"),
        )

    async def test_a_group_no_relation_reaches_gives_no_crossing_and_no_empty_use(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index(
            "r1",
            SeededIndex(
                labelled_relations=(
                    RelationExample("a.py", "f()", "calls", "b.py", "g()", "function"),
                )
            ),
        )
        frozen = await files.freeze("r1", "run_1")

        crossings = await files.crossings(
            frozen,
            frozenset({"a.py"}),
            {"B": frozenset({"b.py"}), "C": frozenset({"c.py"})},
        )

        assert [c.other for c in crossings] == ["B"]
        assert crossings[0].used == (("b.py", "g()", "function"),)

    async def test_the_kinds_of_a_relations_ends_are_the_graph_nodes_kinds(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index(
            "r1",
            SeededIndex(
                labelled_relations=(
                    RelationExample("a.py", "f()", "calls", "b.py", "Box", "class"),
                ),
                relations=(("a.py", "c.py", "imports"),),
            ),
        )
        frozen = await files.freeze("r1", "run_1")

        crossings = await files.crossings(
            frozen,
            frozenset({"a.py"}),
            {"B": frozenset({"b.py"}), "C": frozenset({"c.py"})},
        )

        assert [(c.other, c.used) for c in crossings] == [
            ("B", (("b.py", "Box", "class"),)),
            ("C", (("c.py", "c.py", "file"),)),
        ]
        assert crossings[0].examples[0].target_kind == "class"

    async def test_model_files_are_the_sysml_files_of_a_folder_by_relative_path(
        self, files: RunFiles, tmp_path: Path
    ) -> None:
        checkout = tmp_path / "checkout"
        (checkout / "Bookshop").mkdir(parents=True)
        (checkout / "Bookshop.sysml").write_text("package Bookshop;\n", encoding="utf-8")
        (checkout / "Bookshop" / "Payments.sysml").write_text(
            "package Payments;\n", encoding="utf-8"
        )
        (checkout / "notes.md").write_text("not a model file", encoding="utf-8")

        documents = await files.model_files(checkout)

        assert documents == (
            SysmlDocument("Bookshop.sysml", "package Bookshop;\n"),
            SysmlDocument("Bookshop/Payments.sysml", "package Payments;\n"),
        )

    async def test_written_model_files_read_back_and_replace_the_file_at_their_path(
        self, files: RunFiles, tmp_path: Path
    ) -> None:
        checkout = tmp_path / "checkout"
        checkout.mkdir()
        (checkout / "Bookshop.sysml").write_text("package Old;\n", encoding="utf-8")

        await files.write_model_files(
            checkout,
            (
                SysmlDocument("Bookshop.sysml", "package Bookshop;\n"),
                SysmlDocument("Billing.sysml", "package Billing;\n"),
            ),
        )

        assert await files.model_files(checkout) == (
            SysmlDocument("Billing.sysml", "package Billing;\n"),
            SysmlDocument("Bookshop.sysml", "package Bookshop;\n"),
        )

    async def test_a_written_model_file_at_a_nested_path_makes_its_folders(
        self, files: RunFiles, tmp_path: Path
    ) -> None:
        checkout = tmp_path / "checkout"
        checkout.mkdir()
        nested = SysmlDocument("Bookshop/Payments/Gateway.sysml", "package Gateway;\n")

        await files.write_model_files(checkout, (nested,))

        assert await files.model_files(checkout) == (nested,)

    @pytest.mark.parametrize(
        "path", ["../Outside.sysml", "Bookshop/../../Outside.sysml", "/tmp/Outside.sysml"]
    )
    async def test_a_model_file_outside_the_folder_is_refused_and_nothing_is_written(
        self, files: RunFiles, tmp_path: Path, path: str
    ) -> None:
        checkout = tmp_path / "checkout"
        checkout.mkdir()

        with pytest.raises(ValueError, match=r"Outside\.sysml"):
            await files.write_model_files(
                checkout,
                (
                    SysmlDocument("Bookshop.sysml", "package Bookshop;\n"),
                    SysmlDocument(path, "package Outside;\n"),
                ),
            )

        assert await files.model_files(checkout) == ()
        assert not (tmp_path / "Outside.sysml").exists()

    async def test_nodes_count_a_files_symbols_by_kind_and_leave_out_the_file_node(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index(
            "r1",
            SeededIndex(
                kept=frozenset({"src/a.py"}),
                symbols=(
                    ("src/a.py", "f()", "function"),
                    ("src/a.py", "g()", "function"),
                    ("src/a.py", "A", "class"),
                ),
            ),
        )
        frozen = await files.freeze("r1", "run_1")

        nodes = await files.nodes(frozen)

        assert nodes == (FileNodes("src/a.py", (("function", 2), ("class", 1)), ()),)

    async def test_nodes_order_kinds_with_the_same_count_by_kind(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index(
            "r1",
            SeededIndex(
                kept=frozenset({"src/a.py"}),
                symbols=(
                    ("src/a.py", "f()", "function"),
                    ("src/a.py", "A", "class"),
                    ("src/a.py", "X", "symbol"),
                ),
            ),
        )
        frozen = await files.freeze("r1", "run_1")

        nodes = await files.nodes(frozen)

        assert nodes == (FileNodes("src/a.py", (("class", 1), ("function", 1), ("symbol", 1)), ()),)

    async def test_nodes_list_a_files_communities_once_and_sorted(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index(
            "r1",
            SeededIndex(
                kept=frozenset({"src/a.py", "src/b.py"}),
                symbols=(
                    ("src/a.py", "f()", "function"),
                    ("src/a.py", "g()", "function"),
                    ("src/a.py", "h()", "function"),
                    ("src/b.py", "k()", "function"),
                ),
                communities={
                    "src/a.py::f()": 7,
                    "src/a.py::g()": 2,
                    "src/a.py::h()": 7,
                },
            ),
        )
        frozen = await files.freeze("r1", "run_1")

        nodes = {entry.file: entry.communities for entry in await files.nodes(frozen)}

        assert nodes == {"src/a.py": (2, 7), "src/b.py": ()}

    async def test_nodes_give_no_entry_for_an_external_node_or_a_file_that_is_not_code(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index(
            "r1",
            SeededIndex(
                kept=frozenset({"README.md", "src/a.py"}),
                graphed=frozenset({"src/a.py", "ignored/b.py"}),
                symbols=(("ignored/b.py", "g()", "function"),),
            ),
        )
        frozen = await files.freeze("r1", "run_1")

        nodes = await files.nodes(frozen)

        assert [entry.file for entry in nodes] == ["src/a.py"]

    async def test_nodes_are_listed_by_path(self, files: RunFiles, put_index: PutIndex) -> None:
        await put_index(
            "r1",
            SeededIndex(
                kept=frozenset({"b.py", "a.py"}),
                symbols=(("b.py", "f()", "function"), ("a.py", "g()", "function")),
            ),
        )
        frozen = await files.freeze("r1", "run_1")

        nodes = await files.nodes(frozen)

        assert [entry.file for entry in nodes] == ["a.py", "b.py"]

    async def test_notes_files_are_the_files_under_the_folder_by_relative_path(
        self, files: RunFiles, tmp_path: Path
    ) -> None:
        notes = tmp_path / "notes"
        (notes / "Bookshop").mkdir(parents=True)
        (notes / "Bookshop" / "Payments.md").write_text("payments", encoding="utf-8")
        (notes / "AGENTS.md").write_text("agents", encoding="utf-8")

        listed = await files.notes_files(notes)

        assert listed == ("AGENTS.md", "Bookshop/Payments.md")

    async def test_notes_files_leave_out_a_dotted_file_and_a_file_under_a_dotted_folder(
        self, files: RunFiles, tmp_path: Path
    ) -> None:
        notes = tmp_path / "notes"
        (notes / ".git").mkdir(parents=True)
        (notes / ".git" / "HEAD").write_text("ref", encoding="utf-8")
        (notes / "Bookshop" / ".cache").mkdir(parents=True)
        (notes / "Bookshop" / ".cache" / "x.md").write_text("x", encoding="utf-8")
        (notes / ".hidden.md").write_text("hidden", encoding="utf-8")
        (notes / "AGENTS.md").write_text("agents", encoding="utf-8")

        listed = await files.notes_files(notes)

        assert listed == ("AGENTS.md",)

    async def test_notes_files_of_an_empty_folder_are_empty(
        self, files: RunFiles, tmp_path: Path
    ) -> None:
        notes = tmp_path / "notes"
        notes.mkdir()

        assert await files.notes_files(notes) == ()

    async def test_notes_files_of_a_missing_folder_are_empty(
        self, files: RunFiles, tmp_path: Path
    ) -> None:
        assert await files.notes_files(tmp_path / "nothing") == ()

    async def test_model_files_leave_out_the_spec_files_of_a_folder(
        self, files: RunFiles, tmp_path: Path
    ) -> None:
        checkout = tmp_path / "checkout"
        (checkout / "Bookshop").mkdir(parents=True)
        (checkout / "Bookshop.sysml").write_text("package Bookshop;\n", encoding="utf-8")
        (checkout / "Bookshop" / "PaymentsFill.tla").write_text("MODULE", encoding="utf-8")
        (checkout / "Bookshop" / "Payments.cfg").write_text("SPECIFICATION Spec", encoding="utf-8")

        documents = await files.model_files(checkout)

        assert documents == (SysmlDocument("Bookshop.sysml", "package Bookshop;\n"),)

    async def test_texts_are_the_files_with_the_suffixes_by_relative_path(
        self, files: RunFiles, tmp_path: Path
    ) -> None:
        checkout = tmp_path / "checkout"
        (checkout / "Bookshop").mkdir(parents=True)
        (checkout / "Bookshop.sysml").write_text("package Bookshop;\n", encoding="utf-8")
        (checkout / "Bookshop" / "PaymentsFill.tla").write_text("fill", encoding="utf-8")
        (checkout / "Bookshop" / "Payments.cfg").write_text("config", encoding="utf-8")
        (checkout / "Bookshop" / "Specifications.trace.json").write_text("[]", encoding="utf-8")
        (checkout / "notes.md").write_text("not a spec file", encoding="utf-8")

        both = await files.texts(checkout, (".tla", ".cfg"))
        trace = await files.texts(checkout, (".trace.json",))

        assert both == (
            SysmlDocument("Bookshop/Payments.cfg", "config"),
            SysmlDocument("Bookshop/PaymentsFill.tla", "fill"),
        )
        assert trace == (SysmlDocument("Bookshop/Specifications.trace.json", "[]"),)

    async def test_texts_leave_out_a_dotted_file_and_a_file_under_a_dotted_folder(
        self, files: RunFiles, tmp_path: Path
    ) -> None:
        checkout = tmp_path / "checkout"
        (checkout / ".hidden").mkdir(parents=True)
        (checkout / ".hidden" / "Payments.tla").write_text("hidden", encoding="utf-8")
        (checkout / "Bookshop" / ".cache").mkdir(parents=True)
        (checkout / "Bookshop" / ".cache" / "Payments.cfg").write_text("x", encoding="utf-8")
        (checkout / "Bookshop" / ".Payments.tla").write_text("dotted", encoding="utf-8")
        (checkout / "Bookshop" / "Payments.tla").write_text("module", encoding="utf-8")

        found = await files.texts(checkout, (".tla", ".cfg"))

        assert found == (SysmlDocument("Bookshop/Payments.tla", "module"),)

    async def test_texts_of_a_suffix_no_file_has_or_of_no_suffix_are_empty(
        self, files: RunFiles, tmp_path: Path
    ) -> None:
        checkout = tmp_path / "checkout"
        checkout.mkdir()
        (checkout / "Payments.tla").write_text("module", encoding="utf-8")

        assert await files.texts(checkout, (".cfg",)) == ()
        assert await files.texts(checkout, ()) == ()

    async def test_code_graph_gives_the_frozen_graphs_nodes_and_relations(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index(
            "r1",
            SeededIndex(
                kept=frozenset({"a.py", "b.py"}),
                graphed=frozenset({"a.py", "b.py"}),
                relations=(("a.py", "b.py", "imports"),),
                labelled_relations=(
                    RelationExample("a.py", "run()", "calls", "b.py", "Bill", "class"),
                ),
                symbols=(("a.py", "run()", "function"),),
            ),
        )
        frozen = await files.freeze("r1", "run_1")

        graph = await files.code_graph(frozen)

        assert {(n.id, n.label, n.kind, n.file) for n in graph.nodes} == {
            ("os", "os", "external", None),
            ("a.py", "a.py", "file", "a.py"),
            ("b.py", "b.py", "file", "b.py"),
            (_node_id("a.py", "run()"), "run()", "function", "a.py"),
            (_node_id("b.py", "Bill"), "Bill", "class", "b.py"),
        }
        assert {(r.source, r.target, r.relation) for r in graph.relations} == {
            ("a.py", "b.py", "imports"),
            (_node_id("a.py", "run()"), _node_id("b.py", "Bill"), "calls"),
        }

    async def test_frozen_returns_none_when_run_has_not_frozen_without_mutating_state(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index("r1", SeededIndex(kept=frozenset({"a.py"}), graphed=frozenset({"a.py"})))

        assert await files.frozen("r1", "run_missing") is None
        assert await files.frozen("r1", "run_missing") is None

    async def test_frozen_returns_the_frozen_index_after_freeze(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index(
            "r1",
            SeededIndex(
                version_label="v9",
                kept=frozenset({"a.py"}),
                graphed=frozenset({"a.py"}),
            ),
        )
        frozen = await files.freeze("r1", "run_1")

        read_back = await files.frozen("r1", "run_1")

        assert read_back == frozen
        assert read_back is not None
        assert read_back.digests is not None
        assert (
            read_back.graph_sha256 == hashlib.sha256(read_back.graph_file.read_bytes()).hexdigest()
        )

    async def test_snapshot_notes_are_immutable_and_seed_notes_restores_them(
        self, files: RunFiles
    ) -> None:
        notes_1 = await files.fresh_notes("r1", "run_1")
        (notes_1 / "AGENTS.md").write_text("from run 1", encoding="utf-8")
        (notes_1 / "Bookshop").mkdir()
        (notes_1 / "Bookshop" / "Payments.md").write_text("payments note", encoding="utf-8")
        v1 = ModelVersionId("ver_1")

        await files.snapshot_notes("r1", "run_1", v1)

        # Later edits in run_1 and even a second snapshot call for v1 leave snapshot immutable
        (notes_1 / "AGENTS.md").write_text("edited after v1", encoding="utf-8")
        (notes_1 / "Extra.md").write_text("extra note", encoding="utf-8")
        (notes_1 / "Bookshop" / "Payments.md").unlink()
        await files.snapshot_notes("r1", "run_1", v1)

        seeded = await files.seed_notes("r1", "run_2", v1)
        assert seeded != notes_1
        assert await files.notes_files(seeded) == ("AGENTS.md", "Bookshop/Payments.md")
        assert (seeded / "AGENTS.md").read_text(encoding="utf-8") == "from run 1"
        assert (seeded / "Bookshop" / "Payments.md").read_text(encoding="utf-8") == "payments note"
        assert (notes_1 / "AGENTS.md").read_text(encoding="utf-8") == "edited after v1"

        # Writing during run_2 and retrying seed_notes or calling fresh_notes preserves run_2 notes
        (seeded / "NewInRun2.md").write_text("new", encoding="utf-8")
        assert await files.seed_notes("r1", "run_2", v1) == seeded
        assert await files.fresh_notes("r1", "run_2") == seeded
        assert (seeded / "NewInRun2.md").read_text(encoding="utf-8") == "new"

    async def test_seed_notes_with_empty_snapshot_yields_an_empty_notes_folder(
        self, files: RunFiles
    ) -> None:
        notes = await files.fresh_notes("r1", "run_1")
        v_empty = ModelVersionId("ver_empty")
        await files.snapshot_notes("r1", "run_1", v_empty)
        (notes / "Later.md").write_text("later", encoding="utf-8")

        seeded = await files.seed_notes("r1", "run_2", v_empty)

        assert seeded != notes
        assert await files.notes_files(seeded) == ()
        assert await files.notes_files(notes) == ("Later.md",)

    async def test_seed_notes_for_missing_snapshot_raises(self, files: RunFiles) -> None:
        with pytest.raises(NotesSnapshotNotFound) as raised:
            await files.seed_notes("r1", "run_2", ModelVersionId("missing_ver"))

        assert raised.value.repository_id == "r1"
        assert raised.value.version_id == "missing_ver"

    async def test_live_index_returns_none_when_repository_has_no_index(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        await put_index("r1", SeededIndex(kept=frozenset({"a.py"}), graphed=frozenset({"a.py"})))

        assert await files.live_index("r2") is None

    async def test_live_index_returns_read_only_view_of_current_index_without_freezing(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        seed = SeededIndex(
            version_label="v7",
            kept=frozenset({"README.md", "src/billing.py", "tests/test_billing.py"}),
            graphed=frozenset({"src/billing.py", "tests/test_billing.py"}),
            tests=frozenset({"tests/test_billing.py"}),
            manifest={"src/billing.py": "sha256:0a", "README.md": "sha256:0b"},
            report="# Communities\n",
        )
        await put_index("r1", seed)

        live = await files.live_index("r1")

        assert live is not None
        assert live.version_label == "v7"
        assert live.kept == seed.kept
        assert live.code == frozenset({"src/billing.py", "tests/test_billing.py"})
        assert live.tests == frozenset({"tests/test_billing.py"})
        assert live.manifest == seed.manifest
        assert live.digests == seed.resolved_digests
        assert live.graph_sha256 == seed.resolved_graph_sha256
        graph = await files.code_graph(live)
        assert {(n.id, n.label, n.kind, n.file) for n in graph.nodes} == {
            (n.id, n.label, n.kind, n.file) for n in seed.code_graph.nodes
        }
        assert graph.relations == seed.code_graph.relations
        assert await files.frozen("r1", "run_1") is None

    async def test_live_index_reflects_later_index_while_frozen_run_stays_unchanged(
        self, files: RunFiles, put_index: PutIndex
    ) -> None:
        first_seed = SeededIndex(
            version_label="v1",
            kept=frozenset({"a.py"}),
            graphed=frozenset({"a.py"}),
        )
        await put_index("r1", first_seed)
        frozen = await files.freeze("r1", "run_1")

        later_seed = SeededIndex(
            version_label="v2",
            kept=frozenset({"b.py"}),
            graphed=frozenset({"b.py"}),
            manifest={"b.py": "sha256:0b"},
        )
        await put_index("r1", later_seed)

        live = await files.live_index("r1")
        assert live is not None
        assert live.version_label == "v2"
        assert live.kept == frozenset({"b.py"})
        assert live.code == frozenset({"b.py"})
        assert live.digests == later_seed.resolved_digests
        assert (await files.frozen("r1", "run_1")) == frozen
