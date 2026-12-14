import { act, render, screen, waitFor, within } from '@testing-library/react'
import { HttpResponse, http } from 'msw'
import { describe, expect, it, vi } from 'vitest'
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog'
import { getListRepositoriesMockHandler } from '@/shared/api/generated/endpoints/repositories/repositories.msw'
import { getListRunsMockHandler } from '@/shared/api/generated/endpoints/runs/runs.msw'
import { useEventStreamStore } from '@/shared/api/useEventStream'
import { folder, HOME, listing, serveBrowse } from '@/test/browse'
import { setMediaFeatures } from '@/test/matchMedia'
import { healthyBody } from '@/test/msw/handlers'
import { server } from '@/test/msw/server'
import { eventStream, frame } from '@/test/msw/sse'
import { renderApp } from '@/test/renderApp'
import {
  repositoryFixture,
  runFinishedEvent,
  runFixture,
  runQueuedEvent,
  serveRepositories,
  succeededRun,
} from '@/test/repositories'
import { settled } from '@/test/settled'
import { installTauri } from '@/test/tauri'

function sidebar() {
  return screen.getByRole('navigation', { name: 'Main' })
}

describe('AppShell', () => {
  describe('sidebar', () => {
    it('shows the wordmark, search and the empty repositories group', async () => {
      await renderApp()
      const nav = sidebar()
      expect(within(nav).getByRole('link', { name: 'MAGE' })).toHaveAttribute(
        'href',
        '/',
      )
      expect(
        within(nav).getByRole('button', { name: 'Search' }),
      ).toBeInTheDocument()
      expect(within(nav).getByText('Repositories')).toBeInTheDocument()
      expect(
        await within(nav).findByText('No repositories yet'),
      ).toBeInTheDocument()
    })

    it('opens the Add repository dialog from its action', async () => {
      serveBrowse({ '': listing(HOME, [folder(HOME, 'apps')]) })
      const { user } = await renderApp()
      const add = within(sidebar()).getByRole('button', {
        name: 'Add repository',
      })
      expect(add).toBeEnabled()
      expect(add).not.toHaveAttribute('aria-disabled')

      await user.click(add)
      expect(
        await screen.findByRole('dialog', { name: 'Add repository' }),
      ).toBeVisible()
    })

    it('offers no Choose folder… button in a browser', async () => {
      serveBrowse({ '': listing(HOME, [folder(HOME, 'apps')]) })
      const { user } = await renderApp()
      await user.click(
        within(sidebar()).getByRole('button', { name: 'Add repository' }),
      )
      const dialog = await screen.findByRole('dialog', {
        name: 'Add repository',
      })
      expect(
        within(dialog).queryByRole('button', { name: 'Choose folder…' }),
      ).toBeNull()
    })

    it('offers Choose folder… in the Add repository dialog on the desktop', async () => {
      serveBrowse({ '': listing(HOME, [folder(HOME, 'apps')]) })
      installTauri({ connection: 'missing', folderPicker: null })
      const { user } = await renderApp()
      await user.click(
        within(sidebar()).getByRole('button', { name: 'Add repository' }),
      )
      const dialog = await screen.findByRole('dialog', {
        name: 'Add repository',
      })
      expect(
        within(dialog).getByRole('button', { name: 'Choose folder…' }),
      ).toBeEnabled()
    })

    it('fills the Add repository dialog from the native picker', async () => {
      const picked = `${HOME}/apps`
      serveBrowse({
        '': listing(HOME, [folder(HOME, 'apps')]),
        [picked]: listing(picked, [], { is_git_repository: true }),
      })
      serveRepositories([])
      installTauri({
        connection: {
          state: 'running',
          url: 'http://127.0.0.1:4321',
          token: 'secret-token',
          reason: null,
        },
        folderPicker: picked,
      })
      const { user } = await renderApp()
      await user.click(
        within(sidebar()).getByRole('button', { name: 'Add repository' }),
      )
      const dialog = await screen.findByRole('dialog', {
        name: 'Add repository',
      })

      await user.click(
        within(dialog).getByRole('button', { name: 'Choose folder…' }),
      )

      expect(await within(dialog).findByText(picked)).toBeInTheDocument()
      expect(within(dialog).getByRole('button', { name: 'Add' })).toBeEnabled()
    })

    it('names its shortcut on the toggle', async () => {
      await renderApp()
      expect(
        screen.getByRole('button', { name: 'Toggle sidebar' }),
      ).toHaveAttribute('aria-keyshortcuts', 'Control+B')
    })

    it('holds Settings and the theme toggle in its footer', async () => {
      await renderApp()
      expect(
        within(sidebar()).getByRole('button', { name: 'Settings' }),
      ).toBeInTheDocument()
      expect(
        within(sidebar()).getByRole('button', {
          name: /^Switch to \w+ theme$/,
        }),
      ).toBeInTheDocument()
    })

    it('collapses to the icon rail from the trigger and remembers it', async () => {
      const { user } = await renderApp()
      const rail = document.querySelector('[data-slot="sidebar"]')
      expect(rail).toHaveAttribute('data-state', 'expanded')

      await user.click(screen.getByRole('button', { name: 'Toggle sidebar' }))

      expect(rail).toHaveAttribute('data-state', 'collapsed')
      expect(rail).toHaveAttribute('data-collapsible', 'icon')
      const stored = JSON.parse(localStorage.getItem('mage-layout') ?? 'null')
      expect(stored.state.sidebarOpen).toBe(false)
    })

    it('starts collapsed when the layout was saved collapsed', async () => {
      localStorage.setItem(
        'mage-layout',
        JSON.stringify({ state: { sidebarOpen: false }, version: 0 }),
      )
      await renderApp()
      expect(document.querySelector('[data-slot="sidebar"]')).toHaveAttribute(
        'data-state',
        'collapsed',
      )
    })

    it('renders as a sheet on narrow screens', async () => {
      setMediaFeatures({ width: 700 })
      const { user } = await renderApp()
      expect(
        screen.queryByRole('navigation', { name: 'Main' }),
      ).not.toBeInTheDocument()

      await user.click(
        await screen.findByRole('button', { name: 'Toggle sidebar' }),
      )

      const dialog = await screen.findByRole('dialog')
      expect(
        within(dialog).getByRole('link', { name: 'MAGE' }),
      ).toBeInTheDocument()
    })
  })

  describe('event stream', () => {
    it('opens one global event stream', async () => {
      const stream = eventStream([{ hold: true }])
      server.use(stream.handler)
      serveRepositories([repositoryFixture({ id: 'repo_1', name: 'one' })])
      const { router } = await renderApp()
      await vi.waitFor(() => expect(stream.requests).toHaveLength(1))

      await act(() =>
        router.navigate({
          to: '/repos/$repoId',
          params: { repoId: 'repo_1' },
          search: {},
        }),
      )

      // Pages come and go; the stream belongs to the shell.
      expect(stream.requests).toHaveLength(1)
    })
  })

  describe('run updates', () => {
    it('has no status bar', async () => {
      await renderApp()
      await screen.findByRole('navigation', { name: 'Main' })
      expect(
        screen.queryByRole('contentinfo', { name: 'Status bar' }),
      ).not.toBeInTheDocument()
      expect(screen.queryByText('All systems operational')).toBeNull()
    })

    it('mounts one Run updates region in the shell', async () => {
      await renderApp()
      expect(
        await screen.findAllByRole('status', { name: 'Run updates' }),
      ).toHaveLength(1)
    })

    it('announces a run that starts and finishes', async () => {
      const stream = eventStream([{ hold: true }])
      let repositories = [repositoryFixture({ last_run: succeededRun() })]
      server.use(
        getListRepositoriesMockHandler(() => repositories),
        getListRunsMockHandler([]),
        stream.handler,
      )
      const { queryClient } = await renderApp()
      await settled(queryClient)
      const updates = () => screen.getByRole('status', { name: 'Run updates' })
      const next = { run_id: 'run_next' }

      repositories = [
        repositoryFixture({ last_run: runFixture({ id: 'run_next' }) }),
      ]
      act(() => stream.push(frame(runQueuedEvent(1, next))))
      await vi.waitFor(() =>
        expect(updates()).toHaveTextContent('mage-toolkit: scan queued'),
      )

      repositories = [
        repositoryFixture({ last_run: succeededRun({ id: 'run_next' }) }),
      ]
      act(() => stream.push(frame(runFinishedEvent(2, 'succeeded', next))))
      await vi.waitFor(() =>
        expect(updates()).toHaveTextContent('mage-toolkit: scan succeeded'),
      )
    })
  })

  describe('desktop window chrome', () => {
    const DRAG = 'data-tauri-drag-region'

    function sidebarHeader() {
      return sidebar().querySelector('[data-slot="sidebar-header"]')
    }

    it('makes the sidebar header and shell header window drag regions on desktop', async () => {
      // A starting engine keeps the shell from calling the API.
      installTauri({
        connection: { state: 'starting', url: null, token: null, reason: null },
      })
      await renderApp()

      // Neither strip has an accessible role of its own to query.
      expect(sidebarHeader()).toHaveAttribute(DRAG, 'deep')
      expect(screen.getByRole('banner')).toHaveAttribute(DRAG, 'deep')
    })

    it('leaves the headers plain in a browser', async () => {
      await renderApp()

      expect(sidebarHeader()).not.toHaveAttribute(DRAG)
      expect(screen.getByRole('banner')).not.toHaveAttribute(DRAG)
    })
  })

  describe('alerts', () => {
    const STARTING = {
      state: 'starting',
      url: null,
      token: null,
      reason: null,
    } as const

    it('sit under the header strip, so the window controls keep the title bar', async () => {
      installTauri({ connection: STARTING })
      await renderApp()

      const alerts = await screen.findByRole('region', { name: 'Alerts' })
      const header = screen.getByRole('banner')
      expect(
        header.compareDocumentPosition(alerts) &
          Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy()
      expect(header.contains(alerts)).toBe(false)
    })

    it('keep Reconnecting… and the quick health check going when the page changes', async () => {
      let healthAsked = 0
      serveRepositories([])
      server.use(
        http.get('/api/health', () => {
          healthAsked += 1
          return HttpResponse.json(healthyBody)
        }),
      )
      const { router, queryClient } = await renderApp()
      await settled(queryClient)
      act(() => useEventStreamStore.setState({ status: 'reconnecting' }))
      expect(
        await screen.findByText('Reconnecting…', {}, { timeout: 3_000 }),
      ).toBeVisible()

      await act(() =>
        router.navigate({
          to: '/repos/$repoId',
          params: { repoId: 'repo_x' },
        }),
      )

      // not gone for the grace second, which the alert's own state would start again
      expect(screen.getByText('Reconnecting…')).toBeVisible()
      // the health check keeps its 2 s pace (a 10 s one would not ask within the wait)
      const before = healthAsked
      await waitFor(() => expect(healthAsked).toBeGreaterThan(before), {
        timeout: 4_000,
      })
    }, 15_000)

    it('show on a page that is not found, which has the strip too', async () => {
      installTauri({ connection: STARTING })
      await renderApp({ path: '/nowhere' })

      expect(
        await screen.findByRole('region', { name: 'Alerts' }),
      ).toBeVisible()
      expect(screen.getByRole('banner')).toBeVisible()
      expect(
        screen.getByRole('heading', { name: 'Page not found' }),
      ).toBeVisible()
    })
  })

  describe('command palette', () => {
    it('Mod+K does nothing while a generic dialog is open', async () => {
      const { user } = await renderApp()
      // Any modal counts, not only the shell's own sheets: this one the shell knows nothing about.
      render(
        <Dialog open>
          <DialogContent>
            <DialogTitle>Confirm</DialogTitle>
          </DialogContent>
        </Dialog>,
      )
      const dialog = await screen.findByRole('dialog', { name: 'Confirm' })

      await user.keyboard('{Control>}k{/Control}')

      expect(
        screen.queryByRole('dialog', { name: 'Command palette' }),
      ).not.toBeInTheDocument()
      expect(dialog).toBeVisible()
    })
  })
})
