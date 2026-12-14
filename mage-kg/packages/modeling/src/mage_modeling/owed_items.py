"""Cache-independent pre-TLC owed items projection, staging, status tagging, and pagination.

Pure domain projection over pre-TLC (`tlc=False, cached_tlc=False`) `turn_checks` output passed
through `gate.split`, preserving recorded-open obligations, tagging result-dependent duties as
`pending_result`, respecting `opened.py` staging, binding cursors to `checkout_digest`, and
attaching upstream-of-`MAX_EXAMPLES` paginated witnesses. No IO.
"""

import hashlib
import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Literal, cast

from mage_core.cursors import decode_token, encode_token
from mage_core.runfiles import (
    MAX_EXAMPLES,
    PaginatedExamples,
    RelationExample,
    paginated_crossing_examples,
    paginated_pair_examples,
)
from mage_core.specs import SpecFile
from mage_core.sysml import ModelFacts, SysmlDocument

from mage_modeling.evidence import boundary_groups
from mage_modeling.gate import split
from mage_modeling.owed import OWED_BY_STAGE, RECORD_SUFFIX
from mage_modeling.problems import MODEL_FILE_SUFFIXES, Problem
from mage_modeling.specs.layout import FILL
from mage_modeling.specs.opened import OPENABLE
from mage_modeling.specs.tags import read_tags
from mage_modeling.ties import parts_with_pieces, piece_files, wait_problems

OwedStatus = Literal["owed", "open", "pending_result"]
OwedPageStatus = Literal["ok", "unreadable_checkout", "cursor_expired"]

_CURSOR_PREFIX = "oi1."


@dataclass(frozen=True)
class OwedItem:
    """One unanswered, recorded-open, or result-dependent duty for a turn's checkout."""

    code: str
    where: str
    message: str
    category: str
    status: OwedStatus
    also: str | None = None
    examples: tuple[RelationExample, ...] = ()
    examples_total: int = 0
    examples_omitted: int = 0
    examples_next_offset: int | None = None


@dataclass(frozen=True)
class OwedItemsPage:
    """One deterministic, paginated page of pre-TLC owed items for a turn's checkout."""

    status: OwedPageStatus
    items: tuple[OwedItem, ...]
    total_count: int
    omitted_count: int
    next_cursor: str | None
    checkout_digest: str
    computed_without: tuple[str, ...] = ("tlc",)
    held_back_count: int = 0
    held_back_codes: tuple[str, ...] = ()


@dataclass(frozen=True)
class _OwedCursor:
    checkout_digest: str
    category: str | None
    example_offset: int
    example_limit: int | None
    offset: int


