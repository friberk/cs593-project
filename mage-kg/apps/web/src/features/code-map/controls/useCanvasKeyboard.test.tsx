import { act, fireEvent, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { ReactFlowProvider, useReactFlow, useStoreApi } from '@xyflow/react'
import { type ReactElement, useEffect } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { useLayoutStore } from '@/shared/layout/layoutStore'
import { renderCodeMap } from '@/test/codeMap'
import { setMediaFeatures } from '@/test/matchMedia'
import CodeMapCanvas, { type CodeMapCanvasProps } from '../CodeMapCanvas'
import { DEFAULT_LAYERS } from '../layers'
import { srcLayout } from '../projection/fixtures'
import { selectLayout, useCodeMapStore } from '../useCodeMapStore'

// The keys of the tree (the code map brief, "Keyboard model and roles"), heard where focus is: on
// a node of the canvas. Pointer actions are `fireEvent` in a React Flow canvas under jsdom
// (d3-zoom reads `event.view`), so these use keys only.

function open(...ids: string[]) {
  useCodeMapStore.getState().seed('repo', new Set(ids))
}

function props(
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

const tree = async () => {
  const root = await screen.findByRole('tree', { name: 'Code map' })
  await within(root).findAllByRole('treeitem')
  return root
}
const item = (name: string | RegExp, options: { expanded?: boolean } = {}) =>
  screen.findByRole('treeitem', { name, ...options })

/** The tree with `src`, `shop` and `shop.models` open, and the focus on `name`. */
async function focused(name: string | RegExp) {
  open('dir:src', 'py:pkg:shop')
  const user = userEvent.setup()
  const canvas = props()
  renderCodeMap(<CodeMapCanvas {...canvas} />)
  await tree()
  const node = await item(name)
  node.focus()
  return { user, node, canvas }
}

/** The zoom the canvas is at: the scale of React Flow's viewport. */
const zoomOf = (container: HTMLElement) => {
  const transform =
    container.querySelector<HTMLElement>('.react-flow__viewport')?.style
      .transform ?? ''
  return Number(transform.match(/scale\(([\d.]+)\)/)?.[1])
}

/** Two animation frames: what a key was heard by has acted on it (no timer), for a test that says
 * nothing happened. */
const frames = () =>
  new Promise<void>((resolve) =>
    requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
  )

describe('the keys of the code map', () => {
  it('moves to the next node on Down', async () => {
    const { user } = await focused(/^shop, package/)

    await user.keyboard('{ArrowDown}')

    expect(await item(/^models, package/)).toHaveFocus()
  })

  it('moves to the previous node on Up', async () => {
    const { user } = await focused('orders, module')

    await user.keyboard('{ArrowUp}')

    expect(await item(/^models, package/)).toHaveFocus()
  })

  it('opens a closed package on Right', async () => {
    const { user, node } = await focused(/^models, package/)
    expect(node).toHaveAttribute('aria-expanded', 'false')

    await user.keyboard('{ArrowRight}')

    const opened = await item(/^models, package/, { expanded: true })
    expect(await item('customer, module')).toBeVisible()
    // opening is not selecting, and the package keeps the focus it had
    expect(opened).toHaveFocus()
  })

  it('moves to the first child of an open package on Right', async () => {
    const { user } = await focused(/^shop, package/)

    await user.keyboard('{ArrowRight}')

    expect(await item(/^models, package/)).toHaveFocus()
  })

  it('does nothing on Right on a module', async () => {
    const { user, node } = await focused('orders, module')

    await user.keyboard('{ArrowRight}')

    expect(node).toHaveFocus()
  })

  it('closes an open package on Left', async () => {
    const { user } = await focused(/^shop, package/)

    await user.keyboard('{ArrowLeft}')

    const closed = await item(/^shop, package/, { expanded: false })
    expect(
      screen.queryByRole('treeitem', { name: 'orders, module' }),
    ).toBeNull()
    expect(closed).toHaveFocus()
  })

  it('moves to the parent group on Left from a node that is not open', async () => {
    const { user } = await focused('orders, module')

    await user.keyboard('{ArrowLeft}')

    expect(await item(/^shop, package/)).toHaveFocus()
  })

  it('moves to the first node on Home', async () => {
    const { user } = await focused('orders, module')

    await user.keyboard('{Home}')

    expect(await item(/^scripts, folder/)).toHaveFocus()
  })

  it('moves to the last node on End', async () => {
    const { user } = await focused('orders, module')

    await user.keyboard('{End}')

    expect(await item(/^pytest, third-party package/)).toHaveFocus()
  })

  it('selects and opens on Enter, without closing what is open', async () => {
    const { user, canvas } = await focused(/^shop, package/)

    await user.keyboard('{Enter}')

    expect(canvas.onSelect).toHaveBeenCalledWith('py:pkg:shop')
    expect(await item(/^shop, package/, { expanded: true })).toBeVisible()
  })

  it('selects on Space, and only that', async () => {
    const { user, canvas } = await focused(/^models, package/)

    await user.keyboard(' ')

    expect(canvas.onSelect).toHaveBeenCalledWith('py:pkg:shop.models')
    expect(await item(/^models, package/, { expanded: false })).toBeVisible()
  })

  it('switches the pointer to Pan on H, and back to Select on V', async () => {
    const { user } = await focused('orders, module')
    expect(useLayoutStore.getState().canvasMode).toBe('select')

    await user.keyboard('h')
    expect(useLayoutStore.getState().canvasMode).toBe('pan')

    await user.keyboard('V')
    expect(useLayoutStore.getState().canvasMode).toBe('select')
  })

  it('has no key for the search any more: a slash does nothing', async () => {
    const { user, canvas } = await focused('orders, module')
    const typed = new KeyboardEvent('keydown', {
      key: '/',
      bubbles: true,
      cancelable: true,
    })

    await user.keyboard('/')
    ;(await item('orders, module')).dispatchEvent(typed)

    expect(typed.defaultPrevented).toBe(false)
    expect(canvas.onSelect).not.toHaveBeenCalled()
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(await item('orders, module')).toHaveFocus()
  })

  it('clears the selection on Escape and keeps the focus on the node', async () => {
    open('dir:src', 'py:pkg:shop')
    const user = userEvent.setup()
    const canvas = props({ selected: 'py:mod:shop.orders' })
    renderCodeMap(<CodeMapCanvas {...canvas} />)
    await tree()
    const node = await item('orders, module')
    node.focus()

    await user.keyboard('{Escape}')

    expect(canvas.onSelect).toHaveBeenCalledWith(null)
    expect(node).toHaveFocus()
  })

  describe('zoom and fit', () => {
    const fitted = () =>
      vi.waitFor(() =>
        expect(
          selectLayout(useCodeMapStore.getState(), 'repo', 'code')?.viewport,
        ).toBeTruthy(),
      )

    async function focusedForZoom() {
      // d3 cannot animate in a pane with no size, and reduced motion turns the animation off
      setMediaFeatures({ prefersReducedMotion: true })
      open('dir:src', 'py:pkg:shop')
      const user = userEvent.setup()
      const view = renderCodeMap(<CodeMapCanvas {...props()} />)
      await tree()
      await fitted()
      const node = await item('orders, module')
      node.focus()
      return { user, view, node }
    }

    it('zooms in on Plus and on Equals', async () => {
      const { user, view } = await focusedForZoom()
      const before = zoomOf(view.container)

      await user.keyboard('+')
      await vi.waitFor(() =>
        expect(zoomOf(view.container)).toBeGreaterThan(before),
      )
      const once = zoomOf(view.container)
      await user.keyboard('=')

      await vi.waitFor(() =>
        expect(zoomOf(view.container)).toBeGreaterThan(once),
      )
    })

    it('zooms out on Minus', async () => {
      const { user, view } = await focusedForZoom()
      const before = zoomOf(view.container)

      await user.keyboard('-')

      await vi.waitFor(() =>
        expect(zoomOf(view.container)).toBeLessThan(before),
      )
    })

    it('fits the whole map on F, outside packages included', async () => {
      const { user, view } = await focusedForZoom()
      // the first view is fitted to what the repository wrote, and may be larger than the whole map
      const firstView = zoomOf(view.container)
      await user.keyboard('+')
      await vi.waitFor(() =>
        expect(zoomOf(view.container)).toBeGreaterThan(firstView),
      )
      const zoomedIn = zoomOf(view.container)

      await user.keyboard('f')

      await vi.waitFor(() =>
        expect(zoomOf(view.container)).toBeLessThan(zoomedIn),
      )
      expect(zoomOf(view.container)).toBeLessThanOrEqual(firstView + 0.005)
    })

    it('fits the whole map on Shift 1, as Zoom to fit says', async () => {
      const { user, view } = await focusedForZoom()
      const firstView = zoomOf(view.container)
      await user.keyboard('+')
      await vi.waitFor(() =>
        expect(zoomOf(view.container)).toBeGreaterThan(firstView),
      )
      const zoomedIn = zoomOf(view.container)

      // the key is found by its place on the keyboard: a Shift 1 types `!` on some layouts
      await user.keyboard('{Shift>}[Digit1]{/Shift}')

      await vi.waitFor(() =>
        expect(zoomOf(view.container)).toBeLessThan(zoomedIn),
      )
      expect(zoomOf(view.container)).toBeLessThanOrEqual(firstView + 0.005)
    })

    it('zooms to 100% on Shift 0, as Zoom to 100% says', async () => {
      const { user, view } = await focusedForZoom()
      expect(zoomOf(view.container)).not.toBeCloseTo(1, 2)

      await user.keyboard('{Shift>}[Digit0]{/Shift}')

      await vi.waitFor(() => expect(zoomOf(view.container)).toBeCloseTo(1, 2))
    })

    // On Swiss German and Swiss French layouts `+` is Shift 1 and `=` is Shift 0 (German, Nordic and
    // Turkish Q have `=` on Shift 0): the character typed wins over the key's place
    it('zooms in on a Plus typed with Shift 1, and on an Equals typed with Shift 0', async () => {
      const { view, node } = await focusedForZoom()
      const before = zoomOf(view.container)

      fireEvent.keyDown(node, { key: '+', code: 'Digit1', shiftKey: true })
      await vi.waitFor(() =>
        expect(zoomOf(view.container)).toBeGreaterThan(before),
      )
      const once = zoomOf(view.container)
      fireEvent.keyDown(node, { key: '=', code: 'Digit0', shiftKey: true })

      await vi.waitFor(() =>
        expect(zoomOf(view.container)).toBeGreaterThan(once),
      )
    })

    it('zooms out by a step on a Minus typed with Shift 1, and does not fit', async () => {
      const { view, node } = await focusedForZoom()
      fireEvent.keyDown(node, { key: '!', code: 'Digit1', shiftKey: true })
      await frames()
      const fitted = zoomOf(view.container)
      fireEvent.keyDown(node, { key: '+', code: 'Equal', shiftKey: true })
      await vi.waitFor(() =>
        expect(zoomOf(view.container)).toBeGreaterThan(fitted),
      )
      fireEvent.keyDown(node, { key: '+', code: 'Equal', shiftKey: true })
      await frames()
      const before = zoomOf(view.container)

      fireEvent.keyDown(node, { key: '-', code: 'Digit1', shiftKey: true })

      // one step out from two steps in is still past the fit, which a fit would have gone back to
      await vi.waitFor(() =>
        expect(zoomOf(view.container)).toBeLessThan(before),
      )
      expect(zoomOf(view.container)).toBeGreaterThan(fitted + 0.005)
    })

    it('still fits on the `!` and zooms to 100% on the `)` of a US layout', async () => {
      const { view, node } = await focusedForZoom()
      const firstView = zoomOf(view.container)
      fireEvent.keyDown(node, { key: '+', code: 'Equal', shiftKey: true })
      await vi.waitFor(() =>
        expect(zoomOf(view.container)).toBeGreaterThan(firstView),
      )

      fireEvent.keyDown(node, { key: '!', code: 'Digit1', shiftKey: true })
      await vi.waitFor(() =>
        expect(zoomOf(view.container)).toBeLessThanOrEqual(firstView + 0.005),
      )
      fireEvent.keyDown(node, { key: ')', code: 'Digit0', shiftKey: true })

      await vi.waitFor(() => expect(zoomOf(view.container)).toBeCloseTo(1, 2))
    })

    // a regression guard: it passed as soon as it was written (Ctrl, Meta and Alt were already left to
    // the browser, and Shift with them is no exception)
    it('leaves Shift 1 and Shift 0 to the browser when another modifier is held', async () => {
      const { user, view } = await focusedForZoom()
      // away from both the fit and 100%, so a zoom that did happen would show
      const first = zoomOf(view.container)
      await user.keyboard('+')
      await vi.waitFor(() =>
        expect(zoomOf(view.container)).toBeGreaterThan(first),
      )
      const before = zoomOf(view.container)

      await user.keyboard('{Control>}{Shift>}[Digit1]{/Shift}{/Control}')
      await user.keyboard('{Alt>}{Shift>}[Digit0]{/Shift}{/Alt}')
      await user.keyboard('{Meta>}{Shift>}[Digit1]{/Shift}{/Meta}')
      await frames()

      expect(zoomOf(view.container)).toBe(before)
    })

    it('leaves a key with a modifier to the browser', async () => {
      const { user, view } = await focusedForZoom()
      const before = zoomOf(view.container)

      await user.keyboard('{Control>}={/Control}')
      await user.keyboard('{Meta>}-{/Meta}')

      expect(zoomOf(view.container)).toBe(before)
    })
  })

  describe('where the keys are heard', () => {
    it('hears nothing typed into a field', async () => {
      // d3 cannot animate in a pane with no size, and reduced motion turns the animation off
      setMediaFeatures({ prefersReducedMotion: true })
      open('dir:src')
      const user = userEvent.setup()
      const canvas = props()
      const view = renderCodeMap(
        <>
          <input aria-label="Elsewhere" />
          <CodeMapCanvas {...canvas} />
        </>,
      )
      await tree()

      // a zoom that is neither the fit nor 100%, so a Shift 1 or Shift 0 that was heard would show
      const first = zoomOf(view.container)
      await user.click(screen.getByRole('button', { name: 'Zoom in' }))
      await vi.waitFor(() =>
        expect(zoomOf(view.container)).toBeGreaterThan(first),
      )
      const before = zoomOf(view.container)

      await user.click(screen.getByRole('textbox', { name: 'Elsewhere' }))
      await user.keyboard('hv+-f')
      await user.keyboard('{Shift>}[Digit1][Digit0]{/Shift}')
      await frames()

      expect(screen.getByRole('textbox', { name: 'Elsewhere' })).toHaveValue(
        'hv+-f10',
      )
      expect(zoomOf(view.container)).toBe(before)
      expect(useLayoutStore.getState().canvasMode).toBe('select')
      expect(canvas.onSelect).not.toHaveBeenCalled()
    })

    it('hears nothing on the zoom controls', async () => {
      open('dir:src')
      const user = userEvent.setup()
      const canvas = props()
      renderCodeMap(<CodeMapCanvas {...canvas} />)
      await tree()

      screen.getByRole('button', { name: 'Zoom in' }).focus()
      await user.keyboard('h')

      expect(useLayoutStore.getState().canvasMode).toBe('select')
    })
  })

  describe('bringing the focused node into view', () => {
    type Viewport = { x: number; y: number; zoom: number }

    /** A canvas under its own provider, to move the view away before a key is pressed. */
    function renderMovable(ui: ReactElement) {
      let move: (viewport: Viewport) => Promise<unknown> = async () => {}
      let size = { width: 0, height: 0 }
      function Probe() {
        const flow = useReactFlow()
        const store = useStoreApi()
        move = (viewport) => flow.setViewport(viewport, { duration: 0 })
        useEffect(() => {
          const { width, height } = store.getState()
          size = { width, height }
        })
        return null
      }
      const view = renderCodeMap(
        <ReactFlowProvider>
          {ui}
          <Probe />
        </ReactFlowProvider>,
      )
      return {
        container: view.container,
        pan: (viewport: Viewport) =>
          act(async () => {
            await move(viewport)
          }),
        size: () => size,
      }
    }
    const transformOf = (container: HTMLElement) =>
      (
        container.querySelector<HTMLElement>('.react-flow__viewport')?.style
          .transform ?? ''
      )
        .match(/-?\d+(?:\.\d+)?/g)
        ?.map(Number) ?? []

    it('pans to a focused node that is out of view, and never zooms', async () => {
      setMediaFeatures({ prefersReducedMotion: true })
      open('dir:src', 'py:pkg:shop')
      const user = userEvent.setup()
      const view = renderMovable(<CodeMapCanvas {...props()} />)
      await tree()
      await vi.waitFor(() =>
        expect(
          selectLayout(useCodeMapStore.getState(), 'repo', 'code')?.viewport,
        ).toBeTruthy(),
      )
      const node = await item('orders, module')
      node.focus()
      const [, , zoom] = transformOf(view.container)
      // the map is a long way left of the pane
      await view.pan({ x: -9000, y: -9000, zoom: zoom ?? 1 })

      await user.keyboard('{ArrowDown}')

      const [x, y, after] = transformOf(view.container)
      expect(after).toBe(zoom)
      expect(x).toBeGreaterThan(-9000)
      expect(y).toBeGreaterThan(-9000)
    })
  })
})
