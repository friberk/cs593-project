"""The types of the MCP server's tools and the table of the tools of a piece of work (spec
section 9). A tool names the audiences that reach it; the server (`mage_infra.mcp.server`) lists
and answers only the tools of a caller's audience. No argument names a checkout or a token: the
token decides which piece of work a call is for."""

import json
import logging
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

import mcp_types as types
from mage_core.agents import TurnRequest
from mage_core.errors import ToolFailed
from mage_core.runfiles import FrozenIndex
from mage_core.runs import RunFailure
from mage_modeling.work_graph import ConfidenceFilter, ContextDirection
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from mage_infra.agents import schemas
from mage_infra.agents.packet import NO_CREDENTIAL_IN_NOTES
from mage_infra.agents.review import NotActedOn, TurnReview
from mage_infra.agents.work import (
    FATAL_SOURCE_ERRORS,
    MANIFEST_PAGE_BYTES,
    NOTES_LIMIT,
    READ_LIMIT,
    FolderUnread,
    Work,
)
from mage_infra.agents.work import (
    ReadSlice as WorkReadSlice,
)
from mage_infra.code_graph import load_frozen_digests
from mage_infra.fs.threads import in_thread
from mage_infra.mcp import work_graph_service

Audience = Literal["work", "review", "model"]

_log = logging.getLogger(__name__)

COULD_NOT_READ = "MAGE could not read your working folder just now: call `submit` again."
READ_FAILED = (
    "MAGE could not read your working folder, and this piece of work has ended: stop now, and "
    "change nothing more."
)
SOURCE_FAILED = (
    "MAGE could not verify repository source files, and this piece of work has ended: stop now, "
    "and change nothing more."
)
SUBMIT_DESCRIPTION = (
    "Hand in your work: MAGE runs its checks on your working folder as it is now, and answers "
    "`accepted` (stop then, and change nothing more), or the problems to repair before you call "
    "`submit` again, or that it is still checking (call `submit` again with the same result). "
    "`result` is your result as a JSON object, or a string that holds one."
)


@dataclass(frozen=True)
class Caller:
    """Who a token is: its audience, and its piece of work (none for the model audience).
    `progress` is set by the server for the one call of a tool, when it can report progress."""

    audience: Audience
    work: Work | None
    progress: Callable[[], Awaitable[None]] | None = None


@dataclass(frozen=True)
class StructuredResult:
    """A tool result carrying a typed Pydantic payload alongside compact JSON text."""

    payload: BaseModel


@dataclass(frozen=True)
class Tool:
    name: str
    audiences: frozenset[Audience]
    arguments: type[BaseModel]
    description: str
    handler: Callable[[Caller, Any], Awaitable[str | StructuredResult]]
    described: Callable[[Caller], str] | None = None
    """The description for this caller at list time, when it differs from `description`."""
    output_model: type[BaseModel] | None = None
    annotations: types.ToolAnnotations | None = None

    def schema(self) -> dict[str, Any]:
        """The JSON schema of the arguments as the server lists it: every reference replaced by
        what it names, so that an agent that flattens references loses no field of an entry."""
        return schemas.inlined(self.arguments.model_json_schema())

    def output_schema(self) -> dict[str, Any] | None:
        """The JSON schema of the structured output, with every reference inlined, or `None`."""
        if self.output_model is None:
            return None
        return schemas.inlined(self.output_model.model_json_schema())


def refusal(tool: Tool, error: ValidationError) -> str:
    """The answer to a call whose arguments do not fit `tool`'s schema: each entry and field that
    does not, with what it allows (never what the caller sent), and the schema. Nothing of the
    call is taken, so the caller may call again."""
    wrong = "\n".join(
        f"- `{'.'.join(str(at) for at in e['loc']) or 'arguments'}`: {e['msg']}"
        for e in error.errors()
    )
    return (
        f"MAGE took nothing from this call of `{tool.name}`: its arguments do not fit the tool's "
        f"schema.\n{wrong}\n\nCall `{tool.name}` again with arguments that fit this schema:\n"
        f"{json.dumps(tool.schema())}"
    )


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoArguments(Arguments):
    pass


