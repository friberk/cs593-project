import { spawn } from 'node:child_process'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import {
  createServer as createHttpServer,
  type IncomingHttpHeaders,
  type Server,
} from 'node:http'
import type { AddressInfo } from 'node:net'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createServer, type ViteDevServer } from 'vite'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { devServer, type EngineTarget, readDiscoveryFile } from './devServer.ts'

const TOKEN = 'engine-token-for-tests-0000000000000000'

interface Seen {
  url: string
  headers: IncomingHttpHeaders
}

// A stand-in for the MAGE engine: records what reaches it and answers JSON.
async function startFakeEngine() {
  const seen: Seen[] = []
  const engine: Server = createHttpServer((req, res) => {
    seen.push({ url: req.url ?? '', headers: req.headers })
    res.setHeader('content-type', 'application/json')
    res.end(JSON.stringify({ status: 'ok' }))
  })
  await new Promise<void>((resolve) => engine.listen(0, '127.0.0.1', resolve))
  const { port } = engine.address() as AddressInfo
  return { seen, port, url: `http://127.0.0.1:${port}`, engine }
}

const open: { close: () => unknown }[] = []

// A real Vite dev server running the options under test, on a free port.
async function startVite(
  env: Record<string, string | undefined>,
  read: (path: string | undefined) => EngineTarget | null,
) {
  const vite: ViteDevServer = await createServer({
    configFile: false,
    logLevel: 'silent',
    server: { ...devServer(env, read), port: 0, host: '127.0.0.1', ws: false },
  })
  await vite.listen()
  open.push(vite)
  const address = vite.httpServer?.address()
  if (!address || typeof address === 'string') throw new Error('no vite port')
  const { port } = address
  return `http://127.0.0.1:${port}`
}

afterEach(async () => {
  await Promise.all(open.splice(0).map((closable) => closable.close()))
})

describe('devServer', () => {
  it('uses MAGE_WEB_PORT with a strict port', () => {
    const options = devServer({ MAGE_WEB_PORT: '5199' })

    expect(options.port).toBe(5199)
    expect(options.strictPort).toBe(true)
  })

  it('defaults to port 5173', () => {
    expect(devServer({}).port).toBe(5173)
  })

  it('proxies /api to the engine in the discovery file with its token', async () => {
    const fake = await startFakeEngine()
    open.push(fake.engine)
    const asked: (string | undefined)[] = []
    const base = await startVite(
      { MAGE_ENGINE_DISCOVERY: '/tmp/engine.json' },
      (path) => {
        asked.push(path)
        return { url: fake.url, token: TOKEN }
      },
    )

    const response = await fetch(`${base}/api/health`)

    expect(response.status).toBe(200)
    expect(await response.json()).toEqual({ status: 'ok' })
    expect(asked).toContain('/tmp/engine.json')
    expect(fake.seen).toHaveLength(1)
    expect(fake.seen[0].url).toBe('/api/health')
    expect(fake.seen[0].headers.authorization).toBe(`Bearer ${TOKEN}`)
    // The engine only accepts its own address in Host, not the dev server's.
    expect(fake.seen[0].headers.host).toBe(`127.0.0.1:${fake.port}`)
  })

  it('rereads the discovery file after an engine restart', async () => {
    const first = await startFakeEngine()
    const second = await startFakeEngine()
    open.push(first.engine, second.engine)
    let current: EngineTarget = { url: first.url, token: 'first-token' }
    const base = await startVite({}, () => current)

    await fetch(`${base}/api/health`)
    current = { url: second.url, token: 'second-token' }
    await fetch(`${base}/api/health`)

    expect(first.seen.map((s) => s.headers.authorization)).toEqual([
      'Bearer first-token',
    ])
    expect(second.seen.map((s) => s.headers.authorization)).toEqual([
      'Bearer second-token',
    ])
  })

  it('answers 502 when no engine is running', async () => {
    const base = await startVite({}, () => null)

    const response = await fetch(`${base}/api/health`)

    expect(response.status).toBe(502)
    expect(response.headers.get('content-type')).toContain('application/json')
    expect(await response.json()).toEqual({ detail: 'MAGE engine not running' })
  })

  it('never sends the token to the browser', async () => {
    const fake = await startFakeEngine()
    open.push(fake.engine)
    const base = await startVite({}, () => ({ url: fake.url, token: TOKEN }))

    const response = await fetch(`${base}/api/health`)

    const wire =
      [...response.headers].flat().join('\n') + (await response.text())
    expect(wire).not.toContain(TOKEN)
  })

  it('replaces an Authorization header sent by the client with the engine token', async () => {
    const fake = await startFakeEngine()
    open.push(fake.engine)
    const base = await startVite({}, () => ({ url: fake.url, token: TOKEN }))

    await fetch(`${base}/api/health`, {
      headers: { authorization: 'Bearer chosen-by-the-page' },
    })

    expect(fake.seen[0].headers.authorization).toBe(`Bearer ${TOKEN}`)
  })

  describe('refuses to act for another website', () => {
    const refused = { detail: 'Cross-site request refused' }

    async function expectRefused(headers: Record<string, string>) {
      const fake = await startFakeEngine()
      open.push(fake.engine)
      const base = await startVite({ MAGE_WEB_PORT: '5173' }, () => ({
        url: fake.url,
        token: TOKEN,
      }))

      const response = await fetch(`${base}/api/health`, { headers })

      expect(response.status).toBe(403)
      expect(await response.json()).toEqual(refused)
      expect(fake.seen).toEqual([])
    }

    it('when Sec-Fetch-Site says cross-site', () =>
      expectRefused({ 'sec-fetch-site': 'cross-site' }))

    it('when Sec-Fetch-Site says same-site', () =>
      expectRefused({ 'sec-fetch-site': 'same-site' }))

    it('when the Origin is another site', () =>
      expectRefused({ origin: 'https://example.com' }))

    it('when the Origin is the dev server on another port', () =>
      expectRefused({ origin: 'http://localhost:5174' }))

    it.each([
      ['localhost', 'http://localhost:5173'],
      ['127.0.0.1', 'http://127.0.0.1:5173'],
    ])('but lets the dev server page through (%s)', async (_name, origin) => {
      const fake = await startFakeEngine()
      open.push(fake.engine)
      const base = await startVite({ MAGE_WEB_PORT: '5173' }, () => ({
        url: fake.url,
        token: TOKEN,
      }))

      const response = await fetch(`${base}/api/health`, {
        headers: { 'sec-fetch-site': 'same-origin', origin },
      })

      expect(response.status).toBe(200)
      expect(fake.seen).toHaveLength(1)
    })
  })

  it('answers 502 when the engine in the discovery file is not answering', async () => {
    const closed = await startFakeEngine()
    await new Promise((resolve) => closed.engine.close(resolve))
    const base = await startVite({}, () => ({ url: closed.url, token: TOKEN }))

    const response = await fetch(`${base}/api/health`)

    expect(response.status).toBe(502)
    expect(response.headers.get('content-type')).toContain('application/json')
    expect(await response.json()).toEqual({ detail: 'MAGE engine not running' })
  })

  it('leaves other paths to the dev server', async () => {
    const fake = await startFakeEngine()
    open.push(fake.engine)
    const base = await startVite({}, () => ({ url: fake.url, token: TOKEN }))

    await fetch(`${base}/not-the-api`)

    expect(fake.seen).toEqual([])
  })
})

