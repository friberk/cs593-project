import { useLayoutStore } from '@/shared/layout/layoutStore'
import {
  CanvasLockToggle,
  CanvasModeToggle,
  CanvasToolbar,
  CanvasToolbarGroup,
  CanvasToolbarSeparator,
  ZoomControls,
} from '@/shared/ui/canvas/canvas-toolbar'
import { ZOOM_SHORTCUTS } from '@/shared/ui/canvas/canvasModes'

export type CanvasPillProps = {
  /** Fits the whole map to the pane (`FIT_OPTIONS`): the zoom menu's `Zoom to fit`. */
  onFit: () => void
}

/**
 * The code map's instruments, in one pill at the corner of the sheet: `Select` and `Pan` (what a
 * drag does), zoom out, the zoom (a menu: `Zoom to fit`, then presets), zoom in, and the lock on
 * the node positions. The mode and the lock are app-wide preferences (`layoutStore`). The view options (the
 * level, the filters, the minimap, snap and reset) are the header's "…" menu, not the pill's. It is
 * a React Flow panel, so reveals and fits keep nodes clear of it.
 */
export function CanvasPill({ onFit }: CanvasPillProps) {
  const mode = useLayoutStore((state) => state.canvasMode)
  const setMode = useLayoutStore((state) => state.setCanvasMode)
  const locked = useLayoutStore((state) => state.nodesLocked)
  const setLocked = useLayoutStore((state) => state.setNodesLocked)
  return (
    <CanvasToolbar aria-label="Canvas controls">
      <CanvasModeToggle value={mode} onValueChange={setMode} />
      <CanvasToolbarSeparator />
      <CanvasToolbarGroup>
        <ZoomControls
          onFit={onFit}
          fitShortcut={ZOOM_SHORTCUTS.fit}
          actualShortcut={ZOOM_SHORTCUTS.actual}
        />
      </CanvasToolbarGroup>
      <CanvasToolbarSeparator />
      <CanvasLockToggle locked={locked} onLockedChange={setLocked} />
    </CanvasToolbar>
  )
}
