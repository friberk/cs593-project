import {
  notifyManager,
  onlineManager,
  type QueryClient,
  type QueryKey,
  QueryObserver,
  type QueryObserverOptions,
  QueryClient as TanstackQueryClient,
} from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { pyDddModel } from '@/test/models'
import { server } from '@/test/msw/server'
import { createTestQueryClient } from '@/test/queryClient'
import {
  hashingRun,
  treeFixture,
  unscannedRepositoryFixture,
} from '@/test/repositories'
import { applyEvent, refreshRepositoriesAndRuns } from './eventCache'
import {
  getGetModelQueryKey,
  getGetModelQueryOptions,
} from './generated/endpoints/models/models'
import { getGetModelMockHandler } from './generated/endpoints/models/models.msw'
import {
  getGetRepositoryQueryKey,
  getGetRepositoryQueryOptions,
  getGetRepositoryUrl,
  getListRepositoriesQueryKey,
  getListRepositoriesQueryOptions,
  getListRepositoriesUrl,
  type getRepositoryResponseSuccess,
  type listRepositoriesResponseSuccess,
} from './generated/endpoints/repositories/repositories'
import {
  getGetRepositoryMockHandler,
  getListRepositoriesMockHandler,
} from './generated/endpoints/repositories/repositories.msw'
import {
  getListRunsQueryKey,
  getListRunsQueryOptions,
  getListRunsUrl,
  type listRunsResponseSuccess,
} from './generated/endpoints/runs/runs'
import { getListRunsMockHandler } from './generated/endpoints/runs/runs.msw'
import {
  getGetCodeMapQueryKey,
  getGetCodeMapQueryOptions,
} from './generated/endpoints/trees/trees'
import type {
  IndexChangedPayload,
  RepositoryModelChangedPayload,
  RepositoryOut,
  RunEventOut,
  RunOut,
  TreeChangedPayload,
} from './generated/model'

const AT = '2026-10-28T12:00:05Z'

// The shared fixtures, with this file's ids: a running scan that has listed its files and has
// hashed 1 of 10.
const runOut = (overrides: Partial<RunOut> = {}): RunOut =>
  hashingRun(1, 10, { id: 'run_1', repository_id: 'repo_1', ...overrides })

const repositoryOut = (overrides: Partial<RepositoryOut> = {}): RepositoryOut =>
  unscannedRepositoryFixture({
    id: 'repo_1',
    name: 'mage',
    path: '/work/mage',
    last_run: runOut(),
    ...overrides,
  })

const headers = new Headers({ 'content-type': 'application/json' })

function repositoriesCached(data: RepositoryOut[]) {
  return {
    data,
    status: 200,
    headers,
  } satisfies listRepositoriesResponseSuccess
}
function repositoryCached(data: RepositoryOut) {
  return { data, status: 200, headers } satisfies getRepositoryResponseSuccess
}
function runsCached(data: RunOut[]) {
  return { data, status: 200, headers } satisfies listRunsResponseSuccess
}

function event<T extends RunEventOut['type']>(
  type: T,
  payload: Extract<RunEventOut, { type: T }>['payload'],
  ids: { run_id?: string | null; repository_id?: string } = {},
) {
  return {
    id: 1,
    type,
    payload,
    at: AT,
    run_id: ids.run_id === undefined ? 'run_1' : ids.run_id,
    repository_id: ids.repository_id ?? 'repo_1',
  } as Extract<RunEventOut, { type: T }>
}

// What the watcher saw: a new observation of repo_1, not a run.
const TREE_CHANGED: TreeChangedPayload = {
  repository_id: 'repo_1',
  observation_id: 'obs_2',
  tree_id: 'tre_2',
  skipped: {
    submodule: 0,
    nested_repository: 0,
    special_file: 0,
    unencodable_name: 0,
    case_collision: 0,
    unstable: 0,
    unreadable: 0,
    not_downloaded: 0,
  },
  error: null,
}

const treeChanged = () =>
  event('repository.tree_changed', TREE_CHANGED, { run_id: null })

const INDEX_CHANGED: IndexChangedPayload = {
  repository_id: 'repo_1',
  tree_id: 'tre_2',
  attempt_id: 'att_1',
  state: 'ready',
  error: null,
}

const indexChanged = () =>
  event('repository.index_changed', INDEX_CHANGED, { run_id: null })

const MODEL_CHANGED: RepositoryModelChangedPayload = {
  repository_id: 'repo_1',
  revision_id: 'rev_2',
}

const modelChanged = (repository_id = 'repo_1') =>
  event('repository.model_changed', MODEL_CHANGED, {
    run_id: null,
    repository_id,
  })

const progress = (done: number, total: number | null, run_id = 'run_1') =>
  event('step.progress', { step: 'hash', done, total }, { run_id })

// The keys the generated hooks use; the cache holds each answer's `{ data, status, headers }`.
const REPOSITORIES = getListRepositoriesQueryKey()
const REPOSITORY = getGetRepositoryQueryKey('repo_1')
const OTHER_REPOSITORY = getGetRepositoryQueryKey('repo_2')
const RUNS = getListRunsQueryKey()
const REPO_1_RUNS = getListRunsQueryKey({ repository_id: 'repo_1' })
const REPO_2_RUNS = getListRunsQueryKey({ repository_id: 'repo_2' })
// The generated params allow `null` for "no filter", and a caller may pass it.
const NULL_FILTER_RUNS = getListRunsQueryKey({ repository_id: null })

const unwatch: (() => void)[] = []
afterEach(() => {
  for (const stop of unwatch.splice(0)) stop()
  vi.restoreAllMocks()
})

