import { getSmoothStepPath, Position } from '@xyflow/react'

// An import is a right-angle path with rounded corners, like ReUI's flow-3 edges: React Flow's own
// smooth step (a 12px radius, a 20px first run, the cross run half way between the two nodes), from
// the middle of the importer's bottom to the middle of the imported node's top.
// The layout runs downward and draws importers above what they import, so most edges run down the
// page. An import that runs back up (a cycle's way home, or a package and what it holds) would cut
// straight through every node between its two ends, so it swings out to one side instead.
// When the target lies wholly above the importer it has handles of its own on the facing sides (the
// importer's top, the target's bottom), and then it runs straight up, in a lane of its own.

// How round a corner is.
const RADIUS = 12
// How far the path runs on from a node before it turns: the smooth step's own offset, and the
// distance a swing drops from the importer and rises to the imported node before it turns.
const OFFSET = 20
// Where an import between the facing handles runs: this far beside the middle of the nodes, to the
// side `side` names, so the two imports between a pair (one down on the middle, one up in its lane)
// are two lines, not one.
const LANE = 6

// The count of a relation (the structural model's heavy edge) sits beside its line, never on it: the
// gap between two outlines is 24px, and a badge on the middle of an edge that short hides the whole
// line and its arrowhead. It sits on the side the edge's `side` names (the two edges of a pair, one
// each way, have opposite sides), 8px clear of the line, so two opposing relations, whose middles
// are only a lane apart, put their counts one on each side and never one on the other.
const BESIDE = 8

/** The transform that puts a relation's badge at the middle of its edge (`labelX`, `labelY`), beside
 * the line: on its right for the side 1, anchored at the badge's left edge, and on its left for -1. */
export function labelTransform({
  labelX,
  labelY,
  side,
}: {
  labelX: number
  labelY: number
  side: 1 | -1
}): string {
  return side === 1
    ? `translate(0, -50%) translate(${labelX + BESIDE}px, ${labelY}px)`
    : `translate(-100%, -50%) translate(${labelX - BESIDE}px, ${labelY}px)`
}

type PathEnds = {
  sourceX: number
  sourceY: number
  sourcePosition: Position
  targetX: number
  targetY: number
  targetPosition: Position
  /** How far from the line between the two nodes an upward edge swings out: half the wider node and
   * a gap, so it passes outside both. */
  clearance: number
  /** Which side an upward edge swings to: the two edges of a pair take opposite sides. */
  side: 1 | -1
}

type Point = readonly [number, number]

/** A path through right-angled points, each corner rounded by `RADIUS` (less on a short run). */
function roundedPath(corners: readonly Point[]): string {
  // two corners in one place (the swing reaches the importer's own line) are one
  const points = corners.filter(
    ([x, y], index) =>
      index === 0 ||
      x !== corners[index - 1]?.[0] ||
      y !== corners[index - 1]?.[1],
  )
  const [first, ...rest] = points
  let path = `M${first?.[0]} ${first?.[1]}`
  rest.forEach(([x, y], index) => {
    const [fromX, fromY] = points[index] as Point
    const next = rest[index + 1]
    if (next === undefined) {
      path += `L${x} ${y}`
      return
    }
    const before = Math.hypot(x - fromX, y - fromY)
    const after = Math.hypot(next[0] - x, next[1] - y)
    const radius = Math.min(RADIUS, before / 2, after / 2)
    const stepIn = [(x - fromX) / before, (y - fromY) / before]
    const stepOut = [(next[0] - x) / after, (next[1] - y) / after]
    path +=
      `L${x - (stepIn[0] as number) * radius} ${y - (stepIn[1] as number) * radius}` +
      `Q ${x},${y} ${x + (stepOut[0] as number) * radius},${y + (stepOut[1] as number) * radius}`
  })
  return path
}

/** The SVG path of an import edge, and where its count sits on it. */
export function importPath({
  sourceX,
  sourceY,
  sourcePosition,
  targetX,
  targetY,
  targetPosition,
  clearance,
  side,
}: PathEnds): { path: string; labelX: number; labelY: number } {
  const smooth = (lane: number) => {
    const [path, labelX, labelY] = getSmoothStepPath({
      sourceX: sourceX + lane,
      sourceY,
      sourcePosition,
      targetX: targetX + lane,
      targetY,
      targetPosition,
      borderRadius: RADIUS,
      offset: OFFSET,
    })
    return { path, labelX, labelY }
  }
  if (targetY > sourceY) return smooth(0)
  if (sourcePosition === Position.Top) return smooth(side * LANE)
  const bow = side * clearance
  const leaves = sourceY + OFFSET
  const enters = targetY - OFFSET
  return {
    path: roundedPath([
      [sourceX, sourceY],
      [sourceX, leaves],
      [sourceX + bow, leaves],
      [sourceX + bow, enters],
      [targetX, enters],
      [targetX, targetY],
    ]),
    labelX: sourceX + bow,
    labelY: (sourceY + targetY) / 2,
  }
}
