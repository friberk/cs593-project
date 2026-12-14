type CycleEdge = { readonly source: string; readonly target: string }

/** One node on Tarjan's search path: its discovery index, its low link, and how many of its
 * successors it has looked at. */
type Visit = {
  readonly node: string
  readonly index: number
  low: number
  next: number
}

/** The nodes that lie on a cycle: the members of every strongly connected component of two or
 * more nodes, so a self-loop alone is no cycle. Tarjan's algorithm, iterative, so a long chain
 * never overflows the stack. */
export function nodesOnCycles(edges: Iterable<CycleEdge>): Set<string> {
  const successors = new Map<string, string[]>()
  for (const { source, target } of edges) {
    const targets = successors.get(source)
    if (targets === undefined) successors.set(source, [target])
    else targets.push(target)
  }

  const visits = new Map<string, Visit>()
  const stack: string[] = []
  const onStack = new Set<string>()
  const found = new Set<string>()
  const enter = (node: string): Visit => {
    const visit = { node, index: visits.size, low: visits.size, next: 0 }
    visits.set(node, visit)
    stack.push(node)
    onStack.add(node)
    return visit
  }

  for (const start of successors.keys()) {
    if (visits.has(start)) continue
    const path = [enter(start)]
    while (path.length > 0) {
      const visit = path[path.length - 1]
      const targets = successors.get(visit.node) ?? []
      if (visit.next < targets.length) {
        const target = targets[visit.next]
        visit.next += 1
        const seen = visits.get(target)
        if (seen === undefined) {
          path.push(enter(target))
        } else if (onStack.has(target)) {
          visit.low = Math.min(visit.low, seen.index)
        }
        continue
      }
      path.pop()
      const caller = path.at(-1)
      if (caller !== undefined) caller.low = Math.min(caller.low, visit.low)
      if (visit.low !== visit.index) continue
      const component = stack.splice(stack.lastIndexOf(visit.node))
      for (const member of component) onStack.delete(member)
      if (component.length > 1) {
        for (const member of component) found.add(member)
      }
    }
  }
  return found
}
