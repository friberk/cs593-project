import { useQueryClient } from '@tanstack/react-query'
import { isActive } from '@/features/runs/runState'
import { refreshRepositoriesAndRuns } from '@/shared/api/eventCache'
import { useStartDerive } from '@/shared/api/generated/endpoints/models/models'
import {
  useCancelRun,
  useScanRepository,
} from '@/shared/api/generated/endpoints/runs/runs'
import type { RepositoryOut } from '@/shared/api/generated/model'
import { isProblem, ProblemError } from '@/shared/api/mutator'
import { useRepositoryActionFailures } from './repositoryActions'

const UNANSWERED = 'The engine did not answer. Try again in a moment.'

function detailOf(error: unknown): string {
  return error instanceof ProblemError ? error.problem.detail : UNANSWERED
}

/**
 * Rescan, Stop scan and Derive models for one repository, for the menus, the palette and the header,
 * whose surface closes when the user chooses: a failure is not said where they chose it but handed
 * to the shell's alerts (`repositoryActions`). Whatever the answer, the repository and its runs are
 * asked again, so what is on screen is what the engine says. A repository has one active run of
 * either kind (`scan` or `derive`), and `last_run` is the newest of both: a derive is not a scan.
 */
export function useRepositoryActions(repository: RepositoryOut): {
  /** The last run is a scan, queued or running. */
  scanning: boolean
  /** The last run is a derive, queued or running. */
  deriving: boolean
  rescan: () => void
  /** Starts a derive run of the models. */
  derive: () => void
  /** Stops the active run; nothing happens when there is none. */
  stopScan: () => void
  pending: boolean
} {
  const queryClient = useQueryClient()
  const report = useRepositoryActionFailures((state) => state.report)
  const scan = useScanRepository()
  const deriveModels = useStartDerive()
  const cancel = useCancelRun()
  const run = repository.last_run
  const scanning = run !== null && run.kind === 'scan' && isActive(run)
  const deriving = run !== null && run.kind === 'derive' && isActive(run)
  const settle = () => refreshRepositoriesAndRuns(queryClient)

  function rescan() {
    scan.mutate(
      { repositoryId: repository.id },
      {
        onSuccess: settle,
        onError: (error) => {
          settle()
          // A scan already under way is the scan the user asked for, not a failure.
          if (isProblem(error, 'run-already-active')) return
          report({
            repositoryId: repository.id,
            action: 'rescan',
            title: `Could not rescan ${repository.name}`,
            detail: detailOf(error),
          })
        },
      },
    )
  }

  function derive() {
    deriveModels.mutate(
      { repositoryId: repository.id },
      {
        onSuccess: settle,
        onError: (error) => {
          settle()
          // A run already under way is the run the user asked for, not a failure.
          if (isProblem(error, 'run-already-active')) return
          report({
            repositoryId: repository.id,
            action: 'derive',
            title: `Could not derive models for ${repository.name}`,
            detail: detailOf(error),
          })
        },
      },
    )
  }

  function stopScan() {
    if (run === null || !scanning) return
    cancel.mutate(
      { runId: run.id },
      {
        onSuccess: settle,
        onError: (error) => {
          settle()
          // A run that had already finished is what the user wanted, not a failure.
          if (isProblem(error, 'run-not-cancellable')) return
          report({
            repositoryId: repository.id,
            action: 'stop',
            title: `Could not stop the scan of ${repository.name}`,
            detail: detailOf(error),
          })
        },
      },
    )
  }

  return {
    scanning,
    deriving,
    rescan,
    derive,
    stopScan,
    pending: scan.isPending || deriveModels.isPending || cancel.isPending,
  }
}