describe('readDiscoveryFile', () => {
  let dir: string
  beforeEach(() => {
    dir = mkdtempSync(join(tmpdir(), 'mage-discovery-'))
  })
  afterEach(() => rmSync(dir, { recursive: true, force: true }))

  function write(contents: unknown) {
    const path = join(dir, 'engine.json')
    writeFileSync(
      path,
      typeof contents === 'string' ? contents : JSON.stringify(contents),
    )
    return path
  }

  it('gives the url and token of a live engine', () => {
    const path = write({
      url: 'http://127.0.0.1:4000',
      port: 4000,
      token: TOKEN,
      pid: process.pid,
    })

    expect(readDiscoveryFile(path)).toEqual({
      url: 'http://127.0.0.1:4000',
      token: TOKEN,
    })
  })

  // The token goes only to http://127.0.0.1:<port>, on the file's own port, as in the shell and
  // the engine's own reader.
  it.each([
    'http://localhost:4000',
    'http://10.0.0.5:4000',
    'https://127.0.0.1:4000',
    'http://127.0.0.1:4000/',
    'http://127.0.0.1:4001',
  ])('gives null for %s, which is not loopback on port 4000', (url) => {
    const path = write({ url, port: 4000, token: TOKEN, pid: process.pid })

    expect(readDiscoveryFile(path)).toBeNull()
  })

  it('gives null for a file without a port', () => {
    const path = write({
      url: 'http://127.0.0.1:4000',
      token: TOKEN,
      pid: process.pid,
    })

    expect(readDiscoveryFile(path)).toBeNull()
  })

  it('gives null without a path or a file', () => {
    expect(readDiscoveryFile(undefined)).toBeNull()
    expect(readDiscoveryFile(join(dir, 'missing.json'))).toBeNull()
  })

  it('gives null for a file that is not a discovery document', () => {
    expect(readDiscoveryFile(write('{not json'))).toBeNull()
    expect(readDiscoveryFile(write({ url: 'http://127.0.0.1:1' }))).toBeNull()
  })

  it('gives null when the engine process has exited', async () => {
    const child = spawn(process.execPath, ['-e', ''])
    await new Promise((resolve) => child.once('exit', resolve))
    const path = write({
      url: 'http://127.0.0.1:4000',
      port: 4000,
      token: TOKEN,
      pid: child.pid,
    })

    expect(readDiscoveryFile(path)).toBeNull()
  })
})
