import { renderHook, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http } from 'msw'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/tooltip'
import { CodeMapPane } from '@/features/code-map/CodeMapPane'
import { srcLayout } from '@/features/code-map/projection/fixtures'
import {
  selectView,
  useCodeMapStore,
} from '@/features/code-map/useCodeMapStore'
import { getGetCodeMapMockHandler } from '@/shared/api/generated/endpoints/trees/trees.msw'
import {
  ContextualCommandsProvider,
  useContextualCommands,
} from '@/shared/commands/contextual'
import type { CommandContext } from '@/shared/commands/registry'
import { useLayoutStore } from '@/shared/layout/layoutStore'
import { renderCodeMap } from '@/test/codeMap'
import { server } from '@/test/msw/server'
import { renderApp } from '@/test/renderApp'
import {
  codeMapFixture,
  indexedRepositoryFixture,
  serveRepositories,
} from '@/test/repositories'
import { appCommands } from './appCommands'
import { CommandPalette } from './CommandPalette'
import { useCommands } from './useCommands'

// The palette lists the app's own commands and whatever a mounted feature has registered: here the
// code map, which registers its commands while a map is on screen.

const ctx = {
  routeId: '/repos/$repoId',
  navigate: vi.fn(),
  setTheme: vi.fn(),
  toggleSidebar: vi.fn(),
  openAddRepository: vi.fn(),
  openPalette: vi.fn(),
} satisfies CommandContext

function ThePalette({
  open,
  onOpenChange,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const commands = useCommands()
  return (
    <CommandPalette
      open={open}
      onOpenChange={onOpenChange}
      commands={commands}
      ctx={ctx}
    />
  )
}

const controls = () => ({
  onLevelChange: vi.fn(),
})
const canvas = {
  repositoryId: 'repo',
  input: srcLayout,
  level: 'module' as const,
  selected: null,
  onSelect: vi.fn(),
}

/** The app's shell around a code map pane, and a button that opens the palette. */
function World({
  map = true,
  wanted = controls(),
}: {
  map?: boolean
  wanted?: ReturnType<typeof controls>
}) {
  const [open, setOpen] = useState(false)
  return (
    <TooltipProvider>
      <ContextualCommandsProvider base={appCommands}>
        <button type="button" onClick={() => setOpen(!open)}>
          Palette
        </button>
        <ThePalette open={open} onOpenChange={setOpen} />
        {map ? (
          <CodeMapPane
            canvas={{
              ...canvas,
              onLevelChange: wanted.onLevelChange,
            }}
          />
        ) : (
          <CodeMapPane />
        )}
      </ContextualCommandsProvider>
    </TooltipProvider>
  )
}

async function showPalette(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole('button', { name: 'Palette' }))
  return screen.findByRole('dialog', { name: 'Command palette' })
}

const CODE_MAP_COMMANDS = [
  'Show packages only',
  'Show test code',
  'Zoom to fit',
  'Zoom to 100%',
  'Switch to Pan',
  'Lock node positions',
  'Turn snap to grid off',
  'Reset the code map layout',
]

