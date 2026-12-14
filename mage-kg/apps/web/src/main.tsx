import { RouterProvider } from '@tanstack/react-router'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { AppProviders } from '@/app/AppProviders'
import { createAppRouter } from '@/app/router'
import { createQueryClient } from '@/shared/api/queryClient'
import { quietReactFlowAttribution } from '@/shared/dev/quietReactFlowAttribution'
import { markDesktop } from '@/shared/platform/desktop'
import './index.css'

const root = document.getElementById('root')
if (!root) throw new Error('Root element #root not found')

markDesktop(document.documentElement)

// The canvas has no React Flow watermark; in development React Flow notes that once.
if (import.meta.env.DEV) quietReactFlowAttribution()

// The desktop smoke tests (`mise run e2e:desktop`) build with VITE_E2E=1 into dist-e2e (see
// tauri.e2e.conf.json), so the bundle never lands in dist, which the engine serves. Any other build
// drops this branch, so the test bridge never ships: `grep -r wdio apps/web/dist` is empty.
if (import.meta.env.VITE_E2E === '1') await import('@wdio/tauri-plugin')

const queryClient = createQueryClient()
const router = createAppRouter({ queryClient })

createRoot(root).render(
  <StrictMode>
    <AppProviders queryClient={queryClient}>
      <RouterProvider router={router} />
    </AppProviders>
  </StrictMode>,
)
