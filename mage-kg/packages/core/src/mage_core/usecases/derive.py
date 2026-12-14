"""Deriving models: start a derivation, let a later request wait for it, serve the published model.
No IO beyond the ports.

**The request that waits.** One derivation runs per repository at a time. A request made while one
runs is coalesced onto `AppPorts.derive_waiting` (one superset `DeriveRequest` per repository:
furthest `until` pass order plus OR across `include_views`, `no_resume`, `no_cache`) and answers
the active run; when that run has ended, `derive_finished` starts the coalesced request. The
waiting map lives in memory only: an engine started again has none, and a request that waited when
the engine stopped is forgotten (the user asks again).

**Who calls `derive_finished`.** It needs the ending to be recorded and to run outside any job, so
a job cannot call it for itself: its own flow cannot start a job from inside a durable step, the
run is still recorded as running there, and a cancelled flow is cut off before it could. The
engine runs `follow_derive_endings` for its whole life: every ending goes through the recorder
(`succeeded`, `failed`, `cancelled`, `interrupted`, whoever records it, start-up reconciliation
included) and so is announced as a `run.finished` event, which the follower hears. `cancel_run`
also calls it for a cancelled derivation, so a cancel does not depend on the follower being up.
`derive_finished` is safe to call any number of times for one ending.
"""

import logging
from dataclasses import dataclass
from typing import Literal

from mage_core.errors import DomainError
from mage_core.events import EventType, RunEvent
from mage_core.modelstore import ModelVersion, select_drifted_baseline
from mage_core.repositories import RepositoryId, RepositoryNotFound, RepositoryNotIndexed
from mage_core.runs import (
    DeriveRequest,
    Run,
    RunAlreadyActive,
    RunError,
    coalesce_derive_requests,
)
from mage_core.specs import SpecFile
from mage_core.sysml import ModelElement, ModelFacts, SysmlDocument, SysmlInvalid
from mage_core.usecases.ports import AppPorts

logger = logging.getLogger(__name__)

type DeriveInvalidReason = Literal[
    "parts-with-full",
    "partial-with-drifted",
    "no-resume-with-drifted",
    "unknown-parts",
]


@dataclass(eq=False)
class DeriveRequestInvalid(DomainError):
    """The requested `DeriveRequest` options are contradictory or name unknown parts."""

    reason: DeriveInvalidReason
    detail: str


@dataclass(eq=False)
class DeriveBaselineUnavailable(DomainError):
    """`scope="drifted"` requested, but no eligible full semantic baseline (>= wf25) exists."""

    repository_id: RepositoryId


@dataclass(eq=False)
class DeriveNoDrift(DomainError):
    """`scope="drifted"` requested, but `drifted_parts | parts` is empty and no full run needed."""

    repository_id: RepositoryId


async def _validate_derive_request(
    ports: AppPorts,
    repository_id: RepositoryId,
    request: DeriveRequest,
) -> None:
    if request.scope == "full":
        if request.parts:
            raise DeriveRequestInvalid(
                reason="parts-with-full",
                detail="parts may only be specified when scope is 'drifted'.",
            )
        return

    if request.until != "views" or not request.include_views:
        raise DeriveRequestInvalid(
            reason="partial-with-drifted",
            detail="scope='drifted' requires until='views' and include_views=True.",
        )
    if request.no_resume:
        raise DeriveRequestInvalid(
            reason="no-resume-with-drifted",
            detail="scope='drifted' cannot be combined with no_resume=True.",
        )

    if await ports.repositories.get(repository_id) is None:
        raise RepositoryNotFound(repository_id)
    if await ports.indexes.get(repository_id) is None:
        raise RepositoryNotIndexed(repository_id)

    versions = await ports.models.list_versions(repository_id, include_projections=False)
    baseline = select_drifted_baseline(versions)
    if baseline is None:
        raise DeriveBaselineUnavailable(repository_id)

    if request.parts:
        published = await ports.models.published(repository_id, baseline.id)
        if published is None:
            raise DeriveBaselineUnavailable(repository_id)
        try:
            facts = await ports.sysml.facts(published.documents)
        except SysmlInvalid as exc:
            raise DeriveBaselineUnavailable(repository_id) from exc
        known_parts = _known_parts(facts)
        unknown = sorted(set(request.parts) - known_parts)
        if unknown:
            raise DeriveRequestInvalid(
                reason="unknown-parts",
                detail=f"Unknown part(s) for repository {repository_id}: {', '.join(unknown)}.",
            )

    drift = await ports.drift_check.check_drift(repository_id, baseline)
    impacted = set(drift.drifted_parts) | set(request.parts)
    if not impacted and not drift.requires_full:
        raise DeriveNoDrift(repository_id)


