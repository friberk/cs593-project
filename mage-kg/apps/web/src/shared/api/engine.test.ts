import { HttpResponse, http } from 'msw'
import { describe, expect, it } from 'vitest'
import { server } from '@/test/msw/server'
import { installTauri } from '@/test/tauri'
import {
  apiFetch,
  type EngineConnection,
  EngineUnavailableError,
  getEngine,
  subscribeEngine,
} from './engine'

const running: EngineConnection = {
  state: 'running',
  url: 'http://127.0.0.1:4321',
  token: 'secret-token',
  reason: null,
}

const starting: EngineConnection = {
  state: 'starting',
  url: null,
  token: null,
  reason: null,
}

interface SeenRequest {
  url: string
  authorization: string | null
  credentials: RequestCredentials
}

// Answers /api/ping on any origin and records what each request carried.
function recordPings() {
  const seen: SeenRequest[] = []
  server.use(
    http.get(/\/api\/ping$/, ({ request }) => {
      seen.push({
        url: request.url,
        authorization: request.headers.get('authorization'),
        credentials: request.credentials,
      })
      return HttpResponse.json({})
    }),
  )
  return seen
}

describe('engine connection', () => {
  it('uses same-origin requests with credentials in the browser', async () => {
    const seen = recordPings()

    await apiFetch('/api/ping')

    expect(seen).toHaveLength(1)
    expect(new URL(seen[0].url).pathname).toBe('/api/ping')
    expect(seen[0].authorization).toBeNull()
    expect(seen[0].credentials).toBe('same-origin')
  })

  it('resolves a running connection without IPC in the browser', async () => {
    expect(await getEngine()).toEqual({
      state: 'running',
      url: '',
      token: null,
      reason: null,
    })
  })

  it('calls the engine URL with the bearer token inside Tauri', async () => {
    installTauri({ connection: running })
    const seen = recordPings()

    await apiFetch('/api/ping', { headers: { Accept: 'application/json' } })

    expect(seen.map((s) => [s.url, s.authorization])).toEqual([
      ['http://127.0.0.1:4321/api/ping', 'Bearer secret-token'],
    ])
  })

  it('refuses API calls while the engine is starting', async () => {
    installTauri({ connection: starting })

    await expect(apiFetch('/api/ping')).rejects.toBeInstanceOf(
      EngineUnavailableError,
    )
    await expect(apiFetch('/api/ping')).rejects.toMatchObject({
      connection: starting,
    })
  })

  it('reports failed when the engine_connection command is missing', async () => {
    installTauri({ connection: 'missing' })

    expect(await getEngine()).toEqual({
      state: 'failed',
      url: null,
      token: null,
      reason: 'Command engine_connection not found',
    })
  })

  it('uses the new port and token after an engine state event', async () => {
    const shell = installTauri({ connection: running })
    const seen = recordPings()
    const notified: string[] = []
    const unsubscribe = subscribeEngine(() => notified.push('changed'))
    await apiFetch('/api/ping')

    await shell.changeEngine({
      state: 'running',
      url: 'http://127.0.0.1:5555',
      token: 'second-token',
      reason: null,
    })
    await apiFetch('/api/ping')
    unsubscribe()

    expect(seen.map((s) => [s.url, s.authorization])).toEqual([
      ['http://127.0.0.1:4321/api/ping', 'Bearer secret-token'],
      ['http://127.0.0.1:5555/api/ping', 'Bearer second-token'],
    ])
    expect(notified).toEqual(['changed'])
  })

  it('asks the shell once while the connection is unchanged', async () => {
    const shell = installTauri({ connection: running })
    recordPings()

    await apiFetch('/api/ping')
    await apiFetch('/api/ping')

    expect(
      shell.commands.filter((c) => c === 'engine_connection'),
    ).toHaveLength(1)
  })

  it('stops notifying after unsubscribing', async () => {
    const shell = installTauri({ connection: running })
    const notified: string[] = []
    const unsubscribe = subscribeEngine(() => notified.push('changed'))
    unsubscribe()

    await shell.changeEngine(starting)

    expect(notified).toEqual([])
  })

  it('survives a shell that refuses the event subscription', async () => {
    installTauri({ connection: running, events: false })

    const unsubscribe = subscribeEngine(() => {})
    unsubscribe()

    // Vitest fails the run on an unhandled rejection, so a leaked listen() error shows up there;
    // one macrotask lets any such rejection surface before the test ends.
    await new Promise((resolve) => setTimeout(resolve, 0))
  })

  it('does nothing to subscribe in the browser', () => {
    const notified: string[] = []
    const unsubscribe = subscribeEngine(() => notified.push('changed'))
    expect(notified).toEqual([])
    expect(() => unsubscribe()).not.toThrow()
  })
})
