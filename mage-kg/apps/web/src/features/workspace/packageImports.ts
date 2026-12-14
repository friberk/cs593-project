import type { CodeMapInput } from '@/features/code-map/projection/types'
import { qualifiedOf } from './nodeText'

/** One outside end of a package's imports, merged over every module of the package that has them. */
export type PackageImport = {
  /** The outside end as the map draws it. */
  outer: string
  count: number
  /** Every merged import is inside `if TYPE_CHECKING:`. */
  typeOnly: boolean
  /** The package's own nodes (its modules, or the package for its `__init__`) that hold them. */
  via: string[]
  /** Each (inner node, far end) pair merged into the row, so the lines can be asked for. */
  pairs: { inner: string; far: string }[]
}

/**
 * A package's imports, as the map draws them but from **all** the payload's edges, so an end the
 * level or a filter hides is still listed (picking it reveals it). Every edge whose inner end is the
 * package or one of its descendants and whose other end is outside it counts, re-aggregated by the
 * stand the map lifts the outside end to (`standsOf`), else the end itself when the map draws none.
 * Imports
 * among the package's own modules are not listed.
 *
 * `out` is what the package imports; `in` is who imports it.
 */
export function packageImports(
  input: CodeMapInput,
  packageId: string,
  direction: 'out' | 'in',
  stands: ReadonlyMap<string, string | null>,
): PackageImport[] {
  const parents = new Map(input.nodes.map((node) => [node.id, node.parent]))
  const within = (id: string, container: string) => {
    for (
      let at: string | null | undefined = id;
      at != null;
      at = parents.get(at)
    ) {
      if (at === container) return true
    }
    return false
  }
  // The end as the map draws it: where its imports are lifted to. Nothing is drawn for an end a
  // filter hides or the node limit cut (nor for one the map does not hold): it stays itself, never
  // the open group around it, which would claim the whole group imports it.
  const drawnAs = (id: string) => stands.get(id) ?? id

  const rows = new Map<string, PackageImport>()
  for (const edge of input.edges) {
    const inner = direction === 'out' ? edge.source : edge.target
    const far = direction === 'out' ? edge.target : edge.source
    if (!within(inner, packageId) || within(far, packageId)) continue
    const outer = drawnAs(far)
    const row = rows.get(outer) ?? {
      outer,
      count: 0,
      typeOnly: true,
      via: [],
      pairs: [],
    }
    row.count += edge.count
    row.typeOnly &&= edge.typeOnly
    if (!row.via.includes(inner)) row.via.push(inner)
    row.pairs.push({ inner, far })
    rows.set(outer, row)
  }

  const byName = (a: string, b: string) =>
    qualifiedOf(a) < qualifiedOf(b)
      ? -1
      : qualifiedOf(a) > qualifiedOf(b)
        ? 1
        : 0
  return [...rows.values()]
    .map((row) => ({ ...row, via: [...row.via].sort(byName) }))
    .sort((a, b) => byName(a.outer, b.outer))
}
