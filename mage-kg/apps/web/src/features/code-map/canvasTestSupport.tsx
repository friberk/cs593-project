import { act, fireEvent, screen, within } from '@testing-library/react'
import {
  type FitViewOptions,
  ReactFlowProvider,
  useReactFlow,
  useStoreApi,
} from '@xyflow/react'
import { type ReactElement, useEffect } from 'react'
import { vi } from 'vitest'
import { renderCodeMap } from '@/test/codeMap'
import type { CodeMapCanvasProps } from './CodeMapCanvas'
import { DEFAULT_LAYERS } from './layers'
import { createSyncLayout } from './layout/syncLayout'
import type { LayoutEngine, LayoutInput, LayoutResult } from './layout/types'
import {
  codeMap,
  importEdge,
  modNode,
  pkgNode,
  srcLayout,
} from './projection/fixtures'
import { dddCode, dddModel } from './projection/structuralFixtures'
import { useCodeMapStore } from './useCodeMapStore'

// Non-breaking spaces join a count to its noun; names are compared by their words.
export const words = (text: string | null) => (text ?? '').replace(/ /g, ' ')

/** What the repository's first view would be if the user had opened exactly these. */
export function open(...ids: string[]) {
  useCodeMapStore.getState().seed('repo', new Set(ids))
}

export function propsFor(
  overrides: Partial<CodeMapCanvasProps> = {},
): CodeMapCanvasProps {
  return {
    repositoryId: 'repo',
    input: srcLayout,
    level: 'module',
    selected: null,
    onSelect: vi.fn(),
    structural: null,
    layers: DEFAULT_LAYERS,
    ...overrides,
  }
}

/** The canvas props for the component lens: `py-ddd`'s code and its structural model, with every
 * layer shown (so Code and Structural both are). */
export function lensProps(
  overrides: Partial<CodeMapCanvasProps> = {},
): CodeMapCanvasProps {
  return propsFor({ input: dddCode, structural: dddModel, ...overrides })
}

/** A press on `target`, a move past React Flow's drag threshold, then `by` screen px further, and
 * the release. React Flow's drag (d3-drag) follows the pointer on the press's window, `event.view`;
 * this jsdom takes no window as a MouseEvent's `view`, so the events are made without one and
 * given it. */
export function dragBy(target: Element, by: { x: number; y: number }) {
  const start = { x: 200, y: 200 }
  const mouse = (type: string, at: { x: number; y: number }) => {
    const event = new MouseEvent(type, {
      bubbles: true,
      cancelable: true,
      button: 0,
      clientX: start.x + at.x,
      clientY: start.y + at.y,
    })
    Object.defineProperty(event, 'view', { value: window })
    return event
  }
  // a node follows the pointer from where it passed the 4px threshold: the first move is past it
  const past = { x: 5 + by.x, y: by.y }
  fireEvent(target, mouse('mousedown', { x: 0, y: 0 }))
  fireEvent(window, mouse('mousemove', { x: 5, y: 0 }))
  fireEvent(window, mouse('mousemove', past))
  fireEvent(window, mouse('mouseup', past))
}

/** A package of three modules: a imports b three times, b imports c under TYPE_CHECKING, c imports a. */
export const triangle = codeMap(
  [
    pkgNode('py:pkg:p'),
    modNode('py:mod:p.a', 'py:pkg:p'),
    modNode('py:mod:p.b', 'py:pkg:p'),
    modNode('py:mod:p.c', 'py:pkg:p'),
  ],
  [
    importEdge('py:mod:p.a', 'py:mod:p.b', { count: 3 }),
    importEdge('py:mod:p.b', 'py:mod:p.c', { typeOnly: true }),
    importEdge('py:mod:p.c', 'py:mod:p.a'),
  ],
)
/** The corpus's `src` layout with one more module in the shop package: a new input for the map. */
export const withExtraModule = codeMap(
  [...srcLayout.nodes, modNode('py:mod:shop.extra', 'py:pkg:shop')],
  [...srcLayout.edges],
  srcLayout.sccs.map((scc) => [...scc]),
)

/** The synchronous layout engine, keeping what it was asked and what it answered. */
export function recordingEngine() {
  const real = createSyncLayout()
  const calls: LayoutInput[] = []
  const results: LayoutResult[] = []
  const engine: LayoutEngine & {
    calls: LayoutInput[]
    results: LayoutResult[]
  } = {
    calls,
    results,
    layout: async (input) => {
      calls.push(input)
      const result = await real.layout(input)
      results.push(result)
      return result
    },
    dispose: () => real.dispose(),
  }
  return engine
}

export const viewportOf = (container: HTMLElement) =>
  container.querySelector<HTMLElement>('.react-flow__viewport')?.style.transform

/** The synchronous engine, with the calls named in `failing` rejecting. */
export function failingOn(...failing: number[]): LayoutEngine {
  const real = createSyncLayout()
  let calls = 0
  return {
    layout: (input) => {
      calls += 1
      return failing.includes(calls)
        ? Promise.reject(new Error('the worker died'))
        : real.layout(input)
    },
    dispose: () => {},
  }
}

/** The synchronous engine, except that the second layout waits for `release()`: a map that takes
 * a while to lay out, as a big one does with the real worker. */
export function gatedEngine() {
  const real = createSyncLayout()
  let calls = 0
  let release = () => {}
  const engine: LayoutEngine = {
    layout: (input) => {
      calls += 1
      if (calls !== 2) return real.layout(input)
      return new Promise((resolve) => {
        release = () => resolve(real.layout(input))
      })
    },
    dispose: () => {},
  }
  return { engine, release: () => act(() => release()) }
}