def _known_parts(facts: ModelFacts) -> set[str]:
    """System and subsystem `part def` qualified names, excluding `<System>Context` actors."""
    packages = frozenset(e.qualified_name for e in facts.elements if e.kind == "package")
    systems = frozenset(
        e.qualified_name.split("::", 1)[0] for e in facts.elements if "/" not in e.document
    )
    context_roots = packages | systems
    return {
        element.qualified_name
        for element in facts.elements
        if element.kind == "part def" and not _in_context(element, context_roots)
    }


def _in_context(element: ModelElement, context_roots: frozenset[str]) -> bool:
    top = element.qualified_name.split("::", 1)[0]
    return top.endswith("Context") and top.removesuffix("Context") in context_roots


async def start_derive(
    ports: AppPorts,
    repository_id: RepositoryId,
    request: DeriveRequest | None = None,
) -> Run:
    """Starts "Derive models" with `request` (defaulting to full 8-pass derivation) and returns
    its run: the new run, or, while a run is active, that active run while coalescing `request`
    onto `derive_waiting`.

    Raises `RepositoryNotFound`, `RepositoryNotIndexed`, `DeriveRequestInvalid`,
    `DeriveBaselineUnavailable`, or `DeriveNoDrift`.
    """
    effective = DeriveRequest() if request is None else request
    await _validate_derive_request(ports, repository_id, effective)
    while True:
        try:
            return await _queue(ports, repository_id, effective)
        except RunAlreadyActive as active:
            existing = ports.derive_waiting.get(repository_id)
            ports.derive_waiting[repository_id] = (
                effective if existing is None else coalesce_derive_requests(existing, effective)
            )
            current = await ports.runs.get(active.run_id)
            if current is not None and current.is_active:
                return current
            # It ended while this request was being kept, perhaps after its ending was heard.
            started = await derive_finished(ports, repository_id)
            if started is not None:
                return started
            current = await _active_run(ports, repository_id)
            if current is not None:
                return current  # another ending took the request, and started its run


@dataclass(frozen=True)
class DeriveStart:
    """`run` is the run a request for a derivation got: `started` when this request started it,
    else the run that was active, which this request did not wait for."""

    run: Run
    started: bool


async def start_derive_without_waiting(
    ports: AppPorts,
    repository_id: RepositoryId,
    request: DeriveRequest | None = None,
) -> DeriveStart:
    """Starts "Derive models", or names the run that is active: it never keeps a request waiting
    (`derive_waiting` is untouched), so two calls at once start one run and name it to the other.

    Raises `RepositoryNotFound`, or `RepositoryNotIndexed` for a repository with no index.
    """
    effective = DeriveRequest() if request is None else request
    await _validate_derive_request(ports, repository_id, effective)
    while True:
        try:
            return DeriveStart(await _queue(ports, repository_id, effective), started=True)
        except RunAlreadyActive as active:
            current = await ports.runs.get(active.run_id)
            if current is not None and current.is_active:
                return DeriveStart(current, started=False)
            # It ended between the refusal and the look: the repository is free again.


async def derive_finished(ports: AppPorts, repository_id: RepositoryId) -> Run | None:
    """Call it after a derivation of the repository has ended and been recorded, outside any job.
    Starts the run for the request that waited, and returns it; `None` when none waited, when a
    run is active still (the request waits on), or when it cannot start (the repository is gone,
    has no index, or has no drift: the request is dropped).

    Safe to call again for the same ending: it starts at most one run for a request. It never
    raises (a failure is logged): it is called from the end of other work.
    """
    waiting = ports.derive_waiting.pop(repository_id, None)
    if waiting is None:
        return None
    try:
        await _validate_derive_request(ports, repository_id, waiting)
        return await _queue(ports, repository_id, waiting)
    except RunAlreadyActive:
        existing = ports.derive_waiting.get(repository_id)
        ports.derive_waiting[repository_id] = (
            waiting if existing is None else coalesce_derive_requests(existing, waiting)
        )
        return None
    except (
        RepositoryNotFound,
        RepositoryNotIndexed,
        DeriveNoDrift,
        DeriveBaselineUnavailable,
        DeriveRequestInvalid,
    ):
        logger.info("the waiting derivation of %s was dropped: it cannot start", repository_id)
        return None
    except Exception:
        logger.exception("the waiting derivation of %s could not be started", repository_id)
        return None


