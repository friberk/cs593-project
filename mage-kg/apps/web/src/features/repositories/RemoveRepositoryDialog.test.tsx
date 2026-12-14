import { act, screen, waitFor, within } from '@testing-library/react'
import { HttpResponse, http } from 'msw'
import { describe, expect, it } from 'vitest'
import type { RunEventOut } from '@/shared/api/generated/model'
import { server } from '@/test/msw/server'
import { eventStream, frame } from '@/test/msw/sse'
import { renderApp } from '@/test/renderApp'
import {
  problemFixture,
  repositoryFixture,
  runFixture,
  serveRepositories,
} from '@/test/repositories'

const FIRST = repositoryFixture({
  id: 'repo_1',
  name: 'alpha',
  path: '/Users/ana/code/alpha',
})
const SECOND = repositoryFixture({
  id: 'repo_2',
  name: 'beta',
  path: '/Users/ana/code/beta',
})
const THIRD = repositoryFixture({
  id: 'repo_3',
  name: 'gamma',
  path: '/Users/ana/code/gamma',
})

function sidebar() {
  return screen.getByRole('navigation', { name: 'Main' })
}

// Opens a row's menu and chooses Remove repository.
async function askToRemove(
  user: Awaited<ReturnType<typeof renderApp>>['user'],
  name: string,
) {
  const trigger = await within(sidebar()).findByRole('button', {
    name: `More for ${name}`,
  })
  // From the keyboard: in a workspace, the resizable panes' pointer handling (which jsdom, with no
  // layout, believes covers every point) swallows the pointer press that would open the menu.
  act(() => trigger.focus())
  await user.keyboard('{Enter}')
  await user.click(
    await screen.findByRole('menuitem', { name: 'Remove repository' }),
  )
  return {
    trigger,
    dialog: await screen.findByRole('alertdialog', {
      name: `Remove ${name}?`,
    }),
  }
}

function problemResponse(status: number, slug: string, title: string) {
  return HttpResponse.json(
    problemFixture(slug, { status, title, detail: `${title}.` }),
    { status, headers: { 'Content-Type': 'application/problem+json' } },
  )
}

