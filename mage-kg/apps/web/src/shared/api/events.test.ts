import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { elapse, until, useFakeClock } from '@/test/fakeClock'
import { server } from '@/test/msw/server'
import { type Connection, comment, eventStream, frame } from '@/test/msw/sse'
import { runQueuedEvent } from '@/test/repositories'
import { installTauri } from '@/test/tauri'
import { type EventStreamStatus, openEventStream } from './events'
import type { RunEventOut } from './generated/model'

const queued = (id: number): RunEventOut =>
  runQueuedEvent(id, { run_id: `run_${id}`, repository_id: 'repo_1' })

const running = {
  state: 'running',
  url: 'http://127.0.0.1:4321',
  token: 'first-token',
  reason: null,
} as const

beforeEach(useFakeClock)
afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
})

// How far past its backoff a request may arrive: the ticks the response and the request take.
const SLACK_MS = 100

function gapsBetween(requests: { at: number }[]) {
  return requests.slice(1).map((request, i) => request.at - requests[i].at)
}

function expectGaps(requests: { at: number }[], expected: number[]) {
  const gaps = gapsBetween(requests)
  expect(gaps).toHaveLength(expected.length)
  gaps.forEach((gap, i) => {
    expect(gap).toBeGreaterThanOrEqual(expected[i])
    expect(gap).toBeLessThan(expected[i] + SLACK_MS)
  })
}

// Runs the clock up to just before the client's next scheduled attempt, then ticks until it comes.
async function waitForAttempt(run: { requests: unknown[] }, backoffMs: number) {
  const before = run.requests.length
  await vi.advanceTimersByTimeAsync(backoffMs - SLACK_MS / 2)
  await until(
    () => run.requests.length === before + 1,
    `an attempt after ${backoffMs} ms`,
  )
}

function start(
  connections: Connection[],
  options: { lastEventId?: number } = {},
) {
  const stream = eventStream(connections)
  server.use(stream.handler)
  const abort = new AbortController()
  const events: RunEventOut[] = []
  const statuses: EventStreamStatus[] = []
  const done = openEventStream({
    lastEventId: options.lastEventId,
    signal: abort.signal,
    onEvent: (event) => events.push(event),
    onStatus: (status) => statuses.push(status),
  })
  return { ...stream, abort, events, statuses, done }
}

