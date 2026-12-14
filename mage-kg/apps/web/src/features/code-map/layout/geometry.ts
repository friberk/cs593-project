import type { Box, LayoutNode, Point, Size } from './types'

/** The room kept between siblings, in px. */
export const GAP = 24

/** The room a group keeps inside its edge: the label above, a margin elsewhere. */
export const GROUP_PADDING = { top: 32, left: 12, bottom: 12, right: 12 }

/** Float noise in a gap of exactly `GAP` must not count as being too close. */
const EPSILON = 1e-6

/** The two axes a box grows and shrinks along. */
export type Axes = { width: boolean; height: boolean }

export const AXES = ['width', 'height'] as const

export function required<T>(
  map: ReadonlyMap<string, T>,
  id: string,
  what: string,
): T {
  const value = map.get(id)
  if (value === undefined) throw new Error(`the ${what} has no entry for ${id}`)
  return value
}

/** Whether two boxes are closer than `GAP` on both axes (overlapping included). */
export function tooClose(a: Box, b: Box): boolean {
  return (
    a.x - GAP < b.x + b.width - EPSILON &&
    b.x - GAP < a.x + a.width - EPSILON &&
    a.y - GAP < b.y + b.height - EPSILON &&
    b.y - GAP < a.y + a.height - EPSILON
  )
}

/**
 * Whether putting nodes back would crowd a frame: with the nodes in `moves` at their new points
 * (the rest where `positions` has them, all sized by `sizeOf`), some node of `checked` would be
 * closer than `GAP` to one of `others` (itself apart).
 */
export function crowds(
  positions: ReadonlyMap<string, Point>,
  moves: ReadonlyMap<string, Point>,
  sizeOf: (id: string) => Size,
  checked: readonly string[],
  others: readonly LayoutNode[],
): boolean {
  const boxAfter = (id: string): Box => ({
    ...(moves.get(id) ?? required(positions, id, 'layout')),
    ...sizeOf(id),
  })
  return checked.some((id) =>
    others.some(
      (other) => other.id !== id && tooClose(boxAfter(id), boxAfter(other.id)),
    ),
  )
}
