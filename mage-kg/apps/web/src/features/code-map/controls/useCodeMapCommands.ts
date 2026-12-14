import { type RefObject, useMemo, useRef } from 'react'
import { useContextualCommands } from '@/shared/commands/contextual'
import type { Command } from '@/shared/commands/registry'
import { useLayoutStore } from '@/shared/layout/layoutStore'
import { MODE_SHORTCUTS, ZOOM_SHORTCUTS } from '@/shared/ui/canvas/canvasModes'
import {
  holds,
  LAYER_NAMES,
  type LayerCounts,
  type LayerKey,
  type Layers,
} from '../layers'
import type { Level } from '../projection/types'
import { useCodeMapStore } from '../useCodeMapStore'
import type { FlowApi } from './FlowBridge'

const NONE: Command[] = []

/**
 * The code map's commands in the palette (PRODUCT.md principle 4: everything reachable from the
 * keyboard), registered only while `enabled` (a map is on screen) and gone when the canvas goes:
 * the other level, test code shown or hidden, `Zoom to fit` (Shift 1) and `Zoom to 100%`
 * (Shift 0), the other pointer mode (`Pan`, H, while the pointer is Select, and `Select`, V, while
 * it is Pan), the lock on the node positions, snap to
 * grid, and reset. A title names what the command will do, so it changes with the state it reads
 * (`Show test code`, then `Hide test code`).
 */
export function useCodeMapCommands({
  enabled,
  repositoryId,
  level,
  showTests,
  onLevelChange,
  flow,
  reset,
  resetting,
}: {
  enabled: boolean
  repositoryId: string
  level: Level
  showTests: boolean
  onLevelChange?: ((level: Level) => void) | undefined
  flow: RefObject<FlowApi | null>
  reset: () => void
  resetting: boolean
}) {
  // The pill's preferences, which the commands read for their titles and flip through the store.
  const mode = useLayoutStore((state) => state.canvasMode)
  const locked = useLayoutStore((state) => state.nodesLocked)
  const snapToGrid = useLayoutStore((state) => state.snapToGrid)
  // The commands call the latest handlers through a ref, so a parent that builds its callbacks
  // inline does not change them: a changed list is registered, which draws the page that lists it
  // again, which would change the list again.
  const handlers = useRef({ onLevelChange, reset })
  handlers.current = { onLevelChange, reset }
  const hasLevel = onLevelChange !== undefined

  const commands = useMemo<Command[]>(() => {
    if (!enabled) return NONE
    const here = {
      group: 'Code map',
      isAvailable: () => true,
    } as const
    const list: Command[] = []
    if (hasLevel) {
      const other: Level = level === 'module' ? 'package' : 'module'
      list.push({
        ...here,
        id: 'code-map.level',
        title: level === 'module' ? 'Show packages only' : 'Show modules',
        keywords: ['level', 'packages', 'modules', 'folders'],
        run: () => handlers.current.onLevelChange?.(other),
      })
    }
    list.push(
      {
        ...here,
        id: 'code-map.tests',
        title: showTests ? 'Hide test code' : 'Show test code',
        keywords: ['filter', 'tests', 'pytest'],
        run: () =>
          useCodeMapStore.getState().setShowTests(repositoryId, !showTests),
      },
      {
        ...here,
        id: 'code-map.fit',
        title: 'Zoom to fit',
        // the keys are the canvas's own (heard on a node of the map): shown, not bound
        shortcut: ZOOM_SHORTCUTS.fit,
        bindGlobally: false,
        keywords: ['fit', 'view', 'centre', 'whole map', 'pane'],
        run: () => flow.current?.fit(),
      },
      {
        ...here,
        id: 'code-map.zoom-100',
        title: 'Zoom to 100%',
        shortcut: ZOOM_SHORTCUTS.actual,
        bindGlobally: false,
        keywords: ['zoom', 'actual size', 'reset zoom', '100'],
        run: () => flow.current?.zoomTo(1),
      },
      mode === 'select'
        ? {
            ...here,
            id: 'code-map.mode-pan',
            title: 'Switch to Pan',
            // the letters are the canvas's own keys (heard on a node of the map): shown, not bound
            shortcut: MODE_SHORTCUTS.pan,
            bindGlobally: false,
            keywords: ['pointer', 'mode', 'pan', 'grab', 'drag'],
            run: () => useLayoutStore.getState().setCanvasMode('pan'),
          }
        : {
            ...here,
            id: 'code-map.mode-select',
            title: 'Switch to Select',
            shortcut: MODE_SHORTCUTS.select,
            bindGlobally: false,
            keywords: ['pointer', 'mode', 'move', 'drag', 'cursor'],
            run: () => useLayoutStore.getState().setCanvasMode('select'),
          },
      {
        ...here,
        id: 'code-map.lock',
        title: locked ? 'Unlock node positions' : 'Lock node positions',
        keywords: ['lock', 'freeze', 'drag', 'move'],
        run: () => useLayoutStore.getState().setNodesLocked(!locked),
      },
      {
        ...here,
        id: 'code-map.snap',
        title: snapToGrid ? 'Turn snap to grid off' : 'Turn snap to grid on',
        keywords: ['grid', 'snap', 'align', 'drag'],
        run: () => useLayoutStore.getState().setSnapToGrid(!snapToGrid),
      },
      {
        ...here,
        id: 'code-map.reset',
        title: 'Reset the code map layout',
        // `tidy` is what the action was called: a search alias, so the palette still finds it
        keywords: ['layout', 'arrange', 'gaps', 'reset', 'tidy'],
        isEnabled: () => !resetting,
        disabledReason: 'Resetting layout…',
        run: () => handlers.current.reset(),
      },
    )
    return list
  }, [
    enabled,
    repositoryId,
    level,
    showTests,
    hasLevel,
    mode,
    locked,
    snapToGrid,
    flow,
    resetting,
  ])

  useContextualCommands(commands)
}

