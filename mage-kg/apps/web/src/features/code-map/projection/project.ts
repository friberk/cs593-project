// The code map's projection: the payload, the expanded set, the level and the filters in; the
// visible graph out. Pure and deterministic: the same input in any order gives the same output.
import { nodesOnCycles } from './cycles'
import { filterKeyOf, isLeaf } from './filterCounts'
import type {
  CodeMapInput,
  CodeNodeKind,
  FilterKey,
  HiddenCounts,
  MapNode,
  ProjectionOptions,
  VisibleEdge,
  VisibleGraph,
  VisibleNode,
} from './types'

export const MAX_VISIBLE_NODES = 1500

const KIND_ORDER: Record<CodeNodeKind, number> = {
  directory: 0,
  package: 1,
  module: 2,
  external: 3,
}

/** A UTF-16 code unit's rank in code point order: surrogates (astral code points) sort after
 * every other unit, as their code points do. */
function codePointRank(unit: number): number {
  if (unit >= 0xd800 && unit <= 0xdfff) return unit + 0x2000
  if (unit >= 0xe000) return unit - 0x800
  return unit
}

/** Code point order, which is UTF-8 byte order: the order the engine sorts ids in. */
export function compareCodePoints(a: string, b: string): number {
  const shorter = Math.min(a.length, b.length)
  for (let index = 0; index < shorter; index += 1) {
    const left = a.charCodeAt(index)
    const right = b.charCodeAt(index)
    if (left !== right) return codePointRank(left) - codePointRank(right)
  }
  return a.length - b.length
}

/** Siblings by kind (folders, packages, modules, externals), then name, then id. */
function bySibling(a: MapNode, b: MapNode): number {
  return (
    KIND_ORDER[a.kind] - KIND_ORDER[b.kind] ||
    compareCodePoints(a.name, b.name) ||
    compareCodePoints(a.id, b.id)
  )
}

type Tree = { roots: MapNode[]; children: ReadonlyMap<string, MapNode[]> }

function treeOf(nodes: readonly MapNode[]): Tree {
  const roots: MapNode[] = []
  const children = new Map<string, MapNode[]>()
  for (const node of nodes) {
    if (node.parent === null) {
      roots.push(node)
      continue
    }
    const siblings = children.get(node.parent)
    if (siblings === undefined) children.set(node.parent, [node])
    else siblings.push(node)
  }
  roots.sort(bySibling)
  for (const siblings of children.values()) siblings.sort(bySibling)
  return { roots, children }
}

/** A view that leaves nothing out. */
export function noneHidden(): HiddenCounts {
  return {
    tests: 0,
    kinds: { directory: 0, package: 0, module: 0, external: 0, stdlib: 0 },
    level: 0,
    truncated: 0,
    edges: 0,
  }
}

/** What hides a node: the test filter, or the kind filter of its key. */
type Hider = 'tests' | FilterKey

/** The options as rules about one node. */
type Rules = {
  /** The filter that hides the node itself, if any; what it holds goes with it. */
  hider: (node: MapNode) => Hider | null
  /** The level folds the node into its parent: modules, at the package level. */
  folded: (node: MapNode) => boolean
}

function rulesOf(options: ProjectionOptions): Rules {
  return {
    hider: (node) => {
      if (!options.showTests && node.roles.includes('test')) return 'tests'
      const key = filterKeyOf(node)
      return options.hiddenKinds.has(key) ? key : null
    },
    folded: (node) => options.level === 'package' && node.kind === 'module',
  }
}

/** Where a node stands in the view, whether or not it is shown. */
type Place = {
  /** The node itself when the expanded set and the level reach it; otherwise the deepest
   * ancestor they reach. A top-level module the level folds stands for itself. */
  stand: string
  /** The outermost filter that hides the node or a node above it. */
  hiddenBy: Hider | null
  /** The expanded set reaches the node, or it sits inside a hidden node that is counted: a
   * hidden node is counted once the node its filter hides is reached, open or closed. */
  counted: boolean
}

type Survey = {
  places: ReadonlyMap<string, Place>
  /** The visible nodes: reached, neither hidden nor folded, and within `maxNodes`. */
  kept: ReadonlySet<string>
  hidden: HiddenCounts
}

/** One breadth-first pass over the whole tree, siblings in order. It places every node, counts
 * each hidden leaf (module or external) under the outermost filter over it once that filter's
 * node is reached, and settles each reached node no filter hides (at the top, or its parent
 * reached and expanded): folded by the level, kept, or cut once `maxNodes` are kept. */
