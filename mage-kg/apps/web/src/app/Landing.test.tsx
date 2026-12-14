import { screen, within } from '@testing-library/react'
import { HttpResponse, http } from 'msw'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { folder, HOME, listing, serveBrowse } from '@/test/browse'
import { server } from '@/test/msw/server'
import { renderApp } from '@/test/renderApp'
import { repositoryFixture, serveRepositories } from '@/test/repositories'

const ROWS = ['Open the command palette', 'Toggle the sidebar']

function shortcutSheet() {
  return screen.getByRole('region', { name: 'Keyboard shortcuts' })
}

function keysOf(label: string) {
  const row = within(shortcutSheet())
    .getByText(label)
    .closest('[role="listitem"]')
  if (!(row instanceof HTMLElement)) throw new Error(`No row for ${label}`)
  return Array.from(row.querySelectorAll('kbd kbd')).map(
    (kbd) => kbd.textContent,
  )
}

// The landing page asks the engine for the repositories; a test that ended before the answer would
// abandon that request mid-flight.
async function renderLanding() {
  const view = await renderApp()
  await screen.findByText('No repositories yet')
  return view
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('Landing', () => {
  it('leads with the call to add a repository', async () => {
    await renderLanding()
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(
      'Add a repository to get started',
    )
    expect(
      screen.getByText(
        'MAGE indexes a local git repository into a code map and derives models you can read as layers on that map.',
      ),
    ).toBeInTheDocument()
  })

  it('names the product in the main region, which the off-canvas sidebar cannot', async () => {
    await renderLanding()
    expect(within(screen.getByRole('main')).getByText('MAGE')).toBeVisible()
  })

  it('Add repository opens the dialog', async () => {
    serveBrowse({ '': listing(HOME, [folder(HOME, 'apps')]) })
    const { user } = await renderLanding()
    const add = within(screen.getByRole('main')).getByRole('button', {
      name: 'Add repository',
    })
    expect(add).toBeEnabled()

    await user.click(add)

    expect(
      await screen.findByRole('dialog', { name: 'Add repository' }),
    ).toBeVisible()
  })

  it('says nothing about repositories while the list has not arrived', async () => {
    server.use(
      http.get('*/api/repositories', () => new Promise<never>(() => {})),
    )
    await renderApp()
    const main = within(screen.getByRole('main'))

    // The engine has not answered, so neither the first-run copy nor "open one" is true yet.
    expect(main.queryByText('Add a repository to get started')).toBeNull()
    expect(main.queryByText('Open a repository')).toBeNull()
    expect(main.queryByText(/MAGE indexes a local git repository/)).toBeNull()
    expect(main.queryByRole('button', { name: 'Add repository' })).toBeNull()
    expect(main.getByText('MAGE')).toBeVisible()
    expect(shortcutSheet()).toBeVisible()
  })

  it('has a level-one heading while the list has not arrived', async () => {
    server.use(
      http.get('*/api/repositories', () => new Promise<never>(() => {})),
    )
    await renderApp()

    expect(
      within(screen.getByRole('main')).getByRole('heading', { level: 1 }),
    ).toHaveTextContent('Loading repositories')
  })

  it('says it could not load the repositories, and tries again', async () => {
    server.use(http.get('*/api/repositories', () => HttpResponse.error()))
    const { user } = await renderApp()
    const main = within(screen.getByRole('main'))

    expect(
      await main.findByRole('heading', {
        level: 1,
        name: 'Could not load repositories',
      }),
    ).toBeVisible()
    expect(main.queryByText('Add a repository to get started')).toBeNull()
    expect(
      main.getByText('The engine did not answer. Try again in a moment.'),
    ).toBeVisible()

    serveRepositories([repositoryFixture()])
    await user.click(main.getByRole('button', { name: 'Try again' }))

    expect(
      await main.findByRole('heading', { level: 1, name: 'Open a repository' }),
    ).toBeVisible()
  })

  it('offers to open a repository once there are some', async () => {
    serveRepositories([repositoryFixture()])
    await renderApp()

    expect(
      await screen.findByRole('heading', {
        level: 1,
        name: 'Open a repository',
      }),
    ).toBeVisible()
    expect(
      screen.getByText('Choose one in the sidebar, or add another.'),
    ).toBeVisible()
    expect(
      within(screen.getByRole('main')).getByRole('button', {
        name: 'Add repository',
      }),
    ).toBeEnabled()
    expect(shortcutSheet()).toBeVisible()
  })

  it('lists the two keyboard shortcuts, none for an inspector or for resizing', async () => {
    await renderLanding()
    const rows = within(shortcutSheet()).getAllByRole('listitem')
    expect(rows.map((row) => row.textContent)).toEqual(
      ROWS.map((label) => expect.stringContaining(label)),
    )
  })

  it('shows macOS keys on a Mac', async () => {
    vi.spyOn(navigator, 'platform', 'get').mockReturnValue('MacIntel')
    await renderLanding()
    expect(keysOf('Open the command palette')).toEqual(['⌘', 'K'])
    expect(keysOf('Toggle the sidebar')).toEqual(['⌘', 'B'])
  })

  it('shows Ctrl elsewhere', async () => {
    vi.spyOn(navigator, 'platform', 'get').mockReturnValue('Linux x86_64')
    await renderLanding()
    expect(keysOf('Open the command palette')).toEqual(['Ctrl', 'K'])
    expect(keysOf('Toggle the sidebar')).toEqual(['Ctrl', 'B'])
  })
})