describe('the palette and the code map’s commands', () => {
  it('lists the app’s commands and, with a map on screen, the code map’s', async () => {
    const user = userEvent.setup()
    useCodeMapStore.getState().seed('repo', new Set(['dir:src']))
    renderCodeMap(<World />)
    await screen.findByRole('tree')

    const palette = await showPalette(user)

    await waitFor(() => {
      for (const title of CODE_MAP_COMMANDS) {
        expect(
          within(palette).getByRole('option', { name: new RegExp(title) }),
        ).toBeVisible()
      }
    })
    expect(
      within(palette).getByRole('option', { name: /Toggle sidebar/ }),
    ).toBeVisible()
    // in a group of their own, which the palette puts after View
    expect(within(palette).getByText('Code map')).toBeVisible()
  })

  it('offers the other pointer mode with its key: H for Pan in Select', async () => {
    const user = userEvent.setup()
    useCodeMapStore.getState().seed('repo', new Set(['dir:src']))
    renderCodeMap(<World />)
    await screen.findByRole('tree')

    const palette = await showPalette(user)

    const pan = await within(palette).findByRole('option', {
      name: /Switch to Pan/,
    })
    expect(pan).toHaveTextContent('H')
    expect(pan).toHaveAttribute('aria-keyshortcuts', 'H')
    expect(
      within(palette).queryByRole('option', { name: /Switch to Select/ }),
    ).toBeNull()
  })

  it('lists Zoom to fit and Zoom to 100% with Shift 1 and Shift 0', async () => {
    const user = userEvent.setup()
    useCodeMapStore.getState().seed('repo', new Set(['dir:src']))
    renderCodeMap(<World />)
    await screen.findByRole('tree')

    const palette = await showPalette(user)

    const fit = await within(palette).findByRole('option', {
      name: /Zoom to fit/,
    })
    const actual = within(palette).getByRole('option', { name: /Zoom to 100%/ })
    expect(fit).toHaveTextContent(/(⇧|Shift)1/)
    expect(actual).toHaveTextContent(/(⇧|Shift)0/)
  })

  it('lists no search: the code map has none for now', async () => {
    const user = userEvent.setup()
    useCodeMapStore.getState().seed('repo', new Set(['dir:src']))
    renderCodeMap(<World />)
    await screen.findByRole('tree')

    const palette = await showPalette(user)

    await within(palette).findByRole('option', { name: /Zoom to fit/ })
    expect(
      within(palette).queryByRole('option', { name: /Search the code map/ }),
    ).toBeNull()
  })

  it('does not list them with no map on screen', async () => {
    const user = userEvent.setup()
    renderCodeMap(<World map={false} />)

    const palette = await showPalette(user)

    expect(
      within(palette).getByRole('option', { name: /Toggle sidebar/ }),
    ).toBeVisible()
    for (const title of CODE_MAP_COMMANDS) {
      expect(
        within(palette).queryByRole('option', { name: new RegExp(title) }),
      ).toBeNull()
    }
    expect(within(palette).queryByText('Code map')).toBeNull()
  })

  it('stops listing them when the map goes', async () => {
    const user = userEvent.setup()
    useCodeMapStore.getState().seed('repo', new Set(['dir:src']))
    const view = renderCodeMap(<World />)
    await screen.findByRole('tree')

    view.rerender(<World map={false} />)

    const palette = await showPalette(user)
    expect(
      within(palette).queryByRole('option', {
        name: /Zoom to fit/,
      }),
    ).toBeNull()
  })

  it('switches the pointer to Pan from the palette', async () => {
    const user = userEvent.setup()
    useCodeMapStore.getState().seed('repo', new Set(['dir:src']))
    renderCodeMap(<World />)
    await screen.findByRole('tree')
    const palette = await showPalette(user)

    await user.click(
      await within(palette).findByRole('option', { name: /Switch to Pan/ }),
    )

    expect(useLayoutStore.getState().canvasMode).toBe('pan')
  })

  it('asks for the other level from the palette', async () => {
    const user = userEvent.setup()
    useCodeMapStore.getState().seed('repo', new Set(['dir:src']))
    const wanted = controls()
    renderCodeMap(<World wanted={wanted} />)
    await screen.findByRole('tree')
    const palette = await showPalette(user)

    await user.click(
      await within(palette).findByRole('option', {
        name: /Show packages only/,
      }),
    )

    expect(wanted.onLevelChange).toHaveBeenCalledWith('package')
  })

  it('shows test code from the palette, and then offers to hide it', async () => {
    const user = userEvent.setup()
    useCodeMapStore.getState().seed('repo', new Set(['dir:src']))
    renderCodeMap(<World />)
    await screen.findByRole('tree')
    const palette = await showPalette(user)
    await user.click(
      await within(palette).findByRole('option', { name: /Show test code/ }),
    )
    expect(selectView(useCodeMapStore.getState(), 'repo').showTests).toBe(true)
    await waitFor(() =>
      expect(
        screen.queryByRole('dialog', { name: 'Command palette' }),
      ).toBeNull(),
    )

    // the palette opens on the same shell again, and the title has changed with the state
    await user.click(screen.getByRole('button', { name: 'Palette' }))
    const again = await screen.findByRole('dialog', { name: 'Command palette' })

    expect(
      await within(again).findByRole('option', { name: /Hide test code/ }),
    ).toBeVisible()
    expect(
      within(again).queryByRole('option', { name: /Show test code/ }),
    ).toBeNull()
  })
})

describe('useCommands', () => {
  it('puts the app’s own commands first, then what is registered', async () => {
    function Feature() {
      useContextualCommands([
        {
          id: 'x.one',
          title: 'One',
          group: 'View',
          isAvailable: () => true,
          run: () => {},
        },
      ])
      return null
    }
    const { result } = renderHook(() => useCommands(), {
      wrapper: ({ children }) => (
        <ContextualCommandsProvider base={appCommands}>
          <Feature />
          {children}
        </ContextualCommandsProvider>
      ),
    })

    await waitFor(() =>
      expect(result.current.map((command) => command.id)).toEqual([
        ...appCommands.map((command) => command.id),
        'x.one',
      ]),
    )
  })

  it('is the app’s own commands without a provider', () => {
    const { result } = renderHook(() => useCommands())

    expect(result.current).toEqual(appCommands)
  })
})

describe('the palette in the app', () => {
  it('lists the commands of a mounted code map in the shell’s palette', async () => {
    serveRepositories([indexedRepositoryFixture({ id: 'shop', name: 'shop' })])
    server.use(getGetCodeMapMockHandler(codeMapFixture()))
    const { user } = await renderApp({ path: '/repos/shop' })
    await screen.findByRole('tree', { name: 'Code map' })

    await user.keyboard('{Control>}k{/Control}')

    const palette = await screen.findByRole('dialog', {
      name: 'Command palette',
    })
    await waitFor(() => {
      for (const title of CODE_MAP_COMMANDS) {
        expect(
          within(palette).getByRole('option', { name: new RegExp(title) }),
        ).toBeVisible()
      }
    })
    expect(within(palette).getByText('Code map')).toBeVisible()
  })

  it('lists none of them while the repository has no map', async () => {
    serveRepositories([indexedRepositoryFixture({ id: 'shop', name: 'shop' })])
    server.use(
      http.get('*/api/trees/:treeId/code-map', () => new Promise(() => {})),
    )
    const { user } = await renderApp({ path: '/repos/shop' })
    await screen.findByRole('status', { name: 'Loading the code map' })

    await user.keyboard('{Control>}k{/Control}')

    const palette = await screen.findByRole('dialog', {
      name: 'Command palette',
    })
    expect(
      within(palette).queryByRole('option', { name: /Zoom to fit/ }),
    ).toBeNull()
  })
})
