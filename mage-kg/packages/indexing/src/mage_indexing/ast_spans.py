"""Tree-sitter AST span, exit, and test-observation enrichment for extracted code-graph nodes.

Reads each source file once from `scan_root`, parses it with the language's tree-sitter grammar
described by a `TreeSitterSpec` (never importing `graphify`), sets `end_line` on matched class
and callable nodes, extracts AST `exits` (`return`, `throw`, `catch`, `end`) from callable
bodies while stopping at nested function/lambda/closure boundaries, and for files in `test_files`
extracts AST `observations` (`assert`, `verify`, `raises`) assigned to the innermost containing
callable node (or the file node for top-level assertions).
"""

from __future__ import annotations

import functools
import importlib
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from mage_core.index.graph import ExitKind, NodeExit, NodeObservation, ObservationKind
from tree_sitter import Language, Node, Parser

_LINE = re.compile(r"L(\d+)")

_COMMENT_TYPES = frozenset({"comment", "line_comment", "block_comment"})
_STRING_TYPES = frozenset(
    {
        "string",
        "string_literal",
        "raw_string_literal",
        "interpreted_string_literal",
        "template_string",
        "verbatim_string_literal",
        "line_string_literal",
        "multi_line_string_literal",
        "encapsed_string",
        "character_literal",
    }
)
_CALL_TYPES = frozenset(
    {
        "call",
        "call_expression",
        "method_invocation",
        "invocation_expression",
        "function_call_expression",
        "member_call_expression",
        "scoped_call_expression",
    }
)
_MEMBER_EXPR_TYPES = frozenset(
    {
        "attribute",
        "member_expression",
        "member_access_expression",
        "selector_expression",
        "field_expression",
        "navigation_expression",
        "scoped_identifier",
    }
)
_RUST_ASSERT_MACROS = frozenset({"assert", "assert_eq", "assert_ne"})
_MOCK_VERIFY_METHODS = frozenset(
    {
        "assert_called",
        "assert_called_once",
        "assert_called_with",
        "assert_called_once_with",
        "assert_any_call",
        "assert_has_calls",
        "assert_not_called",
    }
)
_RETURN_TYPES = frozenset(
    {"return_statement", "return_expression", "ret_expr", "return", "co_return_statement"}
)
_THROW_TYPES = frozenset({"throw_statement", "raise_statement", "throw_expression"})
_CATCH_TYPES = frozenset({"catch_clause", "except_clause", "rescue", "catch_block"})
_DEFAULT_BOUNDARY_TYPES = frozenset(
    {
        "lambda",
        "lambda_expression",
        "lambda_literal",
        "arrow_function",
        "anonymous_function",
        "closure_expression",
        "closure",
        "func_literal",
        "function_expression",
        "generator_function",
        "function_definition",
        "function_declaration",
        "method_definition",
        "method_declaration",
    }
)
_BLOCK_TYPES = frozenset(
    {
        "block",
        "statement_block",
        "compound_statement",
        "body_statement",
        "function_body",
        "statement_list",
    }
)
_NON_CALLABLE_CONTAINER_TYPES = frozenset(
    {
        "class_body",
        "declaration_list",
        "enum_class_body",
        "enum_declaration_list",
        "template_body",
        "enum_body",
        "with_template_body",
        "protocol_body",
        "interface_body",
    }
)
_CLOSURE_VALUE_TYPES = frozenset({"arrow_function", "function_expression", "generator_function"})
_TS_VALUE_WRAPPERS = frozenset(
    {"as_expression", "satisfies_expression", "parenthesized_expression"}
)
_IDENT_TYPES = frozenset(
    {
        "identifier",
        "field_identifier",
        "property_identifier",
        "type_identifier",
        "simple_identifier",
        "destructor_name",
        "operator_name",
        "identifier_name",
        "generic_name",
        "variable_name",
    }
)


