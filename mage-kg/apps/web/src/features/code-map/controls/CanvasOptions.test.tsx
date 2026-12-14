import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent, { PointerEventsCheckLevel } from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { TooltipProvider } from '@/components/ui/tooltip'
import { useLayoutStore } from '@/shared/layout/layoutStore'
import {
  codeMap,
  hiddenCounts,
  modNode,
  pkgNode,
  srcLayout,
} from '../projection/fixtures'
import type { CodeMapInput } from '../projection/types'
import { selectView, useCodeMapStore } from '../useCodeMapStore'
import { CanvasOptions, type CanvasOptionsProps } from './CanvasOptions'

const view = () => selectView(useCodeMapStore.getState(), 'repo')

/** The options as the header's menu holds them: the first group of its "…" menu. */
function renderMenu(props: Partial<CanvasOptionsProps> = {}) {
  const onLevelChange = vi.fn()
  const onReset = vi.fn()
  render(
    <TooltipProvider>
      <DropdownMenu>
        <DropdownMenuTrigger>Options</DropdownMenuTrigger>
        <DropdownMenuContent>
          <CanvasOptions
            repositoryId="repo"
            input={srcLayout}
            level="module"
            hidden={hiddenCounts()}
            onLevelChange={onLevelChange}
            onReset={onReset}
            viewReady
            {...props}
          />
        </DropdownMenuContent>
      </DropdownMenu>
    </TooltipProvider>,
  )
  // a submenu's popup is `pointer-events: none` while the pointer that opened it travels across
  const user = userEvent.setup({
    pointerEventsCheck: PointerEventsCheckLevel.Never,
  })
  return { onLevelChange, onReset, user }
}

async function openMenu(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole('button', { name: 'Options' }))
  return screen.findByRole('menu')
}

/** The Code layer's submenu, opened as the keyboard does (→ on the row): Level and the filters live
 * in it. A click that jumps from the row into the submenu is a pointer that left the row. */
async function openCode(user: ReturnType<typeof userEvent.setup>) {
  await openMenu(user)
  screen.getByRole('menuitem', { name: /^Code,/ }).focus()
  await user.keyboard('{ArrowRight}')
  return waitFor(() => {
    const menus = screen.getAllByRole('menu')
    expect(menus).toHaveLength(2)
    return menus[1] as HTMLElement
  })
}