// The engine, one operation of it, as the `fetch` the generated client calls: `url` is the
// operation's generated URL helper, and `answer` is typed with its response. These tests hold a
// request in flight, and msw answers over a mock socket that, on a loaded machine, now and then
// lets a request it still holds out to the real network (ECONNREFUSED), which ends the very
// request the test is holding. `fetch` is the boundary here, so nothing but the test decides when
// it answers. Like the real one, it rejects with an AbortError once the caller's signal aborts.
function engineAnswers<T>(url: string, answer: () => T | Promise<T>) {
  const origin = 'http://localhost'
  const path = new URL(url, origin).pathname
  const realFetch = globalThis.fetch
  vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
    const target = new URL(
      input instanceof Request ? input.url : String(input),
      origin,
    )
    if (target.pathname !== path) return realFetch(input, init)
    const signal =
      init?.signal ?? (input instanceof Request ? input.signal : null)
    return new Promise<Response>((resolve, reject) => {
      const abort = () =>
        reject(
          signal?.reason ??
            new DOMException('This operation was aborted', 'AbortError'),
        )
      if (signal?.aborted) return abort()
      signal?.addEventListener('abort', abort, { once: true })
      Promise.resolve(answer()).then(
        (data) => resolve(Response.json(data)),
        reject,
      )
    })
  })
}

// An active query, as a mounted component makes one: invalidating it refetches at once. Takes the
// generated hooks' query options, so the refetch goes through the real client.
function watch(queryClient: QueryClient, options: { queryKey: QueryKey }) {
  const observer = new QueryObserver(queryClient, {
    ...(options as QueryObserverOptions),
    staleTime: Number.POSITIVE_INFINITY,
  })
  unwatch.push(observer.subscribe(() => {}))
}

function dataOf(queryClient: QueryClient, key: readonly unknown[]) {
  return queryClient.getQueryData(key)
}

function isInvalidated(queryClient: QueryClient, key: readonly unknown[]) {
  return queryClient.getQueryState(key)?.isInvalidated === true
}