@dataclass(frozen=True)
class TreeSitterSpec:
    """Language-specific AST descriptor passed by `graphify_adapter`."""

    ts_module: str
    ts_language_fn: str = "language"
    class_types: frozenset[str] = frozenset()
    function_types: frozenset[str] = frozenset()
    body_field: str = "body"
    body_fallback_child_types: tuple[str, ...] = ()
    function_boundary_types: frozenset[str] = frozenset()
    name_field: str = "name"
    name_fallback_child_types: tuple[str, ...] = ()


@dataclass(frozen=True)
class _AstCandidate:
    ast_node: Node
    start_line: int
    end_line: int
    name: str | None
    is_class: bool
    is_function: bool


def enrich_extraction(
    extraction: dict[str, Any],
    scan_root: Path,
    specs_by_ext: Mapping[str, TreeSitterSpec],
    *,
    test_files: Iterable[str] = (),
) -> None:
    """Annotate `extraction["nodes"]` in-place with `"end_line"`, `"exits"`, and
    (for `test_files`) `"observations"`."""
    test_set = frozenset(test_files)
    nodes_by_file: dict[str, list[dict[str, Any]]] = defaultdict(list)
    file_nodes_by_file: dict[str, dict[str, Any]] = {}
    for node in extraction.get("nodes", ()):
        source_file = node.get("source_file")
        if not isinstance(source_file, str) or not source_file:
            continue
        if _is_file_node(node, source_file):
            file_nodes_by_file.setdefault(source_file, node)
            continue
        if _parse_start_line(node.get("source_location")) is None:
            continue
        nodes_by_file[source_file].append(node)

    all_files = set(nodes_by_file) | (set(file_nodes_by_file) & test_set)
    if not all_files:
        return

    resolved_root = scan_root.resolve()
    for rel_path in sorted(all_files):
        spec = _spec_for_path(rel_path, specs_by_ext)
        if spec is None:
            continue
        source_bytes = _read_confined_bytes(scan_root, resolved_root, rel_path)
        if source_bytes is None:
            continue
        parser = _parser_for(spec.ts_module, spec.ts_language_fn)
        if parser is None:
            continue
        tree = parser.parse(source_bytes)
        lines = source_bytes.decode("utf-8", errors="replace").splitlines()
        file_nodes = nodes_by_file.get(rel_path)
        callables: list[tuple[int, int, dict[str, Any]]] = []
        if file_nodes:
            candidates_by_line = _collect_candidates(tree.root_node, spec, source_bytes)
            callables = _annotate_file_nodes(file_nodes, candidates_by_line, spec, lines)
        if rel_path in test_set:
            _annotate_file_observations(
                tree.root_node,
                source_bytes,
                lines,
                callables,
                file_nodes_by_file.get(rel_path),
            )


def _spec_for_path(
    rel_path: str, specs_by_ext: Mapping[str, TreeSitterSpec]
) -> TreeSitterSpec | None:
    suffix = PurePosixPath(rel_path).suffix
    return specs_by_ext.get(suffix) or specs_by_ext.get(suffix.lower())


def _read_confined_bytes(scan_root: Path, resolved_root: Path, rel_path: str) -> bytes | None:
    candidate = scan_root / rel_path
    try:
        resolved = candidate.resolve(strict=True)
    except OSError:
        return None
    if not resolved.is_relative_to(resolved_root) or not resolved.is_file():
        return None
    try:
        return resolved.read_bytes()
    except OSError:
        return None


@functools.cache
def _parser_for(ts_module: str, ts_language_fn: str) -> Parser | None:
    try:
        mod = importlib.import_module(ts_module)
        lang_fn = getattr(mod, ts_language_fn, None) or getattr(mod, "language", None)
        if not callable(lang_fn):
            return None
        return Parser(Language(lang_fn()))
    except Exception:
        return None


def _is_file_node(node: Mapping[str, Any], source_file: str) -> bool:
    if node.get("_callable") or node.get("_callable_class"):
        return False
    label = node.get("label")
    if not isinstance(label, str) or not label:
        return False
    sf = source_file.replace("\\", "/")
    if label == sf.rsplit("/", 1)[-1]:
        return True
    return "/" in label and (sf == label or sf.endswith("/" + label))


