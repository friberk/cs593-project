import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { folder, HOME, listing, serveBrowse } from '@/test/browse'
import { renderApp } from '@/test/renderApp'
import {
  repositoryFixture,
  runFixture,
  serveRepositories,
} from '@/test/repositories'

// The workspace needs a repository the engine knows.
const WORKSPACE = repositoryFixture({ id: 'repo_x', name: 'x' })

async function renderWorkspaceApp() {
  serveRepositories([WORKSPACE])
  const view = await renderApp({ path: `/repos/${WORKSPACE.id}` })
  await screen.findByRole('heading', { level: 1, name: WORKSPACE.name })
  return view
}

const MOD_K = '{Control>}k{/Control}'

function palette() {
  return screen.getByRole('dialog', { name: 'Command palette' })
}

function queryPalette() {
  return screen.queryByRole('dialog', { name: 'Command palette' })
}

function input() {
  return within(palette()).getByRole('combobox', { name: 'Search commands' })
}

function option(name: string | RegExp) {
  return within(palette()).getByRole('option', { name })
}

function queryOption(name: string | RegExp) {
  return within(palette()).queryByRole('option', { name })
}

async function closed() {
  await waitFor(() => expect(queryPalette()).not.toBeInTheDocument())
}

describe('CommandPalette', () => {
  it('is not on the page until it is opened', async () => {
    await renderApp()
    expect(queryPalette()).not.toBeInTheDocument()
    expect(
      screen.queryByRole('heading', { name: 'Command palette' }),
    ).not.toBeInTheDocument()
  })

  it('names its input, which also shows the placeholder', async () => {
    const { user } = await renderApp()
    await user.keyboard(MOD_K)
    await screen.findByRole('dialog', { name: 'Command palette' })

    expect(input()).toHaveAccessibleName('Search commands')
    expect(input()).toHaveAttribute('placeholder', 'Type a command or search…')
  })

  it('opens on Mod+K with the input focused', async () => {
    const { user } = await renderApp()
    await user.keyboard(MOD_K)

    expect(
      await screen.findByRole('dialog', { name: 'Command palette' }),
    ).toBeVisible()
    await waitFor(() => expect(input()).toHaveFocus())
  })

  it('has the input focused as soon as it renders, so the first keys are typed into it', async () => {
    await renderApp()
    // No waiting: a key typed right after Mod+K must not land on the page behind the palette.
    fireEvent.keyDown(document.body, { key: 'k', ctrlKey: true })
    expect(
      screen.getByRole('combobox', { name: 'Search commands' }),
    ).toHaveFocus()
  })

  it('opens from the sidebar Search item', async () => {
    const { user } = await renderApp()
    await user.click(screen.getByRole('button', { name: 'Search' }))

    expect(
      await screen.findByRole('dialog', { name: 'Command palette' }),
    ).toBeVisible()
    await waitFor(() => expect(input()).toHaveFocus())
  })

  it('closes on Mod+K when it is open, even with the input focused', async () => {
    const { user } = await renderApp()
    await user.keyboard(MOD_K)
    await screen.findByRole('dialog', { name: 'Command palette' })
    await waitFor(() => expect(input()).toHaveFocus())

    await user.keyboard(MOD_K)
    await closed()
  })

  it('does not offer Rescan or Stop scan while models are being derived', async () => {
    serveRepositories([
      {
        ...WORKSPACE,
        last_run: runFixture({ kind: 'derive', status: 'running' }),
      },
    ])
    const { user } = await renderApp({ path: `/repos/${WORKSPACE.id}` })
    await screen.findByRole('heading', { level: 1, name: WORKSPACE.name })
    await user.keyboard(MOD_K)
    await screen.findByRole('dialog', { name: 'Command palette' })

    expect(
      within(palette()).queryByRole('option', { name: 'Rescan repository' }),
    ).toBeNull()
    expect(
      within(palette()).queryByRole('option', { name: 'Stop scan' }),
    ).toBeNull()
  })

  it('lists the available commands in their groups', async () => {
    const { user } = await renderWorkspaceApp()
    await user.keyboard(MOD_K)
    await screen.findByRole('dialog', { name: 'Command palette' })

    const groups: Record<string, string[]> = {
      Navigation: ['Go to home'],
      View: ['Toggle sidebar'],
      Theme: ['Theme: Light', 'Theme: Dark', 'Theme: System'],
      Repository: ['Add repository', 'Rescan repository'],
    }
    for (const [heading, titles] of Object.entries(groups)) {
      const group = within(palette()).getByRole('group', { name: heading })
      expect(
        within(group)
          .getAllByRole('option')
          .map((item) => item.textContent),
      ).toEqual(titles.map((title) => expect.stringContaining(title)))
    }
  })

  it('does not list the command that opens the palette', async () => {
    const { user } = await renderApp()
    await user.keyboard(MOD_K)
    await screen.findByRole('dialog', { name: 'Command palette' })
    expect(queryOption(/command palette/i)).not.toBeInTheDocument()
  })

  it('applies a theme typed into it with Enter, and closes', async () => {
    const { user } = await renderApp()
    await user.keyboard(MOD_K)
    await screen.findByRole('dialog', { name: 'Command palette' })

    await user.keyboard('dark')
    await user.keyboard('{Enter}')

    expect(document.documentElement).toHaveClass('dark')
    await closed()
  })

  it('runs a command that is clicked', async () => {
    const { user } = await renderApp()
    await user.click(screen.getByRole('button', { name: 'Search' }))
    await screen.findByRole('dialog', { name: 'Command palette' })

    await user.click(option('Theme: Dark'))

    expect(document.documentElement).toHaveClass('dark')
    await closed()
  })

  it('toggles the sidebar once', async () => {
    const { user } = await renderApp()
    const rail = document.querySelector('[data-slot="sidebar"]')
    await user.keyboard(MOD_K)
    await screen.findByRole('dialog', { name: 'Command palette' })

    await user.click(option(/Toggle sidebar/))

    expect(rail).toHaveAttribute('data-state', 'collapsed')
    await closed()
  })

  it('goes home from the workspace', async () => {
    const { router, user } = await renderWorkspaceApp()
    await user.keyboard(MOD_K)
    await screen.findByRole('dialog', { name: 'Command palette' })

    await user.click(option('Go to home'))

    await waitFor(() => expect(router.state.location.pathname).toBe('/'))
    await closed()
  })

  it('Add repository opens the dialog', async () => {
    serveBrowse({ '': listing(HOME, [folder(HOME, 'apps')]) })
    const { user } = await renderApp()
    await user.keyboard(MOD_K)
    await screen.findByRole('dialog', { name: 'Command palette' })

    const add = option('Add repository')
    expect(add).not.toHaveAttribute('aria-disabled', 'true')
    await user.click(add)

    const dialog = await screen.findByRole('dialog', { name: 'Add repository' })
    await closed()
    await within(dialog).findByRole('option', { name: 'apps' })
    await waitFor(() =>
      expect(
        within(dialog).getByRole('combobox', { name: 'Filter folders' }),
      ).toHaveFocus(),
    )
  })

  it('does not open over the add dialog', async () => {
    serveBrowse({ '': listing(HOME, [folder(HOME, 'apps')]) })
    const { user } = await renderApp()
    await user.click(
      within(screen.getByRole('navigation', { name: 'Main' })).getByRole(
        'button',
        { name: 'Add repository' },
      ),
    )
    const dialog = await screen.findByRole('dialog', { name: 'Add repository' })
    await within(dialog).findByRole('option', { name: 'apps' })

    await user.keyboard(MOD_K)

    expect(queryPalette()).not.toBeInTheDocument()
    expect(dialog).toBeVisible()
  })

  it('offers no inspector command in the workspace: the details card follows the selection', async () => {
    const { user } = await renderWorkspaceApp()
    await user.keyboard(MOD_K)
    await screen.findByRole('dialog', { name: 'Command palette' })

    expect(queryOption(/inspector/i)).not.toBeInTheDocument()
  })

  it('says when nothing matches', async () => {
    const { user } = await renderApp()
    await user.keyboard(MOD_K)
    await screen.findByRole('dialog', { name: 'Command palette' })

    await user.keyboard('zzzz')

    expect(
      await within(palette()).findByText('No matching commands'),
    ).toBeVisible()
    expect(within(palette()).queryAllByRole('option')).toHaveLength(0)
  })

  it('lists only commands whose words start with what was typed', async () => {
    const { router, user } = await renderWorkspaceApp()
    await user.keyboard(MOD_K)
    await screen.findByRole('dialog', { name: 'Command palette' })

    await user.keyboard('add')

    expect(
      within(palette())
        .getAllByRole('option')
        .map((item) => item.textContent),
    ).toEqual([expect.stringContaining('Add repository')])

    // Enter runs the one match, which opens the dialog and stays on the page.
    serveBrowse({ '': listing(HOME, [folder(HOME, 'apps')]) })
    await user.keyboard('{Enter}')
    expect(
      await screen.findByRole('dialog', { name: 'Add repository' }),
    ).toBeVisible()
    expect(router.state.location.pathname).toBe(`/repos/${WORKSPACE.id}`)
  })

  it('finds a command by one of its keywords', async () => {
    const { user } = await renderApp()
    await user.keyboard(MOD_K)
    await screen.findByRole('dialog', { name: 'Command palette' })

    await user.keyboard('appearance')

    expect(within(palette()).getAllByRole('option')).toHaveLength(3)
  })

  it('starts empty each time it opens', async () => {
    const { user } = await renderApp()
    await user.keyboard(MOD_K)
    await screen.findByRole('dialog', { name: 'Command palette' })
    await user.keyboard('zzzz')
    await user.keyboard('{Escape}')
    await closed()

    await user.keyboard(MOD_K)
    await screen.findByRole('dialog', { name: 'Command palette' })
    expect(input()).toHaveValue('')
    expect(within(palette()).getAllByRole('option').length).toBeGreaterThan(0)
  })

  it('closes on Escape and returns focus to where it was', async () => {
    const { user } = await renderApp()
    const search = screen.getByRole('button', { name: 'Search' })
    act(() => search.focus())

    await user.keyboard(MOD_K)
    await screen.findByRole('dialog', { name: 'Command palette' })
    await waitFor(() => expect(input()).toHaveFocus())
    await user.keyboard('{Escape}')

    await closed()
    expect(search).toHaveFocus()
  })
})
