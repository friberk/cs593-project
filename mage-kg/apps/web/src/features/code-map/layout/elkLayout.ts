import type { ElkNode } from 'elkjs/lib/elk-api'
import { anchorLayout, GAP, GROUP_PADDING } from './anchorLayout'
import { compareIds, indexNodes, type NodeTree } from './nodeTree'
import type {
  FreshLayout,
  LayoutInput,
  LayoutNode,
  LayoutRequest,
  LayoutResponse,
  LayoutResult,
  Point,
  Size,
} from './types'

// This file takes an ELK instance and imports only types from elkjs: the main thread must never
// bundle ELK (1.4 MB); the instance is made in `layout.worker.ts`.

/** What the layout needs of ELK: an `ELK` fits. */
export type ElkEngine = { layout(graph: ElkNode): Promise<ElkNode> }

const ROOT_ID = '<layout root>'

// Top to bottom (Task 2's ruling). `considerModelOrder` stays NONE: the other strategies crashed ELK
// with INCLUDE_CHILDREN in Task 3b's probe.
// ELK does not pass its spacing options down to a group's children, so each group repeats them:
// without that, siblings inside a group are 20 px apart instead of `GAP`. An edge routed between
// two nodes keeps only 10 px from each by default, which left siblings 21 px apart, so the edge
// spacing is `GAP` too.
const SPACING = {
  'elk.spacing.nodeNode': String(GAP),
  'elk.layered.spacing.nodeNodeBetweenLayers': String(GAP),
  'elk.spacing.edgeNode': String(GAP),
  'elk.layered.spacing.edgeNodeBetweenLayers': String(GAP),
}

const ROOT_OPTIONS = {
  ...SPACING,
  'elk.algorithm': 'layered',
  'elk.direction': 'DOWN',
  'elk.hierarchyHandling': 'INCLUDE_CHILDREN',
  'elk.layered.considerModelOrder.strategy': 'NONE',
  'elk.padding': '[top=0,left=0,bottom=0,right=0]',
}

// A node marked `last` goes in a layer after every other, alone with the rest of its kind.
const LAST_LAYER = {
  'elk.layered.layering.layerConstraint': 'LAST_SEPARATE',
}

// The outside packages stand in one block of their own, packed to a landscape shape, in the last
// layer. Their imports are not given to ELK (they would pull the packages that import them apart,
// and the block with them): nothing crosses the block's edge, which rectpacking needs inside
// INCLUDE_CHILDREN.
const OUTSIDE_ID = '<outside packages>'
const PACKING = {
  ...LAST_LAYER,
  'elk.algorithm': 'rectpacking',
  'elk.aspectRatio': '3',
  'elk.spacing.nodeNode': String(GAP),
  'elk.padding': '[top=0,left=0,bottom=0,right=0]',
}

const GROUP_OPTIONS = {
  ...SPACING,
  'elk.padding': `[top=${GROUP_PADDING.top},left=${GROUP_PADDING.left},bottom=${GROUP_PADDING.bottom},right=${GROUP_PADDING.right}]`,
}

const isOutside = (node: LayoutNode | undefined) =>
  node?.last === true && node.parent === null

/** A fresh ELK layout of the visible graph, ignoring everything that was laid out before. */
async function freshLayout(
  elk: ElkEngine,
  input: LayoutInput,
): Promise<FreshLayout> {
  const tree = indexNodes(input.nodes)
  const known = new Set(input.nodes.map((node) => node.id))
  for (const edge of input.edges) {
    for (const end of [edge.source, edge.target]) {
      if (!known.has(end))
        throw new Error(
          `${edge.id} names a node that is not in the layout: ${end}`,
        )
    }
  }
  const outside = tree.children(null).filter((node) => isOutside(node))
  const first = await layOut(elk, input, tree, outside)
  if (outside.length < 2) return first
  // The block has no edges for ELK to untangle, so a second pass stands it in the order of its
  // importers (the first pass says where they stand).
  return layOut(elk, input, tree, byImporters(outside, input, tree, first))
}

/**
 * The outside packages in the order of the mean position of the nodes that import them, left to
 * right, so an import falls straight down instead of across the group. Ties go by id in code units,
 * and a package nothing imports goes last, so the order is the same for the same input.
 */
