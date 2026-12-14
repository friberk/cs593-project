"""What a piece of work keeps of itself, and where it may write: one record a piece of work,
`<run_dir>/pieces/<message id, quoted>.json` (the context's size, the files left out of it, each
submission, the review, and the result), and the rule for the paths a piece of work may write
(a dotted path, `Mage.sysml` and any file no writable pattern allows are refused).

The record is saved as the piece of work goes, and with the exception that ends it (`error`), so
that a failed piece of work can be read without a rerun, and saved whole or not at all. A piece of
work whose record holds its result is not run again: the saved result is returned; one whose record
cannot be read starts as one with none."""

import json
import logging
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path, PurePosixPath
from typing import Any, cast
from urllib.parse import quote

from mage_core.agents import TurnRequest, TurnResult, Usage
from mage_core.json import JsonValue
from mage_modeling.library import MAGE_FILE

RECORDS = "pieces"
_SAVING = ".saving"  # the suffix of the file a save writes before it takes the record's place

_log = logging.getLogger(__name__)


@dataclass
class Record:
    message_id: str
    thread_id: str
    context_characters: int = 0
    """The characters of the packet code assembled (`packet.Context.characters`: the human and
    the system text); not the runner's header nor the piece line, which come before them."""
    review: str | None = None
    """What became of the review, when it could not be read."""
    objections: list[dict[str, JsonValue]] = field(default_factory=list[dict[str, JsonValue]])
    """The review's objections, typed, each with its `outcome`: `open`, or `set aside: ` with
    why code would not act on it."""
    result: dict[str, JsonValue] | None = None
    """The piece of work's result."""
    error: str | None = None
    """The exception that ended the piece of work: an `AgentUnavailable` with its reason, any
    other by its class alone (`runner`: a message may carry a secret); None when none did."""
    opened: list[str] = field(default_factory=list[str])
    """What code stated open when the turn ended with it owed (`TurnRequest.open_obligations`);
    empty when nothing was."""
    put_back: bool = False
    """Whether the turn's files were put back as they were before it, for code to state open
    what they owe (its own files had a problem code may not state open)."""
    not_kept: dict[str, str] = field(default_factory=dict[str, str])
    """The agent's own files, by their path in the checkout, as they were when they were put
    back (`put_back`): kept for reading afterwards (`mtk-dq6.55`)."""
    submissions: list[dict[str, JsonValue]] = field(default_factory=list[dict[str, JsonValue]])
    """Each submission of a piece of work run in a session (`mage_infra.agents.work`), in order:
    its `phase`, its `result` as given (as read, once it is of its type), the files `put_back`
    and what it was `answer`ed."""
    receipt: dict[str, JsonValue] | None = None
    """The receipt that stands (`work`): its `phase`, `result`, the objections it `declined` and
    the folder its allowed files are `saved` in, under the run's folder; None: none."""
    blocked: str | None = None
    """Why the agent said it could not do the piece of work (`work`); None: it did not."""
    reviewed: dict[str, JsonValue] | None = None
    """What the reviewer's `objections` was given (`work`): its `verdict` and `objections`, as
    given; None: no review answered."""
    answered: list[dict[str, JsonValue]] = field(default_factory=list[dict[str, JsonValue]])
    """The objections of the reviewer's call that MAGE answered and did not take
    (`review.to_repair`), as the screening kept them, each with its `outcome`, as `objections`;
    saved at the answer. Empty: no call was answered (or the record is older than the answer)."""
    started_at: float | None = None
    """When the piece of work started in its session, in wall-clock seconds (`runner`): its
    latest start, when an engine started again ran it again; None: an old runner's record."""
    ended_at: float | None = None
    """When it ended, with its result or with the error that ended it; None: it has not."""
    rate_limited_at: float | None = None
    """When the agent first met its rate limit since a prompt of this piece of work was last
    answered, in wall-clock seconds (`mage_infra.agents.piece`): the piece's patience runs from
    it, also across an engine started again; None: it has not met one since."""
    tool_calls: dict[str, int] = field(default_factory=dict[str, int])
    """Counts of invocations of `Work` tools (`check`, `evidence`, `read`, `notes`, `submit`,
    `blocked`, `objections`)."""
    caps_hit: dict[str, int] = field(default_factory=dict[str, int])
    """Counts of prose evidence caps that fired when rendering evidence for this piece."""
    presented_files: list[str] = field(default_factory=list[str])
    """Repository paths presented to the agent in the opening prompt or manifest."""
    seen_files: list[str] = field(default_factory=list[str])
    """Repository paths observed read or accessed by the agent."""
    acp_tool_calls: list[dict[str, JsonValue]] = field(default_factory=list[dict[str, JsonValue]])
    """Sanitized ACP tool-call telemetry records captured during the piece."""
    effective_effort: str | None = None
    """Writer reasoning effort option applied to this piece, if configured."""
    cached: bool = False
    """Whether this piece was fulfilled from the turn cache."""
    context_snapshots: list[dict[str, JsonValue]] = field(
        default_factory=list[dict[str, JsonValue]]
    )
    """ACP context window / usage update snapshots captured during the piece."""
    writer_usage: dict[str, JsonValue] | None = None
    """Serialized `Usage` accumulated from writer prompts (`None` if none answered)."""
    reviewer_usage: dict[str, JsonValue] | None = None
    """Serialized `Usage` accumulated from reviewer prompts (`None` if none answered)."""
    explicit_checks: int = 0
    """Count of explicit MCP `check` calls (excludes `submit`-invoked checks)."""
    queue_wait_ms: float | None = None
    """Milliseconds spent waiting for a runner session slot before admission."""
    native_tool_calls: int = 0
    """Count of non-MAGE native ACP tool calls observed during the piece."""


