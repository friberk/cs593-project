/**
 * Search params that mean something only within one repository (the code map's selected node and
 * its level), so they are dropped when navigating to another.
 */
export const REPOSITORY_SCOPED: readonly string[] = ['node', 'level']

/**
 * The search for a navigation: within one repository `prev` is kept as it is; across repositories
 * the repository-scoped params are removed and every other param is kept.
 */
export function searchForRepository<T>(
  prev: T,
  sameRepository: boolean,
  scoped: readonly string[] = REPOSITORY_SCOPED,
): T {
  if (sameRepository) return (prev ?? {}) as T
  return Object.fromEntries(
    Object.entries((prev ?? {}) as Record<string, unknown>).filter(
      ([key]) => !scoped.includes(key),
    ),
  ) as T
}
