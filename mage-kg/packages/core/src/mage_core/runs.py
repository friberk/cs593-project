"""Runs: the record of one job over a repository, its declared steps and their pure transitions.

No IO. A `Run` is immutable; every transition returns a new `Run`. A transition on a terminal run
returns it unchanged, so recording a late or replayed transition can never reopen a finished run.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType
from typing import Literal, Protocol

from mage_core.errors import DomainError

type RunId = str
RunKind = Literal["derive"]
RunTrigger = Literal["added", "manual"]
DeriveScope = Literal["full", "drifted"]

WORKFLOW_REVISION = 25
"""The revision of the jobs' workflows: bumped whenever `DECLARED_STEPS` or what the job runner's
workflows do changes (6: flow jobs; 7: a derivation's connecting turn is verified before its
merge, with tasks of its own; 8: the agents' tool of the code graph's evidence is
`graph_evidence`, and a conversation saved at revision 7 may hold a call of the tool's old
name; 9: a derivation has a behavior pass; 10: a derivation has a verification pass and a
requirements pass; 11: a derivation has a views pass, and the final checks render the views;
12: every turn of a derivation is gated, as the task `<turn>`, then `<turn>/verify.<n>`, then
`<turn>/merge`; 13: a derivation asks its agent whether it is ready, as the task `ready` before
`freeze`, and a turn's result is held to the flow's rules before the port returns it; 14:
every piece of work runs in a coding agent's session, and the port's request and result lost
the old runners' grader and count of model calls; 15: a piece of work's task records its
result with why the rules refused it, and a refused round is sent back with no `verify` task of
its own; 16: the agent port and Wave 2 `mage-work` tools add `owed_items`, `graph_context`,
`call_slice`, and `evidence(section=...)`; 17: a part's rounds with its pieces stop once a turn
ends as an earlier turn of the loop ended, and a pass's final checks once they find what an
earlier round found, not only the round before; 18: canonical packaged skills,
`TurnRequest.skill_files` and inline skill pasting removed, guaranteed writer and reviewer
derivation floor, opt-in `acp_additional_dirs`; 19: `SessionObserver` wired into writer and
reviewer sessions for sanitized `acp_tool_calls`, `native_tool_calls`, and `context_snapshots`,
and `queue_wait_ms` persisted on piece records; 20: deletes `second_look`, `outlines`,
`Refining`/`Refinement`, `"second-look"`, and compat re-exports, flips default `review` to
`"behavior-specification"`, and hardens MCP fatal source-drift handling; 21: lands Spec 3 Wave A
§3.2-3.4 with compact TLC error summaries and run-scoped raw TLC log sink, coordinate-normalized
bounded multiset loop detection (`NORMALIZED_REPEAT_LIMIT = 3`) across R42 checks, and
per-stage writer effort routing via `MAGE_STAGE_EFFORT`; 22: first-party derivation skills
overhaul, clean `skills/` layout with retired-path upgrade pruning and authoritative floor line,
Jinja2 stage prompt templates, render-time `Turn.pointers`, and updated `specification`
prompts; 23: completes Wave B per-step `--until` resume, superset `derive_waiting`, verified
checkpoints with publication-time `memory/` snapshots, early `views`, and HTTP/MCP/dev-runner
integration; 24: switches `ModelStore` to `SqliteModelStore` (`current`, `published_for_run`,
drops `latest`, `remove`, and `bookkeeping`); 25: part-scoped incremental derivation
(`scope="drifted"` baseline selection, durable cone computation, verdicts-only checkpoints))."""

DECLARED_STEPS: Mapping[RunKind, tuple[str, ...]] = MappingProxyType(
    {
        "derive": (
            "system",
            "structure",
            "behavior",
            "verification",
            "requirements",
            "specification",
            "verdicts",
            "views",
        ),
    }
)


@dataclass(frozen=True)
class DeriveRequest:
    """Options controlling which passes a derivation runs and whether it resumes or reuses cache."""

    until: str = "views"
    include_views: bool = True
    no_resume: bool = False
    no_cache: bool = False
    scope: DeriveScope = "full"
    parts: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        steps = DECLARED_STEPS["derive"]
        if self.until not in steps:
            raise ValueError(
                f"unknown derive step {self.until!r}; expected one of {', '.join(steps)}"
            )
        if self.scope not in ("full", "drifted"):
            raise ValueError(f"unknown derive scope {self.scope!r}; expected 'full' or 'drifted'")


def planned_steps_for(kind: RunKind, request: DeriveRequest | None = None) -> tuple[str, ...]:
    """The declared step names in execution order for `kind` under `request`."""
    declared = DECLARED_STEPS[kind]
    if request is None:
        return declared
    if request.until == "views":
        return declared if request.include_views else declared[:-1]
    semantic = declared[: declared.index(request.until) + 1]
    return (*semantic, f"views@{request.until}") if request.include_views else semantic


def coalesce_derive_requests(first: DeriveRequest, second: DeriveRequest) -> DeriveRequest:
    """Return the superset `DeriveRequest` covering both `first` and `second`."""
    order = DECLARED_STEPS["derive"]
    until = first.until if order.index(first.until) >= order.index(second.until) else second.until
    if first.scope == "drifted" and second.scope == "drifted":
        scope: DeriveScope = "drifted"
        parts = tuple(sorted(set(first.parts) | set(second.parts)))
    else:
        scope = "full"
        parts = ()
    return DeriveRequest(
        until=until,
        include_views=first.include_views or second.include_views,
        no_resume=first.no_resume or second.no_resume,
        no_cache=first.no_cache or second.no_cache,
        scope=scope,
        parts=parts,
    )


class RunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"


class StepStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"
    SKIPPED = "skipped"


_ACTIVE = frozenset({RunStatus.QUEUED, RunStatus.RUNNING})


@dataclass(frozen=True)
class RunError:
    """Why a run or a step did not succeed: a problem `type` slug and a plain-sentence `detail`."""

    type: str
    detail: str


@dataclass(frozen=True)
class RunStep:
    """One declared step. `done` never goes down within one execution of the step."""

    name: str
    status: StepStatus
    done: int | None
    total: int | None
    started_at: datetime | None
    finished_at: datetime | None
    error: RunError | None
    inherited: bool = False
    seed_version: str | None = None


@dataclass(frozen=True)
class Run:
    id: RunId
    repository_id: str
    kind: RunKind
    status: RunStatus
    steps: tuple[RunStep, ...]
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    error: RunError | None
    trigger: RunTrigger
    request: DeriveRequest = DeriveRequest()

    @classmethod
    def new(
        cls,
        id: RunId,
        repository_id: str,
        kind: RunKind,
        at: datetime,
        *,
        trigger: RunTrigger,
        request: DeriveRequest | None = None,
    ) -> Run:
        """A queued run whose planned steps are all pending."""
        effective = DeriveRequest() if request is None else request
        steps = tuple(
            RunStep(name, StepStatus.PENDING, None, None, None, None, None)
            for name in planned_steps_for(kind, effective)
        )
        return cls(
            id,
            repository_id,
            kind,
            RunStatus.QUEUED,
            steps,
            at,
            None,
            None,
            None,
            trigger,
            request=effective,
        )

    @property
    def planned_steps(self) -> tuple[str, ...]:
        """The step names planned for this run, in execution order."""
        return tuple(step.name for step in self.steps)

    @property
    def is_active(self) -> bool:
        return self.status in _ACTIVE

    @property
    def is_terminal(self) -> bool:
        return not self.is_active

    def step(self, name: str) -> RunStep:
        """The declared step called `name`; raises `ValueError` for a step the kind does not
        declare."""
        for step in self.steps:
            if step.name == name:
                return step
        raise ValueError(f"run {self.id} of kind {self.kind!r} declares no step {name!r}")

    def start(self, at: datetime) -> Run:
        if self.status is not RunStatus.QUEUED:
            return self
        return replace(self, status=RunStatus.RUNNING, started_at=at)

    def start_step(self, name: str, at: datetime) -> Run:
        """Starts a fresh execution of the step, so its progress may count again from zero.

        This also reopens a step that already succeeded: after a crash the runner may execute again
        a step whose work was recorded before the runner saw it complete.
        """
        return self._change_step(
            name,
            lambda step: replace(
                step,
                status=StepStatus.RUNNING,
                done=None,
                total=None,
                started_at=at,
                finished_at=None,
                error=None,
                inherited=False,
                seed_version=None,
            ),
        )

    def inherit_step(self, name: str, at: datetime, *, seed_version: str) -> Run:
        """Marks a pending planned step as succeeded by inheriting `seed_version`."""
        if not seed_version.strip():
            raise ValueError("seed_version must not be empty")

        def inherit(step: RunStep) -> RunStep:
            if step.status is not StepStatus.PENDING:
                return step
            return replace(
                step,
                status=StepStatus.SUCCEEDED,
                started_at=at,
                finished_at=at,
                error=None,
                inherited=True,
                seed_version=seed_version,
            )

        return self._change_step(name, inherit)

    def report(self, name: str, done: int, total: int | None) -> Run:
        """Records progress of a running step, capped at `total`. A report that would move `done`
        backwards, or that reaches a step that is not running, changes nothing."""

        def progress(step: RunStep) -> RunStep:
            capped = done if total is None else min(done, total)
            if step.status is not StepStatus.RUNNING:
                return step
            if step.done is not None and capped < step.done:
                return step
            return replace(step, done=capped, total=total)

        return self._change_step(name, progress)

    def finish_step(self, name: str, at: datetime, *, error: RunError | None = None) -> Run:
        """Ends the running step: succeeded, or failed with `error`. The run stays running until
        `succeed` or `fail`. A step that is not running is left as it is."""

        def finish(step: RunStep) -> RunStep:
            if step.status is not StepStatus.RUNNING:
                return step
            status = StepStatus.SUCCEEDED if error is None else StepStatus.FAILED
            return replace(step, status=status, finished_at=at, error=error)

        return self._change_step(name, finish)

    def succeed(self, at: datetime) -> Run:
        """Raises `ValueError` unless the run started and every planned step succeeded."""
        if self.is_terminal:
            return self
        if self.status is RunStatus.QUEUED:
            raise ValueError(f"run {self.id} has not started, so it cannot succeed")
        if not self.steps:
            raise ValueError(f"run {self.id} cannot succeed: no planned steps")
        unfinished = [step.name for step in self.steps if step.status is not StepStatus.SUCCEEDED]
        if unfinished:
            raise ValueError(f"run {self.id} cannot succeed: {', '.join(unfinished)} not succeeded")
        return replace(self, status=RunStatus.SUCCEEDED, finished_at=at)

    def fail(self, at: datetime, error: RunError) -> Run:
        return self._end(RunStatus.FAILED, StepStatus.FAILED, at, error)

    def cancel(self, at: datetime) -> Run:
        return self._end(RunStatus.CANCELLED, StepStatus.CANCELLED, at, None)

    def interrupt(self, at: datetime, error: RunError) -> Run:
        return self._end(RunStatus.INTERRUPTED, StepStatus.INTERRUPTED, at, error)

    def _end(
        self, status: RunStatus, running_step: StepStatus, at: datetime, error: RunError | None
    ) -> Run:
        """Ends the run: the running step takes `running_step`, pending steps are skipped."""
        if self.is_terminal:
            return self

        def end(step: RunStep) -> RunStep:
            if step.status is StepStatus.RUNNING:
                return replace(step, status=running_step, finished_at=at, error=error)
            if step.status is StepStatus.PENDING:
                return replace(step, status=StepStatus.SKIPPED)
            return step

        steps = tuple(end(step) for step in self.steps)
        return replace(self, status=status, steps=steps, finished_at=at, error=error)

    def _change_step(self, name: str, change: Callable[[RunStep], RunStep]) -> Run:
        if self.is_terminal:
            return self
        current = self.step(name)
        if self.status is RunStatus.QUEUED:
            raise ValueError(f"run {self.id} has not started, so step {name!r} cannot change")
        changed = change(current)
        if changed == current:
            return self
        steps = tuple(changed if step.name == name else step for step in self.steps)
        return replace(self, steps=steps)


@dataclass(eq=False)
class RunNotFound(DomainError):
    run_id: RunId


@dataclass(eq=False)
class RunAlreadyActive(DomainError):
    """`run_id` is the run that is already active for `repository_id`."""

    repository_id: str
    run_id: RunId


@dataclass(eq=False)
class RunAlreadyExists(DomainError):
    """A run with this id was already added, and has finished."""

    run_id: RunId


@dataclass(eq=False)
class RunNotCancellable(DomainError):
    run_id: RunId
    status: RunStatus


@dataclass(eq=False)
class RunCancelled(DomainError):
    """Raised inside a step once MAGE's record of the run says it was cancelled."""

    run_id: RunId


@dataclass(eq=False)
class RunFailure(DomainError):
    """Raised by a step body to fail the run with a typed `error`."""

    error: RunError


class RunStore(Protocol):
    async def add(self, run: Run) -> None:
        """Raises `RunAlreadyActive`, naming the active run, when `run` is active and its repository
        already has an active run (`run` itself, if it was added before). Otherwise raises
        `RunAlreadyExists` when a run with its id was added before."""
        ...

    async def get(self, run_id: RunId) -> Run | None: ...

    async def list_all(self, *, repository_id: str | None = None, limit: int = 50) -> list[Run]:
        """Runs newest first (by `created_at`), of one repository when `repository_id` is given."""
        ...

    async def active(self) -> list[Run]:
        """Every queued or running run."""
        ...

    async def latest_succeeded(self, repository_id: str) -> Run | None:
        """The repository's newest run (by `created_at`) that succeeded, or `None`."""
        ...

    async def save(self, run: Run) -> None:
        """Replaces the stored run, steps included. Raises `RunNotFound` for a run never added."""
        ...
