"""One piece of work as a state machine (spec section 6), with no ACP and no MCP in it: the tools
of a session MAGE started call it, and the runner moves it from outside. Its states and the
events that move them are one table, `TRANSITIONS`; a method moves the work only through it, and
`ANSWERS` says which tools answer in which state. A submission's checks run on the bytes taken at
the call, in a folder of their own (`mage_infra.agents.submission`), so an edit made while they
run belongs to the next submission."""

import asyncio
import inspect
import json
import logging
import secrets
import shutil
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, cast, get_args

from mage_core.agents import (
    CallSliceQuery,
    CheckoutText,
    EvidenceQuery,
    ExactChecks,
    GraphContextQuery,
    OwedItemsQuery,
    StructuredExactChecks,
    TurnRequest,
)
from mage_core.json import JsonValue
from mage_core.runs import RunFailure
from mage_modeling.checks import (
    NORMALIZED_REPEAT_LIMIT as NORMALIZED_REPEAT_LIMIT,
)
from mage_modeling.checks import (
    LoopDetector,
    exact_problems_digest,
    normalize_coordinates,
    normalized_problems_digest,
)
from mage_modeling.problems import codes_of
from mage_modeling.work_graph import ConfidenceFilter, ContextDirection

from mage_infra import code_graph
from mage_infra.agents import image, submission
from mage_infra.agents import record as records
from mage_infra.agents.image import Image
from mage_infra.agents.left_open import state_open
from mage_infra.agents.record import Record
from mage_infra.agents.review import NotActedOn, TurnReview, to_repair, vetted
from mage_infra.agents.submission import Submission
from mage_infra.fs.threads import in_thread

State = Literal["working", "checking", "accepted", "stopped", "blocked", "ended"]
Phase = Literal["work", "revision"]
Event = Literal[
    "untyped",
    "typed",
    "refused",
    "refused again",
    "clean",
    "new problems",
    "problems again",
    "normalized repeat",
    "wait passed",
    "asked again",
    "failed",
    "stop",
    "blocked",
    "begin",
    "fall back",
    "settle",
    "revert",
    "end",
]

ACCEPTED = "accepted. Stop now, and change nothing more."
STILL_CHECKING = "still checking: call `submit` again with the same result."
CHECKS_FOUND = "MAGE's checks found these problems in what you submitted"
"""How an answer to a submission begins its list of the exact checks' problems."""
RULE_REFUSED = "MAGE cannot keep this result"
"""How an answer to a submission begins when a rule of the result refused it, before any check."""
STOPPED = "No further repair is taken: stop now, and change nothing more."
OVER = "This piece of work has ended: stop, and change nothing more."
CHECK_LATE = "MAGE's quick check did not finish in time: call `submit`, which checks in full."
EVIDENCE_LATE = "MAGE's evidence did not come in time: go on without it, or ask again."
OWED_ITEMS_LATE = "MAGE's owed items check did not finish in time: ask again, or call `submit`."
GRAPH_CONTEXT_LATE = "MAGE's code graph context query did not finish in time: ask again."
CALL_SLICE_LATE = "MAGE's call slice query did not finish in time: ask again."

_log = logging.getLogger(__name__)

READ_LIMIT = 40_000
"""The most characters `read` answers at once (about 10,000 tokens): a coding agent keeps an
answer of that size whole in its context, and a larger file is read by ranges, as the cut answer
says how."""
MANIFEST_PAGE_BYTES = 5_120
"""Maximum UTF-8 byte size for one page of `other_kept` or `list_files`."""
FATAL_SOURCE_ERRORS = frozenset({"source-changed", "source-unavailable"})
"""`RunError.type` values from frozen source verification that immediately terminate the work."""
NOTES_LIMIT = 20_000
"""The most characters a notes file holds: every later piece of work that reads it is given it
whole, outside the packet's budgets, so its size is bounded where it is written."""
PROGRESS_S = 10.0  # a call of `submit` that waits for its checks reports progress this often
CLEAN = "0 problems"  # how the exact checks answer a checkout with no problem
SCRATCH = "scratch"  # under the run's folder: the bytes each submission's checks ran on
GIT = ".git"  # the checkout's pointer to the store, which no folder of a submission holds

_STATES: tuple[State, ...] = get_args(State)
_TAKING: tuple[State, ...] = ("working", "checking")  # the states that take a submission


class FolderUnread(Exception):
    """`submit` could not read the working folder: `error` is what the file system answered.
    Nothing else `submit` raises (its wait, its reports of progress) is this."""

    def __init__(self, error: OSError) -> None:
        super().__init__(type(error).__name__)
        self.error = error


@dataclass(frozen=True)
class ReadSlice:
    """One slice request for `Work.read`: `path` in the repository and optional 1-based range."""

    path: str
    first: int | None = None
    last: int | None = None


@dataclass(frozen=True)
class Row:
    """A row of the table: what the event does in the state, and the state it leaves."""

    does: str
    then: State


