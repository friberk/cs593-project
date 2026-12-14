import { create } from 'zustand'
import {
  createJSONStorage,
  persist,
  type StateStorage,
} from 'zustand/middleware'

/** What a drag on the canvas does: `select` moves a node (and pans over empty canvas), `pan` pans
 * wherever it starts and selects nothing. A stored `hand` (what `pan` was called) is not migrated:
 * it is not a mode, so the saved value falls back to `select`. */
export type CanvasMode = 'select' | 'pan'

const CANVAS_MODES: readonly CanvasMode[] = ['select', 'pan']

type LayoutData = {
  sidebarOpen: boolean
  /** Whether the code map draws its minimap: the header menu's `Minimap`, an app-wide preference. */
  minimapOpen: boolean
  /** The canvas pill's `Select` or `Pan`, an app-wide preference. */
  canvasMode: CanvasMode
  /** The pill's lock: no node can be dragged. Selecting, panning and zooming still work. */
  nodesLocked: boolean
  /** The header menu's `Snap to grid`: a drag lands on the canvas's 16 px dot grid. */
  snapToGrid: boolean
}

export type LayoutState = LayoutData & {
  setSidebarOpen(open: boolean): void
  setMinimapOpen(open: boolean): void
  setCanvasMode(mode: CanvasMode): void
  setNodesLocked(locked: boolean): void
  setSnapToGrid(snap: boolean): void
}

const STORAGE_KEY = 'mage-layout'

export function layoutDefaults(): LayoutData {
  return {
    sidebarOpen: true,
    minimapOpen: true,
    canvasMode: 'select',
    nodesLocked: false,
    snapToGrid: true,
  }
}

// Storage can be blocked (private mode, site data off): the layout then lives in memory only.
const guardedStorage: StateStorage = {
  getItem(name) {
    try {
      return localStorage.getItem(name)
    } catch {
      return null
    }
  },
  setItem(name, value) {
    try {
      localStorage.setItem(name, value)
    } catch {
      // Ignored: see above.
    }
  },
  removeItem(name) {
    try {
      localStorage.removeItem(name)
    } catch {
      // Ignored: see above.
    }
  },
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

// Stored state is untrusted (older shapes, hand edits): keep each field only when it is valid.
function validPersisted(persisted: unknown): Partial<LayoutData> {
  if (!isRecord(persisted)) return {}
  const valid: Partial<LayoutData> = {}
  if (typeof persisted.sidebarOpen === 'boolean')
    valid.sidebarOpen = persisted.sidebarOpen
  if (typeof persisted.minimapOpen === 'boolean')
    valid.minimapOpen = persisted.minimapOpen
  const mode = CANVAS_MODES.find(
    (candidate) => candidate === persisted.canvasMode,
  )
  if (mode !== undefined) valid.canvasMode = mode
  if (typeof persisted.nodesLocked === 'boolean')
    valid.nodesLocked = persisted.nodesLocked
  if (typeof persisted.snapToGrid === 'boolean')
    valid.snapToGrid = persisted.snapToGrid
  return valid
}

export function createLayoutStore() {
  return create<LayoutState>()(
    persist(
      (set) => ({
        ...layoutDefaults(),
        setSidebarOpen: (sidebarOpen) => set({ sidebarOpen }),
        setMinimapOpen: (minimapOpen) => set({ minimapOpen }),
        setCanvasMode: (canvasMode) => set({ canvasMode }),
        setNodesLocked: (nodesLocked) => set({ nodesLocked }),
        setSnapToGrid: (snapToGrid) => set({ snapToGrid }),
      }),
      {
        name: STORAGE_KEY,
        storage: createJSONStorage(() => guardedStorage),
        partialize: ({
          sidebarOpen,
          minimapOpen,
          canvasMode,
          nodesLocked,
          snapToGrid,
        }) => ({
          sidebarOpen,
          minimapOpen,
          canvasMode,
          nodesLocked,
          snapToGrid,
        }),
        merge: (persisted, current) => ({
          ...current,
          ...validPersisted(persisted),
        }),
      },
    ),
  )
}

export const useLayoutStore = createLayoutStore()
