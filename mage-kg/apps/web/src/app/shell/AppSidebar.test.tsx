import { QueryClientProvider } from '@tanstack/react-query'
import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { SidebarProvider } from '@/components/ui/sidebar'
import { TooltipProvider } from '@/components/ui/tooltip'
import { ThemeProvider } from '@/shared/theme/ThemeProvider'
import { createTestQueryClient } from '@/test/queryClient'
import { AppSidebar } from './AppSidebar'

async function renderSidebar(onSearch = vi.fn(), defaultOpen = true) {
  const queryClient = createTestQueryClient()
  const rootRoute = createRootRoute({
    component: () => (
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <TooltipProvider>
            <SidebarProvider defaultOpen={defaultOpen}>
              <AppSidebar onSearch={onSearch} />
            </SidebarProvider>
          </TooltipProvider>
        </ThemeProvider>
      </QueryClientProvider>
    ),
  })
  const router = createRouter({
    routeTree: rootRoute,
    history: createMemoryHistory({ initialEntries: ['/'] }),
  })
  await router.load()
  render(<RouterProvider router={router} />)
  return { onSearch, user: userEvent.setup() }
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('AppSidebar', () => {
  it('calls onSearch when Search is clicked', async () => {
    const { onSearch, user } = await renderSidebar()
    await user.click(await screen.findByRole('button', { name: 'Search' }))
    expect(onSearch).toHaveBeenCalledTimes(1)
  })

  it('announces the Mod+K shortcut on Search', async () => {
    vi.spyOn(navigator, 'platform', 'get').mockReturnValue('MacIntel')
    await renderSidebar()
    const search = await screen.findByRole('button', { name: 'Search' })
    expect(search).toHaveAttribute('aria-keyshortcuts', 'Meta+K')
    expect(within(search).getByText('⌘')).toBeInTheDocument()
  })

  it('shows Ctrl for the Mod+K hint off macOS', async () => {
    vi.spyOn(navigator, 'platform', 'get').mockReturnValue('Linux x86_64')
    await renderSidebar()
    const search = await screen.findByRole('button', { name: 'Search' })
    expect(search).toHaveAttribute('aria-keyshortcuts', 'Control+K')
    expect(within(search).getByText('Ctrl')).toBeInTheDocument()
  })

  it('keeps the shortcut keys in the DOM, hidden from assistive tech, on the Search row', async () => {
    vi.spyOn(navigator, 'platform', 'get').mockReturnValue('MacIntel')
    await renderSidebar()
    const search = await screen.findByRole('button', { name: 'Search' })
    const keys = within(search).getByText('⌘').parentElement
    expect(keys).toHaveAttribute('aria-hidden', 'true')
    expect(keys).toHaveClass('opacity-0')
    expect(search).toHaveAttribute('aria-keyshortcuts', 'Meta+K')
  })

  describe('the footer', () => {
    async function footer() {
      await screen.findByRole('button', { name: 'Search' })
      const el = document.querySelector('[data-slot="sidebar-footer"]')
      expect(el).not.toBeNull()
      return el as HTMLElement
    }

    it('has Settings and the theme toggle, outside the scrolling list', async () => {
      await renderSidebar()
      const el = await footer()
      const names = within(el)
        .getAllByRole('button')
        .map((button) => button.getAttribute('aria-label'))
      expect(names).toEqual(['Settings', 'Switch to dark theme'])
      expect(el.closest('[data-slot="sidebar-content"]')).toBeNull()
      expect(
        document.querySelector('[data-slot="sidebar-content"]'),
      ).not.toContainElement(el)
    })

    it('says to assistive technology that Settings is coming soon, which its tooltip leaves unsaid', async () => {
      await renderSidebar()

      expect(
        within(await footer()).getByRole('button', { name: 'Settings' }),
      ).toHaveAccessibleDescription('Coming soon')
    })

    it("Settings' tooltip says Settings", async () => {
      const { user } = await renderSidebar()
      await user.hover(
        within(await footer()).getByRole('button', { name: 'Settings' }),
      )

      const tip = await screen.findByText('Settings', {
        selector: '[data-slot="tooltip-content"]',
      })
      expect(tip).toHaveTextContent(/^Settings$/)
    })

    it('Settings does nothing when pressed', async () => {
      const { onSearch, user } = await renderSidebar()
      await user.click(
        within(await footer()).getByRole('button', { name: 'Settings' }),
      )
      expect(onSearch).not.toHaveBeenCalled()
      expect(screen.queryByRole('dialog')).toBeNull()
      expect(screen.queryByRole('menu')).toBeNull()
    })

    it('puts the footer tooltips beside the icon rail, not above it', async () => {
      const { user } = await renderSidebar(vi.fn(), false)
      await user.hover(
        within(await footer()).getByRole('button', { name: 'Settings' }),
      )
      const tip = await screen.findByText('Settings', {
        selector: '[data-slot="tooltip-content"]',
      })
      expect(tip.closest('[data-side]')).toHaveAttribute('data-side', 'right')
    })
  })
})