TRANSITIONS: Mapping[tuple[State, Event], Row] = {
    ("working", "untyped"): Row("answers what the type needs; no check", "working"),
    ("working", "typed"): Row(
        "puts back what is outside `writable`, in the bytes taken and on disk (naming it), takes "
        "out statements only code writes, writes the bytes taken into a folder of their own under "
        "the run's scratch, and there asks the rules, then the checks",
        "checking",
    ),
    ("checking", "refused"): Row("answers the rule's reason", "working"),
    ("checking", "refused again"): Row(
        "a refusal this phase has answered before: answers `STOPPED` with it", "stopped"
    ),
    ("checking", "clean"): Row("saves the receipt, answers `ACCEPTED`", "accepted"),
    ("checking", "new problems"): Row("answers them, with what was put back", "working"),
    ("checking", "problems again"): Row(
        "problems this phase has answered before (the last, or any earlier: a cycle), or only "
        "codes of `openable` for the second time (a submission with files put back does not "
        "count): answers `STOPPED` with the problems",
        "stopped",
    ),
    ("checking", "normalized repeat"): Row(
        f"a refusal or problems whose coordinate-normalized multiset repeated "
        f"{NORMALIZED_REPEAT_LIMIT} consecutive times in this phase: answers `STOPPED`",
        "stopped",
    ),
    ("checking", "wait passed"): Row(
        "`tool_wait_s` passed: answers `STILL_CHECKING`; the check goes on", "checking"
    ),
    ("checking", "asked again"): Row(
        "`submit`, whatever its bytes or result: waits on the same check within its own "
        "`tool_wait_s` and gets that check's one answer; starts nothing",
        "checking",
    ),
    ("checking", "failed"): Row(
        "the rules or the checks raised: answers `STOPPED`; the error is recorded and `settle` "
        "raises it",
        "stopped",
    ),
    ("working", "failed"): Row(
        "a fatal tool failure (such as frozen source drift) ended the piece; `settle` raises it",
        "stopped",
    ),
    ("accepted", "failed"): Row(
        "a fatal tool failure during review ended the piece; `settle` raises it",
        "stopped",
    ),
    **{
        (state, "stop"): Row(
            "a running check is cancelled; no submission is taken any more", "stopped"
        )
        for state in _TAKING
    },
    **{
        (state, "blocked"): Row("a running check is cancelled; the reason is recorded", "blocked")
        for state in _TAKING
    },
    ("accepted", "begin"): Row(
        "keeps the receipt to fall back to; forgets the problems answered", "working"
    ),
    ("accepted", "settle"): Row(
        "puts back, from the receipt, whatever changed after it", "accepted"
    ),
    ("accepted", "revert"): Row(
        "`revert()`, once a later phase was accepted and settled: the receipt kept at `begin` "
        "stands again, in the record too, and the files are put back from it",
        "accepted",
    ),
    ("stopped", "fall back"): Row(
        "`settle()` in a later phase: falls back to the receipt kept, then settles as `accepted`",
        "accepted",
    ),
    ("blocked", "fall back"): Row(
        "`settle()` in a later phase: falls back to the receipt kept, then settles as "
        "`accepted`; the reason stays in the record",
        "accepted",
    ),
    ("stopped", "settle"): Row(
        "in the first phase: with a typed submission, the files back to its bytes, then code "
        "states open what it may (`left_open`); with none, back to `before`. Once: a later "
        "call puts the files back as the first left them",
        "stopped",
    ),
    ("blocked", "settle"): Row(
        "in the first phase: puts back what lies outside the patterns as `before` holds it "
        "(`Mage.sysml`, dotted paths, the `.git` pointer); the agent's own files stay as they are",
        "blocked",
    ),
    **{(state, "end"): Row("every tool answers `OVER` from here", "ended") for state in _STATES},
}
"""How a piece of work moves (the task's table). A state and an event with no row leave the work
as it is; a tool its state does not answer (`ANSWERS`) answers `OVER`, and an outcome, once had,
is never overwritten."""

ANSWERS: Mapping[State, frozenset[str]] = {
    "working": frozenset(
        {
            "check",
            "evidence",
            "owed_items",
            "graph_context",
            "call_slice",
            "read",
            "other_kept",
            "list_files",
            "notes",
            "submit",
            "blocked",
        }
    ),
    "checking": frozenset(
        {
            "check",
            "evidence",
            "owed_items",
            "graph_context",
            "call_slice",
            "read",
            "other_kept",
            "list_files",
            "notes",
            "submit",
            "blocked",
        }
    ),
    "accepted": frozenset(
        {
            "evidence",
            "owed_items",
            "graph_context",
            "call_slice",
            "read",
            "other_kept",
            "list_files",
            "objections",
        }
    ),  # the reviewer's, then
    "stopped": frozenset(),
    "blocked": frozenset(),
    "ended": frozenset(),
}
"""The tools that answer in each state; any other answers `OVER`. A `submit` whose check's answer
no call has had yet gets that answer, in any state (`asked again`)."""


@dataclass(frozen=True)
class Functions:
    """What the flow handed the runner for this piece of work."""

    exact_checks: ExactChecks
    quick_checks: CheckoutText | None
    graph_evidence: CheckoutText | EvidenceQuery | None
    owed_items: OwedItemsQuery | None = None
    graph_context: GraphContextQuery | None = None
    call_slice: CallSliceQuery | None = None


