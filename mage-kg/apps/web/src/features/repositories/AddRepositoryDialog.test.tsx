import { type QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  Outlet,
  RouterProvider,
} from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { HttpResponse, http } from 'msw'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { getAddRepositoryMockHandler } from '@/shared/api/generated/endpoints/repositories/repositories.msw'
import type { AddRepositoryOut } from '@/shared/api/generated/model'
import { createQueryClient } from '@/shared/api/queryClient'
import { ThemeProvider } from '@/shared/theme/ThemeProvider'
import { pageHeadingRef } from '@/shared/ui/pageHeading'
import { folder, HOME, listing, serveBrowse } from '@/test/browse'
import { setMediaFeatures } from '@/test/matchMedia'
import { server } from '@/test/msw/server'
import { createTestQueryClient } from '@/test/queryClient'
import {
  problemFixture,
  repositoryFixture,
  runFixture,
  serveRepositories,
} from '@/test/repositories'
import { AddRepositoryDialog } from './AddRepositoryDialog'
import { useAddRepositoryDialog } from './addRepositoryStore'

const MONOREPO = `${HOME}/mage-monorepo`
const OPENED = repositoryFixture({
  id: 'repo_01jbz4w7d8k2q9m5x3t6v1n0rb',
  name: 'mage-monorepo',
  path: MONOREPO,
})

const ROOT = listing(HOME, [
  folder(HOME, 'apps'),
  folder(HOME, 'mage-monorepo', true),
  folder(HOME, 'old-fork', true),
  folder(HOME, 'scratch'),
])

function monorepo(entries = [folder(MONOREPO, 'src')]) {
  return listing(MONOREPO, entries, { is_git_repository: true })
}

const ADDED: AddRepositoryOut = {
  repository: OPENED,
  run: runFixture({ repository_id: OPENED.id, status: 'queued' }),
}

type ChoosePath = () => Promise<string | null>

// The dialog on its own, inside a router that has the one route it navigates to.
async function renderDialog({
  choosePath,
  queryClient = createTestQueryClient(),
  path = '/',
}: {
  choosePath?: ChoosePath
  queryClient?: QueryClient
  path?: string
} = {}) {
  const rootRoute = createRootRoute({
    component: () => (
      <>
        <button
          type="button"
          onClick={() => useAddRepositoryDialog.getState().setOpen(true)}
        >
          Open dialog
        </button>
        {/* Not the page's heading: focus after an add must not go to the first h1 it finds. */}
        <h1>Decoy</h1>
        <Outlet />
        <AddRepositoryDialog choosePath={choosePath} />
      </>
    ),
  })
  const index = createRoute({
    getParentRoute: () => rootRoute,
    path: '/',
    component: () => null,
  })
  const workspace = createRoute({
    getParentRoute: () => rootRoute,
    path: '/repos/$repoId',
    component: () => (
      <h1 ref={pageHeadingRef} tabIndex={-1}>
        Workspace
      </h1>
    ),
  })
  const router = createRouter({
    routeTree: rootRoute.addChildren([index, workspace]),
    history: createMemoryHistory({ initialEntries: [path] }),
  })
  await router.load()
  render(
    <QueryClientProvider client={queryClient}>
      <ThemeProvider>
        <RouterProvider router={router} />
      </ThemeProvider>
    </QueryClientProvider>,
  )
  return { router, queryClient, user: userEvent.setup() }
}

// Opens the dialog and waits until the first listing has settled.
async function openDialog(
  options: {
    choosePath?: ChoosePath
    queryClient?: QueryClient
    path?: string
  } = {},
) {
  const view = await renderDialog(options)
  await view.user.click(screen.getByRole('button', { name: 'Open dialog' }))
  const dialog = await screen.findByRole('dialog', { name: 'Add repository' })
  await within(dialog).findByRole('option', { name: /apps/ })
  // The dialog moves focus to the filter on the next frame.
  await waitFor(() =>
    expect(
      within(dialog).getByRole('combobox', { name: 'Filter folders' }),
    ).toHaveFocus(),
  )
  return { ...view, dialog }
}

function option(dialog: HTMLElement, name: RegExp | string) {
  return within(dialog).getByRole('option', { name })
}

function addButton(dialog: HTMLElement) {
  return within(dialog).getByRole('button', { name: 'Add' })
}

function crumbs(dialog: HTMLElement) {
  return within(dialog).getByRole('navigation', { name: 'breadcrumb' })
}

// Walks into mage-monorepo, which the engine says is a repository.
async function enterMonorepo(
  view: Awaited<ReturnType<typeof openDialog>>,
  { entries }: { entries?: ReturnType<typeof folder>[] } = {},
) {
  serveBrowse({ '': ROOT, [MONOREPO]: monorepo(entries) })
  await view.user.click(option(view.dialog, /mage-monorepo/))
  // Add is enabled on every folder, so the folder itself says when it has arrived.
  await waitFor(() => {
    expect(
      within(crumbs(view.dialog)).getByRole('link', { current: 'page' }),
    ).toHaveTextContent('mage-monorepo')
    expect(addButton(view.dialog)).toBeEnabled()
  })
}

afterEach(() => {
  useAddRepositoryDialog.setState({ open: false })
  vi.restoreAllMocks()
})

