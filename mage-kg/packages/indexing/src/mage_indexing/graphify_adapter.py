"""The graphify adapter: the one module that imports graphify (an import-linter contract).

It runs graphify's own pipeline over a folder, in the order the spec fixes (section 8, "Step 1:
Index"): graphify's walk (`detect`), one
full extraction, the rationale strip, graphify's build, its analyses and report, its writer and its
manifest. MAGE adds nothing to the graph.

Three places leave graphify's most-used path, and each has its own tests:
- `is_test_path` delegates to `graphify.paths._is_test_path`, and raises `GraphifyPatchError`
  when an upgrade removes or renames it;
- `to_json(original_links=…)` is asked to keep every raw relation whose two ends are nodes;
- MAGE calls graphify's steps in sequence instead of running its single command.

graphify prints, so every call runs with stdout and stderr redirected; what it printed is logged
at DEBUG. The three files are written under temporary names in the output folder and renamed,
`graph.json` last, so a reader that finds `graph.json` finds the report and manifest of the same
index or a newer one. graphify keeps a per-process word-count index under `GRAPHIFY_OUT`, which
the worker points into app data; `build_index` also hands graphify its output folder's `cache`
as the cache root, so its scratch stays there whatever `GRAPHIFY_OUT` holds. POSIX only.

The read side (`read_graph`, `search`) reads a `graph.json` back. Kind and language are worked out
there, from what graphify computed and keeps, never from a table or a rule of MAGE's:
- kind: `external` for a node with no source file; `class` from graphify's `_callable_class`
  marker; `function` from its `_callable` marker; `file` when graphify's own file-node test
  (`build._is_file_node_label`) says the node stands for its file; otherwise `symbol`;
- language: the name graphify's language table (`rcfile.LANGUAGE_ALIASES`, a name per canonical
  extension) gives the file's extension, or else the one named language whose canonical extension
  graphify's extension table (`extract._DISPATCH`) hands to the same extractor; `None` when there is
  none or more than one (`.tsx` is parsed like both `.js` and `.ts`).
`search` is graphify's own query scoring (`serve._read_graph`, `_query_terms`, `_score_nodes`).
"""

import contextlib
import functools
import hashlib
import io
import json
import logging
import re
import tempfile
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path, PurePosixPath
from typing import Any, Literal, cast

from graphify import (  # pyright: ignore[reportMissingTypeStubs] - graphify ships no types
    analyze,
    build,
    cluster,
    detect,
    export,
    extract,
    paths,
    rcfile,
    report,
    serve,
)
from mage_core.index.graph import ExitKind, NodeExit, NodeKind, NodeObservation, ObservationKind
from mage_core.index.model import IndexPhase

from mage_indexing.ast_spans import TreeSitterSpec, enrich_extraction

_QuietStep = IndexPhase | Literal["search"]
GRAPH_FILE = "graph.json"
REPORT_FILE = "report.md"
MANIFEST_FILE = "manifest.json"
DIGESTS_FILE = "digests.json"

_CACHE_FOLDER = "cache"
_TEMPORARY_PREFIX = ".writing-"
_LABEL_LENGTH = 16
_GOD_NODES = 8
_SURPRISES = 5

_IS_TEST_PATH = "_is_test_path"

_log = logging.getLogger(__name__)


class GraphifyPatchError(RuntimeError):
    """graphify no longer has a private function the adapter calls."""


@dataclass(frozen=True)
class WalkReport:
    """What graphify's walk saw. Every path is relative to the repository, in POSIX form."""

    kept: tuple[str, ...]
    """Every file the walk kept (every kind, and the unclassified ones), sorted."""
    code: tuple[str, ...]
    """The subset graphify classifies as code, sorted."""
    unclassified: tuple[str, ...]
    sensitive: tuple[str, ...]
    """graphify's skipped-as-sensitive entries; some carry its reason after the path."""
    ignored: tuple[str, ...]
    """Files and folders an ignore rule dropped; a folder ends in `/`."""
    pruned_dirs: tuple[str, ...]
    """Folders graphify prunes as noise; each ends in `/`."""
    walk_errors: tuple[str, ...]


