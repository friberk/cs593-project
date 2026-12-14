import type {
  Box,
  FreshLayout,
  LayoutEdge,
  LayoutInput,
  LayoutMemory,
  LayoutNode,
  LayoutResult,
  Pin,
  Point,
  Size,
} from './types'

/** Test support for the layout: small builders so a test reads as the graph it describes. */

export function leaf(
  id: string,
  parent: string | null = null,
  width = 100,
  height = 40,
): LayoutNode {
  return { id, parent, width, height, isGroup: false }
}

/** A node drawn after the rest, in the last layer (an outside package). */
export function last(id: string, parent: string | null = null): LayoutNode {
  return { id, parent, width: 100, height: 40, isGroup: false, last: true }
}

export function group(id: string, parent: string | null = null): LayoutNode {
  return { id, parent, width: 0, height: 0, isGroup: true }
}

type Pairs = Record<string, readonly [number, number]>

/** A fresh layout from `id: [x, y]` positions and `id: [width, height]` sizes (groups need one). */
export function freshOf(positions: Pairs, sizes: Pairs = {}): FreshLayout {
  return {
    positions: new Map(
      Object.entries(positions).map(([id, [x, y]]) => [id, { x, y }]),
    ),
    sizes: new Map(
      Object.entries(sizes).map(([id, [width, height]]) => [
        id,
        { width, height },
      ]),
    ),
  }
}

export function inputOf(
  nodes: readonly LayoutNode[],
  previous?: LayoutResult,
  edges: readonly LayoutEdge[] = [],
  pins?: ReadonlyMap<string, Pin>,
): LayoutInput {
  return {
    nodes,
    edges,
    previous: previous?.positions ?? new Map(),
    ...(previous ? { memory: previous.memory } : {}),
    ...(pins ? { pins } : {}),
  }
}

/** Pins from `id: [parent, x, y]`, as a drop leaves them. */
export function pinsOf(
  pins: Record<string, readonly [string | null, number, number]>,
): Map<string, Pin> {
  return new Map(
    Object.entries(pins).map(([id, [parent, x, y]]) => [
      id,
      { parent, position: { x, y } },
    ]),
  )
}

/** The input for a fixture graph, anchored to the layout `previous` if there is one. */
export function inputFor(
  graph: CodeMapFixture,
  previous?: LayoutResult,
): LayoutInput {
  return inputOf(graph.nodes, previous, graph.edges)
}

/** A previous layout written out by hand: positions, and the sizes and parents they came with. */
export function previousOf(
  nodes: readonly LayoutNode[],
  positions: Pairs,
  sizes: Pairs = {},
  expansions: LayoutMemory['expansions'] = new Map(),
): LayoutResult {
  const sizeOf = new Map<string, Size>()
  for (const node of nodes) {
    const given = sizes[node.id]
    sizeOf.set(
      node.id,
      given
        ? { width: given[0], height: given[1] }
        : { width: node.width, height: node.height },
    )
  }
  return {
    positions: new Map(
      Object.entries(positions).map(([id, [x, y]]) => [id, { x, y }]),
    ),
    sizes: sizeOf,
    memory: {
      sizes: sizeOf,
      parents: new Map(nodes.map((node) => [node.id, node.parent])),
      expansions,
    },
  }
}