def _parse_start_line(source_location: object) -> int | None:
    if not isinstance(source_location, str):
        return None
    match = _LINE.match(source_location)
    return int(match.group(1)) if match else None


def _symbol_token(label: str) -> str:
    return label.removesuffix("()").removeprefix(".")


def _node_text(node: Node | None, source: bytes) -> str | None:
    if node is None:
        return None
    return source[node.start_byte : node.end_byte].decode("utf-8", errors="replace").strip() or None


def _unwrap_declarator_name(node: Node, source: bytes) -> str | None:
    current = node
    while True:
        if current.type in _IDENT_TYPES:
            return _node_text(current, source)
        if current.type == "qualified_identifier":
            name_child = current.child_by_field_name("name")
            if name_child is not None:
                return _unwrap_declarator_name(name_child, source)
        next_decl = current.child_by_field_name("declarator")
        if next_decl is not None:
            current = next_decl
            continue
        found = next((c for c in current.named_children if c.type in _IDENT_TYPES), None)
        if found is not None:
            return _node_text(found, source)
        return None
    return None


def _resolve_ast_name(
    ast_node: Node, spec: TreeSitterSpec, source: bytes, *, is_function: bool
) -> str | None:
    if is_function:
        declarator = ast_node.child_by_field_name("declarator")
        if declarator is not None:
            name = _unwrap_declarator_name(declarator, source)
            if name:
                return name
    name_node = ast_node.child_by_field_name(spec.name_field) if spec.name_field else None
    if name_node is None:
        for child in ast_node.children:
            if child.type in spec.name_fallback_child_types:
                name_node = child
                break
    if name_node is None and ast_node.type == "method_declaration":
        name_node = next((c for c in ast_node.children if c.type == "field_identifier"), None)
    if name_node is None:
        for child in ast_node.named_children:
            if child.type in _IDENT_TYPES:
                name_node = child
                break
    return _node_text(name_node, source)


def _unwrap_closure_value(node: Node | None) -> Node | None:
    current = node
    while current is not None and current.type in _TS_VALUE_WRAPPERS:
        current = current.named_children[0] if current.named_children else None
    if current is not None and current.type in _CLOSURE_VALUE_TYPES:
        return current
    return None


def _assignment_target_name(left: Node | None, source: bytes) -> str | None:
    if left is None:
        return None
    if left.type in _IDENT_TYPES:
        return _node_text(left, source)
    if left.type == "member_expression":
        prop = left.child_by_field_name("property")
        return _node_text(prop, source)
    return None


def _collect_candidates(
    root: Node, spec: TreeSitterSpec, source: bytes
) -> dict[int, list[_AstCandidate]]:
    by_line: dict[int, list[_AstCandidate]] = defaultdict(list)
    stack: list[Node] = [root]
    while stack:
        node = stack.pop()
        t = node.type
        if t in spec.class_types:
            by_line[node.start_point[0] + 1].append(
                _AstCandidate(
                    ast_node=node,
                    start_line=node.start_point[0] + 1,
                    end_line=node.end_point[0] + 1,
                    name=_resolve_ast_name(node, spec, source, is_function=False),
                    is_class=True,
                    is_function=False,
                )
            )
        if t in spec.function_types:
            by_line[node.start_point[0] + 1].append(
                _AstCandidate(
                    ast_node=node,
                    start_line=node.start_point[0] + 1,
                    end_line=node.end_point[0] + 1,
                    name=_resolve_ast_name(node, spec, source, is_function=True),
                    is_class=False,
                    is_function=True,
                )
            )
        elif t == "variable_declarator":
            closure = _unwrap_closure_value(node.child_by_field_name("value"))
            if closure is not None:
                by_line[node.start_point[0] + 1].append(
                    _AstCandidate(
                        ast_node=closure,
                        start_line=node.start_point[0] + 1,
                        end_line=closure.end_point[0] + 1,
                        name=_node_text(node.child_by_field_name("name"), source),
                        is_class=False,
                        is_function=True,
                    )
                )
        elif t == "pair":
            closure = _unwrap_closure_value(node.child_by_field_name("value"))
            if closure is not None:
                by_line[node.start_point[0] + 1].append(
                    _AstCandidate(
                        ast_node=closure,
                        start_line=node.start_point[0] + 1,
                        end_line=closure.end_point[0] + 1,
                        name=_node_text(node.child_by_field_name("key"), source),
                        is_class=False,
                        is_function=True,
                    )
                )
        elif t == "assignment_expression":
            closure = _unwrap_closure_value(node.child_by_field_name("right"))
            if closure is not None:
                by_line[node.start_point[0] + 1].append(
                    _AstCandidate(
                        ast_node=closure,
                        start_line=node.start_point[0] + 1,
                        end_line=closure.end_point[0] + 1,
                        name=_assignment_target_name(node.child_by_field_name("left"), source),
                        is_class=False,
                        is_function=True,
                    )
                )
        stack.extend(reversed(node.children))
    return by_line


