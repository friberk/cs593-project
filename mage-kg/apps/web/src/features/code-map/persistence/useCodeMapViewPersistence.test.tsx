import { QueryClientProvider } from '@tanstack/react-query'
import { act, render, renderHook, screen } from '@testing-library/react'
import { HttpResponse, http } from 'msw'
import { type ReactNode, useEffect } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  getGetCodeMapViewMockHandler,
  getGetCodeMapViewMockHandler204,
  getSaveCodeMapViewMockHandler,
  getSaveCodeMapViewMockHandler404,
  getSaveCodeMapViewMockHandler413,
  getSaveCodeMapViewMockHandler422,
} from '@/shared/api/generated/endpoints/repositories/repositories.msw'
import type { CodeMapViewDocument } from '@/shared/api/generated/model'
import { createQueryClient } from '@/shared/api/queryClient'
import { useEventStreamStore } from '@/shared/api/useEventStream'
import { useFakeClock } from '@/test/fakeClock'
import { server } from '@/test/msw/server'
import { createTestQueryClient } from '@/test/queryClient'
import { NOT_FOUND_PROBLEM, problemFixture } from '@/test/repositories'
import type { LayoutMemory } from '../layout/types'
import {
  selectLayout,
  selectPins,
  selectView,
  useCodeMapStore,
} from '../useCodeMapStore'
import {
  RETRY_DELAY_MS,
  useCodeMapViewPersistence,
  useCodeMapViewReady,
} from './useCodeMapViewPersistence'
import { type CodeMapViewV1, VIEW_DOCUMENT_MAX_BYTES } from './viewDocument'

const VIEW_URL = '*/api/repositories/:repositoryId/code-map-view'

const memory: LayoutMemory = {
  sizes: new Map([['py:mod:shop.a', { width: 176, height: 40 }]]),
  parents: new Map([['py:mod:shop.a', 'py:pkg:shop']]),
  expansions: new Map(),
}

/** A view the engine has kept: package shop open, module a dragged inside it. */
const savedDocument: CodeMapViewV1 = {
  version: 1,
  expanded: ['py:pkg:shop'],
  showTests: false,
  hiddenKinds: [],
  positions: { 'py:mod:shop.a': [300, 32], 'py:pkg:shop': [0, 0] },
  memory: {
    sizes: { 'py:mod:shop.a': [176, 40] },
    parents: { 'py:mod:shop.a': 'py:pkg:shop' },
    expansions: {},
  },
  pins: { 'py:mod:shop.a': { parent: 'py:pkg:shop', at: [300, 32] } },
  viewport: { x: -40, y: 12, zoom: 0.85 },
}

const store = () => useCodeMapStore.getState()

function macrotask() {
  return new Promise<void>((resolve) => {
    const { port1, port2 } = new MessageChannel()
    port1.onmessage = () => {
      port1.close()
      resolve()
    }
    port2.postMessage(null)
  })
}

/**
 * Lets the requests under way, and what answers them, run: a few milliseconds of time, one at a
 * time, each with a real macrotask for the I/O under it (see `src/test/fakeClock.ts`). The checks
 * on when a save is sent count the PUTs the moment the page makes them (`puts`), before this runs.
 */
async function settleIO(turns = 30) {
  for (let turn = 0; turn < turns; turn += 1) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1)
      await macrotask()
    })
  }
}

/** Lets exactly `ms` of time go by. */
async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
}

/** Lets `ms` of time go by, then what that set off. */
async function wait(ms: number) {
  await advance(ms)
  await settleIO()
}

async function until(condition: () => boolean, what: string) {
  for (let turn = 0; turn < 50; turn += 1) {
    if (condition()) return
    await settleIO(10)
  }
  throw new Error(`Gave up waiting for ${what}`)
}

// Every request the page makes, counted when it is made; each still goes to msw.
let requests: { method: string; url: string; keepalive: boolean }[] = []
const puts = () => requests.filter(({ method }) => method === 'PUT').length

function renderPersistence(
  repositoryId = 'repo',
  queryClient = createTestQueryClient(),
) {
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  )
  return renderHook(() => useCodeMapViewPersistence(repositoryId), {
    wrapper,
  })
}

