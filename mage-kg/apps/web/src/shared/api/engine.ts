import { invoke, isTauri } from '@tauri-apps/api/core'
import { listen } from '@tauri-apps/api/event'

// Where the engine is and whether it can be called. The UI runs in two places:
// - inside the Tauri window, whose shell supervises the engine and hands over its URL and token;
// - in a browser, served by the engine itself, so every request is same-origin and a session
//   cookie authenticates it.

export type EngineState = 'starting' | 'running' | 'failed'

export interface EngineConnection {
  state: EngineState
  url: string | null
  token: string | null
  reason: string | null
}

export class EngineUnavailableError extends Error {
  readonly connection: EngineConnection

  constructor(connection: EngineConnection) {
    super(
      connection.reason ??
        (connection.state === 'starting'
          ? 'The engine is starting'
          : 'The engine is not running'),
    )
    this.name = 'EngineUnavailableError'
    this.connection = connection
  }
}

export type ApiPath = `/api/${string}`

const ENGINE_COMMAND = 'engine_connection'
const ENGINE_EVENT = 'engine://state'

const BROWSER_CONNECTION: EngineConnection = {
  state: 'running',
  url: '',
  token: null,
  reason: null,
}

// The shell's answer, kept until it announces a change. Dropped on every `engine://state` event.
let cached: Promise<EngineConnection> | null = null

function failed(error: unknown): EngineConnection {
  // Tauri rejects an invoke with the error as a plain string.
  const reason = error instanceof Error ? error.message : String(error)
  return { state: 'failed', url: null, token: null, reason }
}

export function dropEngineCache(): void {
  cached = null
}

// The cached connection is dropped by `engine://state` while a subscriber is mounted (see
// `useEngineConnection`), and the app always mounts one.
export function getEngine(): Promise<EngineConnection> {
  if (!isTauri()) return Promise.resolve(BROWSER_CONNECTION)
  cached ??= invoke<EngineConnection>(ENGINE_COMMAND).catch(failed)
  return cached
}

// A request that got its connection before an engine event may still go to the old URL. It fails
// or is answered by the old engine, and the next poll recovers.
export async function apiFetch(
  path: ApiPath,
  init?: RequestInit,
): Promise<Response> {
  const connection = await getEngine()
  if (!isTauri()) {
    return fetch(path, { ...init, credentials: 'same-origin' })
  }
  if (connection.state !== 'running' || connection.url === null) {
    throw new EngineUnavailableError(connection)
  }
  const headers = new Headers(init?.headers)
  if (connection.token !== null) {
    headers.set('Authorization', `Bearer ${connection.token}`)
  }
  return fetch(connection.url + path, { ...init, headers })
}

/** Calls `listener` whenever the shell reports a new engine state. Returns the unsubscribe. */
export function subscribeEngine(listener: () => void): () => void {
  if (!isTauri()) return () => {}
  let subscribed = true
  // Detaching is asynchronous, so an event can still arrive between unsubscribing and it.
  const subscription = listen(ENGINE_EVENT, () => {
    if (!subscribed) return
    dropEngineCache()
    listener()
  }).catch(() => () => {}) // A shell that refuses events leaves nothing to detach.
  return () => {
    subscribed = false
    // The shell may already be gone when the page detaches; there is nothing left to undo then.
    void subscription.then((unlisten) => unlisten()).catch(() => {})
  }
}
