import { createFileRoute, stripSearchParams } from '@tanstack/react-router'
import type { Level } from '@/features/code-map/projection/types'
import { WorkspaceView } from '@/features/workspace/WorkspaceView'
import { searchForRepository } from '@/shared/routing/searchForRepository'

/**
 * The workspace's shareable state: the selected node of the code map and the map's level. A
 * default (the `module` level, no selection) is never written to the URL. An old link's
 * `inspector` is not read, and so is dropped.
 */
type WorkspaceSearch = {
  node?: string
  level?: Level
}

export const Route = createFileRoute('/repos/$repoId')({
  validateSearch: (search: Record<string, unknown>): WorkspaceSearch => ({
    ...(typeof search.node === 'string' && search.node !== ''
      ? { node: search.node }
      : {}),
    level: search.level === 'package' ? 'package' : 'module',
  }),
  // `module` is the default level, so it never needs to appear in the URL.
  search: {
    middlewares: [
      stripSearchParams<WorkspaceSearch>({ level: 'module' }),
      // The retired `inspector` param of an old link or an earlier page is not carried over.
      stripSearchParams<Record<string, unknown>>(['inspector']),
    ],
  },
  component: Workspace,
})

function Workspace() {
  const { repoId } = Route.useParams()
  const { node, level } = Route.useSearch()
  const navigate = Route.useNavigate()

  // Every navigation within the repository merges into the search it has: nothing else is lost.
  const merge = (change: Partial<WorkspaceSearch>) =>
    navigate({
      search: (prev) => ({ ...searchForRepository(prev, true), ...change }),
      replace: true,
    })

  return (
    // Keyed so that moving to another repository starts its workspace afresh.
    <WorkspaceView
      key={repoId}
      repoId={repoId}
      selected={node ?? null}
      level={level ?? 'module'}
      onSelect={(id) => merge({ node: id ?? undefined })}
      onLevelChange={(next) => merge({ level: next })}
    />
  )
}
