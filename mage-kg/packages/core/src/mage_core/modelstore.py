"""The model store port: a repository's model versions, a derivation run's draft, and a checkout per
agent turn. No IO.

A run works on a draft of its own, initialized cleanly from `seed` (or cloned from a published
`seed_version` via `begin_run_from`), so every run starts isolated while the history stays in
one line. Each agent turn
gets a checkout cut from the draft as it stands when the turn opens: it never sees a sibling turn
that is still open. Closing the turn puts its changes into the draft. Publishing makes the draft
the current version; earlier versions stay.

Every call is safe to make again after the engine was killed inside it, because a restarted run
enters its unfinished turns a second time:
- a turn's checkout has a name fixed by the turn, and opening it again gives the same checkout
  with the agent's edits;
- closing it again merges nothing more;
- publishing the same pass of the same run again gives the same version.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Final, NewType, Protocol

from mage_core.errors import DomainError
from mage_core.json import JsonValue
from mage_core.repositories import RepositoryId
from mage_core.runs import DECLARED_STEPS, RunId, RunKind
from mage_core.specs import SpecFile
from mage_core.sysml import SysmlDocument

ModelVersionId = NewType("ModelVersionId", str)  # the commit's hash

INCREMENTAL_MIN_WORKFLOW_REVISION: Final = 25
VIEWS_PROJECTION_PREFIX: Final = "views@"
DEFAULT_SEED_EXCLUDE: Final[tuple[str, ...]] = (
    "**/Views.sysml",
    "**/StandardViewDefinitions.sysml",
    "**/SysML.sysml",
    "**/OpenSysMLRenderings.sysml",
)


def views_projection_pass(stage: str) -> str:
    """Return the interim views projection pass name for `stage`."""
    if not stage or "@" in stage or stage == "views":
        raise ValueError(f"Invalid semantic stage for views projection: {stage!r}")
    return f"{VIEWS_PROJECTION_PREFIX}{stage}"


def is_views_projection(pass_name: str) -> bool:
    """Return whether `pass_name` is a views projection (`views` or `views@<stage>`)."""
    return pass_name == "views" or pass_name.startswith(VIEWS_PROJECTION_PREFIX)


def is_seed_excluded(path: str, exclude: Collection[str]) -> bool:
    """Whether `path` (POSIX relative path) should be excluded when seeding a draft."""
    posix = PurePosixPath(path)
    return any(path == pattern or posix.full_match(pattern) for pattern in exclude)


@dataclass(frozen=True)
class CheckpointMetadata:
    """Structured provenance stored with a published model version for verified resume."""

    last_semantic_stage: str
    completed_stages: tuple[str, ...]
    code_version: str
    digests_sha256: str
    graph_sha256: str
    workflow_revision: int
    effective_policies: Mapping[str, JsonValue]


@dataclass(frozen=True)
class ModelVersion:
    id: ModelVersionId
    repository_id: RepositoryId
    run_id: RunId
    pass_name: str
    code_version: str
    published_at: datetime
    checkpoint: CheckpointMetadata | None = None


@dataclass(frozen=True)
class PublishedModel:
    version: ModelVersion
    documents: tuple[SysmlDocument, ...]
    texts: tuple[SpecFile, ...] = ()
    """The version's spec files (`SPEC_SUFFIXES`), by path."""


def select_drifted_baseline(
    versions: Sequence[ModelVersion],
    *,
    declared_steps: Sequence[str] | Mapping[RunKind, tuple[str, ...]] = DECLARED_STEPS["derive"],
    min_revision: int = INCREMENTAL_MIN_WORKFLOW_REVISION,
) -> ModelVersion | None:
    """Select the newest full semantic published version eligible to seed a `drifted` run.

    `versions` must be ordered newest first (from `list_versions(..., include_projections=False)`).
    Matches solely on non-projection `pass_name`, full semantic `completed_stages`, and
    `workflow_revision >= min_revision`, intentionally ignoring code/graph digest mismatches.
    """
    steps = declared_steps["derive"] if isinstance(declared_steps, Mapping) else declared_steps
    expected_semantic = tuple(step for step in steps if not is_views_projection(step))
    if not expected_semantic:
        return None
    for version in versions:
        if is_views_projection(version.pass_name):
            continue
        if version.pass_name == "reconcile":
            return None
        cp = version.checkpoint
        if cp is None:
            continue
        if cp.workflow_revision < min_revision:
            continue
        if tuple(cp.completed_stages) != expected_semantic:
            continue
        if cp.last_semantic_stage != expected_semantic[-1]:
            continue
        return version
    return None


