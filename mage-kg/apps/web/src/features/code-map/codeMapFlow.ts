// The code map between the projection, the layout and React Flow: the layout's input from the
// visible graph, and React Flow's nodes and edges from a visible graph and the layout of it.
// Pure, so everything the canvas draws from is tested without a browser.
import {
  type Edge,
  MarkerType,
  type Node,
  type NodeHandle,
  Position,
} from '@xyflow/react'
import { cn } from 'cn'
import type {
  LayoutEdge,
  LayoutNode,
  LayoutResult,
  Point,
} from './layout/types'
import { NODE_HEIGHT, nodeWidth } from './nodes/nodeVocabulary'
import type {
  MapNodeKind,
  VisibleEdge,
  VisibleGraph,
  VisibleNode,
} from './projection/types'

/** A visible graph and the layout that placed it: what the canvas draws. */
export type Laid = { graph: VisibleGraph<MapNodeKind>; result: LayoutResult }

/** Where a node stands in the tree the canvas presents to assistive technology. */
export type TreePlace = { level: number; setSize: number; position: number }

export type CodeMapNodeData = {
  node: VisibleNode<MapNodeKind>
  /** The one node on the tab order: the others are reached by the keys of the tree. */
  tabbable: boolean
  /** The node was just opened or closed, which draws it as another element: it takes focus back. */
  takeFocus: boolean
  place: TreePlace
  /** Where an import meets the node: a handle is drawn as a dot only there. */
  met: HandlesMet
  /** What tells a component from another of its label: the component it is part of, else the
   * folder of its package. `null` for any node whose name is its own. */
  apart: string | null
  /** The spotlight is on a component and this node is neither its code nor round it: its surface
   * and border fade, its text does not. */
  dimmed: boolean
}

/**
 * Which of a node's handles are drawn as dots (one style, as in ReUI, whatever is selected). Only
 * the ones an import running down meets: an import running back up lies 6px off the middle of the
 * node (its own lane), so it ends in its arrow alone and the up handles are never drawn.
 */
export type HandlesMet = {
  /** An import running down enters the top. */
  in: boolean
  /** An import running down leaves the bottom. */
  out: boolean
}

export const NONE_MET: HandlesMet = { in: false, out: false }

export type CodeMapNodeType =
  | 'container'
  | 'package'
  | 'directory'
  | 'module'
  | 'external'
  | 'component'
  | 'unmapped'

export type CodeMapFlowNode = Node<CodeMapNodeData, CodeMapNodeType>

export type ImportEdgeData = {
  count: number
  typeOnly: boolean
  /** The imports between two nodes, or a relation of the model between two components. */
  kind: 'import' | 'relation'
  /** It touches the selected node. */
  active: boolean
  /** The spotlight is on a component and neither end of this edge is its code. */
  dimmed: boolean
}

export type ImportFlowEdge = Edge<ImportEdgeData, 'import'>

export function layoutInputOf(graph: VisibleGraph<MapNodeKind>): {
  nodes: LayoutNode[]
  edges: LayoutEdge[]
} {
  return {
    nodes: graph.nodes.map((node) => ({
      id: node.id,
      parent: node.group,
      width: nodeWidth(node),
      height: NODE_HEIGHT,
      isGroup: node.isGroup,
      // what the repository imports from outside sits at the foot of the map
      ...(node.kind === 'external' ? { last: true } : {}),
    })),
    edges: graph.edges.map(({ id, source, target }) => ({
      id,
      source,
      target,
    })),
  }
}

// React Flow's own handle is 6px and centred on the edge of its node: the invisible handles the
// nodes render are exactly that, and these are the same boxes, so an edge is drawn from the first
// frame and does not move when React Flow measures the node.
const HANDLE = 6

// A node whose place changes (an expand makes room, a reset lays out again) moves in one 200ms
// motion whatever the distance, with the ease the view's own pans use (the `--ease-view` token), so
// that a node kept in place by a pan stays where it is while both move. Nothing moves under reduced
// motion.
const MOTION =
  'transition-transform duration-200 ease-view motion-reduce:transition-none'