describe('the canvas options', () => {
  it('puts the layers, and with them the level and the filters, out of reach until the saved view is read', async () => {
    const { user, onLevelChange } = renderMenu({ viewReady: false })
    await openMenu(user)

    for (const row of screen.getAllByRole('menuitem', {
      name: /^(Code|Structural model|Behavioral models|Quantitative models),/,
    })) {
      expect(row).toHaveAttribute('aria-disabled', 'true')
    }
    screen.getByRole('menuitem', { name: /^Code,/ }).focus()
    await user.keyboard('{ArrowRight}')
    expect(screen.getAllByRole('menu')).toHaveLength(1)
    expect(onLevelChange).not.toHaveBeenCalled()
    expect(useCodeMapStore.getState().views.repo).toBeUndefined()
  })

  it('lists each filter with its count', async () => {
    const { user } = renderMenu()

    const menu = await openCode(user)

    // the repository's three test modules, two third-party packages and one standard-library package
    const filter = (name: RegExp) =>
      within(menu).getByRole('menuitemcheckbox', { name })
    expect(filter(/^Test code/)).toHaveTextContent('3')
    expect(filter(/^Third-party packages/)).toHaveTextContent('2')
    expect(filter(/^Standard library/)).toHaveTextContent('1')
    // test code is hidden until asked for; the outside packages are shown
    expect(filter(/^Test code/)).toHaveAttribute('aria-checked', 'false')
    expect(filter(/^Third-party packages/)).toHaveAttribute(
      'aria-checked',
      'true',
    )
    expect(filter(/^Standard library/)).toHaveAttribute('aria-checked', 'true')
  })

  it('keeps a filter that covers nothing in the menu, disabled, with a zero', async () => {
    const noStdlib: CodeMapInput = codeMap(
      [pkgNode('py:pkg:p'), modNode('py:mod:p.a', 'py:pkg:p')],
      [],
    )
    const { user } = renderMenu({ input: noStdlib })

    const menu = await openCode(user)

    // the menu does not change shape from one repository to the next: Show code and the three
    // filters
    expect(within(menu).getAllByRole('menuitemcheckbox')).toHaveLength(4)
    const standardLibrary = within(menu).getByRole('menuitemcheckbox', {
      name: /^Standard library/,
    })
    expect(standardLibrary).toHaveAttribute('aria-disabled', 'true')
    expect(standardLibrary).toHaveTextContent('0')
  })

  it('shows test code from the menu, and leaves the menu open for the next filter', async () => {
    const { user } = renderMenu()
    const menu = await openCode(user)

    await user.click(
      within(menu).getByRole('menuitemcheckbox', { name: /^Test code/ }),
    )

    expect(view().showTests).toBe(true)
    expect(screen.getAllByRole('menu')).toHaveLength(2)
  })

  it('hides test code from the menu', async () => {
    useCodeMapStore.getState().setShowTests('repo', true)
    const { user } = renderMenu()
    const menu = await openCode(user)
    const tests = within(menu).getByRole('menuitemcheckbox', {
      name: /^Test code/,
    })
    expect(tests).toHaveAttribute('aria-checked', 'true')

    await user.click(tests)

    expect(view().showTests).toBe(false)
  })

  it('hides a kind of outside package, and shows it again', async () => {
    const { user } = renderMenu()
    const menu = await openCode(user)
    const stdlib = within(menu).getByRole('menuitemcheckbox', {
      name: /^Standard library/,
    })

    await user.click(stdlib)
    expect(view().hiddenKinds.has('stdlib')).toBe(true)
    expect(stdlib).toHaveAttribute('aria-checked', 'false')

    await user.click(stdlib)
    expect(view().hiddenKinds.has('stdlib')).toBe(false)
  })

  describe('the level', () => {
    it('offers Modules and Packages, with the current one chosen', async () => {
      const { user } = renderMenu({ level: 'package' })
      const menu = await openCode(user)

      expect(
        within(menu).getByRole('menuitemradio', { name: 'Modules' }),
      ).toHaveAttribute('aria-checked', 'false')
      expect(
        within(menu).getByRole('menuitemradio', { name: /^Packages/ }),
      ).toHaveAttribute('aria-checked', 'true')
    })

    it('switches the level, and leaves the menu open', async () => {
      const { user, onLevelChange } = renderMenu()
      const menu = await openCode(user)

      await user.click(
        within(menu).getByRole('menuitemradio', { name: /^Packages/ }),
      )

      expect(onLevelChange).toHaveBeenCalledExactlyOnceWith('package')
      expect(screen.getAllByRole('menu')).toHaveLength(2)
    })

    it('does not ask for the level that is already on', async () => {
      const { user, onLevelChange } = renderMenu()
      const menu = await openCode(user)

      await user.click(
        within(menu).getByRole('menuitemradio', { name: 'Modules' }),
      )

      expect(onLevelChange).not.toHaveBeenCalled()
    })

    it('says how many modules the Packages level folds away', async () => {
      const { user } = renderMenu({
        level: 'package',
        hidden: hiddenCounts({ level: 24 }),
      })
      const menu = await openCode(user)

      expect(
        within(menu).getByRole('menuitemradio', { name: /^Packages/ }),
      ).toHaveTextContent('24 folded')
    })

    it('says nothing is folded at the Modules level', async () => {
      const { user } = renderMenu({ hidden: hiddenCounts({ level: 24 }) })
      const menu = await openCode(user)

      expect(within(menu).queryByText(/folded/)).toBeNull()
    })
  })

  describe('the import edges the view does not draw', () => {
    it('counts them, in the plural', async () => {
      const { user } = renderMenu({ hidden: hiddenCounts({ edges: 4 }) })
      const menu = await openCode(user)

      expect(within(menu).getByText(/not drawn/)).toHaveTextContent(
        '4 import edges not drawn',
      )
    })

    it('counts one in the singular', async () => {
      const { user } = renderMenu({ hidden: hiddenCounts({ edges: 1 }) })
      const menu = await openCode(user)

      expect(within(menu).getByText(/not drawn/)).toHaveTextContent(
        '1 import edge not drawn',
      )
    })

    it('is the description of the Filters group, so a screen reader meets it', async () => {
      // text in a menu that is no item is out of reach of the arrow keys; a group's description is
      // read when focus enters the group
      const { user } = renderMenu({ hidden: hiddenCounts({ edges: 4 }) })
      const menu = await openCode(user)

      expect(
        within(menu).getByRole('group', { name: 'Filters' }),
      ).toHaveAccessibleDescription('4 import edges not drawn')
    })

    it('leaves the Filters group with no description when every edge is drawn', async () => {
      const { user } = renderMenu()
      const menu = await openCode(user)

      expect(
        within(menu).getByRole('group', { name: 'Filters' }),
      ).not.toHaveAccessibleDescription()
    })

    it('says nothing when every edge is drawn', async () => {
      const { user } = renderMenu()
      const menu = await openCode(user)

      expect(within(menu).queryByText(/not drawn/)).toBeNull()
    })
  })

  describe('the minimap', () => {
    it('is on until the user turns it off', async () => {
      const { user } = renderMenu()
      const menu = await openMenu(user)

      expect(
        within(menu).getByRole('menuitemcheckbox', { name: 'Minimap' }),
      ).toHaveAttribute('aria-checked', 'true')
    })

    it('turns off from the menu, and the choice is remembered', async () => {
      const { user } = renderMenu()
      const menu = await openMenu(user)

      await user.click(
        within(menu).getByRole('menuitemcheckbox', { name: 'Minimap' }),
      )

      expect(useLayoutStore.getState().minimapOpen).toBe(false)
      expect(
        within(screen.getByRole('menu')).getByRole('menuitemcheckbox', {
          name: 'Minimap',
        }),
      ).toHaveAttribute('aria-checked', 'false')
    })
  })

  describe('Snap to grid', () => {
    it('is on until the user turns it off, and says so with a check', async () => {
      const { user } = renderMenu()
      const menu = await openMenu(user)

      expect(
        within(menu).getByRole('menuitemcheckbox', { name: 'Snap to grid' }),
      ).toHaveAttribute('aria-checked', 'true')
    })

    it('turns off from the menu, which stays open, and the choice is remembered', async () => {
      const { user } = renderMenu()
      const menu = await openMenu(user)

      await user.click(
        within(menu).getByRole('menuitemcheckbox', { name: 'Snap to grid' }),
      )

      expect(useLayoutStore.getState().snapToGrid).toBe(false)
      expect(
        within(screen.getByRole('menu')).getByRole('menuitemcheckbox', {
          name: 'Snap to grid',
        }),
      ).toHaveAttribute('aria-checked', 'false')
    })
  })

  describe('Reset layout', () => {
    it('resets the layout and closes the menu', async () => {
      const { user, onReset } = renderMenu()
      const menu = await openMenu(user)

      await user.click(
        within(menu).getByRole('menuitem', { name: 'Reset layout' }),
      )

      expect(onReset).toHaveBeenCalledOnce()
      expect(screen.queryByRole('menu')).toBeNull()
    })

    it('cannot be asked while there is no layout to reset, and says so', async () => {
      const { user, onReset } = renderMenu({ canReset: false })
      const menu = await openMenu(user)
      const reset = within(menu).getByRole('menuitem', { name: 'Reset layout' })

      expect(reset).toHaveAttribute('aria-disabled', 'true')
      await user.click(reset)

      expect(onReset).not.toHaveBeenCalled()
    })

    describe('while a reset runs', () => {
      const running = () =>
        useCodeMapStore.setState({ resetting: new Set(['repo']) })

      it('says Resetting layout… and cannot be asked again', async () => {
        running()
        const { user, onReset } = renderMenu()
        const menu = await openMenu(user)

        const busy = within(menu).getByRole('menuitem', {
          name: 'Resetting layout…',
        })
        expect(busy).toHaveAttribute('aria-disabled', 'true')
        expect(
          within(menu).queryByRole('menuitem', { name: 'Reset layout' }),
        ).toBeNull()
        await user.click(busy)

        expect(onReset).not.toHaveBeenCalled()
      })

      it('draws a spinner that stops turning under reduced motion, and keeps its words', async () => {
        running()
        const { user } = renderMenu()
        const menu = await openMenu(user)

        const busy = within(menu).getByRole('menuitem', {
          name: 'Resetting layout…',
        })

        // a glyph with no name of its own: the words say the state
        const spinner = busy.querySelector('[data-slot="spinner"]')
        expect(spinner).toHaveAttribute('aria-hidden', 'true')
        expect(spinner).toHaveClass('motion-reduce:animate-none')
      })

      it('is for the repository that is resetting, not another’s', async () => {
        useCodeMapStore.setState({ resetting: new Set(['other']) })
        const { user } = renderMenu()
        const menu = await openMenu(user)

        expect(
          within(menu).getByRole('menuitem', { name: 'Reset layout' }),
        ).not.toHaveAttribute('aria-disabled', 'true')
      })
    })
  })

  describe('the group', () => {
    it('is the Canvas group: Snap to grid, Reset layout, the layers and the minimap', async () => {
      const { user } = renderMenu()
      const menu = await openMenu(user)

      const canvas = within(menu).getByRole('group', { name: 'Canvas' })
      for (const [role, name] of [
        ['menuitemcheckbox', 'Snap to grid'],
        ['menuitem', 'Reset layout'],
        ['menuitem', /^Code,/],
        ['menuitem', /^Structural model/],
        ['menuitem', /^Behavioral models,/],
        ['menuitem', /^Quantitative models,/],
        ['menuitemcheckbox', 'Minimap'],
      ] as const) {
        expect(within(canvas).getByRole(role, { name })).toBeVisible()
      }
    })

    it('the filters are no longer at the top level', async () => {
      const { user } = renderMenu()
      const menu = await openMenu(user)

      expect(within(menu).queryByRole('menuitemradio')).toBeNull()
      expect(
        within(menu).queryByRole('menuitemcheckbox', { name: /^Test code/ }),
      ).toBeNull()
    })

    it('keeps its level and its filters in groups of their own, under their own labels', async () => {
      const { user } = renderMenu()
      const submenu = await openCode(user)

      expect(
        within(submenu).getByRole('group', { name: 'Level' }),
      ).toBeVisible()
      expect(
        within(submenu).getByRole('group', { name: 'Filters' }),
      ).toBeVisible()
    })
  })

  describe('the layers', () => {
    it('Show code turns the code layer off, for this repository, and leaves the menu open', async () => {
      const { user } = renderMenu()
      const submenu = await openCode(user)

      await user.click(
        within(submenu).getByRole('menuitemcheckbox', { name: 'Show code' }),
      )

      expect(view().layers.code).toBe(false)
      expect(selectView(useCodeMapStore.getState(), 'other').layers.code).toBe(
        true,
      )
      expect(
        screen.getByRole('menuitem', { name: 'Code, 8 modules, not shown' }),
      ).toBeVisible()
    })

    it('keeps Code on offer for a map of packages alone, counting 0 modules', async () => {
      // a regular package's `__init__.py` is on the package node: the map is drawn, with no module
      const packagesOnly: CodeMapInput = codeMap([pkgNode('py:pkg:p')], [])
      const { user } = renderMenu({ input: packagesOnly })
      await openMenu(user)

      const code = screen.getByRole('menuitem', {
        name: 'Code, 0 modules, shown',
      })
      expect(code).not.toHaveAttribute('aria-disabled', 'true')
    })

    it('counts the code in modules', async () => {
      const { user } = renderMenu()
      await openMenu(user)

      expect(
        screen.getByRole('menuitem', { name: 'Code, 8 modules, shown' }),
      ).toBeVisible()
    })
  })
})
