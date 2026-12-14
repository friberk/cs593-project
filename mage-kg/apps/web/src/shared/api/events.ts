import { createParser, type EventSourceMessage } from 'eventsource-parser'
import {
  type ApiPath,
  apiFetch,
  EngineUnavailableError,
  subscribeEngine,
} from './engine'
import type { RunEventOut } from './generated/model'

// The engine's event stream, `GET /api/events`. `EventSource` cannot send the Bearer header the
// desktop shell needs, so this reads it with `fetch` (through `apiFetch`, which knows where the
// engine is) and `eventsource-parser`, in the browser and in Tauri alike.

/**
 * Whether live updates are arriving: `connected` while a connection is open, `reconnecting` from
 * a drop until the next open, `offline` once three attempts in a row have failed or while the
 * engine is not running.
 */
export type EventStreamStatus = 'connected' | 'reconnecting' | 'offline'

export interface OpenEventStreamOptions {
  /** The last event the caller has already seen; sent as `Last-Event-ID` on the first connection. */
  lastEventId?: number
  /** Ends the stream: the connection closes, nothing more is delivered, and the promise resolves. */
  signal: AbortSignal
  onEvent(event: RunEventOut): void
  onStatus(status: EventStreamStatus): void
}

const PATH: ApiPath = '/api/events'
const FIRST_DELAY_MS = 1_000
const LONGEST_DELAY_MS = 15_000
const FAILED_ATTEMPTS_BEFORE_OFFLINE = 3

/**
 * Reads the stream until `signal` aborts, reconnecting after every drop or refusal from the last
 * event id it saw, backing off 1 s, 2 s, 4 s … up to 15 s. A change of engine connection (the
 * desktop shell restarted the engine) reconnects at once.
 */
export async function openEventStream({
  lastEventId,
  signal,
  onEvent,
  onStatus,
}: OpenEventStreamOptions): Promise<void> {
  let lastId = lastEventId
  let status: EventStreamStatus | undefined
  let failedAttempts = 0
  let delay = FIRST_DELAY_MS
  let connection: AbortController | undefined
  let engineChanged = false
  let wake: (() => void) | undefined

  function report(next: EventStreamStatus) {
    // An aborted stream says nothing more: the caller has moved on (its component is gone).
    if (signal.aborted || next === status) return
    status = next
    onStatus(next)
  }

  // Waits `ms`, or until the engine changes or `signal` aborts; without `ms`, only for those.
  function pause(ms?: number): Promise<void> {
    // An abort that has happened will not fire its listener again.
    if (signal.aborted) return Promise.resolve()
    return new Promise((resolve) => {
      const timer = ms === undefined ? undefined : setTimeout(done, ms)
      function done() {
        clearTimeout(timer)
        signal.removeEventListener('abort', done)
        wake = undefined
        resolve()
      }
      wake = done
      signal.addEventListener('abort', done, { once: true })
    })
  }

  function handle(message: EventSourceMessage) {
    // The id moves first: an event that cannot be read must not be asked for again.
    // Event ids are non-negative integers; an empty or other id leaves the last one as it was.
    if (message.id !== undefined && /^\d+$/.test(message.id)) {
      lastId = Number(message.id)
    }
    let event: RunEventOut
    try {
      // The engine's own document says what this is; nothing here checks it again.
      event = JSON.parse(message.data) as RunEventOut
    } catch {
      return // A frame that is not JSON is skipped, not retried.
    }
    onEvent(event)
  }

  // One connection, from the request to the server ending it. Throws when it cannot be opened or
  // breaks, and resolves when the server closes it.
  async function readOnce(current: AbortController) {
    const headers = new Headers({ Accept: 'text/event-stream' })
    if (lastId !== undefined) headers.set('Last-Event-ID', String(lastId))
    const response = await apiFetch(PATH, {
      headers,
      signal: current.signal,
      cache: 'no-store',
    })
    if (!response.ok || response.body === null) {
      // The answer is not read, so release its connection.
      await response.body?.cancel().catch(() => {})
      throw new Error(`The event stream answered ${response.status}`)
    }
    // The abort can be lost when it lands in the instant the answer is produced, and the answer
    // then resolves the fetch anyway: after an engine change it is the old engine's answer. It must
    // not open a connection nobody reads or report one; `current` is aborted by both.
    if (current.signal.aborted) {
      await response.body?.cancel().catch(() => {})
      return
    }
    failedAttempts = 0
    delay = FIRST_DELAY_MS
    report('connected')

    const parser = createParser({ onEvent: handle })
    // Streaming decode keeps a character split between two chunks whole.
    const decoder = new TextDecoder()
    const reader = response.body.getReader()
    // A body is not always tied to the signal (a mocked Response is not), so ending the connection
    // ends the read, and nothing arriving after it is delivered.
    const stop = () => void reader.cancel().catch(() => {})
    current.signal.addEventListener('abort', stop, { once: true })
    try {
      for (;;) {
        const { done, value } = await reader.read()
        if (done) return
        parser.feed(decoder.decode(value, { stream: true }))
      }
    } finally {
      current.signal.removeEventListener('abort', stop)
      await reader.cancel().catch(() => {})
    }
  }

  const unsubscribe = subscribeEngine(() => {
    engineChanged = true
    connection?.abort()
    wake?.()
  })
  try {
    while (!signal.aborted) {
      engineChanged = false
      const current = new AbortController()
      connection = current
      const stop = () => current.abort()
      signal.addEventListener('abort', stop, { once: true })
      try {
        await readOnce(current)
        report('reconnecting')
      } catch (error) {
        if (signal.aborted) break
        if (engineChanged) {
          // Whatever this attempt ended in (our own abort, or the shell's old answer arriving
          // late) says nothing about the new engine, which is tried next, at once.
          report('reconnecting')
        } else if (error instanceof EngineUnavailableError) {
          // Nothing to retry until the shell says the engine is back.
          report('offline')
          await pause()
          failedAttempts = 0
          delay = FIRST_DELAY_MS
          continue
        } else {
          failedAttempts += 1
          report(
            failedAttempts >= FAILED_ATTEMPTS_BEFORE_OFFLINE
              ? 'offline'
              : 'reconnecting',
          )
        }
      } finally {
        signal.removeEventListener('abort', stop)
        connection = undefined
      }

      if (!engineChanged) await pause(delay)
      if (engineChanged) {
        failedAttempts = 0
        delay = FIRST_DELAY_MS
      } else {
        delay = Math.min(delay * 2, LONGEST_DELAY_MS)
      }
    }
  } finally {
    unsubscribe()
  }
}