class EvidenceArguments(Arguments):
    section: str | None = Field(
        default=None,
        description="Optional evidence section name (or `all`) to return that section uncapped.",
    )


class OwedItemsArguments(Arguments):
    category: str | None = Field(
        default=None,
        description="Optional problem category prefix filter (for example `spec` or `crossing`).",
    )
    limit: int = Field(
        default=50,
        ge=1,
        description="Maximum number of items to return in one page.",
    )
    cursor: str | None = Field(
        default=None,
        description="Opaque pagination cursor returned by an earlier `owed_items` call.",
    )
    example_offset: int = Field(
        default=0,
        ge=0,
        description="Offset into each item's witness examples.",
    )
    example_limit: int | None = Field(
        default=None,
        ge=0,
        description="Optional maximum number of witness examples per item.",
    )


def _normalize_work_confidence(value: object) -> object:
    if isinstance(value, str):
        upper = value.strip().upper()
        return "all" if upper == "ALL" else upper
    return value


class GraphContextArguments(Arguments):
    target: str = Field(
        min_length=1,
        description="Target file path, `<path>#<symbol>`, symbol name, or node id.",
    )
    direction: ContextDirection = Field(
        default="both",
        description="Neighborhood direction: `in`, `out`, or `both`.",
    )
    depth: int = Field(
        default=1,
        ge=1,
        le=3,
        description="Neighborhood traversal depth (1 to 3).",
    )
    min_confidence: ConfidenceFilter = Field(
        default="all",
        description="Minimum relation confidence: `all`, `EXTRACTED`, `INFERRED`, or `AMBIGUOUS`.",
    )
    max_nodes: int = Field(
        default=80,
        ge=1,
        le=200,
        description="Maximum number of nodes in the rendered neighborhood.",
    )
    max_edges: int = Field(
        default=200,
        ge=0,
        le=500,
        description="Maximum number of edges in the rendered neighborhood.",
    )
    include_source: bool = Field(
        default=True,
        description="When true, include verified source excerpts (bounded to 24,000 chars).",
    )
    cursor: str | None = Field(
        default=None,
        description="Opaque continuation cursor for remaining source snippets.",
    )

    @field_validator("min_confidence", mode="before")
    @classmethod
    def _normalize_confidence(cls, value: object) -> object:
        return _normalize_work_confidence(value)


class CallSliceArguments(Arguments):
    entry_symbol: str = Field(
        min_length=1,
        description="Entry symbol name, `<path>#<symbol>`, or node id to slice from.",
    )
    part: str | None = Field(
        default=None,
        description="Optional SysML part name when scoping outside your part's own code files.",
    )
    max_depth: int = Field(
        default=4,
        ge=1,
        le=6,
        description="Maximum intra-part call traversal depth (1 to 6).",
    )
    min_confidence: ConfidenceFilter = Field(
        default="all",
        description="Minimum relation confidence: `all`, `EXTRACTED`, `INFERRED`, or `AMBIGUOUS`.",
    )
    max_nodes: int = Field(
        default=80,
        ge=1,
        le=200,
        description="Maximum number of nodes in the rendered slice.",
    )
    max_edges: int = Field(
        default=200,
        ge=0,
        le=500,
        description="Maximum number of edges in the rendered slice.",
    )
    include_exits: bool = Field(
        default=True,
        description="When true, include AST/regex exits for kept files inside the part.",
    )
    include_source: bool = Field(
        default=True,
        description="When true, include verified source excerpts (bounded to 24,000 chars).",
    )
    cursor: str | None = Field(
        default=None,
        description="Opaque continuation cursor for remaining source snippets.",
    )

    @field_validator("min_confidence", mode="before")
    @classmethod
    def _normalize_confidence(cls, value: object) -> object:
        return _normalize_work_confidence(value)