@dataclass(frozen=True)
class IndexReport:
    """One index of a folder, as `build_index` wrote it."""

    version_label: str
    """16 hex characters: one digest over every kept file's path and content hash."""
    graphify_version: str
    walk: WalkReport
    nodes: int
    relations: int
    """The relations written."""
    relations_dropped: int
    """Raw relations (after the rationale strip) with an end that is not a written node."""
    rationale_stripped: int
    failed_sources: int
    skipped_sources: int
    report_sha256: str = ""
    manifest_sha256: str = ""
    digests_sha256: str = ""
    graph_sha256: str = ""


def is_test_path(path: str) -> bool:
    """Whether graphify's own path rule (`graphify.paths._is_test_path`) marks `path` as a test
    file. Raises `GraphifyPatchError` naming `_is_test_path` when an upgrade removes or renames
    it."""
    rule = getattr(paths, _IS_TEST_PATH, None)
    if not callable(rule):
        raise GraphifyPatchError(
            f"graphify.paths has no {_IS_TEST_PATH}: cannot classify test files"
        )
    return bool(rule(path))


def walk(root: Path) -> WalkReport:
    """graphify's walk of `root`.

    graphify binds its word-count index to the walk's cache root and writes it out later (when
    another root comes along, or at exit); without one it would bind to `root` and write a
    `graphify-out/` folder into the repository. The walk's cache root is a temporary folder,
    gone by then, and graphify writes nothing for a root that has gone."""
    with tempfile.TemporaryDirectory(prefix="mage-walk-") as scratch:
        detected = _detect(root, cache_root=Path(scratch))
    return _walk_report(detected)


def build_index(
    root: Path, out_dir: Path, *, on_phase: Callable[[IndexPhase], None]
) -> IndexReport:
    """Index `root` with graphify's pipeline into `out_dir` (`graph.json`, the report, the
    manifest and graphify's per-file cache), calling `on_phase` as each phase starts."""
    out_dir.mkdir(parents=True, exist_ok=True)
    cache_root = out_dir / _CACHE_FOLDER
    graph_path = out_dir / GRAPH_FILE

    on_phase("walk")
    detected = _detect(root, cache_root=cache_root)

    on_phase("extract")
    code = [Path(path) for path in detected["files"]["code"]]
    extraction = _quietly(
        "extract",
        lambda: _call(extract, "extract", code, cache_root=cache_root, root=root, parallel=True),
    )
    rationale = {node["id"] for node in extraction["nodes"] if _is_rationale(node)}
    extraction["nodes"] = [node for node in extraction["nodes"] if node["id"] not in rationale]
    extraction["edges"] = [
        edge
        for edge in extraction["edges"]
        if edge["source"] not in rationale and edge["target"] not in rationale
    ]
    scan_root = Path(detected["scan_root"])
    walk_report = _walk_report(detected)
    test_files = frozenset(p for p in walk_report.code if is_test_path(p))
    enrich_extraction(extraction, scan_root, tree_sitter_specs(), test_files=test_files)

    on_phase("build")
    graph = _quietly("build", lambda: _call(build, "build_from_json", extraction, root=root))

    on_phase("analyse")
    previous = _previous_communities(graph_path)

    def analyse() -> tuple[Any, ...]:
        communities = _call(cluster, "cluster", graph)
        if previous:
            communities = _call(cluster, "remap_communities_to_previous", communities, previous)
        labels = _call(cluster, "label_communities_by_hub", graph, communities)
        cohesion = _call(cluster, "score_all", graph, communities)
        gods = _call(analyze, "god_nodes", graph, _GOD_NODES)
        surprises = _call(analyze, "surprising_connections", graph, communities, _SURPRISES)
        # the report finds the capped import cycles itself (graphify.report.generate)
        questions = _call(analyze, "suggest_questions", graph, communities, labels)
        text = _call(
            report,
            "generate",
            graph,
            communities,
            cohesion,
            labels,
            gods,
            surprises,
            detected,
            {},
            str(root),
            suggested_questions=questions,
        )
        return communities, labels, text

    communities, labels, report_text = _quietly("analyse", analyse)

    on_phase("write")
    staged = {name: out_dir / f"{_TEMPORARY_PREFIX}{name}" for name in _WRITE_ORDER}
    for path in staged.values():
        path.unlink(missing_ok=True)
    staged[REPORT_FILE].write_text(report_text, encoding="utf-8")
    _quietly(
        "write",
        lambda: _call(
            export,
            "to_json",
            graph,
            communities,
            str(staged[GRAPH_FILE]),
            force=True,
            community_labels=labels,
            original_links=extraction["edges"],
        ),
    )
    _quietly(
        "write",
        lambda: _call(
            detect,
            "save_manifest",
            detected["files"],
            str(staged[MANIFEST_FILE]),
            kind="ast",
            root=root,
        ),
    )
    manifest: dict[str, Any] = _quietly(
        "write", lambda: _call(detect, "load_manifest", str(staged[MANIFEST_FILE]), root=root)
    )
    file_digests = _file_digests(scan_root, walk_report.kept)
    staged[DIGESTS_FILE].write_text(json.dumps(file_digests, sort_keys=True), encoding="utf-8")
    version_label = _version_label(
        manifest, root=scan_root, kept=walk_report.kept, digests=file_digests
    )
    artifact_digests = {name: _sha256_file(staged[name]) for name in _WRITE_ORDER}
    written = json.loads(staged[GRAPH_FILE].read_text(encoding="utf-8"))
    for name in _WRITE_ORDER:
        staged[name].replace(out_dir / name)

    node_ids = {node["id"] for node in written["nodes"]}
    return IndexReport(
        version_label=version_label,
        graphify_version=metadata.version("graphifyy"),
        walk=walk_report,
        nodes=len(written["nodes"]),
        relations=len(written["links"]),
        relations_dropped=sum(
            1
            for edge in extraction["edges"]
            if edge["source"] not in node_ids or edge["target"] not in node_ids
        ),
        rationale_stripped=len(rationale),
        failed_sources=len(extraction.get("failed_sources", ())),
        skipped_sources=len(extraction.get("skipped_sources", ())),
        report_sha256=artifact_digests[REPORT_FILE],
        manifest_sha256=artifact_digests[MANIFEST_FILE],
        digests_sha256=artifact_digests[DIGESTS_FILE],
        graph_sha256=artifact_digests[GRAPH_FILE],
    )