describe('RemoveRepositoryDialog', () => {
  it('says the folder on disk is not touched', async () => {
    serveRepositories([FIRST])
    const { user } = await renderApp()

    const { dialog } = await askToRemove(user, 'alpha')

    expect(
      within(dialog).getByText(
        'MAGE forgets this repository and its run history. The folder on disk is not touched.',
      ),
    ).toBeVisible()
    expect(dialog).not.toHaveTextContent(/snapshot/i)
  })

  it('asks for confirmation before removing', async () => {
    serveRepositories([FIRST])
    const deleted: string[] = []
    server.use(
      http.delete('*/api/repositories/:id', ({ params }) => {
        deleted.push(String(params.id))
        return new HttpResponse(null, { status: 204 })
      }),
    )
    const { user } = await renderApp()

    const { dialog } = await askToRemove(user, 'alpha')

    // Safe by default: focus starts on Cancel, not on the destructive button.
    await waitFor(() =>
      expect(
        within(dialog).getByRole('button', { name: 'Cancel' }),
      ).toHaveFocus(),
    )
    expect(deleted).toEqual([])
  })

  it('says the active run is cancelled when one is running', async () => {
    serveRepositories([
      repositoryFixture({
        id: 'repo_1',
        name: 'alpha',
        last_run: runFixture({ status: 'running' }),
      }),
    ])
    const { user } = await renderApp()

    const { dialog } = await askToRemove(user, 'alpha')

    expect(dialog).toHaveTextContent('Its active run is cancelled.')
  })

  it('says the active run is cancelled when a derive run is running', async () => {
    serveRepositories([
      repositoryFixture({
        id: 'repo_1',
        name: 'alpha',
        last_run: runFixture({ kind: 'derive', status: 'running' }),
      }),
    ])
    const { user } = await renderApp()

    const { dialog } = await askToRemove(user, 'alpha')

    expect(dialog).toHaveTextContent('Its active run is cancelled.')
  })

  it('says the run is cancelled when a run starts while the dialog is open', async () => {
    const repositories = serveRepositories([FIRST])
    const stream = eventStream([{ hold: true }])
    server.use(stream.handler)
    const { user } = await renderApp()
    const { dialog } = await askToRemove(user, 'alpha')
    expect(dialog).not.toHaveTextContent('Its active run is cancelled.')

    // A run starts after the dialog opened: what it says follows the list, not the click.
    const queued = runFixture({
      id: 'run_new',
      repository_id: FIRST.id,
      status: 'queued',
    })
    repositories[0] = { ...FIRST, last_run: queued }
    act(() =>
      stream.push(
        frame({
          id: 9,
          type: 'run.queued',
          run_id: queued.id,
          repository_id: FIRST.id,
          at: '2026-10-28T09:40:00Z',
          payload: { kind: 'scan' },
        } as RunEventOut),
      ),
    )

    await waitFor(() =>
      expect(dialog).toHaveTextContent('Its active run is cancelled.'),
    )
  })

  it('removes the repository and leaves its workspace', async () => {
    serveRepositories([FIRST, SECOND])
    const { user, router } = await renderApp({ path: '/repos/repo_1' })
    expect(
      await screen.findByRole('heading', { level: 1, name: 'alpha' }),
    ).toBeInTheDocument()

    const { dialog } = await askToRemove(user, 'alpha')
    await user.click(within(dialog).getByRole('button', { name: 'Remove' }))

    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
    expect(router.state.location.pathname).toBe('/')
    await waitFor(() =>
      expect(
        within(sidebar()).queryByRole('link', { name: /alpha/ }),
      ).toBeNull(),
    )
    expect(within(sidebar()).getByRole('link', { name: /beta/ })).toBeVisible()
  })

  it('stays on the page when another repository is removed', async () => {
    serveRepositories([FIRST, SECOND])
    const { user, router } = await renderApp({ path: '/repos/repo_1' })
    await screen.findByRole('heading', { level: 1, name: 'alpha' })

    const { dialog } = await askToRemove(user, 'beta')
    await user.click(within(dialog).getByRole('button', { name: 'Remove' }))

    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
    expect(router.state.location.pathname).toBe('/repos/repo_1')
  })

  it('moves focus to the next row after removing one', async () => {
    serveRepositories([FIRST, SECOND, THIRD])
    const { user } = await renderApp()

    const { dialog } = await askToRemove(user, 'beta')
    await user.click(within(dialog).getByRole('button', { name: 'Remove' }))

    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
    await waitFor(() =>
      expect(
        within(sidebar()).getByRole('link', { name: /gamma/ }),
      ).toHaveFocus(),
    )
  })

  it('moves focus to the previous row after removing the last one', async () => {
    serveRepositories([FIRST, SECOND])
    const { user } = await renderApp()

    const { dialog } = await askToRemove(user, 'beta')
    await user.click(within(dialog).getByRole('button', { name: 'Remove' }))

    await waitFor(() =>
      expect(
        within(sidebar()).getByRole('link', { name: /alpha/ }),
      ).toHaveFocus(),
    )
  })

  it('moves focus to the add action after removing the only repository', async () => {
    serveRepositories([FIRST])
    const { user } = await renderApp()

    const { dialog } = await askToRemove(user, 'alpha')
    await user.click(within(dialog).getByRole('button', { name: 'Remove' }))

    await waitFor(() =>
      expect(
        within(sidebar()).getByRole('button', { name: 'Add repository' }),
      ).toHaveFocus(),
    )
  })

  it('cancelling keeps the repository', async () => {
    const repositories = serveRepositories([FIRST])
    const { user } = await renderApp()

    const { dialog, trigger } = await askToRemove(user, 'alpha')
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))

    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
    expect(repositories).toHaveLength(1)
    expect(within(sidebar()).getByRole('link', { name: /alpha/ })).toBeVisible()
    await waitFor(() => expect(trigger).toHaveFocus())
  })

  it('shows Removing… and does not close on Escape while it works', async () => {
    serveRepositories([FIRST])
    server.use(
      http.delete('*/api/repositories/:id', () => new Promise<never>(() => {})),
    )
    const { user } = await renderApp()
    const { dialog } = await askToRemove(user, 'alpha')

    await user.click(within(dialog).getByRole('button', { name: 'Remove' }))

    const busy = await within(dialog).findByRole('button', {
      name: 'Removing…',
    })
    // Not disabled to the browser, so focus stays on the button instead of falling to the page.
    expect(busy).toHaveAttribute('aria-disabled', 'true')
    expect(busy).toHaveFocus()
    expect(
      within(dialog).getByRole('button', { name: 'Cancel' }),
    ).toBeDisabled()
    await user.keyboard('{Escape}')
    expect(
      screen.getByRole('alertdialog', { name: 'Remove alpha?' }),
    ).toBeVisible()
  })

  it('shows the problem inline and keeps the dialog open when removal fails', async () => {
    serveRepositories([FIRST])
    server.use(
      http.delete('*/api/repositories/:id', () =>
        problemResponse(422, 'validation-error', 'Invalid request'),
      ),
    )
    const { user } = await renderApp()
    const { dialog } = await askToRemove(user, 'alpha')

    await user.click(within(dialog).getByRole('button', { name: 'Remove' }))

    const alert = await within(dialog).findByRole('alert')
    expect(within(alert).getByText('Invalid request')).toBeVisible()
    expect(within(dialog).getByRole('button', { name: 'Remove' })).toBeEnabled()
  })

  it('shows no problem from an earlier opening when it is opened again', async () => {
    serveRepositories([FIRST, SECOND])
    server.use(
      http.delete('*/api/repositories/:id', () =>
        problemResponse(422, 'validation-error', 'Invalid request'),
      ),
    )
    const { user } = await renderApp()
    const first = await askToRemove(user, 'alpha')
    await user.click(
      within(first.dialog).getByRole('button', { name: 'Remove' }),
    )
    await within(first.dialog).findByRole('alert')
    await user.click(
      within(first.dialog).getByRole('button', { name: 'Cancel' }),
    )
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())

    // Another repository, and then the same one again: neither inherits the failure.
    const other = await askToRemove(user, 'beta')
    expect(within(other.dialog).queryByRole('alert')).toBeNull()
    await user.click(
      within(other.dialog).getByRole('button', { name: 'Cancel' }),
    )
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
    const again = await askToRemove(user, 'alpha')
    expect(within(again.dialog).queryByRole('alert')).toBeNull()
  })

  it('counts a repository that is already gone as removed', async () => {
    serveRepositories([FIRST])
    server.use(
      http.delete('*/api/repositories/:id', () =>
        problemResponse(404, 'repository-not-found', 'Repository not found'),
      ),
    )
    const { user } = await renderApp()
    const { dialog } = await askToRemove(user, 'alpha')

    await user.click(within(dialog).getByRole('button', { name: 'Remove' }))

    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
  })
})
