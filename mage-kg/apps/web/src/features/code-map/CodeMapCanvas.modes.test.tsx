import { act, fireEvent, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { useLayoutStore } from '@/shared/layout/layoutStore'
import { renderCodeMap } from '@/test/codeMap'
import { setMediaFeatures } from '@/test/matchMedia'
import CodeMapCanvas from './CodeMapCanvas'
import {
  drawnTree,
  open,
  placeOf,
  propsFor,
  renderPannable,
  viewportNumbers,
} from './canvasTestSupport'
import { selectLayout, selectPins, useCodeMapStore } from './useCodeMapStore'

describe('the code map canvas', () => {
  describe('the pointer modes, the lock and the grid', () => {
    const store = () => useCodeMapStore.getState()
    const drawnAt = (id: string) =>
      (placeOf(id).match(/-?\d+(?:\.\d+)?/g) ?? []).map(Number)
    // the same pointer as the drag tests in CodeMapCanvas.test.tsx: d3 follows it on the press's window
    const START = { clientX: 200, clientY: 200 }
    function mouse(type: string, by: { x: number; y: number }) {
      const event = new MouseEvent(type, {
        bubbles: true,
        cancelable: true,
        button: 0,
        clientX: START.clientX + by.x,
        clientY: START.clientY + by.y,
      })
      Object.defineProperty(event, 'view', { value: window })
      return event
    }
    const STARTED = { x: 5, y: 0 }
    const past = (by: { x: number; y: number }) => ({
      x: STARTED.x + by.x,
      y: STARTED.y + by.y,
    })
    function dragBy(target: Element, by: { x: number; y: number }) {
      fireEvent(target, mouse('mousedown', { x: 0, y: 0 }))
      fireEvent(window, mouse('mousemove', STARTED))
      fireEvent(window, mouse('mousemove', past(by)))
      fireEvent(window, mouse('mouseup', past(by)))
    }
    async function drawnAtFullSize() {
      // a drop lands where the pointer let go, unless a test turns Snap to grid on
      useLayoutStore.setState({ snapToGrid: false })
      setMediaFeatures({ prefersReducedMotion: true })
      open('dir:src', 'py:pkg:shop')
      const view = renderPannable(<CodeMapCanvas {...propsFor()} />)
      await drawnTree()
      await vi.waitFor(() =>
        expect(selectLayout(store(), 'repo', 'code')?.viewport).toBeTruthy(),
      )
      await view.pan({ x: 0, y: 0, zoom: 1 })
      await vi.waitFor(() =>
        expect(viewportNumbers(view.container)).toEqual([0, 0, 1]),
      )
      return view
    }
    const orders = () =>
      screen.findByRole('treeitem', { name: 'orders, module' })
    const paneOf = (container: HTMLElement) =>
      container.querySelector('.react-flow__pane') as HTMLElement

    describe('Pan', () => {
      it('pans on a drag that starts on a node, and moves no node', async () => {
        useLayoutStore.setState({ canvasMode: 'pan' })
        const view = await drawnAtFullSize()
        const before = drawnAt('py:mod:shop.orders')

        dragBy(await orders(), { x: 80, y: 30 })

        await vi.waitFor(() =>
          expect(viewportNumbers(view.container)).toEqual([
            past({ x: 80, y: 30 }).x,
            past({ x: 80, y: 30 }).y,
            1,
          ]),
        )
        expect(selectPins(store(), 'repo', 'code').size).toBe(0)
        expect(drawnAt('py:mod:shop.orders')).toEqual(before)
      })

      it('selects nothing on a click, on a node or on empty canvas', async () => {
        useLayoutStore.setState({ canvasMode: 'pan' })
        const onSelect = vi.fn()
        open('dir:src', 'py:pkg:shop')
        const view = renderCodeMap(
          <CodeMapCanvas {...propsFor({ onSelect })} />,
        )
        await drawnTree()
        const item = await orders()

        fireEvent(item, mouse('mousedown', { x: 0, y: 0 }))
        fireEvent(window, mouse('mouseup', { x: 0, y: 0 }))
        fireEvent(item, mouse('click', { x: 0, y: 0 }))
        fireEvent.click(paneOf(view.container))

        expect(onSelect).not.toHaveBeenCalled()
      })

      it('leaves the keyboard tree alone: Enter still selects', async () => {
        useLayoutStore.setState({ canvasMode: 'pan' })
        const onSelect = vi.fn()
        const user = userEvent.setup()
        open('dir:src', 'py:pkg:shop')
        renderCodeMap(<CodeMapCanvas {...propsFor({ onSelect })} />)
        await drawnTree()
        ;(await orders()).focus()

        await user.keyboard('{Enter}')

        expect(onSelect).toHaveBeenCalledWith('py:mod:shop.orders')
      })

      it('shows a grab hand over the nodes, and a closed one while it pans', async () => {
        useLayoutStore.setState({ canvasMode: 'pan' })
        open('dir:src')
        renderCodeMap(<CodeMapCanvas {...propsFor()} />)
        await drawnTree()

        const node = screen.getByTestId('rf__node-dir:src')
        expect(node).toHaveClass('cursor-grab', 'active:cursor-grabbing')
      })

      it('gives the grab hand back to React Flow in Select, and takes it when Pan is chosen', async () => {
        open('dir:src')
        renderCodeMap(<CodeMapCanvas {...propsFor()} />)
        await drawnTree()
        expect(screen.getByTestId('rf__node-dir:src')).not.toHaveClass(
          'cursor-grab',
        )

        act(() => useLayoutStore.getState().setCanvasMode('pan'))

        await vi.waitFor(() =>
          expect(screen.getByTestId('rf__node-dir:src')).toHaveClass(
            'cursor-grab',
          ),
        )
      })
    })

    describe('the lock', () => {
      it('lets no node be dragged', async () => {
        useLayoutStore.setState({ nodesLocked: true })
        await drawnAtFullSize()
        const before = drawnAt('py:mod:shop.orders')

        dragBy(await orders(), { x: 120, y: 40 })

        expect(selectPins(store(), 'repo', 'code').size).toBe(0)
        expect(drawnAt('py:mod:shop.orders')).toEqual(before)
      })

      it('still pans, and zooms', async () => {
        useLayoutStore.setState({ nodesLocked: true })
        const user = userEvent.setup()
        const view = await drawnAtFullSize()

        dragBy(paneOf(view.container), { x: 40, y: 10 })
        await vi.waitFor(() =>
          expect(viewportNumbers(view.container)).toEqual([
            past({ x: 40, y: 10 }).x,
            past({ x: 40, y: 10 }).y,
            1,
          ]),
        )
        await user.click(screen.getByRole('button', { name: 'Zoom in' }))

        await vi.waitFor(() =>
          expect(viewportNumbers(view.container)?.[2]).toBeGreaterThan(1),
        )
      })

      it('still selects', async () => {
        useLayoutStore.setState({ nodesLocked: true })
        const onSelect = vi.fn()
        open('dir:src', 'py:pkg:shop')
        renderCodeMap(<CodeMapCanvas {...propsFor({ onSelect })} />)
        await drawnTree()
        const item = await orders()

        fireEvent(item, mouse('mousedown', { x: 0, y: 0 }))
        fireEvent(window, mouse('mouseup', { x: 0, y: 0 }))
        fireEvent(item, mouse('click', { x: 0, y: 0 }))

        expect(onSelect).toHaveBeenLastCalledWith('py:mod:shop.orders')
      })

      it('lets a node be dragged again once it is unlocked', async () => {
        useLayoutStore.setState({ nodesLocked: false })
        await drawnAtFullSize()

        dragBy(await orders(), { x: 120, y: 40 })

        expect(selectPins(store(), 'repo', 'code').size).toBe(1)
      })
    })

    describe('Snap to grid', () => {
      it('snaps a drop to the 16 px grid when it is on', async () => {
        await drawnAtFullSize()
        useLayoutStore.setState({ snapToGrid: true })
        const [x0 = 0, y0 = 0] = drawnAt('py:mod:shop.orders')
        // a drop that is 5 px past a grid line, so that snapping has something to do
        const dx = 112 + ((5 - (Math.round(x0) % 16) + 16) % 16)
        const dy = 112 + ((5 - (Math.round(y0) % 16) + 16) % 16)

        dragBy(await orders(), { x: dx, y: dy })

        const snapped = [
          16 * Math.round((x0 + dx) / 16),
          16 * Math.round((y0 + dy) / 16),
        ]
        await vi.waitFor(() =>
          expect(drawnAt('py:mod:shop.orders')).toEqual(snapped),
        )
        expect(snapped).not.toEqual([x0 + dx, y0 + dy])
        expect(
          selectPins(store(), 'repo', 'code').has('py:mod:shop.orders'),
        ).toBe(true)
      })

      it('drops where the pointer let go when it is off', async () => {
        await drawnAtFullSize()
        const [x0 = 0, y0 = 0] = drawnAt('py:mod:shop.orders')

        dragBy(await orders(), { x: 123, y: 37 })

        await vi.waitFor(() =>
          expect(drawnAt('py:mod:shop.orders')).toEqual([x0 + 123, y0 + 37]),
        )
      })
    })
  })
})
