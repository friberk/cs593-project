export type Box = { x: number; y: number; width: number; height: number }

/** What a focused node keeps clear: its 2px outline at a 2px offset, and 8px beyond that. */
export const MARGIN = 12

type Axis = { start: 'x' | 'y'; size: 'width' | 'height' }
const X: Axis = { start: 'x', size: 'width' }
const Y: Axis = { start: 'y', size: 'height' }

/** The move along one axis that puts `box` inside `[0, extent]` with `MARGIN` to spare: the start
 * wins when the box is longer than the room, and nothing moves when it is in. */
function into(box: Box, extent: number, axis: Axis): number {
  const start = box[axis.start]
  const size = box[axis.size]
  if (size + 2 * MARGIN > extent || start < MARGIN) return MARGIN - start
  const end = start + size
  return end > extent - MARGIN ? extent - MARGIN - end : 0
}

/** A panel over the pane, as a box. It says which way a node is moved to clear it: `y` (the
 * default: up from a panel in the lower half, down from one in the upper half) or `x` (sideways,
 * for a panel that runs the pane's height, which no move along y could clear). */
export type Obstacle = Box & { clears?: 'x' | 'y' }

/** A node's box with the margin it keeps on every side. */
function padded(node: Box): Box {
  return {
    x: node.x - MARGIN,
    y: node.y - MARGIN,
    width: node.width + 2 * MARGIN,
    height: node.height + 2 * MARGIN,
  }
}

function overlaps(a: Box, b: Box): boolean {
  return (
    a.x < b.x + b.width &&
    b.x < a.x + a.width &&
    a.y < b.y + b.height &&
    b.y < a.y + a.height
  )
}

/**
 * The move, in pane pixels, that brings a node into view and clear of the panels laid over the
 * pane (the zoom panel, the minimap), or `null` when it is in view already. It
 * moves as little as it can and never changes the zoom. `node` and `obstacles` are in the pane's
 * own coordinates (`0, 0` is its top left corner). A panel with no size is not there.
 *
 * A node is moved along y to clear a panel: down from one in the upper half of the pane, up from
 * one in the lower half. A panel that says it `clears` along `x` (the details card, which runs the
 * pane's height, so no move along y could clear it) moves the node sideways instead: left from one
 * in the right half and right from one in the left half. Either way, if that would take it out of
 * the pane, it stays in (the start of a node too wide for the room wins).
 */
export function revealInView({
  node,
  pane,
  obstacles,
}: {
  node: Box
  pane: { width: number; height: number }
  obstacles: readonly Obstacle[]
}): { dx: number; dy: number } | null {
  let dx = into(node, pane.width, X)
  let dy = into(node, pane.height, Y)
  for (const obstacle of obstacles) {
    if (obstacle.width <= 0 || obstacle.height <= 0) continue
    const moved = { ...node, x: node.x + dx, y: node.y + dy }
    // the margin counts on every side of the node
    if (!overlaps(padded(moved), obstacle)) continue
    if (obstacle.clears === 'x') {
      const inTheRightHalf = obstacle.x + obstacle.width / 2 > pane.width / 2
      const clear = inTheRightHalf
        ? obstacle.x - MARGIN - (moved.x + moved.width)
        : obstacle.x + obstacle.width + MARGIN - moved.x
      dx += into({ ...moved, x: moved.x + clear }, pane.width, X) + clear
      continue
    }
    const inTheLowerHalf = obstacle.y + obstacle.height / 2 > pane.height / 2
    const clear = inTheLowerHalf
      ? obstacle.y - MARGIN - (moved.y + moved.height)
      : obstacle.y + obstacle.height + MARGIN - moved.y
    // out of the way of the panel, but never out of the pane
    dy += into({ ...moved, y: moved.y + clear }, pane.height, Y) + clear
  }
  return dx === 0 && dy === 0 ? null : { dx, dy }
}

/**
 * Where the view goes to centre a node, kept clear of the panels in the same move: the viewport's
 * `x` and `y` at `zoom`, which is never changed. `node` is in the flow's own coordinates, and
 * `pane` and `obstacles` (the panels' boxes) in the pane's. Centring and then revealing would be
 * two moves, the second cutting across the first.
 */
export function centreClearOf({
  node,
  zoom,
  pane,
  obstacles,
}: {
  node: Box
  zoom: number
  pane: { width: number; height: number }
  obstacles: readonly Obstacle[]
}): { x: number; y: number } {
  const centred = {
    x: pane.width / 2 - (node.x + node.width / 2) * zoom,
    y: pane.height / 2 - (node.y + node.height / 2) * zoom,
  }
  const where = {
    x: node.x * zoom + centred.x,
    y: node.y * zoom + centred.y,
    width: node.width * zoom,
    height: node.height * zoom,
  }
  // Centred is centred, a node larger than the pane included (its middle is the pane's). Only a
  // panel that the centred node would be under changes that, and then the node is moved the way a
  // revealed one is, a node too large for the room shown from its start.
  const blocked = obstacles.some(
    (obstacle) =>
      obstacle.width > 0 &&
      obstacle.height > 0 &&
      overlaps(padded(where), obstacle),
  )
  if (!blocked) return centred
  const move = revealInView({ node: where, pane, obstacles })
  return move === null
    ? centred
    : { x: centred.x + move.dx, y: centred.y + move.dy }
}
