import { expect } from '@playwright/test'
import type { Placed } from './folders.ts'

// The stability property of the code map's layout (open question 7, as the Task 3b findings restate
// it), asserted on the nodes' bounding boxes before and after an update that only adds room:
//   S2  a persisting node that is not entirely right of, or below, any grown sibling keeps exactly
//       its parent-relative position;
//   S3  a persisting node moves by the sum of the growths of every grown sibling whose old box it lay
//       entirely right of (in x) or below (in y);
//   S4  the order of persisting nodes is kept: what was entirely left of, or above, another still is;
//   S6  adding a node never moves a persisting node inside its group.
// A node persists when its id and its parent are the same in both. The boxes are in flow px (the
// view's pan and zoom are taken out when they are measured), so where the view is does not matter
// and a sub-pixel tolerance is exact enough.

const TOLERANCE = 0.5

type Relative = Placed & { rx: number; ry: number }

/** Each node with its position inside its parent (a root node's is its position in the canvas). */
function relativeTo(nodes: readonly Placed[]): Map<string, Relative> {
  const byId = new Map(nodes.map((node) => [node.id, node]))
  return new Map(
    nodes.map((node) => {
      const parent = node.parent === null ? undefined : byId.get(node.parent)
      return [
        node.id,
        {
          ...node,
          rx: node.x - (parent?.x ?? 0),
          ry: node.y - (parent?.y ?? 0),
        },
      ]
    }),
  )
}

/** The nodes in both snapshots, with the same parent in both: before and after. */
function persisting(
  before: readonly Placed[],
  after: readonly Placed[],
): { was: Relative; now: Relative }[] {
  const was = relativeTo(before)
  const now = relativeTo(after)
  return [...was.values()].flatMap((old) => {
    const next = now.get(old.id)
    return next !== undefined && next.parent === old.parent
      ? [{ was: old, now: next }]
      : []
  })
}

/**
 * S2 and S3: every persisting node is where its siblings' growth puts it, which is where it was
 * when no sibling above or to the left of it grew.
 */
export function expectStableAfterGrowth(
  before: readonly Placed[],
  after: readonly Placed[],
): void {
  const kept = persisting(before, after)
  expect(kept.length, 'nodes that persist').toBeGreaterThan(0)
  for (const { was, now } of kept) {
    let dx = 0
    let dy = 0
    for (const grown of kept) {
      if (grown.was.id === was.id || grown.was.parent !== was.parent) continue
      const growthX = Math.max(0, grown.now.width - grown.was.width)
      const growthY = Math.max(0, grown.now.height - grown.was.height)
      if (was.rx >= grown.was.rx + grown.was.width - TOLERANCE) dx += growthX
      if (was.ry >= grown.was.ry + grown.was.height - TOLERANCE) dy += growthY
    }
    expect(now.rx - was.rx, `${was.id} moved in x by`).toBeCloseTo(dx, 0)
    expect(now.ry - was.ry, `${was.id} moved in y by`).toBeCloseTo(dy, 0)
  }
}

/** S4: two persisting siblings that were entirely left of, or above, one another still are. */
export function expectOrderKept(
  before: readonly Placed[],
  after: readonly Placed[],
): void {
  const kept = persisting(before, after)
  for (const a of kept) {
    for (const b of kept) {
      if (a.was.id === b.was.id || a.was.parent !== b.was.parent) continue
      if (a.was.rx + a.was.width <= b.was.rx + TOLERANCE) {
        expect(
          a.now.rx + a.now.width,
          `${a.was.id} stays left of ${b.was.id}`,
        ).toBeLessThanOrEqual(b.now.rx + TOLERANCE)
      }
      if (a.was.ry + a.was.height <= b.was.ry + TOLERANCE) {
        expect(
          a.now.ry + a.now.height,
          `${a.was.id} stays above ${b.was.id}`,
        ).toBeLessThanOrEqual(b.now.ry + TOLERANCE)
      }
    }
  }
}

/** S6: the persisting nodes inside `group` are exactly where they were in it. */
export function expectInnerNodesStill(
  before: readonly Placed[],
  after: readonly Placed[],
  group: string,
): void {
  const inside = persisting(before, after).filter(
    ({ was }) => was.parent === group,
  )
  expect(inside.length, `nodes that persist inside ${group}`).toBeGreaterThan(0)
  for (const { was, now } of inside) {
    expect(now.rx - was.rx, `${was.id} moved in x by`).toBeCloseTo(0, 0)
    expect(now.ry - was.ry, `${was.id} moved in y by`).toBeCloseTo(0, 0)
  }
}
