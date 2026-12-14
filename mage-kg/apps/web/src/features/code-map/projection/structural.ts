// The structural projection (design §22.2–22.3, ADR 0028): the code map's module nodes regrouped
// by a structural model. Each component is an outline holding its own modules, with the
// components it contains nested inside; the code no rule maps sits in `Not in the model`;
// externals stay at the top under their filters. Imports inside one component stay module edges,
// and imports that cross components fold into the model's relation arrows (ruling R7). With Code
// off, each top-level component is one node and the relations are the only edges. Pure and
// deterministic: the same input in any order gives the same output. What it looks things up in
// is `structuralIndex.ts`.
import { nodesOnCycles } from './cycles'
import {
  compareCodePoints,
  MAX_VISIBLE_NODES,
  noneHidden,
  project,
} from './project'
import {
  added,
  byNameThenId,
  CodeIndex,
  ComponentTree,
  type Counts,
  Membership,
  NO_COUNTS,
} from './structuralIndex'
import type {
  StructuralComponent,
  StructuralInput,
  StructuralOptions,
} from './structuralTypes'
import type {
  CodeMapInput,
  HiddenCounts,
  MapNode,
  MapNodeKind,
  VisibleEdge,
  VisibleGraph,
  VisibleNode,
} from './types'

/** The node of `Not in the model`, the group of the code no rule maps. */
export const UNMAPPED_NODE_ID = 'model:unmapped'

/** Whether an id is one of the model's own nodes (a component, or `Not in the model`) rather than
 * a code node's: the code map has no node of these ids, so what keeps to its nodes leaves them. */
export function isModelNodeId(id: string): boolean {
  return id.startsWith('model:')
}

/** What `Not in the model` is called on the map. */
export const NOT_IN_THE_MODEL = 'Not in the model'

/** A component's node id. Code ids start with their language's scheme (`py:`) or `dir:`, so no
 * component's node can take a code node's id, nor `Not in the model`'s. */
export function componentNodeId(id: string): string {
  return `model:component:${id}`
}

/** Where a node sits in the structural grouping: the outline holding it, `Not in the model`, or
 * `null` at the top. */
type Placed = { group: string | null }

/** A component, or `Not in the model`: the grouping's own nodes. */
type ModelNode = Omit<MapNode, 'kind'> &
  Placed & {
    kind: 'component' | 'unmapped'
    component?: { realized: boolean; parts: number }
  }

/** A node of the structural grouping, before the view decides what it shows: a code node (a
 * module or an external) or one of the model's. */
type GroupingNode = (MapNode & Placed) | ModelNode

/** The folder of a component's first `folder` rule (the engine sorts rules by kind, then path). */
function folderOf(component: StructuralComponent): string | null {
  return (
    component.realizedBy.find((rule) => rule.kind === 'folder')?.path ?? null
  )
}

const pairId = (source: string, target: string) =>
  JSON.stringify([source, target])

type Grouping = {
  roots: GroupingNode[]
  childrenOf: ReadonlyMap<string, GroupingNode[]>
}

/** The structural grouping's nodes: with Code on, the top-level components (each holding its
 * parts, then its own modules), `Not in the model` (the modules no component lists) and the
 * externals; with Code off, the top-level components alone, their parts folded in. */
function groupingOf(
  input: CodeMapInput,
  components: ComponentTree,
  code: CodeIndex,
  membership: Membership,
  showCode: boolean,
): Grouping {
  const childrenOf = new Map<string, GroupingNode[]>()
  const own = new Map<string, { counts: Counts; modules: MapNode[] }>()
  const unmapped: MapNode[] = []
  let unmappedCounts = NO_COUNTS
  for (const node of input.nodes) {
    if (node.kind !== 'module' && node.kind !== 'package') continue
    const component = membership.of(node)
    const counts = code.ownCounts(node)
    if (component === null) {
      if (node.kind === 'module') unmapped.push(node)
      unmappedCounts = added(unmappedCounts, counts)
      continue
    }
    const held = own.get(component) ?? { counts: NO_COUNTS, modules: [] }
    held.counts = added(held.counts, counts)
    if (node.kind === 'module') held.modules.push(node)
    own.set(component, held)
  }

  const componentNode = (each: StructuralComponent): ModelNode => {
    const id = componentNodeId(each.id)
    const parts = components.partsOf.get(each.id) ?? []
    const partNodes = parts.map(componentNode)
    const counts = partNodes.reduce(
      (sum, part) => added(sum, part.counts),
      own.get(each.id)?.counts ?? NO_COUNTS,
    )
    const parent = components.parentOf.get(each.id) ?? null
    if (showCode) {
      const modules = [...(own.get(each.id)?.modules ?? [])]
        .sort(byNameThenId)
        .map((module): GroupingNode => ({ ...module, group: id }))
      childrenOf.set(id, [...partNodes, ...modules])
    }
    return {
      id,
      kind: 'component',
      name: each.label,
      parent: parent === null ? null : componentNodeId(parent),
      languageKind: 'component',
      // its folder, which tells two components of one label apart (`shared` under two source
      // roots); none while no code realizes it, and for a component of file rules alone
      path: each.realized ? folderOf(each) : null,
      roles: [],
      counts,
      group: parent === null ? null : componentNodeId(parent),
      component: { realized: each.realized, parts: components.parts(each.id) },
    }
  }

  const roots: GroupingNode[] = (components.partsOf.get(null) ?? []).map(
    componentNode,
  )
  if (!showCode) return { roots, childrenOf }

  if (unmapped.length > 0) {
    roots.push({
      id: UNMAPPED_NODE_ID,
      kind: 'unmapped',
      name: NOT_IN_THE_MODEL,
      parent: null,
      languageKind: 'unmapped',
      path: null,
      roles: [],
      counts: unmappedCounts,
      group: null,
    })
    childrenOf.set(
      UNMAPPED_NODE_ID,
      [...unmapped]
        .sort(byNameThenId)
        .map((module) => ({ ...module, group: UNMAPPED_NODE_ID })),
    )
  }
  const externals = input.nodes
    .filter((node) => node.kind === 'external')
    .sort(byNameThenId)
  for (const external of externals) roots.push({ ...external, group: null })
  return { roots, childrenOf }
}

