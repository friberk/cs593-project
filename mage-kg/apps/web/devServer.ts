import { readFileSync } from 'node:fs'
import type { IncomingMessage, ServerResponse } from 'node:http'
import type { ServerOptions } from 'vite'

/** Where the running engine listens, and the token it requires. */
export type EngineTarget = { url: string; token: string }

type ReadDiscovery = (path: string | undefined) => EngineTarget | null

// `kill(pid, 0)` sends nothing; it only reports whether the process exists. EPERM means it exists
// but belongs to someone else.
function isAlive(pid: number): boolean {
  try {
    process.kill(pid, 0)
    return true
  } catch (error) {
    return (error as NodeJS.ErrnoException).code === 'EPERM'
  }
}

/**
 * The engine described by a discovery file (`engine.json`), or null when there is no file, it is
 * not a discovery document, its url is not exactly `http://127.0.0.1:<port>` on the file's own
 * port (the token must never leave loopback, as in the shell and the engine), or its process has
 * exited (an engine that crashed leaves it behind).
 */
export const readDiscoveryFile: ReadDiscovery = (path) => {
  if (!path) return null
  try {
    const { url, port, token, pid } = JSON.parse(readFileSync(path, 'utf8'))
    const valid =
      Number.isInteger(port) &&
      url === `http://127.0.0.1:${port}` &&
      typeof token === 'string' &&
      Number.isInteger(pid)
    return valid && isAlive(pid) ? { url, token } : null
  } catch {
    return null
  }
}

function refuse(res: ServerResponse, status: number, detail: string) {
  res.writeHead(status, { 'content-type': 'application/json' })
  res.end(JSON.stringify({ detail }))
}

// The proxy gives every request the engine's token, so the engine's own check of where a request
// came from (it applies to cookie requests only) cannot protect it here. Refuse what a browser
// says is another site: by Fetch Metadata, and by an Origin other than this dev server's.
function isFromAnotherSite(req: IncomingMessage, port: number): boolean {
  const site = req.headers['sec-fetch-site']
  if (site === 'cross-site' || site === 'same-site') return true
  const { origin } = req.headers
  return (
    origin !== undefined &&
    origin !== `http://localhost:${port}` &&
    origin !== `http://127.0.0.1:${port}`
  )
}

/**
 * Dev-server options from the environment.
 *
 * - `MAGE_WEB_PORT` (default 5173): the port, which must be free (`strictPort`). The engine allows
 *   this origin in dev (CORS) and the Tauri dev window loads it.
 * - `MAGE_ENGINE_DISCOVERY`: the engine's discovery file. `/api` is proxied to the engine in it,
 *   and the file is read again on every request, so an engine that restarts on a new port or with
 *   a new token is followed. The token is added here, on the server, and never reaches the
 *   browser. With no running engine, `/api` answers 502. A request that a browser reports as
 *   coming from another site is refused with 403, so a web page cannot drive the engine through
 *   this proxy.
 */
export function devServer(
  env: Record<string, string | undefined>,
  read: ReadDiscovery = readDiscoveryFile,
): ServerOptions {
  const engines = new WeakMap<IncomingMessage, EngineTarget>()
  // The options object the proxy itself reads. vite hands `bypass` a copy, so a target set there
  // would be ignored; `configure` receives the live one.
  let live: { target?: unknown } = {}
  const port = Number(env.MAGE_WEB_PORT ?? 5173)
  return {
    port,
    strictPort: true,
    proxy: {
      '/api': {
        // Replaced for each request in `bypass`; vite's proxy needs one to start.
        target: 'http://127.0.0.1',
        // The engine accepts only its own address in Host.
        changeOrigin: true,
        bypass(req, res) {
          // A string hands the request on; vite sees the ended response and stops.
          if (res && isFromAnotherSite(req, port)) {
            refuse(res, 403, 'Cross-site request refused')
            return req.url
          }
          const engine = read(env.MAGE_ENGINE_DISCOVERY)
          if (!engine) {
            if (res) refuse(res, 502, 'MAGE engine not running')
            return req.url
          }
          engines.set(req, engine)
          live.target = engine.url
          return undefined
        },
        configure(proxy, options) {
          live = options
          // The engine's file is fresh but it does not answer (it is starting, or just died).
          proxy.on('error', (_error, _req, res) => {
            if ('writeHead' in res && !res.headersSent) {
              refuse(res, 502, 'MAGE engine not running')
            }
          })
          proxy.on('proxyReq', (proxyReq, req) => {
            const engine = engines.get(req)
            if (engine)
              proxyReq.setHeader('authorization', `Bearer ${engine.token}`)
          })
        },
      },
    },
  }
}