function survey(tree: Tree, rules: Rules, options: ProjectionOptions): Survey {
  const limit = options.maxNodes ?? MAX_VISIBLE_NODES
  const places = new Map<string, Place>()
  const kept = new Set<string>()
  const hidden = noneHidden()
  const queue: { node: MapNode; parent: Place | null; reached: boolean }[] =
    tree.roots.map((node) => ({ node, parent: null, reached: true }))
  for (let index = 0; index < queue.length; index += 1) {
    const { node, parent, reached } = queue[index]
    const folded = rules.folded(node)
    const place: Place = {
      stand: (reached && !folded) || parent === null ? node.id : parent.stand,
      hiddenBy: parent?.hiddenBy ?? rules.hider(node),
      counted:
        reached ||
        (parent !== null && parent.hiddenBy !== null && parent.counted),
    }
    places.set(node.id, place)
    if (place.hiddenBy !== null) {
      if (place.counted && isLeaf(node)) {
        if (place.hiddenBy === 'tests') hidden.tests += 1
        else hidden.kinds[place.hiddenBy] += 1
      }
    } else if (reached) {
      if (folded) hidden.level += 1
      else if (kept.size < limit) kept.add(node.id)
      else hidden.truncated += 1
    }
    const opens = reached && options.expanded.has(node.id)
    for (const child of tree.children.get(node.id) ?? []) {
      queue.push({ node: child, parent: place, reached: opens })
    }
  }
  return { places, kept, hidden }
}

type Marks = {
  inCycle: ReadonlySet<string>
  containsCycle: ReadonlySet<string>
}

/** The kept nodes, each parent before its children, depth first, siblings in order. */
function visibleNodes(
  tree: Tree,
  rules: Rules,
  options: ProjectionOptions,
  kept: ReadonlySet<string>,
  marks: Marks,
): VisibleNode[] {
  const shows = (node: MapNode) =>
    rules.hider(node) === null && !rules.folded(node)
  const nodes: VisibleNode[] = []
  const visit = (node: MapNode, group: string | null, depth: number) => {
    const children = tree.children.get(node.id) ?? []
    const expandable = children.some(shows)
    const shown = children.filter((child) => kept.has(child.id))
    nodes.push({
      ...node,
      group,
      isGroup: shown.length > 0,
      expandable,
      expanded: expandable && options.expanded.has(node.id),
      inCycle: marks.inCycle.has(node.id),
      containsCycle: marks.containsCycle.has(node.id),
      depth,
    })
    for (const child of shown) visit(child, node.id, depth + 1)
  }
  for (const root of tree.roots) if (kept.has(root.id)) visit(root, null, 0)
  return nodes
}

/** The visible nodes each holding every member of one payload cycle, none of them hidden. */
function holdersOf(
  sccs: CodeMapInput['sccs'],
  places: ReadonlyMap<string, Place>,
  kept: ReadonlySet<string>,
): Set<string> {
  const shownStand = (id: string) => {
    const place = places.get(id)
    return place === undefined || place.hiddenBy !== null ? null : place.stand
  }
  const holders = new Set<string>()
  for (const scc of sccs) {
    const stands = new Set(scc.map(shownStand))
    const [stand] = stands
    if (stands.size === 1 && stand !== null && kept.has(stand)) {
      holders.add(stand)
    }
  }
  return holders
}

/** Each import lifted to the nodes its ends stand at: drawn there when both are shown, merged
 * with the imports that land on the same pair; dropped when they stand at one node; and counted
 * as a hidden edge of the view when an end is hidden. */
function edgesOf(
  imports: CodeMapInput['edges'],
  places: ReadonlyMap<string, Place>,
  visible: ReadonlySet<string>,
): { edges: VisibleEdge[]; hidden: number } {
  const end = (id: string) => {
    const place = places.get(id)
    const stand = place?.stand ?? id
    const shown =
      place !== undefined && place.hiddenBy === null && visible.has(place.stand)
    return { stand, shown }
  }
  const drawn = new Map<string, VisibleEdge>()
  const hidden = new Set<string>()
  for (const edge of imports) {
    const source = end(edge.source)
    const target = end(edge.target)
    if (source.stand === target.stand) continue
    const id = JSON.stringify([source.stand, target.stand])
    if (!source.shown || !target.shown) {
      hidden.add(id)
      continue
    }
    const merged = drawn.get(id)
    if (merged === undefined) {
      drawn.set(id, {
        id,
        source: source.stand,
        target: target.stand,
        count: edge.count,
        typeOnly: edge.typeOnly,
      })
    } else {
      merged.count += edge.count
      merged.typeOnly &&= edge.typeOnly
    }
  }
  const edges = [...drawn.values()].sort((a, b) =>
    compareCodePoints(a.id, b.id),
  )
  return { edges, hidden: [...hidden].filter((id) => !drawn.has(id)).length }
}

