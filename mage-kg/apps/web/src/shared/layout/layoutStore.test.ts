import { afterEach, describe, expect, it, vi } from 'vitest'
import { createLayoutStore } from './layoutStore'

const KEY = 'mage-layout'

afterEach(() => {
  vi.restoreAllMocks()
})

describe('layoutStore', () => {
  it('defaults the sidebar open', () => {
    expect(createLayoutStore().getState().sidebarOpen).toBe(true)
  })

  it('remembers a closed sidebar under mage-layout', () => {
    createLayoutStore().getState().setSidebarOpen(false)

    const stored = JSON.parse(localStorage.getItem(KEY) ?? 'null')
    expect(stored.state.sidebarOpen).toBe(false)
    expect(createLayoutStore().getState().sidebarOpen).toBe(false)
  })

  it('shows the minimap until the user hides it', () => {
    expect(createLayoutStore().getState().minimapOpen).toBe(true)
  })

  it('remembers a hidden minimap', () => {
    createLayoutStore().getState().setMinimapOpen(false)

    expect(createLayoutStore().getState().minimapOpen).toBe(false)
  })

  it('shows the minimap when the saved choice is not a boolean', () => {
    localStorage.setItem(
      KEY,
      JSON.stringify({ state: { minimapOpen: 'no' }, version: 0 }),
    )

    expect(createLayoutStore().getState().minimapOpen).toBe(true)
  })

  describe('the canvas preferences', () => {
    it('starts in Select, with the node positions unlocked and snapping to the grid', () => {
      const state = createLayoutStore().getState()

      expect(state.canvasMode).toBe('select')
      expect(state.nodesLocked).toBe(false)
      expect(state.snapToGrid).toBe(true)
    })

    it('remembers the Pan mode', () => {
      createLayoutStore().getState().setCanvasMode('pan')

      expect(createLayoutStore().getState().canvasMode).toBe('pan')
    })

    it('remembers a lock on the node positions', () => {
      createLayoutStore().getState().setNodesLocked(true)

      expect(createLayoutStore().getState().nodesLocked).toBe(true)
    })

    it('remembers that snapping to the grid is off', () => {
      createLayoutStore().getState().setSnapToGrid(false)

      expect(createLayoutStore().getState().snapToGrid).toBe(false)
    })

    it.each([
      ['canvasMode', 'grab', 'select'],
      // `pan` was `hand`; a stored `hand` is not migrated
      ['canvasMode', 'hand', 'select'],
      ['nodesLocked', 'yes', false],
      ['snapToGrid', 0, true],
    ])(
      'falls back to the default when the saved %s is not valid',
      (key, saved, fallback) => {
        localStorage.setItem(
          KEY,
          JSON.stringify({ state: { [key]: saved }, version: 0 }),
        )

        expect(createLayoutStore().getState()).toMatchObject({
          [key]: fallback,
        })
      },
    )
  })

  it('keeps no state for the details: the card follows the selection in the URL', () => {
    const state = createLayoutStore().getState()

    expect(
      Object.keys(state).filter((key) => /inspector|layouts/i.test(key)),
    ).toEqual([])
  })

  describe('a persisted layout from before', () => {
    const BEFORE = {
      state: {
        sidebarOpen: false,
        minimapOpen: false,
        inspectorOpen: false,
        layouts: { workspace: { main: 70, inspector: 30 } },
      },
      version: 0,
    }

    it('ignores the inspector fields and keeps the rest', () => {
      localStorage.setItem(KEY, JSON.stringify(BEFORE))

      const state = createLayoutStore().getState()

      expect(state.sidebarOpen).toBe(false)
      expect(state.minimapOpen).toBe(false)
      expect(state).not.toHaveProperty('inspectorOpen')
      expect(state).not.toHaveProperty('inspectorSheetOpen')
      expect(state).not.toHaveProperty('layouts')
    })

    it('drops the inspector fields from storage the next time it writes', () => {
      localStorage.setItem(KEY, JSON.stringify(BEFORE))

      createLayoutStore().getState().setSidebarOpen(true)

      const stored = JSON.parse(localStorage.getItem(KEY) ?? 'null')
      expect(stored.state).toEqual({
        sidebarOpen: true,
        minimapOpen: false,
        canvasMode: 'select',
        nodesLocked: false,
        snapToGrid: true,
      })
    })
  })

  describe('falls back to defaults on invalid stored state', () => {
    it.each([
      ['invalid JSON', '{not json'],
      ['a wrongly typed field', '{"state":{"sidebarOpen":"yes"}}'],
      ['a non-object state', '{"state":42}'],
    ])('%s', (_label, raw) => {
      localStorage.setItem(KEY, raw)
      const state = createLayoutStore().getState()
      expect(state.sidebarOpen).toBe(true)
      expect(state.minimapOpen).toBe(true)
    })

    it('keeps the valid fields of a partly valid state', () => {
      localStorage.setItem(
        KEY,
        JSON.stringify({ state: { sidebarOpen: false, minimapOpen: 'yes' } }),
      )
      const state = createLayoutStore().getState()
      expect(state.sidebarOpen).toBe(false)
      expect(state.minimapOpen).toBe(true)
    })
  })

  it('works when storage throws', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new DOMException('blocked', 'SecurityError')
    })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('blocked', 'SecurityError')
    })

    const store = createLayoutStore()
    expect(store.getState().sidebarOpen).toBe(true)
    store.getState().setSidebarOpen(false)
    expect(store.getState().sidebarOpen).toBe(false)
  })
})