function byImporters(
  outside: readonly LayoutNode[],
  input: LayoutInput,
  tree: NodeTree,
  laidOut: FreshLayout,
): LayoutNode[] {
  // positions are relative to the parent: add up the way to the top
  const centreX = (id: string): number => {
    let x = (laidOut.sizes.get(id)?.width ?? 0) / 2
    for (
      let up: string | null | undefined = id;
      up !== null && up !== undefined;
      up = tree.node(up)?.parent
    )
      x += laidOut.positions.get(up)?.x ?? 0
    return x
  }
  const centres = new Map<string, number[]>()
  for (const edge of input.edges) {
    if (!isOutside(tree.node(edge.target))) continue
    const found = centres.get(edge.target)
    if (found) found.push(centreX(edge.source))
    else centres.set(edge.target, [centreX(edge.source)])
  }
  const mean = (node: LayoutNode) => {
    const xs = centres.get(node.id)
    return xs === undefined
      ? Number.POSITIVE_INFINITY
      : xs.reduce((sum, x) => sum + x, 0) / xs.length
  }
  return [...outside].sort(
    (a, b) => compareNumbers(mean(a), mean(b)) || compareIds(a.id, b.id),
  )
}

/** Not `a - b`, which is NaN for two infinities. */
function compareNumbers(a: number, b: number): number {
  if (a < b) return -1
  return a > b ? 1 : 0
}

/** One ELK layout, with the outside packages in the block in the given order. */
async function layOut(
  elk: ElkEngine,
  input: LayoutInput,
  tree: NodeTree,
  outside: readonly LayoutNode[],
): Promise<FreshLayout> {
  const toElk = (node: LayoutNode): ElkNode =>
    tree.isContainer(node.id)
      ? {
          id: node.id,
          layoutOptions: GROUP_OPTIONS,
          children: tree.children(node.id).map(toElk),
        }
      : { id: node.id, width: node.width, height: node.height }
  const top = tree.children(null)

  const laidOut = await elk.layout({
    id: ROOT_ID,
    layoutOptions: ROOT_OPTIONS,
    children: [
      ...top.filter((node) => !isOutside(node)).map(toElk),
      ...(outside.length === 0
        ? []
        : [
            {
              id: OUTSIDE_ID,
              layoutOptions: PACKING,
              children: outside.map(toElk),
            },
          ]),
    ],
    // An edge between a node and the group that holds it asks nothing of the layout, and ELK
    // lays the graph out differently for it.
    edges: input.edges
      .filter(
        (edge) =>
          !tree.isWithin(edge.source, edge.target) &&
          !tree.isWithin(edge.target, edge.source) &&
          !isOutside(tree.node(edge.source)) &&
          !isOutside(tree.node(edge.target)),
      )
      .map((edge) => ({
        id: edge.id,
        sources: [edge.source],
        targets: [edge.target],
      })),
  })

  // ELK's positions are relative to the parent, as React Flow's are.
  const positions = new Map<string, Point>()
  const sizes = new Map<string, Size>()
  const read = (node: ElkNode) => {
    for (const child of node.children ?? []) {
      positions.set(child.id, { x: child.x ?? 0, y: child.y ?? 0 })
      sizes.set(child.id, {
        width: child.width ?? 0,
        height: child.height ?? 0,
      })
      read(child)
    }
  }
  read(laidOut)
  // the block is not a node: its children's positions are the top level's
  const block = positions.get(OUTSIDE_ID)
  if (block !== undefined) {
    for (const node of outside) {
      const at = positions.get(node.id)
      if (at !== undefined)
        positions.set(node.id, { x: at.x + block.x, y: at.y + block.y })
    }
    positions.delete(OUTSIDE_ID)
    sizes.delete(OUTSIDE_ID)
  }
  return { positions, sizes }
}

/**
 * Lays out the graph: a fresh ELK layout, anchored to the previous one so that what was on screen
 * stays put. ELK cannot do that itself: seeding it moves almost every node (Task 3b).
 */
export async function layoutWithElk(
  elk: ElkEngine,
  input: LayoutInput,
): Promise<LayoutResult> {
  return anchorLayout(input, await freshLayout(elk, input))
}

/** What the worker does with one message: a layout, or the reason there is none. */
export async function answerLayoutRequest(
  elk: ElkEngine,
  request: LayoutRequest,
): Promise<LayoutResponse> {
  try {
    return { id: request.id, result: await layoutWithElk(elk, request.input) }
  } catch (error) {
    return {
      id: request.id,
      error: error instanceof Error ? error.message : String(error),
    }
  }
}