_WRITE_ORDER = (REPORT_FILE, MANIFEST_FILE, DIGESTS_FILE, GRAPH_FILE)
"""The order the staged files are renamed in: `graph.json` last."""

MAX_GRAPH_BYTES = 512 * 1024 * 1024
"""The largest `graph.json` the read side loads (graphify's own default cap is the same)."""

_LINE = re.compile(r"L(\d+)")
"""graphify's `source_location` (`L12`); graphify parses it with the same pattern."""


class GraphTooLarge(RuntimeError):
    """A `graph.json` is larger than `MAX_GRAPH_BYTES`; it is not read."""


@dataclass(frozen=True)
class RawNode:
    """One node of `graph.json`, with the kind and language worked out on read."""

    id: str
    label: str
    kind: NodeKind
    language: str | None
    file: str | None
    """The node's source file, relative to the repository; `None` for an external."""
    line: int | None
    community: int | None
    end_line: int | None = None
    exits: tuple[NodeExit, ...] = ()
    observations: tuple[NodeObservation, ...] = ()


@dataclass(frozen=True)
class RawRelation:
    source: str
    target: str
    relation: str
    """graphify's name for it (`calls`, `imports`, `contains`, …), in its true direction."""
    confidence: str | None = None
    confidence_score: float | None = None
    source_location: str | None = None


@dataclass(frozen=True)
class RawGraph:
    nodes: tuple[RawNode, ...]
    relations: tuple[RawRelation, ...]


def read_graph(graph_file: Path) -> RawGraph:
    """The nodes and relations of `graph_file`, in graphify's order. Raises `GraphTooLarge` for a
    file over `MAX_GRAPH_BYTES`, before reading it."""
    _refuse_too_large(graph_file)
    data: dict[str, Any] = _call(paths, "read_graph_json", graph_file)
    links: list[dict[str, Any]] = data.get("links", data.get("edges", []))
    return RawGraph(
        nodes=tuple(_raw_node(node) for node in data["nodes"]),
        relations=tuple(_raw_relation(link) for link in links),
    )


