import { render } from '@testing-library/react'
import type { ReactElement, ReactNode } from 'react'
import { LayoutProvider } from '@/features/code-map/LayoutProvider'
import { createSyncLayout } from '@/features/code-map/layout/syncLayout'
import type { LayoutEngine } from '@/features/code-map/layout/types'
import { type Theme, ThemeProvider } from '@/shared/theme/ThemeProvider'

/** Renders a piece of the code map the way the app mounts it: under the theme, with a layout
 * engine. jsdom has no workers, so the engine is the synchronous one unless a test hands its own. */
export function renderCodeMap(
  ui: ReactElement,
  {
    engine = createSyncLayout(),
    theme = 'light',
  }: { engine?: LayoutEngine; theme?: Theme } = {},
) {
  function Providers({ children }: { children: ReactNode }) {
    return (
      <ThemeProvider defaultTheme={theme}>
        <LayoutProvider engine={engine}>{children}</LayoutProvider>
      </ThemeProvider>
    )
  }
  return render(ui, { wrapper: Providers })
}
