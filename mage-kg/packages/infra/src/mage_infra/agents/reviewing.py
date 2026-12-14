"""The review of an accepted piece of work (design section 6, step 10; ADR 0053), a step of the
runner (`mage_infra.agents.runner`): a second session of the same agent, in its reviewer's mode,
whose permits refuse every edit and whose token reaches `evidence`, `read` and `objections` only. It
is given what the writer worked from, the files and the result as MAGE accepted them, what MAGE
hands it about the checkout, the stage's rubric and the review's rules; a prompt that ends with no
review recorded is reminded once, within the piece's limit. A reviewer changes nothing:
once its session has ended the checkout is put back to the writer's receipt. Its objections are
screened (`review.vetted`; its call was answered once, by the same screening, when it cited what
MAGE cannot find: `Work.objections`); with any standing, the writer's session is prompted once
with them (`REVISE_TEXT`), and the revision is kept only when MAGE accepts it, it changes a file
and, for a specification, loses nothing (`spec_state.lost`); else the receipt before it stands.
Both sessions hold the piece of work's one slot. What became of each objection is kept in the
record, where the ending reads it."""

import difflib
import json
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Literal, Protocol, cast

from mage_core.agents import TurnRequest
from mage_core.json import JsonValue
from mage_modeling.stages import BEHAVIOR, SPECIFICATION
from pydantic import ValidationError

from mage_infra.agents import image, packet
from mage_infra.agents import record as records
from mage_infra.agents.piece import (
    Piece,
    ReviewSetting,
    RunnerSettings,
    additional_directories_for,
)
from mage_infra.agents.record import Record
from mage_infra.agents.review import (
    REVIEW_OPENING,
    REVIEW_RULES,
    REVISE_TEXT,
    NotActedOn,
    TurnReview,
    line,
    objected,
    owned_elsewhere,
    vetted,
)
from mage_infra.agents.sessions import (
    AgentSessions,
    Asked,
    ContextUsageSnapshot,
    ObservedToolCall,
    Session,
    ToolServer,
)
from mage_infra.agents.spec_state import kept, lost, spec_state
from mage_infra.agents.work import Work, WorkRegistry

PHASE = "revision"
REVIEWER_TOOL_NAMES = (
    "evidence",
    "owed_items",
    "graph_context",
    "call_slice",
    "read",
    "other_kept",
    "list_files",
    "objections",
)

COVERS: Mapping[ReviewSetting, frozenset[str] | None] = {
    "all": None,  # every stage with an agent
    "behavior-specification": frozenset({BEHAVIOR.name, SPECIFICATION.name}),
    "off": frozenset(),
}
"""The stages each setting of the review covers; None: every one."""

_log = logging.getLogger(__name__)

Role = Literal["writer", "reviewer"]


_READ_TOOL_NAMES = frozenset({"read", "read_file", "view", "view_file"})


class RecordObserver:
    """`SessionObserver` that persists sanitized ACP tool calls, `seen_files`, and
    context-usage snapshots onto a piece's `Record` without leaking host filesystem paths."""

    def __init__(
        self,
        request: TurnRequest,
        record: Record,
        role: Role,
        *,
        work: Work | None = None,
    ) -> None:
        self._request = request
        self._record = record
        self._role: Role = role
        self._work = work
        self._repository = _resolve_root(request.repository)
        self._checkout = _resolve_root(request.checkout)
        self._seen_calls: set[str] = set()

    def on_tool_call(self, event: ObservedToolCall) -> None:
        if event.call_id in self._seen_calls:
            return
        self._seen_calls.add(event.call_id)
        if event.server in ("agent", "unknown"):
            self._record.native_tool_calls += 1
        if self._work is not None and _is_completed_read(event):
            for location in event.locations:
                if not _is_checkout_only_location(location, self._repository, self._checkout):
                    self._work.record_seen_file(location, save=False)
        self._record.acp_tool_calls.append(
            {
                "call_id": event.call_id,
                "role": self._role,
                "server": event.server,
                "tool_name": event.tool_name,
                "status": event.status,
                "started_at": event.started_at,
                "total_ms": event.total_ms,
                "relative_path": _classify_locations(
                    event.locations, self._repository, self._checkout
                ),
            }
        )
        _save_observed(self._request, self._record)

    def on_usage_update(self, snapshot: ContextUsageSnapshot) -> None:
        self._record.context_snapshots.append(
            {
                "role": self._role,
                "used": snapshot.used,
                "size": snapshot.size,
                "cost_amount": snapshot.cost_amount,
                "cost_currency": snapshot.cost_currency,
                "timestamp": snapshot.timestamp,
            }
        )
        _save_observed(self._request, self._record)


