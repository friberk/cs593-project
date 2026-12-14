import { anchorLayout, GAP, GROUP_PADDING } from './anchorLayout'
import { indexNodes } from './nodeTree'
import type {
  FreshLayout,
  LayoutEngine,
  LayoutInput,
  Point,
  Size,
} from './types'

const NO_PADDING = { top: 0, left: 0, bottom: 0, right: 0 }

/**
 * A stand-in for ELK: every frame's nodes in one column, in input order, `GAP` apart; a group as
 * large as its column and padding. It ignores edges. Deterministic and instant.
 */
function stackedLayout(input: LayoutInput): FreshLayout {
  const tree = indexNodes(input.nodes)
  const positions = new Map<string, Point>()
  const sizes = new Map<string, Size>()
  for (const frame of tree.framesBottomUp()) {
    const padding = frame === null ? NO_PADDING : GROUP_PADDING
    let y = padding.top
    let width = 0
    // what is marked `last` is stacked after the rest, as ELK puts it in the last layer
    const children = tree.children(frame)
    const stacked = [
      ...children.filter((node) => node.last !== true),
      ...children.filter((node) => node.last === true),
    ]
    for (const node of stacked) {
      // a group inside this one was sized in an earlier frame
      const size = sizes.get(node.id) ?? {
        width: node.width,
        height: node.height,
      }
      sizes.set(node.id, size)
      positions.set(node.id, { x: padding.left, y })
      y += size.height + GAP
      width = Math.max(width, size.width)
    }
    if (frame !== null)
      sizes.set(frame, {
        width: padding.left + width + padding.right,
        height: y - GAP + padding.bottom,
      })
  }
  return { positions, sizes }
}

/**
 * The layout engine for jsdom, which has no workers: the same anchoring as the real one, over a
 * fresh layout that needs no ELK.
 */
export function createSyncLayout(): LayoutEngine {
  return {
    layout: async (input) => anchorLayout(input, stackedLayout(input)),
    dispose: () => {},
  }
}