/**
 * React Flow reports where a move ended (`onMoveEnd`) from a timer of its own (150 ms with
 * `panOnScroll`), so on a busy machine the report can run late: after the map has been laid out
 * again, or switched to another grouping. This holds the timers React Flow starts from now on, as
 * that does, and runs them on `release()`; a timer React Flow clears is dropped, as it would be.
 * Call `restore()` when the test is done.
 */
export function holdFlowTimers() {
  const realSet = globalThis.setTimeout
  const realClear = globalThis.clearTimeout
  const held = new Map<number, () => void>()
  let nextId = -1
  const set = vi.spyOn(globalThis, 'setTimeout').mockImplementation(((
    handler: TimerHandler,
    delay?: number,
    ...args
  ) => {
    if (
      typeof handler === 'function' &&
      new Error().stack?.includes('@xyflow')
    ) {
      const id = nextId--
      held.set(id, () => handler(...args))
      return id
    }
    return realSet(handler, delay, ...args)
  }) as typeof setTimeout)
  const clear = vi.spyOn(globalThis, 'clearTimeout').mockImplementation(((
    id?: number,
  ) => {
    if (id === undefined || !held.delete(id)) realClear(id)
  }) as typeof clearTimeout)
  return {
    /** How many timers are held. */
    held: () => held.size,
    release: () =>
      act(() => {
        for (const run of held.values()) run()
        held.clear()
      }),
    restore: () => {
      set.mockRestore()
      clear.mockRestore()
    },
  }
}

/** What a test sees of the view: React Flow's transform, as `[x, y, zoom]`. */
export const viewportNumbers = (container: HTMLElement) =>
  (viewportOf(container) ?? '').match(/-?\d+(?:\.\d+)?/g)?.map(Number)

export type Viewport = { x: number; y: number; zoom: number }

/**
 * Renders a canvas under its own React Flow provider, so a test can move the view as a user would,
 * and count how often the view is fitted (a fit queues itself in React Flow's store).
 */
export function renderPannable(
  ui: ReactElement,
  options?: { engine?: LayoutEngine; holdFits?: boolean },
) {
  let move: (viewport: Viewport) => Promise<unknown> = async () => {}
  let fits = 0
  const fitOptions: (FitViewOptions | undefined)[] = []
  // With `holdFits`, a fit lands on the view but its promise does not settle until `releaseFits()`:
  // a first fit that takes a while to be measured, as it does for a big map with the real worker.
  let holding = options?.holdFits === true
  const held: (() => void)[] = []
  function Probe() {
    const flow = useReactFlow()
    const store = useStoreApi()
    move = (viewport) => flow.setViewport(viewport, { duration: 0 })
    useEffect(
      () =>
        store.subscribe((state, before) => {
          if (state.fitViewQueued && !before.fitViewQueued) {
            fits += 1
            fitOptions.push(state.fitViewOptions)
            const settle = state.fitViewResolver
            if (holding && settle !== null) {
              store.setState({
                fitViewResolver: {
                  ...settle,
                  resolve: (value) => {
                    if (holding) held.push(() => settle.resolve(value))
                    else settle.resolve(value)
                  },
                },
              })
            }
          }
        }),
      [store],
    )
    return null
  }
  const wrap = (inner: ReactElement) => (
    <ReactFlowProvider>
      {inner}
      <Probe />
    </ReactFlowProvider>
  )
  const view = renderCodeMap(wrap(ui), options)
  return {
    container: view.container,
    unmount: view.unmount,
    rerender: (next: ReactElement) => view.rerender(wrap(next)),
    pan: (viewport: Viewport) =>
      act(async () => {
        await move(viewport)
      }),
    fits: () => fits,
    /** How many fits have landed on the view and are held, not settled. */
    heldFits: () => held.length,
    /** Settles the fits held so far, and lets the later ones settle as they land. */
    releaseFits: () =>
      act(async () => {
        holding = false
        for (const settle of held.splice(0)) settle()
      }),
    /** What each fit was asked for, in order: the options it was given. */
    fitOptions: () => [...fitOptions],
  }
}

export const edgeOf = (source: string, target: string) =>
  screen.getByTestId(`rf__edge-${JSON.stringify([source, target])}`)
export const pathOf = (edge: HTMLElement) =>
  edge.querySelector<SVGPathElement>('path.react-flow__edge-path')
export const glyphOf = (item: HTMLElement, name: string) =>
  item.querySelector(`svg.lucide-${name}`)

export const tree = () => screen.findByRole('tree', { name: 'Code map' })
/**
 * The tree once it has been drawn: it has an item. `tree()` alone is not enough, because the tree
 * can exist a render before React Flow has put its first node in it (it draws nodes in a render of
 * its own), and a query for items made at that moment finds none. Under load the gap is wide.
 */
export const drawnTree = async () => {
  const root = await tree()
  await within(root).findAllByRole('treeitem')
  return root
}
// The disclosure is for the pointer: the tree's keys do its job, so assistive technology never sees it.
export const disclosure = (item: HTMLElement) =>
  within(item).getByRole('button', { hidden: true })
/** Where React Flow put a node, which is all a jsdom canvas can say of its place. */
export const placeOf = (id: string) =>
  screen.getByTestId(`rf__node-${id}`).style.transform
export const shop = () =>
  screen.findByRole('treeitem', { name: /^shop, package/ })
export const names = (container: HTMLElement) =>
  within(container)
    .getAllByRole('treeitem')
    .map((item) => words(item.getAttribute('aria-label')))