def _is_completed_read(event: ObservedToolCall) -> bool:
    if event.status != "completed" or event.server != "agent":
        return False
    name = event.tool_name.lower()
    return name in _READ_TOOL_NAMES or name.startswith("read_")


def _is_checkout_only_location(
    location: str, repository: Path | None, checkout: Path | None
) -> bool:
    if not location.strip():
        return True
    raw = Path(location)
    if not raw.is_absolute():
        return False
    try:
        resolved = raw.resolve()
    except OSError, RuntimeError, ValueError:
        return True
    in_repo = repository is not None and resolved.is_relative_to(repository)
    in_checkout = checkout is not None and resolved.is_relative_to(checkout)
    return in_checkout and not in_repo


def _resolve_root(root: Path) -> Path | None:
    try:
        return root.resolve()
    except OSError, RuntimeError, ValueError:
        return None


def _classify_location(location: str, repository: Path | None, checkout: Path | None) -> str:
    if not location.strip():
        return "<outside>"
    raw = Path(location)
    try:
        if raw.is_absolute():
            resolved = raw.resolve()
        elif checkout is not None:
            resolved = (checkout / raw).resolve()
        else:
            return "<outside>"
    except OSError, RuntimeError, ValueError:
        return "<outside>"
    if repository is not None and resolved.is_relative_to(repository):
        return resolved.relative_to(repository).as_posix()
    if checkout is not None and resolved.is_relative_to(checkout):
        return f"checkout:{resolved.relative_to(checkout).as_posix()}"
    return "<outside>"


def _classify_locations(
    locations: Sequence[str], repository: Path | None, checkout: Path | None
) -> str | None:
    if not locations:
        return None
    classified = [_classify_location(location, repository, checkout) for location in locations]
    if "<outside>" in classified:
        return "<outside>"
    return classified[0]


def _save_observed(request: TurnRequest, record: Record) -> None:
    try:
        records.save(request, record)
    except OSError as error:
        _log.warning(
            "observed telemetry for %s could not be saved: %s",
            request.message_id,
            type(error).__name__,
        )


class Permits(Protocol):
    """What decides the requests of a session of a piece of work (`permissions.permit`):
    `edits` is False for a reviewer, whose session changes nothing."""

    def __call__(
        self, request: TurnRequest, tools: ToolServer, *, edits: bool = True
    ) -> Callable[[Asked], bool]: ...


async def review(
    piece: Piece,
    *,
    sessions: AgentSessions,
    registry: WorkRegistry,
    settings: RunnerSettings,
    tools: Callable[[str], ToolServer],
    permits: Permits,
    review_mode: str | None,
) -> None:
    """The review of `piece` and, when an objection stands, its one revision (see the module's
    docstring), when `settings.review` covers the piece's stage."""
    covered = COVERS[settings.review]
    if covered is not None and piece.request.stage not in covered:
        return
    request, work, record = piece.request, piece.work, piece.record
    handed, told = await _packet(piece)
    wanted = settings.reviewer  # the profile's review mode, when it has one, in place of its own
    if review_mode is not None:
        wanted = replace(wanted, mode=review_mode)
    work.reviewed_with(handed)  # the call and the record screen against the same texts
    token = registry.register(work, reviewer=True)
    session: Session | None = None
    try:
        served = tools(token)
        session = await sessions.open(
            cwd=request.checkout,
            tools=served,
            wanted=wanted,
            permit=permits(request, served, edits=False),
            additional_directories=additional_directories_for(request, settings),
            observer=RecordObserver(request, record, "reviewer", work=work),
        )

        def answered() -> bool:
            return record.reviewed is not None or work.state != "accepted"

        await piece.ask(session, told, answered)
        if not answered() and work.state == "accepted":
            # one reminder, as a writer is reminded once; none past the limit or a failed work
            await piece.ask(session, _reminder(piece.pace.named), answered)
    finally:
        if session is not None:
            await _closed(session, request.message_id)
        registry.forget(token)
        await work.settle()  # a reviewer changes nothing: the writer's receipt, as it was
    verdict = _verdict(piece)
    if verdict is not None:
        record.objections = vetted(request, verdict.objections, handed)
        if objected(record.objections):
            await _revision(piece)
    records.save(request, record)