@dataclass(frozen=True)
class Outcome:
    kind: Literal["accepted", "opened", "stuck", "nothing", "blocked"]
    result: JsonValue | None = None
    """accepted: its result; opened, stuck: the last typed submission's."""
    feedback: str | None = None
    """opened: what code stated open; stuck: the problems left; blocked: the reason."""


class Work:
    """One piece of work (see the module's docstring and `TRANSITIONS`). `before` is the checkout
    as the flow left it, before any session; `tool_wait_s` is how long a call of `submit` waits
    for its checks, in `clock`'s seconds."""

    def __init__(
        self,
        request: TurnRequest,
        functions: Functions,
        record: Record,
        *,
        before: Image,
        tool_wait_s: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._request = request
        self._functions = functions
        self._record = record
        self._before = before
        self._tool_wait_s = tool_wait_s
        self._clock = clock
        self.state: State = "working"
        self.phase: Phase = "work"
        self._submissions = 0  # the typed ones, numbered for their scratch folders
        self._check: asyncio.Task[str] | None = None  # until a call has had its one answer
        self._cancelled: list[asyncio.Future[str]] = []  # awaited by `settle`
        self._loop = LoopDetector[str]()  # exact any-earlier and bounded normalized repeat tracker
        self._owed = 0  # the answers of this phase that named only codes of `openable`
        self._last: Submission | None = None  # the last typed submission
        self._left: str | None = None  # the problems, or the rule's reason, answered to it
        self._receipt: Submission | None = None  # the receipt that stands
        self._kept: Submission | None = None  # the receipt before this phase, kept at `begin`
        self._failure: Exception | None = None  # what the rules or the checks raised
        self._settled: Image | None = None  # the files a first phase's settling left
        self._outcome: Outcome | None = None
        self._handed = ""  # the review facts the reviewer was given (`reviewed_with`)
        self._repair_asked = False  # the reviewer was answered what to repair: once a review

    @property
    def request(self) -> TurnRequest:
        """The request for this piece of work."""
        return self._request

    @property
    def result_type(self) -> type[Any]:
        """The type a submission's `result` is read as: the MCP server lists its schema."""
        return self._request.result_type

    async def check(self) -> str:
        """The quick checks (the exact checks when there are none) over the checkout as it is,
        within `tool_wait_s`."""
        if "check" not in ANSWERS[self.state]:
            return OVER
        self._record.explicit_checks += 1
        self._called("check")
        checks = self._functions.quick_checks or self._functions.exact_checks
        return await self._checked_query(checks(self._request.checkout), CHECK_LATE)

    async def evidence(self, section: str | None = None) -> str:
        """The code graph's evidence for the checkout as it is, within `tool_wait_s`."""
        if "evidence" not in ANSWERS[self.state]:
            return OVER
        self._called("evidence")
        fn = self._functions.graph_evidence
        if fn is None:
            return "MAGE has no evidence of the code graph for this piece of work."
        if section is not None and _accepts_section(fn):
            call = cast(EvidenceQuery, fn)(self._request.checkout, section=section)
        else:
            call = cast(CheckoutText, fn)(self._request.checkout)
        return await self._checked_query(call, EVIDENCE_LATE)

    async def owed_items(
        self,
        category: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
        example_offset: int = 0,
        example_limit: int | None = None,
    ) -> str:
        """Pre-TLC owed items for the checkout as it is, rendered as JSON, within `tool_wait_s`."""
        if "owed_items" not in ANSWERS[self.state]:
            return OVER
        self._called("owed_items")
        fn = self._functions.owed_items
        if fn is None:
            return "MAGE has no owed items check for this piece of work."
        return await self._checked_query(
            fn(
                self._request.checkout,
                category=category,
                limit=limit,
                cursor=cursor,
                example_offset=example_offset,
                example_limit=example_limit,
            ),
            OWED_ITEMS_LATE,
        )

    async def graph_context(
        self,
        target: str,
        direction: ContextDirection = "both",
        depth: int = 1,
        min_confidence: ConfidenceFilter = "all",
        max_nodes: int = 80,
        max_edges: int = 200,
        include_source: bool = True,
        cursor: str | None = None,
        *,
        fallback: GraphContextQuery | None = None,
    ) -> str:
        """Code-graph neighborhood around `target`, within `tool_wait_s`."""
        if "graph_context" not in ANSWERS[self.state]:
            return OVER
        self._called("graph_context")
        fn = self._functions.graph_context or fallback
        if fn is None:
            return "MAGE has no code graph context query for this piece of work."
        return await self._in_time(
            fn(
                target,
                direction=direction,
                depth=depth,
                min_confidence=min_confidence,
                max_nodes=max_nodes,
                max_edges=max_edges,
                include_source=include_source,
                cursor=cursor,
            ),
            GRAPH_CONTEXT_LATE,
        )

    async def call_slice(
        self,
        entry_symbol: str,
        part: str | None = None,
        max_depth: int = 4,
        min_confidence: ConfidenceFilter = "all",
        max_nodes: int = 80,
        max_edges: int = 200,
        include_exits: bool = True,
        include_source: bool = True,
        cursor: str | None = None,
        *,
        fallback: CallSliceQuery | None = None,
    ) -> str:
        """Intra-part call slice rooted at `entry_symbol`, within `tool_wait_s`."""
        if "call_slice" not in ANSWERS[self.state]:
            return OVER
        self._called("call_slice")
        fn = self._functions.call_slice or fallback
        if fn is None:
            return "MAGE has no call slice query for this piece of work."
        return await self._in_time(
            fn(
                entry_symbol,
                part=part,
                max_depth=max_depth,
                min_confidence=min_confidence,
                max_nodes=max_nodes,
                max_edges=max_edges,
                include_exits=include_exits,
                include_source=include_source,
                cursor=cursor,
            ),
            CALL_SLICE_LATE,
        )

    async def read(self, requests: Sequence[ReadSlice]) -> str:
        """Verified frozen repository file slices, with AST symbol headers when indexed, bounded
        by aggregate `READ_LIMIT` characters across the batch."""
        if "read" not in ANSWERS[self.state]:
            return OVER
        self._called("read", save=False)
        if not requests:
            records.save(self._request, self._record)
            return "No file slices requested."
        digests = await in_thread(code_graph.load_frozen_digests, self._request.graph_file)
        raw_graph = await in_thread(code_graph.read_graph_safe, self._request.graph_file)

        parts: list[str] = []
        omitted: list[str] = []
        remaining = READ_LIMIT
        for idx, req in enumerate(requests):
            norm = code_graph.code_path(req.path, self._request.repository)
            if norm not in self._request.kept:
                rendered = (
                    f"MAGE does not serve {norm}: the walk did not keep it as a file of the "
                    "repository."
                )
            elif code_graph.dotted(norm):
                rendered = (
                    f"MAGE does not serve {norm}: it is dotted, and MAGE serves no dotted path."
                )
            else:
                checked = await in_thread(
                    code_graph.verify_kept_source,
                    self._request.repository,
                    self._request.kept,
                    digests,
                    req.path,
                )
                if checked.status == "source_changed":
                    rendered = (
                        f"MAGE does not serve {norm}: source_changed (live bytes do not match "
                        "frozen SHA-256 digest)."
                    )
                elif checked.status == "source_unavailable":
                    kept = await in_thread(
                        code_graph.kept_file,
                        self._request.repository,
                        self._request.kept,
                        req.path,
                    )
                    if kept is None:
                        rendered = (
                            f"MAGE does not serve {norm}: source_unavailable (it does not lead "
                            "to a file the walk kept in the repository)."
                        )
                    else:
                        rendered = (
                            f"MAGE does not serve {norm}: source_unavailable (verified frozen "
                            "source cannot be read)."
                        )
                else:
                    self.record_seen_file(norm, save=False)
                    symbols = code_graph.ast_symbols(self._request.graph_file, norm, raw=raw_graph)
                    header_line = ""
                    if symbols:
                        shown_syms = ", ".join(symbols[:20])
                        more = f" (+{len(symbols) - 20} more)" if len(symbols) > 20 else ""
                        header_line = (
                            f"{norm} ({len(checked.lines)} lines; symbols: {shown_syms}{more}):\n"
                        )
                    elif len(requests) > 1:
                        header_line = f"{norm} ({len(checked.lines)} lines):\n"
                    body_limit = remaining - len(header_line)
                    if remaining <= 0 or body_limit <= 0:
                        omitted.extend(
                            code_graph.code_path(r.path, self._request.repository) or r.path
                            for r in requests[idx:]
                        )
                        break
                    sliced = _numbered(
                        norm, list(checked.lines), req.first, req.last, limit=body_limit
                    )
                    rendered = f"{header_line}{sliced}"

            sep = 2 if parts else 0
            if parts and remaining - sep - len(rendered) < 0:
                omitted.extend(
                    code_graph.code_path(r.path, self._request.repository) or r.path
                    for r in requests[idx:]
                )
                break
            parts.append(rendered)
            remaining -= sep + len(rendered)

        records.save(self._request, self._record)
        if omitted:
            parts.append(
                f"[Omitted remaining slices ({', '.join(omitted)}) to keep answer within "
                f"{READ_LIMIT:,} characters.]"
            )
        return "\n\n".join(parts)

    def other_kept(self, offset: int = 0, limit: int = 100) -> str:
        """Paginated sorted fallback repository paths (`other_kept_files`), bounded to
        `<= 5,120` UTF-8 bytes per page."""
        if "other_kept" not in ANSWERS[self.state]:
            return OVER
        self._called("other_kept")
        entries = code_graph.confined_kept_paths(
            self._request.repository, self._request.kept, self._request.other_kept_files
        )
        total = max(self._request.other_kept_total, len(entries))
        return _paginate_manifest_paths(entries, total=total, offset=offset, limit=limit)

    def list_files(
        self, section: Literal["code", "reads"], offset: int = 0, limit: int = 100
    ) -> str:
        """Paginated `code_files` or `read_files` manifest section, bounded to `<= 5,120` UTF-8
        bytes per page."""
        if "list_files" not in ANSWERS[self.state]:
            return OVER
        self._called("list_files")
        raw_entries = self._request.code_files if section == "code" else self._request.read_files
        entries = code_graph.confined_kept_paths(
            self._request.repository, self._request.kept, raw_entries
        )
        return _paginate_manifest_paths(
            entries,
            total=len(entries),
            offset=offset,
            limit=limit,
            extra={"section": section},
        )

    def record_seen_file(self, path: str, *, save: bool = True) -> None:
        """Record a repository file path observed read/accessed by the agent, if kept and
        non-dotted."""
        norm = code_graph.code_path(path, self._request.repository)
        if not norm or norm not in self._request.kept or code_graph.dotted(norm):
            return
        if norm not in self._record.seen_files:
            self._record.seen_files.append(norm)
            if save:
                records.save(self._request, self._record)

    def notes(self, text: str) -> str:
        """The piece of work's one notes file, written whole, of at most `NOTES_LIMIT`
        characters."""
        if "notes" not in ANSWERS[self.state]:
            return OVER
        self._called("notes")
        if len(text) > NOTES_LIMIT:
            return (
                f"MAGE wrote nothing: a notes file holds at most {NOTES_LIMIT:,} characters, and "
                f"this text has {len(text):,}. Shorten it, and call `notes` again with the whole "
                "text."
            )
        target = self._request.notes_dir / self._request.notes_file
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        return "Your notes are written."

    async def submit(
        self,
        result: JsonValue | str,
        declined: Sequence[NotActedOn] = (),
        *,
        progress: Callable[[], Awaitable[None]] | None = None,
    ) -> str:
        """The agent's submission (see `TRANSITIONS`). `progress` is called every 10 s of `clock`
        while the call waits for its checks. A check whose answer no call has had yet is the
        submission's that started it: this call waits on it and gets its answer."""
        if self._check is None and "submit" not in ANSWERS[self.state]:
            return OVER
        self._called("submit", save=False)
        if self._check is not None:
            self._move("asked again")
            return await self._answer(progress)
        request = self._request
        try:
            taken = image.take(request.checkout)  # first of all: the bytes at the call
        except OSError as error:
            raise FolderUnread(error) from error
        typed, why = submission.typed(request.result_type, result)
        if why is not None:
            self._move("untyped")
            return submission.recorded(request, self._record, self.phase, result, why, None)
        given = submission.prepared(request, self._before, taken, typed, declined, self.phase)
        self._submissions += 1
        folder = request.run_dir / SCRATCH / image.segment(request.message_id)
        folder /= str(self._submissions)
        shutil.rmtree(folder, ignore_errors=True)  # left by an earlier entry of this piece
        image.write(folder, {p: data for p, data in given.taken.items() if p != GIT})
        self._move("typed")
        self._last, self._left = given, None
        self._check = asyncio.create_task(self._checked(given, folder))
        return await self._answer(progress)

    async def checked(self) -> str | None:
        """The answer of the check that is running, or whose answer no call has had, waited for
        with no bound of its own: the runner's, once a prompt has ended with the work
        `checking`. That answer is then had, so a later `submit` starts a check of its own. None
        when there is no such check, or it was cancelled (or a call had its answer meanwhile)."""
        check = self._check
        if check is None:
            return None
        await asyncio.wait((check,))
        if self._check is not check:
            return None
        self._check = None  # its one answer is had
        return None if check.cancelled() else check.result()

    def blocked(self, reason: str) -> str:
        """The agent says it cannot do the piece of work, and why (see `TRANSITIONS`)."""
        if "blocked" not in ANSWERS[self.state]:
            return OVER
        self._called("blocked", save=False)
        self._move("blocked")
        self._cancel()
        self._record.blocked = reason
        records.save(self._request, self._record)
        return "Recorded: this piece of work has ended. Stop now, and change nothing more."

    def fail(self, error: Exception) -> None:
        """A tool of MAGE's own failed for this piece of work (`submit` could not read the working
        folder, or frozen source drifted/became unavailable): the work is stopped, takes no more
        tool calls, and `settle` raises `error`, so the piece fails at once with it. The work is
        stopped first; a record that cannot be saved then is logged, and undoes nothing."""
        self._failure = error
        if self._move("failed"):
            self._cancel()
        else:
            self.stop()
        self._record.error = f"{type(error).__name__}: {error}"
        try:
            records.save(self._request, self._record)
        except OSError as unsaved:
            _log.warning(
                "the record of %s could not be saved as it failed: %s",
                self._request.message_id,
                type(unsaved).__name__,
            )

    def reviewed_with(self, handed: str) -> None:
        """A review begins: `handed` is the review facts its reviewer is given, which an
        omission's `requires` may quote (`review.vetted`)."""
        self._handed = handed

    def objections(self, review: TurnReview) -> str:
        """The reviewer's verdict and objections, typed (a call that does not fit the type is
        answered by the tool and never reaches here), recorded once, while the work is accepted.
        Once per review, a call whose objections the screening would set aside for a citation the
        reviewer can repair is answered with them (`review.to_repair`) and not taken: the record
        keeps it apart, as `answered`, so that a person sees the reviewer was sent back."""
        if "objections" not in ANSWERS[self.state] or self._record.reviewed is not None:
            return OVER
        self._called("objections", save=False)
        if not self._repair_asked:
            answer = to_repair(self._request, review.objections, self._handed)
            if answer is not None:
                self._repair_asked = True
                self._record.answered = vetted(self._request, review.objections, self._handed)
                records.save(self._request, self._record)
                return answer
        self._record.reviewed = cast(dict[str, JsonValue], review.model_dump())
        records.save(self._request, self._record)
        return "Recorded. Stop now, and change nothing."

    def begin(self, phase: Phase) -> None:
        """Accepted work enters a later phase: the receipt is kept to fall back to, and the
        problems answered are forgotten."""
        if not self._move("begin"):
            raise RuntimeError(
                f"a phase begins only once a piece of work is accepted: {self.state}"
            )
        self.phase = phase
        self._kept = self._receipt
        self._check = None  # an answer no call had belongs to the phase before
        self._loop.clear()
        self._owed = 0
        self._outcome = None

    def revert(self) -> tuple[str, ...]:
        """A later phase that was accepted is dropped, once settled: the receipt kept at `begin`
        stands again (in the record too), the files are put back from it, and the outcome is
        `accepted` with its result; the paths touched. Refused in the first phase, before the
        phase is settled, and when the phase was not accepted."""
        if self.phase == "work":
            raise RuntimeError("only a later phase is reverted, never the first")
        if self._outcome is None:
            raise RuntimeError("a phase is reverted only once it is settled")
        kept = self._kept
        if kept is None or self._receipt is kept or not self._move("revert"):
            raise RuntimeError(f"only an accepted {self.phase} is reverted")
        submission.save_receipt(self._request, self._record, kept)
        self._receipt = kept
        self._outcome = Outcome("accepted", kept.result)
        return image.put_back(self._request.checkout, kept.taken)

    def stop(self) -> None:
        """No more submissions: the prompt ended, or the limit of the piece of work came."""
        if self._move("stop"):
            self._cancel()

    async def settle(self) -> tuple[str, ...]:
        """The files as the state says (see `TRANSITIONS`); the paths touched. It stops a work
        still taking submissions first, awaits every call it cancelled (an error of one is
        logged and fails nothing; a cancel of `settle` leaves them to the next call), and may be
        called again. After a failure (the rules or the checks raised), it raises that error and
        the work has no outcome. The runner alone calls it, one call at a time."""
        self.stop()
        while self._cancelled:  # before any file is put back; the reviewer may add one meanwhile
            cancelled = tuple(self._cancelled)
            await asyncio.wait(cancelled)
            for call in cancelled:
                if not call.cancelled() and (error := call.exception()) is not None:
                    _log.warning(
                        "a cancelled call of %s raised %s", self._request.message_id, repr(error)
                    )
            del self._cancelled[: len(cancelled)]
        if self._failure is not None:
            raise self._failure
        if self.phase != "work":
            self._move("fall back")
        receipt, checkout = self._receipt, self._request.checkout
        if self._move("settle") and self.state == "accepted" and receipt is not None:
            self._outcome = Outcome("accepted", receipt.result)
            records.save(self._request, self._record)
            return image.put_back(checkout, receipt.taken)
        if self.state == "blocked":
            self._outcome = Outcome("blocked", feedback=self._record.blocked)
            return image.put_back(checkout, self._before, only=submission.outside(self._request))
        if self.state != "stopped":
            return ()
        if self._settled is not None:
            return image.put_back(checkout, self._settled)
        found, last = image.take(checkout), self._last
        if last is None:
            image.put_back(checkout, self._before)
            self._outcome = Outcome("nothing")
        else:
            image.put_back(checkout, last.taken)
            opened = None
            if self._request.open_obligations is not None:
                opened = await state_open(self._request, self._record, self._before, last.taken)
            kind = "opened" if opened is not None else "stuck"
            self._outcome = Outcome(kind, last.result, opened or self._left)
        records.save(self._request, self._record)
        settled = self._settled = image.take(checkout)
        return tuple(sorted(p for p in {*found, *settled} if found.get(p) != settled.get(p)))

    def end(self) -> None:
        """Every tool answers `OVER` from here; the outcome stays."""
        self._move("end")
        self._cancel()

    def outcome(self) -> Outcome:
        """How the work ended, once settled. After a failure there is none: `settle` raised the
        error instead."""
        if self._outcome is None:
            raise RuntimeError("a piece of work has an outcome once it is settled")
        return self._outcome

    def _called(self, tool: str, *, save: bool = True) -> None:
        """Record one invocation of `tool` and persist the record when requested."""
        self._record.tool_calls[tool] = self._record.tool_calls.get(tool, 0) + 1
        if save:
            records.save(self._request, self._record)

    def _move(self, event: Event) -> bool:
        """Takes the table's row for `event` in this state; False when it has none."""
        row = TRANSITIONS.get((self.state, event))
        if row is None:
            return False
        self.state = row.then
        return True

    def _cancel(self) -> None:
        """A running check is cancelled, and an answer no call has had is dropped; `settle`
        awaits the check."""
        if self._check is not None:
            self._cut(self._check)
            self._check = None

    def _cut(self, call: asyncio.Future[str]) -> None:
        """`call` is cancelled (nothing, once it is done), and `settle` awaits it."""
        call.cancel()
        self._cancelled.append(call)

    async def _checked_query(self, call: Awaitable[str], late: str) -> str:
        """Execute `_in_time`, calling `fail` if a fatal source `RunFailure` is raised."""
        try:
            return await self._in_time(call, late)
        except RunFailure as failure:
            if failure.error.type in FATAL_SOURCE_ERRORS:
                self.fail(failure)
            raise

    async def _in_time(self, call: Awaitable[str], late: str) -> str:
        """`call`'s answer within `tool_wait_s` of `clock`; past it, `late`. A call past it, or
        whose caller is cancelled, is cancelled (`settle` awaits it)."""
        task = asyncio.ensure_future(call)
        try:
            ended = await submission.waited(task, self._clock, self._tool_wait_s, None, PROGRESS_S)
        except BaseException:
            self._cut(task)
            raise
        if ended:
            return task.result()
        self._cut(task)
        return late

    def _current(self) -> bool:
        """Whether the running task is the work's check and the work still waits on it."""
        return self.state == "checking" and asyncio.current_task() is self._check

    async def _answer(self, progress: Callable[[], Awaitable[None]] | None) -> str:
        """The running check's one answer, waited for within `tool_wait_s` of `clock` (reporting
        progress every `PROGRESS_S`), or `STILL_CHECKING` once that passed."""
        check = self._check
        assert check is not None
        if not await submission.waited(check, self._clock, self._tool_wait_s, progress, PROGRESS_S):
            self._move("wait passed")
            return STILL_CHECKING
        if self._check is check:
            self._check = None  # its one answer is had
        return OVER if check.cancelled() else check.result()

    async def _checked(self, given: Submission, folder: Path) -> str:
        """The check: its answer, moved through the table. What the rules or the checks raise
        stops the work, is recorded, and is raised again by `settle`, whatever the state then;
        what a cancelled check raises acts on nothing."""
        try:
            return await self._judged(given, folder)
        except Exception as error:
            if asyncio.current_task() is not self._check:  # cancelled, and failed after
                _log.warning(
                    "a cancelled check of %s raised %s", self._request.message_id, repr(error)
                )
                return OVER
            self._failure = error
            self._record.error = f"{type(error).__name__}: {error}"
            self._move("failed")
            return self._recorded(given, STOPPED)

    async def _judged(self, given: Submission, folder: Path) -> str:
        """The rules, then the exact checks, over the submission's folder, and the answer."""
        rules = self._request.result_rules
        refused = None if rules is None else await rules(folder, given.result)
        if not self._current():
            return OVER  # cancelled, and ended all the same: it acts on nothing
        if refused is not None:
            self._left = refused
            told = f"{RULE_REFUSED}: {refused}"
            stripped = refused.strip()
            repeat = self._again(
                f"refused:{stripped}",
                f"refused:{normalize_coordinates(stripped)}",
            )
            if repeat is not None:
                self._move("normalized repeat" if repeat == "normalized" else "refused again")
                return self._recorded(given, f"{STOPPED}\n\n{told}")
            self._move("refused")
            return self._recorded(given, f"{told}\n\nCorrect it, then call `submit` again.")
        exact_checks = self._functions.exact_checks
        if isinstance(exact_checks, StructuredExactChecks):
            report = await exact_checks.check_structured(folder)
            answer = report.text
            exact_key = f"checks:{exact_problems_digest(report.problems)}"
            normalized_key = f"checks:{normalized_problems_digest(report.problems)}"
        else:
            answer = await exact_checks(folder)
            stripped = answer.strip()
            exact_key = f"text:{stripped}"
            normalized_key = f"text:{normalize_coordinates(stripped)}"
        if not self._current():
            return OVER
        self._left = answer
        if answer.startswith(CLEAN):
            submission.save_receipt(self._request, self._record, given)
            self._receipt = given
            self._move("clean")
            return self._recorded(given, ACCEPTED)
        found = f"{CHECKS_FOUND}:\n\n{answer}"
        owed = codes_of(answer)
        self._owed += bool(owed) and owed <= self._request.openable and not given.put_back
        repeat = self._again(exact_key, normalized_key)
        if repeat == "exact" or self._owed > 1:
            self._move("problems again")
            return self._recorded(given, f"{STOPPED}\n\n{found}")
        if repeat == "normalized":
            self._move("normalized repeat")
            return self._recorded(given, f"{STOPPED}\n\n{found}")
        self._move("new problems")
        nudge = self._unseen_nudge()
        repair = f"{found}\n\nRepair them, then call `submit` again."
        if nudge:
            repair = f"{repair}\n\n{nudge}"
        return self._recorded(given, repair)

    def _unseen_nudge(self) -> str:
        """Soft advisory hint naming priority kept files not yet recorded in `seen_files`."""
        expected = [
            p
            for p in dict.fromkeys((*self._request.code_files, *self._request.read_files))
            if p in self._request.kept and not code_graph.dotted(p)
        ]
        seen = set(self._record.seen_files)
        unread = [p for p in expected if p not in seen]
        if not unread:
            return ""
        preview = ", ".join(f"`{p}`" for p in unread[:5])
        more = f" (+{len(unread) - 5} more)" if len(unread) > 5 else ""
        return (
            f"Note: MAGE has not observed reads of {preview}{more}; read any relevant files "
            "with `read` before your next `submit` if needed."
        )

    def _again(self, exact: str, normalized: str) -> Literal["exact", "normalized"] | None:
        """Record `(exact, normalized)` in this phase and report any exact or normalized repeat."""
        return self._loop.observe(exact, normalized)

    def _recorded(self, given: Submission, text: str) -> str:
        answer = submission.with_changes(text, given)
        return submission.recorded(
            self._request, self._record, given.phase, given.result, answer, given
        )


def _accepts_section(fn: object) -> bool:
    """Whether `fn` accepts a `section` keyword argument."""
    try:
        sig = inspect.signature(cast(Callable[..., Any], fn))
    except TypeError, ValueError:
        return False
    return "section" in sig.parameters or any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
    )