def checkout_digest(files: Iterable[SysmlDocument]) -> str:
    """Deterministic SHA-256 hex digest over the checkout's `.sysml`, `.tla`, and `.cfg` paths
    and texts."""
    deduped = {f.path: f.text for f in files if f.path.endswith(MODEL_FILE_SUFFIXES)}
    payload = [[path, deduped[path]] for path in sorted(deduped)]
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_owed_items(
    problems: Sequence[Problem],
    *,
    facts: ModelFacts | None,
    documents: Sequence[SysmlDocument],
    part_path: str,
    writable: Sequence[str],
    checkout_files: Sequence[SysmlDocument],
    generates: bool = False,
    has_again: bool = False,
    record_files: Sequence[SpecFile] = (),
    refusal_sentences: Sequence[str] = (),
    frozen_code: frozenset[str] = frozenset(),
    frozen_tests: frozenset[str] = frozenset(),
    graph_relations: Iterable[RelationExample] = (),
    category: str | None = None,
    limit: int = 50,
    cursor: str | None = None,
    example_offset: int = 0,
    example_limit: int | None = MAX_EXAMPLES,
) -> OwedItemsPage:
    """Project pre-TLC `turn_checks` output through `gate.split` into paginated `OwedItem`s."""
    if limit < 1:
        raise ValueError("limit must be at least 1")
    if example_offset < 0:
        raise ValueError("example_offset must be non-negative")
    if example_limit is not None and example_limit < 0:
        raise ValueError("example_limit must be non-negative")

    digest = checkout_digest(checkout_files)
    offset = 0
    if cursor is not None:
        decoded = _validate_cursor(
            cursor,
            checkout_digest=digest,
            category=category,
            example_offset=example_offset,
            example_limit=example_limit,
        )
        if decoded is None:
            return OwedItemsPage(
                status="cursor_expired",
                items=(),
                total_count=0,
                omitted_count=0,
                next_cursor=None,
                checkout_digest=digest,
            )
        offset = decoded

    packages = _packages(facts)
    found = split(problems, packages=packages, part_path=part_path, writable=writable)
    active_mine, held_back = _staged_mine(found.mine, generates=generates)

    page_status: OwedPageStatus = "ok"
    if facts is None:
        page_status = "unreadable_checkout"
        if not active_mine:
            active_mine = _unreadable_fallback(problems)

    relations = tuple(graph_relations)
    witness_ctx = _WitnessContext.build(
        facts=facts,
        documents=documents,
        frozen_code=frozen_code,
        frozen_tests=frozen_tests,
        relations=relations,
        example_offset=example_offset,
        example_limit=example_limit,
    )

    items: list[OwedItem] = [_to_item(p, "owed", witness_ctx) for p in active_mine]
    items.extend(
        _pending_result_items(
            found.repeats,
            found.in_pieces,
            facts=facts,
            part_path=part_path,
            has_again=has_again,
            refusal_sentences=refusal_sentences,
            witness_ctx=witness_ctx,
        )
    )
    items.extend(
        _recorded_open_items(
            checkout_files=checkout_files,
            record_files=record_files,
            packages=packages,
            part_path=part_path,
            writable=writable,
            witness_ctx=witness_ctx,
        )
    )

    filtered = (
        items
        if category is None
        else [item for item in items if _matches_category(item.code, category)]
    )
    total_count = len(filtered)
    sliced = tuple(filtered[offset : offset + limit])
    end = min(total_count, offset + len(sliced))
    omitted_count = total_count - end
    next_cursor = (
        _encode_cursor(
            _OwedCursor(
                checkout_digest=digest,
                category=category,
                example_offset=example_offset,
                example_limit=example_limit,
                offset=end,
            )
        )
        if omitted_count > 0
        else None
    )
    return OwedItemsPage(
        status=page_status,
        items=sliced,
        total_count=total_count,
        omitted_count=omitted_count,
        next_cursor=next_cursor,
        checkout_digest=digest,
        held_back_count=len(held_back),
        held_back_codes=tuple(sorted({p.code for p in held_back})),
    )


