"""The agent port: one piece of work of a coding agent, held to MAGE's exact checks until it
ends.

The port names no agent library. An adapter (in `mage_infra`) runs the turn; the
derivation reads only the `TurnResult`.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

from mage_core.errors import DomainError
from mage_core.json import JsonValue

TurnEnding = Literal["satisfied", "unsatisfied", "failed", "blocked"]
"""`blocked`: the agent said it cannot do the piece of work, and `TurnResult.feedback` is its
reason."""


@dataclass(eq=False)
class AgentUnavailable(DomainError):
    """The agent cannot be used now (not installed, not signed in, its service not reachable).
    `reason` is for a person: what to do. Never the agent's raw output, which may carry a
    secret."""

    reason: str


@dataclass(eq=False)
class AgentRateLimited(DomainError):
    """The agent's service refused for its rate limit and stayed refusing for `waited_s` seconds,
    the longest MAGE waits."""

    waited_s: float


ResultRules = Callable[[Path, JsonValue], Awaitable[str | None]]
"""Given the checkout as submitted and the result: None when it may be kept, else why not, for
the agent (`TurnRequest.result_rules`)."""


@dataclass(frozen=True)
class Usage:
    """What an agent used in one piece of work. A count the agent did not report is None, and a
    sum of counts is partial when any prompt gave no usage (`unreported_prompts`: a cancelled or
    rate-limited prompt, or an agent that reports none)."""

    prompts: int = 0
    tool_calls: int = 0
    tokens: int | None = None
    cached_tokens: int | None = None
    output_tokens: int | None = None
    unreported_prompts: int = 0
    """How many of `prompts` reported no usage at all (no tokens, no cached, no output)."""
    fresh_input_tokens: int | None = None


@dataclass(frozen=True)
class StructuredProblem:
    """One problem reported by exact checks, with raw and coordinate-normalized forms."""

    code: str
    location: str
    message: str
    normalized_location: str
    normalized_message: str


@dataclass(frozen=True)
class CheckReport:
    """Rendered text and structured problems produced by one exact-check evaluation."""

    text: str
    problems: tuple[StructuredProblem, ...] = ()


CheckoutText = Callable[[Path], Awaitable[str]]  # given a checkout, a text about it


@runtime_checkable
class StructuredExactChecks(Protocol):
    """Exact checks returning rendered text on call and `CheckReport` on `check_structured`."""

    async def __call__(self, checkout: Path) -> str: ...

    async def check_structured(self, checkout: Path) -> CheckReport: ...


ExactChecks = CheckoutText | StructuredExactChecks  # rendered text, optionally with problems


class EvidenceQuery(Protocol):
    """Code graph evidence for a checkout, optionally restricted to one uncapped `section`."""

    async def __call__(self, checkout: Path, /, *, section: str | None = None) -> str: ...


class OwedItemsQuery(Protocol):
    """Pre-TLC paginated owed items for a checkout, rendered as deterministic JSON."""

    async def __call__(
        self,
        checkout: Path,
        /,
        *,
        category: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
        example_offset: int = 0,
        example_limit: int | None = None,
    ) -> str: ...


class GraphContextQuery(Protocol):
    """Bounded code-graph neighborhood around `target`."""

    async def __call__(
        self,
        target: str,
        /,
        *,
        direction: Literal["in", "out", "both"] = "both",
        depth: int = 1,
        min_confidence: Literal["all", "EXTRACTED", "INFERRED", "AMBIGUOUS"] = "all",
        max_nodes: int = 80,
        max_edges: int = 200,
        include_source: bool = True,
        cursor: str | None = None,
    ) -> str: ...


class CallSliceQuery(Protocol):
    """Intra-part call slice rooted at `entry_symbol`."""

    async def __call__(
        self,
        entry_symbol: str,
        /,
        *,
        part: str | None = None,
        max_depth: int = 4,
        min_confidence: Literal["all", "EXTRACTED", "INFERRED", "AMBIGUOUS"] = "all",
        max_nodes: int = 80,
        max_edges: int = 200,
        include_exits: bool = True,
        include_source: bool = True,
        cursor: str | None = None,
    ) -> str: ...


@dataclass(frozen=True)
class CheckedVerdict:
    """What one run of the specification's checks said of one property under one cfg."""

    property: str
    config: str
    result: Literal["holds", "violated", "unchecked"]


SpecVerdicts = Callable[[Path], Awaitable[tuple[CheckedVerdict, ...]]]
"""Given a checkout, the checked verdicts of its specifications."""


@dataclass(frozen=True)
class Opened:
    """What code stated open of a checkout (`TurnRequest.open_obligations`): each obligation it
    stated, as one line (`stated`), and whether the turn's exact checks are clean with them
    stated (`ends`). Code states nothing, and `ends` is False, while a problem it may not state
    open is left (`mtk-dq6.49`)."""

    stated: tuple[str, ...]
    ends: bool
    blocking: tuple[str, ...] = ()
    """The problems, one line each, that code may not state open (empty when it stated them):
    what keeps the turn's files from being kept (`mtk-dq6.55`)."""


class OpenObligations(Protocol):
    """Given a checkout, what code stated open of it (`TurnRequest.open_obligations`). With
    `not_kept` (the `blocking` of the turn's own files, which were put back as they were before
    the turn), code also states, first, that the agent's files were not kept, and why."""

    async def __call__(self, checkout: Path, not_kept: tuple[str, ...] = ()) -> Opened: ...


