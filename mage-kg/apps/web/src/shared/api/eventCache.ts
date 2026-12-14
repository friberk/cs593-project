import type {
  InvalidateQueryFilters,
  Query,
  QueryClient,
  QueryKey,
} from '@tanstack/react-query'
import { getGetModelQueryKey } from './generated/endpoints/models/models'
import {
  getGetRepositoryQueryKey,
  getListRepositoriesQueryKey,
  type getRepositoryResponseSuccess,
  type listRepositoriesResponseSuccess,
} from './generated/endpoints/repositories/repositories'
import {
  getListRunsQueryKey,
  type listRunsResponseSuccess,
} from './generated/endpoints/runs/runs'
import type {
  ListRunsParams,
  RepositoryOut,
  RunEventOut,
  RunOut,
  RunStepOut,
} from './generated/model'

// Folds the engine's events into the query cache. The generated hooks cache each answer whole, as
// `{ data, status, headers }`, so a patch keeps that envelope. Per cached key an event is either
// patched in, when the cache already holds what it changes, or the key is invalidated and the
// engine asked. Active queries refetch at once; inactive ones are only marked stale.
//
// A request already on its way for a key was answered before the event happened. It is never
// aborted: the engine answers a list in time proportional to what it holds, and an event aborting
// the request on its way would keep a list from ever landing while events keep coming. The answer
// lands, with the patches the key took meanwhile applied to it again, and the key is asked again
// once, however many events came meanwhile (see `invalidate` and `writePatched`). step.progress is
// the exception to the asking again (see `refreshKey`).

type PatchingEvent = Extract<
  RunEventOut,
  { type: 'run.started' | 'step.started' | 'step.progress' | 'step.finished' }
>
type PatchedRunEvent = PatchingEvent & { run_id: string }

const RUNS = getListRunsQueryKey()[0]
const REPOSITORIES = getListRepositoriesQueryKey()[0]

function isRunsList(key: QueryKey) {
  return key[0] === RUNS
}

function isRepositoryList(key: QueryKey) {
  return key.length === 1 && key[0] === REPOSITORIES
}

// A runs list is filtered to one repository, or (no filter, or a null one) lists every
// repository's runs.
function listsRunsOf(key: QueryKey, repositoryId: string) {
  const filter = (key[1] as ListRunsParams | undefined)?.repository_id
  return filter === undefined || filter === null || filter === repositoryId
}

// What a query that was fetching when an event came is owed when its request settles: the patches
// that were written to its cache meanwhile, applied to the answer that lands (it predates them, so it
// would show the page going back), and whether it is asked again, once however many events came.
type Owed = {
  again: boolean
  patches: ((data: never) => unknown)[]
}
const owed = new WeakMap<Query, Owed>()

function owedBy(queryClient: QueryClient, query: Query): Owed {
  const known = owed.get(query)
  if (known !== undefined) return known
  const mine: Owed = { again: false, patches: [] }
  owed.set(query, mine)
  const stop = queryClient.getQueryCache().subscribe((change) => {
    if (change.query !== query) return
    // a paused request (offline, between two attempts) has not answered yet
    if (change.type !== 'removed' && query.state.fetchStatus !== 'idle') return
    stop()
    owed.delete(query)
    if (change.type === 'removed') return
    // inside the update that stored the answer, so the older one is never drawn
    for (const patch of mine.patches) {
      const data = query.state.data
      if (data === undefined) break
      const patched = patch(data as never)
      if (patched !== data) {
        queryClient.setQueryData(query.queryKey, patched, {
          updatedAt: query.state.dataUpdatedAt,
        })
      }
    }
    // asked whether or not anything is watching it: the answer it just took predates the event
    if (mine.again) {
      void queryClient.invalidateQueries(
        { queryKey: query.queryKey, exact: true, refetchType: 'all' },
        { cancelRefetch: false },
      )
    }
  })
  return mine
}

