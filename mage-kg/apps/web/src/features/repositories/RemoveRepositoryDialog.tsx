import { useQueryClient } from '@tanstack/react-query'
import { type ComponentProps, useRef, useState } from 'react'
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import {
  getListRepositoriesQueryKey,
  useRemoveRepository,
} from '@/shared/api/generated/endpoints/repositories/repositories'
import type { RepositoryOut } from '@/shared/api/generated/model'
import { type Failure, failureOf, InlineProblem, slugOf } from './InlineProblem'

const ACTIVE = new Set(['queued', 'running'])

/**
 * Asks before removing a repository from MAGE. Removing forgets it and its run history, never the
 * folder on disk. `finalFocus` says where focus goes when the dialog closes.
 */
export function RemoveRepositoryDialog({
  repository,
  open,
  onOpenChange,
  onRemoved,
  finalFocus,
}: {
  repository: RepositoryOut
  open: boolean
  onOpenChange: (open: boolean) => void
  /** The repository is gone; called before the dialog closes. */
  onRemoved: (repository: RepositoryOut) => void
  finalFocus?: ComponentProps<typeof AlertDialogContent>['finalFocus']
}) {
  const queryClient = useQueryClient()
  const cancelRef = useRef<HTMLButtonElement>(null)
  const [failure, setFailure] = useState<Failure | null>(null)
  const remove = useRemoveRepository()
  const active = ACTIVE.has(repository.last_run?.status ?? '')

  function forget() {
    // The repository's own cached answer is left to the event stream, which drops it once the
    // workspace has gone: removing it here would flash "not found" over the page.
    void queryClient.invalidateQueries({
      queryKey: getListRepositoriesQueryKey(),
    })
    onRemoved(repository)
    onOpenChange(false)
  }

  function confirm() {
    setFailure(null)
    remove.mutate(
      { repositoryId: repository.id },
      {
        onSuccess: forget,
        onError: (error) => {
          const failed = failureOf(error)
          // Already gone is what was asked for.
          if (slugOf(failed) === 'repository-not-found') forget()
          else setFailure(failed)
        },
      },
    )
  }

  return (
    <AlertDialog
      open={open}
      // The request cannot be taken back, so the dialog stays until it has an answer.
      onOpenChange={(next) => {
        if (!remove.isPending) onOpenChange(next)
      }}
    >
      <AlertDialogContent
        initialFocus={cancelRef}
        finalFocus={finalFocus}
        className="sm:max-w-sm"
      >
        <AlertDialogHeader>
          <AlertDialogTitle>{`Remove ${repository.name}?`}</AlertDialogTitle>
          <AlertDialogDescription>
            MAGE forgets this repository and its run history. The folder on disk
            is not touched.
            {active ? ' Its active run is cancelled.' : null}
          </AlertDialogDescription>
        </AlertDialogHeader>
        {failure ? <InlineProblem failure={failure} /> : null}
        <AlertDialogFooter>
          <AlertDialogCancel
            ref={cancelRef}
            size="default"
            disabled={remove.isPending}
          >
            Cancel
          </AlertDialogCancel>
          <Button
            variant="destructive"
            disabled={remove.isPending}
            // While the request is out, focus stays on the button it was pressed on.
            focusableWhenDisabled={remove.isPending}
            onClick={confirm}
          >
            {remove.isPending ? (
              <>
                <Spinner aria-hidden="true" data-icon="inline-start" />
                Removing…
              </>
            ) : (
              'Remove'
            )}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}