describe('applyEvent', () => {
  it('repository.added refreshes the repository list', async () => {
    const queryClient = createTestQueryClient()
    queryClient.setQueryData(REPOSITORIES, repositoriesCached([]))
    server.use(getListRepositoriesMockHandler([repositoryOut()]))
    watch(queryClient, getListRepositoriesQueryOptions())

    applyEvent(
      queryClient,
      event('repository.added', { repository_id: 'repo_1' }, { run_id: null }),
    )

    await vi.waitFor(() =>
      expect(dataOf(queryClient, REPOSITORIES)).toMatchObject({
        data: [{ id: 'repo_1' }],
      }),
    )
  })

  it('repository.removed drops the repository from the cache', () => {
    const queryClient = createTestQueryClient()
    queryClient.setQueryData(
      REPOSITORIES,
      repositoriesCached([repositoryOut()]),
    )
    queryClient.setQueryData(REPOSITORY, repositoryCached(repositoryOut()))
    queryClient.setQueryData(
      OTHER_REPOSITORY,
      repositoryCached(repositoryOut({ id: 'repo_2' })),
    )
    queryClient.setQueryData(REPO_1_RUNS, runsCached([runOut()]))
    queryClient.setQueryData(REPO_2_RUNS, runsCached([]))
    queryClient.setQueryData(RUNS, runsCached([runOut()]))
    queryClient.setQueryData(NULL_FILTER_RUNS, runsCached([runOut()]))

    applyEvent(
      queryClient,
      event(
        'repository.removed',
        { repository_id: 'repo_1' },
        { run_id: null },
      ),
    )

    expect(dataOf(queryClient, REPOSITORY)).toBeUndefined()
    expect(dataOf(queryClient, REPO_1_RUNS)).toBeUndefined()
    expect(dataOf(queryClient, OTHER_REPOSITORY)).toBeDefined()
    expect(dataOf(queryClient, REPO_2_RUNS)).toBeDefined()
    // What may still list the repository or its runs is stale: the repository list and the runs
    // lists of every repository (a null filter is no filter).
    expect(isInvalidated(queryClient, REPOSITORIES)).toBe(true)
    expect(isInvalidated(queryClient, RUNS)).toBe(true)
    expect(isInvalidated(queryClient, NULL_FILTER_RUNS)).toBe(true)
    // Another repository's runs, its own repository answer and its list are none of its business.
    expect(isInvalidated(queryClient, REPO_2_RUNS)).toBe(false)
    expect(isInvalidated(queryClient, OTHER_REPOSITORY)).toBe(false)
  })

  it('step.progress updates the cached runs and the repository’s last run', () => {
    const queryClient = createTestQueryClient()
    const other = runOut({ id: 'run_0', repository_id: 'repo_2' })
    queryClient.setQueryData(REPO_1_RUNS, runsCached([runOut()]))
    queryClient.setQueryData(RUNS, runsCached([runOut(), other]))
    queryClient.setQueryData(
      REPOSITORIES,
      repositoriesCached([repositoryOut()]),
    )
    queryClient.setQueryData(REPOSITORY, repositoryCached(repositoryOut()))

    // No handler is registered: a request here would fail the test as unhandled.
    applyEvent(queryClient, progress(5, 10))

    const hashStep = (run: RunOut) =>
      run.steps.find((step) => step.name === 'hash')
    const patched = { done: 5, total: 10, status: 'running' }
    const lists = [REPO_1_RUNS, RUNS].map(
      (key) => (dataOf(queryClient, key) as listRunsResponseSuccess).data,
    )
    expect(lists.map((runs) => hashStep(runs[0]))).toMatchObject([
      patched,
      patched,
    ])
    expect(lists[1][1]).toEqual(other)
    expect(
      hashStep(
        (dataOf(queryClient, REPOSITORIES) as listRepositoriesResponseSuccess)
          .data[0].last_run as RunOut,
      ),
    ).toMatchObject(patched)
    expect(
      hashStep(
        (dataOf(queryClient, REPOSITORY) as getRepositoryResponseSuccess).data
          .last_run as RunOut,
      ),
    ).toMatchObject(patched)
    // The answers keep their envelope.
    expect(dataOf(queryClient, REPO_1_RUNS)).toMatchObject({
      status: 200,
      headers,
    })
    expect(isInvalidated(queryClient, REPO_1_RUNS)).toBe(false)
  })

  it('step.progress patches a runs list whose repository filter is null', () => {
    const queryClient = createTestQueryClient()
    queryClient.setQueryData(NULL_FILTER_RUNS, runsCached([runOut()]))

    // No handler is registered: a request here would fail the test as unhandled.
    applyEvent(queryClient, progress(5, 10))

    expect(dataOf(queryClient, NULL_FILTER_RUNS)).toMatchObject({
      data: [{ steps: [{}, { done: 5 }, {}] }],
    })
  })

  it.each([
    {
      type: 'step.started',
      incoming: event('step.started', { step: 'list' }),
    },
    { type: 'step.progress', incoming: progress(5, 10) },
    {
      type: 'step.finished',
      incoming: event('step.finished', {
        step: 'hash',
        status: 'succeeded',
        error: null,
      }),
    },
  ])('$type marks a queued run running', ({ incoming }) => {
    const queryClient = createTestQueryClient()
    const queued = runOut({ status: 'queued', started_at: null })
    queryClient.setQueryData(REPO_1_RUNS, runsCached([queued]))
    queryClient.setQueryData(
      REPOSITORY,
      repositoryCached(repositoryOut({ last_run: queued })),
    )

    // run.started may be the event the page missed; a step that runs means the run does.
    applyEvent(queryClient, incoming)

    const expected = { status: 'running', started_at: AT }
    expect(dataOf(queryClient, REPO_1_RUNS)).toMatchObject({ data: [expected] })
    expect(dataOf(queryClient, REPOSITORY)).toMatchObject({
      data: { last_run: expected },
    })
  })

  describe('while an earlier request is on its way', () => {
    // The engine answered the first request before the event happened, the second after it.
    function answers(before: RunOut[], after: RunOut[]) {
      let release = () => {}
      const gate = new Promise<void>((resolve) => {
        release = resolve
      })
      const requests: number[] = []
      engineAnswers<RunOut[]>(getListRunsUrl(), async () => {
        requests.push(requests.length + 1)
        if (requests.length > 1) return after
        await gate
        return before
      })
      return { release, requests }
    }

    const finishedHash = (run: RunOut) => ({
      ...run,
      steps: run.steps.map((step) =>
        step.name === 'hash'
          ? { ...step, status: 'succeeded' as const, finished_at: AT }
          : step,
      ),
    })

    const finished = event('step.finished', {
      step: 'hash',
      status: 'succeeded',
      error: null,
    })

    // Each event with the run it finds in the cache, the run the engine answers once it has
    // happened, and what the page must show then.
    const pendingHash = runOut({
      steps: runOut().steps.map((step) =>
        step.name === 'hash'
          ? {
              ...step,
              status: 'pending' as const,
              done: null,
              total: null,
              started_at: null,
            }
          : step,
      ),
    })
    const events = [
      {
        type: 'run.started',
        incoming: event('run.started', {}),
        cached: runOut({ status: 'queued', started_at: null }),
        answered: runOut({ status: 'running', started_at: AT }),
        shown: { status: 'running' },
      },
      {
        type: 'step.started',
        incoming: event('step.started', { step: 'hash' }),
        cached: pendingHash,
        answered: runOut(),
        shown: { steps: [{}, { status: 'running' }, {}] },
      },
      {
        type: 'step.finished',
        incoming: finished,
        cached: runOut(),
        answered: finishedHash(runOut()),
        shown: { steps: [{}, { status: 'succeeded' }, {}] },
      },
      {
        type: 'run.finished',
        incoming: event('run.finished', {
          status: 'succeeded',
          tree_id: 'tre_1',
          error: null,
        }),
        cached: runOut(),
        answered: runOut({ status: 'succeeded', finished_at: AT }),
        shown: { status: 'succeeded' },
      },
    ]

    it.each(events)(
      'does not lose $type when the cache holds the run',
      async ({ incoming, cached, answered, shown }) => {
        const queryClient = createTestQueryClient()
        queryClient.setQueryData(REPO_1_RUNS, runsCached([cached]))
        const { release, requests } = answers([cached], [answered])
        watch(queryClient, getListRunsQueryOptions({ repository_id: 'repo_1' }))
        void queryClient.refetchQueries({ queryKey: REPO_1_RUNS })
        await vi.waitFor(() => expect(requests).toHaveLength(1))

        applyEvent(queryClient, incoming)
        release()

        // The answer on its way predates the event, so it must not be what the page ends up with.
        await vi.waitFor(() => expect(requests).toHaveLength(2))
        await vi.waitFor(() =>
          expect(queryClient.getQueryState(REPO_1_RUNS)?.fetchStatus).toBe(
            'idle',
          ),
        )
        expect(dataOf(queryClient, REPO_1_RUNS)).toMatchObject({
          data: [shown],
        })
      },
    )

    it.each(events)(
      'does not lose $type for a run the cache has not seen',
      async ({ incoming, answered, shown }) => {
        const queryClient = createTestQueryClient()
        queryClient.setQueryData(REPO_1_RUNS, runsCached([]))
        const { release, requests } = answers([], [answered])
        watch(queryClient, getListRunsQueryOptions({ repository_id: 'repo_1' }))
        void queryClient.refetchQueries({ queryKey: REPO_1_RUNS })
        await vi.waitFor(() => expect(requests).toHaveLength(1))

        applyEvent(queryClient, incoming)
        release()

        await vi.waitFor(() => expect(requests).toHaveLength(2))
        await vi.waitFor(() =>
          expect(dataOf(queryClient, REPO_1_RUNS)).toMatchObject({
            data: [shown],
          }),
        )
      },
    )

    // No component is showing the runs (it unmounted, or has not mounted yet), but a request for
    // them is still on its way, and its older answer would still overwrite the event.
    describe('and nothing is watching it', () => {
      async function startUnwatchedFetch(
        queryClient: QueryClient,
        params?: { repository_id: string },
      ) {
        // fetchQuery makes no observer, so the query stays inactive while it fetches. Restarting
        // it cancels this call, which then rejects: that is the point, not a failure.
        queryClient.fetchQuery(getListRunsQueryOptions(params)).catch(() => {})
        await vi.waitFor(() =>
          expect(
            queryClient.getQueryState(getListRunsQueryKey(params))?.fetchStatus,
          ).toBe('fetching'),
        )
      }

      // Delivers `deliver` while the first (older) answer is held, then lets it land. The key must
      // end up with the newer answer, which only a restarted request brings.
      async function expectNewerAnswerShown(
        key: QueryKey,
        params: { repository_id: string } | undefined,
        deliver: (queryClient: QueryClient) => void,
      ) {
        const queryClient = createTestQueryClient()
        // The cache already holds an answer: a query that never had one is not refetched at all.
        queryClient.setQueryData(key, runsCached([]))
        const { release, requests } = answers([], [finishedHash(runOut())])
        await startUnwatchedFetch(queryClient, params)
        await vi.waitFor(() => expect(requests).toHaveLength(1))

        deliver(queryClient)
        release()

        await vi.waitFor(() => expect(requests).toHaveLength(2))
        await vi.waitFor(() =>
          expect(dataOf(queryClient, key)).toMatchObject({
            data: [{ steps: [{}, { status: 'succeeded' }, {}] }],
          }),
        )
      }

      it('does not lose run.queued', async () => {
        await expectNewerAnswerShown(
          REPO_1_RUNS,
          { repository_id: 'repo_1' },
          (queryClient) =>
            applyEvent(queryClient, event('run.queued', { kind: 'scan' })),
        )
      })

      it('does not lose run.finished', async () => {
        await expectNewerAnswerShown(
          REPO_1_RUNS,
          { repository_id: 'repo_1' },
          (queryClient) =>
            applyEvent(
              queryClient,
              event('run.finished', {
                status: 'succeeded',
                tree_id: 'tre_1',
                error: null,
              }),
            ),
        )
      })

      it('does not lose repository.removed', async () => {
        await expectNewerAnswerShown(RUNS, undefined, (queryClient) =>
          applyEvent(
            queryClient,
            event(
              'repository.removed',
              { repository_id: 'repo_2' },
              { run_id: null, repository_id: 'repo_2' },
            ),
          ),
        )
      })

      it('does not lose run.finished for the repository list', async () => {
        const queryClient = createTestQueryClient()
        queryClient.setQueryData(REPOSITORIES, repositoriesCached([]))
        let release = () => {}
        const gate = new Promise<void>((resolve) => {
          release = resolve
        })
        let requests = 0
        engineAnswers<RepositoryOut[]>(getListRepositoriesUrl(), async () => {
          requests += 1
          if (requests > 1) return [repositoryOut()]
          await gate
          return []
        })
        queryClient
          .fetchQuery(getListRepositoriesQueryOptions())
          .catch(() => {})
        await vi.waitFor(() => expect(requests).toBe(1))

        applyEvent(
          queryClient,
          event('run.finished', {
            status: 'succeeded',
            tree_id: 'tre_1',
            error: null,
          }),
        )
        release()

        await vi.waitFor(() => expect(requests).toBe(2))
        await vi.waitFor(() =>
          expect(dataOf(queryClient, REPOSITORIES)).toMatchObject({
            data: [{ id: 'repo_1' }],
          }),
        )
      })

      it('does not lose repository.tree_changed', async () => {
        const queryClient = createTestQueryClient()
        queryClient.setQueryData(REPOSITORIES, repositoriesCached([]))
        let release = () => {}
        const gate = new Promise<void>((resolve) => {
          release = resolve
        })
        let requests = 0
        engineAnswers<RepositoryOut[]>(getListRepositoriesUrl(), async () => {
          requests += 1
          if (requests > 1) return [repositoryOut({ tree: null })]
          await gate
          return []
        })
        queryClient
          .fetchQuery(getListRepositoriesQueryOptions())
          .catch(() => {})
        await vi.waitFor(() => expect(requests).toBe(1))

        applyEvent(queryClient, treeChanged())
        release()

        await vi.waitFor(() => expect(requests).toBe(2))
        await vi.waitFor(() =>
          expect(dataOf(queryClient, REPOSITORIES)).toMatchObject({
            data: [{ id: 'repo_1' }],
          }),
        )
      })

      it('does not lose repository.tree_changed for the repository', async () => {
        const queryClient = createTestQueryClient()
        queryClient.setQueryData(
          REPOSITORY,
          repositoryCached(repositoryOut({ name: 'old' })),
        )
        let release = () => {}
        const gate = new Promise<void>((resolve) => {
          release = resolve
        })
        let requests = 0
        engineAnswers<RepositoryOut>(
          getGetRepositoryUrl('repo_1'),
          async () => {
            requests += 1
            if (requests > 1) return repositoryOut({ name: 'new' })
            await gate
            return repositoryOut({ name: 'old' })
          },
        )
        queryClient
          .fetchQuery(getGetRepositoryQueryOptions('repo_1'))
          .catch(() => {})
        await vi.waitFor(() => expect(requests).toBe(1))

        applyEvent(queryClient, treeChanged())
        release()

        await vi.waitFor(() => expect(requests).toBe(2))
        await vi.waitFor(() =>
          expect(dataOf(queryClient, REPOSITORY)).toMatchObject({
            data: { name: 'new' },
          }),
        )
      })

      it('does not lose what changed while the stream was down', async () => {
        await expectNewerAnswerShown(
          REPO_1_RUNS,
          { repository_id: 'repo_1' },
          refreshRepositoriesAndRuns,
        )
      })

      it('does not lose an event it patches into the cache', async () => {
        const queryClient = createTestQueryClient()
        queryClient.setQueryData(REPO_1_RUNS, runsCached([runOut()]))
        const { release, requests } = answers(
          [runOut()],
          [finishedHash(runOut())],
        )
        await startUnwatchedFetch(queryClient, { repository_id: 'repo_1' })
        await vi.waitFor(() => expect(requests).toHaveLength(1))

        applyEvent(queryClient, finished)
        release()

        await vi.waitFor(() => expect(requests).toHaveLength(2))
        await vi.waitFor(() =>
          expect(queryClient.getQueryState(REPO_1_RUNS)?.fetchStatus).toBe(
            'idle',
          ),
        )
        expect(dataOf(queryClient, REPO_1_RUNS)).toMatchObject({
          data: [{ steps: [{}, { status: 'succeeded' }, {}] }],
        })
      })

      it('does not lose an event for a run the cache has not seen', async () => {
        const queryClient = createTestQueryClient()
        queryClient.setQueryData(REPO_1_RUNS, runsCached([]))
        const { release, requests } = answers([], [finishedHash(runOut())])
        await startUnwatchedFetch(queryClient, { repository_id: 'repo_1' })
        await vi.waitFor(() => expect(requests).toHaveLength(1))

        applyEvent(queryClient, finished)
        release()

        await vi.waitFor(() => expect(requests).toHaveLength(2))
        await vi.waitFor(() =>
          expect(dataOf(queryClient, REPO_1_RUNS)).toMatchObject({
            data: [{ steps: [{}, { status: 'succeeded' }, {}] }],
          }),
        )
      })
    })

    it('leaves the request on its way alone for an event that changes nothing', async () => {
      const queryClient = createTestQueryClient()
      const done = runOut({ status: 'succeeded', finished_at: AT })
      queryClient.setQueryData(REPO_1_RUNS, runsCached([done]))
      const { release, requests } = answers([done], [done])
      watch(queryClient, getListRunsQueryOptions({ repository_id: 'repo_1' }))
      void queryClient.refetchQueries({ queryKey: REPO_1_RUNS })
      await vi.waitFor(() => expect(requests).toHaveLength(1))

      // The run has finished: a late step.finished for it is news to nobody.
      applyEvent(queryClient, finished)
      release()

      await vi.waitFor(() =>
        expect(queryClient.getQueryState(REPO_1_RUNS)?.fetchStatus).toBe(
          'idle',
        ),
      )
      expect(requests).toHaveLength(1)
    })

    it('leaves the request on its way alone for step.progress', async () => {
      const queryClient = createTestQueryClient()
      queryClient.setQueryData(REPO_1_RUNS, runsCached([]))
      const { release, requests } = answers([runOut()], [runOut()])
      watch(queryClient, getListRunsQueryOptions({ repository_id: 'repo_1' }))
      void queryClient.refetchQueries({ queryKey: REPO_1_RUNS })
      await vi.waitFor(() => expect(requests).toHaveLength(1))

      // Progress arrives several times a second; each one restarting the request would starve it.
      applyEvent(queryClient, progress(5, 10))
      applyEvent(queryClient, progress(6, 10))
      release()

      await vi.waitFor(() =>
        expect(dataOf(queryClient, REPO_1_RUNS)).toMatchObject({
          data: [{ id: 'run_1' }],
        }),
      )
      expect(requests).toHaveLength(1)
    })

    // The engine answers the repository list in time proportional to the repositories it holds, and
    // every repository's events invalidate it. An event that aborted the request on its way would
    // keep the list from ever landing while events keep coming, which is what a busy engine sends.
    it('lets the list on its way land while events for other repositories keep coming, then asks once more', async () => {
      const queryClient = createTestQueryClient()
      queryClient.setQueryData(
        REPOSITORIES,
        repositoriesCached([repositoryOut({ name: 'cached' })]),
      )
      const answering: ((list: RepositoryOut[]) => void)[] = []
      engineAnswers<RepositoryOut[]>(
        getListRepositoriesUrl(),
        () =>
          new Promise<RepositoryOut[]>((resolve) => answering.push(resolve)),
      )
      watch(queryClient, getListRepositoriesQueryOptions())
      void queryClient.refetchQueries({ queryKey: REPOSITORIES })
      await vi.waitFor(() => expect(answering).toHaveLength(1))

      const other = { repository_id: 'repo_2' }
      applyEvent(queryClient, event('run.queued', { kind: 'scan' }, other))
      applyEvent(
        queryClient,
        event('repository.tree_changed', TREE_CHANGED, other),
      )
      applyEvent(
        queryClient,
        event('repository.index_changed', INDEX_CHANGED, other),
      )
      answering[0]?.([repositoryOut({ name: 'first answer' })])

      // the answer on its way lands, though events came meanwhile
      await vi.waitFor(() =>
        expect(dataOf(queryClient, REPOSITORIES)).toMatchObject({
          data: [{ name: 'first answer' }],
        }),
      )
      // and it predates those events, so the engine is asked once more
      await vi.waitFor(() => expect(answering).toHaveLength(2))
      answering[1]?.([repositoryOut({ name: 'second answer' })])
      await vi.waitFor(() =>
        expect(dataOf(queryClient, REPOSITORIES)).toMatchObject({
          data: [{ name: 'second answer' }],
        }),
      )
      // three events made one more request, not three: nothing more is asked once it has landed
      await vi.waitFor(() =>
        expect(queryClient.getQueryState(REPOSITORIES)?.fetchStatus).toBe(
          'idle',
        ),
      )
      expect(answering).toHaveLength(2)
    })

    // The answer on its way predates the event too, and lands over what the event patched in. The
    // patch is applied to it again as it lands, so the page never goes back to the old step.
    it('keeps a patched step from going back when the older answer lands', async () => {
      const queryClient = createTestQueryClient()
      queryClient.setQueryData(REPO_1_RUNS, runsCached([runOut()]))
      const answering: ((runs: RunOut[]) => void)[] = []
      engineAnswers<RunOut[]>(
        getListRunsUrl(),
        () => new Promise<RunOut[]>((resolve) => answering.push(resolve)),
      )
      // what a component draws: the observer's result when React gets to read it (as `useQuery` does)
      const seen: RunOut[][] = []
      const observer = new QueryObserver(queryClient, {
        ...(getListRunsQueryOptions({
          repository_id: 'repo_1',
        }) as QueryObserverOptions),
        staleTime: Number.POSITIVE_INFINITY,
      })
      unwatch.push(
        observer.subscribe(
          notifyManager.batchCalls(() => {
            const { data } = observer.getCurrentResult()
            if (data !== undefined) {
              seen.push((data as listRunsResponseSuccess).data)
            }
          }),
        ),
      )
      const cachedRuns = () =>
        (dataOf(queryClient, REPO_1_RUNS) as listRunsResponseSuccess).data
      void queryClient.refetchQueries({ queryKey: REPO_1_RUNS })
      await vi.waitFor(() => expect(answering).toHaveLength(1))
      const hash = (runs: RunOut[]) =>
        runs[0]?.steps.find((step) => step.name === 'hash')?.status

      applyEvent(queryClient, finished)
      expect(hash(cachedRuns())).toBe('succeeded')
      seen.length = 0
      answering[0]?.([runOut()]) // asked before the step finished: it still reads running

      await vi.waitFor(() => expect(answering).toHaveLength(2))
      // the older answer landed, and the step reads succeeded before the newer one is released
      expect(hash(cachedRuns())).toBe('succeeded')
      expect(seen.map(hash)).not.toContain('running')
      answering[1]?.([finishedHash(runOut())])
      await vi.waitFor(() =>
        expect(queryClient.getQueryState(REPO_1_RUNS)?.fetchStatus).toBe(
          'idle',
        ),
      )
      expect(hash(cachedRuns())).toBe('succeeded')
    })

    // A query that is paused (offline, between two attempts) has not settled: it will answer, and
    // that answer predates the event as much as any other.
    it('asks again only after a paused request has answered', async () => {
      const queryClient = new TanstackQueryClient({
        defaultOptions: { queries: { retry: 1, retryDelay: 0 } },
      })
      queryClient.setQueryData(
        REPOSITORIES,
        repositoriesCached([repositoryOut({ name: 'cached' })]),
      )
      const attempts: {
        answer: (list: RepositoryOut[]) => void
        fail: () => void
      }[] = []
      engineAnswers<RepositoryOut[]>(
        getListRepositoriesUrl(),
        () =>
          new Promise<RepositoryOut[]>((resolve, reject) =>
            attempts.push({
              answer: resolve,
              fail: () => reject(new Error('the network went away')),
            }),
          ),
      )
      // a mounted client resumes a paused request when the network is back
      queryClient.mount()
      watch(queryClient, getListRepositoriesQueryOptions())
      void queryClient.refetchQueries({ queryKey: REPOSITORIES })
      await vi.waitFor(() => expect(attempts).toHaveLength(1))
      applyEvent(
        queryClient,
        event('repository.tree_changed', TREE_CHANGED, {
          repository_id: 'repo_2',
        }),
      )

      onlineManager.setOnline(false)
      try {
        attempts[0]?.fail()
        await vi.waitFor(() =>
          expect(queryClient.getQueryState(REPOSITORIES)?.fetchStatus).toBe(
            'paused',
          ),
        )
        onlineManager.setOnline(true)
        await vi.waitFor(() => expect(attempts).toHaveLength(2))
        attempts[1]?.answer([repositoryOut({ name: 'after the pause' })])

        // it predates the event: asked once more
        await vi.waitFor(() => expect(attempts).toHaveLength(3))
        attempts[2]?.answer([repositoryOut({ name: 'newest' })])
        await vi.waitFor(() =>
          expect(dataOf(queryClient, REPOSITORIES)).toMatchObject({
            data: [{ name: 'newest' }],
          }),
        )
      } finally {
        onlineManager.setOnline(true)
        queryClient.unmount()
      }
    })
  })

  it('step.progress refreshes the runs when the cache has not seen the run yet', async () => {
    const queryClient = createTestQueryClient()
    queryClient.setQueryData(REPO_1_RUNS, runsCached([]))
    server.use(getListRunsMockHandler([runOut()]))
    watch(queryClient, getListRunsQueryOptions({ repository_id: 'repo_1' }))

    applyEvent(queryClient, progress(5, 10))

    await vi.waitFor(() =>
      expect(dataOf(queryClient, REPO_1_RUNS)).toMatchObject({
        data: [{ id: 'run_1' }],
      }),
    )
  })

  it('step.progress refreshes the repository when its last run is another run', async () => {
    const queryClient = createTestQueryClient()
    const older = runOut({ id: 'run_0', status: 'succeeded' })
    queryClient.setQueryData(
      REPOSITORY,
      repositoryCached(repositoryOut({ last_run: older })),
    )
    server.use(getGetRepositoryMockHandler(repositoryOut()))
    watch(queryClient, getGetRepositoryQueryOptions('repo_1'))

    applyEvent(queryClient, progress(5, 10))

    await vi.waitFor(() =>
      expect(dataOf(queryClient, REPOSITORY)).toMatchObject({
        data: { last_run: { id: 'run_1' } },
      }),
    )
  })

  it('keeps a stale answer stale when it patches it', async () => {
    const queryClient = createTestQueryClient()
    queryClient.setQueryData(REPO_1_RUNS, runsCached([runOut()]), {
      updatedAt: 1_000,
    })
    await queryClient.invalidateQueries({ queryKey: REPO_1_RUNS })

    applyEvent(queryClient, progress(5, 10))

    // The patch carries one step's count, not the freshness of the whole answer.
    expect(queryClient.getQueryState(REPO_1_RUNS)).toMatchObject({
      dataUpdatedAt: 1_000,
      isInvalidated: true,
    })
    expect(dataOf(queryClient, REPO_1_RUNS)).toMatchObject({
      data: [{ steps: [{}, { done: 5 }, {}] }],
    })
  })

  it('step.progress never takes a step’s count backwards', () => {
    const queryClient = createTestQueryClient()
    const ahead = runOut()
    ahead.steps[1] = { ...ahead.steps[1], done: 8, total: 10 }
    queryClient.setQueryData(REPO_1_RUNS, runsCached([ahead]))

    applyEvent(queryClient, progress(5, 10))

    expect(dataOf(queryClient, REPO_1_RUNS)).toMatchObject({
      data: [{ steps: [{}, { done: 8 }, {}] }],
    })
  })

  it('leaves a run that already finished as it is', () => {
    const queryClient = createTestQueryClient()
    const finished = runOut({ status: 'succeeded', finished_at: AT })
    queryClient.setQueryData(REPO_1_RUNS, runsCached([finished]))

    applyEvent(queryClient, progress(5, 10))
    applyEvent(queryClient, event('run.started', {}))

    expect(
      (dataOf(queryClient, REPO_1_RUNS) as listRunsResponseSuccess).data,
    ).toEqual([finished])
  })

  it.each([
    {
      name: 'run.started marks the run running',
      cached: runOut({ status: 'queued', started_at: null }),
      incoming: event('run.started', {}),
      expected: { status: 'running', started_at: AT },
    },
    {
      name: 'step.started marks the step running',
      cached: runOut({
        steps: [
          {
            name: 'list',
            status: 'pending',
            done: null,
            total: null,
            started_at: null,
            finished_at: null,
            error: null,
          },
        ],
      }),
      incoming: event('step.started', { step: 'list' }),
      expected: { steps: [{ status: 'running', started_at: AT }] },
    },
    {
      name: 'step.finished records how the step ended',
      cached: runOut(),
      incoming: event('step.finished', {
        step: 'hash',
        status: 'failed',
        error: {
          type: 'folder-unreadable',
          detail: 'A subfolder cannot be listed',
        },
      }),
      expected: {
        steps: [
          {},
          {
            status: 'failed',
            finished_at: AT,
            error: {
              type: 'folder-unreadable',
              detail: 'A subfolder cannot be listed',
            },
          },
          {},
        ],
      },
    },
  ])('$name', ({ cached, incoming, expected }) => {
    const queryClient = createTestQueryClient()
    queryClient.setQueryData(REPO_1_RUNS, runsCached([cached]))
    queryClient.setQueryData(
      REPOSITORY,
      repositoryCached(repositoryOut({ last_run: cached })),
    )

    applyEvent(queryClient, incoming)

    expect(dataOf(queryClient, REPO_1_RUNS)).toMatchObject({ data: [expected] })
    expect(dataOf(queryClient, REPOSITORY)).toMatchObject({
      data: { last_run: expected },
    })
  })

  it('refreshes the runs when a step event names a step the cached run lacks', async () => {
    const queryClient = createTestQueryClient()
    queryClient.setQueryData(REPO_1_RUNS, runsCached([runOut({ steps: [] })]))
    server.use(getListRunsMockHandler([runOut()]))
    watch(queryClient, getListRunsQueryOptions({ repository_id: 'repo_1' }))

    applyEvent(queryClient, progress(5, 10))

    await vi.waitFor(() =>
      expect(dataOf(queryClient, REPO_1_RUNS)).toMatchObject({
        data: [{ steps: [{}, {}, {}] }],
      }),
    )
  })

  it('run.queued refreshes the repository and its runs', async () => {
    const queryClient = createTestQueryClient()
    const queued = runOut({ status: 'queued', started_at: null })
    queryClient.setQueryData(REPO_1_RUNS, runsCached([]))
    queryClient.setQueryData(
      REPOSITORY,
      repositoryCached(repositoryOut({ last_run: null })),
    )
    server.use(
      getListRunsMockHandler([queued]),
      getGetRepositoryMockHandler(repositoryOut({ last_run: queued })),
    )
    watch(queryClient, getListRunsQueryOptions({ repository_id: 'repo_1' }))
    watch(queryClient, getGetRepositoryQueryOptions('repo_1'))

    applyEvent(queryClient, event('run.queued', { kind: 'scan' }))

    await vi.waitFor(() => {
      expect(dataOf(queryClient, REPO_1_RUNS)).toMatchObject({
        data: [{ id: 'run_1' }],
      })
      expect(dataOf(queryClient, REPOSITORY)).toMatchObject({
        data: { last_run: { id: 'run_1', status: 'queued' } },
      })
    })
  })

  it('run.finished refreshes the repository and its runs', async () => {
    const queryClient = createTestQueryClient()
    const finished = runOut({
      status: 'succeeded',
      finished_at: AT,
      tree_id: 'tre_1',
    })
    const tree = treeFixture({ id: 'tre_1', file_count: 3, total_bytes: 42 })
    queryClient.setQueryData(REPO_1_RUNS, runsCached([runOut()]))
    queryClient.setQueryData(RUNS, runsCached([runOut()]))
    queryClient.setQueryData(REPOSITORY, repositoryCached(repositoryOut()))
    queryClient.setQueryData(
      REPOSITORIES,
      repositoriesCached([repositoryOut()]),
    )
    queryClient.setQueryData(
      OTHER_REPOSITORY,
      repositoryCached(repositoryOut({ id: 'repo_2' })),
    )
    server.use(
      getListRunsMockHandler([finished]),
      getGetRepositoryMockHandler(repositoryOut({ last_run: finished, tree })),
      getListRepositoriesMockHandler([
        repositoryOut({ last_run: finished, tree }),
      ]),
    )
    watch(queryClient, getListRunsQueryOptions({ repository_id: 'repo_1' }))
    watch(queryClient, getListRunsQueryOptions())
    watch(queryClient, getGetRepositoryQueryOptions('repo_1'))
    watch(queryClient, getListRepositoriesQueryOptions())

    applyEvent(
      queryClient,
      event('run.finished', {
        status: 'succeeded',
        tree_id: 'tre_1',
        error: null,
      }),
    )

    await vi.waitFor(() => {
      expect(dataOf(queryClient, REPO_1_RUNS)).toMatchObject({
        data: [{ status: 'succeeded' }],
      })
      expect(dataOf(queryClient, RUNS)).toMatchObject({
        data: [{ status: 'succeeded' }],
      })
      expect(dataOf(queryClient, REPOSITORY)).toMatchObject({
        data: { tree: { id: 'tre_1' }, last_run: { status: 'succeeded' } },
      })
      expect(dataOf(queryClient, REPOSITORIES)).toMatchObject({
        data: [{ tree: { id: 'tre_1' } }],
      })
    })
    // Another repository's queries are not its business.
    expect(isInvalidated(queryClient, OTHER_REPOSITORY)).toBe(false)
  })

  it('repository.tree_changed refreshes the repository and the list', async () => {
    const queryClient = createTestQueryClient()
    const changed = repositoryOut({
      last_run: null,
      observation: {
        id: 'obs_2',
        tree_id: 'tre_2',
        observed_at: AT,
        skipped: [],
        error: null,
      },
    })
    queryClient.setQueryData(
      REPOSITORY,
      repositoryCached(repositoryOut({ last_run: null })),
    )
    queryClient.setQueryData(
      REPOSITORIES,
      repositoriesCached([repositoryOut({ last_run: null })]),
    )
    queryClient.setQueryData(REPO_1_RUNS, runsCached([]))
    queryClient.setQueryData(
      OTHER_REPOSITORY,
      repositoryCached(repositoryOut({ id: 'repo_2' })),
    )
    server.use(
      getGetRepositoryMockHandler(changed),
      getListRepositoriesMockHandler([changed]),
    )
    watch(queryClient, getGetRepositoryQueryOptions('repo_1'))
    watch(queryClient, getListRepositoriesQueryOptions())

    applyEvent(queryClient, treeChanged())

    await vi.waitFor(() => {
      expect(dataOf(queryClient, REPOSITORY)).toMatchObject({
        data: { observation: { id: 'obs_2' } },
      })
      expect(dataOf(queryClient, REPOSITORIES)).toMatchObject({
        data: [{ observation: { id: 'obs_2' } }],
      })
    })
    // An automatic update is not a run: the runs, and other repositories, are none of its business.
    expect(isInvalidated(queryClient, REPO_1_RUNS)).toBe(false)
    expect(isInvalidated(queryClient, OTHER_REPOSITORY)).toBe(false)
  })
  it('repository.index_changed refreshes the repository and the list', async () => {
    const queryClient = createTestQueryClient()
    const indexed = repositoryOut({
      last_run: null,
      index: {
        ready: {
          tree_id: 'tre_2',
          indexed_at: AT,
          counts: {
            directories: 0,
            packages: 1,
            modules: 2,
            classes: 0,
            functions: 0,
            test_modules: 0,
          },
          fidelity: [],
        },
        last_failure: null,
      },
    })
    queryClient.setQueryData(
      REPOSITORY,
      repositoryCached(repositoryOut({ last_run: null })),
    )
    queryClient.setQueryData(
      REPOSITORIES,
      repositoriesCached([repositoryOut({ last_run: null })]),
    )
    queryClient.setQueryData(REPO_1_RUNS, runsCached([]))
    queryClient.setQueryData(
      OTHER_REPOSITORY,
      repositoryCached(repositoryOut({ id: 'repo_2' })),
    )
    server.use(
      getGetRepositoryMockHandler(indexed),
      getListRepositoriesMockHandler([indexed]),
    )
    watch(queryClient, getGetRepositoryQueryOptions('repo_1'))
    watch(queryClient, getListRepositoriesQueryOptions())

    applyEvent(queryClient, indexChanged())

    await vi.waitFor(() => {
      expect(dataOf(queryClient, REPOSITORY)).toMatchObject({
        data: { index: { ready: { tree_id: 'tre_2' } } },
      })
      expect(dataOf(queryClient, REPOSITORIES)).toMatchObject({
        data: [{ index: { ready: { tree_id: 'tre_2' } } }],
      })
    })
    // An index is not a run: the runs, and other repositories, are none of its business.
    expect(isInvalidated(queryClient, REPO_1_RUNS)).toBe(false)
    expect(isInvalidated(queryClient, OTHER_REPOSITORY)).toBe(false)
  })

  it('repository.index_changed never touches a tree query', () => {
    const queryClient = createTestQueryClient()
    const key = getGetCodeMapQueryKey('tre_2')
    queryClient.setQueryData(key, { data: {}, status: 200, headers })
    watch(queryClient, getGetCodeMapQueryOptions('tre_2'))

    applyEvent(queryClient, indexChanged())

    // a tree's map is immutable: an index changing is no reason to ask for one again
    expect(isInvalidated(queryClient, key)).toBe(false)
  })

  it('a reconnect never invalidates a tree query', () => {
    const queryClient = createTestQueryClient()
    const key = getGetCodeMapQueryKey('tre_2')
    queryClient.setQueryData(key, { data: {}, status: 200, headers })

    refreshRepositoriesAndRuns(queryClient)

    expect(isInvalidated(queryClient, key)).toBe(false)
  })

  it('does not lose repository.index_changed', async () => {
    const queryClient = createTestQueryClient()
    queryClient.setQueryData(
      REPOSITORY,
      repositoryCached(repositoryOut({ name: 'old' })),
    )
    let release = () => {}
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    let requests = 0
    engineAnswers<RepositoryOut>(getGetRepositoryUrl('repo_1'), async () => {
      requests += 1
      if (requests > 1) return repositoryOut({ name: 'new' })
      await gate
      return repositoryOut({ name: 'old' })
    })
    queryClient
      .fetchQuery(getGetRepositoryQueryOptions('repo_1'))
      .catch(() => {})
    await vi.waitFor(() => expect(requests).toBe(1))

    applyEvent(queryClient, indexChanged())
    release()

    await vi.waitFor(() => expect(requests).toBe(2))
    await vi.waitFor(() =>
      expect(dataOf(queryClient, REPOSITORY)).toMatchObject({
        data: { name: 'new' },
      }),
    )
  })

  it("repository.model_changed invalidates that repository's model", () => {
    const queryClient = createTestQueryClient()
    const mine = getGetModelQueryKey('repo_1', { tree: 'tre_2' })
    const other = getGetModelQueryKey('repo_2', { tree: 'tre_9' })
    const tree = getGetCodeMapQueryKey('tre_2')
    for (const key of [mine, other, tree]) {
      queryClient.setQueryData(key, { data: {}, status: 200, headers })
    }

    applyEvent(queryClient, modelChanged())

    expect(isInvalidated(queryClient, mine)).toBe(true)
    // another repository's model, and a tree's immutable map, are none of its business
    expect(isInvalidated(queryClient, other)).toBe(false)
    expect(isInvalidated(queryClient, tree)).toBe(false)
  })

  it('repository.model_changed asks again for a model on screen', async () => {
    const queryClient = createTestQueryClient()
    const key = getGetModelQueryKey('repo_1', { tree: 'tre_2' })
    queryClient.setQueryData(key, { data: pyDddModel, status: 200, headers })
    server.use(getGetModelMockHandler({ ...pyDddModel, revision_id: 'rev_2' }))
    watch(queryClient, getGetModelQueryOptions('repo_1', { tree: 'tre_2' }))

    applyEvent(queryClient, modelChanged())

    await vi.waitFor(() =>
      expect(dataOf(queryClient, key)).toMatchObject({
        data: { revision_id: 'rev_2' },
      }),
    )
  })
})