/** A small deterministic random generator (mulberry32), so a fixture is the same on every run. */
function seeded(seed: number): () => number {
  let state = seed
  return () => {
    state = (state + 0x6d2b79f5) | 0
    let t = Math.imul(state ^ (state >>> 15), 1 | state)
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

const PACKAGES = ['p0', 'p1', 'p2', 'p3', 'p4']
const MODULES_PER_PACKAGE = 10
const TOP_LEVEL = 10

export type CodeMapFixture = { nodes: LayoutNode[]; edges: LayoutEdge[] }

/**
 * A graph shaped like a code map: five packages of ten modules and ten top-level modules, joined
 * by 112 seeded import edges. An open package is a group holding its modules; a closed one is a
 * leaf, and every edge is drawn between the deepest visible node at each end. `added` modules
 * (`p1.m10`, `t10`) join with two edges each; `removed` ones leave with theirs.
 */
export function codeMapFixture(
  options: {
    open?: readonly string[]
    added?: readonly string[]
    removed?: readonly string[]
  } = {},
): CodeMapFixture {
  const open = new Set(options.open ?? [])
  const removed = new Set(options.removed ?? [])
  const modules = [
    ...PACKAGES.flatMap((p) =>
      Array.from({ length: MODULES_PER_PACKAGE }, (_, m) => `${p}.m${m}`),
    ),
    ...Array.from({ length: TOP_LEVEL }, (_, t) => `t${t}`),
  ]
  const random = seeded(20261030)
  const pick = () => modules[Math.floor(random() * modules.length)] as string
  const imports: [string, string][] = []
  for (let i = 0; i < 112; i += 1) {
    const from = pick()
    const to = pick()
    if (from !== to) imports.push([from, to])
  }
  const added = options.added ?? []
  for (const module of added)
    imports.push([module, modules[0] as string], ['t0', module])
  const present = [...modules, ...added].filter((id) => !removed.has(id))

  const packageOf = (id: string) =>
    id.includes('.') ? (id.split('.')[0] as string) : null
  const visible = (id: string) => {
    const owner = packageOf(id)
    return owner !== null && !open.has(owner) ? owner : id
  }
  const nodes: LayoutNode[] = []
  for (const p of PACKAGES) {
    nodes.push(open.has(p) ? group(p) : leaf(p, null, 160, 40))
  }
  for (const id of present) {
    const owner = packageOf(id)
    if (owner === null) nodes.push(leaf(id, null, 120, 32))
    else if (open.has(owner)) nodes.push(leaf(id, owner, 120, 32))
  }
  const edges = new Map<string, LayoutEdge>()
  for (const [from, to] of imports) {
    if (removed.has(from) || removed.has(to)) continue
    const source = visible(from)
    const target = visible(to)
    if (source === target) continue
    const id = `${source}->${target}`
    edges.set(id, { id, source, target })
  }
  return { nodes, edges: [...edges.values()] }
}

export function at(result: LayoutResult, id: string): Point {
  const point = result.positions.get(id)
  if (!point) throw new Error(`no position for ${id}`)
  return point
}

export function sizeOf(result: LayoutResult, id: string): Size {
  const size = result.sizes.get(id)
  if (!size) throw new Error(`no size for ${id}`)
  return size
}

export function boxOf(result: LayoutResult, id: string): Box {
  return { ...at(result, id), ...sizeOf(result, id) }
}

/** The boxes of the nodes that share one parent, by id. */
export function boxesOf(
  result: LayoutResult,
  ids: readonly string[],
): Map<string, Box> {
  return new Map(ids.map((id) => [id, boxOf(result, id)]))
}

function pairs<T>(items: readonly T[]): [T, T][] {
  return items.flatMap((first, i) =>
    items.slice(i + 1).map((second): [T, T] => [first, second]),
  )
}

/** How far apart the two boxes are: the larger of their gaps on the two axes (negative: overlap). */
function gapBetween(a: Box, b: Box): number {
  return Math.max(
    a.x - (b.x + b.width),
    b.x - (a.x + a.width),
    a.y - (b.y + b.height),
    b.y - (a.y + a.height),
  )
}

/** The smallest gap between any two of the boxes (S5 asks for at least 24). */
export function minimumGap(boxes: ReadonlyMap<string, Box>): number {
  return Math.min(
    ...pairs([...boxes.values()]).map(([a, b]) => gapBetween(a, b)),
  )
}

/** The pairs whose left-right or above-below order differs between the two layouts (S4 asks for none). */
export function flippedPairs(
  before: ReadonlyMap<string, Box>,
  after: ReadonlyMap<string, Box>,
): string[] {
  const left = (a: Box, b: Box) => a.x + a.width <= b.x
  const above = (a: Box, b: Box) => a.y + a.height <= b.y
  return pairs([...before.keys()])
    .filter(([first, second]) => {
      const a0 = before.get(first) as Box
      const b0 = before.get(second) as Box
      const a1 = after.get(first) as Box
      const b1 = after.get(second) as Box
      return (
        (left(a0, b0) && !left(a1, b1)) ||
        (left(b0, a0) && !left(b1, a1)) ||
        (above(a0, b0) && !above(a1, b1)) ||
        (above(b0, a0) && !above(b1, a1))
      )
    })
    .map(([first, second]) => `${first}/${second}`)
}
