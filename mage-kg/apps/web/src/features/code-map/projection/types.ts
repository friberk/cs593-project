// The projection's own input and output types. The input mirrors the code-map payload's structure
// (directories, packages, modules and externals; never classes or functions), so the projection
// does not wait for the generated client.

/** The kinds of node the code map's payload holds. */
export type CodeNodeKind = 'directory' | 'package' | 'module' | 'external'

/** Every kind of node a map draws: the code's, and a structural model's own (a component, and
 * `Not in the model`, which holds the code no rule maps; `projectStructural`). */
export type MapNodeKind = CodeNodeKind | 'component' | 'unmapped'

/** What a kind filter names: a kind of code node, or the standard library, which is counted and
 * filtered apart from the other externals (an external whose language kind is `stdlib`). The
 * filters are the code's: a component is never filtered. */
export type FilterKey = CodeNodeKind | 'stdlib'

/** A node of the code map's payload. */
export type MapNode = {
  id: string
  kind: CodeNodeKind
  name: string
  /** The container's id; `null` at the top. Every parent is a node of the same input. */
  parent: string | null
  languageKind: string
  path: string | null
  roles: readonly 'test'[]
  /** The node's descendants by kind, itself not counted. */
  counts: { modules: number; classes: number; functions: number }
}

/** Every import from `source` to `target`: `count` summed, `typeOnly` when every one is. */
export type MapEdge = {
  source: string
  target: string
  count: number
  typeOnly: boolean
}

export type CodeMapInput = {
  nodes: readonly MapNode[]
  edges: readonly MapEdge[]
  /** The payload's strongly connected components of two or more nodes, type-only edges left out. */
  sccs: readonly (readonly string[])[]
}

/** `package` shows packages and folders only; `module` shows modules too. */
export type Level = 'module' | 'package'

export type ProjectionOptions = {
  expanded: ReadonlySet<string>
  showTests: boolean
  level: Level
  hiddenKinds: ReadonlySet<FilterKey>
  /** The most nodes shown; `MAX_VISIBLE_NODES` when left out. */
  maxNodes?: number
}

/** A node the view draws. `K` is the kinds it may be: the code's alone by default (what `project`
 * draws), and a structural model's too for what `projectStructural` draws, so a reader that has
 * not learnt to draw a component cannot be handed one. */
export type VisibleNode<K extends MapNodeKind = CodeNodeKind> = Omit<
  MapNode,
  'kind'
> & {
  kind: K
  /** The visible group holding this node (its parent, or in a structural grouping the outline a
   * module sits in), `null` at the top. */
  group: string | null
  /** An expanded node drawn as a group holding at least one visible child. */
  isGroup: boolean
  /** It holds a child that expanding it would show (the level and the filters allowing). */
  expandable: boolean
  /** It is expandable and in the expanded set. */
  expanded: boolean
  /** It lies on a cycle of the visible edges, type-only edges left out. An edge between a group
   * and a node inside it counts too. */
  inCycle: boolean
  /** It holds every member of one of the payload's cycles, none of them hidden, so that cycle
   * is folded inside it. */
  containsCycle: boolean
  /** How many visible nodes are above it: 0 at the top. */
  depth: number
  /** A component's own facts (`kind === 'component'` only): whether code realizes it, and how
   * many components it contains, at any depth. */
  component?: { realized: boolean; parts: number }
}

/** Every import between two visible nodes, merged. One end may be a group and the other a node
 * inside it (a package's `__init__.py` importing its own module, or the reverse): such an edge
 * is drawn, and with its reverse it marks both ends in-cycle. */
export type VisibleEdge = {
  /** `JSON.stringify([source, target])`: no two pairs share one, whatever the ids hold. */
  id: string
  source: string
  target: string
  count: number
  typeOnly: boolean
  /** What it stands for, in a structural grouping: imports between code nodes, or a model
   * relation between two components (`count` is then its import count). `project` leaves it
   * out: every edge it draws is imports. */
  kind?: 'import' | 'relation'
}

/** What the view does not show, so the header's "…" menu never guesses.
 * - Filters count leaf modules and externals, never folders or packages: each hidden leaf once,
 *   under the outermost filter over it, once the node that filter hides is reached (at the top,
 *   or its parent reached and expanded), open or closed. So a closed hidden `tests/` counts every
 *   test module inside it, while a test module inside a closed visible package is not counted
 *   until the package opens (closing is not hiding).
 * - Every reached node no filter hides is visible, folded by the level or cut. */
export type HiddenCounts = {
  /** Leaf modules and externals hidden as test code (`showTests` off). */
  tests: number
  /** Leaf modules and externals hidden by each kind filter. */
  kinds: Record<FilterKey, number>
  /** Modules this level hides that the `module` level would show with the same expanded set. */
  level: number
  /** Nodes of any kind cut past `maxNodes`, in breadth-first order. */
  truncated: number
  /** Edges of this view not drawn because an end is hidden, folded away at the top or cut: each
   * counted once, as the view would draw it. */
  edges: number
}

export type VisibleGraph<K extends MapNodeKind = CodeNodeKind> = {
  nodes: VisibleNode<K>[]
  edges: VisibleEdge[]
  hidden: HiddenCounts
}

/** How many leaf modules and externals each filter covers, whatever is expanded: what it hides
 * with every node open, so the menu's counts and its mark agree. */
export type FilterCounts = { tests: number; kinds: Record<FilterKey, number> }
