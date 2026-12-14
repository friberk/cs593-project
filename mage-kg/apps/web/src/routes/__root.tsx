import type { QueryClient } from '@tanstack/react-query'
import { createRootRouteWithContext, Outlet } from '@tanstack/react-router'
import { NotFound } from '@/app/NotFound'
import { AppShell } from '@/app/shell/AppShell'

export const Route = createRootRouteWithContext<{ queryClient: QueryClient }>()(
  { component: Root, notFoundComponent: NotFound },
)

function Root() {
  return (
    <AppShell>
      <Outlet />
    </AppShell>
  )
}