def _match_candidate(
    node: Mapping[str, Any], candidates: list[_AstCandidate]
) -> _AstCandidate | None:
    if not candidates:
        return None
    label = str(node.get("label") or "")
    tok = _symbol_token(label)
    is_cls = bool(node.get("_callable_class"))
    is_fn = bool(node.get("_callable")) and not is_cls

    scored: list[tuple[int, _AstCandidate]] = []
    for cand in candidates:
        name_match = cand.name is not None and cand.name == tok
        if is_cls and not cand.is_class:
            continue
        if is_fn and not cand.is_function:
            continue
        if not is_cls and not is_fn and not name_match:
            continue
        score = (10 if name_match else 0) + (
            5 if (is_cls and cand.is_class) or (is_fn and cand.is_function) else 0
        )
        scored.append((score, cand))

    if not scored:
        return None
    scored.sort(key=lambda item: item[0], reverse=True)
    return scored[0][1]


def _annotate_file_nodes(
    file_nodes: list[dict[str, Any]],
    candidates_by_line: Mapping[int, list[_AstCandidate]],
    spec: TreeSitterSpec,
    lines: list[str],
) -> list[tuple[int, int, dict[str, Any]]]:
    boundaries = spec.function_boundary_types | _DEFAULT_BOUNDARY_TYPES
    callables: list[tuple[int, int, dict[str, Any]]] = []
    for node in file_nodes:
        start_line = _parse_start_line(node.get("source_location"))
        if start_line is None:
            continue
        cand = _match_candidate(node, list(candidates_by_line.get(start_line, ())))
        if cand is None:
            continue
        node["end_line"] = cand.end_line
        is_cls = bool(node.get("_callable_class"))
        is_fn = bool(node.get("_callable")) and not is_cls
        if cand.is_function and not is_cls and (is_fn or cand.ast_node.type in spec.function_types):
            callables.append((start_line, cand.end_line, node))
            extracted = _extract_exits(cand.ast_node, spec, boundaries, lines)
            if extracted:
                node["exits"] = [
                    {"line": ex.line, "kind": ex.kind, "text": ex.text} for ex in extracted
                ]
    return callables


def _annotate_file_observations(
    root: Node,
    source: bytes,
    lines: list[str],
    callables: list[tuple[int, int, dict[str, Any]]],
    file_node: dict[str, Any] | None,
) -> None:
    extracted = _extract_observations(root, source, lines)
    if not extracted:
        return
    by_node_id: dict[int, tuple[dict[str, Any], list[NodeObservation]]] = {}
    for obs in extracted:
        containing = [
            (start, end, node) for start, end, node in callables if start <= obs.line <= end
        ]
        if containing:
            _, _, target = min(containing, key=lambda item: (item[1] - item[0], -item[0]))
        elif file_node is not None:
            target = file_node
        else:
            continue
        bucket = by_node_id.setdefault(id(target), (target, []))[1]
        bucket.append(obs)
    for target, obs_list in by_node_id.values():
        unique = sorted(set(obs_list), key=lambda o: (o.line, o.kind, o.text))
        target["observations"] = [{"line": o.line, "kind": o.kind, "text": o.text} for o in unique]


