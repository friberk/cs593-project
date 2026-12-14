import {
  CircleAlertIcon,
  EyeOffIcon,
  FileQuestionMarkIcon,
  NetworkIcon,
} from 'lucide-react'
import type { ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from '@/components/ui/empty'
import { Spinner } from '@/components/ui/spinner'
import type {
  IndexFailureOut,
  RepositoryOut,
} from '@/shared/api/generated/model'
import { PANE_EMPTY_CLASS } from '@/shared/layout/paneEmpty'
import { RescanButton } from './RescanButton'
import type { CodeMapState, MissingReason } from './useCodeMap'

// The states in which the pane has no map. Each is the shell's `Empty`, top-anchored at the same
// offset (`PANE_EMPTY_CLASS`), with nothing above it, so a title sits where the eye expects it.

/** A scan is running, or an index for the current version is pending: something is moving. */
export function IndexingState() {
  return (
    <Empty className={PANE_EMPTY_CLASS}>
      <EmptyHeader>
        <EmptyMedia variant="icon">
          <span aria-hidden="true" className="inline-flex">
            <Spinner className="text-warning motion-reduce:animate-none" />
          </span>
        </EmptyMedia>
        <EmptyTitle>Indexing…</EmptyTitle>
        <EmptyDescription>
          The code map appears once MAGE has read and indexed the Python in this
          folder.
        </EmptyDescription>
      </EmptyHeader>
    </Empty>
  )
}

function missingWhy(reason: MissingReason): string {
  switch (reason.kind) {
    case 'never-scanned':
      return 'The code map appears once this folder has been scanned and indexed.'
    case 'scan-failed':
      return 'The last scan failed, so there is nothing to index yet. Rescan once the problem is fixed.'
    case 'cancelled':
      return 'The last scan was cancelled before it finished. Scan the folder again to index it.'
    case 'interrupted':
      return 'The engine stopped during the last scan. Scan the folder again to index it.'
    case 'unreadable':
      return `MAGE cannot read this folder (${reason.word}), so it cannot index it.`
  }
}

/** No version was ever read, so no index can be pending. Nothing moves, so nothing turns. */
export function MissingState({
  repositoryId,
  reason,
}: {
  repositoryId: string
  reason: MissingReason
}) {
  return (
    <Empty className={PANE_EMPTY_CLASS}>
      <EmptyHeader>
        <EmptyMedia variant="icon">
          <NetworkIcon />
        </EmptyMedia>
        <EmptyTitle>No code map yet</EmptyTitle>
        <EmptyDescription>{missingWhy(reason)}</EmptyDescription>
        {/* What the engine said went wrong, which the user has to know to fix it. It is the engine's
            own text (often with a path), so it is set as machine text, apart from our sentence. */}
        {'detail' in reason && reason.detail !== null ? (
          <EmptyDescription className="mt-1 font-mono text-xs wrap-anywhere">
            {reason.detail}
          </EmptyDescription>
        ) : null}
      </EmptyHeader>
      <EmptyContent>
        <RescanButton repositoryId={repositoryId} />
      </EmptyContent>
    </Empty>
  )
}

/** The current version failed to index and there is no older map to keep showing. */
export function FailedState({
  repository,
  failure,
}: {
  repository: RepositoryOut
  failure: IndexFailureOut
}) {
  return (
    <Empty className={PANE_EMPTY_CLASS}>
      <EmptyHeader>
        <EmptyMedia variant="icon">
          <CircleAlertIcon className="text-destructive" />
        </EmptyMedia>
        <EmptyTitle>The code map could not be built</EmptyTitle>
        <EmptyDescription className="wrap-anywhere">
          {failure.error.detail}
        </EmptyDescription>
        <p className="font-mono text-xs text-muted-foreground">
          {failure.error.type}
        </p>
      </EmptyHeader>
      <EmptyContent>
        <RescanButton repositoryId={repository.id} />
      </EmptyContent>
    </Empty>
  )
}

/** Every layer is off, or holds nothing: the map has nothing to draw. The header's "…" menu is
 * where the layers are chosen, so the words send the user there. */
export function NothingShownState() {
  return (
    <Empty className={PANE_EMPTY_CLASS}>
      <EmptyHeader>
        <EmptyMedia variant="icon">
          <EyeOffIcon />
        </EmptyMedia>
        <EmptyTitle>Nothing is shown</EmptyTitle>
        <EmptyDescription>Choose what to show in the … menu.</EmptyDescription>
      </EmptyHeader>
    </Empty>
  )
}

/** The index is ready and found no Python at all. */
export function NoPythonState() {
  return (
    <Empty className={PANE_EMPTY_CLASS}>
      <EmptyHeader>
        <EmptyMedia variant="icon">
          <FileQuestionMarkIcon />
        </EmptyMedia>
        <EmptyTitle>No Python found</EmptyTitle>
        <EmptyDescription>
          MAGE found no Python files in this folder.
        </EmptyDescription>
      </EmptyHeader>
    </Empty>
  )
}

/** The map could not be asked for. */
export function LoadFailedState({
  onRetry,
}: {
  onRetry: () => void
}): ReactNode {
  return (
    <Empty className={PANE_EMPTY_CLASS}>
      <EmptyHeader>
        <EmptyMedia variant="icon">
          <CircleAlertIcon />
        </EmptyMedia>
        <EmptyTitle>Could not load the code map</EmptyTitle>
      </EmptyHeader>
      <EmptyContent>
        <Button variant="link" size="sm" onClick={onRetry}>
          Try again
        </Button>
      </EmptyContent>
    </Empty>
  )
}

/**
 * What stands in for a map that is not there: the state's own empty, which the pane shows (a
 * selected node opens no details card without a map). `null` when the state has a map to draw.
 */
export function NoMapState({
  repository,
  state,
}: {
  repository: RepositoryOut
  state: CodeMapState
}): ReactNode {
  switch (state.kind) {
    case 'load-failed':
      return <LoadFailedState onRetry={state.retry} />
    case 'indexing':
      return <IndexingState />
    case 'missing':
      return <MissingState repositoryId={repository.id} reason={state.reason} />
    case 'failed':
      return state.map === null ? (
        <FailedState repository={repository} failure={state.failure} />
      ) : null
    case 'empty':
      return <NoPythonState />
    default:
      // loading has its own skeleton, and ready and updating always have a map
      return null
  }
}
