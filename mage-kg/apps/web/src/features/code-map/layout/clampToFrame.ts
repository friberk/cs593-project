import { GROUP_PADDING } from './anchorLayout'
import type { Point } from './types'

/**
 * Where a node dropped in a frame is pinned: inside a group, no further left than its padding and
 * no higher than its label, so a group only ever grows right and down to hold a pin. A top-level
 * drop stands where it was made. A drop that is not a finite point is refused (`null`): JSON writes
 * NaN as `null`, and a saved view holding one is not read back at all.
 */
export function clampToFrame(
  parent: string | null,
  position: Point,
): Point | null {
  if (!Number.isFinite(position.x) || !Number.isFinite(position.y)) return null
  if (parent === null) return position
  return {
    x: Math.max(position.x, GROUP_PADDING.left),
    y: Math.max(position.y, GROUP_PADDING.top),
  }
}
