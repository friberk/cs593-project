import { keepPreviousData, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef } from 'react'
import { runErrorDetail } from '@/features/runs/copy'
import { getGetRepositoryQueryKey } from '@/shared/api/generated/endpoints/repositories/repositories'
import { useGetCodeMap } from '@/shared/api/generated/endpoints/trees/trees'
import type {
  CodeMapOut,
  FidelityOut,
  IndexCountsOut,
  IndexFailureOut,
  RepositoryOut,
} from '@/shared/api/generated/model'
import { isProblem } from '@/shared/api/mutator'
import { retryUnlessAnswered } from '@/shared/api/retry'
import type { CodeMapInput } from './projection/types'
import { toCodeMapInput } from './toCodeMapInput'

/** A map on screen: the projection's input, and what the index says of itself. */
export type CodeMapData = {
  input: CodeMapInput
  /** The tree this map was indexed from, which may not be the repository's current one. */
  treeId: string
  /** When it was indexed, if this page has seen the repository say so. */
  indexedAt: string | null
  counts: IndexCountsOut
  fidelity: FidelityOut[]
}

/** Why a folder has no version to index, from the repository's own status. */
export type MissingReason =
  | { kind: 'never-scanned' }
  | { kind: 'scan-failed'; detail: string | null }
  | { kind: 'cancelled' }
  | { kind: 'interrupted' }
  | { kind: 'unreadable'; word: string; detail: string | null }

/** What the code map pane is in, in the order the code map brief gives (first that holds wins). */
export type CodeMapState =
  | { kind: 'loading' }
  | { kind: 'load-failed'; retry: () => void }
  | { kind: 'failed'; failure: IndexFailureOut; map: CodeMapData | null }
  | { kind: 'updating'; map: CodeMapData }
  | { kind: 'ready'; map: CodeMapData }
  | { kind: 'empty'; map: CodeMapData }
  | { kind: 'indexing' }
  | { kind: 'missing'; reason: MissingReason }

/**
 * The map the canvas draws in a state: the ready one, the one still on screen while a newer one is
 * made, or the one that came before an index that failed. An index that found no Python has a map
 * and nothing to draw.
 */
export function drawableMap(state: CodeMapState): CodeMapData | undefined {
  switch (state.kind) {
    case 'ready':
    case 'updating':
      return state.map
    case 'failed':
      return state.map ?? undefined
    default:
      return undefined
  }
}

/** A scan queued or running, whose `index` step is (or will be) what indexes the tree. */
function scanning(repository: RepositoryOut): boolean {
  const run = repository.last_run
  return (
    run !== null &&
    run.kind === 'scan' &&
    (run.status === 'queued' || run.status === 'running')
  )
}

function missingReason(repository: RepositoryOut): MissingReason {
  // only a scan makes the folder's version: a derive that failed or stopped says nothing here
  const { observation, last_run: latest } = repository
  const run = latest?.kind === 'scan' ? latest : null
  if (observation?.error) {
    return {
      kind: 'unreadable',
      word:
        observation.error.type === 'folder-missing'
          ? 'Folder missing'
          : observation.error.type === 'folder-unreadable'
            ? 'Folder unreadable'
            : 'Failed',
      detail: runErrorDetail(observation.error),
    }
  }
  if (run?.status === 'failed') {
    return {
      kind: 'scan-failed',
      detail: run.error === null ? null : runErrorDetail(run.error),
    }
  }
  if (run?.status === 'cancelled') return { kind: 'cancelled' }
  if (run?.status === 'interrupted') return { kind: 'interrupted' }
  return { kind: 'never-scanned' }
}

function dataOf(
  map: CodeMapOut,
  input: CodeMapInput,
  indexedAt: string | null,
): CodeMapData {
  return {
    input,
    treeId: map.tree_id,
    indexedAt,
    counts: map.counts,
    fidelity: map.fidelity,
  }
}

/**
 * The state of a repository's code map: its index (the repository's `index`), and the ready tree's
 * map. A tree's map never changes, so it is asked for once (`staleTime: Infinity`) and the previous
 * one stays on screen while a newer one loads. "Updating" is no event: it is the repository's
 * current tree differing from the ready index's.
 */
export function useCodeMap(repository: RepositoryOut): CodeMapState {
  const queryClient = useQueryClient()
  const { ready, last_failure: failure } = repository.index
  const currentTreeId = repository.tree?.id ?? null

  // The times the repository has said trees were indexed at: the map on screen may be an older one
  // than the repository now names, and its time must still be known.
  const indexedAt = useRef(new Map<string, string>())
  if (ready !== null) indexedAt.current.set(ready.tree_id, ready.indexed_at)

  const query = useGetCodeMap(ready?.tree_id ?? '', {
    query: {
      enabled: ready !== null,
      staleTime: Number.POSITIVE_INFINITY,
      placeholderData: keepPreviousData,
      retry: retryUnlessAnswered,
    },
  })
  const payload = query.data?.data
  const input = useMemo(
    () => (payload === undefined ? undefined : toCodeMapInput(payload)),
    [payload],
  )
  const current = useMemo(
    () =>
      payload === undefined || input === undefined
        ? undefined
        : dataOf(
            payload,
            input,
            indexedAt.current.get(payload.tree_id) ?? null,
          ),
    [payload, input],
  )

  // The last map shown, for when the one asked for has been replaced by a newer index meanwhile.
  const lastMap = useRef<CodeMapData | undefined>(undefined)
  if (current !== undefined) lastMap.current = current
  const shown = ready === null ? undefined : (current ?? lastMap.current)

  const notIndexed =
    ready !== null && isProblem(query.error, 'tree-not-indexed')
  // The repository named a ready tree that is no longer: ask again what it names now.
  useEffect(() => {
    if (!notIndexed) return
    void queryClient.invalidateQueries({
      queryKey: getGetRepositoryQueryKey(repository.id),
    })
  }, [notIndexed, queryClient, repository.id, query.errorUpdatedAt])

  const { refetch } = query
  const retry = useMemo(() => () => void refetch(), [refetch])

  const failedForCurrent =
    failure !== null &&
    currentTreeId !== null &&
    failure.tree_id === currentTreeId

  if (ready === null) {
    if (failedForCurrent) return { kind: 'failed', failure, map: null }
    if (scanning(repository) || currentTreeId !== null) {
      return { kind: 'indexing' }
    }
    return { kind: 'missing', reason: missingReason(repository) }
  }

  if (failedForCurrent) {
    if (query.isError && !notIndexed) return { kind: 'load-failed', retry }
    if (shown === undefined) return { kind: 'loading' }
    return { kind: 'failed', failure, map: shown }
  }

  // Any answer but "not indexed" (which only means a newer index took its place) is a failure to
  // load, whatever map is still on screen from before.
  if (query.isError && !notIndexed) return { kind: 'load-failed', retry }
  if (shown === undefined) return { kind: notIndexed ? 'indexing' : 'loading' }

  const behind =
    notIndexed ||
    query.isPlaceholderData ||
    ready.tree_id !== currentTreeId ||
    shown.treeId !== ready.tree_id
  if (behind) return { kind: 'updating', map: shown }
  if (shown.counts.packages + shown.counts.modules === 0) {
    return { kind: 'empty', map: shown }
  }
  return { kind: 'ready', map: shown }
}