class ReadSlice(Arguments):
    path: str = Field(description="A file of the repository, by its path in the repository.")
    first: int | None = Field(default=None, description="The first line to show (from 1).")
    last: int | None = Field(default=None, description="The last line to show.")


class ReadArguments(Arguments):
    requests: list[ReadSlice] = Field(
        min_length=1,
        description="One or more repository file slice requests (`path`, optional `first`/`last`).",
    )


class OtherKeptArguments(Arguments):
    offset: int = Field(
        default=0,
        ge=0,
        description="Zero-based offset into the sorted fallback repository file list.",
    )
    limit: int = Field(
        default=100,
        ge=1,
        description="Maximum number of paths to request for this page.",
    )


class ListFilesArguments(Arguments):
    section: Literal["code", "reads"] = Field(
        description="Manifest section to list: `code` (part code files) or `reads` (docs/tests)."
    )
    offset: int = Field(
        default=0,
        ge=0,
        description="Zero-based offset into the selected manifest section.",
    )
    limit: int = Field(
        default=100,
        ge=1,
        description="Maximum number of paths to request for this page.",
    )


class NotesArguments(Arguments):
    text: str = Field(description="The whole text of your notes file: it is written whole.")


class Declined(Arguments):
    objection: int = Field(
        description="The objection's number, as the list you were given numbers it."
    )
    reason: str = Field(description="Why you leave what it names as it is.")
    owner: str = Field(
        default="",
        description="When the change it asks for belongs in a model file you may not write, "
        "that file's path, as `/Bookshop.sysml`; else empty.",
    )


class SubmitArguments(Arguments):
    result: dict[str, Any] | str = Field(
        description="Your result: a JSON object, or a string that holds one."
    )
    declined: list[Declined] = Field(
        default_factory=list,
        description="In a revision: why each objection you did not act on was left as it is.",
    )


class BlockedArguments(Arguments):
    reason: str = Field(description="Why you cannot do this piece of work.")


class ObjectionsArguments(Arguments, TurnReview):
    """The review's own fields (`TurnReview`), each objection with its fields."""


def _work(caller: Caller) -> Work:
    if caller.work is None:
        raise RuntimeError("a work tool is called by a caller with no piece of work")
    return caller.work


async def _run_source_guarded(work: Work, call: Awaitable[str]) -> str:
    try:
        return await call
    except RunFailure as failure:
        if failure.error.type in FATAL_SOURCE_ERRORS:
            work.fail(failure)
            return f"{SOURCE_FAILED} ({failure.error.type}: {failure.error.detail})"
        raise


async def _check(caller: Caller, _arguments: NoArguments) -> str:
    work = _work(caller)
    return await _run_source_guarded(work, work.check())


async def _evidence(caller: Caller, arguments: EvidenceArguments) -> str:
    work = _work(caller)
    return await _run_source_guarded(work, work.evidence(section=arguments.section))


async def _owed_items(caller: Caller, arguments: OwedItemsArguments) -> str:
    work = _work(caller)
    return await _run_source_guarded(
        work,
        work.owed_items(
            category=arguments.category,
            limit=arguments.limit,
            cursor=arguments.cursor,
            example_offset=arguments.example_offset,
            example_limit=arguments.example_limit,
        ),
    )


def _frozen_index(request: TurnRequest) -> FrozenIndex:
    digests = load_frozen_digests(request.graph_file)
    return FrozenIndex(
        version_label="",
        kept=request.kept,
        code=frozenset(request.code_files) or request.kept,
        graph_file=request.graph_file,
        report_file=request.graph_file.with_name("report.md"),
        manifest={},
        digests=digests,
    )


