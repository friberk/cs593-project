import { Link } from '@tanstack/react-router'
import type { ReactNode } from 'react'
import type { CodeMapInput, Level } from '@/features/code-map/projection/types'
import { revealNode } from '@/features/code-map/revealNode'
import { searchForRepository } from '@/shared/routing/searchForRepository'

/**
 * A row that selects a node: a link to `?node=<id>` in the same repository, so it can be opened,
 * copied and gone back to like any selection. Its search merges into the one it has. The node is
 * revealed on the map first (its ancestors open, the Modules level is asked for if the Packages
 * level cannot draw it), so the canvas pans to it once the selection has landed.
 */
export function SelectLink({
  repositoryId,
  input,
  level,
  id,
  label,
  className,
  children,
}: {
  repositoryId: string
  input: CodeMapInput
  level: Level
  id: string
  /** The row's accessible name. */
  label: string
  className?: string
  children: ReactNode
}) {
  const needsModules =
    level === 'package' &&
    input.nodes.some((node) => node.id === id && node.kind === 'module')
  return (
    <Link
      to="/repos/$repoId"
      params={{ repoId: repositoryId }}
      search={(prev) => ({
        ...searchForRepository(prev, true),
        node: id,
        ...(needsModules ? { level: 'module' as const } : {}),
      })}
      aria-label={label}
      className={className}
      onClick={(event) => {
        // a modified or middle click opens the link elsewhere: this page's map is left alone
        if (
          event.button !== 0 ||
          event.metaKey ||
          event.ctrlKey ||
          event.shiftKey ||
          event.altKey
        ) {
          return
        }
        revealNode({ repositoryId, input, id, level })
      }}
    >
      {children}
    </Link>
  )
}