def _extract_observations(
    root: Node, source: bytes, lines: list[str]
) -> tuple[NodeObservation, ...]:
    found: list[NodeObservation] = []
    seen: set[tuple[int, ObservationKind, str]] = set()

    def record(line: int, kind: ObservationKind) -> None:
        text = lines[line - 1].strip() if 1 <= line <= len(lines) else ""
        key = (line, kind, text)
        if key in seen:
            return
        seen.add(key)
        found.append(NodeObservation(line=line, kind=kind, text=text))

    stack: list[Node] = [root]
    while stack:
        node = stack.pop()
        t = node.type
        if t in _COMMENT_TYPES or t in _STRING_TYPES:
            continue
        if t == "assert_statement":
            record(node.start_point[0] + 1, "assert")
        elif t == "annotation" and _is_java_test_expected(node, source):
            record(node.start_point[0] + 1, "raises")
        elif t == "macro_invocation":
            macro = _clean_ident(_node_text(node.child_by_field_name("macro"), source))
            if macro is not None:
                tail = macro.rsplit("::", 1)[-1]
                if tail in _RUST_ASSERT_MACROS or macro.startswith(("ASSERT_", "EXPECT_")):
                    record(node.start_point[0] + 1, "assert")
        elif t in _CALL_TYPES:
            target = _call_target(node, source)
            if target is not None:
                parts, is_chained, line = target
                kind = _classify_call(parts, is_chained)
                if kind is not None:
                    record(line, kind)
        stack.extend(reversed(node.children))

    found.sort(key=lambda o: (o.line, o.kind, o.text))
    return tuple(found)


def _clean_ident(raw: str | None) -> str | None:
    if not raw:
        return None
    head = raw.split("<", 1)[0].strip()
    return head or None


def _is_java_test_expected(annotation: Node, source: bytes) -> bool:
    name = _node_text(annotation.child_by_field_name("name"), source)
    if name is None or name.rsplit(".", 1)[-1] != "Test":
        return False
    args = annotation.child_by_field_name("arguments")
    if args is None:
        return False
    return any(
        child.type == "element_value_pair"
        and child.named_children
        and _node_text(child.named_children[0], source) == "expected"
        for child in args.named_children
    )


def _member_fields(node: Node) -> tuple[Node | None, Node | None]:
    if node.type == "navigation_expression" and len(node.named_children) >= 2:
        suffix = node.named_children[-1]
        member = suffix.named_children[0] if suffix.named_children else suffix
        return node.named_children[0], member
    obj = (
        node.child_by_field_name("object")
        or node.child_by_field_name("expression")
        or node.child_by_field_name("operand")
        or node.child_by_field_name("argument")
        or node.child_by_field_name("scope")
        or node.child_by_field_name("path")
    )
    member = (
        node.child_by_field_name("attribute")
        or node.child_by_field_name("property")
        or node.child_by_field_name("name")
        or node.child_by_field_name("field")
    )
    return obj, member


def _dotted_parts(node: Node | None, source: bytes) -> tuple[str, ...] | None:
    if node is None:
        return None
    if node.type in _IDENT_TYPES:
        ident = _clean_ident(_node_text(node, source))
        return (ident,) if ident else None
    if node.type in _MEMBER_EXPR_TYPES:
        obj, member = _member_fields(node)
        obj_parts = _dotted_parts(obj, source)
        member_name = _clean_ident(_node_text(member, source))
        if obj_parts is not None and member_name is not None:
            return (*obj_parts, member_name)
    return None