async def _graph_context(caller: Caller, arguments: GraphContextArguments) -> str:
    work = _work(caller)

    async def fallback(
        target: str,
        *,
        direction: ContextDirection = "both",
        depth: int = 1,
        min_confidence: ConfidenceFilter = "all",
        max_nodes: int = 80,
        max_edges: int = 200,
        include_source: bool = True,
        cursor: str | None = None,
    ) -> str:
        request = work.request
        if not request.graph_file.is_file():
            return "MAGE has no code graph for this piece of work."
        frozen = await in_thread(_frozen_index, request)
        return await work_graph_service.load_work_context(
            request.repository,
            frozen,
            None,
            target,
            direction=direction,
            depth=depth,
            min_confidence=min_confidence,
            max_nodes=max_nodes,
            max_edges=max_edges,
            include_source=include_source,
            cursor=cursor,
        )

    return await work.graph_context(
        arguments.target,
        direction=arguments.direction,
        depth=arguments.depth,
        min_confidence=arguments.min_confidence,
        max_nodes=arguments.max_nodes,
        max_edges=arguments.max_edges,
        include_source=arguments.include_source,
        cursor=arguments.cursor,
        fallback=fallback,
    )


async def _call_slice(caller: Caller, arguments: CallSliceArguments) -> str:
    work = _work(caller)

    async def fallback(
        entry_symbol: str,
        *,
        part: str | None = None,
        max_depth: int = 4,
        min_confidence: ConfidenceFilter = "all",
        max_nodes: int = 80,
        max_edges: int = 200,
        include_exits: bool = True,
        include_source: bool = True,
        cursor: str | None = None,
    ) -> str:
        request = work.request
        if not request.graph_file.is_file():
            return "MAGE has no code graph for this piece of work."
        part_files = (
            frozenset(request.code_files) if (part is None and request.code_files) else None
        )
        frozen = await in_thread(_frozen_index, request)
        return await work_graph_service.load_call_slice(
            request.repository,
            frozen,
            None,
            entry_symbol,
            part=part,
            part_files=part_files,
            max_depth=max_depth,
            min_confidence=min_confidence,
            max_nodes=max_nodes,
            max_edges=max_edges,
            include_exits=include_exits,
            include_source=include_source,
            cursor=cursor,
        )

    return await work.call_slice(
        arguments.entry_symbol,
        part=arguments.part,
        max_depth=arguments.max_depth,
        min_confidence=arguments.min_confidence,
        max_nodes=arguments.max_nodes,
        max_edges=arguments.max_edges,
        include_exits=arguments.include_exits,
        include_source=arguments.include_source,
        cursor=arguments.cursor,
        fallback=fallback,
    )


async def _read(caller: Caller, arguments: ReadArguments) -> str:
    slices = [WorkReadSlice(path=s.path, first=s.first, last=s.last) for s in arguments.requests]
    return await _work(caller).read(slices)


async def _other_kept(caller: Caller, arguments: OtherKeptArguments) -> str:
    return _work(caller).other_kept(offset=arguments.offset, limit=arguments.limit)


async def _list_files(caller: Caller, arguments: ListFilesArguments) -> str:
    return _work(caller).list_files(
        arguments.section, offset=arguments.offset, limit=arguments.limit
    )


async def _notes(caller: Caller, arguments: NotesArguments) -> str:
    return _work(caller).notes(arguments.text)


async def _submit(caller: Caller, arguments: SubmitArguments) -> str:
    declined = [NotActedOn(**d.model_dump()) for d in arguments.declined]
    work = _work(caller)
    try:
        return await _run_source_guarded(
            work, work.submit(arguments.result, declined, progress=caller.progress)
        )
    except FolderUnread as unread:
        error = unread.error
    if isinstance(error, FileNotFoundError):  # it vanished while the folder was read: no path
        return COULD_NOT_READ
    # any other will not pass by calling again: the piece fails at once
    said = os.strerror(error.errno) if error.errno is not None else "no errno"
    cause = f"{type(error).__name__}: errno {error.errno} ({said})"
    _log.warning("submit could not read the working folder: %s", cause)
    work.fail(ToolFailed("submit", cause))
    return READ_FAILED