def render_owed_items(page: OwedItemsPage) -> str:
    """Render an `OwedItemsPage` as deterministic compact JSON."""
    payload = {
        "status": page.status,
        "computed_without": list(page.computed_without),
        "total_count": page.total_count,
        "omitted_count": page.omitted_count,
        "next_cursor": page.next_cursor,
        "checkout_digest": page.checkout_digest,
        "held_back_count": page.held_back_count,
        "held_back_codes": list(page.held_back_codes),
        "items": [
            {
                "code": item.code,
                "where": item.where,
                "message": item.message,
                "category": item.category,
                "status": item.status,
                "also": item.also,
                "examples": [
                    {
                        "source_file": example.source_file,
                        "source": example.source,
                        "relation": example.relation,
                        "target_file": example.target_file,
                        "target": example.target,
                        "target_kind": example.target_kind,
                        "confidence": getattr(example, "confidence", None),
                        "confidence_score": getattr(example, "confidence_score", None),
                        "source_location": getattr(example, "source_location", None),
                    }
                    for example in item.examples
                ],
                "examples_total": item.examples_total,
                "examples_omitted": item.examples_omitted,
                "examples_next_offset": item.examples_next_offset,
            }
            for item in page.items
        ],
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _staged_mine(
    mine: Sequence[Problem], *, generates: bool
) -> tuple[list[Problem], tuple[Problem, ...]]:
    """Apply `opened.py` staging: hold back `OPENABLE` spec duties while a blocking `spec-*`
    problem exists on a specification turn."""
    if generates and any(p.code.startswith("spec-") and p.code not in OPENABLE for p in mine):
        held_back = tuple(p for p in mine if p.code in OPENABLE)
        active = [p for p in mine if p.code not in OPENABLE]
        return active, held_back
    return list(mine), ()


def _unreadable_fallback(problems: Sequence[Problem]) -> list[Problem]:
    """Ensure an unreadable checkout (`facts is None`) never reports 0 items."""
    invalid = [p for p in problems if p.code == "invalid"]
    if invalid:
        return invalid
    if problems:
        return list(problems)
    return [
        Problem(
            "invalid",
            "model",
            "The checkout could not be read: OpenSysML failed to produce model facts.",
        )
    ]


def _pending_result_items(
    repeats: Sequence[tuple[Problem, frozenset[str], frozenset[str]]],
    in_pieces: Sequence[tuple[Problem, frozenset[str]]],
    *,
    facts: ModelFacts | None,
    part_path: str,
    has_again: bool,
    refusal_sentences: Sequence[str],
    witness_ctx: _WitnessContext | None,
) -> list[OwedItem]:
    pending: list[Problem] = []
    if has_again:
        pending.extend(problem for problem, _, _ in repeats)
        pending.extend(problem for problem, _ in in_pieces)
        if facts is not None and part_path:
            name = part_path.rsplit("/", 1)[-1]
            pending.extend(wait_problems(facts, f"{name}::{name}", frozenset()))
    pending.sort(key=lambda p: (p.code, p.where, p.message))
    out = [_to_item(p, "pending_result", witness_ctx) for p in pending]
    for sentence in refusal_sentences:
        out.append(
            OwedItem(
                code="result-refusal",
                where=part_path or "model",
                message=sentence,
                category="result",
                status="pending_result",
            )
        )
    return out


def _recorded_open_items(
    *,
    checkout_files: Sequence[SysmlDocument],
    record_files: Sequence[SpecFile],
    packages: dict[str, str],
    part_path: str,
    writable: Sequence[str],
    witness_ctx: _WitnessContext | None,
) -> list[OwedItem]:
    found: list[Problem] = []
    for file in sorted(checkout_files, key=lambda f: f.path):
        if not PurePosixPath(file.path).name.endswith(FILL) or not _writable(file.path, writable):
            continue
        for code, where, message in read_tags(file.text, file.path).open:
            if code in OPENABLE:
                found.append(Problem(cast(ProblemCodeLike, code), where, message))  # type: ignore[arg-type]
    for file in sorted(record_files, key=lambda f: f.path):
        if not file.path.endswith(RECORD_SUFFIX):
            continue
        if part_path and not file.path.startswith(f"{part_path}."):
            continue
        parsed = _parse_open_record(file.text)
        if not part_path and parsed:
            parsed = list(
                split(parsed, packages=packages, part_path=part_path, writable=writable).mine
            )
        found.extend(parsed)
    return [_to_item(p, "open", witness_ctx) for p in found]


# Kept typed cleanly against Problem.code without duplicating ProblemCode literal union.
ProblemCodeLike = str


def _parse_open_record(text: str) -> list[Problem]:
    try:
        record = json.loads(text)
        codes: frozenset[str] = OWED_BY_STAGE.get(str(record["stage"]), frozenset())
        return [
            Problem(o["code"], str(o["where"]), str(o["message"]))
            for o in record["open"]
            if o["code"] in codes
        ]
    except ValueError, KeyError, TypeError:
        return []


@dataclass(frozen=True)
class _WitnessContext:
    facts: ModelFacts
    model_files: frozenset[str]
    untested: frozenset[str]
    pieces_by_part: dict[str, tuple[str, ...]]
    tops: frozenset[str]
    relations: tuple[RelationExample, ...]
    example_offset: int
    example_limit: int | None

    @classmethod
    def build(
        cls,
        *,
        facts: ModelFacts | None,
        documents: Sequence[SysmlDocument],
        frozen_code: frozenset[str],
        frozen_tests: frozenset[str],
        relations: tuple[RelationExample, ...],
        example_offset: int,
        example_limit: int | None,
    ) -> _WitnessContext | None:
        if facts is None or not relations:
            return None
        model_files = frozenset(d.path for d in documents)
        tops = frozenset(
            e.qualified_name
            for e in facts.elements
            if e.kind == "part def" and "/" not in e.document
        )
        return cls(
            facts=facts,
            model_files=model_files,
            untested=frozen_code - frozen_tests,
            pieces_by_part=parts_with_pieces(facts, model_files),
            tops=tops,
            relations=relations,
            example_offset=example_offset,
            example_limit=example_limit,
        )

    def examples_for(self, problem: Problem) -> PaginatedExamples | None:
        key = problem.witness_key
        if key is None:
            return None
        if problem.code == "relation-untied":
            if len(key) != 3 or key[0] != "pair":
                return None
            _, a, b = key
            pieces = self.pieces_by_part.get(problem.where, ())
            groups = piece_files(self.facts, pieces, self.untested)
            return paginated_pair_examples(
                self.relations,
                groups,
                a,
                b,
                offset=self.example_offset,
                limit=self.example_limit,
            )
        if problem.code == "separation-unstated":
            if len(key) != 3 or key[0] != "pair":
                return None
            _, a, b = key
            pieces = self.pieces_by_part.get(problem.where, ())
            within = (
                self.untested
                if problem.where in self.tops
                else piece_files(self.facts, (problem.where,), self.untested).get(
                    problem.where, frozenset()
                )
            )
            groups = {
                piece: held & within
                for piece, held in piece_files(self.facts, pieces, self.untested).items()
                if held & within
            }
            return paginated_pair_examples(
                self.relations,
                groups,
                a,
                b,
                offset=self.example_offset,
                limit=self.example_limit,
            )
        if problem.code == "crossing-unanswered":
            if len(key) != 4 or key[0] != "crossing" or key[3] not in ("out", "in"):
                return None
            _, part, other, direction = key
            own, outside = boundary_groups(self.facts, self.model_files, part, self.untested)
            return paginated_crossing_examples(
                self.relations,
                own,
                outside,
                other,
                direction == "out",
                offset=self.example_offset,
                limit=self.example_limit,
            )
        return None


def _to_item(problem: Problem, status: OwedStatus, witness_ctx: _WitnessContext | None) -> OwedItem:
    page = witness_ctx.examples_for(problem) if witness_ctx is not None else None
    return OwedItem(
        code=problem.code,
        where=problem.where,
        message=problem.message,
        category=_category(problem.code),
        status=status,
        also=problem.also,
        examples=() if page is None else page.examples,
        examples_total=0 if page is None else page.total_count,
        examples_omitted=0 if page is None else page.omitted_count,
        examples_next_offset=None if page is None else page.next_offset,
    )


def _category(code: str) -> str:
    return code.split("-", 1)[0]


def _matches_category(code: str, category: str) -> bool:
    if code == category:
        return True
    if category.endswith("-"):
        return code.startswith(category)
    return code.startswith(f"{category}-")


def _packages(facts: ModelFacts | None) -> dict[str, str]:
    packages: dict[str, str] = {}
    for element in facts.elements if facts is not None else ():
        if element.kind == "package" and "::" not in element.qualified_name:
            packages.setdefault(element.qualified_name, element.document)
    return packages


def _writable(path: str, patterns: Sequence[str]) -> bool:
    return any(PurePosixPath(f"/{path}").full_match(pattern) for pattern in patterns)


def _encode_cursor(payload: _OwedCursor) -> str:
    return encode_token(
        _CURSOR_PREFIX,
        {
            "checkout_digest": payload.checkout_digest,
            "category": payload.category,
            "example_offset": payload.example_offset,
            "example_limit": payload.example_limit,
            "offset": payload.offset,
        },
    )


def _validate_cursor(
    token: str,
    *,
    checkout_digest: str,
    category: str | None,
    example_offset: int,
    example_limit: int | None,
) -> int | None:
    data = decode_token(_CURSOR_PREFIX, token)
    if data is None:
        return None
    c_digest = data.get("checkout_digest")
    c_category = data.get("category")
    c_ex_offset = data.get("example_offset")
    c_ex_limit = data.get("example_limit")
    c_offset = data.get("offset")
    if (
        not isinstance(c_digest, str)
        or (c_category is not None and not isinstance(c_category, str))
        or not isinstance(c_ex_offset, int)
        or isinstance(c_ex_offset, bool)
        or (
            c_ex_limit is not None
            and (not isinstance(c_ex_limit, int) or isinstance(c_ex_limit, bool))
        )
        or not isinstance(c_offset, int)
        or isinstance(c_offset, bool)
        or c_offset < 0
    ):
        return None
    if (c_digest, c_category, c_ex_offset, c_ex_limit) != (
        checkout_digest,
        category,
        example_offset,
        example_limit,
    ):
        return None
    return c_offset
