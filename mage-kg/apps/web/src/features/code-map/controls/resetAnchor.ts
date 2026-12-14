import type { Point } from '../layout/types'

type Placed = {
  id: string
  x: number
  y: number
  width: number
  height: number
}

/** A UTF-16 code unit order, which is how the layout and the projection break ties: never locale. */
function byCodeUnits(a: string, b: string): number {
  return a < b ? -1 : a > b ? 1 : 0
}

/**
 * The node a reset keeps still when nothing is selected or focused: the one whose centre is nearest
 * the centre of the pane. `boxes` are in the pane's own coordinates. Ties go to the lower id.
 */
export function nearestToCentre(
  boxes: readonly Placed[],
  pane: { width: number; height: number },
): string | null {
  let best: { id: string; distance: number } | null = null
  for (const box of boxes) {
    const dx = box.x + box.width / 2 - pane.width / 2
    const dy = box.y + box.height / 2 - pane.height / 2
    const distance = dx * dx + dy * dy
    if (
      best === null ||
      distance < best.distance ||
      (distance === best.distance && byCodeUnits(box.id, best.id) < 0)
    ) {
      best = { id: box.id, distance }
    }
  }
  return best?.id ?? null
}

type Viewport = { x: number; y: number; zoom: number }

/**
 * The view that keeps a node where it was on screen after it moved on the canvas from `before` to
 * `after` (both absolute canvas positions): the view pans by the displacement and keeps its zoom.
 */
export function panToKeep(
  before: Point,
  after: Point,
  viewport: Viewport,
): Viewport {
  return {
    x: viewport.x + (before.x - after.x) * viewport.zoom,
    y: viewport.y + (before.y - after.y) * viewport.zoom,
    zoom: viewport.zoom,
  }
}