/** Mounts the persistence on a repository the engine has nothing saved for, and waits for it. */
async function firstVisit() {
  server.use(getGetCodeMapViewMockHandler204())
  const hook = renderPersistence()
  await until(() => hook.result.current.ready, 'the read')
  return hook
}

/** Records every PUT, answered 204 once `answer` (if any) settles. */
function recordSaves(answer?: (count: number) => Promise<void> | undefined) {
  const saves: CodeMapViewDocument[] = []
  server.use(
    getSaveCodeMapViewMockHandler(async ({ request }) => {
      saves.push((await request.json()) as CodeMapViewDocument)
      await answer?.(saves.length)
    }),
  )
  return saves
}

const drawMap = () =>
  act(() =>
    store().saveLayout(
      'repo',
      'code',
      new Map([['py:mod:a', { x: 12, y: 32 }]]),
      memory,
    ),
  )

let visibility: DocumentVisibilityState = 'visible'
function setVisibility(state: DocumentVisibilityState) {
  visibility = state
  act(() => {
    document.dispatchEvent(new Event('visibilitychange'))
  })
}

beforeEach(() => {
  useFakeClock()
  requests = []
  const through = globalThis.fetch
  vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
    requests.push({
      method: init?.method ?? 'GET',
      url: String(input),
      keepalive: init?.keepalive === true,
    })
    return through(input, init)
  })
  visibility = 'visible'
  Object.defineProperty(document, 'visibilityState', {
    configurable: true,
    get: () => visibility,
  })
})
afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
  Reflect.deleteProperty(document, 'visibilityState')
})