async def _packet(piece: Piece) -> tuple[str, str]:
    """The review facts MAGE hands the review, and what the reviewer is told: what the writer
    worked from (`packet.material`, the evidence in the
    review facts when there are some), the files and the result as they are now, the review facts,
    and last the stage's rubric, whole, and `REVIEW_RULES`."""
    request, functions, review_facts = piece.request, piece.functions, piece.review_facts
    handed = "" if review_facts is None else (await review_facts(request.checkout)).strip()
    if review_facts is not None:
        evidence = handed
    elif functions.graph_evidence is not None:
        evidence = (await functions.graph_evidence(request.checkout)).strip()
    else:
        evidence = ""
    material = packet.material(request, evidence, shown=review_facts is None)
    mine, _ = packet.checkout_files(request)
    result = piece.work.outcome().result
    parts = [
        REVIEW_OPENING.rstrip(),
        _header(piece),
        *material.head,
        *material.tail,
        "## The files you review, as they are now\n\n" + _review_mine(request, mine),
        "## The result submitted with them\n\n" + json.dumps(result, ensure_ascii=False, indent=1),
    ]
    if review_facts is not None:
        parts.append(f"## What MAGE hands you about the checkout\n\n{handed}")
    parts += [
        f"## The rubric you judge by\n\n{request.review_rules.rstrip()}",
        REVIEW_RULES.rstrip(),
    ]
    return handed, "\n\n".join(parts)


def _review_mine(request: TurnRequest, mine: Sequence[tuple[str, str]]) -> str:
    if not mine:
        return "None."
    if sum(len(text.encode("utf-8")) for _, text in mine) <= packet.INLINE_MINE_LIMIT:
        return packet.blocks(mine)
    pointers = "\n".join(
        f"- `{path}` ({len(text.splitlines())} lines, {len(text.encode('utf-8')):,} bytes)"
        for path, text in mine
    )
    before = image.load(image.saved_in(request) / "before")
    if before is not None:
        diffs: list[str] = []
        for shown_path, after_text in mine:
            rel = shown_path.lstrip("/")
            prev_bytes = before.get(rel)
            prev_text = "" if prev_bytes is None else prev_bytes.decode("utf-8", errors="replace")
            if prev_text == after_text:
                continue
            diff_lines = difflib.unified_diff(
                prev_text.splitlines(keepends=True),
                after_text.splitlines(keepends=True),
                fromfile=f"a/{rel}",
                tofile=f"b/{rel}",
            )
            diffs.append("".join(diff_lines))
        diff_body = "".join(diffs).rstrip("\n")
        if diff_body:
            candidate = (
                f"Checkout files exceed {packet.INLINE_MINE_LIMIT:,} bytes; inspect them in "
                f"{request.checkout}:\n{pointers}\n\n"
                f"Writer diff:\n````diff\n{diff_body}\n````"
            )
            if len(candidate.encode("utf-8")) <= packet.INLINE_MINE_LIMIT:
                return candidate
    return (
        f"Checkout files exceed {packet.INLINE_MINE_LIMIT:,} bytes; inspect them directly in "
        f"{request.checkout}:\n{pointers}"
    )