async def _blocked(caller: Caller, arguments: BlockedArguments) -> str:
    return _work(caller).blocked(arguments.reason)


async def _objections(caller: Caller, arguments: ObjectionsArguments) -> str:
    review = TurnReview(verdict=arguments.verdict, objections=arguments.objections)
    return _work(caller).objections(review)


def _submit_described(caller: Caller) -> str:
    """The description of `submit`, with the schema of this piece of work's result."""
    schema = schemas.result_schema(_work(caller).result_type)
    return f"{SUBMIT_DESCRIPTION}\n\nThe result's JSON schema:\n{json.dumps(schema)}"


_WRITER: frozenset[Audience] = frozenset({"work"})
_BOTH: frozenset[Audience] = frozenset({"work", "review"})
_REVIEWER: frozenset[Audience] = frozenset({"review"})

WORK_TOOLS: tuple[Tool, ...] = (
    Tool(
        "check",
        _WRITER,
        NoArguments,
        "Run MAGE's quick checks on your working folder as it is now. Answers the problems, one "
        "per line, or `0 problems`.",
        _check,
    ),
    Tool(
        "evidence",
        _BOTH,
        EvidenceArguments,
        "The code graph's evidence for your working folder as it is now. Pass an optional "
        "`section` (a section kind or `all`) to return that section uncapped.",
        _evidence,
    ),
    Tool(
        "owed_items",
        _BOTH,
        OwedItemsArguments,
        "Pre-TLC obligations still owed in your working folder as paginated JSON.",
        _owed_items,
    ),
    Tool(
        "graph_context",
        _BOTH,
        GraphContextArguments,
        "Code-graph neighborhood (callers and callees) around a file, symbol, or node id.",
        _graph_context,
    ),
    Tool(
        "call_slice",
        _BOTH,
        CallSliceArguments,
        "Intra-part call tree from an entry symbol, with exits and outward crossings.",
        _call_slice,
    ),
    Tool(
        "read",
        _BOTH,
        ReadArguments,
        "Read one or more kept repository file slices (`requests`), with AST symbol headers and "
        "lines numbered. An answer holds at most "
        f"{READ_LIMIT:,} characters across the batch: a longer slice is cut and says from which "
        "line to read on.",
        _read,
    ),
    Tool(
        "other_kept",
        _BOTH,
        OtherKeptArguments,
        "List paginated fallback repository paths outside your part's code/reads manifest, "
        f"bounded to {MANIFEST_PAGE_BYTES:,} UTF-8 bytes per page.",
        _other_kept,
    ),
    Tool(
        "list_files",
        _BOTH,
        ListFilesArguments,
        "List paginated paths from the `code` or `reads` manifest section, bounded to "
        f"{MANIFEST_PAGE_BYTES:,} UTF-8 bytes per page.",
        _list_files,
    ),
    Tool(
        "notes",
        _WRITER,
        NotesArguments,
        "Write your notes file for this piece of work, whole: at most "
        f"{NOTES_LIMIT:,} characters, since every later piece of work that reads it is given it "
        "whole. " + NO_CREDENTIAL_IN_NOTES,
        _notes,
    ),
    Tool(
        "submit",
        _WRITER,
        SubmitArguments,
        SUBMIT_DESCRIPTION,
        _submit,
        described=_submit_described,
    ),
    Tool(
        "blocked",
        _WRITER,
        BlockedArguments,
        "Say that you cannot do this piece of work, and why. The piece of work ends.",
        _blocked,
    ),
    Tool(
        "objections",
        _REVIEWER,
        ObjectionsArguments,
        "Hand in your verdict and your objections to the work you were shown.",
        _objections,
    ),
)