def _call_target(node: Node, source: bytes) -> tuple[tuple[str, ...], bool, int] | None:
    name_node = node.child_by_field_name("name") or node.child_by_field_name("method")
    if name_node is not None:
        method_name = _clean_ident(_node_text(name_node, source))
        if method_name is None:
            return None
        obj_node = (
            node.child_by_field_name("object")
            or node.child_by_field_name("receiver")
            or node.child_by_field_name("scope")
        )
        line = name_node.start_point[0] + 1
        if obj_node is None:
            return (method_name,), False, line
        obj_parts = _dotted_parts(obj_node, source)
        if obj_parts is not None:
            return (*obj_parts, method_name), False, line
        return (method_name,), True, line

    fn_node = node.child_by_field_name("function")
    if fn_node is None:
        fn_node = next(
            (
                c
                for c in node.named_children
                if c.type
                not in (
                    "value_arguments",
                    "call_suffix",
                    "lambda_argument",
                    "arguments",
                    "argument_list",
                )
            ),
            None,
        )
    if fn_node is None:
        return None
    if fn_node.type in _IDENT_TYPES:
        method_name = _clean_ident(_node_text(fn_node, source))
        if method_name is None:
            return None
        return (method_name,), False, fn_node.start_point[0] + 1
    if fn_node.type in _MEMBER_EXPR_TYPES:
        obj, member = _member_fields(fn_node)
        if member is None:
            return None
        method_name = _clean_ident(_node_text(member, source))
        if method_name is None:
            return None
        line = member.start_point[0] + 1
        obj_parts = _dotted_parts(obj, source)
        if obj_parts is not None:
            return (*obj_parts, method_name), False, line
        return (method_name,), True, line
    return None


def _is_assert_camel(name: str) -> bool:
    return name.startswith("assert") and len(name) > 6 and name[6].isupper()


def _classify_call(parts: tuple[str, ...], is_chained: bool) -> ObservationKind | None:
    method = parts[-1]
    qualifier = parts[:-1]
    has_receiver = is_chained or bool(qualifier)

    if (not is_chained and parts in (("raises",), ("pytest", "raises"))) or method.startswith(
        ("assertThrows", "assertRaises")
    ):
        return "raises"
    if (not is_chained and parts in (("verify",), ("Mockito", "verify"))) or (
        has_receiver and method in _MOCK_VERIFY_METHODS
    ):
        return "verify"
    if has_receiver and method == "andExpect":
        return "assert"
    if not is_chained and (
        parts in (("expect",), ("fail",), ("pytest", "fail"), ("assert",))
        or (not qualifier and method.startswith(("ASSERT_", "EXPECT_")))
        or (qualifier == ("t",) and method.startswith(("Error", "Fatal")))
        or qualifier in (("assert",), ("require",))
        or (bool(qualifier) and qualifier[-1] in ("Assert", "Assertions"))
        or (
            _is_assert_camel(method)
            and (not qualifier or qualifier in (("self",), ("this",), ("$this",)))
        )
    ):
        return "assert"
    return None


def _find_body(ast_node: Node, spec: TreeSitterSpec) -> tuple[Node | None, bool]:
    """Return `(body_node, is_block)` for a callable AST node."""
    body = ast_node.child_by_field_name(spec.body_field) if spec.body_field else None
    if body is None:
        for child in ast_node.children:
            if (
                child.type in spec.body_fallback_child_types
                and child.type not in _NON_CALLABLE_CONTAINER_TYPES
            ):
                body = child
                break
    if body is None:
        arrow_clause = next(
            (c for c in ast_node.children if c.type == "arrow_expression_clause"), None
        )
        if arrow_clause is not None:
            return arrow_clause, False
        return None, False
    if body.type in _BLOCK_TYPES:
        return body, True
    if body.type in _NON_CALLABLE_CONTAINER_TYPES:
        return None, False
    return body, False


