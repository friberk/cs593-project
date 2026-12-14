import { act, screen, waitFor, within } from '@testing-library/react'
import { HttpResponse, http } from 'msw'
import { describe, expect, it } from 'vitest'
import type { RunEventOut } from '@/shared/api/generated/model'
import { folder, HOME, listing, serveBrowse } from '@/test/browse'
import { server } from '@/test/msw/server'
import { eventStream, frame } from '@/test/msw/sse'
import { VISUALLY_HIDDEN } from '@/test/queries'
import { renderApp } from '@/test/renderApp'
import {
  observationFixture,
  repositoryFixture,
  runFixture,
  serveRepositories,
  stepFixture,
  succeededRun,
  treeFixture,
  unscannedRepositoryFixture,
} from '@/test/repositories'

function sidebar() {
  return screen.getByRole('navigation', { name: 'Main' })
}

function row(name: RegExp | string) {
  return within(sidebar()).findByRole('link', { name })
}

// The row's value sits next to its link, in the same list item.
function itemOf(link: HTMLElement) {
  return within(link.closest('li') as HTMLElement)
}

const TOOLKIT = repositoryFixture()
const MONOREPO = unscannedRepositoryFixture({
  id: 'repo_01jbz4w7d8k2q9m5x3t6v1n0rb',
  name: 'mage-monorepo',
  path: '/Users/ana/code/mage-monorepo',
  last_run: runFixture({
    id: 'run_01jbz4w7d8k2q9m5x3t6v1n0rb',
    repository_id: 'repo_01jbz4w7d8k2q9m5x3t6v1n0rb',
    status: 'running',
    steps: [
      stepFixture('list', { status: 'succeeded' }),
      stepFixture('hash', { status: 'running', done: 412, total: 5310 }),
    ],
  }),
})

/** A repository whose observation says what the folder looked like when it was last read. */
function observed(
  overrides: Parameters<typeof observationFixture>[0],
  name = 'mage-toolkit',
) {
  return repositoryFixture({
    name,
    last_run: null,
    observation: observationFixture(overrides),
  })
}

