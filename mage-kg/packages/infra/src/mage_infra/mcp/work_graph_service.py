"""Confinement-enforced infra service wrapping pure `mage_modeling.work_graph` queries.

Loads a run's frozen graph (`frozen.graph_file` or `RunFiles.code_graph`), validates every
requested path, graph node file, exit file, and optional source snippet through
`code_graph.kept_file(repository, frozen.kept, path)` (verifying both the requested path and
resolved symlink target, and refusing dotted or unkept paths) and verified SHA-256 digests, and
returns compact plain text ready for `mage-work` tools.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from mage_core.cursors import decode_token, encode_token
from mage_core.index.graph import CodeGraph, GraphNode, GraphRelation, LoadedGraph, node_extents
from mage_core.index.model import VersionLabel
from mage_core.runfiles import FrozenIndex, RunFiles
from mage_core.sysml import ModelFacts
from mage_indexing.graphify_adapter import read_graph
from mage_modeling.cases import parts_of_their_own
from mage_modeling.derivation.model_files import realized
from mage_modeling.specs.names import symbol_token
from mage_modeling.work_graph import (
    ConfidenceFilter,
    ContextDirection,
    render_call_slice,
    render_graph_context,
    work_call_slice,
    work_graph_context,
)

from mage_infra.code_graph import (
    MAX_SNIPPET_CHARS as MAX_SNIPPET_CHARS,
)
from mage_infra.code_graph import (
    SLICE_SOURCE_LIMIT as SLICE_SOURCE_LIMIT,
)
from mage_infra.code_graph import (
    SourceCheckResult,
    confined_kept_path,
    load_frozen_digests,
    raw_to_code_graph,
    verify_kept_source,
)
from mage_infra.fs.threads import in_thread

_CURSOR_PREFIX = "wg1."


def _refusal(target: str) -> str:
    return (
        f"MAGE does not serve {target!r}: it does not lead to a kept non-dotted file in the "
        "repository."
    )


async def _load_raw_graph(
    frozen: FrozenIndex, run_files: RunFiles | None = None
) -> tuple[tuple[GraphNode, ...], tuple[GraphRelation, ...]]:
    if run_files is not None:
        cg = await run_files.code_graph(frozen)
        return cg.nodes, cg.relations
    raw = await in_thread(read_graph, frozen.graph_file)
    cg = raw_to_code_graph(raw)
    return cg.nodes, cg.relations


def _confine_graph(
    repository: Path,
    kept: Collection[str],
    version_label: VersionLabel,
    nodes: Sequence[GraphNode],
    relations: Sequence[GraphRelation],
) -> tuple[LoadedGraph, set[str], set[str]]:
    """Build a `LoadedGraph` keeping external nodes (`file is None`) and nodes whose `file`
    passes `code_graph.confined_kept_path` (including kept regular files deleted on disk)."""
    kept_paths: set[str] = set()
    blocked_files: set[str] = set()
    for node in nodes:
        if node.file is None or node.file in kept_paths or node.file in blocked_files:
            continue
        if confined_kept_path(repository, kept, node.file) is None:
            blocked_files.add(node.file)
        else:
            kept_paths.add(node.file)

    confined_nodes = tuple(node for node in nodes if node.file is None or node.file in kept_paths)
    kept_ids = {node.id for node in confined_nodes}
    confined_relations: list[GraphRelation] = []
    for rel in relations:
        if rel.source not in kept_ids or rel.target not in kept_ids:
            continue
        loc = _sanitize_location(repository, kept, kept_paths, rel.source_location)
        if loc == rel.source_location:
            confined_relations.append(rel)
        else:
            confined_relations.append(
                GraphRelation(
                    rel.source,
                    rel.target,
                    rel.relation,
                    confidence=rel.confidence,
                    confidence_score=rel.confidence_score,
                    source_location=loc,
                )
            )
    loaded = LoadedGraph(version_label, confined_nodes, confined_relations)
    return loaded, kept_paths, blocked_files


def _filter_kept_files(
    repository: Path, kept: Collection[str], paths: Iterable[str]
) -> frozenset[str]:
    return frozenset(p for p in paths if confined_kept_path(repository, kept, p) is not None)


def _sanitize_location(
    repository: Path,
    kept: Collection[str],
    kept_paths: Collection[str],
    location: str | None,
) -> str | None:
    if not location:
        return location
    path_part = location.rsplit(":", 1)[0]
    if path_part in kept_paths:
        return location
    if confined_kept_path(repository, kept, path_part) is not None:
        return location
    return None


def _looks_like_path(target: str, known_files: Collection[str]) -> bool:
    cleaned = target.strip()
    if not cleaned:
        return False
    if "#" in cleaned or "/" in cleaned or "\\" in cleaned or ".." in cleaned:
        return True
    if cleaned.startswith("."):
        return True
    return cleaned in known_files


def _confine_target(
    repository: Path,
    kept: Collection[str],
    target: str,
    known_files: Collection[str],
) -> tuple[str | None, str | None]:
    """Validate and canonicalize a path-like target through `code_graph.confined_kept_path`.
    Returns `(canonical_target, error_text)`."""
    cleaned = target.strip()
    if not cleaned:
        return "", None
    if "#" in cleaned:
        path_part, sym_part = cleaned.split("#", 1)
        if not path_part:
            return None, _refusal(target)
        canonical = confined_kept_path(repository, kept, path_part)
        if canonical is None:
            return None, _refusal(target)
        return f"{canonical}#{sym_part}", None
    if _looks_like_path(cleaned, known_files):
        canonical = confined_kept_path(repository, kept, cleaned)
        if canonical is None:
            return None, _refusal(target)
        return canonical, None
    return cleaned, None


def _has_blocked_symbol_match(
    target: str, nodes: Sequence[GraphNode], blocked_files: set[str]
) -> bool:
    if not blocked_files:
        return False
    cleaned = target.strip()
    tok = symbol_token(cleaned)
    return any(
        n.file in blocked_files
        and (
            n.id == cleaned
            or n.label == cleaned
            or symbol_token(n.label) == tok
            or symbol_token(n.label).rsplit(".", 1)[-1] == tok
        )
        for n in nodes
    )


@dataclass(frozen=True)
class _SnippetItem:
    path: str
    status: str  # "ok", "source_changed", "source_unavailable"
    start: int = 1
    end: int = 0
    lines: tuple[str, ...] = ()


def _params_digest(params: dict[str, object]) -> str:
    encoded = json.dumps(params, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _decode_cursor(token: str, expected_hash: str) -> tuple[int, int | None] | None:
    payload = decode_token(_CURSOR_PREFIX, token)
    if payload is None or payload.get("p") != expected_hash:
        return None
    idx = payload.get("i")
    line = payload.get("l")
    if not isinstance(idx, int) or isinstance(idx, bool) or idx < 0:
        return None
    if line is not None and (not isinstance(line, int) or isinstance(line, bool) or line < 1):
        return None
    return idx, line


def _collect_snippet_items(
    repository: Path,
    frozen: FrozenIndex,
    graph: LoadedGraph,
    node_specs: Sequence[tuple[str, str, bool]],
) -> list[_SnippetItem]:
    """Verify and collect deduplicated snippet slices for `(node_id, path, is_file)` in order."""
    digests = (
        frozen.digests if frozen.digests is not None else load_frozen_digests(frozen.graph_file)
    )
    extents = node_extents(CodeGraph(tuple(graph.nodes), graph.relations))
    verified_cache: dict[str, SourceCheckResult] = {}
    seen_ranges: set[tuple[str, int, int]] = set()
    seen_errors: set[str] = set()
    items: list[_SnippetItem] = []

    for node_id, path, is_file in node_specs:
        checked = verified_cache.get(path)
        if checked is None:
            checked = verify_kept_source(repository, frozen.kept, digests, path)
            verified_cache[path] = checked
        if checked.status != "ok":
            if path in seen_errors:
                continue
            seen_errors.add(path)
            items.append(_SnippetItem(path=path, status=checked.status))
            continue
        lines = checked.lines
        if not lines:
            continue
        if is_file:
            start, end = 1, len(lines)
        else:
            first, limit = extents.get(node_id, (1, len(lines) + 1))
            start = max(1, first)
            end = min(len(lines), max(start, limit - 1))
        key = (path, start, end)
        if key in seen_ranges:
            continue
        seen_ranges.add(key)
        items.append(_SnippetItem(path=path, status="ok", start=start, end=end, lines=lines))
    return items


def _render_snippet_page(
    items: Sequence[_SnippetItem],
    *,
    params_hash: str,
    cursor: str | None,
) -> tuple[str | None, bool]:
    """Render one page of verified snippets under `SLICE_SOURCE_LIMIT`, returning
    `(rendered_text, cursor_expired)`."""
    start_idx = 0
    resume_line: int | None = None
    if cursor is not None:
        decoded = _decode_cursor(cursor, params_hash)
        if decoded is None:
            return (
                "Cursor expired or does not match query parameters; call again without `cursor`.",
                True,
            )
        start_idx, resume_line = decoded

    if start_idx >= len(items):
        return (None if cursor is None else "No further source snippets.", False)

    blocks: list[str] = []
    used = 0
    next_idx: int | None = None
    next_line: int | None = None
    idx = start_idx

    while idx < len(items):
        item = items[idx]
        sep = 2 if blocks else 0
        if item.status == "source_changed":
            block = (
                f"Source ({item.path}): source_changed "
                "(live bytes do not match frozen SHA-256 digest)."
            )
            if blocks and used + sep + len(block) > SLICE_SOURCE_LIMIT:
                next_idx, next_line = idx, None
                break
            blocks.append(block)
            used += sep + len(block)
            idx += 1
            resume_line = None
            continue
        if item.status == "source_unavailable":
            block = (
                f"Source ({item.path}): source_unavailable (verified frozen source cannot be read)."
            )
            if blocks and used + sep + len(block) > SLICE_SOURCE_LIMIT:
                next_idx, next_line = idx, None
                break
            blocks.append(block)
            used += sep + len(block)
            idx += 1
            resume_line = None
            continue

        cur_start = resume_line if resume_line is not None else item.start
        if cur_start > item.end:
            idx += 1
            resume_line = None
            continue

        # Reserve header/closing fence length so the full block fits within remaining budget
        header_probe = f"Source ({item.path}:{cur_start}-{item.end}):\n````\n"
        closing = "\n````"
        overhead = sep + len(header_probe) + len(closing)
        avail = SLICE_SOURCE_LIMIT - used - overhead
        shown_lines: list[str] = []
        lines_len = 0
        for line_no in range(cur_start, item.end + 1):
            formatted = f"{line_no}\t{item.lines[line_no - 1]}"
            add = len(formatted) + (1 if shown_lines else 0)
            if lines_len + add <= avail:
                shown_lines.append(formatted)
                lines_len += add
            else:
                break

        if not shown_lines:
            if blocks:
                next_idx, next_line = idx, cur_start
                break
            # Single line exceeds SLICE_SOURCE_LIMIT on an empty page: trim to fit for progress
            single_avail = max(1, avail)
            raw_line = f"{cur_start}\t{item.lines[cur_start - 1]}"[:single_avail]
            blocks.append(f"Source ({item.path}:{cur_start}-{cur_start}):\n````\n{raw_line}\n````")
            if cur_start < item.end:
                next_idx, next_line = idx, cur_start + 1
            elif idx + 1 < len(items):
                next_idx, next_line = idx + 1, None
            break

        shown_end = cur_start + len(shown_lines) - 1
        body = "\n".join(shown_lines)
        block = f"Source ({item.path}:{cur_start}-{shown_end}):\n````\n{body}\n````"
        blocks.append(block)
        used += sep + len(block)
        if shown_end < item.end:
            next_idx, next_line = idx, shown_end + 1
            break
        idx += 1
        resume_line = None

    text = "\n\n".join(blocks)
    if next_idx is not None:
        token = encode_token(
            _CURSOR_PREFIX,
            cast("dict[str, object]", {"p": params_hash, "i": next_idx, "l": next_line}),
        )
        text = (
            f"{text}\n\nSource snippets truncated at {SLICE_SOURCE_LIMIT:,} chars; "
            f"call again with cursor={token!r} for remaining source."
        )
    return text, False


def _build_part_of_file(
    facts: ModelFacts | None, kept_code: frozenset[str]
) -> dict[str, str] | None:
    if facts is None:
        return None
    candidates: list[tuple[int, str, frozenset[str]]] = []
    for part_name in parts_of_their_own(facts):
        held = realized(facts, part_name, kept_code)
        if held:
            candidates.append((len(held), part_name, held))
    candidates.sort()
    mapping: dict[str, str] = {}
    for _, part_name, held in candidates:
        for path in held:
            mapping.setdefault(path, part_name)
    return mapping


def _graph_file_exits(
    graph: LoadedGraph,
    files: frozenset[str],
) -> dict[str, list[tuple[str, int, str]]]:
    found: dict[str, list[tuple[str, int, str]]] = {}
    for node in graph.nodes:
        if node.file in files and node.kind != "file" and node.exits:
            sym = symbol_token(node.label)
            items = found.setdefault(node.file, [])
            for ex in node.exits:
                desc = f"{ex.kind}: {ex.text}" if ex.text else ex.kind
                items.append((sym, ex.line, desc))
    return found


async def load_work_context(
    repository: Path,
    frozen: FrozenIndex,
    facts: ModelFacts | None,
    target: str,
    *,
    direction: ContextDirection = "both",
    depth: int = 1,
    min_confidence: ConfidenceFilter = "all",
    max_nodes: int = 80,
    max_edges: int = 200,
    include_source: bool = True,
    cursor: str | None = None,
    run_files: RunFiles | None = None,
) -> str:
    """Load `frozen.graph_file`, confine all paths via `code_graph.confined_kept_path`, and
    render `work_graph_context` (with verified source snippets bounded to `SLICE_SOURCE_LIMIT`)."""
    del facts
    raw_nodes, raw_relations = await _load_raw_graph(frozen, run_files)
    all_graph_files = {n.file for n in raw_nodes if n.file is not None} | set(frozen.kept)
    confined_target, refusal = await in_thread(
        _confine_target, repository, frozen.kept, target, all_graph_files
    )
    if refusal is not None or confined_target is None:
        return refusal or _refusal(target)

    confined_graph, _, blocked_files = await in_thread(
        _confine_graph,
        repository,
        frozen.kept,
        VersionLabel(frozen.version_label),
        raw_nodes,
        raw_relations,
    )
    context = work_graph_context(
        confined_graph,
        confined_target,
        direction=direction,
        depth=depth,
        min_confidence=min_confidence,
        max_nodes=max_nodes,
        max_edges=max_edges,
    )
    if context.status == "not_found" and _has_blocked_symbol_match(
        confined_target, raw_nodes, blocked_files
    ):
        return _refusal(target)

    rendered = render_graph_context(context)
    if include_source and context.status == "ok":
        node_specs = [
            (n.node_id, n.file, n.kind == "file") for n in context.nodes if n.file is not None
        ]
        if node_specs:
            p_hash = _params_digest(
                {
                    "tool": "graph_context",
                    "target": confined_target,
                    "direction": direction,
                    "depth": depth,
                    "min_confidence": min_confidence,
                    "max_nodes": max_nodes,
                    "max_edges": max_edges,
                    "version": frozen.version_label,
                }
            )
            items = await in_thread(
                _collect_snippet_items, repository, frozen, confined_graph, node_specs
            )
            snippet_page, expired = _render_snippet_page(items, params_hash=p_hash, cursor=cursor)
            if expired:
                assert snippet_page is not None
                return snippet_page
            if cursor is not None:
                return f"Continued source snippets for {confined_target}:\n\n{snippet_page}"
            if snippet_page:
                rendered = f"{rendered}\n\n{snippet_page}"
    return rendered


async def load_call_slice(
    repository: Path,
    frozen: FrozenIndex,
    facts: ModelFacts | None,
    entry_symbol: str,
    *,
    part: str | None = None,
    part_files: frozenset[str] | None = None,
    max_depth: int = 4,
    min_confidence: ConfidenceFilter = "all",
    max_nodes: int = 80,
    max_edges: int = 200,
    include_exits: bool = True,
    include_source: bool = True,
    cursor: str | None = None,
    run_files: RunFiles | None = None,
) -> str:
    """Load `frozen.graph_file`, confine all paths via `code_graph.confined_kept_path`, attach
    AST/regex exits for kept files in the part, and render `work_call_slice`."""
    raw_nodes, raw_relations = await _load_raw_graph(frozen, run_files)
    all_graph_files = {n.file for n in raw_nodes if n.file is not None} | set(frozen.kept)
    confined_entry, refusal = await in_thread(
        _confine_target, repository, frozen.kept, entry_symbol, all_graph_files
    )
    if refusal is not None or confined_entry is None:
        return refusal or _refusal(entry_symbol)

    confined_graph, kept_paths, blocked_files = await in_thread(
        _confine_graph,
        repository,
        frozen.kept,
        VersionLabel(frozen.version_label),
        raw_nodes,
        raw_relations,
    )
    kept_code = frozenset(p for p in (frozen.code - frozen.tests) if p in kept_paths)

    if part_files is not None:
        resolved_part_files = await in_thread(
            _filter_kept_files, repository, frozen.kept, part_files
        )
    elif part is not None and facts is not None:
        resolved_part_files = realized(facts, part, kept_code)
    else:
        resolved_part_files = kept_code

    part_of_file = _build_part_of_file(facts, kept_code)
    file_exits = (
        _graph_file_exits(confined_graph, resolved_part_files)
        if include_exits and resolved_part_files
        else None
    )

    sliced = work_call_slice(
        confined_graph,
        resolved_part_files,
        confined_entry,
        max_depth=max_depth,
        min_confidence=min_confidence,
        max_nodes=max_nodes,
        max_edges=max_edges,
        part_of_file=part_of_file,
        file_exits=file_exits,
    )
    if sliced.status == "not_found" and _has_blocked_symbol_match(
        confined_entry, raw_nodes, blocked_files
    ):
        return _refusal(entry_symbol)

    rendered = render_call_slice(sliced)
    if include_source and sliced.status == "ok":
        ordered_nodes = [
            n
            for n in (sliced.entry, *sliced.internal_helpers)
            if n is not None and n.file is not None
        ]
        node_specs = [(n.node_id, n.file, n.kind == "file") for n in ordered_nodes if n.file]
        if node_specs:
            p_hash = _params_digest(
                {
                    "tool": "call_slice",
                    "entry_symbol": confined_entry,
                    "part": part,
                    "part_files": sorted(resolved_part_files),
                    "max_depth": max_depth,
                    "min_confidence": min_confidence,
                    "max_nodes": max_nodes,
                    "max_edges": max_edges,
                    "include_exits": include_exits,
                    "version": frozen.version_label,
                }
            )
            items = await in_thread(
                _collect_snippet_items, repository, frozen, confined_graph, node_specs
            )
            snippet_page, expired = _render_snippet_page(items, params_hash=p_hash, cursor=cursor)
            if expired:
                assert snippet_page is not None
                return snippet_page
            if cursor is not None:
                return f"Continued source snippets for {confined_entry}:\n\n{snippet_page}"
            if snippet_page:
                rendered = f"{rendered}\n\n{snippet_page}"
    return rendered