// In Pan mode a node cannot be dragged or selected, so React Flow gives it no cursor of its own: it
// wears the grab hand (closed while it is pressed, which a drag over it keeps until the button is
// let go), since a drag that starts on it pans the view.
const GRAB = 'cursor-grab active:cursor-grabbing'

// An open group is dragged by its tab alone (its body is room for its children, and a press on the
// room pans): the tab carries this class, which names nothing in a stylesheet.
export const GROUP_TAB = 'code-map-group-tab'

// An import that runs down the page leaves its importer's bottom and enters the top of what it
// imports (the default handles). One that runs back up uses a second pair, on the facing sides:
// it leaves the importer's top (`up-out`) and enters the bottom of its target (`up-in`), so it never
// has to swing round the labels between them.
export const UP_OUT = 'up-out'
export const UP_IN = 'up-in'

function handlesOf(width: number, height: number): NodeHandle[] {
  const x = width / 2 - HANDLE / 2
  const top = -HANDLE / 2
  const bottom = height - HANDLE / 2
  const box = { x, width: HANDLE, height: HANDLE }
  return [
    { ...box, type: 'target', position: Position.Top, y: top },
    { ...box, type: 'source', position: Position.Bottom, y: bottom },
    { ...box, id: UP_OUT, type: 'source', position: Position.Top, y: top },
    { ...box, id: UP_IN, type: 'target', position: Position.Bottom, y: bottom },
  ]
}

/** Where each node's top is on the map: its own position and those of the groups around it. */
function topsOf(
  graph: VisibleGraph<MapNodeKind>,
  result: LayoutResult,
): Map<string, number> {
  const tops = new Map<string, number>()
  // a group comes before the nodes it holds
  for (const node of graph.nodes) {
    const inside = node.group === null ? 0 : (tops.get(node.group) ?? 0)
    tops.set(node.id, inside + (result.positions.get(node.id)?.y ?? 0))
  }
  return tops
}

function placesOf(
  nodes: readonly VisibleNode<MapNodeKind>[],
): Map<string, TreePlace> {
  const siblings = new Map<string | null, VisibleNode<MapNodeKind>[]>()
  for (const node of nodes) {
    const among = siblings.get(node.group)
    if (among === undefined) siblings.set(node.group, [node])
    else among.push(node)
  }
  const places = new Map<string, TreePlace>()
  for (const among of siblings.values()) {
    for (const [index, node] of among.entries()) {
      places.set(node.id, {
        level: node.depth + 1,
        setSize: among.length,
        position: index + 1,
      })
    }
  }
  return places
}

function typeOf(node: VisibleNode<MapNodeKind>): CodeMapNodeType {
  // the model's own nodes are drawn as themselves, an open outline too: it is not a package's group
  if (node.kind === 'component' || node.kind === 'unmapped') return node.kind
  return node.isGroup ? 'container' : node.kind
}

/**
 * What tells a component from another of its label: the label of the component it is part of
 * (`application`, in `catalog` and in `ordering`), else, for a top-level one, or when the
 * components it is part of share a label too, the folder of its own package.
 */
function apartOf(
  nodes: readonly VisibleNode<MapNodeKind>[],
): Map<string, string> {
  const byLabel = new Map<string, VisibleNode<MapNodeKind>[]>()
  const byId = new Map(nodes.map((node) => [node.id, node]))
  for (const node of nodes) {
    if (node.kind !== 'component') continue
    const same = byLabel.get(node.name)
    if (same === undefined) byLabel.set(node.name, [node])
    else same.push(node)
  }
  // the label of the component a node is part of, when that is drawn
  const within = (node: VisibleNode<MapNodeKind>) =>
    node.group === null ? undefined : byId.get(node.group)?.name
  const apart = new Map<string, string>()
  for (const same of byLabel.values()) {
    if (same.length < 2) continue
    for (const node of same) {
      const parent = within(node)
      const shared = same.some(
        (other) => other !== node && within(other) === parent,
      )
      const where = parent === undefined || shared ? node.path : parent
      if (where !== undefined && where !== null) apart.set(node.id, where)
    }
  }
  return apart
}