describe('RepositoryList', () => {
  it('shows No repositories yet when empty', async () => {
    serveRepositories([])
    await renderApp()

    expect(await screen.findByText('No repositories yet')).toBeVisible()
    expect(
      within(sidebar()).queryByRole('link', { name: /Ready|Scanning/ }),
    ).toBeNull()
  })

  it('counts the repositories next to the group label', async () => {
    serveRepositories([TOOLKIT, MONOREPO])
    await renderApp()

    await row(/mage-toolkit/)
    const label = within(sidebar()).getByText('Repositories')
    expect(label).toHaveTextContent('Repositories2')
    // a number in the chrome is Geist with tabular figures, not code
    expect(within(label).getByText('2')).toHaveClass(
      'font-sans',
      'tabular-nums',
    )
    expect(within(label).getByText('2')).not.toHaveClass('font-mono')
  })

  it('shows scanning with n of m', async () => {
    serveRepositories([MONOREPO])
    await renderApp()

    const link = await row('mage-monorepo, Scanning, 412 of 5,310 files')
    expect(itemOf(link).getByText('412/5,310')).toBeInTheDocument()
  })

  it('sets the status at the row’s edge in Geist with tabular figures, not in mono', async () => {
    serveRepositories([MONOREPO])
    await renderApp()

    const link = await row('mage-monorepo, Scanning, 412 of 5,310 files')

    const badge = itemOf(link).getByText('412/5,310')
    expect(badge).toHaveClass('font-sans', 'tabular-nums')
    expect(badge).not.toHaveClass('font-mono')
  })

  it('shows queued with its word', async () => {
    serveRepositories([
      unscannedRepositoryFixture({
        last_run: runFixture({ status: 'queued' }),
      }),
    ])
    await renderApp()

    const link = await row('mage-toolkit, Queued')
    expect(itemOf(link).getByText('Queued')).toBeInTheDocument()
  })

  it('a ready repository shows its name only', async () => {
    serveRepositories([TOOLKIT])
    await renderApp()

    // the exact name: no status word follows it, for assistive technology either
    const link = await row('mage-toolkit')
    const item = itemOf(link)
    expect(item.queryByText('Ready')).toBeNull()
    expect(link).toHaveTextContent(/^mage-toolkit$/)
    // no badge at the right edge either
    expect(
      link.closest('li')?.querySelector('[data-sidebar="menu-badge"]'),
    ).toBeNull()
    expect(link.querySelector('.lucide-folder-git-2')).toBeNull()
    expect(link.querySelector('.lucide-folder')).not.toBeNull()
  })

  it('a scanning, failed or missing repository still says so', async () => {
    serveRepositories([
      MONOREPO,
      unscannedRepositoryFixture({
        id: 'repo_01jbz4w7d8k2q9m5x3t6v1n0rc',
        name: 'failing',
        last_run: runFixture({
          id: 'run_01jbz4w7d8k2q9m5x3t6v1n0rc',
          status: 'failed',
          error: { type: 'internal-error', detail: 'It broke.' },
        }),
      }),
      observed(
        { error: { type: 'folder-missing', detail: 'It is gone.' } },
        'gone',
      ),
    ])
    await renderApp()

    expect(
      await row('mage-monorepo, Scanning, 412 of 5,310 files'),
    ).toBeInTheDocument()
    expect(await row(/^failing, /)).toBeInTheDocument()
    expect(
      await row('gone, Folder missing, showing the last good version'),
    ).toBeInTheDocument()
  })

  it('a row shows no version badge', async () => {
    serveRepositories([TOOLKIT])
    await renderApp()

    const link = await row('mage-toolkit')
    const item = itemOf(link)
    expect(item.queryByText(/a1b2c3d|3f9a2c1|main|\*/)).toBeNull()
  })

  it('shows a folder that is not scanned yet', async () => {
    serveRepositories([unscannedRepositoryFixture()])
    await renderApp()

    const link = await row('mage-toolkit, Not scanned yet')
    expect(itemOf(link).getByText('Not scanned')).toBeInTheDocument()
  })

  it('shows a missing folder with the last good version', async () => {
    serveRepositories([
      observed({ error: { type: 'folder-missing', detail: 'It is gone.' } }),
    ])
    await renderApp()

    const link = await row(
      'mage-toolkit, Folder missing, showing the last good version',
    )
    expect(itemOf(link).getByText('Missing')).toBeInTheDocument()
  })

  it('shows an unreadable folder', async () => {
    serveRepositories([
      observed({
        error: { type: 'folder-unreadable', detail: 'MAGE cannot read it.' },
      }),
    ])
    await renderApp()

    const link = await row(
      'mage-toolkit, Folder unreadable, showing the last good version',
    )
    expect(itemOf(link).getByText('Unreadable')).toBeInTheDocument()
  })

  it('shows cancelled and interrupted from the last run', async () => {
    const withStatus = (
      id: string,
      name: string,
      status: 'cancelled' | 'interrupted',
    ) =>
      unscannedRepositoryFixture({
        id,
        name,
        last_run: runFixture({ repository_id: id, status }),
      })
    serveRepositories([
      withStatus('repo_b', 'stopped', 'cancelled'),
      withStatus('repo_c', 'cut-off', 'interrupted'),
    ])
    await renderApp()

    expect(
      itemOf(await row('stopped, Cancelled')).getByText('Cancelled'),
    ).toBeInTheDocument()
    expect(
      itemOf(await row('cut-off, Interrupted')).getByText('Interrupted'),
    ).toBeInTheDocument()
  })

  describe('a cancelled or interrupted run on a scanned repository', () => {
    const scanned = (status: 'cancelled' | 'interrupted') =>
      repositoryFixture({
        name: 'stopped',
        last_run: runFixture({ status }),
      })

    it.each([
      ['cancelled', 'Cancelled'],
      ['interrupted', 'Interrupted'],
    ] as const)('shows the word and no version: %s', async (status, word) => {
      serveRepositories([scanned(status)])
      await renderApp()

      const link = await row(`stopped, ${word}`)
      const item = itemOf(link)
      expect(item.getByText(word)).toBeInTheDocument()
      expect(item.queryByText(/a1b2c3d/)).toBeNull()
    })

    it('keeps the shape of the state: the slashed circle for cancelled, the bolt-off for interrupted', async () => {
      serveRepositories([
        repositoryFixture({
          id: 'repo_b',
          name: 'stopped',
          last_run: runFixture({
            repository_id: 'repo_b',
            status: 'cancelled',
          }),
        }),
        repositoryFixture({
          id: 'repo_c',
          name: 'cut-off',
          last_run: runFixture({
            repository_id: 'repo_c',
            status: 'interrupted',
          }),
        }),
      ])
      await renderApp()

      const stopped = await row(/^stopped, Cancelled/)
      const cutOff = await row(/^cut-off, Interrupted/)
      expect(stopped.querySelector('.lucide-circle-slash')).not.toBeNull()
      expect(cutOff.querySelector('.lucide-zap-off')).not.toBeNull()
    })
  })

  it('links each repository to its workspace', async () => {
    serveRepositories([TOOLKIT, MONOREPO])
    await renderApp()

    expect(await row(/mage-toolkit/)).toHaveAttribute(
      'href',
      `/repos/${TOOLKIT.id}`,
    )
    expect(await row(/mage-monorepo/)).toHaveAttribute(
      'href',
      `/repos/${MONOREPO.id}`,
    )
  })

  it('marks the repository whose workspace is open', async () => {
    serveRepositories([TOOLKIT, MONOREPO])
    await renderApp({ path: `/repos/${MONOREPO.id}` })

    expect(await row(/mage-monorepo/)).toHaveAttribute('aria-current', 'page')
    expect(await row(/mage-toolkit/)).not.toHaveAttribute('aria-current')
  })

  it('lists repositories by name, ignoring letter case', async () => {
    const named = (id: string, name: string) => repositoryFixture({ id, name })
    serveRepositories([
      named('repo_1', 'zeta'),
      named('repo_2', 'Alpha'),
      named('repo_3', 'beta'),
    ])
    await renderApp()

    await row(/zeta/)
    const names = within(sidebar())
      .getAllByRole('link')
      .filter((link) => link.getAttribute('href')?.startsWith('/repos/'))
      .map((link) => link.textContent?.split(',')[0])
    expect(names).toEqual(['Alpha', 'beta', 'zeta'])
  })

  it('shows placeholders while loading', async () => {
    server.use(
      http.get('*/api/repositories', () => new Promise<never>(() => {})),
    )
    await renderApp()

    const menu = within(sidebar()).getAllByRole('list')
    expect(menu.some((list) => list.getAttribute('aria-busy') === 'true')).toBe(
      true,
    )
    expect(within(sidebar()).queryByText('No repositories yet')).toBeNull()
  })

  it('marks the Repositories group busy until the list has loaded', async () => {
    let release: () => void = () => {}
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    server.use(
      http.get('*/api/repositories', async () => {
        await gate
        return HttpResponse.json([TOOLKIT])
      }),
    )
    await renderApp()

    const group = within(sidebar()).getByRole('group', { name: 'Repositories' })
    expect(group).toHaveAttribute('aria-busy', 'true')

    release()
    await row(/mage-toolkit/)
    expect(group).toHaveAttribute('aria-busy', 'false')
  })

  it('says it could not load repositories, and tries again', async () => {
    server.use(http.get('*/api/repositories', () => HttpResponse.error()))
    const { user } = await renderApp()

    expect(
      await within(sidebar()).findByText('Could not load repositories'),
    ).toBeVisible()

    serveRepositories([TOOLKIT])
    await user.click(
      within(sidebar()).getByRole('button', { name: 'Try again' }),
    )
    await row(/mage-toolkit/)
    expect(
      within(sidebar()).queryByText('Could not load repositories'),
    ).toBeNull()
  })

  it('updates when a run event arrives', async () => {
    serveRepositories([MONOREPO])
    const stream = eventStream([{ hold: true }])
    server.use(stream.handler)
    await renderApp()
    await row('mage-monorepo, Scanning, 412 of 5,310 files')

    const progress: RunEventOut = {
      id: 7,
      type: 'step.progress',
      run_id: MONOREPO.last_run?.id ?? '',
      repository_id: MONOREPO.id,
      at: '2026-10-28T09:31:00Z',
      payload: { step: 'hash', done: 4000, total: 5310 },
    }
    act(() => stream.push(frame(progress)))

    expect(
      await row('mage-monorepo, Scanning, 4,000 of 5,310 files'),
    ).toBeInTheDocument()
  })

  it('moves a row from scanning to ready when the run finishes', async () => {
    const repositories = serveRepositories([MONOREPO])
    const stream = eventStream([{ hold: true }])
    server.use(stream.handler)
    await renderApp()
    await row('mage-monorepo, Scanning, 412 of 5,310 files')

    repositories[0] = {
      ...MONOREPO,
      tree: treeFixture(),
      observation: observationFixture(),
      last_run: succeededRun({ repository_id: MONOREPO.id }),
    }
    const finished: RunEventOut = {
      id: 8,
      type: 'run.finished',
      run_id: MONOREPO.last_run?.id ?? '',
      repository_id: MONOREPO.id,
      at: '2026-10-28T09:32:00Z',
      payload: {
        status: 'succeeded',
        tree_id: treeFixture().id,
        error: null,
      },
    }
    act(() => stream.push(frame(finished)))

    // the row's word went with the scan: a ready repository is its name only
    expect(await row('mage-monorepo')).toBeInTheDocument()
  })

  describe('the row menu', () => {
    async function openMenu(name: string) {
      const page = await renderApp()
      await row(new RegExp(name))
      await page.user.click(
        within(sidebar()).getByRole('button', { name: `More for ${name}` }),
      )
      return page
    }

    it('offers Stop scan in the row menu while a run is active, and Rescan otherwise', async () => {
      serveRepositories([TOOLKIT, MONOREPO])

      const first = await openMenu('mage-monorepo')
      expect(
        await screen.findByRole('menuitem', { name: 'Stop scan' }),
      ).toBeVisible()
      expect(screen.queryByRole('menuitem', { name: 'Rescan' })).toBeNull()
      expect(
        screen.getByRole('menuitem', { name: 'Remove repository' }),
      ).toBeVisible()
      await first.user.keyboard('{Escape}')

      await first.user.click(
        within(sidebar()).getByRole('button', {
          name: 'More for mage-toolkit',
        }),
      )
      expect(
        await screen.findByRole('menuitem', { name: 'Rescan' }),
      ).toBeVisible()
      expect(screen.queryByRole('menuitem', { name: 'Stop scan' })).toBeNull()
    })

    it('offers neither Stop scan nor a Rescan to choose while models are being derived', async () => {
      serveRepositories([
        repositoryFixture({
          last_run: runFixture({ kind: 'derive', status: 'running' }),
        }),
      ])

      await openMenu('mage-toolkit')

      expect(screen.queryByRole('menuitem', { name: 'Stop scan' })).toBeNull()
      expect(
        await screen.findByRole('menuitem', { name: 'Rescan' }),
      ).toHaveAttribute('aria-disabled', 'true')
    })

    it('rescans the repository from its row menu', async () => {
      serveRepositories([TOOLKIT])
      const scanned: string[] = []
      server.use(
        http.post('*/api/repositories/:repositoryId/scan', ({ params }) => {
          scanned.push(String(params.repositoryId))
          return HttpResponse.json(runFixture(), { status: 202 })
        }),
      )
      const { user } = await openMenu('mage-toolkit')

      await user.click(await screen.findByRole('menuitem', { name: 'Rescan' }))

      await waitFor(() => expect(scanned).toEqual([TOOLKIT.id]))
    })

    it('stops the active run from its row menu', async () => {
      serveRepositories([MONOREPO])
      const stopped: string[] = []
      server.use(
        http.post('*/api/runs/:runId/cancel', ({ params }) => {
          stopped.push(String(params.runId))
          return HttpResponse.json(runFixture({ status: 'cancelled' }))
        }),
      )
      const { user } = await openMenu('mage-monorepo')

      await user.click(
        await screen.findByRole('menuitem', { name: 'Stop scan' }),
      )

      await waitFor(() => expect(stopped).toEqual([MONOREPO.last_run?.id]))
    })

    it('says in the shell’s alerts when a rescan from the menu is not answered', async () => {
      serveRepositories([TOOLKIT])
      server.use(
        http.post('*/api/repositories/:repositoryId/scan', () =>
          HttpResponse.error(),
        ),
      )
      const { user } = await openMenu('mage-toolkit')

      await user.click(await screen.findByRole('menuitem', { name: 'Rescan' }))

      const alerts = await screen.findByRole('region', { name: 'Alerts' })
      expect(
        within(alerts).getByText('Could not rescan mage-toolkit'),
      ).toBeVisible()
      expect(
        within(alerts).getByText(
          'The engine did not answer. Try again in a moment.',
        ),
      ).toBeVisible()
    })
  })

  describe('the tooltip', () => {
    async function focusRow() {
      await renderApp()
      const link = await row(/mage-toolkit/)
      act(() => link.focus())
    }

    function shown(text: string) {
      return screen.findByText(text, { ignore: VISUALLY_HIDDEN })
    }

    it('gives the name and the path on focus, and no status for a ready repository', async () => {
      serveRepositories([TOOLKIT])
      await focusRow()

      expect(
        await screen.findByText(TOOLKIT.path, { ignore: VISUALLY_HIDDEN }),
      ).toHaveClass('font-mono')
      const tooltip = (await shown(TOOLKIT.path)).parentElement as HTMLElement
      expect(within(tooltip).queryByText('Ready')).toBeNull()
      expect(tooltip).not.toHaveTextContent(/a1b2c3d|main/)
    })

    it('gives the status of a repository that is not ready', async () => {
      serveRepositories([MONOREPO])
      await renderApp()
      const link = await row(/mage-monorepo/)
      act(() => link.focus())

      expect(await shown('Scanning · 412 of 5,310 files')).toBeVisible()
    })

    it('says a failed scan leaves the last good version in place', async () => {
      serveRepositories([
        observed({ error: { type: 'folder-missing', detail: 'It is gone.' } }),
      ])
      await focusRow()

      expect(
        await shown('Folder missing · showing the last good version'),
      ).toBeVisible()
      expect(screen.queryByText('main · a1b2c3d')).toBeNull()
    })

    it('gives the reason a scan failed, as the engine wrote it', async () => {
      serveRepositories([
        observed({
          error: {
            type: 'internal-error',
            detail: 'The index worker crashed: out of memory.',
          },
        }),
      ])
      await focusRow()

      expect(
        await shown('The index worker crashed: out of memory.'),
      ).toBeVisible()
    })

    it('states what the version left out, by kind', async () => {
      serveRepositories([
        observed({
          skipped: [
            { kind: 'special-file', path: 'a.sock', target: null },
            { kind: 'submodule', path: 'c', target: 'd'.repeat(40) },
          ],
        }),
      ])
      await focusRow()

      expect(
        await shown('Left out of this version: 1 submodule, 1 special file.'),
      ).toBeVisible()
    })

    it('says live updates are limited', async () => {
      serveRepositories([repositoryFixture({ updates: 'limited' })])
      await focusRow()

      expect(await shown('Live updates limited')).toBeVisible()
    })

    it('says nothing about live updates while they are live', async () => {
      serveRepositories([TOOLKIT])
      await focusRow()

      await shown(TOOLKIT.path)
      expect(screen.queryByText('Live updates limited')).toBeNull()
    })

    it('shows the large-folder notice above 100,000 files', async () => {
      serveRepositories([
        repositoryFixture({ tree: treeFixture({ file_count: 100_001 }) }),
      ])
      await focusRow()

      expect(
        await shown(
          'This folder has more than 100,000 files, so scans of it are slow.',
        ),
      ).toBeVisible()
    })

    it('shows no large-folder notice at 100,000 files', async () => {
      serveRepositories([
        repositoryFixture({ tree: treeFixture({ file_count: 100_000 }) }),
      ])
      await focusRow()

      await shown(TOOLKIT.path)
      expect(screen.queryByText(/scans of it are slow/)).toBeNull()
    })
  })

  describe('the add action', () => {
    it('opens the Add repository dialog and gives focus back on Escape', async () => {
      serveRepositories([])
      serveBrowse({ '': listing(HOME, [folder(HOME, 'apps')]) })
      const { user } = await renderApp()
      const add = within(sidebar()).getByRole('button', {
        name: 'Add repository',
      })

      await user.click(add)

      const dialog = await screen.findByRole('dialog', {
        name: 'Add repository',
      })
      await within(dialog).findByRole('option', { name: 'apps' })
      await user.keyboard('{Escape}')
      await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
      expect(add).toHaveFocus()
    })
  })
})