async def follow_derive_endings(ports: AppPorts) -> None:
    """Runs until cancelled: calls `derive_finished` for the repository of every derivation that
    ends, however it ends. This is the one place the engine calls it from (besides `cancel_run`).

    A feed that drops events for a follower that fell behind (`lagged`), or an ending the follower
    could not read (logged), is followed by a new subscription and a look at the requests that
    wait: those with no run active are started, so an ending missed that way costs nothing. The
    same look is made when the follower starts.
    """
    while True:
        subscription = ports.feed.subscribe()
        try:
            for repository_id in sorted(ports.derive_waiting):
                await derive_finished(ports, repository_id)
            async for event in subscription:
                try:
                    await _heard(ports, event)
                except Exception:
                    logger.exception("the follower of derivations could not read the end of a run")
                    break  # subscribe and look again, so that no request is lost with it
                if subscription.lagged:
                    break
            else:
                return  # the subscription was closed
        finally:
            subscription.close()


async def _heard(ports: AppPorts, event: RunEvent) -> None:
    if event.type is not EventType.RUN_FINISHED or event.run_id is None:
        return
    run = await ports.runs.get(event.run_id)
    if run is not None and run.kind == "derive":
        await derive_finished(ports, run.repository_id)


async def _queue(
    ports: AppPorts, repository_id: RepositoryId, request: DeriveRequest | None = None
) -> Run:
    """Queues a manual `derive` run and submits its job. Raises `RepositoryNotFound`,
    `RepositoryNotIndexed` and `RunAlreadyActive` (naming the active run).

    When the submit fails, the run is recorded failed
    (`internal-error`) and the error re-raised.
    """
    effective = DeriveRequest() if request is None else request
    if await ports.repositories.get(repository_id) is None:
        raise RepositoryNotFound(repository_id)
    if await ports.indexes.get(repository_id) is None:
        raise RepositoryNotIndexed(repository_id)
    run = Run.new(
        ports.ids.new("run"),
        repository_id,
        "derive",
        ports.clock.now(),
        trigger="manual",
        request=effective,
    )
    await ports.recorder.queued(run)
    try:
        await ports.jobs.submit(
            run.id,
            "derive",
            partition_key=repository_id,
            argument={
                "repository_id": repository_id,
                "request": {
                    "until": effective.until,
                    "include_views": effective.include_views,
                    "no_resume": effective.no_resume,
                    "no_cache": effective.no_cache,
                    "scope": effective.scope,
                    "parts": list(effective.parts),
                },
            },
        )
    except Exception as error:
        # No job will ever run it: left queued, it would hold the repository's one active slot.
        await ports.recorder.failed(run.id, RunError("internal-error", type(error).__name__))
        raise
    return run


async def _active_run(ports: AppPorts, repository_id: RepositoryId) -> Run | None:
    return next(
        (run for run in await ports.runs.active() if run.repository_id == repository_id), None
    )


@dataclass(frozen=True)
class ModelView:
    """The latest published model of a repository, and how it stands against the code.

    `stale`: the repository's current index is not the one the model was derived from (its version
    label differs, or the repository has no index). `unassigned`: the glob patterns of the model's
    `@Mage::Unassigned` entries, the code its authors left in no main part, in the model's order.
    """

    version: ModelVersion
    stale: bool
    unassigned: tuple[str, ...]
    documents: tuple[SysmlDocument, ...]
    texts: tuple[SpecFile, ...] = ()
    """The version's other files (`SPEC_SUFFIXES`: the specifications, their configurations, the
    traces and the records of what a piece of work left open), by path."""


async def published_model(ports: AppPorts, repository_id: RepositoryId) -> ModelView | None:
    """The repository's latest published model, or `None` before any derivation published one.
    Raises `RepositoryNotFound`."""
    if await ports.repositories.get(repository_id) is None:
        raise RepositoryNotFound(repository_id)
    published = await ports.models.current(repository_id)
    if published is None:
        return None
    index = await ports.indexes.get(repository_id)
    facts = await ports.sysml.facts(published.documents)
    return ModelView(
        version=published.version,
        stale=index is None or index.version_label != published.version.code_version,
        unassigned=tuple(pattern for element in facts.elements for pattern in element.unassigned),
        documents=published.documents,
        texts=published.texts,
    )