/**
 * The spotlight, when it is on a component: the nodes that are its code (itself and what it
 * holds), and those that are lit (its code, and the outlines it is part of, which hold what is
 * lit). `null` while the selection is anything else, and nothing is dimmed. `nodes` are in tree
 * order, each outline before what it holds.
 */
function spotlightOf(
  nodes: readonly VisibleNode<MapNodeKind>[],
  selected: string | null,
): { code: ReadonlySet<string>; lit: ReadonlySet<string> } | null {
  const chosen = nodes.find((node) => node.id === selected)
  if (chosen?.kind !== 'component') return null
  const code = new Set<string>()
  for (const node of nodes) {
    if (
      node.id === chosen.id ||
      (node.group !== null && code.has(node.group))
    ) {
      code.add(node.id)
    }
  }
  const lit = new Set(code)
  const byId = new Map(nodes.map((node) => [node.id, node]))
  for (let up = chosen.group; up !== null; up = byId.get(up)?.group ?? null) {
    lit.add(up)
  }
  return { code, lit }
}

/**
 * The tab stop of the tree is the node that last had focus, else the selected one, else the first
 * (as long as it is still on the map).
 */
function tabbableOf(
  nodes: readonly VisibleNode<MapNodeKind>[],
  selected: string | null,
  focused: string | null,
): string | undefined {
  const shown = new Set(nodes.map((node) => node.id))
  for (const id of [focused, selected]) {
    if (id !== null && shown.has(id)) return id
  }
  return nodes[0]?.id
}

/** Whether an edge has the selected node at either end. */
function touches(
  edge: { source: string; target: string },
  selected: string | null,
): boolean {
  return edge.source === selected || edge.target === selected
}

/** The colour of an arrowhead, when it is not React Flow's own (the edge stroke's): a relation's,
 * ink on the selection's, and either one faded with the line it ends. */
function arrowColour(
  kind: 'import' | 'relation',
  active: boolean,
  dimmed: boolean,
): { color?: string } {
  const stroke = active
    ? '--graph-edge-active'
    : kind === 'relation'
      ? '--graph-relation'
      : '--graph-edge'
  if (dimmed) {
    return {
      color: `color-mix(in oklab, var(${stroke}) var(--graph-dimmed), transparent)`,
    }
  }
  return active || kind === 'relation' ? { color: `var(${stroke})` } : {}
}

export type FlowView = {
  selected: string | null
  /** The node that last had focus, if any. */
  focused?: string | null
  /** The node to give focus to when it is drawn. */
  takeFocus?: string | null
  /** The nodes that change place do so in one motion. Only a layout of a map already on screen
   * (an expand, a reset) moves nodes: a first layout and a return place them. */
  animate?: boolean
  /** The pointer is Pan: a node wears the grab hand. */
  pan?: boolean
}

/**
 * The nodes with those being dragged (or just dropped, until their layout arrives) where the
 * pointer left them, relative to their group, and never in the motion, which would leave them
 * trailing the pointer. Every other node is the same object, so React Flow draws only those again.
 */
export function withDragging(
  nodes: CodeMapFlowNode[],
  dragging: ReadonlyMap<string, Point>,
): CodeMapFlowNode[] {
  if (dragging.size === 0) return nodes
  return nodes.map((node) => {
    const position = dragging.get(node.id)
    if (position === undefined) return node
    const { className: _motion, ...still } = node
    return { ...still, position }
  })
}

