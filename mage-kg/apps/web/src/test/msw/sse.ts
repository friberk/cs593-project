import { HttpResponse, http } from 'msw'
import type { RunEventOut } from '@/shared/api/generated/model'

const encoder = new TextEncoder()

/** One event as the engine writes it on `/api/events`: `id`, `event` and `data` lines. */
export function frame(event: { id: number; type: string }): string {
  return `id: ${event.id}\nevent: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`
}

/** A comment line, which is what the heartbeat and the first line of every connection are. */
export function comment(text: string): string {
  return `: ${text}\n\n`
}

/**
 * What one connection to the stream does: answer with an error status, never answer (`stall`, a
 * connection that hangs), or send `frames` and then end (a dropped connection) or, with `hold`,
 * stay open until the test drops it.
 */
export type Connection =
  | { refuse: number }
  | { stall: true }
  | { frames?: string[]; hold?: boolean }

export interface StreamRequest {
  /** When the request arrived, by `Date.now()` (a fake clock in tests that fake it). */
  at: number
  url: string
  lastEventId: string | null
  authorization: string | null
}

/**
 * `/api/events` as a script: the nth request is answered by the nth connection, and the last one
 * answers every request after it. `requests` records what the client sent. Like the engine, every
 * connection that opens starts with a comment: some browsers (and msw) resolve `fetch` only once
 * the body has sent its first bytes, which an idle stream would never do.
 */
export function eventStream(connections: Connection[]) {
  const requests: StreamRequest[] = []
  let open: ReadableStreamDefaultController<Uint8Array> | undefined

  const handler = http.get('*/api/events', ({ request }) => {
    const connection =
      connections[Math.min(requests.length, connections.length - 1)]
    requests.push({
      at: Date.now(),
      url: request.url,
      lastEventId: request.headers.get('last-event-id'),
      authorization: request.headers.get('authorization'),
    })
    if ('stall' in connection) {
      return new Promise<never>(() => {})
    }
    if ('refuse' in connection) {
      return HttpResponse.json(
        { detail: 'refused' },
        { status: connection.refuse },
      )
    }
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        open = controller
        controller.enqueue(encoder.encode(comment('connected')))
        for (const chunk of connection.frames ?? []) {
          controller.enqueue(encoder.encode(chunk))
        }
        if (!connection.hold) {
          controller.close()
          open = undefined
        }
      },
    })
    return new HttpResponse(body, {
      headers: { 'Content-Type': 'text/event-stream' },
    })
  })

  return {
    handler,
    requests,
    /** Writes raw text to the open connection. */
    push(text: string) {
      open?.enqueue(encoder.encode(text))
    },
  }
}

/**
 * The stream sends `events`, then ends (the connection drops and the client reconnects) unless
 * `keepOpen`, which leaves it open for the rest of the test.
 */
export function eventStreamHandler(
  events: RunEventOut[],
  { keepOpen = false }: { keepOpen?: boolean } = {},
) {
  return eventStream([{ frames: events.map(frame), hold: keepOpen }]).handler
}

/**
 * A stream that drops: the first connection sends `first` and ends, and every connection after it
 * sends `then` and stays open. (The engine would replay what a client missed; this does not.)
 */
export function droppingEventStreamHandler(
  first: RunEventOut[],
  then: RunEventOut[] = [],
) {
  return eventStream([
    { frames: first.map(frame) },
    { frames: then.map(frame), hold: true },
  ]).handler
}

/** A stream that opens and never sends an event: what a page sees while nothing is happening. */
export function idleEventStreamHandler() {
  return eventStream([{ hold: true }]).handler
}