describe('reading the saved view', () => {
  it('hydrates a saved view before the first layout, so nothing jumps', async () => {
    server.use(getGetCodeMapViewMockHandler(savedDocument))
    const seen: { ready: boolean; at: unknown }[] = []
    function Probe() {
      const { ready } = useCodeMapViewPersistence('repo')
      const layout = useCodeMapStore((state) =>
        selectLayout(state, 'repo', 'code'),
      )
      seen.push({ ready, at: layout?.positions.get('py:mod:shop.a') })
      return <p>{ready ? 'map' : 'skeleton'}</p>
    }
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <Probe />
      </QueryClientProvider>,
    )
    expect(screen.getByText('skeleton')).toBeInTheDocument()

    await until(() => screen.queryByText('map') !== null, 'the map')

    // every render that would draw the map had the saved layout already
    const drawn = seen.filter((render) => render.ready)
    expect(drawn.length).toBeGreaterThan(0)
    expect(drawn.every((render) => render.at !== undefined)).toBe(true)
    expect(
      selectLayout(store(), 'repo', 'code')?.positions.get('py:mod:shop.a'),
    ).toEqual({ x: 300, y: 32 })
    expect(selectLayout(store(), 'repo', 'code')?.viewport).toEqual({
      x: -40,
      y: 12,
      zoom: 0.85,
    })
    expect(selectView(store(), 'repo').expanded).toEqual(
      new Set(['py:pkg:shop']),
    )
    expect(selectPins(store(), 'repo', 'code').get('py:mod:shop.a')).toEqual({
      parent: 'py:pkg:shop',
      position: { x: 300, y: 32 },
    })
  })

  it('hydrates the structural grouping from the saved layouts', async () => {
    server.use(
      getGetCodeMapViewMockHandler({
        ...savedDocument,
        layouts: {
          'structural:components': {
            positions: { 'model:component:api': [40, 50] },
            pins: { 'model:component:api': { parent: null, at: [40, 50] } },
            viewport: { x: 3, y: 4, zoom: 0.5 },
          },
        },
      }),
    )

    const hook = renderPersistence()
    await until(() => hook.result.current.ready, 'the read')

    expect(
      selectLayout(store(), 'repo', 'structural:components')?.positions.get(
        'model:component:api',
      ),
    ).toEqual({ x: 40, y: 50 })
    expect(
      selectLayout(store(), 'repo', 'structural:components')?.viewport,
    ).toEqual({ x: 3, y: 4, zoom: 0.5 })
    expect(
      selectPins(store(), 'repo', 'structural:components').has(
        'model:component:api',
      ),
    ).toBe(true)
    // and the code grouping's keys are the code grouping's, as before
    expect(
      selectLayout(store(), 'repo', 'code')?.positions.get('py:mod:shop.a'),
    ).toEqual({ x: 300, y: 32 })
  })

  it('tells anything else that writes the repository’s view when the saved view has been read', async () => {
    server.use(getGetCodeMapViewMockHandler(savedDocument))
    // the header's "…" menu: its level, filters and Reset layout write the view, so they wait
    const header = renderHook(() => useCodeMapViewReady('repo'), {
      wrapper: ({ children }) => (
        <QueryClientProvider client={createTestQueryClient()}>
          {children}
        </QueryClientProvider>
      ),
    })
    expect(header.result.current).toBe(false)

    const map = renderPersistence()
    await until(() => map.result.current.ready, 'the read')

    expect(header.result.current).toBe(true)
    // and another repository's view has not been read
    expect(renderHook(() => useCodeMapViewReady('other')).result.current).toBe(
      false,
    )
  })

  it('starts a first visit on 204', async () => {
    const saves = recordSaves()
    await firstVisit()
    expect(store().views.repo).toBeUndefined()
    expect(selectLayout(store(), 'repo', 'code')).toBeUndefined()

    // and saves what the visit does
    act(() => store().seed('repo', new Set(['dir:src'])))
    await wait(1_000)
    expect(saves).toEqual([
      {
        version: 1,
        expanded: ['dir:src'],
        showTests: false,
        hiddenKinds: [],
        pins: {},
      },
    ])
  })

  it('starts a first visit on a document this client cannot read, and saves over it', async () => {
    server.use(getGetCodeMapViewMockHandler({ version: 2, future: true }))
    const saves = recordSaves()
    const { result } = renderPersistence()
    await until(() => result.current.ready, 'the read')
    expect(store().views.repo).toBeUndefined()

    act(() => store().setShowTests('repo', true))
    await wait(1_000)
    expect(saves).toHaveLength(1)
    expect(saves[0]?.version).toBe(1)
  })

  it('keeps the skeleton and saves nothing while the engine does not answer the read', async () => {
    server.use(http.get(VIEW_URL, () => HttpResponse.error()))
    const saves = recordSaves()
    const { result } = renderPersistence()
    // the engine could not be reached: it is asked again twice, a second and two seconds later
    await wait(3_100)
    expect(requests.filter(({ method }) => method === 'GET').length).toBe(3)
    expect(result.current.ready).toBe(false)

    drawMap()
    act(() =>
      store().moveNode('repo', 'code', 'py:mod:a', null, { x: 1, y: 2 }),
    )
    act(() => store().setShowTests('repo', true))
    setVisibility('hidden')
    await settleIO()

    expect(saves).toEqual([])
  })

  it('counts a 502 from a proxy as no answer from the engine, and reads again', async () => {
    let engineUp = false
    server.use(
      http.get(VIEW_URL, () =>
        engineUp
          ? new HttpResponse(null, { status: 204 })
          : new HttpResponse('Bad gateway', { status: 502 }),
      ),
    )
    const { result } = renderPersistence()
    await wait(3_100)
    // asked three times, as for an unreachable engine, and the map still waits
    expect(requests.filter(({ method }) => method === 'GET').length).toBe(3)
    expect(result.current.ready).toBe(false)

    engineUp = true
    act(() => useEventStreamStore.setState({ status: 'connected' }))
    await until(() => result.current.ready, 'the second read')
  })

  it('says once in the console, after the first unanswered cycle, that the map is waiting', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    server.use(http.get(VIEW_URL, () => HttpResponse.error()))
    renderPersistence()
    expect(warn).not.toHaveBeenCalled()

    await wait(3_100)
    expect(warn).toHaveBeenCalledTimes(1)
    expect(String(warn.mock.calls[0]?.[0])).toMatch(/saved code map view/)

    // later cycles stay quiet
    await wait(RETRY_DELAY_MS + 3_100)
    expect(requests.filter(({ method }) => method === 'GET').length).toBe(6)
    expect(warn).toHaveBeenCalledTimes(1)
    warn.mockRestore()
  })

  it('reads again when live updates are back, and saves from then on', async () => {
    let engineUp = false
    server.use(
      http.get(VIEW_URL, () =>
        engineUp
          ? new HttpResponse(null, { status: 204 })
          : HttpResponse.error(),
      ),
    )
    const saves = recordSaves()
    const { result } = renderPersistence()
    await wait(3_100)
    expect(result.current.ready).toBe(false)

    // the engine is back, and the stream says so
    engineUp = true
    act(() => useEventStreamStore.setState({ status: 'connected' }))
    await until(() => result.current.ready, 'the second read')

    act(() => store().setShowTests('repo', true))
    await wait(1_000)
    expect(saves).toEqual([expect.objectContaining({ showTests: true })])
  })

  it('reads again on its own a while later when the stream never dropped', async () => {
    let engineUp = false
    server.use(
      http.get(VIEW_URL, () =>
        engineUp
          ? new HttpResponse(null, { status: 204 })
          : HttpResponse.error(),
      ),
    )
    act(() => useEventStreamStore.setState({ status: 'connected' }))
    const { result } = renderPersistence()
    await wait(3_100)
    expect(result.current.ready).toBe(false)

    engineUp = true
    await wait(RETRY_DELAY_MS)
    await until(() => result.current.ready, 'the second read')
  })

  it('hydrates the saved view that the second read brings', async () => {
    let engineUp = false
    server.use(
      http.get(VIEW_URL, () =>
        engineUp ? HttpResponse.json(savedDocument) : HttpResponse.error(),
      ),
    )
    const { result } = renderPersistence()
    await wait(3_100)

    engineUp = true
    act(() => useEventStreamStore.setState({ status: 'connected' }))
    await until(() => result.current.ready, 'the second read')

    expect(selectLayout(store(), 'repo', 'code')?.viewport).toEqual({
      x: -40,
      y: 12,
      zoom: 0.85,
    })
  })

  it('shows the map at once when the engine answers the read with a problem, without asking again, and says it no longer saves', async () => {
    const error = vi.spyOn(console, 'error').mockImplementation(() => {})
    let reads = 0
    server.use(
      http.get(VIEW_URL, () => {
        reads += 1
        return HttpResponse.json(NOT_FOUND_PROBLEM, {
          status: 404,
          headers: { 'Content-Type': 'application/problem+json' },
        })
      }),
    )
    const saves = recordSaves()
    // the app's own client, which asks again twice after a failure it was not answered for
    const { result } = renderPersistence('repo', createQueryClient())

    await until(() => result.current.ready, 'the read')
    expect(reads).toBe(1)
    expect(error).toHaveBeenCalledTimes(1)

    act(() => store().setShowTests('repo', true))
    await wait(10_000)
    expect(saves).toEqual([])
    error.mockRestore()
  })

  it('reads a repository’s saved view once a session, however often its map is put away', async () => {
    let reads = 0
    server.use(
      getGetCodeMapViewMockHandler(() => {
        reads += 1
        return savedDocument
      }),
    )
    const first = renderPersistence()
    await until(() => first.result.current.ready, 'the read')
    first.unmount()

    const second = renderPersistence()
    expect(second.result.current.ready).toBe(true)
    await settleIO()
    expect(reads).toBe(1)
  })
})