export function flowOf(
  { graph, result }: Laid,
  {
    selected,
    focused = null,
    takeFocus = null,
    animate = false,
    pan = false,
  }: FlowView,
): { nodes: CodeMapFlowNode[]; edges: ImportFlowEdge[] } {
  const places = placesOf(graph.nodes)
  const apart = apartOf(graph.nodes)
  const spotlight = spotlightOf(graph.nodes, selected)
  const tabbable = tabbableOf(graph.nodes, selected, focused)
  const tops = topsOf(graph, result)
  // the target lies wholly above the importer: the import runs back up the page
  const runsUp = ({ source, target }: VisibleGraph['edges'][number]) => {
    const from = tops.get(source)
    const to = tops.get(target)
    const height = result.sizes.get(target)?.height ?? NODE_HEIGHT
    return from !== undefined && to !== undefined && to + height < from
  }
  // the handles an import meets: they are drawn as dots, and the rest stay invisible
  const met = new Map<string, HandlesMet>(
    graph.nodes.map((node) => [node.id, { ...NONE_MET }]),
  )
  for (const edge of graph.edges) {
    if (runsUp(edge)) continue
    const from = met.get(edge.source)
    const to = met.get(edge.target)
    if (from !== undefined) from.out = true
    if (to !== undefined) to.in = true
  }
  const nodes = graph.nodes.map((node): CodeMapFlowNode => {
    const size = result.sizes.get(node.id) ?? {
      width: nodeWidth(node),
      height: NODE_HEIGHT,
    }
    return {
      id: node.id,
      type: typeOf(node),
      ...(animate || pan
        ? { className: cn(animate && MOTION, pan && GRAB) }
        : {}),
      position: result.positions.get(node.id) ?? { x: 0, y: 0 },
      ...(node.group === null ? {} : { parentId: node.group }),
      width: size.width,
      height: size.height,
      // The layout decided the size, so it is also the measured size: React Flow then treats the
      // nodes as initialised at once (a fit of the view waits for that), with no measuring pass.
      measured: { width: size.width, height: size.height },
      handles: handlesOf(size.width, size.height),
      selected: node.id === selected,
      // the group's body is not a target: only its tab is, so a click on empty room pans or
      // deselects, and the tab is what drags the group
      ...(node.isGroup
        ? { style: { pointerEvents: 'none' }, dragHandle: `.${GROUP_TAB}` }
        : {}),
      // whether it can be dragged is the canvas's (the pointer's mode and the lock)
      connectable: false,
      deletable: false,
      // React Flow adds aria-roledescription="node" to a wrapper with no role, which is not valid
      domAttributes: { 'aria-roledescription': undefined },
      data: {
        node,
        tabbable: node.id === tabbable,
        takeFocus: node.id === takeFocus,
        place: places.get(node.id) ?? { level: 1, setSize: 1, position: 1 },
        met: met.get(node.id) ?? NONE_MET,
        apart: apart.get(node.id) ?? null,
        dimmed: spotlight !== null && !spotlight.lit.has(node.id),
      },
    }
  })
  const toFlowEdge = (edge: VisibleEdge): ImportFlowEdge => {
    const active = touches(edge, selected)
    const kind = edge.kind ?? 'import'
    // an edge fades when it is not the spotlit component's: neither end is its code
    const dimmed =
      spotlight !== null &&
      !spotlight.code.has(edge.source) &&
      !spotlight.code.has(edge.target)
    return {
      id: edge.id,
      source: edge.source,
      target: edge.target,
      ...(runsUp(edge) ? { sourceHandle: UP_OUT, targetHandle: UP_IN } : {}),
      type: 'import',
      data: {
        count: edge.count,
        typeOnly: edge.typeOnly,
        kind,
        active,
        dimmed,
      },
      markerEnd: {
        type: MarkerType.ArrowClosed,
        // ReUI's 12 units: drawn in a 20-unit box scaled by the stroke width, so on a 1px stroke
        // the arrow is about 3px long and 4.8px wide (twice that on a relation's 2px)
        width: 12,
        height: 12,
        ...arrowColour(kind, active, dimmed),
      },
      selectable: false,
      focusable: false,
      deletable: false,
      reconnectable: false,
      // edges are decoration: the details card lists what each node imports and is imported by
      domAttributes: { 'aria-hidden': true },
    }
  }
  // The selected node's edges come last, so they paint over the others on their layer.
  const edges = [
    ...graph.edges.filter((edge) => !touches(edge, selected)).map(toFlowEdge),
    ...graph.edges.filter((edge) => touches(edge, selected)).map(toFlowEdge),
  ]
  return { nodes, edges }
}