def _raw_relation(link: dict[str, Any]) -> RawRelation:
    confidence = link.get("confidence")
    score = link.get("confidence_score")
    location = link.get("source_location")
    return RawRelation(
        # graphify stashes the true ends in `_src` and `_tgt` where storage swapped them
        source=link.get("_src", link["source"]),
        target=link.get("_tgt", link["target"]),
        relation=link["relation"],
        confidence=confidence if isinstance(confidence, str) and confidence else None,
        confidence_score=(
            float(score) if isinstance(score, int | float) and not isinstance(score, bool) else None
        ),
        source_location=location if isinstance(location, str) and location else None,
    )


def search(graph_file: Path, text: str, *, limit: int) -> tuple[str, ...]:
    """The ids of the nodes graphify's query scoring ranks for `text`, best first, at most `limit`;
    nodes that score nothing are left out."""
    if limit <= 0:
        return ()
    _refuse_too_large(graph_file)
    terms: list[str] = _call(serve, "_query_terms", text)
    if not terms:
        return ()
    graph = _quietly("search", lambda: _call(serve, "_read_graph", str(graph_file)))
    ranked: list[tuple[float, str]] = _call(serve, "_score_nodes", graph, terms)
    return tuple(node_id for _, node_id in ranked[:limit])


_PRINTING = threading.RLock()
"""Held while graphify's printing is caught: redirecting stdout is process-wide."""


def _refuse_too_large(graph_file: Path) -> None:
    size = graph_file.stat().st_size
    if size > MAX_GRAPH_BYTES:
        raise GraphTooLarge(f"{graph_file} is {size} bytes, over the {MAX_GRAPH_BYTES}-byte limit")


def _raw_node(node: dict[str, Any]) -> RawNode:
    source_file: str | None = node.get("source_file") or None
    location = _LINE.match(str(node.get("source_location") or ""))
    raw_end = node.get("end_line")
    end_line = raw_end if isinstance(raw_end, int) and not isinstance(raw_end, bool) else None
    return RawNode(
        id=node["id"],
        label=node.get("label") or node["id"],
        kind=_kind(node, source_file),
        language=_language(source_file) if source_file else None,
        file=source_file,
        line=int(location.group(1)) if location else None,
        community=node.get("community"),
        end_line=end_line,
        exits=_raw_exits(node.get("exits")),
        observations=_raw_observations(node.get("observations")),
    )


_VALID_EXIT_KINDS: frozenset[str] = frozenset({"return", "throw", "catch", "end"})
_VALID_OBSERVATION_KINDS: frozenset[str] = frozenset({"assert", "verify", "raises"})


def _raw_entries[T](
    raw: object, valid_kinds: frozenset[str], build_entry: Callable[[int, str, str], T]
) -> tuple[T, ...]:
    if not isinstance(raw, list):
        return ()
    found: list[T] = []
    for entry in cast(list[object], raw):
        if not isinstance(entry, dict):
            continue
        entry_dict = cast(dict[str, Any], entry)
        line = entry_dict.get("line")
        kind = entry_dict.get("kind")
        text = entry_dict.get("text")
        if (
            isinstance(line, int)
            and not isinstance(line, bool)
            and isinstance(kind, str)
            and kind in valid_kinds
            and isinstance(text, str)
        ):
            found.append(build_entry(line, kind, text))
    return tuple(found)


def _raw_exits(raw: object) -> tuple[NodeExit, ...]:
    return _raw_entries(
        raw,
        _VALID_EXIT_KINDS,
        lambda line, kind, text: NodeExit(line=line, kind=cast(ExitKind, kind), text=text),
    )


def _raw_observations(raw: object) -> tuple[NodeObservation, ...]:
    return _raw_entries(
        raw,
        _VALID_OBSERVATION_KINDS,
        lambda line, kind, text: NodeObservation(
            line=line, kind=cast(ObservationKind, kind), text=text
        ),
    )


