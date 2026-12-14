export type Point = { x: number; y: number }
export type Size = { width: number; height: number }
export type Box = Point & Size

/**
 * One visible node. A leaf is drawn at its own `width` and `height`. A group is sized by its
 * children (its own `width` and `height` are used only while it has none), and holds every node
 * that names it as `parent`.
 */
export type LayoutNode = {
  id: string
  parent: string | null
  width: number
  height: number
  isGroup: boolean
  /**
   * A top-level node that belongs below everything else, in a last layer of its own (an outside
   * package: what the repository imports sits at the foot of the map, not beside its importers).
   */
  last?: boolean
}

export type LayoutEdge = { id: string; source: string; target: string }

/** Where an expansion moved one sibling: its position before, and the one it was left at. */
export type Shift = { before: Point; after: Point }

/**
 * What an expansion did to its siblings, so that collapsing it can undo it. `order` says which
 * expansion came later: the later is undone first.
 */
export type Expansion = {
  order: number
  shifts: ReadonlyMap<string, Shift>
  /**
   * The growth it caused in the groups around it, innermost first: each group's size before and
   * after, and how it moved that group's siblings. Collapsing restores them from the inside out.
   */
  ancestors: readonly AncestorGrowth[]
}

export type AncestorGrowth = {
  group: string
  before: Size
  after: Size
  shifts: ReadonlyMap<string, Shift>
}

/**
 * What a dragged node did to the groups around it, so that a later layout can take it back: a group
 * grew to hold a child pinned beyond its edge. `growths` holds that group's growth and then each
 * ancestor's that grew in turn, innermost first: the size it had without the drag (`before`, its
 * natural size), the size the drag left it (`after`), and how that moved its siblings. A layout whose
 * content needs less takes the growth back in part or whole. `order` is from the same count as an
 * expansion's: the later growth of a group is taken back first.
 */
export type DragGrowth = {
  order: number
  growths: readonly AncestorGrowth[]
}

/**
 * What a layout remembers besides positions. Opaque to callers: keep the one a result returns and
 * give it back as the `memory` of the next input.
 */
export type LayoutMemory = {
  /** The size every node was laid out at. */
  sizes: ReadonlyMap<string, Size>
  /** The parent every node had. A node that changes parent is a new node. */
  parents: ReadonlyMap<string, string | null>
  /** For each open group, the expansion that opened it. */
  expansions: ReadonlyMap<string, Expansion>
  /** The drag growths a later layout may still take back, by `order`; absent when there are none. */
  dragGrowths?: readonly DragGrowth[]
}

/**
 * Where the user left a node they dragged: parent-relative, as positions are. It holds only while
 * the node has that parent; under another parent the layout ignores it (and the store keeps it).
 */
export type Pin = { parent: string | null; position: Point }

export type LayoutInput = {
  nodes: readonly LayoutNode[]
  edges: readonly LayoutEdge[]
  /**
   * Where the nodes of the last layout were (parent-relative), by id. An empty map asks for a fresh
   * layout of everything (the `Reset layout` action).
   */
  previous: ReadonlyMap<string, Point>
  /** The `memory` of the layout `previous` came from; without it, no size change is noticed. */
  memory?: LayoutMemory
  /** The dragged nodes, by id: each one is drawn at its pin, whatever else changes. */
  pins?: ReadonlyMap<string, Pin>
}

/** Positions are relative to the parent group, as React Flow expects. */
export type LayoutResult = {
  positions: Map<string, Point>
  /** The size of every node: a leaf's own, a group's as laid out. */
  sizes: Map<string, Size>
  memory: LayoutMemory
}

export interface LayoutEngine {
  /**
   * A newer call supersedes an older one still running: both promises settle with the newer call's
   * outcome.
   */
  layout(input: LayoutInput): Promise<LayoutResult>
  dispose(): void
}

/** A layout before it is anchored to the previous one: what a layout algorithm produces. */
export type FreshLayout = {
  positions: ReadonlyMap<string, Point>
  sizes: ReadonlyMap<string, Size>
}

/** The messages between `createWorkerLayout` and `layout.worker.ts`. */
export type LayoutRequest = { id: number; input: LayoutInput }
export type LayoutResponse =
  | { id: number; result: LayoutResult }
  | { id: number; error: string }
