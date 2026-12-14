"""Cancelling, listing and reconciling runs. No IO beyond the ports."""

import logging
from dataclasses import dataclass

from mage_core.reconcile import Finalise, Interrupt, Leave, reconcile_action
from mage_core.runs import Run, RunError, RunNotCancellable, RunNotFound, RunStatus
from mage_core.usecases.derive import derive_finished
from mage_core.usecases.ports import AppPorts

logger = logging.getLogger(__name__)

_STOPPED = RunError("interrupted", "The engine stopped before the run finished.")
_NOT_RESUMABLE = RunError(
    "interrupted", "Another version of MAGE started the run, and this one cannot resume it."
)

SETTLE_TIMEOUT_S = 30.0
"""How long `cancel_and_settle` waits for each cancelled run's job to stop before it goes on."""

MAX_SETTLE_ROUNDS = 5
"""How many times `cancel_and_settle` cancels and waits for the runs it finds active. A run can
start while it waits, so it looks again; this keeps a repository that is scanned without pause
from holding it."""


@dataclass(frozen=True)
class ReconcileReport:
    """How many active runs start-up reconciliation left to the runner, finalised from their
    job's outcome, and interrupted."""

    left: int
    finalised: int
    interrupted: int


async def list_runs(
    ports: AppPorts, *, repository_id: str | None = None, limit: int = 50
) -> list[Run]:
    """Runs newest first, of one repository when `repository_id` is given."""
    return await ports.runs.list_all(repository_id=repository_id, limit=limit)


async def cancel_run(ports: AppPorts, run_id: str) -> Run:
    """Records the run cancelled, then cancels its job; returns the cancelled run.

    A queued job never starts; a running one stops at its next progress report. Raises
    `RunNotFound`, or `RunNotCancellable` for a run that has finished (also when it finishes
    between the check and the cancel).

    A derivation is stopped with all its part jobs, and the request that waited for it, if any,
    starts (`derive_finished`).
    """
    run = await ports.runs.get(run_id)
    if run is None:
        raise RunNotFound(run_id)
    if run.is_terminal:
        raise RunNotCancellable(run_id, run.status)
    cancelled = await ports.recorder.cancelled(run_id)
    if cancelled is None:
        raise RunNotFound(run_id)  # removed with its repository meanwhile
    if cancelled.status is not RunStatus.CANCELLED:
        raise RunNotCancellable(run_id, cancelled.status)
    await ports.jobs.cancel(run_id)
    if cancelled.kind == "derive":
        await derive_finished(ports, cancelled.repository_id)  # a cancelled flow ends unheard
    return cancelled


async def cancel_and_settle(ports: AppPorts, repository_id: str) -> None:
    """Cancels the repository's active runs and waits for their jobs to stop, so that nothing a
    job does lands after the repository's rows are deleted.

    A run can start while it waits, so it looks again after each wait, and cancels and waits until
    no run is active, giving up after `MAX_SETTLE_ROUNDS` rounds. A job that does not stop within
    `SETTLE_TIMEOUT_S` is logged and left.
    """
    for _ in range(MAX_SETTLE_ROUNDS):
        active = await _active_runs(ports, repository_id)
        if not active:
            return
        await _cancel_and_wait(ports, repository_id, active)
    if await _active_runs(ports, repository_id):
        logger.warning(
            "runs of repository %s kept starting; removing it after %s rounds of cancelling",
            repository_id,
            MAX_SETTLE_ROUNDS,
        )


async def _active_runs(ports: AppPorts, repository_id: str) -> list[Run]:
    return [run for run in await ports.runs.active() if run.repository_id == repository_id]


async def _cancel_and_wait(ports: AppPorts, repository_id: str, active: list[Run]) -> None:
    for run in active:
        try:
            await cancel_run(ports, run.id)
        except RunNotCancellable:
            logger.info("run %s finished before removal could cancel it", run.id)
    for run in active:
        try:
            await ports.jobs.wait(run.id, timeout_s=SETTLE_TIMEOUT_S)
        except TimeoutError:
            logger.warning(
                "the job of run %s did not stop within %ss; removing repository %s anyway",
                run.id,
                SETTLE_TIMEOUT_S,
                repository_id,
            )


async def reconcile_runs(ports: AppPorts) -> ReconcileReport:
    """Applies the start-up reconcile rule (`reconcile_action`) to every run MAGE records as
    active, through the recorder.

    A run the recorder cannot finalise (its job succeeded, but MAGE's record of a step did not)
    is interrupted instead, so one torn record never stops the engine starting.
    """
    left = finalised = interrupted = 0
    for run in await ports.runs.active():
        match reconcile_action(run, await ports.jobs.status(run.id)):
            case Leave():
                left += 1
            case Finalise(status=status):
                try:
                    await _finalise(ports, run.id, status)
                    finalised += 1
                except Exception:
                    logger.warning(
                        "run %s could not be finalised as %s; interrupting it",
                        run.id,
                        status,
                        exc_info=True,
                    )
                    await ports.recorder.interrupted(run.id, _STOPPED)
                    interrupted += 1
            case Interrupt(cancel_job=cancel_job):
                await ports.recorder.interrupted(run.id, _NOT_RESUMABLE if cancel_job else _STOPPED)
                if cancel_job:
                    await ports.jobs.cancel(run.id)
                interrupted += 1
    return ReconcileReport(left=left, finalised=finalised, interrupted=interrupted)


async def _finalise(ports: AppPorts, run_id: str, status: RunStatus) -> None:
    if status is RunStatus.SUCCEEDED:
        await ports.recorder.succeeded(run_id)
    else:
        await ports.recorder.cancelled(run_id)