export function project(
  input: CodeMapInput,
  options: ProjectionOptions,
): VisibleGraph {
  const tree = treeOf(input.nodes)
  const rules = rulesOf(options)
  const { places, kept, hidden } = survey(tree, rules, options)
  const { edges, hidden: hiddenEdges } = edgesOf(input.edges, places, kept)
  const marks = {
    inCycle: nodesOnCycles(edges.filter((edge) => !edge.typeOnly)),
    containsCycle: holdersOf(input.sccs, places, kept),
  }
  const nodes = visibleNodes(tree, rules, options, kept, marks)

  return { nodes, edges, hidden: { ...hidden, edges: hiddenEdges } }
}

/**
 * Where an import to or from each node is drawn: the node it stands at when the view shows it (the
 * node itself when the expanded set and the level reach it, else the deepest closed or folding
 * ancestor), and `null` when a filter hides it or the node limit cut it, so nothing is drawn for it.
 * Edges are lifted to these stands, so a reader of the map's imports agrees with the canvas.
 */
export function standsOf(
  input: CodeMapInput,
  options: ProjectionOptions,
): ReadonlyMap<string, string | null> {
  const { places, kept } = survey(
    treeOf(input.nodes),
    rulesOf(options),
    options,
  )
  return new Map(
    [...places].map(([id, place]) => [
      id,
      place.hiddenBy === null && kept.has(place.stand) ? place.stand : null,
    ]),
  )
}

/** The most direct children a lone package may have and still be opened on a first view: a
 * package with more would draw a crowd that fits only at a zoom too small to read. */
export const FIRST_VIEW_MAX_CHILDREN = 30

/** The most nodes of the repository's own (folders, packages and modules) a first view shows, as
 * the default view draws them (test code hidden, the Modules level). One budget for the whole map:
 * a cap per package let five lone packages of a few dozen modules each open together, and the
 * whole was a crowd. Outside packages are not counted: they stand at the top whatever opens. */
export const FIRST_VIEW_NODE_BUDGET = 40

const isTestNode = (node: MapNode) => node.roles.includes('test')

/** The one package a container holds alone (test packages left out, since test code starts
 * hidden), if it has at most `FIRST_VIEW_MAX_CHILDREN` direct children. */
function lonePackageIn(
  tree: Tree,
  children: readonly MapNode[],
): MapNode | null {
  const packages = children.filter(
    (node) => node.kind === 'package' && !isTestNode(node),
  )
  const only = packages.length === 1 ? packages[0] : null
  const crowded =
    only !== null &&
    (tree.children.get(only.id)?.length ?? 0) > FIRST_VIEW_MAX_CHILDREN
  return only === null || crowded ? null : only
}

/**
 * A repository's first expanded set, opened breadth first within one budget
 * (`FIRST_VIEW_NODE_BUDGET`): first every folder from the top until its branch reaches a package
 * or a module, then, in each container opened so (the top, a folder, a package), the one package
 * it holds alone. An opening is taken only if the nodes the view then shows stay within the
 * budget; one that does not fit is skipped and the next is tried, so a small package can still
 * open after a large one did not. Pure, and run once per repository.
 */
export function initialExpanded(input: CodeMapInput): Set<string> {
  const tree = treeOf(input.nodes)
  const expanded = new Set<string>()
  // What the view shows of the repository's own: the top, minus test code and outside packages.
  let shown = tree.roots.filter(
    (node) => node.kind !== 'external' && !isTestNode(node),
  ).length
  /** Opens a node if what it adds fits. Test code is hidden, so opening it adds nothing. */
  const open = (node: MapNode, hidden: boolean): boolean => {
    const added = hidden
      ? 0
      : (tree.children.get(node.id) ?? []).filter((child) => !isTestNode(child))
          .length
    if (shown + added > FIRST_VIEW_NODE_BUDGET) return false
    shown += added
    expanded.add(node.id)
    return true
  }

  // The folders first: the top, then each folder that opened, which makes a container to look in.
  const containers = [{ children: tree.roots, hidden: false }]
  for (const { children, hidden } of containers) {
    for (const node of children) {
      if (node.kind !== 'directory') continue
      const inside = hidden || isTestNode(node)
      if (open(node, inside)) {
        containers.push({
          children: tree.children.get(node.id) ?? [],
          hidden: inside,
        })
      }
    }
  }
  // Then the lone packages, in the order their containers opened; one that opens may hold another.
  const lone: { node: MapNode; hidden: boolean }[] = []
  for (const { children, hidden } of containers) {
    const node = lonePackageIn(tree, children)
    if (node !== null) lone.push({ node, hidden })
  }
  for (const { node, hidden } of lone) {
    if (!open(node, hidden)) continue
    const inner = lonePackageIn(tree, tree.children.get(node.id) ?? [])
    if (inner !== null) lone.push({ node: inner, hidden })
  }
  return expanded
}