// Marks what `filters` picks stale; the active queries are asked again at once. A request already
// on its way is left to land (see the top of this file), and `again` says whether the query is
// asked once more when it has.
function invalidate(
  queryClient: QueryClient,
  filters: InvalidateQueryFilters,
  again = true,
) {
  const onItsWay = queryClient
    .getQueryCache()
    .findAll(filters)
    .filter((query) => query.state.fetchStatus === 'fetching')
  void queryClient.invalidateQueries(filters, { cancelRefetch: false })
  if (!again) return
  for (const query of onItsWay) owedBy(queryClient, query).again = true
}

function refresh(queryClient: QueryClient, key: QueryKey) {
  invalidate(queryClient, { queryKey: key, exact: true })
}

// Invalidates what `matches` picks. Active queries refetch at once, inactive ones are only marked
// stale, except a request already on its way for a query nothing is watching: it predates the
// change, and its answer would land and clear the invalidation, so it is asked again when it has.
// A query that has never held data is not asked again: TanStack treats it as disabled (filed as
// follow-up).
function invalidateMatching(
  queryClient: QueryClient,
  matches: (key: QueryKey) => boolean,
) {
  invalidate(queryClient, { predicate: ({ queryKey }) => matches(queryKey) })
}

// Everything that shows a repository's runs or its last run.
function refreshRepository(queryClient: QueryClient, repositoryId: string) {
  invalidateMatching(
    queryClient,
    (key) =>
      isRepositoryList(key) ||
      key[0] === getGetRepositoryQueryKey(repositoryId)[0] ||
      (isRunsList(key) && listsRunsOf(key, repositoryId)),
  )
}

// An automatic update changed what a repository shows (its version, its index), and no run did:
// the repository and the list are asked again. Never patched: the event carries counts of skips,
// not the skips, and a refetch brings everything at once.
function refreshVersion(queryClient: QueryClient, repositoryId: string) {
  invalidateMatching(
    queryClient,
    (key) =>
      isRepositoryList(key) ||
      key[0] === getGetRepositoryQueryKey(repositoryId)[0],
  )
}

// A repository's models, each keyed by the tree it is shown against. A tree is immutable, but a
// derive publishes a new revision of the model for every tree: the key's first part is the model
// route of this repository alone (`/api/repositories/<id>/model`).
function refreshModel(queryClient: QueryClient, repositoryId: string) {
  const route = getGetModelQueryKey(repositoryId)[0]
  invalidateMatching(queryClient, (key) => key[0] === route)
}

function forgetRepository(queryClient: QueryClient, repositoryId: string) {
  queryClient.removeQueries({
    queryKey: getGetRepositoryQueryKey(repositoryId),
    exact: true,
  })
  queryClient.removeQueries({
    predicate: ({ queryKey }) =>
      isRunsList(queryKey) &&
      (queryKey[1] as ListRunsParams | undefined)?.repository_id ===
        repositoryId,
  })
  // What may still list the repository or its runs is stale: the repository list, and the runs
  // lists that are not filtered to another repository.
  invalidateMatching(
    queryClient,
    (key) =>
      isRepositoryList(key) ||
      (isRunsList(key) && listsRunsOf(key, repositoryId)),
  )
}

const FINISHED_RUN = new Set<RunOut['status']>([
  'succeeded',
  'failed',
  'cancelled',
  'interrupted',
])
const FINISHED_STEP = new Set<RunStepOut['status']>([
  'succeeded',
  'failed',
  'cancelled',
  'interrupted',
  'skipped',
])

function patchedStep(step: RunStepOut, event: PatchingEvent): RunStepOut {
  // A finished state never changes, and an event that was on its way while the cache was
  // refetched may be older than the cache.
  if (FINISHED_STEP.has(step.status)) return step
  switch (event.type) {
    case 'step.started':
      return {
        ...step,
        status: 'running',
        started_at: step.started_at ?? event.at,
      }
    case 'step.progress':
      if (event.payload.done < (step.done ?? 0)) return step
      return {
        ...step,
        status: 'running',
        done: event.payload.done,
        total: event.payload.total,
      }
    case 'step.finished':
      return {
        ...step,
        status: event.payload.status,
        error: event.payload.error,
        finished_at: event.at,
      }
    default:
      return step
  }
}