def _extract_exits(
    ast_node: Node,
    spec: TreeSitterSpec,
    boundaries: frozenset[str],
    lines: list[str],
) -> tuple[NodeExit, ...]:
    body, is_block = _find_body(ast_node, spec)
    if body is None:
        return ()
    if not is_block:
        line = body.start_point[0] + 1
        text = lines[line - 1].strip() if 1 <= line <= len(lines) else ""
        return (NodeExit(line=line, kind="return", text=text),)

    found: list[NodeExit] = []
    seen: set[tuple[int, ExitKind]] = set()

    def record(line: int, kind: ExitKind) -> None:
        key = (line, kind)
        if key in seen:
            return
        seen.add(key)
        text = lines[line - 1].strip() if 1 <= line <= len(lines) else ""
        found.append(NodeExit(line=line, kind=kind, text=text))

    def walk_body(node: Node) -> None:
        t = node.type
        if t in _COMMENT_TYPES or t in _STRING_TYPES:
            return
        if node is not body and t in boundaries:
            return
        if t in _RETURN_TYPES:
            record(node.start_point[0] + 1, "return")
            return
        if t in _THROW_TYPES:
            record(node.start_point[0] + 1, "throw")
            return
        if t in _CATCH_TYPES:
            record(node.start_point[0] + 1, "catch")
        for child in node.children:
            walk_body(child)

    walk_body(body)

    stmts = _block_statements(body)
    if stmts:
        last = stmts[-1]
        if not _always_terminates(last):
            end_line = last.start_point[0] + 1
            if not any(e.line == end_line and e.kind in ("return", "throw") for e in found):
                record(end_line, "end")

    found.sort(key=lambda e: e.line)
    return tuple(found)


def _is_ignorable_stmt(node: Node) -> bool:
    if node.type in _COMMENT_TYPES:
        return True
    if node.type == "expression_statement" and len(node.named_children) == 1:
        return node.named_children[0].type in _STRING_TYPES
    return False


def _block_statements(body: Node) -> list[Node]:
    current = body
    while True:
        children = [c for c in current.named_children if not _is_ignorable_stmt(c)]
        if len(children) == 1:
            child = children[0]
            if child.type in ("statement_list", "statements") or (
                current.type == "function_body" and child.type == "block"
            ):
                current = child
                continue
        return children


def _always_terminates(stmt: Node) -> bool:
    t = stmt.type
    if t in _RETURN_TYPES or t in _THROW_TYPES:
        return True
    if t == "expression_statement":
        return any(c.type in _RETURN_TYPES or c.type in _THROW_TYPES for c in stmt.named_children)
    if t in _BLOCK_TYPES:
        stmts = _block_statements(stmt)
        return bool(stmts) and _always_terminates(stmts[-1])
    if t in ("if_statement", "if_expression"):
        consequence = stmt.child_by_field_name("consequence")
        alternative = stmt.child_by_field_name("alternative")
        if alternative is None:
            alternative = next(
                (c for c in stmt.named_children if c.type in ("else_clause", "elif_clause")), None
            )
        if consequence is None or alternative is None:
            return False
        return _always_terminates(consequence) and _always_terminates(alternative)
    if t in ("else_clause", "elif_clause"):
        if t == "elif_clause":
            consequence = stmt.child_by_field_name("consequence")
            alternative = stmt.child_by_field_name("alternative")
            return (
                consequence is not None
                and alternative is not None
                and _always_terminates(consequence)
                and _always_terminates(alternative)
            )
        inner = [c for c in stmt.named_children if not _is_ignorable_stmt(c)]
        return bool(inner) and _always_terminates(inner[-1])
    if t == "try_statement":
        try_body = stmt.child_by_field_name("body") or next(
            (c for c in stmt.named_children if c.type in _BLOCK_TYPES), None
        )
        catches = [c for c in stmt.named_children if c.type in _CATCH_TYPES]
        finally_node = next(
            (c for c in stmt.named_children if c.type in ("finally_clause", "finally_block")), None
        )
        if finally_node is not None:
            fin_stmts = [c for c in finally_node.named_children if not _is_ignorable_stmt(c)]
            if fin_stmts and _always_terminates(fin_stmts[-1]):
                return True
        if try_body is None or not _always_terminates(try_body):
            return False
        return bool(catches) and all(_catch_terminates(c) for c in catches)
    return False


def _catch_terminates(catch_node: Node) -> bool:
    body = catch_node.child_by_field_name("body") or next(
        (c for c in catch_node.named_children if c.type in _BLOCK_TYPES), None
    )
    if body is not None:
        return _always_terminates(body)
    stmts = [c for c in catch_node.named_children if not _is_ignorable_stmt(c)]
    return bool(stmts) and _always_terminates(stmts[-1])