_GRAPHIFY_CONFIG_EXTENSIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("_PYTHON_CONFIG", (".py",)),
    ("_JS_CONFIG", (".js", ".jsx", ".mjs", ".cjs")),
    ("_TS_CONFIG", (".ts", ".mts", ".cts")),
    ("_TSX_CONFIG", (".tsx",)),
    ("_JAVA_CONFIG", (".java",)),
    ("_GROOVY_CONFIG", (".groovy", ".gradle")),
    ("_C_CONFIG", (".c", ".h")),
    ("_CPP_CONFIG", (".cpp", ".cc", ".cxx", ".hpp", ".cu", ".cuh", ".metal")),
    ("_RUBY_CONFIG", (".rb", ".rake")),
    ("_CSHARP_CONFIG", (".cs",)),
    ("_KOTLIN_CONFIG", (".kt", ".kts")),
    ("_SCALA_CONFIG", (".scala",)),
    ("_PHP_CONFIG", (".php",)),
    ("_LUA_CONFIG", (".lua", ".luau", ".toc")),
    ("_SWIFT_CONFIG", (".swift",)),
)


def _spec_from_graphify_config(config_name: str) -> TreeSitterSpec:
    cfg = getattr(extract, config_name, None)
    if cfg is None:
        raise GraphifyPatchError(f"graphify.extract has no {config_name}: cannot extract AST spans")
    required = (
        "ts_module",
        "ts_language_fn",
        "class_types",
        "function_types",
        "body_field",
        "body_fallback_child_types",
        "function_boundary_types",
        "name_field",
        "name_fallback_child_types",
    )
    for attr in required:
        if not hasattr(cfg, attr):
            raise GraphifyPatchError(
                f"graphify.extract.{config_name} has no {attr}: cannot extract AST spans"
            )
    return TreeSitterSpec(
        ts_module=str(cfg.ts_module),
        ts_language_fn=str(cfg.ts_language_fn),
        class_types=frozenset(cfg.class_types),
        function_types=frozenset(cfg.function_types),
        body_field=str(cfg.body_field),
        body_fallback_child_types=tuple(cfg.body_fallback_child_types),
        function_boundary_types=frozenset(cfg.function_boundary_types),
        name_field=str(cfg.name_field),
        name_fallback_child_types=tuple(cfg.name_fallback_child_types),
    )


@functools.cache
def tree_sitter_specs() -> Mapping[str, TreeSitterSpec]:
    """Build the extension -> `TreeSitterSpec` mapping from graphify's bundled configs."""
    specs: dict[str, TreeSitterSpec] = {}
    for config_name, extensions in _GRAPHIFY_CONFIG_EXTENSIONS:
        spec = _spec_from_graphify_config(config_name)
        for ext in extensions:
            specs[ext] = spec
    specs[".go"] = TreeSitterSpec(
        ts_module="tree_sitter_go",
        ts_language_fn="language",
        class_types=frozenset({"type_spec", "type_declaration"}),
        function_types=frozenset({"function_declaration", "method_declaration"}),
        body_field="body",
        function_boundary_types=frozenset(
            {"function_declaration", "method_declaration", "func_literal"}
        ),
    )
    specs[".rs"] = TreeSitterSpec(
        ts_module="tree_sitter_rust",
        ts_language_fn="language",
        class_types=frozenset(
            {"struct_item", "enum_item", "trait_item", "union_item", "type_item"}
        ),
        function_types=frozenset({"function_item", "function_signature_item"}),
        body_field="body",
        function_boundary_types=frozenset({"function_item", "closure_expression"}),
    )
    return specs


def _kind(node: dict[str, Any], source_file: str | None) -> NodeKind:
    if source_file is None:
        return "external"
    if node.get("_callable_class"):
        return "class"
    if node.get("_callable"):
        return "function"
    if _call(build, "_is_file_node_label", node.get("label"), source_file):
        return "file"
    return "symbol"


def _language(source_file: str) -> str | None:
    suffix = PurePosixPath(source_file).suffix
    return _languages().get(suffix) or _languages().get(suffix.lower())


