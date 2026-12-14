import { useQueryClient } from '@tanstack/react-query'
import { RotateCcwIcon } from 'lucide-react'
import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from '@/components/ui/tooltip'
import { refreshRepositoriesAndRuns } from '@/shared/api/eventCache'
import { useScanRepository } from '@/shared/api/generated/endpoints/runs/runs'
import { ProblemError } from '@/shared/api/mutator'

/** What a refused or unanswered rescan says, in place. A scan already under way is no failure. */
function failureText(error: unknown): string | null {
  if (error instanceof ProblemError) {
    return error.problem.type.endsWith(':run-already-active')
      ? null
      : error.problem.detail
  }
  return 'The engine did not answer. Try again in a moment.'
}

/**
 * The one action the map offers: scan the folder again. A manual scan's `index` step always asks
 * the indexers for its tree, and a failed tree is retried (a repeat of the failure is the engine's
 * answer, shown again). Whatever the answer, the repository and its runs are asked again: a scan
 * already under way (the engine refuses a second, and says nothing here) is then what the pane shows.
 * Any other refusal is said in place.
 */
export function RescanButton({ repositoryId }: { repositoryId: string }) {
  const queryClient = useQueryClient()
  const rescan = useScanRepository()
  const [failure, setFailure] = useState<string | null>(null)
  const settle = () => refreshRepositoriesAndRuns(queryClient)

  return (
    <>
      <Tooltip>
        <TooltipTrigger
          render={
            <Button
              variant="outline"
              size="sm"
              disabled={rescan.isPending}
              focusableWhenDisabled
              onClick={() => {
                setFailure(null)
                rescan.mutate(
                  { repositoryId },
                  {
                    onSuccess: settle,
                    onError: (error) => {
                      settle()
                      setFailure(failureText(error))
                    },
                  },
                )
              }}
              className="aria-disabled:pointer-events-none aria-disabled:opacity-60"
            />
          }
        >
          {rescan.isPending ? (
            <span aria-hidden="true" className="inline-flex">
              <Spinner />
            </span>
          ) : (
            <RotateCcwIcon className="size-4" />
          )}
          {rescan.isPending ? 'Starting…' : 'Rescan'}
        </TooltipTrigger>
        <TooltipContent side="bottom" align="end">
          Scan the folder again and retry the index
        </TooltipContent>
      </Tooltip>
      {failure === null ? null : (
        <p role="alert" className="text-xs wrap-anywhere text-destructive">
          {failure}
        </p>
      )}
    </>
  )
}
