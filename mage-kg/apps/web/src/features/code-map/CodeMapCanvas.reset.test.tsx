import { act, fireEvent, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { renderCodeMap } from '@/test/codeMap'
import { setMediaFeatures } from '@/test/matchMedia'
import CodeMapCanvas, { type CodeMapCanvasProps } from './CodeMapCanvas'
import {
  disclosure,
  drawnTree,
  failingOn,
  open,
  placeOf,
  propsFor,
  renderPannable,
  shop,
  viewportNumbers,
} from './canvasTestSupport'
import { createSyncLayout } from './layout/syncLayout'
import type { LayoutEngine, LayoutInput, LayoutResult } from './layout/types'
import { selectLayout, selectPins, useCodeMapStore } from './useCodeMapStore'

describe('the code map canvas', () => {
  describe('resetting the layout', () => {
    const shift = { x: 120, y: 60 }

    /**
     * The synchronous engine, except that a layout asked for from scratch after the first (a reset:
     * no previous positions, no memory) puts every top-level node `shift` away, as a fresh layout
     * differs from an anchored one. It keeps what it was asked.
     */
    function resettingEngine(options: { holdReset?: boolean } = {}) {
      const real = createSyncLayout()
      const calls: LayoutInput[] = []
      let release = () => {}
      const engine: LayoutEngine & { calls: LayoutInput[] } = {
        calls,
        layout: async (input) => {
          calls.push(input)
          const result = await real.layout(input)
          const isReset = calls.length > 1 && input.memory === undefined
          if (!isReset) return result
          const moved = new Map(result.positions)
          for (const node of input.nodes) {
            const at = moved.get(node.id)
            if (node.parent === null && at !== undefined) {
              moved.set(node.id, { x: at.x + shift.x, y: at.y + shift.y })
            }
          }
          const laidOut = { ...result, positions: moved }
          if (!options.holdReset) return laidOut
          return new Promise<LayoutResult>((resolve) => {
            release = () => resolve(laidOut)
          })
        },
        dispose: () => {},
      }
      return { engine, calls, release: () => act(() => release()) }
    }

    /** What the header's menu does when `Reset layout` is chosen: asks the canvas, which answers
     * once its map is on screen. */
    async function chooseReset() {
      act(() => useCodeMapStore.getState().requestReset('repo'))
    }
    const fitted = () =>
      vi.waitFor(() =>
        expect(
          selectLayout(useCodeMapStore.getState(), 'repo', 'code')?.viewport,
        ).toBeTruthy(),
      )
    /** Where a top-level node is on screen: its canvas position through the view. */
    function screenOf(container: HTMLElement, id: string) {
      const [x = 0, y = 0, zoom = 1] = viewportNumbers(container) ?? []
      const at =
        placeOf(id)
          .match(/-?\d+(?:\.\d+)?/g)
          ?.map(Number) ?? []
      return { x: (at[0] ?? 0) * zoom + x, y: (at[1] ?? 0) * zoom + y }
    }

    async function drawn(
      options: Parameters<typeof renderPannable>[1],
      overrides: Partial<CodeMapCanvasProps> = {},
    ) {
      setMediaFeatures({ prefersReducedMotion: true })
      open('dir:src')
      const view = renderPannable(
        <CodeMapCanvas {...propsFor(overrides)} />,
        options,
      )
      await drawnTree()
      await fitted()
      return view
    }

    it('Reset layout clears the pins, and lays the map out with none', async () => {
      const { engine, calls } = resettingEngine()
      open('dir:src', 'py:pkg:shop')
      renderCodeMap(<CodeMapCanvas {...propsFor()} />, { engine })
      await drawnTree()
      act(() =>
        useCodeMapStore
          .getState()
          .moveNode('repo', 'code', 'dir:scripts', null, { x: 900, y: 900 }),
      )
      await vi.waitFor(() => expect(calls.at(-1)?.pins?.size).toBe(1))

      await chooseReset()

      await vi.waitFor(() =>
        expect(
          selectPins(useCodeMapStore.getState(), 'repo', 'code').size,
        ).toBe(0),
      )
      const laidOut = calls.at(-1)
      expect(laidOut?.previous.size).toBe(0)
      expect(laidOut?.memory).toBeUndefined()
      expect(laidOut?.pins?.size ?? 0).toBe(0)
    })

    it('is no control of the canvas: the header’s menu asks for it', async () => {
      await drawn({ engine: createSyncLayout() })

      expect(screen.queryByRole('button', { name: /Reset layout/ })).toBeNull()
      expect(screen.queryByRole('menu')).toBeNull()
    })

    it('asks for a reset from the header and answers it once the map is on screen', async () => {
      const { engine, calls } = resettingEngine()
      await drawn({ engine })

      act(() => useCodeMapStore.getState().requestReset('repo'))

      await vi.waitFor(() => expect(calls).toHaveLength(2))
      const asked = calls[1] as LayoutInput
      expect(asked.previous.size).toBe(0)
      expect(asked.memory).toBeUndefined()
      await vi.waitFor(() =>
        expect(useCodeMapStore.getState().resetRequest).toBeNull(),
      )
    })

    it('is not asked twice by one ask from the header', async () => {
      const { engine, calls } = resettingEngine()
      await drawn({ engine })

      act(() => useCodeMapStore.getState().requestReset('repo'))
      await vi.waitFor(() => expect(calls).toHaveLength(2))
      await vi.waitFor(() =>
        expect(useCodeMapStore.getState().resetRequest).toBeNull(),
      )

      expect(calls).toHaveLength(2)
    })

    it('waits for the map to be drawn when the header asks early', async () => {
      const { engine, calls } = resettingEngine()
      setMediaFeatures({ prefersReducedMotion: true })
      open('dir:src')
      renderPannable(<CodeMapCanvas {...propsFor()} />, { engine })

      // the canvas is mounted, and has asked its engine for the first layout, but has not drawn it
      act(() => useCodeMapStore.getState().requestReset('repo'))
      await drawnTree()

      await vi.waitFor(() => expect(calls.length).toBeGreaterThanOrEqual(2))
      await vi.waitFor(() =>
        expect(useCodeMapStore.getState().resetRequest).toBeNull(),
      )
    })

    it('drops an ask when the layout failed with no map on screen, so a later map is not reset', async () => {
      setMediaFeatures({ prefersReducedMotion: true })
      open('dir:src')
      const real = createSyncLayout()
      const calls: LayoutInput[] = []
      const engine: LayoutEngine = {
        layout: (input) => {
          calls.push(input)
          // the first layout dies; any later one is answered
          return calls.length === 1
            ? Promise.reject(new Error('the worker died'))
            : real.layout(input)
        },
        dispose: () => {},
      }
      const view = renderCodeMap(<CodeMapCanvas {...propsFor()} />, { engine })
      act(() => useCodeMapStore.getState().requestReset('repo'))

      expect(
        await screen.findByText('The code map could not be drawn'),
      ).toBeVisible()
      // nothing is left to reset: the ask goes, instead of waiting for a map that may come later
      await vi.waitFor(() =>
        expect(useCodeMapStore.getState().resetRequest).toBeNull(),
      )

      // a later map (the level changes) is drawn, and is not reset by the ask that went before it
      view.rerender(<CodeMapCanvas {...propsFor({ level: 'package' })} />)
      await drawnTree()
      await act(async () => {})
      expect(calls).toHaveLength(2)
    })

    it('drops an ask left over from before the canvas was mounted', async () => {
      const { engine, calls } = resettingEngine()
      // a header's ask while no map was on screen: the canvas that comes later is not its answer
      useCodeMapStore.getState().requestReset('repo')

      await drawn({ engine })

      expect(calls).toHaveLength(1)
      expect(useCodeMapStore.getState().resetRequest).toBeNull()
    })

    it('lays out from scratch: nothing to anchor to, and no memory', async () => {
      const { engine, calls } = resettingEngine()
      await drawn({ engine })

      await chooseReset()

      await vi.waitFor(() => expect(calls).toHaveLength(2))
      const asked = calls[1] as LayoutInput
      expect(asked.previous.size).toBe(0)
      expect(asked.memory).toBeUndefined()
      expect(asked.nodes.length).toBeGreaterThan(0)
    })

    it('moves the nodes to where the fresh layout puts them', async () => {
      const { engine } = resettingEngine()
      await drawn({ engine })
      const before = placeOf('dir:scripts')

      await chooseReset()

      await vi.waitFor(() => expect(placeOf('dir:scripts')).not.toBe(before))
    })

    it('keeps the selected node where it is on screen', async () => {
      const { engine } = resettingEngine()
      const view = await drawn({ engine }, { selected: 'dir:scripts' })
      const before = screenOf(view.container, 'dir:scripts')
      const placed = placeOf('dir:scripts')

      await chooseReset()

      await vi.waitFor(() => expect(placeOf('dir:scripts')).not.toBe(placed))
      await vi.waitFor(() =>
        expect(screenOf(view.container, 'dir:scripts')).toEqual(before),
      )
    })

    it('keeps the node that last had focus when nothing is selected', async () => {
      const { engine } = resettingEngine()
      const view = await drawn({ engine })
      const scripts = await screen.findByRole('treeitem', {
        name: /^scripts, folder/,
      })
      scripts.focus()
      const before = screenOf(view.container, 'dir:scripts')
      const placed = placeOf('dir:scripts')

      await chooseReset()

      await vi.waitFor(() => expect(placeOf('dir:scripts')).not.toBe(placed))
      await vi.waitFor(() =>
        expect(screenOf(view.container, 'dir:scripts')).toEqual(before),
      )
    })

    it('never fits the view and never changes the zoom', async () => {
      const { engine } = resettingEngine()
      const view = await drawn({ engine }, { selected: 'dir:scripts' })
      const fitsBefore = view.fits()
      const zoom = viewportNumbers(view.container)?.[2]
      const placed = placeOf('dir:scripts')

      await chooseReset()
      await vi.waitFor(() => expect(placeOf('dir:scripts')).not.toBe(placed))

      expect(view.fits()).toBe(fitsBefore)
      expect(viewportNumbers(view.container)?.[2]).toBe(zoom)
    })

    it('replaces the repository’s saved positions and memory, and no other’s', async () => {
      const { engine } = resettingEngine()
      useCodeMapStore.getState().seed('other', new Set(['dir:src']))
      useCodeMapStore.getState().saveLayout('other', 'code', new Map(), {
        sizes: new Map(),
        parents: new Map(),
        expansions: new Map(),
      })
      const otherBefore = selectLayout(
        useCodeMapStore.getState(),
        'other',
        'code',
      )
      await drawn({ engine })
      const anchored = selectLayout(useCodeMapStore.getState(), 'repo', 'code')

      await chooseReset()

      await vi.waitFor(() => {
        const saved = selectLayout(useCodeMapStore.getState(), 'repo', 'code')
        expect(saved).not.toBe(anchored)
        expect(saved?.positions.get('dir:scripts')).toEqual({
          x: (anchored?.positions.get('dir:scripts')?.x ?? 0) + shift.x,
          y: (anchored?.positions.get('dir:scripts')?.y ?? 0) + shift.y,
        })
        expect(saved?.memory?.sizes.size).toBeGreaterThan(0)
      })
      expect(selectLayout(useCodeMapStore.getState(), 'other', 'code')).toBe(
        otherBefore,
      )
    })

    it('runs only when asked', async () => {
      const { engine, calls } = resettingEngine()
      await drawn({ engine })

      // an expand is a layout, but not a reset: it is anchored, with the memory
      fireEvent.click(disclosure(await shop()))
      await vi.waitFor(() => expect(calls).toHaveLength(2))

      expect((calls[1] as LayoutInput).memory).toBeDefined()
      expect((calls[1] as LayoutInput).previous.size).toBeGreaterThan(0)
    })

    it('does nothing when asked again while it runs, and runs again once it is done', async () => {
      const { engine, calls, release } = resettingEngine({ holdReset: true })
      await drawn({ engine })

      await chooseReset()
      await vi.waitFor(() => expect(calls).toHaveLength(2))
      await chooseReset()
      // the ask is answered, and refused, while the first is under way
      await vi.waitFor(() =>
        expect(useCodeMapStore.getState().resetRequest).toBeNull(),
      )
      expect(calls).toHaveLength(2)

      await release()
      await vi.waitFor(() =>
        expect(
          selectLayout(useCodeMapStore.getState(), 'repo', 'code'),
        ).toBeDefined(),
      )
      await chooseReset()
      await vi.waitFor(() => expect(calls).toHaveLength(3))
      await release()
    })

    it('is superseded safely by a newer layout', async () => {
      const { engine, calls, release } = resettingEngine({ holdReset: true })
      await drawn({ engine })
      await chooseReset()
      await vi.waitFor(() => expect(calls).toHaveLength(2))

      // the user opens a package while the reset is still running: that layout is the newer one
      fireEvent.click(disclosure(await shop()))

      expect(
        await screen.findByRole('treeitem', { name: 'orders, module' }),
      ).toBeVisible()
      await vi.waitFor(() => expect(calls).toHaveLength(3))
      const saved = selectLayout(useCodeMapStore.getState(), 'repo', 'code')
      expect(saved?.positions.has('py:mod:shop.orders')).toBe(true)

      // the late answer of the reset is not applied over the newer map
      const settled = placeOf('dir:scripts')
      await release()
      expect(placeOf('dir:scripts')).toBe(settled)
      // (the saved viewport may be written again by a move that ends meanwhile: that is a new saved
      // object around the same positions and memory)
      const after = selectLayout(useCodeMapStore.getState(), 'repo', 'code')
      expect(after?.positions).toBe(saved?.positions)
      expect(after?.memory).toBe(saved?.memory)
    })

    it('says so when the reset fails, keeps the map, and is ready again', async () => {
      await drawn({ engine: failingOn(2) })

      await chooseReset()

      expect(await screen.findByRole('alert')).toHaveTextContent(
        'The code map could not be redrawn',
      )
      expect(await shop()).toBeVisible()
    })

    describe('the busy state', () => {
      const busy = () => useCodeMapStore.getState().resetting.has('repo')

      it('begins when the ask is made and ends when the new layout lands', async () => {
        const { engine, calls, release } = resettingEngine({ holdReset: true })
        await drawn({ engine })
        expect(busy()).toBe(false)

        await chooseReset()
        expect(busy()).toBe(true)
        await vi.waitFor(() => expect(calls).toHaveLength(2))
        expect(busy()).toBe(true)

        await release()
        await vi.waitFor(() => expect(busy()).toBe(false))
      })

      it('ends once when asked again while it runs', async () => {
        const { engine, calls, release } = resettingEngine({ holdReset: true })
        await drawn({ engine })
        const changes: boolean[] = []
        const unsubscribe = useCodeMapStore.subscribe((state, before) => {
          const now = state.resetting.has('repo')
          if (now !== before.resetting.has('repo')) changes.push(now)
        })
        try {
          await chooseReset()
          await vi.waitFor(() => expect(calls).toHaveLength(2))
          await chooseReset()
          await vi.waitFor(() =>
            expect(useCodeMapStore.getState().resetRequest).toBeNull(),
          )
          expect(busy()).toBe(true)

          await release()
          await vi.waitFor(() => expect(busy()).toBe(false))
          await act(async () => {})
        } finally {
          unsubscribe()
        }

        expect(changes).toEqual([true, false])
        expect(calls).toHaveLength(2)
      })

      it('ends when the reset fails', async () => {
        await drawn({ engine: failingOn(2) })
        const changes: boolean[] = []
        const unsubscribe = useCodeMapStore.subscribe((state, before) => {
          const now = state.resetting.has('repo')
          if (now !== before.resetting.has('repo')) changes.push(now)
        })
        try {
          await chooseReset()

          expect(await screen.findByRole('alert')).toBeVisible()
        } finally {
          unsubscribe()
        }

        expect(changes).toEqual([true, false])
        expect(busy()).toBe(false)
      })

      it('ends when a newer layout answers in its place', async () => {
        const { engine, calls } = resettingEngine({ holdReset: true })
        await drawn({ engine })
        await chooseReset()
        await vi.waitFor(() => expect(calls).toHaveLength(2))
        expect(busy()).toBe(true)

        fireEvent.click(disclosure(await shop()))

        await vi.waitFor(() => expect(calls).toHaveLength(3))
        await vi.waitFor(() => expect(busy()).toBe(false))
      })

      it('ends when the canvas goes away before the layout lands', async () => {
        const { engine, calls } = resettingEngine({ holdReset: true })
        const view = await drawn({ engine })
        await chooseReset()
        await vi.waitFor(() => expect(calls).toHaveLength(2))
        expect(busy()).toBe(true)

        view.unmount()

        expect(busy()).toBe(false)
      })

      it('ends when the canvas turns to another repository before the layout lands', async () => {
        const { engine, calls } = resettingEngine({ holdReset: true })
        const view = await drawn({ engine })
        await chooseReset()
        await vi.waitFor(() => expect(calls).toHaveLength(2))
        expect(busy()).toBe(true)

        view.rerender(
          <CodeMapCanvas {...propsFor({ repositoryId: 'other' })} />,
        )

        // the held answer is not this canvas's to wait for any more
        expect(busy()).toBe(false)
      })

      it('never begins for an ask that no map is there to answer', async () => {
        setMediaFeatures({ prefersReducedMotion: true })
        open('dir:src')
        const engine: LayoutEngine = {
          layout: () => Promise.reject(new Error('the worker died')),
          dispose: () => {},
        }
        renderCodeMap(<CodeMapCanvas {...propsFor()} />, { engine })
        act(() => useCodeMapStore.getState().requestReset('repo'))

        expect(
          await screen.findByText('The code map could not be drawn'),
        ).toBeVisible()
        await vi.waitFor(() =>
          expect(useCodeMapStore.getState().resetRequest).toBeNull(),
        )
        expect(busy()).toBe(false)
      })

      it('never begins for an ask left over from before the canvas was mounted', async () => {
        const { engine } = resettingEngine()
        useCodeMapStore.getState().requestReset('repo')

        await drawn({ engine })

        expect(busy()).toBe(false)
      })
    })
  })
})