/** What the palette says a layer has none of, when it holds nothing. */
const EMPTY_REASON: Readonly<Record<LayerKey, string>> = {
  code: 'No code in this repository yet',
  structural: 'No structural model yet',
  behavioral: 'No behavioral models yet',
  quantitative: 'No quantitative models yet',
}

const LAYER_KEYWORDS = ['layer', 'show', 'hide', 'model', 'map']

/**
 * The palette's one-step command for each layer (`Hide code`, `Show structural model`): the same
 * choice as the "…" menu's, in one step instead of two. Registered by the pane that holds the
 * canvas, not by the canvas, because with the code off there is no canvas and `Show code` must
 * still be there. A layer with nothing in it has its command disabled, with the reason.
 */
export function useLayerCommands({
  repositoryId,
  layers,
  counts,
}: {
  repositoryId: string
  layers: Layers
  counts: LayerCounts
}) {
  const { codeHeld, structural, behavioral, quantitative } = counts
  const commands = useMemo<Command[]>(() => {
    const held: LayerCounts = {
      code: 0,
      codeHeld,
      structural,
      behavioral,
      quantitative,
    }
    return (Object.keys(LAYER_NAMES) as LayerKey[]).map((key) => {
      const empty = !holds(held, key)
      // an empty layer shows nothing whatever its flag says: it is offered to show, disabled
      const shown = layers[key] && !empty
      const name = LAYER_NAMES[key].toLowerCase()
      return {
        id: `code-map.layer.${key}`,
        group: 'Code map',
        title: `${shown ? 'Hide' : 'Show'} ${name}`,
        keywords: [...LAYER_KEYWORDS, name],
        isAvailable: () => true,
        isEnabled: () => !empty,
        disabledReason: EMPTY_REASON[key],
        run: () =>
          useCodeMapStore.getState().setLayer(repositoryId, key, !layers[key]),
      }
    })
  }, [repositoryId, layers, codeHeld, structural, behavioral, quantitative])

  useContextualCommands(commands)
}
