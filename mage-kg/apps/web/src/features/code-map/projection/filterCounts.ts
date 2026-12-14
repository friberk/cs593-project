import type { CodeMapInput, FilterCounts, FilterKey, MapNode } from './types'

/** The kind filter that covers `node`: its kind, except that the standard library is its own. */
export function filterKeyOf(node: MapNode): FilterKey {
  return node.kind === 'external' && node.languageKind === 'stdlib'
    ? 'stdlib'
    : node.kind
}

/** A module or an external: what the filters count. Folders and packages are never counted;
 * the leaves inside them are. */
export function isLeaf(node: MapNode): boolean {
  return node.kind === 'module' || node.kind === 'external'
}

/** How many leaf modules and externals each filter covers, whatever is expanded: the leaves it
 * hides with every node open. A filter covers its own nodes (test code; the nodes of a key) and
 * everything inside them. */
export function filterCounts(input: CodeMapInput): FilterCounts {
  const children = new Map<string | null, MapNode[]>()
  for (const node of input.nodes) {
    const siblings = children.get(node.parent)
    if (siblings === undefined) children.set(node.parent, [node])
    else siblings.push(node)
  }
  const counts: FilterCounts = {
    tests: 0,
    kinds: { directory: 0, package: 0, module: 0, external: 0, stdlib: 0 },
  }
  const visit = (
    node: MapNode,
    above: { test: boolean; keys: ReadonlySet<FilterKey> },
  ) => {
    const test = above.test || node.roles.includes('test')
    const keys = new Set(above.keys).add(filterKeyOf(node))
    if (isLeaf(node)) {
      if (test) counts.tests += 1
      for (const key of keys) counts.kinds[key] += 1
    }
    for (const child of children.get(node.id) ?? []) {
      visit(child, { test, keys })
    }
  }
  for (const root of children.get(null) ?? []) {
    visit(root, { test: false, keys: new Set() })
  }
  return counts
}
