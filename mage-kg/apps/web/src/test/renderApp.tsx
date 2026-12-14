import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { AppProviders } from '@/app/AppProviders'
import { createAppRouter } from '@/app/router'
import { LayoutProvider } from '@/features/code-map/LayoutProvider'
import { createSyncLayout } from '@/features/code-map/layout/syncLayout'
import type { LayoutEngine } from '@/features/code-map/layout/types'
import { layoutDefaults, useLayoutStore } from '@/shared/layout/layoutStore'
import { createTestQueryClient } from '@/test/queryClient'

const LAYOUT_KEY = 'mage-layout'

// Resetting the store writes the defaults through to storage, so put the saved value back before
// rehydrating from it.
async function loadLayoutStore() {
  const saved = localStorage.getItem(LAYOUT_KEY)
  useLayoutStore.setState(layoutDefaults())
  if (saved === null) localStorage.removeItem(LAYOUT_KEY)
  else localStorage.setItem(LAYOUT_KEY, saved)
  await useLayoutStore.persist.rehydrate()
}

// Renders the app as a fresh page load: the layout store starts from the defaults for the current
// media features and rehydrates whatever the test left in localStorage.
export async function renderApp({
  path = '/',
  engine = createSyncLayout(),
}: {
  path?: string
  engine?: LayoutEngine
} = {}) {
  await loadLayoutStore()

  const queryClient = createTestQueryClient()
  const router = createAppRouter({
    queryClient,
    history: createMemoryHistory({ initialEntries: [path] }),
  })
  await router.load()
  // jsdom has no workers, so the code map lays out with the synchronous engine unless a test hands
  // its own
  render(
    <LayoutProvider engine={engine}>
      <AppProviders queryClient={queryClient}>
        <RouterProvider router={router} />
      </AppProviders>
    </LayoutProvider>,
  )
  return { router, queryClient, user: userEvent.setup() }
}

/** The workspace route's validated search, which keeps defaults the URL leaves out. */
export function workspaceSearch(router: ReturnType<typeof createAppRouter>) {
  return router.state.matches.find(
    (match) => match.routeId === '/repos/$repoId',
  )?.search
}