@dataclass(frozen=True)
class TurnCheckout:
    folder: Path
    turn: str


@dataclass(eq=False)
class TurnConflict(DomainError):
    """The turn changed `paths` that the run's draft also changed since the turn was cut.

    Every file has one owner, so this is a fault of the run, never something to merge: nothing of
    the turn is merged, and the draft and the turn's checkout are left as they were.
    """

    turn: str
    paths: tuple[str, ...]


class ModelStore(Protocol):
    async def begin_run(
        self, repository_id: RepositoryId, run_id: RunId, *, seed: Sequence[SysmlDocument]
    ) -> None:
        """Start the run's draft cleanly from `seed`. A run that has begun is left as it is."""
        ...

    async def begin_run_from(
        self,
        repository_id: RepositoryId,
        run_id: RunId,
        seed_version: ModelVersionId,
        exclude: Collection[str] = DEFAULT_SEED_EXCLUDE,
    ) -> None:
        """Start the run's draft from published semantic `seed_version`, excluding any path
        matching `exclude`. Refuses unknown versions and views projections (`views` or
        `views@<stage>`) with `ValueError`. A run that has begun is left as it is."""
        ...

    async def open_turn(
        self, repository_id: RepositoryId, run_id: RunId, turn: str
    ) -> TurnCheckout:
        """The turn's checkout, cut from the draft now; the same checkout, with its edits, when the
        turn was opened before."""
        ...

    async def close_turn(self, repository_id: RepositoryId, run_id: RunId, turn: str) -> bool:
        """Put what the turn changed into the draft and remove its checkout. True when this call
        merged something; False when the turn changed nothing or was merged before.

        Raises `TurnConflict` when the turn changed a file that the draft changed since the turn
        was cut."""
        ...

    async def documents(
        self, repository_id: RepositoryId, run_id: RunId
    ) -> tuple[SysmlDocument, ...]:
        """The draft's `.sysml` documents, by path."""
        ...

    async def write(
        self,
        repository_id: RepositoryId,
        run_id: RunId,
        documents: Sequence[SysmlDocument],
        *,
        message: str,
    ) -> None:
        """Add or replace `documents` in the draft."""
        ...

    async def publish(
        self,
        repository_id: RepositoryId,
        run_id: RunId,
        pass_name: str,
        *,
        code_version: str,
        checkpoint: CheckpointMetadata | None = None,
        realizations: Mapping[str, JsonValue] | None = None,
    ) -> ModelVersion:
        """Make the draft the current version. The same `(run_id, pass_name)` gives the version
        it gave before."""
        ...

    async def current(self, repository_id: RepositoryId) -> PublishedModel | None:
        """The current published model on disk (`<repo>/.mage/model/`), or `None`."""
        ...

    async def published(
        self, repository_id: RepositoryId, version_id: ModelVersionId
    ) -> PublishedModel | None:
        """Retrieve the published model at `version_id`, or `None` if unknown."""
        ...

    async def published_for_run(
        self, repository_id: RepositoryId, run_id: RunId
    ) -> PublishedModel | None:
        """The newest model published by `run_id`, or `None` before `run_id` has published."""
        ...

    async def list_versions(
        self, repository_id: RepositoryId, *, include_projections: bool = True
    ) -> tuple[ModelVersion, ...]:
        """Published versions for `repository_id`, newest first. When `include_projections` is
        False, omits views projections (`views` and `views@<stage>`)."""
        ...

    async def texts(
        self, repository_id: RepositoryId, run_id: RunId, *, suffixes: tuple[str, ...]
    ) -> tuple[SpecFile, ...]:
        """The draft's files whose names end in one of `suffixes`, by path: the spec files
        `documents` leaves out. No suffix gives `()`."""
        ...