@dataclass(frozen=True)
class TurnRequest:
    thread_id: str  # the conversation: "<run id>/<part path>"
    message_id: str  # the turn's fixed name
    message: str
    instructions: str  # the stage's
    review_rules: str
    """What the review of the piece judges it by: the stage's rubric."""
    result_type: type[Any]  # a pydantic model class
    checkout: Path  # the agent's own checkout of the model
    writable: tuple[str, ...]  # glob patterns inside the checkout it may write
    repository: Path
    kept: frozenset[str]
    graph_file: Path
    notes_dir: Path
    notes_file: str  # the one notes file this agent may write, relative to notes_dir
    notes_read: tuple[str, ...]  # the notes files loaded into its instructions
    run_dir: Path  # saved conversations and set-aside files
    stage: str = ""  # the stage the piece of work belongs to; empty: none is named
    result_rules: ResultRules | None = None
    """What the result must meet to be kept: a runner gives each result to it, and sends a refused
    result back to the agent with the reason. None: every result may be kept."""
    quick_checks: CheckoutText | None = None
    """The checks the agent is answered with when it asks for them during the piece of work, over
    the checkout as it is then (S1, item 5: the exact checks with the modules read and TLC not
    run). None: it is answered with the exact checks."""
    open_obligations: OpenObligations | None = None
    """For a turn that writes a specification: code states open, in the turn's own files, what
    the checkout still owes once its files are valid, so that the turn ends with them as findings
    (`mtk-dq6.49`). A runner that cannot end the turn clean asks it of the turn's files, then of
    the files as they were before the turn, and ends the turn with whichever it ends. None: the
    turn owes every problem."""
    openable: frozenset[str] = frozenset()
    """The problem codes the turn's stage may leave open (`mtk-dq6.55`): what a valid turn may
    still owe. A runner reads which codes its checks' text names (the code that starts each of
    its blocks): a text that names only these is a valid turn's, and its obligations get a repair
    of their own once the turn first becomes valid. Empty: every problem is the turn's validity."""
    puts_back: bool = False
    """Whether a piece of work that code cannot end with what it owes stated open is put back as
    it was before it, with the agent's files stated not kept, and stated open again
    (`open_obligations`). A specification is (`mtk-dq6.49`); any other piece is left as it is,
    and is stuck."""
    skills: tuple[str, ...] = ()  # the packaged skills it is told of, by folder name; none: none
    code_files: tuple[str, ...] = ()
    """The code files the turn's part realizes, relative to the repository, as the turn's message
    lists them: what the piece's packet shows in full (ruling R41); none: none."""
    read_files: tuple[str, ...] = ()
    """The other files of the repository the turn's texts tell it to read (its documents and test
    files), relative to it, in order: what the piece's packet shows in full beside
    `code_files` (D2); none: none."""
    evidence_caps: tuple[tuple[str, int], ...] = ()
    """Truncation cap hit counts recorded while rendering the turn's evidence."""
    work_limit_kind: Literal["standard", "specification"] = "standard"
    """Which runner deadline applies: `'specification'` selects `spec_work_limit_s`,
    `'standard'` selects `work_limit_s`."""
    other_kept_files: tuple[str, ...] = ()
    """Sorted non-CodeGraph fallback repository paths (`frozen.kept` minus `frozen.code`,
    `read_files`, and non-text binary/image assets)."""
    other_kept_total: int = 0
    """Total count of eligible fallback repository paths before any truncation."""


@dataclass(frozen=True)
class TurnResult:
    """How a piece of work ended. `unsatisfied`: its result was still refused when it ended, and
    `result` is the agent's last result, gated by MAGE as a satisfied one is. `objections` are
    the reasons each of its results was refused, in order, for every ending: empty for a piece
    whose first result was kept."""

    ending: TurnEnding
    result: JsonValue | None
    feedback: str | None
    usage: Usage  # what the agent used; a count it did not report is None
    objections: tuple[str, ...] = ()


class AgentRunner(Protocol):
    """`graph_evidence`, when given, is offered as a read-only tool to the agent and to the
    review: what the code graph says about the piece's part, for its checkout.

    The review of a piece is handed the agent's own files as they are then (each file of the
    checkout, of any kind, that `request.writable` lets it write, and its notes file), and, when
    `review_facts` is given, its text for the piece's checkout: what code chose for the review to
    read. A piece run with `review_facts` ends as one without it does."""

    async def ready(self) -> None:
        """Returns when the agent can be used; raises `AgentUnavailable` when it cannot."""
        ...

    async def enter(self, request: TurnRequest) -> bool:
        """Readies the checkout of the piece of work `request` names, before anything of its
        request is computed (only its message id, its checkout and its run's folder are read),
        and says whether the piece has ended. True: its result is kept, and `run_turn` returns
        it with no session; its checkout is left as the piece ended it. False: any other piece,
        and one cut off before it ended is first put back to its checkout as it was before its
        first run. The runner's one put-back: `run_turn` puts nothing back."""
        ...

    async def run_turn(
        self,
        request: TurnRequest,
        *,
        exact_checks: ExactChecks,
        graph_evidence: CheckoutText | EvidenceQuery | None = None,
        review_facts: CheckoutText | None = None,
        spec_verdicts: SpecVerdicts | None = None,
        owed_items: OwedItemsQuery | None = None,
        graph_context: GraphContextQuery | None = None,
        call_slice: CallSliceQuery | None = None,
    ) -> TurnResult: ...