describe('saving the view', () => {
  it('sends one PUT a second after the last change', async () => {
    const saves = recordSaves()
    await firstVisit()

    act(() => store().setShowTests('repo', true))
    await advance(600)
    act(() => store().setKindHidden('repo', 'stdlib', true))
    await advance(999)
    expect(puts()).toBe(0)

    await advance(1)
    expect(puts()).toBe(1)
    await settleIO()
    expect(saves).toEqual([
      expect.objectContaining({ showTests: true, hiddenKinds: ['stdlib'] }),
    ])
  })

  it('saves what the map does in the commit that first draws it', async () => {
    server.use(getGetCodeMapViewMockHandler204())
    const saves = recordSaves()
    // the canvas applies the first view in its own effect, which runs before its parent's
    function Canvas() {
      useEffect(() => store().seed('repo', new Set(['dir:src'])), [])
      return <p>map</p>
    }
    function Pane() {
      const { ready } = useCodeMapViewPersistence('repo')
      return ready ? <Canvas /> : <p>skeleton</p>
    }
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <Pane />
      </QueryClientProvider>,
    )
    await until(() => screen.queryByText('map') !== null, 'the map')

    await wait(1_000)
    expect(saves).toEqual([expect.objectContaining({ expanded: ['dir:src'] })])
  })

  it('sends nothing for a first visit that has changed nothing', async () => {
    recordSaves()
    const { unmount } = await firstVisit()

    setVisibility('hidden')
    await wait(10_000)
    unmount()
    await settleIO()

    expect(puts()).toBe(0)
  })

  it('sends nothing once the map has been put away', async () => {
    recordSaves()
    const { unmount } = await firstVisit()
    unmount()

    drawMap()
    act(() => store().setShowTests('repo', true))
    setVisibility('hidden')
    await wait(10_000)

    expect(puts()).toBe(0)
  })

  it('sends at once when Reset layout clears the pins, and when a new map drops one', async () => {
    const saves = recordSaves()
    await firstVisit()
    drawMap()
    await act(async () => {
      store().moveNode('repo', 'code', 'py:mod:a', null, { x: 1, y: 2 })
      store().moveNode('repo', 'code', 'py:mod:b', null, { x: 3, y: 4 })
    })
    await settleIO()
    const before = puts()

    // a new map without py:mod:b
    await act(async () => store().prune('repo', new Set(['py:mod:a'])))
    expect(puts()).toBe(before + 1)
    await settleIO()
    expect(saves.at(-1)?.pins).toEqual({
      'py:mod:a': { parent: null, at: [1, 2] },
    })

    await act(async () => store().clearPins('repo', 'code'))
    expect(puts()).toBe(before + 2)
    await settleIO()
    expect(saves.at(-1)?.pins).toEqual({})
  })

  it('sends at once on drag stop', async () => {
    const saves = recordSaves()
    await firstVisit()
    drawMap()

    await act(async () =>
      store().moveNode('repo', 'code', 'py:mod:a', 'py:pkg:shop', {
        x: 300,
        y: 40,
      }),
    )
    expect(puts()).toBe(1)

    await settleIO()
    expect(saves[0]?.pins).toEqual({
      'py:mod:a': { parent: 'py:pkg:shop', at: [300, 40] },
    })
    expect(saves[0]?.positions).toEqual({ 'py:mod:a': [300, 40] })
    // the drop took the save the drawn map was waiting for
    await wait(1_000)
    expect(puts()).toBe(1)
  })

  it('sends a drop in the structural grouping under layouts, and leaves the code grouping’s keys as they were', async () => {
    const saves = recordSaves()
    await firstVisit()
    drawMap()
    await act(async () =>
      store().moveNode('repo', 'code', 'py:mod:a', null, { x: 1, y: 2 }),
    )
    await settleIO()

    act(() =>
      store().saveLayout(
        'repo',
        'structural:components',
        new Map([['model:component:api', { x: 40, y: 50 }]]),
        memory,
      ),
    )
    await act(async () =>
      store().moveNode(
        'repo',
        'structural:components',
        'model:component:api',
        null,
        { x: 60, y: 70 },
      ),
    )
    await settleIO()

    const last = saves.at(-1)
    expect(last?.pins).toEqual({ 'py:mod:a': { parent: null, at: [1, 2] } })
    expect(last?.positions).toEqual({ 'py:mod:a': [1, 2] })
    expect(last?.layouts).toMatchObject({
      'structural:components': {
        positions: { 'model:component:api': [60, 70] },
        pins: { 'model:component:api': { parent: null, at: [60, 70] } },
      },
    })
  })

  it('sends the pins of a grouping that has no layout yet, which a grouping is named by as well', async () => {
    const saves = recordSaves()
    await firstVisit()
    drawMap()

    // a pin in the components' map, whose layout has not been saved
    await act(async () =>
      store().moveNode(
        'repo',
        'structural:components',
        'model:component:api',
        null,
        { x: 60, y: 70 },
      ),
    )
    await settleIO()

    const layouts = saves.at(-1)?.layouts as Record<string, object> | undefined
    expect(layouts?.['structural:components']).toEqual({
      pins: { 'model:component:api': { parent: null, at: [60, 70] } },
    })
  })

  it('sends at once when the page is hidden', async () => {
    const saves = recordSaves()
    await firstVisit()
    act(() => store().setShowTests('repo', true))

    setVisibility('visible')
    await act(async () => {})
    expect(puts()).toBe(0)

    setVisibility('hidden')
    await act(async () => {})
    expect(puts()).toBe(1)
    await settleIO()
    expect(saves).toEqual([expect.objectContaining({ showTests: true })])
  })

  it('sends at once when the page is being left (pagehide)', async () => {
    const saves = recordSaves()
    await firstVisit()
    act(() => store().setShowTests('repo', true))

    act(() => {
      window.dispatchEvent(new Event('pagehide'))
    })
    await act(async () => {})
    expect(puts()).toBe(1)
    await settleIO()
    expect(saves).toEqual([expect.objectContaining({ showTests: true })])
  })

  it('sends a save the page can leave behind (keepalive) when it fits the browsers’ budget', async () => {
    recordSaves()
    await firstVisit()
    act(() => store().setShowTests('repo', true))
    await wait(1_000)

    const sent = requests.filter(({ method }) => method === 'PUT')
    expect(sent).toHaveLength(1)
    expect(sent[0]?.keepalive).toBe(true)
  })

  it('sends a save over the keepalive budget as a plain request', async () => {
    recordSaves()
    await firstVisit()
    // over 100 KiB of positions: more than a keepalive request may carry
    act(() =>
      store().saveLayout(
        'repo',
        'code',
        new Map(
          Array.from({ length: 3_000 }, (_, index) => [
            `py:mod:package.module${index}`,
            { x: index, y: index },
          ]),
        ),
        { sizes: new Map(), parents: new Map(), expansions: new Map() },
      ),
    )
    await wait(1_000)

    const sent = requests.filter(({ method }) => method === 'PUT')
    expect(sent).toHaveLength(1)
    expect(sent[0]?.keepalive).toBe(false)
  })

  it('sends what is left to send when the map is put away', async () => {
    const saves = recordSaves()
    const { unmount } = await firstVisit()
    act(() => store().setShowTests('repo', true))

    unmount()
    await act(async () => {})
    expect(puts()).toBe(1)
    await settleIO()
    expect(saves).toEqual([expect.objectContaining({ showTests: true })])
  })

  it('never has two PUTs in flight, and the last change wins', async () => {
    let release = () => {}
    const held = new Promise<void>((resolve) => {
      release = resolve
    })
    const saves = recordSaves((count) => (count === 1 ? held : undefined))
    await firstVisit()

    act(() => store().setShowTests('repo', true))
    await wait(1_000)
    expect(saves).toHaveLength(1)

    // while the first is held: two changes, their save, and the page hidden
    act(() => store().setKindHidden('repo', 'stdlib', true))
    await wait(1_000)
    act(() => store().setKindHidden('repo', 'external', true))
    setVisibility('hidden')
    await wait(5_000)
    expect(puts()).toBe(1)

    await act(async () => release())
    await settleIO()
    expect(puts()).toBe(2)
    expect(saves[1]).toMatchObject({
      showTests: true,
      hiddenKinds: ['external', 'stdlib'],
    })
    await wait(5_000)
    expect(puts()).toBe(2)
  })

  it('keeps a document that failed to save and sends it again', async () => {
    const saves: unknown[] = []
    server.use(
      http.put(VIEW_URL, async ({ request }) => {
        if (puts() === 1) return new HttpResponse(null, { status: 503 })
        saves.push(await request.json())
        return new HttpResponse(null, { status: 204 })
      }),
    )
    await firstVisit()

    act(() => store().setShowTests('repo', true))
    await wait(1_000)
    expect(puts()).toBe(1)

    // five seconds after the failure, give or take the milliseconds its answer took
    await advance(4_900)
    expect(puts()).toBe(1)
    await advance(200)
    expect(puts()).toBe(2)
    await settleIO()
    expect(saves).toEqual([expect.objectContaining({ showTests: true })])
  })

  it('sends a document that failed to save again with the next change, without waiting', async () => {
    const saves: unknown[] = []
    server.use(
      http.put(VIEW_URL, async ({ request }) => {
        if (puts() === 1) return HttpResponse.error()
        saves.push(await request.json())
        return new HttpResponse(null, { status: 204 })
      }),
    )
    await firstVisit()
    act(() => store().setShowTests('repo', true))
    await wait(1_000)
    expect(puts()).toBe(1)

    act(() => store().setKindHidden('repo', 'stdlib', true))
    await advance(1_000)
    expect(puts()).toBe(2)
    await settleIO()
    expect(saves).toEqual([
      expect.objectContaining({ showTests: true, hiddenKinds: ['stdlib'] }),
    ])
    // the retry it was waiting for has been taken by the change
    await wait(5_000)
    expect(puts()).toBe(2)
  })

  it('does not send a document the engine already has', async () => {
    server.use(getGetCodeMapViewMockHandler(savedDocument))
    const saves = recordSaves()
    const { result } = renderPersistence()
    await until(() => result.current.ready, 'the read')

    // the first layout of a map that has not changed lays it out where it was
    act(() => {
      const layout = selectLayout(store(), 'repo', 'code')
      if (layout?.memory === undefined) throw new Error('no saved layout')
      store().saveLayout(
        'repo',
        'code',
        new Map(layout.positions),
        layout.memory,
      )
    })
    await wait(1_000)
    expect(saves).toEqual([])

    // a change and its undoing, sent once, are not sent again
    act(() => store().setShowTests('repo', true))
    await wait(1_000)
    act(() => store().setShowTests('repo', false))
    await wait(1_000)
    act(() => store().setShowTests('repo', true))
    await wait(1_000)
    expect(saves.map((save) => save.showTests)).toEqual([true, false, true])
  })

  it('stops saving a repository whose view is too large, and says so in the console', async () => {
    const error = vi.spyOn(console, 'error').mockImplementation(() => {})
    let attempts = 0
    server.use(
      getSaveCodeMapViewMockHandler413(() => {
        attempts += 1
        return problemFixture('view-too-large', {
          status: 413,
          title: 'Code map view too large',
          detail:
            'The view is 1048577 bytes; the engine keeps at most 1048576.',
        })
      }),
    )
    await firstVisit()

    act(() => store().setShowTests('repo', true))
    await wait(1_000)
    expect(attempts).toBe(1)

    act(() => store().setShowTests('repo', false))
    await wait(10_000)
    expect(attempts).toBe(1)
    expect(error).toHaveBeenCalledTimes(1)
    expect(String(error.mock.calls[0]?.[0])).toMatch(/too large/)
    error.mockRestore()
  })

  it('never sends a view too large for the engine, and says so in the console once', async () => {
    const error = vi.spyOn(console, 'error').mockImplementation(() => {})
    const saves = recordSaves()
    await firstVisit()

    act(() =>
      store().saveLayout(
        'repo',
        'code',
        new Map([['x'.repeat(VIEW_DOCUMENT_MAX_BYTES), { x: 0, y: 0 }]]),
        memory,
      ),
    )
    await wait(1_000)
    act(() => store().setShowTests('repo', true))
    await wait(1_000)

    expect(saves).toEqual([])
    expect(error).toHaveBeenCalledTimes(1)
    expect(String(error.mock.calls[0]?.[0])).toMatch(/too large/)
    error.mockRestore()
  })

  describe('a view too large with its layout memory', () => {
    // a layout memory as big as the engine's whole limit: a parent id that long
    const hugeMemory: LayoutMemory = {
      ...memory,
      parents: new Map([['x'.repeat(VIEW_DOCUMENT_MAX_BYTES), null]]),
    }
    const structuralOf = (saved: CodeMapViewDocument | undefined) =>
      (saved?.layouts as Record<string, object> | undefined)?.[
        'structural:components'
      ]
    const layout = (
      grouping: 'code' | 'structural:components',
      kept: LayoutMemory,
    ) =>
      act(() =>
        store().saveLayout(
          'repo',
          grouping,
          new Map([['model:component:api', { x: 1, y: 2 }]]),
          kept,
        ),
      )

    it('leaves the components’ map’s memory out first, keeps the code’s, and says so once', async () => {
      const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
      const saves = recordSaves()
      await firstVisit()

      layout('code', memory)
      layout('structural:components', hugeMemory)
      await wait(1_000)
      act(() => store().setShowTests('repo', true))
      await wait(1_000)

      // saved: the code's memory, and the components' map by its positions alone
      const last = saves.at(-1)
      expect(saves.length).toBeGreaterThan(1)
      expect(last?.memory).toBeDefined()
      expect(last?.layouts).toMatchObject({
        'structural:components': {
          positions: { 'model:component:api': [1, 2] },
        },
      })
      expect(structuralOf(last)).not.toHaveProperty('memory')
      // said once for the session, however often it is saved, and naming the repository
      expect(warn).toHaveBeenCalledTimes(1)
      expect(String(warn.mock.calls[0]?.[0])).toMatch(/repo/)
      expect(String(warn.mock.calls[0]?.[0])).toMatch(/components/)
      warn.mockRestore()
    })

    it('then leaves the code’s out too, and says that as well, when the code’s is the large one', async () => {
      const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
      const saves = recordSaves()
      await firstVisit()
      layout('structural:components', hugeMemory)
      await wait(1_000)
      expect(warn).toHaveBeenCalledTimes(1)

      layout('code', hugeMemory)
      await wait(1_000)
      act(() => store().setShowTests('repo', true))
      await wait(1_000)

      const last = saves.at(-1)
      expect(last).not.toHaveProperty('memory')
      expect(structuralOf(last)).not.toHaveProperty('memory')
      // the worse loss is said once too, in words of its own
      expect(warn).toHaveBeenCalledTimes(2)
      expect(String(warn.mock.calls[1]?.[0])).not.toMatch(/components/)
      warn.mockRestore()
    })

    it('says nothing while the memory fits', async () => {
      const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
      recordSaves()
      await firstVisit()

      layout('code', memory)
      layout('structural:components', memory)
      await wait(1_000)

      expect(warn).not.toHaveBeenCalled()
      warn.mockRestore()
    })
  })

  it('stops saving a repository the engine no longer has, and says so in the console', async () => {
    const error = vi.spyOn(console, 'error').mockImplementation(() => {})
    let attempts = 0
    server.use(
      getSaveCodeMapViewMockHandler404(() => {
        attempts += 1
        return NOT_FOUND_PROBLEM
      }),
    )
    await firstVisit()

    act(() => store().setShowTests('repo', true))
    await wait(1_000)
    expect(attempts).toBe(1)

    act(() => store().setShowTests('repo', false))
    await wait(10_000)
    expect(attempts).toBe(1)
    expect(error).toHaveBeenCalledTimes(1)
    error.mockRestore()
  })

  it('stops saving a view the engine refuses as invalid, and says so in the console', async () => {
    const error = vi.spyOn(console, 'error').mockImplementation(() => {})
    let attempts = 0
    server.use(
      getSaveCodeMapViewMockHandler422(() => {
        attempts += 1
        return problemFixture('validation-error', {
          status: 422,
          title: 'Validation error',
          detail: 'The request is not valid.',
        })
      }),
    )
    await firstVisit()

    act(() => store().setShowTests('repo', true))
    await wait(1_000)
    act(() => store().setShowTests('repo', false))
    await wait(10_000)

    expect(attempts).toBe(1)
    expect(error).toHaveBeenCalledTimes(1)
    error.mockRestore()
  })
})
