// What the structural projection looks things up in: the model's components as a tree, the code
// map's nodes with their filters and own counts, and which component each code node is part of.
// Pure; built once per projection.
import { filterKeyOf } from './filterCounts'
import { compareCodePoints } from './project'
import type { StructuralComponent } from './structuralTypes'
import type {
  CodeMapInput,
  FilterKey,
  MapNode,
  ProjectionOptions,
} from './types'

/** What hides a code node: the test filter, or the kind filter of its key. */
export type Hider = 'tests' | FilterKey

export type Counts = MapNode['counts']

export const NO_COUNTS: Counts = { modules: 0, classes: 0, functions: 0 }

export function added(a: Counts, b: Counts): Counts {
  return {
    modules: a.modules + b.modules,
    classes: a.classes + b.classes,
    functions: a.functions + b.functions,
  }
}

/** Siblings by name, then id, in code point order. */
export function byNameThenId(
  a: { name: string; id: string },
  b: { name: string; id: string },
): number {
  return compareCodePoints(a.name, b.name) || compareCodePoints(a.id, b.id)
}

/** The components as a tree: each by its id, under its parent when that is a component the model
 * holds, else at the top, and a containment loop cut at its smallest id, so none is lost. */
export class ComponentTree {
  readonly byId = new Map<string, StructuralComponent>()
  readonly parentOf = new Map<string, string | null>()
  /** Each component's parts (`null`: the top-level ones), by label, then id. */
  readonly partsOf = new Map<string | null, StructuralComponent[]>()

  constructor(components: readonly StructuralComponent[]) {
    const sorted = [...components].sort((a, b) => compareCodePoints(a.id, b.id))
    for (const each of sorted) this.byId.set(each.id, each)
    for (const each of this.byId.values()) {
      const known = each.parent !== null && this.byId.has(each.parent)
      this.parentOf.set(each.id, known ? each.parent : null)
    }
    this.cutLoops()
    for (const [id, parent] of this.parentOf) {
      const each = this.byId.get(id) as StructuralComponent
      const siblings = this.partsOf.get(parent)
      if (siblings === undefined) this.partsOf.set(parent, [each])
      else siblings.push(each)
    }
    for (const siblings of this.partsOf.values()) {
      siblings.sort((a, b) =>
        byNameThenId({ name: a.label, id: a.id }, { name: b.label, id: b.id }),
      )
    }
  }

  /** Walks up from each component in id order; a walk that meets itself has found a loop, which
   * loses its smallest member's parent. Every component then reaches the top. */
  private cutLoops() {
    const settled = new Set<string>()
    for (const id of this.byId.keys()) {
      const path: string[] = []
      for (
        let at: string | null = id;
        at !== null && !settled.has(at);
        at = this.parentOf.get(at) ?? null
      ) {
        const seen = path.indexOf(at)
        if (seen !== -1) {
          const [smallest] = path.slice(seen).sort(compareCodePoints)
          this.parentOf.set(smallest, null)
          break
        }
        path.push(at)
      }
      for (const each of path) settled.add(each)
    }
  }

  /** The component and every component above it, innermost first. */
  chain(id: string): string[] {
    const chain: string[] = []
    for (
      let at: string | null = id;
      at !== null;
      at = this.parentOf.get(at) ?? null
    ) {
      chain.push(at)
    }
    return chain
  }

  root(id: string): string {
    return this.chain(id).at(-1) as string
  }

  /** The pair an import between two components stands for, as the derive lifts imports to
   * relations (A4): their distinct ancestors directly under their lowest common one (the
   * top-level ones, when they share none). `null` when one is the other or contains it, since
   * such an import is internal to the container (ruling R3). */
  lifted(source: string, target: string): [string, string] | null {
    const left = this.chain(source)
    const right = this.chain(target)
    const shared = left.findIndex((id) => right.includes(id))
    if (shared === -1) return [left.at(-1) as string, right.at(-1) as string]
    const across = right.indexOf(left[shared])
    if (shared === 0 || across === 0) return null
    return [left[shared - 1], right[across - 1]]
  }

  /** How many components it contains, at any depth. */
  parts(id: string): number {
    return (this.partsOf.get(id) ?? []).reduce(
      (sum, part) => sum + 1 + this.parts(part.id),
      0,
    )
  }
}

/** The code map's nodes by id, with what the filters hide and what each node defines itself. */
export class CodeIndex {
  readonly byId = new Map<string, MapNode>()
  private readonly childrenOf = new Map<string, MapNode[]>()
  private readonly filters: Pick<ProjectionOptions, 'showTests' | 'hiddenKinds'>
  private readonly hiders = new Map<string, Hider | null>()

  constructor(
    input: CodeMapInput,
    filters: Pick<ProjectionOptions, 'showTests' | 'hiddenKinds'>,
  ) {
    this.filters = filters
    for (const node of input.nodes) {
      this.byId.set(node.id, node)
      if (node.parent === null) continue
      const siblings = this.childrenOf.get(node.parent)
      if (siblings === undefined) this.childrenOf.set(node.parent, [node])
      else siblings.push(node)
    }
  }

  /** What a node defines itself (a module, or a package's own file): its counts less its
   * children's, as a module of its own. */
  ownCounts(node: MapNode): Counts {
    const below = (this.childrenOf.get(node.id) ?? []).reduce(
      (sum, child) => added(sum, child.counts),
      NO_COUNTS,
    )
    return {
      modules: node.kind === 'module' ? 1 : 0,
      classes: node.counts.classes - below.classes,
      functions: node.counts.functions - below.functions,
    }
  }

  /** The outermost filter that hides the node or a node above it in the code, as `project` has
   * it: a module in a hidden folder is hidden with it, wherever the grouping puts it. */
  hiddenBy(node: MapNode): Hider | null {
    const known = this.hiders.get(node.id)
    if (known !== undefined) return known
    const parent = node.parent === null ? undefined : this.byId.get(node.parent)
    const hider = (parent && this.hiddenBy(parent)) ?? this.ownHider(node)
    this.hiders.set(node.id, hider)
    return hider
  }

  private ownHider(node: MapNode): Hider | null {
    if (!this.filters.showTests && node.roles.includes('test')) return 'tests'
    const key = filterKeyOf(node)
    return this.filters.hiddenKinds.has(key) ? key : null
  }
}

/** Which component each code node is part of (ADR 0031). The engine computes membership once, with
 * `realize`, and serves it as each component's `modules` and `folders` lists; this only reads
 * them (it never matches a rule's path). A node on no list is part of no component, which is also
 * what a folder no component lists, a file-rule component's package and a test package are. Should
 * two lists name one node, the smaller component id holds it. */
export class Membership {
  private readonly members = new Map<string, string>()

  constructor(components: ComponentTree) {
    for (const each of components.byId.values()) {
      for (const id of [...each.modules, ...each.folders]) {
        if (!this.members.has(id)) this.members.set(id, each.id)
      }
    }
  }

  of(node: MapNode): string | null {
    return this.members.get(node.id) ?? null
  }
}