// The run with the event applied, or undefined when the cached run lacks what the event is about.
function patchedRun(run: RunOut, event: PatchingEvent): RunOut | undefined {
  if (FINISHED_RUN.has(run.status)) return run
  // A step that runs means the run does, even if run.started was missed.
  const running: RunOut =
    run.status === 'queued'
      ? { ...run, status: 'running', started_at: run.started_at ?? event.at }
      : run
  if (event.type === 'run.started') return running
  const step = run.steps.find(
    (candidate) => candidate.name === event.payload.step,
  )
  if (step === undefined) return undefined
  const patched = patchedStep(step, event)
  if (patched === step) return running
  return {
    ...running,
    steps: running.steps.map((candidate) =>
      candidate === step ? patched : candidate,
    ),
  }
}

// Asks the engine again for a key an event could not be patched into (or whose patch the request on
// its way predates). That request is left to land, and the key is asked once more, except for
// step.progress: that arrives several times a second, a request after each would never end, and the
// next progress event or the end of the step brings the count right anyway.
//
// A request on its way for a query nothing is watching (its component unmounted, or has not
// mounted yet) is still on its way, and invalidating only refetches the active ones. Its older
// answer would land and clear the invalidation, so a fetching query is asked again when it settles,
// whether or not it is active.
function refreshKey(
  queryClient: QueryClient,
  key: QueryKey,
  event: PatchingEvent,
) {
  invalidate(
    queryClient,
    { queryKey: key, exact: true },
    event.type !== 'step.progress',
  )
}

// Stores a patched answer without making it look fresher than the answer it patches: it keeps its
// age and, if the cache had marked it stale, that mark. An event carries one step's count, not
// everything a refetch would bring.
//
// A request already on its way for the key predates the event, and its answer would land over the
// patch: `apply` (the patch, as a function of whatever the cache holds) is applied to that answer
// as it lands, and the key is asked again (see `refreshKey`, which spares step.progress).
function writePatched<T>(
  queryClient: QueryClient,
  key: QueryKey,
  data: T,
  event: PatchingEvent,
  apply: (cached: T) => T,
) {
  const state = queryClient.getQueryState(key)
  queryClient.setQueryData(key, data, { updatedAt: state?.dataUpdatedAt })
  if (state?.fetchStatus === 'fetching') {
    const query = queryClient
      .getQueryCache()
      .find({ queryKey: key, exact: true })
    if (query !== undefined) owedBy(queryClient, query).patches.push(apply)
    refreshKey(queryClient, key, event)
  } else if (state?.isInvalidated) {
    void queryClient.invalidateQueries({
      queryKey: key,
      exact: true,
      refetchType: 'none',
    })
  }
}

function patchRunsLists(queryClient: QueryClient, event: PatchedRunEvent) {
  for (const [
    key,
    cached,
  ] of queryClient.getQueriesData<listRunsResponseSuccess>({
    queryKey: [RUNS],
  })) {
    if (cached === undefined || !listsRunsOf(key, event.repository_id)) continue
    const run = cached.data.find((candidate) => candidate.id === event.run_id)
    const patched = run && patchedRun(run, event)
    if (patched === undefined) {
      refreshKey(queryClient, key, event)
      continue
    }
    if (patched === run) continue
    writePatched<listRunsResponseSuccess>(
      queryClient,
      key,
      runsPatched(cached, event),
      event,
      (answer) => runsPatched(answer, event),
    )
  }
}

// A repository shows its last run; a run that is not it is a newer one the cache has not seen.
function patchedRepository(
  repository: RepositoryOut,
  event: PatchedRunEvent,
): RepositoryOut | undefined {
  if (repository.last_run?.id !== event.run_id) return undefined
  const patched = patchedRun(repository.last_run, event)
  if (patched === undefined) return undefined
  return patched === repository.last_run
    ? repository
    : { ...repository, last_run: patched }
}

// The patch of each kind of cached answer, as a function of the answer: the same answer when the
// event changes nothing in it or is about what it lacks. A patch never takes a step backwards, so
// applying it again to an answer that already has it, or to one that is newer, changes nothing.
function runsPatched(
  cached: listRunsResponseSuccess,
  event: PatchedRunEvent,
): listRunsResponseSuccess {
  const run = cached.data.find((candidate) => candidate.id === event.run_id)
  const patched = run && patchedRun(run, event)
  if (patched === undefined || patched === run) return cached
  return {
    ...cached,
    data: cached.data.map((candidate) =>
      candidate === run ? patched : candidate,
    ),
  }
}

