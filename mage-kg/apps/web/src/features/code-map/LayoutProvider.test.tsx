import { render } from '@testing-library/react'
import { StrictMode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { LayoutProvider, useLayoutEngine } from './LayoutProvider'
import { createSyncLayout } from './layout/syncLayout'
import type {
  LayoutEngine,
  LayoutRequest,
  LayoutResponse,
} from './layout/types'

function Probe({ onEngine }: { onEngine: (engine: LayoutEngine) => void }) {
  onEngine(useLayoutEngine())
  return null
}

/** A `Worker` that answers every request with an empty layout and keeps count of itself. */
class FakeWorker {
  static all: FakeWorker[] = []
  terminated = false
  posted: LayoutRequest[] = []
  private listeners: ((event: MessageEvent<LayoutResponse>) => void)[] = []

  url: URL
  options: WorkerOptions

  constructor(url: URL, options: WorkerOptions) {
    this.url = url
    this.options = options
    FakeWorker.all.push(this)
  }

  addEventListener(
    type: string,
    listener: (event: MessageEvent<LayoutResponse>) => void,
  ) {
    if (type === 'message') this.listeners.push(listener)
  }

  postMessage(request: LayoutRequest) {
    this.posted.push(request)
    const result = {
      positions: new Map(),
      sizes: new Map(),
      memory: {
        sizes: new Map(),
        parents: new Map(),
        expansions: new Map(),
      },
    }
    queueMicrotask(() => {
      for (const listener of this.listeners) {
        listener({
          data: { id: request.id, result },
        } as unknown as MessageEvent<LayoutResponse>)
      }
    })
  }

  terminate() {
    this.terminated = true
  }
}

const NOTHING = { nodes: [], edges: [], previous: new Map() }

afterEach(() => {
  FakeWorker.all = []
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('the layout provider', () => {
  it('hands the engine it was given to what it wraps', () => {
    const given = createSyncLayout()
    let seen: LayoutEngine | undefined

    render(
      <LayoutProvider engine={given}>
        <Probe onEngine={(engine) => (seen = engine)} />
      </LayoutProvider>,
    )

    expect(seen).toBe(given)
  })

  it('defers to an engine provided above it', async () => {
    vi.stubGlobal('Worker', FakeWorker)
    const above = createSyncLayout()
    let seen: LayoutEngine | undefined

    render(
      <LayoutProvider engine={above}>
        <LayoutProvider>
          <Probe onEngine={(engine) => (seen = engine)} />
        </LayoutProvider>
      </LayoutProvider>,
    )

    expect(seen).toBe(above)
    expect(FakeWorker.all).toHaveLength(0)
  })

  it('starts no worker until a layout is asked for', async () => {
    vi.stubGlobal('Worker', FakeWorker)
    let engine: LayoutEngine | undefined
    render(
      <LayoutProvider>
        <Probe onEngine={(found) => (engine = found)} />
      </LayoutProvider>,
    )
    expect(FakeWorker.all).toHaveLength(0)

    await engine?.layout(NOTHING)

    expect(FakeWorker.all).toHaveLength(1)
    expect(FakeWorker.all[0]?.options).toEqual({ type: 'module' })
  })

  it('stops its worker when it goes away', async () => {
    vi.stubGlobal('Worker', FakeWorker)
    let engine: LayoutEngine | undefined
    const { unmount } = render(
      <LayoutProvider>
        <Probe onEngine={(found) => (engine = found)} />
      </LayoutProvider>,
    )
    await engine?.layout(NOTHING)

    unmount()

    expect(FakeWorker.all.map((worker) => worker.terminated)).toEqual([true])
  })

  it('still lays out after React strict mode mounts it twice', async () => {
    vi.stubGlobal('Worker', FakeWorker)
    let engine: LayoutEngine | undefined
    render(
      <StrictMode>
        <LayoutProvider>
          <Probe onEngine={(found) => (engine = found)} />
        </LayoutProvider>
      </StrictMode>,
    )

    await expect(engine?.layout(NOTHING)).resolves.toBeDefined()

    expect(FakeWorker.all.filter((worker) => !worker.terminated)).toHaveLength(
      1,
    )
  })

  it('says so when a canvas is drawn outside it', () => {
    vi.spyOn(console, 'error').mockImplementation(() => {})

    expect(() => render(<Probe onEngine={() => {}} />)).toThrow(
      'useLayoutEngine must be used inside a LayoutProvider',
    )
  })
})
