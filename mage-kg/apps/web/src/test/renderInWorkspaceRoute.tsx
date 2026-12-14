import { QueryClientProvider } from '@tanstack/react-query'
import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { render } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { ReactFlowProvider } from '@xyflow/react'
import type { ReactNode } from 'react'
import { createTestQueryClient } from './queryClient'

/**
 * Renders a piece of the details card at the workspace route's place (`/repos/$repoId`, with the
 * route's `node` search), so its links to `?node=` work and a test can read where they went. The
 * piece is given the URL's current `node`, as the workspace gives it. It has a query client (MSW
 * answers its requests) and a React Flow store, which the card's panel reads; nothing else of the
 * app is mounted.
 */
export async function renderInWorkspaceRoute(
  ui: (node: string | null) => ReactNode,
  { node = null }: { node?: string | null } = {},
) {
  const root = createRootRoute()
  const workspace = createRoute({
    getParentRoute: () => root,
    path: '/repos/$repoId',
    validateSearch: (search: Record<string, unknown>) => ({
      ...(typeof search.node === 'string' ? { node: search.node } : {}),
    }),
    component: function Workspace() {
      return ui(workspace.useSearch().node ?? null)
    },
  })
  const router = createRouter({
    routeTree: root.addChildren([workspace]),
    history: createMemoryHistory({
      initialEntries: [
        `/repos/shop${node === null ? '' : `?node=${encodeURIComponent(node)}`}`,
      ],
    }),
  })
  await router.load()
  const queryClient = createTestQueryClient()
  render(
    <QueryClientProvider client={queryClient}>
      <ReactFlowProvider>
        <RouterProvider router={router} />
      </ReactFlowProvider>
    </QueryClientProvider>,
  )
  return {
    router,
    queryClient,
    user: userEvent.setup(),
    /** The URL's `node` now. */
    selected: () =>
      (router.state.location.search as { node?: string }).node ?? null,
  }
}