def _header(piece: Piece) -> str:
    """Where the reviewer's files are, in real paths, its tools by the names the agent gives
    them, and how it hands in its review."""
    request, named = piece.request, piece.pace.named
    tools = [f"`{named(tool)}`" for tool in REVIEWER_TOOL_NAMES]
    floor = packet.skills_floor_line(request)
    skills = f"{floor}\n" if floor is not None else ""
    return (
        "## Where things are\n\n"
        f"The files you review are in {request.checkout}: inspect writable or generated checkout "
        "files there directly with your own tools, and change none of them (never pass checkout "
        f"paths to `{named('read')}`). The repository is {request.repository}: read its files "
        f"where they lie, and change none of them; `{named('read')}` serves only the kept files "
        f"of the repository, and `{named('list_files')}` / `{named('other_kept')}` paginate "
        "overflowing repository file lists.\n"
        f"{skills}\n"
        "## MAGE's tools\n\n"
        f"For this review: {', '.join(tools[:-1])} and {tools[-1]}. When you have judged, call "
        f"`{named('objections')}` once, with `verdict` and `objections`, each objection an "
        "object with the fields the rules below name: `kind`, `file`, `element`, `path`, "
        "`quote`, `observed`, `proposed` and `requires`."
    )


NO_VERDICT = "The review gave no verdict."
"""What a piece's record says of its review when the reviewer handed in none."""


def _reminder(named: Callable[[str], str]) -> str:
    return (
        "No review of yours is recorded: MAGE took nothing you handed in. Call "
        f"`{named('objections')}` once, with `verdict` and `objections`, as the rules above say; "
        "a review with nothing to revise is `satisfied`."
    )


def _verdict(piece: Piece) -> TurnReview | None:
    """The review the reviewer handed in, read; None, and why in the record, when it handed in
    none or one that cannot be read."""
    given, record = piece.record.reviewed, piece.record
    if given is None:
        record.review = NO_VERDICT
        return None
    try:
        return TurnReview.model_validate(given)
    except ValidationError as error:
        record.review = f"The review could not be read: {error}"
        return None


async def _revision(piece: Piece) -> None:
    """The writer's one revision of the objections that stand (see the module's docstring); each
    of them is then `revised` (`after a repair`), `declined: ` with the reason given (and the
    file it belongs to, `for`), or `dropped: ` with why. None when none stands: an objection set
    aside is never sent to the writer."""
    request, work, record = piece.request, piece.work, piece.record
    acted = [o for o in record.objections if o["outcome"] == "open"]
    if not acted:
        return
    listed = "\n".join(f"{n}. {line(o)}" for n, o in enumerate(acted, start=1))
    verdicts = piece.spec_verdicts
    accepted = None if verdicts is None else await spec_state(request, verdicts)
    before = image.take(request.checkout)
    work.begin(PHASE)
    await piece.prompt(f"{REVISE_TEXT}\n\n## The objections\n\n{listed}")
    await work.settle()
    declined: dict[int, NotActedOn] = {}
    if not kept(piece):
        answers = [str(s["answer"]) for s in record.submissions if s["phase"] == PHASE]
        said = (
            f"dropped: {answers[-1]}"
            if answers
            else "dropped: the revision changed no file and gave no reason"
        )
    else:
        declined = _declined(piece)
        submitted = sum(s["phase"] == PHASE for s in record.submissions)
        if image.take(request.checkout) == before:
            work.revert()
            said = "dropped: the revision returned its files unchanged"
        elif (
            verdicts is not None
            and accepted is not None
            and (why := lost(accepted, await spec_state(request, verdicts))) is not None
        ):
            work.revert()
            said = f"dropped: {why}"
        else:
            said = "revised after a repair" if submitted > 1 else "revised"
    for number, objection in enumerate(acted, start=1):
        given = declined.get(number)
        if given is None:
            objection["outcome"] = said
            continue
        objection["outcome"] = f"declined: {given.reason.strip()}"
        owner = owned_elsewhere(request, given.owner)
        if owner is not None:
            objection["for"] = owner


def _declined(piece: Piece) -> dict[int, NotActedOn]:
    """The objections the kept revision declined, by number, as its receipt keeps them."""
    receipt = piece.record.receipt or {}
    given = cast(list[JsonValue], receipt.get("declined") or [])
    read = [NotActedOn.model_validate(entry) for entry in given]
    return {entry.objection: entry for entry in read}


async def _closed(session: Session, message_id: str) -> None:
    """`session` closed; an error of its `close` is logged, since what the review found stands."""
    try:
        await session.close()
    except Exception as error:
        _log.warning("the reviewer's session of %s did not close: %r", message_id, error)
