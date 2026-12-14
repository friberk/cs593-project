import { initialExpanded } from './project'
import type { CodeMapInput, FilterKey, Level, ProjectionOptions } from './types'

// How a repository's view becomes a projection, said once for everything that asks: the canvas's
// layout (`useCodeMapLayout`), the store's first view (`seed`) and the header's menu
// (`useViewHidden`), which must say what the canvas will draw.

/**
 * The first view opened on top of what the user had already opened. A choice made before the first
 * view is applied (a deep link's ancestors) is kept, never undone by it.
 */
export function seedExpanded(
  first: ReadonlySet<string>,
  opened: ReadonlySet<string>,
): Set<string> {
  return new Set([...first, ...opened])
}

/**
 * The packages and folders the repository's map draws open: what the user left open once the first
 * view has been applied, and until then what the first view will open (the canvas applies it in its
 * first render and draws nothing before, so this is its answer a moment ahead).
 */
export function expandedFor(
  view: { seeded: boolean; expanded: ReadonlySet<string> },
  input: CodeMapInput,
): ReadonlySet<string> {
  return view.seeded
    ? view.expanded
    : seedExpanded(initialExpanded(input), view.expanded)
}

/** What the projection takes of a view and a level, with the node limit when there is one. */
export function projectionOptions(
  view: {
    expanded: ReadonlySet<string>
    showTests: boolean
    hiddenKinds: ReadonlySet<FilterKey>
  },
  level: Level,
  maxNodes?: number,
): ProjectionOptions {
  return {
    expanded: view.expanded,
    showTests: view.showTests,
    level,
    hiddenKinds: view.hiddenKinds,
    ...(maxNodes === undefined ? {} : { maxNodes }),
  }
}
