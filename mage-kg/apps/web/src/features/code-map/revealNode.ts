import { isCodeMapViewRead } from './persistence/useCodeMapViewPersistence'
import type { CodeMapInput, Level } from './projection/types'
import { useCodeMapStore } from './useCodeMapStore'

/**
 * Makes a node visible on the code map without selecting it: its ancestors open, test code is
 * shown if it is test code, and the canvas is asked to pan to it and give it focus once a current
 * map draws it. Made before (or with) the navigation that selects the node, never after leaving its
 * repository: the canvas drops a request for a repository it has left.
 *
 * `needsModules` says the Packages level cannot draw the node, so the caller switches to the
 * Modules level in the same navigation; the request then waits for a map at that level. A caller
 * that does not switch the level (a deep link honours the URL's) passes `switchLevel: false`: the
 * request names no level, so the first current map answers it, drawn or not, and nothing is left
 * waiting for a level the user may reach later.
 */
export function revealNode({
  repositoryId,
  input,
  id,
  level,
  switchLevel = true,
  restoring = false,
}: {
  repositoryId: string
  input: CodeMapInput
  id: string
  level: Level
  /** The caller switches to the Modules level in the same navigation when it is needed. */
  switchLevel?: boolean
  /** A deep link's ask on load: a map that comes back as it was left keeps its view. */
  restoring?: boolean
}): { needsModules: boolean } {
  // Before the repository's saved view has been read nothing may open its view: the read would
  // then skip the saved one, which the next save overwrites. The callers wait for it already
  // (`useCodeMapViewReady`); this is the last guard.
  if (!isCodeMapViewRead(repositoryId)) return { needsModules: false }
  const byId = new Map(input.nodes.map((node) => [node.id, node]))
  const node = byId.get(id)
  // a node this map does not have (a newer version's) asks for nothing
  if (node === undefined) return { needsModules: false }

  const ancestors: string[] = []
  let test = node.roles.includes('test')
  for (
    let parent = node.parent === null ? undefined : byId.get(node.parent);
    parent !== undefined;
    parent = parent.parent === null ? undefined : byId.get(parent.parent)
  ) {
    ancestors.push(parent.id)
    test ||= parent.roles.includes('test')
  }

  const store = useCodeMapStore.getState()
  store.expandAncestors(repositoryId, ancestors)
  if (test) store.setShowTests(repositoryId, true)
  const needsModules = level === 'package' && node.kind === 'module'
  store.requestReveal(repositoryId, id, {
    ...(needsModules && switchLevel ? { level: 'module' as const } : {}),
    restoring,
  })
  return { needsModules }
}