describe('openEventStream', () => {
  it('parses events and tracks the last id', async () => {
    const run = start(
      [{ frames: [frame(queued(6)), frame(queued(7))] }, { hold: true }],
      { lastEventId: 5 },
    )

    await until(() => run.events.length === 2, 'two events')
    await waitForAttempt(run, 1_000)

    expect(run.events).toEqual([queued(6), queued(7)])
    expect(run.requests.map((r) => r.lastEventId)).toEqual(['5', '7'])
    run.abort.abort()
    await run.done
  })

  it('ignores heartbeat comments', async () => {
    const run = start([
      {
        frames: [
          comment('connected'),
          frame(queued(1)),
          comment('heartbeat'),
          frame(queued(2)),
        ],
        hold: true,
      },
    ])

    await until(() => run.events.length === 2, 'both events')

    expect(run.events).toEqual([queued(1), queued(2)])
    run.abort.abort()
    await run.done
  })

  it('skips a frame whose data is not JSON and goes on after it', async () => {
    const run = start([
      {
        frames: [
          'id: 1\nevent: run.queued\ndata: not json\n\n',
          frame(queued(2)),
        ],
      },
      { hold: true },
    ])

    await until(() => run.events.length === 1, 'the second event')
    await waitForAttempt(run, 1_000)

    expect(run.events).toEqual([queued(2)])
    expect(run.requests[1]?.lastEventId).toBe('2')
    run.abort.abort()
    await run.done
  })

  it('keeps the last id when a frame carries an empty one', async () => {
    const run = start([
      {
        frames: [
          frame(queued(1)),
          'id:\nevent: run.queued\ndata: {"id":2,"type":"run.queued","payload":{}}\n\n',
        ],
      },
      { hold: true },
    ])

    await until(() => run.events.length === 2, 'both events')
    await waitForAttempt(run, 1_000)

    expect(run.requests.map((r) => r.lastEventId)).toEqual([null, '1'])
    run.abort.abort()
    await run.done
  })

  it('connects without Last-Event-ID the first time', async () => {
    const run = start([{ hold: true }])

    await until(() => run.requests.length === 1, 'the first request')

    expect(run.requests[0]?.lastEventId).toBeNull()
    run.abort.abort()
    await run.done
  })

  it('reconnects with Last-Event-ID after the stream drops', async () => {
    const run = start([
      { frames: [frame(queued(1)), frame(queued(2))] },
      { frames: [frame(queued(3))], hold: true },
    ])

    await until(() => run.events.length === 2, 'the first two events')
    await waitForAttempt(run, 1_000)
    await until(() => run.events.length === 3, 'the event after the reconnect')

    expect(run.requests.map((r) => r.lastEventId)).toEqual([null, '2'])
    expect(run.events.map((e) => e.id)).toEqual([1, 2, 3])
    run.abort.abort()
    await run.done
  })

  it('does not deliver a frame the drop cut off, and gets it again from the replay', async () => {
    const run = start([
      {
        frames: [frame(queued(1)), 'id: 2\nevent: run.queued\ndata: {"id":2,'],
      },
      { frames: [frame(queued(2))], hold: true },
    ])

    await until(() => run.events.length === 1, 'the first event')
    await waitForAttempt(run, 1_000)
    await until(() => run.events.length === 2, 'the replayed event')

    expect(run.requests.map((r) => r.lastEventId)).toEqual([null, '1'])
    expect(run.events.map((e) => e.id)).toEqual([1, 2])
    run.abort.abort()
    await run.done
  })

  it('backs off between reconnects up to fifteen seconds', async () => {
    const run = start([{ refuse: 503 }])
    await until(() => run.requests.length === 1, 'the first attempt')

    for (const backoff of [1_000, 2_000, 4_000, 8_000, 15_000, 15_000]) {
      await waitForAttempt(run, backoff)
    }

    expectGaps(run.requests, [1_000, 2_000, 4_000, 8_000, 15_000, 15_000])
    run.abort.abort()
    await run.done
  })

  it('starts the backoff over once a connection opens', async () => {
    const run = start([
      { refuse: 503 },
      { refuse: 503 },
      { frames: [frame(queued(1))] },
      { refuse: 503 },
    ])
    await until(() => run.requests.length === 1, 'the first attempt')
    await waitForAttempt(run, 1_000)
    await waitForAttempt(run, 2_000)
    await until(() => run.events.length === 1, 'the event')

    await waitForAttempt(run, 1_000)

    expectGaps(run.requests, [1_000, 2_000, 1_000])
    run.abort.abort()
    await run.done
  })

  it('reconnects at once when the engine connection changes', async () => {
    const shell = installTauri({ connection: running })
    const run = start([{ hold: true }])
    await until(() => run.requests.length === 1, 'the first request')

    await shell.changeEngine({
      ...running,
      url: 'http://127.0.0.1:5555',
      token: 'second-token',
    })
    await until(
      () => run.requests.length === 2,
      'the request to the new engine',
    )

    expect(run.requests.map((r) => [r.url, r.authorization])).toEqual([
      ['http://127.0.0.1:4321/api/events', 'Bearer first-token'],
      ['http://127.0.0.1:5555/api/events', 'Bearer second-token'],
    ])
    expect(gapsBetween(run.requests)[0]).toBeLessThan(SLACK_MS)
    run.abort.abort()
    await run.done
  })

  it('reconnects at once when the engine connection changes during a backoff wait', async () => {
    const shell = installTauri({ connection: running })
    const run = start([{ refuse: 503 }, { hold: true }])
    await until(() => run.requests.length === 1, 'the first attempt')
    await elapse(10)

    await shell.changeEngine({ ...running, token: 'second-token' })
    await until(() => run.requests.length === 2, 'the attempt after the change')

    expect(run.requests[1]?.authorization).toBe('Bearer second-token')
    expect(gapsBetween(run.requests)[0]).toBeLessThan(SLACK_MS)
    run.abort.abort()
    await run.done
  })

  it('reconnects when the shell answers late with the state from before an engine change', async () => {
    const shell = installTauri({
      connection: { state: 'starting', url: null, token: null, reason: null },
      holdFirstAnswer: true,
    })
    const run = start([{ hold: true }])
    // The first question to the shell is in flight, and the stream is subscribed to its events.
    await elapse(10)

    await shell.changeEngine(running)
    shell.releaseFirstAnswer() // "starting": true when it was asked, stale now
    await until(
      () => run.requests.length === 1,
      'the request to the running engine',
    )
    await until(() => run.statuses.at(-1) === 'connected', 'connected')

    expect(run.requests.map((r) => r.url)).toEqual([
      'http://127.0.0.1:4321/api/events',
    ])
    expect(run.statuses).toEqual(['reconnecting', 'connected'])
    run.abort.abort()
    await run.done
  })

  it('does not report offline when an engine change aborts the third attempt', async () => {
    const shell = installTauri({ connection: running })
    const run = start([
      { refuse: 503 },
      { refuse: 503 },
      { stall: true },
      { hold: true },
    ])
    await until(() => run.requests.length === 1, 'the first attempt')
    await waitForAttempt(run, 1_000)
    await waitForAttempt(run, 2_000)
    expect(run.statuses).toEqual(['reconnecting'])

    // The third attempt hangs; the shell restarts the engine under it.
    await shell.changeEngine({ ...running, token: 'second-token' })
    await until(() => run.statuses.at(-1) === 'connected', 'connected')

    expect(run.statuses).toEqual(['reconnecting', 'connected'])
    run.abort.abort()
    await run.done
  })

  it('reports reconnecting, then offline, then connected again', async () => {
    const run = start([
      { frames: [frame(queued(1))] },
      { refuse: 503 },
      { refuse: 503 },
      { refuse: 503 },
      { hold: true },
    ])
    await until(() => run.statuses.length === 2, 'the drop')
    expect(run.statuses).toEqual(['connected', 'reconnecting'])

    // Two failed attempts are still reconnecting.
    await waitForAttempt(run, 1_000)
    await waitForAttempt(run, 2_000)
    await elapse(10)
    expect(run.statuses).toEqual(['connected', 'reconnecting'])

    // The third in a row is offline, and it keeps trying.
    await waitForAttempt(run, 4_000)
    await until(() => run.statuses.at(-1) === 'offline', 'offline')
    await waitForAttempt(run, 8_000)
    await until(() => run.statuses.at(-1) === 'connected', 'connected again')

    expect(run.statuses).toEqual([
      'connected',
      'reconnecting',
      'offline',
      'connected',
    ])
    run.abort.abort()
    await run.done
  })

  it('reports offline while the engine connection is not running, and connects once it is', async () => {
    const shell = installTauri({
      connection: { state: 'starting', url: null, token: null, reason: null },
    })
    const run = start([{ hold: true }])

    await until(() => run.statuses.length === 1, 'the offline report')
    await elapse(60_000)
    expect(run.statuses).toEqual(['offline'])
    expect(run.requests).toHaveLength(0)

    await shell.changeEngine(running)
    await until(() => run.statuses.at(-1) === 'connected', 'connected')

    expect(run.statuses).toEqual(['offline', 'connected'])
    expect(run.requests.map((r) => r.url)).toEqual([
      'http://127.0.0.1:4321/api/events',
    ])
    run.abort.abort()
    await run.done
  })

  it('stops when aborted', async () => {
    const run = start([{ frames: [frame(queued(1))], hold: true }])
    await until(() => run.events.length === 1, 'the first event')
    const reported = run.statuses.length

    run.abort.abort()
    await run.done
    run.push(frame(queued(2)))
    await elapse(60_000)

    expect(run.events.map((e) => e.id)).toEqual([1])
    expect(run.requests).toHaveLength(1)
    expect(run.statuses).toHaveLength(reported)
  })

  it('reports and delivers nothing from an answer that arrives after it was aborted', async () => {
    // msw can answer a request in the instant an abort lands (see vitestErrors.ts); the abort is
    // then lost and the answer resolves the fetch anyway. `fetch` is the boundary this stands in for.
    let answer = (_response: Response) => {}
    const late = new Promise<Response>((resolve) => {
      answer = resolve
    })
    const fetched = vi.spyOn(globalThis, 'fetch').mockReturnValueOnce(late)
    const events: RunEventOut[] = []
    const statuses: EventStreamStatus[] = []
    const abort = new AbortController()
    const done = openEventStream({
      signal: abort.signal,
      onEvent: (event) => events.push(event),
      onStatus: (status) => statuses.push(status),
    })
    await until(() => fetched.mock.calls.length === 1, 'the request')

    abort.abort()
    answer(
      new Response(frame(queued(1)), {
        headers: { 'Content-Type': 'text/event-stream' },
      }),
    )
    await elapse(2_000)
    await done
    fetched.mockRestore()

    expect(statuses).toEqual([])
    expect(events).toEqual([])
  })

  it('delivers nothing that arrives on an open connection after it was aborted', async () => {
    // A body that is not tied to the signal (msw's mocked Response is not) keeps delivering after
    // the abort unless the stream stops reading it.
    let push = (_text: string) => {}
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        push = (text) => {
          try {
            controller.enqueue(new TextEncoder().encode(text))
          } catch {
            // A body that was cancelled refuses it, which is the point.
          }
        }
      },
    })
    const fetched = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(body, {
        headers: { 'Content-Type': 'text/event-stream' },
      }),
    )
    const events: RunEventOut[] = []
    const statuses: EventStreamStatus[] = []
    const abort = new AbortController()
    const done = openEventStream({
      signal: abort.signal,
      onEvent: (event) => events.push(event),
      onStatus: (status) => statuses.push(status),
    })
    await until(() => statuses.includes('connected'), 'the connection')

    abort.abort()
    push(frame(queued(1)))
    await elapse(2_000)
    fetched.mockRestore()

    expect(events).toEqual([])
    await done
  })

  it('reads nothing from the old engine when its answer comes after an engine change, and reconnects at once', async () => {
    const shell = installTauri({ connection: running })
    const stream = eventStream([{ hold: true }])
    server.use(stream.handler)
    // The old engine answers late, after the shell has moved on and the abort was lost.
    let answer = (_response: Response) => {}
    const late = new Promise<Response>((resolve) => {
      answer = resolve
    })
    const fetched = vi.spyOn(globalThis, 'fetch').mockReturnValueOnce(late)
    const events: RunEventOut[] = []
    const statuses: EventStreamStatus[] = []
    const abort = new AbortController()
    const done = openEventStream({
      signal: abort.signal,
      onEvent: (event) => events.push(event),
      onStatus: (status) => statuses.push(status),
    })
    await until(() => fetched.mock.calls.length === 1, 'the first request')

    await shell.changeEngine({ ...running, token: 'second-token' })
    answer(
      new Response(new ReadableStream({ start: () => {} }), {
        headers: { 'Content-Type': 'text/event-stream' },
      }),
    )
    await until(
      () => stream.requests.length === 1,
      'the request to the new engine',
    )
    await until(() => statuses.includes('connected'), 'the new connection')

    expect(stream.requests[0]?.authorization).toBe('Bearer second-token')
    expect(statuses).toEqual(['reconnecting', 'connected'])
    abort.abort()
    await elapse(2_000)
    await done
    fetched.mockRestore()
    expect(events).toEqual([])
  })

  it('ends at once, not after a backoff, when the abort came before the connection ended', async () => {
    // The abort was lost on its way (see above), so the loop meets it only once the connection is
    // over. The next attempt is never made, so there is nothing to wait out.
    let answer = (_response: Response) => {}
    const late = new Promise<Response>((resolve) => {
      answer = resolve
    })
    const fetched = vi.spyOn(globalThis, 'fetch').mockReturnValueOnce(late)
    const abort = new AbortController()
    let ended = false
    void openEventStream({
      signal: abort.signal,
      onEvent: () => {},
      onStatus: () => {},
    }).then(() => {
      ended = true
    })
    await until(() => fetched.mock.calls.length === 1, 'the request')

    const before = Date.now()
    abort.abort()
    answer(new Response(new ReadableStream()))
    await until(() => ended, 'the end')
    fetched.mockRestore()

    expect(Date.now() - before).toBeLessThan(1_000)
  })

  it('stops waiting to reconnect when aborted', async () => {
    const run = start([{ refuse: 503 }])
    await until(() => run.requests.length === 1, 'the first attempt')

    run.abort.abort()
    await run.done
    await elapse(60_000)

    expect(run.requests).toHaveLength(1)
  })

  it('does not connect at all when it starts aborted', async () => {
    const stream = eventStream([{ hold: true }])
    server.use(stream.handler)
    const abort = new AbortController()
    abort.abort()

    await openEventStream({
      signal: abort.signal,
      onEvent: () => {},
      onStatus: () => {},
    })
    await elapse(1_000)

    expect(stream.requests).toHaveLength(0)
  })
})