function repositoryAnswerPatched(
  cached: getRepositoryResponseSuccess,
  event: PatchedRunEvent,
): getRepositoryResponseSuccess {
  const patched = patchedRepository(cached.data, event)
  return patched === undefined || patched === cached.data
    ? cached
    : { ...cached, data: patched }
}

function repositoryListPatched(
  cached: listRepositoriesResponseSuccess,
  event: PatchedRunEvent,
): listRepositoriesResponseSuccess {
  const repository = cached.data.find(
    (candidate) => candidate.id === event.repository_id,
  )
  const patched = repository && patchedRepository(repository, event)
  if (patched === undefined || patched === repository) return cached
  return {
    ...cached,
    data: cached.data.map((candidate) =>
      candidate === repository ? patched : candidate,
    ),
  }
}

function patchRepositories(queryClient: QueryClient, event: PatchedRunEvent) {
  const detailKey = getGetRepositoryQueryKey(event.repository_id)
  const detail =
    queryClient.getQueryData<getRepositoryResponseSuccess>(detailKey)
  if (detail !== undefined) {
    const patchedDetail = patchedRepository(detail.data, event)
    if (patchedDetail === undefined) {
      refreshKey(queryClient, detailKey, event)
    } else if (patchedDetail !== detail.data) {
      writePatched<getRepositoryResponseSuccess>(
        queryClient,
        detailKey,
        repositoryAnswerPatched(detail, event),
        event,
        (answer) => repositoryAnswerPatched(answer, event),
      )
    }
  }

  const listKey = getListRepositoriesQueryKey()
  const list =
    queryClient.getQueryData<listRepositoriesResponseSuccess>(listKey)
  if (list === undefined) return
  const repository = list.data.find(
    (candidate) => candidate.id === event.repository_id,
  )
  const patched = repository && patchedRepository(repository, event)
  if (patched === undefined) {
    refreshKey(queryClient, listKey, event)
  } else if (patched !== repository) {
    writePatched<listRepositoriesResponseSuccess>(
      queryClient,
      listKey,
      repositoryListPatched(list, event),
      event,
      (answer) => repositoryListPatched(answer, event),
    )
  }
}

// The list, and each repository's own answer (`/api/repositories/<id>`).
function isRepositoryKey(key: QueryKey) {
  return (
    typeof key[0] === 'string' &&
    (key[0] === REPOSITORIES || key[0].startsWith(`${REPOSITORIES}/`))
  )
}

/** Asks the engine again for every repository and run the cache holds. */
export function refreshRepositoriesAndRuns(queryClient: QueryClient): void {
  invalidateMatching(
    queryClient,
    (key) => isRepositoryKey(key) || isRunsList(key),
  )
}

export function applyEvent(queryClient: QueryClient, event: RunEventOut): void {
  switch (event.type) {
    case 'repository.added':
      refresh(queryClient, getListRepositoriesQueryKey())
      refresh(queryClient, getGetRepositoryQueryKey(event.repository_id))
      return
    case 'repository.removed':
      forgetRepository(queryClient, event.repository_id)
      return
    case 'repository.tree_changed':
    // The index is part of what a repository shows (`index`): asked again, never patched. A
    // tree's map, node or excerpt is immutable and is never touched.
    case 'repository.index_changed':
      refreshVersion(queryClient, event.repository_id)
      return
    // A derive published a revision: this repository's model is asked again for every tree it was
    // read against. No run changed, and no tree: nothing else is touched.
    case 'repository.model_changed':
      refreshModel(queryClient, event.repository_id)
      return
    // A new run, or a finished one (whose scan changed the repository): the cache lacks what
    // these carry, so everything that shows them is asked again.
    case 'run.queued':
    case 'run.finished':
      refreshRepository(queryClient, event.repository_id)
      return
    case 'run.started':
    case 'step.started':
    case 'step.progress':
    case 'step.finished':
      patchRunsLists(queryClient, event)
      patchRepositories(queryClient, event)
      return
  }
}