def _paginate_manifest_paths(
    entries: Sequence[str],
    *,
    total: int,
    offset: int,
    limit: int,
    extra: Mapping[str, object] | None = None,
) -> str:
    """Serialize one page of `entries` starting at `offset` bounded to `MANIFEST_PAGE_BYTES`."""
    safe_offset = max(0, offset)
    safe_limit = max(1, limit)
    effective_total = max(total, len(entries))
    prefix = dict(extra or {})

    def encode(paths: list[str]) -> str:
        end = safe_offset + len(paths)
        omitted = max(0, effective_total - end)
        next_offset = end if end < len(entries) else None
        payload = {
            **prefix,
            "offset": safe_offset,
            "limit": safe_limit,
            "total": effective_total,
            "returned": len(paths),
            "next_offset": next_offset,
            "omitted": omitted,
            "paths": paths,
        }
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    if safe_offset >= len(entries):
        return encode([])

    selected: list[str] = []
    for item in entries[safe_offset : safe_offset + safe_limit]:
        candidate = encode([*selected, item])
        if selected and len(candidate.encode("utf-8")) > MANIFEST_PAGE_BYTES:
            break
        selected.append(item)
        if len(candidate.encode("utf-8")) > MANIFEST_PAGE_BYTES:
            break
    return encode(selected)


