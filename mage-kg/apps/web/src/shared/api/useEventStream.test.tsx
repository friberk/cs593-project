import { QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { elapse, until, useFakeClock } from '@/test/fakeClock'
import { server } from '@/test/msw/server'
import { eventStream, eventStreamHandler } from '@/test/msw/sse'
import { createTestQueryClient } from '@/test/queryClient'
import { hashingRun, progressEvent } from '@/test/repositories'
import { installTauri } from '@/test/tauri'
import {
  getGetRepositoryQueryKey,
  getListRepositoriesQueryKey,
} from './generated/endpoints/repositories/repositories'
import { getListRunsQueryKey } from './generated/endpoints/runs/runs'
import type { RunEventOut, RunOut } from './generated/model'
import {
  useEventStream,
  useEventStreamStatus,
  useEventStreamStore,
} from './useEventStream'

beforeEach(useFakeClock)
afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
})

const REPOSITORIES = getListRepositoriesQueryKey()
const REPOSITORY = getGetRepositoryQueryKey('repo_1')
const REPO_RUNS = getListRunsQueryKey({ repository_id: 'repo_1' })
const RUNS = getListRunsQueryKey()
// Not the engine's repositories or runs: a stream connection has no business with these.
const HEALTH = ['/api/health'] as const
const BROWSE = ['/api/browse', { path: '/work' }] as const
const ALL = [REPOSITORIES, REPOSITORY, REPO_RUNS, RUNS, HEALTH, BROWSE]

function Probe() {
  return <p>{useEventStream()}</p>
}

function Reader() {
  return <p>{useEventStreamStatus()}</p>
}

function renderProbe() {
  const queryClient = createTestQueryClient()
  render(
    <QueryClientProvider client={queryClient}>
      <Probe />
      <Reader />
    </QueryClientProvider>,
  )
  return queryClient
}

// The stream moves React state from outside React, so waiting happens inside act.
const settled = (condition: () => boolean, what: string) =>
  act(() => until(condition, what))

function freshlySeeded(queryClient: ReturnType<typeof createTestQueryClient>) {
  for (const key of ALL)
    queryClient.setQueryData(key, { data: [], status: 200 })
}

function invalidated(queryClient: ReturnType<typeof createTestQueryClient>) {
  return ALL.filter(
    (key) => queryClient.getQueryState(key)?.isInvalidated === true,
  )
}