def writable(request: TurnRequest, shown: str) -> bool:
    """Whether the turn may write the checkout's file `shown` (`/<path>`)."""
    if shown == f"/{MAGE_FILE}":
        return False
    return any(PurePosixPath(shown).full_match(pattern) for pattern in request.writable)


def name_of(message_id: str) -> str:
    """Where the record of the piece of work `message_id` is, in its run's folder."""
    return f"{RECORDS}/{quote(message_id, safe='')}.json"


def _record_file(request: TurnRequest) -> Path:
    return request.run_dir / name_of(request.message_id)


def read(request: TurnRequest) -> Record | None:
    """The piece of work's record; None when it has none, or one that cannot be read (logged by
    the class of what was wrong, never its text), so that a piece entered again starts afresh."""
    path = _record_file(request)
    if not path.is_file():
        return None
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise TypeError(f"expected object, got {type(loaded).__name__}")
        allowed = {f.name for f in fields(Record)}
        raw = cast(dict[str, Any], loaded)
        return Record(**{k: v for k, v in raw.items() if k in allowed})
    except (ValueError, TypeError) as error:
        _log.warning(
            "the record of %s cannot be read (%s): it starts as one with none",
            request.message_id,
            type(error).__name__,
        )
        return None


def usage_dict(usage: Usage) -> dict[str, JsonValue]:
    """Serialize `usage` as a JSON object while preserving `None` vs `0`."""
    return cast(dict[str, JsonValue], asdict(usage))


def end(request: TurnRequest, record: Record, result: TurnResult) -> TurnResult:
    record.result = cast(dict[str, JsonValue], asdict(result))
    save(request, record)
    return result


def save(request: TurnRequest, record: Record) -> None:
    """`record` saved whole or not at all: written beside the record first, then put in its
    place (as `image.save` does), so that `read` never reads half of one."""
    path = _record_file(request)
    path.parent.mkdir(parents=True, exist_ok=True)
    saving = path.with_name(path.name + _SAVING)
    try:
        saving.write_text(
            json.dumps(asdict(record), ensure_ascii=False, indent=1), encoding="utf-8"
        )
        os.replace(saving, path)
    finally:
        saving.unlink(missing_ok=True)


def turn_result(saved: dict[str, JsonValue]) -> TurnResult:
    """The `TurnResult` `end` saved."""
    return TurnResult(
        cast(Any, saved["ending"]),
        saved["result"],
        cast(str | None, saved["feedback"]),
        Usage(**cast(dict[str, Any], saved["usage"])),
        tuple(cast(list[str], saved["objections"])),
    )