@functools.cache
def _languages() -> Mapping[str, str]:
    """Each extension graphify extracts, to the language it is in by graphify's own tables."""
    named: dict[str, str] = {}
    aliases: dict[str, str] = rcfile.LANGUAGE_ALIASES
    for name, extension in aliases.items():
        named.setdefault(extension, name)  # graphify lists a language's main name first
    dispatch: dict[str, object] = vars(extract)["_DISPATCH"]
    by_extractor: dict[int, set[str]] = {}
    for extension, name in named.items():
        if extension in dispatch:
            by_extractor.setdefault(id(dispatch[extension]), set()).add(name)
    languages = dict(named)
    for extension, extractor in dispatch.items():
        if (
            extension.lower() not in named
            and len(same := by_extractor.get(id(extractor), set())) == 1
        ):
            languages[extension] = next(iter(same))
    return languages


def _sha256_file(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _file_digests(root: Path, kept: tuple[str, ...]) -> dict[str, str]:
    return {path: _sha256_file(root / path) for path in sorted(kept)}


def _version_label(
    manifest: Mapping[str, object],
    *,
    root: Path,
    kept: tuple[str, ...],
    digests: Mapping[str, str] | None = None,
) -> str:
    """One digest over kept paths, using SHA-256 of file bytes when graphify has no usable hash."""
    pairs: list[tuple[str, str]] = []
    for path in sorted(kept):
        file = root / path
        entry = manifest.get(str(file))
        content_hash = (
            cast(dict[str, object], entry).get("ast_hash") if isinstance(entry, dict) else None
        )
        if not isinstance(content_hash, str) or not content_hash:
            content_hash = digests[path] if digests is not None else _sha256_file(file)
        pairs.append((path, content_hash))
    payload = json.dumps(pairs).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:_LABEL_LENGTH]


def _detect(root: Path, *, cache_root: Path | None) -> dict[str, Any]:
    return _quietly(
        "walk",
        lambda: _call(detect, "detect", root, extra_excludes=["/.mage/"], cache_root=cache_root),
    )


def _walk_report(detected: dict[str, Any]) -> WalkReport:
    scan_root = cast(str, detected["scan_root"])
    files = cast(dict[str, list[str]], detected["files"])
    unclassified = cast(list[str], detected["unclassified"])

    def relative(entries: Iterable[str]) -> tuple[str, ...]:
        return tuple(sorted(_relative(entry, scan_root) for entry in entries))

    return WalkReport(
        kept=relative([path for paths in files.values() for path in paths] + unclassified),
        code=relative(files["code"]),
        unclassified=relative(unclassified),
        sensitive=relative(detected["skipped_sensitive"]),
        ignored=relative(detected["ignored"]),
        pruned_dirs=relative(detected["pruned_noise_dirs"]),
        walk_errors=relative(detected["walk_errors"]),
    )


def _relative(entry: str, scan_root: str) -> str:
    """`entry` with the scan root taken off its front (POSIX paths, so already in POSIX form);
    an entry outside the root is kept as graphify wrote it."""
    return entry.removeprefix(scan_root.rstrip("/") + "/")


def _is_rationale(node: dict[str, Any]) -> bool:
    return node.get("file_type") == "rationale"


def _previous_communities(graph_path: Path) -> dict[str, int]:
    """Each node's community in the `graph.json` already there, for graphify's remap."""
    if not graph_path.is_file():
        return {}
    data = json.loads(graph_path.read_text(encoding="utf-8"))
    return {
        node["id"]: node["community"] for node in data["nodes"] if node.get("community") is not None
    }


def _call(module: object, name: str, *args: object, **kwargs: object) -> Any:
    function: Callable[..., Any] = getattr(module, name)
    return function(*args, **kwargs)


def _quietly[T](step: _QuietStep, run: Callable[[], T]) -> T:
    """Run `run` with graphify's printing caught, and log it at DEBUG."""
    caught = io.StringIO()
    try:
        with _PRINTING, contextlib.redirect_stdout(caught), contextlib.redirect_stderr(caught):
            return run()
    finally:
        if text := caught.getvalue():
            _log.debug("graphify printed during %s:\n%s", step, text)