describe('AddRepositoryDialog', () => {
  it('opens on the start folder and lists its folders', async () => {
    const { requested } = serveBrowse({ '': ROOT })
    serveRepositories([])
    const { dialog } = await openDialog()

    expect(
      within(dialog).getByText(
        'Choose a folder with code. MAGE reads it in place and never changes it.',
      ),
    ).toBeVisible()
    expect(requested[0]).toBe('')
    // The path bar starts at the filesystem root, and the start folder is its last crumb.
    expect(
      within(crumbs(dialog)).getByRole('link', { current: 'page' }),
    ).toHaveTextContent('ana')
    expect(
      within(dialog)
        .getAllByRole('option')
        .map((row) => row.textContent),
    ).toEqual([
      'apps',
      'mage-monorepoRepository',
      'old-forkRepository',
      'scratch',
    ])
    expect(
      within(dialog).getByText(
        (_, element) =>
          element?.tagName === 'P' &&
          element.textContent === '4 folders · hidden folders not shown',
      ),
    ).toBeVisible()
  })

  it('sets the folder count in Geist with tabular figures: a count is not code', async () => {
    serveBrowse({ '': listing(HOME, [folder(HOME, 'only')]) })
    serveRepositories([])
    const view = await renderDialog()
    await view.user.click(screen.getByRole('button', { name: 'Open dialog' }))
    const dialog = await screen.findByRole('dialog', { name: 'Add repository' })
    await within(dialog).findByRole('option', { name: 'only' })

    const count = within(dialog).getByText('1', {
      selector: 'span',
      ignore: '[role="option"] *',
    })

    expect(count).toHaveClass('font-sans', 'tabular-nums')
    expect(count).not.toHaveClass('font-mono')
  })

  it('says 1 folder in the singular', async () => {
    serveBrowse({ '': listing(HOME, [folder(HOME, 'only')]) })
    serveRepositories([])
    const view = await renderDialog()
    await view.user.click(screen.getByRole('button', { name: 'Open dialog' }))
    const dialog = await screen.findByRole('dialog', { name: 'Add repository' })
    await within(dialog).findByRole('option', { name: 'only' })
    expect(
      within(dialog).getByText(
        (_, element) =>
          element?.tagName === 'P' &&
          element.textContent === '1 folder · hidden folders not shown',
      ),
    ).toBeVisible()
  })

  it('shows the places and goes to one', async () => {
    const SCRATCH = `${HOME}/scratch`
    const { requested } = serveBrowse({
      '': ROOT,
      [SCRATCH]: listing(SCRATCH, [folder(SCRATCH, 'notes')]),
      [HOME]: ROOT,
    })
    serveRepositories([])
    const { dialog, user } = await openDialog()
    await user.click(option(dialog, 'scratch'))
    await within(dialog).findByRole('option', { name: 'notes' })

    await user.click(within(dialog).getByRole('button', { name: 'Home' }))

    await within(dialog).findByRole('option', { name: 'apps' })
    expect(requested.at(-1)).toBe(HOME)
  })

  it('keeps the places while the next folder cannot be read', async () => {
    const SCRATCH = `${HOME}/scratch`
    serveBrowse({
      '': ROOT,
      [SCRATCH]: problemFixture('directory-unreadable', {
        status: 403,
        title: 'MAGE cannot read this folder',
        detail: `${SCRATCH} cannot be read.`,
      }),
    })
    serveRepositories([])
    const { dialog, user } = await openDialog()

    await user.click(option(dialog, 'scratch'))

    await within(dialog).findByText('MAGE cannot read this folder')
    expect(within(dialog).getByRole('button', { name: 'Home' })).toBeVisible()
  })

  it('goes up to the filesystem root', async () => {
    const { requested } = serveBrowse({
      '': ROOT,
      '/Users': listing('/Users', [folder('/Users', 'ana')]),
      '/': listing('/', [folder('', 'Users')]),
    })
    serveRepositories([])
    const { dialog, user } = await openDialog()
    const up = within(dialog).getByRole('button', { name: 'Parent folder' })

    await user.click(up)
    await within(dialog).findByRole('option', { name: 'ana' })
    expect(requested.at(-1)).toBe('/Users')
    await user.click(up)

    await within(dialog).findByRole('option', { name: 'Users' })
    expect(requested.at(-1)).toBe('/')
    expect(
      within(crumbs(dialog)).getByRole('link', { current: 'page' }),
    ).toHaveTextContent('/')
    expect(up).toBeDisabled()
    // The folder at the root can be added like any other.
    expect(addButton(dialog)).toBeEnabled()
    expect(addButton(dialog)).toHaveAccessibleDescription('Adds /')
  })

  it('goes to the filesystem root from the first crumb', async () => {
    const { requested } = serveBrowse({
      '': ROOT,
      '/': listing('/', [folder('', 'Users')]),
    })
    serveRepositories([])
    const { dialog, user } = await openDialog()

    await user.click(within(crumbs(dialog)).getByRole('button', { name: '/' }))

    await within(dialog).findByRole('option', { name: 'Users' })
    expect(requested.at(-1)).toBe('/')
  })

  it('enters a folder and shows its path as a breadcrumb', async () => {
    serveBrowse({
      '': ROOT,
      [`${HOME}/scratch`]: listing(`${HOME}/scratch`, [
        folder(`${HOME}/scratch`, 'notes'),
      ]),
    })
    serveRepositories([])
    const { dialog, user } = await openDialog()

    await user.click(option(dialog, 'scratch'))

    await within(dialog).findByRole('option', { name: 'notes' })
    const trail = within(crumbs(dialog))
    expect(trail.getByRole('button', { name: 'ana' })).toBeVisible()
    expect(trail.getByRole('link', { current: 'page' })).toHaveTextContent(
      'scratch',
    )
  })

  it('goes back up with the parent button and with a breadcrumb', async () => {
    const { requested } = serveBrowse({
      '': ROOT,
      [`${HOME}/scratch`]: listing(`${HOME}/scratch`, [
        folder(`${HOME}/scratch`, 'notes'),
      ]),
      [HOME]: ROOT,
    })
    serveRepositories([])
    const { dialog, user } = await openDialog()
    await user.click(option(dialog, 'scratch'))
    await within(dialog).findByRole('option', { name: 'notes' })

    await user.click(
      within(dialog).getByRole('button', { name: 'Parent folder' }),
    )
    await within(dialog).findByRole('option', { name: 'apps' })
    expect(requested.at(-1)).toBe(HOME)

    await user.click(option(dialog, 'scratch'))
    await within(dialog).findByRole('option', { name: 'notes' })
    await user.click(
      within(crumbs(dialog)).getByRole('button', { name: 'ana' }),
    )
    await within(dialog).findByRole('option', { name: 'apps' })
  })

  it('marks git repositories as information', async () => {
    serveBrowse({ '': ROOT })
    serveRepositories([])
    const view = await openDialog()
    const { dialog } = view

    expect(
      within(option(dialog, /mage-monorepo/)).getByText('Repository'),
    ).toBeVisible()
    expect(within(option(dialog, 'apps')).queryByText('Repository')).toBeNull()
    // The start folder is not a repository, and Add does not care.
    expect(addButton(dialog)).toBeEnabled()

    await enterMonorepo(view)
    // Only the path bar says it: the folder list now shows the repository's own subfolders.
    expect(within(dialog).getByText('Repository')).toBeVisible()
    expect(addButton(dialog)).toBeEnabled()
  })

  it('marks repositories that are already added', async () => {
    serveBrowse({ '': ROOT })
    serveRepositories([OPENED])
    const { dialog } = await openDialog()

    const row = option(dialog, /mage-monorepo/)
    await within(row).findByText('Added')
    expect(within(row).getByText('Repository')).toBeVisible()
    expect(within(option(dialog, /old-fork/)).queryByText('Added')).toBeNull()
  })

  it('enables Add on any folder', async () => {
    serveBrowse({ '': ROOT })
    serveRepositories([])
    const view = await openDialog()
    const { dialog } = view

    expect(addButton(dialog)).toBeEnabled()
    expect(addButton(dialog)).toHaveAccessibleDescription(`Adds ${HOME}`)

    await enterMonorepo(view)
    expect(addButton(dialog)).toHaveAccessibleDescription(`Adds ${MONOREPO}`)
  })

  it('keeps Add disabled until the next folder has arrived', async () => {
    serveRepositories([])
    server.use(
      http.get('*/api/browse', ({ request }) => {
        const path = new URL(request.url).searchParams.get('path') ?? ''
        if (path === '') return HttpResponse.json(ROOT)
        return new Promise<never>(() => {})
      }),
    )
    const { dialog, user } = await openDialog()

    await user.click(option(dialog, 'scratch'))

    await waitFor(() => expect(addButton(dialog)).toBeDisabled())
  })

  it('says to choose a folder when there is no folder to add', async () => {
    const SCRATCH = `${HOME}/scratch`
    serveBrowse({
      '': ROOT,
      [SCRATCH]: problemFixture('directory-unreadable', {
        status: 403,
        title: 'MAGE cannot read this folder',
        detail: `${SCRATCH} cannot be read.`,
      }),
    })
    serveRepositories([])
    const { dialog, user } = await openDialog()

    await user.click(option(dialog, 'scratch'))

    await within(dialog).findByText('MAGE cannot read this folder')
    expect(addButton(dialog)).toBeDisabled()
    expect(addButton(dialog)).toHaveAccessibleDescription(
      'Choose a folder to add.',
    )
  })

  it('adds a folder without git and closes', async () => {
    const SCRATCH = `${HOME}/scratch`
    serveBrowse({
      '': ROOT,
      [SCRATCH]: listing(SCRATCH, [folder(SCRATCH, 'notes')]),
    })
    serveRepositories([])
    const posted: unknown[] = []
    server.use(
      getAddRepositoryMockHandler(async ({ request }) => {
        posted.push(await request.json())
        return ADDED
      }),
    )
    const { dialog, user, router } = await openDialog()
    await user.click(option(dialog, 'scratch'))
    await within(dialog).findByRole('option', { name: 'notes' })
    await waitFor(() => expect(addButton(dialog)).toBeEnabled())

    await user.click(addButton(dialog))

    await waitFor(() =>
      expect(
        screen.queryByRole('dialog', { name: 'Add repository' }),
      ).toBeNull(),
    )
    expect(posted).toEqual([{ path: SCRATCH }])
    expect(router.state.location.pathname).toBe(`/repos/${OPENED.id}`)
    expect(screen.getByRole('heading', { name: 'Workspace' })).toHaveFocus()
  })

  it('opens the added repository without the open repository’s node and level', async () => {
    const SCRATCH = `${HOME}/scratch`
    serveBrowse({
      '': ROOT,
      [SCRATCH]: listing(SCRATCH, [folder(SCRATCH, 'notes')]),
    })
    serveRepositories([])
    server.use(getAddRepositoryMockHandler(async () => ADDED))
    // from another repository's workspace, with something selected on its code map
    const { dialog, user, router } = await openDialog({
      path: '/repos/other?node=py%3Amod%3Aa&level=package',
    })
    await user.click(option(dialog, 'scratch'))
    await within(dialog).findByRole('option', { name: 'notes' })
    await waitFor(() => expect(addButton(dialog)).toBeEnabled())

    await user.click(addButton(dialog))

    await waitFor(() =>
      expect(router.state.location.pathname).toBe(`/repos/${OPENED.id}`),
    )
    expect(router.state.location.search).toEqual({})
  })

  it('adds a subfolder of a repository', async () => {
    const SRC = `${MONOREPO}/src`
    serveBrowse({ '': ROOT })
    serveRepositories([])
    const posted: unknown[] = []
    server.use(
      getAddRepositoryMockHandler(async ({ request }) => {
        posted.push(await request.json())
        return ADDED
      }),
    )
    const view = await openDialog()
    await enterMonorepo(view)
    serveBrowse({
      '': ROOT,
      [MONOREPO]: monorepo(),
      // A subfolder has no `.git` of its own, so the engine lists it as a plain folder.
      [SRC]: listing(SRC, []),
    })
    await view.user.click(option(view.dialog, 'src'))
    await waitFor(() =>
      expect(
        within(crumbs(view.dialog)).getByRole('link', { current: 'page' }),
      ).toHaveTextContent('src'),
    )
    await waitFor(() => expect(addButton(view.dialog)).toBeEnabled())

    await view.user.click(addButton(view.dialog))

    await waitFor(() =>
      expect(view.router.state.location.pathname).toBe(`/repos/${OPENED.id}`),
    )
    expect(posted).toEqual([{ path: SRC }])
  })

  it('adds the repository and closes', async () => {
    serveBrowse({ '': ROOT })
    serveRepositories([])
    const posted: unknown[] = []
    const view = await openDialog()
    await enterMonorepo(view)
    server.use(
      getAddRepositoryMockHandler(async ({ request }) => {
        posted.push(await request.json())
        return ADDED
      }),
    )

    await view.user.click(addButton(view.dialog))

    await waitFor(() =>
      expect(
        screen.queryByRole('dialog', { name: 'Add repository' }),
      ).toBeNull(),
    )
    expect(posted).toEqual([{ path: MONOREPO }])
    expect(view.router.state.location.pathname).toBe(`/repos/${OPENED.id}`)
    expect(screen.getByRole('heading', { name: 'Workspace' })).toHaveFocus()
  })

  it('shows Adding… while the engine works, and Cancel still closes', async () => {
    serveBrowse({ '': ROOT })
    serveRepositories([])
    const view = await openDialog()
    await enterMonorepo(view)
    server.use(
      http.post('*/api/repositories', () => new Promise<never>(() => {})),
    )

    await view.user.click(addButton(view.dialog))

    const busy = await within(view.dialog).findByRole('button', {
      name: 'Adding…',
    })
    // Not disabled to the browser, so focus stays on the button instead of falling to the page.
    expect(busy).toHaveAttribute('aria-disabled', 'true')
    expect(busy).toHaveFocus()
    expect(
      within(view.dialog).getByRole('option', { name: /src/ }),
    ).toHaveAttribute('aria-disabled', 'true')
    // The folder cannot change under a request that is on its way.
    expect(
      within(crumbs(view.dialog)).getByRole('button', { name: 'ana' }),
    ).toBeDisabled()
    expect(
      within(view.dialog).getByRole('button', { name: 'Parent folder' }),
    ).toBeDisabled()
    await view.user.click(
      within(view.dialog).getByRole('button', { name: 'Cancel' }),
    )
    await waitFor(() =>
      expect(
        screen.queryByRole('dialog', { name: 'Add repository' }),
      ).toBeNull(),
    )
    expect(view.router.state.location.pathname).toBe('/')
  })

  describe('problems shown inline', () => {
    async function addAndFail(
      handler: ReturnType<typeof getAddRepositoryMockHandler>,
    ) {
      serveBrowse({ '': ROOT })
      serveRepositories([])
      const view = await openDialog()
      await enterMonorepo(view)
      server.use(handler)
      await view.user.click(addButton(view.dialog))
      return { ...view, alert: await within(view.dialog).findByRole('alert') }
    }

    it('shows a bare repository inline', async () => {
      const { alert, dialog } = await addAndFail(
        http.post('*/api/repositories', () =>
          HttpResponse.json(
            problemFixture('bare-repository', {
              status: 422,
              title: 'Bare repositories are not supported',
              detail: `${MONOREPO} is a bare repository.`,
            }),
            {
              status: 422,
              headers: { 'Content-Type': 'application/problem+json' },
            },
          ),
        ),
      )
      expect(
        within(alert).getByText('Bare repositories are not supported'),
      ).toBeVisible()
      expect(
        within(alert).getByText(`${MONOREPO} is a bare repository.`),
      ).toBeVisible()
      expect(within(alert).queryByRole('button')).toBeNull()
      expect(addButton(dialog)).toBeDisabled()
      // The problem is what disables Add, so it describes Add; no line says "Adds" beside it.
      expect(addButton(dialog)).toHaveAttribute('aria-describedby', alert.id)
      expect(within(dialog).queryByText(/^Adds/)).toBeNull()
    })

    it.each([
      '/ is the filesystem root.',
      "/Users/ana/Library/Application Support/mage is MAGE's own data folder.",
      "/Users/ana/Library/Application Support/mage/logs is inside MAGE's own data folder.",
    ])('shows folder not allowed inline: %s', async (detail) => {
      const { alert, dialog } = await addAndFail(
        http.post('*/api/repositories', () =>
          HttpResponse.json(
            problemFixture('folder-not-allowed', {
              status: 422,
              title: 'MAGE cannot add this folder',
              detail,
            }),
            {
              status: 422,
              headers: { 'Content-Type': 'application/problem+json' },
            },
          ),
        ),
      )
      expect(
        within(alert).getByText('MAGE cannot add this folder'),
      ).toBeVisible()
      expect(within(alert).getByText(detail)).toBeVisible()
      expect(within(alert).queryByRole('button')).toBeNull()
      // It cannot work for this folder, so Add waits for another.
      expect(addButton(dialog)).toBeDisabled()
      expect(addButton(dialog)).toHaveAccessibleDescription(
        expect.stringContaining(detail),
      )
      expect(within(dialog).queryByText(/^Adds/)).toBeNull()
    })

    it('shows already added inline and opens the existing repository', async () => {
      const { alert, dialog, user, router } = await addAndFail(
        http.post('*/api/repositories', () =>
          HttpResponse.json(
            {
              ...problemFixture('repository-already-added', {
                status: 409,
                title: 'Already added',
                detail: `${MONOREPO} is already added.`,
              }),
              repository_id: OPENED.id,
            },
            {
              status: 409,
              headers: { 'Content-Type': 'application/problem+json' },
            },
          ),
        ),
      )
      expect(within(alert).getByText('Already added')).toBeVisible()
      expect(
        within(alert).getByText(`${MONOREPO} is already added.`),
      ).toBeVisible()
      expect(addButton(dialog)).toBeDisabled()

      await user.click(
        within(alert).getByRole('button', { name: 'Open repository' }),
      )

      await waitFor(() =>
        expect(
          screen.queryByRole('dialog', { name: 'Add repository' }),
        ).toBeNull(),
      )
      expect(router.state.location.pathname).toBe(`/repos/${OPENED.id}`)
    })

    describe('once the folder turns out to be added already', () => {
      const alreadyAdded = () =>
        http.post('*/api/repositories', () =>
          HttpResponse.json(
            {
              ...problemFixture('repository-already-added', {
                status: 409,
                title: 'Already added',
                detail: `${MONOREPO} is already added.`,
              }),
              repository_id: OPENED.id,
            },
            {
              status: 409,
              headers: { 'Content-Type': 'application/problem+json' },
            },
          ),
        )

      it('shows the whole path in the problem, wrapping instead of cutting it off', async () => {
        const { alert } = await addAndFail(alreadyAdded())

        expect(
          within(alert).getByText(`${MONOREPO} is already added.`),
        ).toHaveClass('line-clamp-none', 'wrap-anywhere')
      })

      it('does not say again, below it, which folder Add would add', async () => {
        const { dialog } = await addAndFail(alreadyAdded())

        // The line sets the path in its own span; the problem holds it inside a sentence.
        expect(within(dialog).queryByText(MONOREPO)).toBeNull()
      })

      it('describes Add by the problem, since that is what disables it', async () => {
        const { alert, dialog } = await addAndFail(alreadyAdded())

        expect(addButton(dialog)).toHaveAttribute('aria-describedby', alert.id)
        expect(addButton(dialog)).toHaveAccessibleDescription(
          /Already added.*is already added\./,
        )
      })
    })

    it('says nothing about browse roots, even when an older engine refuses a folder', async () => {
      serveBrowse({
        '': ROOT,
        '/etc': problemFixture('path-outside-browse-roots', {
          status: 403,
          title: 'Outside the folders MAGE may open',
          detail: '/etc is outside the folders MAGE may open.',
        }),
      })
      serveRepositories([])
      const choosePath = vi.fn<ChoosePath>().mockResolvedValue('/etc')
      const { dialog, user } = await openDialog({ choosePath })
      expect(dialog).not.toHaveTextContent(/browse.roots/i)

      await user.click(
        within(dialog).getByRole('button', { name: 'Choose folder…' }),
      )

      const alert = await within(dialog).findByRole('alert')
      // Like any problem the dialog has no case for: the engine's own words, nothing added.
      expect(
        within(alert).getByText('Outside the folders MAGE may open'),
      ).toBeVisible()
      expect(alert).not.toHaveTextContent(
        /browse.roots|MAGE may open folders inside/i,
      )
      expect(within(alert).queryByRole('button')).toBeNull()
      expect(dialog).not.toHaveTextContent(/browse.roots/i)
      // The list stays on the folder the user was in.
      expect(within(dialog).getByRole('option', { name: 'apps' })).toBeVisible()
      expect(
        within(crumbs(dialog)).getByRole('link', { current: 'page' }),
      ).toHaveTextContent('ana')
    })

    it('shows a refused pick at once, without waiting out the app’s retries', async () => {
      serveBrowse({
        '': ROOT,
        '/etc': problemFixture('directory-unreadable', {
          status: 403,
          title: 'MAGE cannot read this folder',
          detail: '/etc cannot be read.',
        }),
      })
      serveRepositories([])
      const choosePath = vi.fn<ChoosePath>().mockResolvedValue('/etc')
      // The app's own defaults retry a failed query twice, with a backoff of seconds.
      const { dialog, user } = await openDialog({
        choosePath,
        queryClient: createQueryClient(),
      })

      await user.click(
        within(dialog).getByRole('button', { name: 'Choose folder…' }),
      )

      const alert = await within(dialog).findByRole('alert')
      expect(
        within(alert).getByText('MAGE cannot read this folder'),
      ).toBeVisible()
      // The same permission advice as the unreadable-folder state.
      expect(
        within(alert).getByText(
          'Check that your user can read this folder, then try again.',
        ),
      ).toBeVisible()
    })

    describe('while a problem shows', () => {
      const invalid = () =>
        http.post('*/api/repositories', () =>
          HttpResponse.json(
            problemFixture('validation-error', {
              status: 422,
              title: 'Invalid request',
              detail: 'The request body is not valid.',
            }),
            {
              status: 422,
              headers: { 'Content-Type': 'application/problem+json' },
            },
          ),
        )

      const unreadable = () =>
        http.post('*/api/repositories', () =>
          HttpResponse.json(
            problemFixture('directory-unreadable', {
              status: 403,
              title: 'MAGE cannot read this folder',
              detail: `${MONOREPO} cannot be read.`,
            }),
            {
              status: 403,
              headers: { 'Content-Type': 'application/problem+json' },
            },
          ),
        )

      it('hides the Adds line even when Add may be pressed again', async () => {
        const { alert, dialog } = await addAndFail(invalid())

        expect(within(dialog).queryByText(/^Adds/)).toBeNull()
        // Add is not disabled by this problem, and the problem is what it is described by.
        expect(addButton(dialog)).toBeEnabled()
        expect(addButton(dialog)).toHaveAttribute('aria-describedby', alert.id)
      })

      it('shows one long path, not two, when the folder cannot be read', async () => {
        const { alert, dialog } = await addAndFail(unreadable())

        expect(
          within(alert).getByText(`${MONOREPO} cannot be read.`),
        ).toBeVisible()
        expect(within(dialog).queryByText(/^Adds/)).toBeNull()
        expect(within(dialog).queryByText(MONOREPO)).toBeNull()
      })

      it('keeps the Adds line for the current folder when only the picker was refused', async () => {
        serveBrowse({
          '': ROOT,
          '/etc': problemFixture('directory-unreadable', {
            status: 403,
            title: 'MAGE cannot read this folder',
            detail: '/etc cannot be read.',
          }),
        })
        serveRepositories([])
        const choosePath = vi.fn<ChoosePath>().mockResolvedValue('/etc')
        const { dialog, user } = await openDialog({ choosePath })

        await user.click(
          within(dialog).getByRole('button', { name: 'Choose folder…' }),
        )

        const alert = await within(dialog).findByRole('alert')
        expect(within(alert).getByText('/etc cannot be read.')).toBeVisible()
        // The list stays on the current folder and Add would still add it, so that is what is said.
        expect(within(dialog).getByText(/^Adds/)).toHaveTextContent(
          `Adds ${HOME}`,
        )
        expect(addButton(dialog)).toBeEnabled()
        expect(addButton(dialog)).not.toHaveAttribute(
          'aria-describedby',
          alert.id,
        )
        expect(addButton(dialog)).toHaveAccessibleDescription(`Adds ${HOME}`)
      })

      it('hides the Adds line again once Add itself is refused after a refused pick', async () => {
        serveBrowse({
          '': ROOT,
          '/etc': problemFixture('directory-unreadable', {
            status: 403,
            title: 'MAGE cannot read this folder',
            detail: '/etc cannot be read.',
          }),
        })
        serveRepositories([])
        const choosePath = vi.fn<ChoosePath>().mockResolvedValue('/etc')
        const { dialog, user } = await openDialog({ choosePath })
        await user.click(
          within(dialog).getByRole('button', { name: 'Choose folder…' }),
        )
        await within(dialog).findByRole('alert')
        server.use(invalid())

        await user.click(addButton(dialog))

        const alert = await within(dialog).findByText('Invalid request')
        expect(alert).toBeVisible()
        expect(within(dialog).queryByText(/^Adds/)).toBeNull()
        expect(addButton(dialog)).toHaveAccessibleDescription(/Invalid request/)
      })

      it('brings the Adds line back when the folder changes', async () => {
        const view = await addAndFail(invalid())
        serveBrowse({ '': ROOT, [HOME]: ROOT })

        await view.user.click(
          within(view.dialog).getByRole('button', { name: 'Parent folder' }),
        )

        await waitFor(() =>
          expect(within(view.dialog).getByText(/^Adds/)).toBeVisible(),
        )
      })
    })

    it('puts Open repository under the detail on a phone, so the path keeps the full width', async () => {
      const { alert } = await addAndFail(
        http.post('*/api/repositories', () =>
          HttpResponse.json(
            {
              ...problemFixture('repository-already-added', {
                status: 409,
                title: 'Already added',
                detail: `${MONOREPO} is already added.`,
              }),
              repository_id: OPENED.id,
            },
            {
              status: 409,
              headers: { 'Content-Type': 'application/problem+json' },
            },
          ),
        ),
      )

      const open = within(alert).getByRole('button', {
        name: 'Open repository',
      })
      // The link button's own padding is taken back, so its text lines up with the detail's.
      expect(open).toHaveClass('max-sm:-ml-2')
      const actions = open.closest('[data-slot="item-actions"]')
      // Item wraps; a full-width basis below `sm` puts the actions on their own line, under the
      // detail's column (the glyph's width and the gap in).
      expect(actions).toHaveClass('max-sm:basis-full', 'max-sm:pl-6.5')
    })

    it('shows the title and detail of a problem it has no special case for', async () => {
      const { alert } = await addAndFail(
        http.post('*/api/repositories', () =>
          HttpResponse.json(
            problemFixture('validation-error', {
              status: 422,
              title: 'Invalid request',
              detail: 'The request body is not valid.',
            }),
            {
              status: 422,
              headers: { 'Content-Type': 'application/problem+json' },
            },
          ),
        ),
      )
      expect(within(alert).getByText('Invalid request')).toBeVisible()
      expect(
        within(alert).getByText('The request body is not valid.'),
      ).toBeVisible()
      expect(within(alert).queryByRole('button')).toBeNull()
    })

    it('says the engine did not answer when the request fails', async () => {
      const { alert } = await addAndFail(
        http.post('*/api/repositories', () => HttpResponse.error()),
      )
      expect(within(alert).getByText('The engine did not answer')).toBeVisible()
      expect(within(alert).getByText('Try again in a moment.')).toBeVisible()
    })

    it('says what the engine answered when it is not a problem document', async () => {
      const { alert } = await addAndFail(
        http.post('*/api/repositories', () =>
          HttpResponse.json({ detail: 'boom' }, { status: 500 }),
        ),
      )
      expect(
        within(alert).getByText('The engine could not do that'),
      ).toBeVisible()
      expect(
        within(alert).getByText(
          'It answered with status 500. Try again in a moment.',
        ),
      ).toBeVisible()
    })

    it('clears the problem when the folder changes', async () => {
      const view = await addAndFail(
        http.post('*/api/repositories', () =>
          HttpResponse.json(
            problemFixture('folder-not-allowed', {
              status: 422,
              title: 'MAGE cannot add this folder',
              detail: '/ is the filesystem root.',
            }),
            {
              status: 422,
              headers: { 'Content-Type': 'application/problem+json' },
            },
          ),
        ),
      )
      serveBrowse({ '': ROOT, [HOME]: ROOT })
      await view.user.click(
        within(view.dialog).getByRole('button', { name: 'Parent folder' }),
      )
      await waitFor(() =>
        expect(within(view.dialog).queryByRole('alert')).toBeNull(),
      )
    })
  })

  describe('folders MAGE cannot show', () => {
    const SCRATCH = `${HOME}/scratch`
    const UNREADABLE = problemFixture('directory-unreadable', {
      status: 403,
      title: 'MAGE cannot read this folder',
      detail: `${SCRATCH} cannot be read.`,
    })

    async function enterUnreadable() {
      const { requested } = serveBrowse({
        '': ROOT,
        [SCRATCH]: UNREADABLE,
        [HOME]: ROOT,
      })
      serveRepositories([])
      const view = await openDialog()
      await view.user.click(option(view.dialog, 'scratch'))
      await within(view.dialog).findByText('MAGE cannot read this folder')
      return { ...view, requested }
    }

    it('shows the unreadable-folder state', async () => {
      const { dialog } = await enterUnreadable()

      expect(
        within(dialog).getByText(`${SCRATCH} cannot be read.`),
      ).toBeVisible()
      expect(
        within(dialog).getByText(
          'Check that your user can read this folder, then try again.',
        ),
      ).toBeVisible()
      expect(within(dialog).queryByRole('option')).toBeNull()
      expect(addButton(dialog)).toBeDisabled()
      expect(
        within(dialog).getByRole('button', { name: 'Try again' }),
      ).toBeVisible()
    })

    it('explains the macOS permission on a Mac', async () => {
      vi.spyOn(navigator, 'platform', 'get').mockReturnValue('MacIntel')
      const { dialog } = await enterUnreadable()

      expect(
        within(dialog).getByText(
          'If macOS asked whether MAGE may open this folder and access was not allowed, allow it in System Settings › Privacy & Security › Files and Folders, then try again.',
        ),
      ).toBeVisible()
    })

    it('keeps the macOS path to the setting together, so it cannot break after the arrow', async () => {
      vi.spyOn(navigator, 'platform', 'get').mockReturnValue('MacIntel')
      const { dialog } = await enterUnreadable()

      const advice = within(dialog).getByText(/System Settings/)
      expect(advice.textContent).toContain('Settings ›\u00a0Privacy')
    })

    it('asks the engine again for Try again', async () => {
      const { dialog, user, requested } = await enterUnreadable()
      const before = requested.filter((path) => path === SCRATCH).length

      await user.click(
        within(dialog).getByRole('button', { name: 'Try again' }),
      )

      await waitFor(() =>
        expect(requested.filter((path) => path === SCRATCH).length).toBe(
          before + 1,
        ),
      )
    })

    it('goes to the parent folder from the state', async () => {
      const { dialog, user } = await enterUnreadable()
      const parents = within(dialog).getAllByRole('button', {
        name: 'Parent folder',
      })

      await user.click(parents.at(-1) as HTMLElement)

      await within(dialog).findByRole('option', { name: 'apps' })
    })

    it('offers the first place when an unreadable folder has no parent', async () => {
      serveBrowse({
        '': ROOT,
        [HOME]: ROOT,
        '/': problemFixture('directory-unreadable', {
          status: 403,
          title: 'MAGE cannot read this folder',
          detail: '/ cannot be read.',
        }),
      })
      serveRepositories([])
      const { dialog, user } = await openDialog()
      await user.click(
        within(crumbs(dialog)).getByRole('button', { name: '/' }),
      )
      await within(dialog).findByText('MAGE cannot read this folder')

      // Up is disabled at `/`; the state offers the way back to the first place.
      const parents = within(dialog).getAllByRole('button', {
        name: 'Parent folder',
      })
      await user.click(parents.at(-1) as HTMLElement)

      await within(dialog).findByRole('option', { name: 'apps' })
    })

    it('goes to the filesystem root when the start folder is gone and nothing was listed', async () => {
      const { requested } = serveBrowse({
        '': problemFixture('path-not-found', {
          status: 404,
          title: 'No such folder',
          detail: '/Users/ana/gone does not exist.',
        }),
        '/': listing('/', [folder('', 'Users')]),
      })
      serveRepositories([])
      const view = await renderDialog()
      await view.user.click(screen.getByRole('button', { name: 'Open dialog' }))
      const dialog = await screen.findByRole('dialog', {
        name: 'Add repository',
      })
      await within(dialog).findByText('No such folder')
      // No crumbs and no places were ever listed: the state itself offers the way out.
      expect(
        within(dialog).queryByRole('navigation', { name: 'breadcrumb' }),
      ).toBeNull()
      // The path bar is not left looking as if it were still loading (no accessible role to query).
      expect(dialog.querySelector('[data-slot="skeleton"]')).toBeNull()
      const parents = within(dialog).getAllByRole('button', {
        name: 'Parent folder',
      })

      await view.user.click(parents.at(-1) as HTMLElement)

      await within(dialog).findByRole('option', { name: 'Users' })
      expect(requested.at(-1)).toBe('/')
    })

    it('offers only the parent folder for a path that is gone', async () => {
      serveBrowse({
        '': ROOT,
        [SCRATCH]: problemFixture('path-not-found', {
          status: 404,
          title: 'No such folder',
          detail: `${SCRATCH} does not exist.`,
        }),
      })
      serveRepositories([])
      const { dialog, user } = await openDialog()
      await user.click(option(dialog, 'scratch'))

      await within(dialog).findByText('No such folder')
      expect(
        within(dialog).getByText(`${SCRATCH} does not exist.`),
      ).toBeVisible()
      expect(
        within(dialog).queryByRole('button', { name: 'Try again' }),
      ).toBeNull()
    })
  })

  describe('the folder list', () => {
    it('filters folders by name and says when none match', async () => {
      serveBrowse({ '': ROOT })
      serveRepositories([])
      const { dialog, user } = await openDialog()

      await user.type(
        within(dialog).getByRole('combobox', { name: 'Filter folders' }),
        'old',
      )
      expect(within(dialog).getAllByRole('option')).toHaveLength(1)

      await user.clear(
        within(dialog).getByRole('combobox', { name: 'Filter folders' }),
      )
      await user.type(
        within(dialog).getByRole('combobox', { name: 'Filter folders' }),
        'zzz',
      )
      expect(within(dialog).getByText('No folders match "zzz"')).toBeVisible()
      // The caption keeps the full count.
      expect(dialog).toHaveTextContent('4 folders')
    })

    it('says so when a folder has no subfolders', async () => {
      serveBrowse({
        '': ROOT,
        [`${HOME}/scratch`]: listing(`${HOME}/scratch`, []),
      })
      serveRepositories([])
      const { dialog, user } = await openDialog()

      await user.click(option(dialog, 'scratch'))

      expect(await within(dialog).findByText('No folders here')).toBeVisible()
      expect(
        within(dialog).getByText(
          'This folder has no subfolders. Hidden folders are not listed.',
        ),
      ).toBeVisible()
    })

    it('clears the filter when moving to another folder', async () => {
      serveBrowse({
        '': ROOT,
        [`${HOME}/scratch`]: listing(`${HOME}/scratch`, [
          folder(`${HOME}/scratch`, 'notes'),
        ]),
      })
      serveRepositories([])
      const { dialog, user } = await openDialog()
      const filter = within(dialog).getByRole('combobox', {
        name: 'Filter folders',
      })
      await user.type(filter, 'scr')

      await user.click(option(dialog, 'scratch'))

      await within(dialog).findByRole('option', { name: 'notes' })
      expect(filter).toHaveValue('')
    })
  })

  describe('the path bar', () => {
    const DEEP = `${HOME}/a/b/c/d`

    async function openDeep() {
      serveBrowse({
        '': ROOT,
        [DEEP]: listing(DEEP, [folder(DEEP, 'leaf')]),
        [`${HOME}/a`]: listing(`${HOME}/a`, [folder(`${HOME}/a`, 'b')]),
      })
      serveRepositories([])
      const choosePath = vi.fn<ChoosePath>().mockResolvedValue(DEEP)
      const view = await openDialog({ choosePath })
      await view.user.click(
        within(view.dialog).getByRole('button', { name: 'Choose folder…' }),
      )
      await within(view.dialog).findByRole('option', { name: 'leaf' })
      return view
    }

    it('keeps the root, an ellipsis and the last two folders, and states what it hides', async () => {
      const { dialog, user } = await openDeep()
      const trail = within(crumbs(dialog))

      expect(trail.getByRole('button', { name: '/' })).toBeVisible()
      expect(trail.getByText('c')).toBeVisible()
      expect(trail.getByRole('link', { current: 'page' })).toHaveTextContent(
        'd',
      )
      expect(trail.queryByText('a')).toBeNull()

      await user.click(
        trail.getByRole('button', { name: 'Show hidden folders' }),
      )
      const menu = await screen.findByRole('menu')
      expect(
        within(menu)
          .getAllByRole('menuitem')
          .map((item) => item.textContent),
      ).toEqual(['Users', 'ana', 'a', 'b'])

      await user.click(within(menu).getByRole('menuitem', { name: 'a' }))
      await within(dialog).findByRole('option', { name: 'b' })
    })

    it('keeps only the last folder on a narrow screen', async () => {
      setMediaFeatures({ width: 390, prefersDark: false })
      const { dialog, user } = await openDeep()
      const trail = within(crumbs(dialog))

      expect(trail.queryByText('c')).toBeNull()
      expect(trail.getByText('d')).toBeVisible()

      await user.click(
        trail.getByRole('button', { name: 'Show hidden folders' }),
      )
      const menu = await screen.findByRole('menu')
      expect(
        within(menu)
          .getAllByRole('menuitem')
          .map((item) => item.textContent),
      ).toEqual(['Users', 'ana', 'a', 'b', 'c'])
    })

    // jsdom has no layout, so this pins the classes that let the bar shrink; the e2e spec
    // `keeps the dialog inside the window at a very long folder name` measures the real thing.
    it('lets a very long folder name give way from the start instead of widening the dialog', async () => {
      const longName = `${'a-very-long-folder-name-'.repeat(5)}end`
      const longPath = `/srv/${longName}`
      expect(longPath.length).toBeGreaterThan(120)
      serveBrowse({
        '': listing(longPath, [folder(longPath, 'apps')]),
      })
      serveRepositories([])
      const { dialog } = await openDialog({})
      const bar = crumbs(dialog)

      const page = within(bar).getByRole('link', { current: 'page' })
      expect(page).toHaveAttribute('title', longPath)
      expect(page).toHaveClass('truncate', '[direction:rtl]')
      expect(page).toHaveTextContent(longName)

      // Every box from the dialog's row down may shrink below its content, and nothing wraps.
      expect(bar.parentElement).toHaveClass('min-w-0')
      expect(bar).toHaveClass('min-w-0')
      expect(within(bar).getByRole('list')).toHaveClass(
        'min-w-0',
        'flex-nowrap',
      )
    })
  })

  describe('the native picker', () => {
    it('moves focus to Add after a folder is chosen', async () => {
      const PLAIN = `${HOME}/scratch/notes`
      serveBrowse({
        '': ROOT,
        [PLAIN]: listing(PLAIN, [folder(PLAIN, 'drafts')]),
      })
      serveRepositories([])
      const choosePath = vi.fn<ChoosePath>().mockResolvedValue(PLAIN)
      const { dialog, user } = await openDialog({ choosePath })

      await user.click(
        within(dialog).getByRole('button', { name: 'Choose folder…' }),
      )

      await within(dialog).findByRole('option', { name: 'drafts' })
      expect(
        within(crumbs(dialog)).getByRole('link', { current: 'page' }),
      ).toHaveTextContent('notes')
      await waitFor(() => expect(addButton(dialog)).toBeEnabled())
      expect(addButton(dialog)).toHaveFocus()
      expect(addButton(dialog)).toHaveAccessibleDescription(`Adds ${PLAIN}`)
    })

    it('has no Choose folder… button without a picker', async () => {
      serveBrowse({ '': ROOT })
      serveRepositories([])
      const { dialog } = await openDialog()
      expect(
        within(dialog).queryByRole('button', { name: 'Choose folder…' }),
      ).toBeNull()
    })

    it('changes nothing and keeps focus on the button when the picker is cancelled', async () => {
      serveBrowse({ '': ROOT })
      serveRepositories([])
      const choosePath = vi.fn<ChoosePath>().mockResolvedValue(null)
      const { dialog, user } = await openDialog({ choosePath })
      const choose = within(dialog).getByRole('button', {
        name: 'Choose folder…',
      })

      await user.click(choose)

      await waitFor(() => expect(choosePath).toHaveBeenCalledOnce())
      expect(choose).toHaveFocus()
      expect(addButton(dialog)).toBeEnabled()
      expect(within(dialog).getByRole('option', { name: 'apps' })).toBeVisible()
    })
  })

  describe('the keyboard', () => {
    it('can be used with the keyboard alone', async () => {
      serveBrowse({ '': ROOT, [MONOREPO]: monorepo() })
      serveRepositories([])
      const posted: unknown[] = []
      server.use(
        getAddRepositoryMockHandler(async ({ request }) => {
          posted.push(await request.json())
          return ADDED
        }),
      )
      const { dialog, user, router } = await openDialog()

      // Opening focuses the filter.
      const filter = within(dialog).getByRole('combobox', {
        name: 'Filter folders',
      })
      expect(filter).toHaveFocus()

      // Filter to the repository and open it with Enter.
      await user.keyboard('monorepo{Enter}')
      await waitFor(() =>
        expect(
          within(crumbs(dialog)).getByRole('link', { current: 'page' }),
        ).toHaveTextContent('mage-monorepo'),
      )
      await waitFor(() => expect(addButton(dialog)).toBeEnabled())

      // Ctrl+↑ goes to the parent (⌘↑ on a Mac), and Enter opens the first row again.
      serveBrowse({ '': ROOT, [HOME]: ROOT, [MONOREPO]: monorepo() })
      await user.keyboard('{Control>}{ArrowUp}{/Control}')
      await within(dialog).findByRole('option', { name: 'apps' })
      await user.keyboard('monorepo{Enter}')
      await waitFor(() =>
        expect(
          within(crumbs(dialog)).getByRole('link', { current: 'page' }),
        ).toHaveTextContent('mage-monorepo'),
      )
      await waitFor(() => expect(addButton(dialog)).toBeEnabled())

      // Ctrl+Enter presses Add.
      await user.keyboard('{Control>}{Enter}{/Control}')
      await waitFor(() =>
        expect(router.state.location.pathname).toBe(`/repos/${OPENED.id}`),
      )
      expect(posted).toEqual([{ path: MONOREPO }])
    })

    it('tabs from the filter to Choose folder…, Cancel and Add', async () => {
      serveBrowse({ '': ROOT })
      serveRepositories([])
      const choosePath = vi.fn<ChoosePath>().mockResolvedValue(null)
      const { dialog, user } = await openDialog({ choosePath })

      await user.tab()
      expect(
        within(dialog).getByRole('button', { name: 'Choose folder…' }),
      ).toHaveFocus()
      await user.tab()
      expect(
        within(dialog).getByRole('button', { name: 'Cancel' }),
      ).toHaveFocus()
      // Add is enabled on any folder, so Tab ends there.
      await user.tab()
      expect(addButton(dialog)).toHaveFocus()
    })

    it('keeps the footer in the order it is read: no visual reordering of the DOM', async () => {
      serveBrowse({ '': ROOT })
      serveRepositories([])
      const choosePath = vi.fn<ChoosePath>().mockResolvedValue(null)
      const { dialog } = await openDialog({ choosePath })

      const choose = within(dialog).getByRole('button', {
        name: 'Choose folder…',
      })
      const cancel = within(dialog).getByRole('button', { name: 'Cancel' })
      const add = addButton(dialog)
      const footer = choose.parentElement as HTMLElement
      const candidate = within(dialog).getByText(HOME)

      const follows = (a: Element, b: Element) =>
        Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING)
      expect(footer).toContainElement(cancel)
      expect(footer).toContainElement(add)
      expect(follows(choose, cancel)).toBe(true)
      expect(follows(cancel, add)).toBe(true)
      // The candidate line is read before the buttons that act on it.
      expect(follows(candidate, choose)).toBe(true)
      // CSS `order` would draw the buttons in another order than Tab walks them.
      for (const element of [choose, cancel, add, candidate]) {
        expect(element.className).not.toMatch(/(^|\s)(sm:)?order-/)
      }
    })

    it('returns focus to what opened it', async () => {
      serveBrowse({ '': ROOT })
      serveRepositories([])
      const { dialog, user } = await openDialog()
      expect(dialog).toBeVisible()

      await user.keyboard('{Escape}')

      await waitFor(() =>
        expect(
          screen.queryByRole('dialog', { name: 'Add repository' }),
        ).toBeNull(),
      )
      expect(screen.getByRole('button', { name: 'Open dialog' })).toHaveFocus()
    })
  })
})