type Survey = { kept: ReadonlySet<string>; hidden: HiddenCounts }

/** One breadth-first pass over the grouping, siblings in order. Every outline is open. It counts
 * each hidden module and external under the outermost filter over it, folds the modules into
 * what holds them at the package level, keeps the rest until `maxNodes` are kept and cuts the
 * others. `Not in the model` is drawn only while it holds a module no filter hides. */
function survey(
  grouping: Grouping,
  code: CodeIndex,
  options: StructuralOptions,
): Survey {
  const limit = options.maxNodes ?? MAX_VISIBLE_NODES
  const kept = new Set<string>()
  const hidden = noneHidden()
  const unmappedShows = (grouping.childrenOf.get(UNMAPPED_NODE_ID) ?? []).some(
    (module) => module.kind === 'module' && code.hiddenBy(module) === null,
  )
  const queue = [...grouping.roots]
  for (let index = 0; index < queue.length; index += 1) {
    const node = queue[index]
    // one push per child: spread into one call, a large component's modules overflow the stack
    for (const child of grouping.childrenOf.get(node.id) ?? [])
      queue.push(child)
    if (node.kind === 'module' || node.kind === 'external') {
      const hider = code.hiddenBy(node)
      if (hider === 'tests') hidden.tests += 1
      else if (hider !== null) hidden.kinds[hider] += 1
      if (hider !== null) continue
      if (node.kind === 'module' && options.level === 'package') {
        hidden.level += 1
        continue
      }
    }
    if (node.id === UNMAPPED_NODE_ID && !unmappedShows) continue
    if (kept.size < limit) kept.add(node.id)
    else hidden.truncated += 1
  }
  return { kept, hidden }
}

/** Where a code node is, for the edges and marks that touch it. */
type Place = {
  /** The node an import to or from it is drawn at, with Code on: itself, its outline (a package's
   * own file, or a module at the package level) or `Not in the model`. An end that is no node of
   * the map stands at its own id, which nothing draws, as `project` has it. */
  stand: string
  /** A filter hides it, or it is no node of the map. */
  hidden: boolean
  /** The component it is part of; `null` for code no rule maps, and an end that is no node. */
  component: string | null
}

function placesOf(
  code: CodeIndex,
  membership: Membership,
  options: StructuralOptions,
): (id: string) => Place {
  return (id) => {
    const node = code.byId.get(id)
    if (node === undefined) return { stand: id, hidden: true, component: null }
    const component = membership.of(node)
    const group =
      component === null ? UNMAPPED_NODE_ID : componentNodeId(component)
    const folded =
      node.kind === 'package' ||
      (node.kind === 'module' && options.level === 'package')
    return {
      stand: folded ? group : node.id,
      hidden: code.hiddenBy(node) !== null,
      component,
    }
  }
}

type Edges = { edges: VisibleEdge[]; hidden: number }

/** The model's relations, each drawn between the nodes its components stand at (themselves with
 * Code on; their top-level components with Code off, where relations between parts are internal),
 * then the imports: dropped inside one node, folded when they cross components and the model has
 * the relation they lift to (a model older than the import has none, and the import is drawn),
 * else drawn as import edges, merged per pair. An edge with an end hidden is counted once per
 * pair. */
