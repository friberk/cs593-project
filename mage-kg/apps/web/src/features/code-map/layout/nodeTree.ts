import type { LayoutNode } from './types'

/** Order by UTF-16 code units: the same on every machine, which `localeCompare` is not. */
export function compareIds(a: string, b: string): number {
  if (a < b) return -1
  return a > b ? 1 : 0
}

/** The nodes of a layout as a tree: who holds whom. */
export type NodeTree = {
  /** The nodes held by a group, or by nothing (`null`: the top level), in input order. */
  children(parent: string | null): readonly LayoutNode[]
  /** Whether the node holds at least one other. */
  isContainer(id: string): boolean
  node(id: string): LayoutNode | undefined
  /** Whether `id` is `ancestor` or sits anywhere inside it. */
  isWithin(id: string, ancestor: string): boolean
  /** Every container's id, deepest first, then `null` for the top level. */
  framesBottomUp(): (string | null)[]
}

/** Indexes the nodes, and refuses a graph that is not a forest of groups: it would never lay out. */
export function indexNodes(nodes: readonly LayoutNode[]): NodeTree {
  const byId = new Map<string, LayoutNode>()
  for (const node of nodes) {
    if (byId.has(node.id)) throw new Error(`two nodes are called ${node.id}`)
    byId.set(node.id, node)
  }
  const held = new Map<string | null, LayoutNode[]>()
  for (const node of nodes) {
    if (node.parent !== null) {
      const parent = byId.get(node.parent)
      if (!parent)
        throw new Error(
          `${node.id} names a parent that is not in the layout: ${node.parent}`,
        )
      if (!parent.isGroup)
        throw new Error(
          `${node.id} names a parent that is not a group: ${node.parent}`,
        )
    }
    const siblings = held.get(node.parent)
    if (siblings) siblings.push(node)
    else held.set(node.parent, [node])
  }
  const parentOf = new Map(nodes.map((node) => [node.id, node.parent]))
  for (const node of nodes) {
    let up = parentOf.get(node.id)
    for (let steps = 0; up !== undefined && up !== null; steps += 1) {
      if (steps > nodes.length)
        throw new Error(`groups hold each other: ${node.id}`)
      up = parentOf.get(up)
    }
  }
  const depth = (id: string): number => {
    let levels = 0
    for (
      let up = parentOf.get(id);
      up !== undefined && up !== null;
      up = parentOf.get(up)
    )
      levels += 1
    return levels
  }
  return {
    children: (parent) => held.get(parent) ?? [],
    isContainer: (id) => (held.get(id)?.length ?? 0) > 0,
    node: (id) => byId.get(id),
    isWithin: (id, ancestor) => {
      let up: string | null | undefined = id
      while (up !== null && up !== undefined) {
        if (up === ancestor) return true
        up = parentOf.get(up)
      }
      return false
    },
    framesBottomUp: () => {
      const containers = [...held.keys()].filter(
        (id): id is string => id !== null,
      )
      containers.sort((a, b) => depth(b) - depth(a) || compareIds(a, b))
      return [...containers, null]
    },
  }
}