def _numbered(
    path: str,
    lines: list[str],
    first: int | None,
    last: int | None,
    *,
    limit: int = READ_LIMIT,
) -> str:
    """`read`'s answer: the lines of `path` from `first` to `last` (the whole file by default),
    numbered, cut at `limit` with how to read on; or why no line is shown."""
    count = len(lines)
    if not lines:
        return f"{path} is empty."
    if (first is not None and first < 1) or (last is not None and last < 1):
        return f"Lines are numbered from 1: {path} has {count} lines."
    start, end = first or 1, min(last or count, count)
    if start > count:
        return f"{path} has {count} lines: line {start} is past its end."
    if end < start:
        return f"`last` ({last}) is before `first` ({start}): no line is between them."
    shown: list[str] = []
    size = 0
    for n in range(start, end + 1):
        line = f"{n}\t{lines[n - 1]}\n"
        if size + len(line) > limit:
            break
        shown.append(line)
        size += len(line)
    within = f"to keep an answer within {READ_LIMIT:,} characters"
    if not shown:  # one line longer than the limit: its start is shown
        body = f"{start}\t{lines[start - 1]}"[:limit]
        return (
            f"{body}\n\n[Line {start} of {path} has {len(lines[start - 1]):,} characters; MAGE "
            f"shows its start, {within}. Call `read` with `first` {start + 1} for the rest.]"
        )
    if len(shown) == end - start + 1:
        return "".join(shown)
    stop = start + len(shown) - 1
    return (
        f"{''.join(shown).removesuffix(chr(10))}\n\n[{path} has {count} lines; MAGE shows lines "
        f"{start} to {stop} of them, {within}. Call `read` with `first` {stop + 1} for the rest.]"
    )


class WorkRegistry:
    """The pieces of work by the tokens of their sessions, in memory: what the work tools look a
    caller up in. A token is new and hard to guess; a closed work keeps its tokens, which answer
    `OVER` from then on (its work has ended)."""

    def __init__(self) -> None:
        self._works: dict[str, tuple[Work, bool]] = {}

    def register(self, work: Work, *, reviewer: bool = False) -> str:
        """A new token for `work`: the reviewer's when `reviewer`, else the writer's."""
        token = secrets.token_urlsafe(32)
        self._works[token] = (work, reviewer)
        return token

    def find(self, token: str) -> tuple[Work, bool] | None:
        """The work a token was registered for, and whether it is the reviewer's."""
        return self._works.get(token)

    def forget(self, token: str) -> None:
        """`token` finds nothing from now on (a reviewer's, once its session is closed); the
        other tokens of its work stay."""
        self._works.pop(token, None)

    def close(self, work: Work) -> None:
        """`work` ends: its tokens answer `OVER`."""
        work.end()