function edgesOf(
  input: CodeMapInput,
  model: StructuralInput,
  components: ComponentTree,
  place: (id: string) => Place,
  kept: ReadonlySet<string>,
  options: StructuralOptions,
): Edges {
  const drawn = new Map<string, VisibleEdge>()
  const hidden = new Set<string>()
  const relations = new Set<string>()
  const standOf = (component: string) =>
    componentNodeId(options.code ? component : components.root(component))

  for (const relation of model.relations) {
    relations.add(pairId(relation.source, relation.target))
    const source = standOf(relation.source)
    const target = standOf(relation.target)
    if (source === target) continue
    const id = pairId(source, target)
    if (!kept.has(source) || !kept.has(target)) {
      hidden.add(id)
      continue
    }
    const merged = drawn.get(id)
    if (merged === undefined) {
      drawn.set(id, {
        id,
        source,
        target,
        count: relation.importCount,
        typeOnly: relation.typeOnly,
        kind: 'relation',
      })
    } else {
      merged.count += relation.importCount
      merged.typeOnly &&= relation.typeOnly
    }
  }
  if (!options.code) return finish(drawn, hidden)

  const folded = (source: Place, target: Place) => {
    if (source.component === null || target.component === null) return false
    const pair = components.lifted(source.component, target.component)
    return pair !== null && relations.has(pairId(...pair))
  }
  const shown = (end: Place) => !end.hidden && kept.has(end.stand)
  for (const edge of input.edges) {
    const source = place(edge.source)
    const target = place(edge.target)
    if (source.stand === target.stand) continue
    if (folded(source, target)) continue
    const id = pairId(source.stand, target.stand)
    const there = drawn.get(id)
    // an import between two nodes a relation joins is that relation: one edge per pair
    if (there?.kind === 'relation') continue
    if (!shown(source) || !shown(target)) {
      hidden.add(id)
      continue
    }
    if (there === undefined) {
      drawn.set(id, {
        id,
        source: source.stand,
        target: target.stand,
        count: edge.count,
        typeOnly: edge.typeOnly,
        kind: 'import',
      })
    } else {
      there.count += edge.count
      there.typeOnly &&= edge.typeOnly
    }
  }
  return finish(drawn, hidden)
}

function finish(
  drawn: ReadonlyMap<string, VisibleEdge>,
  hidden: ReadonlySet<string>,
): Edges {
  const edges = [...drawn.values()].sort((a, b) =>
    compareCodePoints(a.id, b.id),
  )
  return { edges, hidden: [...hidden].filter((id) => !drawn.has(id)).length }
}

/** The kept nodes that hold every member of one of the payload's cycles, none of them hidden, so
 * the cycle is folded inside them: a component at the package level, or with Code off, where the
 * code is folded into its top-level component and the filters hide nothing. */
function holdersOf(
  sccs: CodeMapInput['sccs'],
  components: ComponentTree,
  place: (id: string) => Place,
  kept: ReadonlySet<string>,
  options: StructuralOptions,
): Set<string> {
  const shownStand = (id: string): string | null => {
    const where = place(id)
    if (options.code) return where.hidden ? null : where.stand
    return where.component === null
      ? null
      : componentNodeId(components.root(where.component))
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

/** The kept nodes, each group before what it holds, depth first, siblings in order. */
function visibleNodes(
  grouping: Grouping,
  kept: ReadonlySet<string>,
  marks: { inCycle: ReadonlySet<string>; containsCycle: ReadonlySet<string> },
): VisibleNode<MapNodeKind>[] {
  const nodes: VisibleNode<MapNodeKind>[] = []
  const visit = (node: GroupingNode, depth: number) => {
    const shown = (grouping.childrenOf.get(node.id) ?? []).filter((child) =>
      kept.has(child.id),
    )
    nodes.push({
      ...node,
      isGroup: shown.length > 0,
      expandable: false,
      expanded: false,
      inCycle: marks.inCycle.has(node.id),
      containsCycle: marks.containsCycle.has(node.id),
      depth,
    })
    for (const child of shown) visit(child, depth + 1)
  }
  for (const root of grouping.roots) if (kept.has(root.id)) visit(root, 0)
  return nodes
}

/**
 * The map as the Code and Structural layers have it (the design's §22.2 table): Code alone is the
 * code map (`project`); Code and Structural regroup the modules into component outlines; Structural
 * alone draws each top-level component as one node; neither draws nothing. Outlines are always
 * open (the expanded set is the code grouping's); the filters apply to the code inside them, and
 * `hidden` counts what they hide as `project` counts it with every package open.
 */
export function projectStructural(
  input: CodeMapInput,
  model: StructuralInput,
  options: StructuralOptions,
): VisibleGraph<MapNodeKind> {
  if (!options.structural) {
    return options.code
      ? project(input, options)
      : { nodes: [], edges: [], hidden: noneHidden() }
  }
  const components = new ComponentTree(model.components)
  const code = new CodeIndex(input, options)
  const membership = new Membership(components)
  const grouping = groupingOf(input, components, code, membership, options.code)
  const { kept, hidden } = survey(grouping, code, options)
  const place = placesOf(code, membership, options)
  const { edges, hidden: hiddenEdges } = edgesOf(
    input,
    model,
    components,
    place,
    kept,
    options,
  )
  const marks = {
    // a type-only import never closes a cycle; a relation always does, since type-only imports
    // count for a relation (ruling 8), as the model's cycle question counts them
    inCycle: nodesOnCycles(
      edges.filter((edge) => edge.kind === 'relation' || !edge.typeOnly),
    ),
    containsCycle: holdersOf(input.sccs, components, place, kept, options),
  }
  return {
    nodes: visibleNodes(grouping, kept, marks),
    edges,
    hidden: { ...hidden, edges: hiddenEdges },
  }
}