describe('useEventStream', () => {
  it('invalidates repositories and runs on every connect', async () => {
    // Opens, ends at once (a drop), and opens again after the backoff.
    const stream = eventStream([{}, { hold: true }])
    server.use(stream.handler)
    const queryClient = createTestQueryClient()
    freshlySeeded(queryClient)
    render(
      <QueryClientProvider client={queryClient}>
        <Probe />
      </QueryClientProvider>,
    )

    await settled(() => stream.requests.length === 1, 'the first connection')
    await settled(
      () => invalidated(queryClient).length > 0,
      'the first refresh',
    )
    expect(invalidated(queryClient)).toEqual([
      REPOSITORIES,
      REPOSITORY,
      REPO_RUNS,
      RUNS,
    ])

    freshlySeeded(queryClient)
    await act(() => elapse(1_000))
    await settled(() => stream.requests.length === 2, 'the reconnection')
    await settled(
      () => invalidated(queryClient).length > 0,
      'the second refresh',
    )

    expect(stream.requests.map((r) => r.lastEventId)).toEqual([null, null])
    expect(invalidated(queryClient)).toEqual([
      REPOSITORIES,
      REPOSITORY,
      REPO_RUNS,
      RUNS,
    ])
  })

  it('exposes the stream status', async () => {
    const stream = eventStream([{}, { hold: true }])
    server.use(stream.handler)
    const seen: string[] = []
    const stop = useEventStreamStore.subscribe((state) =>
      seen.push(state.status),
    )
    renderProbe()
    // Before the first connection, live updates are not arriving.
    expect(screen.getAllByText('reconnecting')).toHaveLength(2)

    await settled(() => seen.includes('reconnecting'), 'the drop')
    await act(() => elapse(1_000))
    await settled(() => stream.requests.length === 2, 'the reconnection')
    await settled(() => seen.length >= 3, 'the second connection')
    stop()

    expect(seen).toEqual(['connected', 'reconnecting', 'connected'])
    expect(screen.getAllByText('connected')).toHaveLength(2)
  })

  it('says offline while the engine is not running, and connected once it is', async () => {
    const shell = installTauri({
      connection: { state: 'starting', url: null, token: null, reason: null },
    })
    server.use(eventStream([{ hold: true }]).handler)
    renderProbe()

    await settled(
      () => screen.queryAllByText('offline').length === 2,
      'the offline status',
    )
    await act(() =>
      shell.changeEngine({
        state: 'running',
        url: 'http://127.0.0.1:4321',
        token: 'token',
        reason: null,
      }),
    )
    await settled(
      () => screen.queryAllByText('connected').length === 2,
      'the connected status',
    )
  })

  describe('folding events', () => {
    const run = hashingRun(1, 10, { id: 'run_1', repository_id: 'repo_1' })

    const progress = (id: number, done: number): RunEventOut =>
      progressEvent(id, 'hash', done, 10, {
        run_id: 'run_1',
        repository_id: 'repo_1',
      })

    // Renders the hook over a cache that holds the run, and reports what the stream did.
    function renderOverRun() {
      const queryClient = createTestQueryClient()
      queryClient.setQueryData(REPO_RUNS, { data: [run], status: 200 })
      const statuses: string[] = []
      const stop = useEventStreamStore.subscribe((state) =>
        statuses.push(state.status),
      )
      render(
        <QueryClientProvider client={queryClient}>
          <Probe />
        </QueryClientProvider>,
      )
      const done = () =>
        (queryClient.getQueryData(REPO_RUNS) as { data: RunOut[] }).data[0]
          .steps[1].done
      return { statuses, done, stop }
    }

    it('folds streamed events into the cache', async () => {
      server.use(eventStreamHandler([progress(7, 6)], { keepOpen: true }))
      const { done, stop } = renderOverRun()

      await settled(() => done() === 6, 'the progress to reach the cache')
      stop()
    })

    it('keeps the connection when an event cannot be folded in', async () => {
      const error = vi.spyOn(console, 'error').mockImplementation(() => {})
      // A step.progress without its payload: the engine's document says it is always there.
      const malformed = {
        id: 7,
        type: 'step.progress',
        run_id: 'run_1',
        repository_id: 'repo_1',
        at: '2026-10-28T12:00:05Z',
      } as unknown as RunEventOut
      server.use(
        eventStreamHandler([malformed, progress(8, 6)], { keepOpen: true }),
      )
      const { statuses, done, stop } = renderOverRun()

      await settled(() => done() === 6, 'the event after the malformed one')
      stop()

      // A bad event is a bug to report, not a broken connection to retry.
      expect(statuses).toEqual(['connected'])
      expect(error).toHaveBeenCalledTimes(1)
      expect(error.mock.calls[0]?.[0]).toMatch(/event 7/)
    })

    it('ignores an event type it does not know', async () => {
      const error = vi.spyOn(console, 'error').mockImplementation(() => {})
      const future = {
        id: 7,
        type: 'tree.pruned',
        run_id: null,
        repository_id: 'repo_1',
        payload: {},
        at: '2026-10-28T12:00:05Z',
      } as unknown as RunEventOut
      server.use(
        eventStreamHandler([future, progress(8, 6)], { keepOpen: true }),
      )
      const { statuses, done, stop } = renderOverRun()

      await settled(() => done() === 6, 'the event after the unknown one')
      stop()

      expect(statuses).toEqual(['connected'])
      expect(error).not.toHaveBeenCalled()
    })
  })

  it('leaves the status as the unmount reset it when its answer comes after', async () => {
    // msw can answer a request in the instant the abort lands, and the answer then resolves the
    // fetch anyway. The status is app-wide, so a page that is gone must not set it for the next.
    let answer = (_response: Response) => {}
    const late = new Promise<Response>((resolve) => {
      answer = resolve
    })
    const fetched = vi.spyOn(globalThis, 'fetch').mockReturnValueOnce(late)
    const { unmount } = render(
      <QueryClientProvider client={createTestQueryClient()}>
        <Probe />
      </QueryClientProvider>,
    )
    await settled(() => fetched.mock.calls.length === 1, 'the request')

    unmount()
    // An open stream: nothing ends it, so a status it set would stay.
    answer(
      new Response(new ReadableStream(), {
        headers: { 'Content-Type': 'text/event-stream' },
      }),
    )
    await act(() => elapse(2_000))

    expect(useEventStreamStore.getState().status).toBe('reconnecting')
  })

  describe('mounting', () => {
    it('is quiet when mounted once', async () => {
      const error = vi.spyOn(console, 'error').mockImplementation(() => {})
      renderProbe()
      await settled(
        () => useEventStreamStore.getState().status === 'connected',
        'connected',
      )

      expect(error).not.toHaveBeenCalled()
    })

    it('logs an error when a second event stream is mounted', () => {
      const error = vi.spyOn(console, 'error').mockImplementation(() => {})
      render(
        <QueryClientProvider client={createTestQueryClient()}>
          <Probe />
          <Probe />
        </QueryClientProvider>,
      )

      expect(error).toHaveBeenCalledTimes(1)
      expect(error.mock.calls[0]?.[0]).toMatch(/useEventStream.*once/)
    })
  })
})
