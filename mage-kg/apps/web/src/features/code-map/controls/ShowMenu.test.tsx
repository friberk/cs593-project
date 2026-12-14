import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent, { PointerEventsCheckLevel } from '@testing-library/user-event'
import { FlaskConicalIcon } from 'lucide-react'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { TooltipProvider } from '@/components/ui/tooltip'
import { DEFAULT_LAYERS, type LayerCounts, type Layers } from '../layers'
import { ShowMenu, type ShowMenuProps } from './ShowMenu'

const COUNTS: LayerCounts = {
  code: 9,
  codeHeld: true,
  structural: 3,
  behavioral: 0,
  quantitative: 0,
}

const FILTERS: ShowMenuProps['filters'] = [
  {
    name: 'Test code',
    glyph: <FlaskConicalIcon />,
    count: 3,
    on: false,
    set: () => {},
  },
]

/** The menu with its own layers, as the header's holds them in the store. */
function Harness(props: Partial<ShowMenuProps> & { first?: Layers }) {
  const { first = DEFAULT_LAYERS, ...rest } = props
  const [layers, setLayers] = useState(first)
  return (
    <TooltipProvider>
      <DropdownMenu>
        <DropdownMenuTrigger>Options</DropdownMenuTrigger>
        <DropdownMenuContent>
          <ShowMenu
            layers={layers}
            counts={COUNTS}
            onLayer={(layer, shown) =>
              setLayers((now) => ({ ...now, [layer]: shown }))
            }
            level="module"
            onLevelChange={() => {}}
            folded={0}
            filters={FILTERS}
            edgesNotDrawn={0}
            viewReady
            {...rest}
          />
        </DropdownMenuContent>
      </DropdownMenu>
    </TooltipProvider>
  )
}

// A submenu's popup stays `pointer-events: none` while the pointer that opened it is on its way
// across (Base UI's safe triangle), which user-event refuses to click through; no pointer travels
// in a test.
const pointer = () =>
  userEvent.setup({ pointerEventsCheck: PointerEventsCheckLevel.Never })

async function openMenu(
  props: Partial<ShowMenuProps> & { first?: Layers } = {},
) {
  const user = pointer()
  render(<Harness {...props} />)
  await user.click(screen.getByRole('button', { name: 'Options' }))
  await screen.findByRole('menu')
  return user
}

const row = (name: RegExp | string) => screen.getByRole('menuitem', { name })

/** Opens a layer's submenu by hovering its row, as a pointer does. */
async function hover(user: ReturnType<typeof userEvent.setup>, name: RegExp) {
  await user.hover(row(name))
  return waitFor(() => {
    const menus = screen.getAllByRole('menu')
    expect(menus).toHaveLength(2)
    return menus[1] as HTMLElement
  })
}

/** Opens a layer's submenu with the keyboard, which leaves the pointer out of it: a click that
 * jumps from the row to an item in the submenu is a pointer that left the row, and the submenu
 * (rightly) closes. */
async function openWithKeys(
  user: ReturnType<typeof userEvent.setup>,
  name: RegExp,
) {
  row(name).focus()
  await user.keyboard('{ArrowRight}')
  return waitFor(() => {
    const menus = screen.getAllByRole('menu')
    expect(menus).toHaveLength(2)
    return menus[1] as HTMLElement
  })
}

describe('the Show group', () => {
  it('lists Code, Structural model, Behavioral models and Quantitative models with their counts', async () => {
    await openMenu()

    const group = screen.getByRole('group', { name: 'Show' })
    expect(within(group).getAllByRole('menuitem')).toHaveLength(4)
    expect(row(/^Code,/)).toHaveTextContent('9')
    expect(row(/^Structural model/)).toHaveTextContent('3')
    expect(row(/^Behavioral models,/)).toHaveTextContent('0')
    expect(row(/^Quantitative models,/)).toHaveTextContent('0')
  })

  it('each layer row announces its state and count', async () => {
    await openMenu({
      first: { ...DEFAULT_LAYERS, structural: false },
    })

    expect(row('Code, 9 modules, shown')).toBeVisible()
    expect(
      row('Structural model · Components, 3 components, not shown'),
    ).toBeVisible()
    expect(row('Behavioral models, 0 models')).toBeVisible()
    expect(row('Quantitative models, 0 models')).toBeVisible()
  })

  it('each layer row’s name begins with the text it shows (WCAG 2.5.3, Label in Name)', async () => {
    await openMenu({ first: { ...DEFAULT_LAYERS, structural: false } })

    // axe's `label-content-name-mismatch` reads the row's visible text (the label and the count, run
    // together as the DOM has them) and wants its words, in order, in the accessible name
    const words = (text: string) =>
      text
        .toLowerCase()
        .replace(/[^\p{L}\p{N}]+/gu, ' ')
        .trim()
    const group = screen.getByRole('group', { name: 'Show' })
    for (const item of within(group).getAllByRole('menuitem')) {
      const shown = words(item.textContent ?? '')
      const name = words(item.getAttribute('aria-label') ?? '')
      expect(name.startsWith(shown), `"${name}" begins with "${shown}"`).toBe(
        true,
      )
    }
  })

  it('says one module in the singular', async () => {
    const user = pointer()
    render(<Harness counts={{ ...COUNTS, code: 1, structural: 1 }} />)
    await user.click(screen.getByRole('button', { name: 'Options' }))
    await screen.findByRole('menu')

    expect(row('Code, 1 module, shown')).toBeVisible()
    expect(
      row('Structural model · Components, 1 component, shown'),
    ).toBeVisible()
  })

  it('names the grouping beside the structural model', async () => {
    await openMenu()

    expect(row(/^Structural model/)).toHaveTextContent('Components')
  })

  it('Structural model is disabled with 0 before a model exists', async () => {
    const user = await openMenu({ counts: { ...COUNTS, structural: 0 } })
    const structural = row('Structural model · Components, 0 components')

    expect(structural).toHaveAttribute('aria-disabled', 'true')
    await user.hover(structural)
    expect(screen.getAllByRole('menu')).toHaveLength(1)
  })

  it('Behavioral and Quantitative models are disabled with 0', async () => {
    const user = await openMenu()

    for (const name of [
      'Behavioral models, 0 models',
      'Quantitative models, 0 models',
    ]) {
      expect(row(name)).toHaveAttribute('aria-disabled', 'true')
      await user.hover(row(name))
    }
    expect(screen.getAllByRole('menu')).toHaveLength(1)
  })

  it('offers no submenu on a layer with nothing in it: no popup role and no chevron, and its column kept', async () => {
    const user = await openMenu()
    const chevron = (name: string | RegExp) =>
      row(name).querySelector('svg.lucide-chevron-right')

    for (const name of [
      'Behavioral models, 0 models',
      'Quantitative models, 0 models',
    ]) {
      const empty = row(name)
      expect(empty).toHaveAttribute('aria-disabled', 'true')
      expect(empty).not.toHaveAttribute('aria-haspopup')
      expect(chevron(name)).toBeNull()
      await user.hover(empty)
    }
    expect(screen.getAllByRole('menu')).toHaveLength(1)
    // the layers that hold something open a submenu, and say so
    for (const name of [/^Code,/, /^Structural model/]) {
      expect(row(name)).toHaveAttribute('aria-haspopup', 'menu')
      expect(chevron(name)).not.toBeNull()
    }
    // the empty row keeps the room of the chevron: a blank of its size, so the counts and ticks of
    // every row line up (the component tests load no CSS, so the size is the class)
    expect(row('Behavioral models, 0 models').lastElementChild).toHaveClass(
      'size-3.5',
    )
  })

  it('keeps a layer that waits for the saved view a submenu, disabled, with its chevron', async () => {
    await openMenu({ viewReady: false })

    const code = row(/^Code,/)
    expect(code).toHaveAttribute('aria-disabled', 'true')
    expect(code).toHaveAttribute('aria-haspopup', 'menu')
    expect(code.querySelector('svg.lucide-chevron-right')).not.toBeNull()
  })

  it('keeps Code on offer in a map of packages alone, which has no module to count', async () => {
    // a regular package's `__init__.py` is on the package node: the map is drawn with 0 modules
    const user = await openMenu({ counts: { ...COUNTS, code: 0 } })

    const code = row('Code, 0 modules, shown')
    expect(code).not.toHaveAttribute('aria-disabled', 'true')
    await user.hover(code)
    await waitFor(() => expect(screen.getAllByRole('menu')).toHaveLength(2))
  })

  it('disables Code, with a zero, when the map has no package and no module', async () => {
    await openMenu({ counts: { ...COUNTS, code: 0, codeHeld: false } })

    expect(row('Code, 0 modules')).toHaveAttribute('aria-disabled', 'true')
  })

  it('puts every layer out of reach until the saved view is read', async () => {
    const user = await openMenu({ viewReady: false })

    await user.hover(row(/^Code,/))
    expect(screen.getAllByRole('menu')).toHaveLength(1)
    expect(row(/^Code,/)).toHaveAttribute('aria-disabled', 'true')
  })
})

describe('Code ›', () => {
  it('submenus open on hover', async () => {
    const user = await openMenu()

    const submenu = await hover(user, /^Code,/)

    expect(
      within(submenu).getByRole('menuitemcheckbox', { name: 'Show code' }),
    ).toBeVisible()
  })

  it('holds Show code, Level and the filters', async () => {
    const user = await openMenu({ level: 'package', folded: 24 })
    const submenu = await hover(user, /^Code,/)

    expect(
      within(submenu).getByRole('menuitemcheckbox', { name: 'Show code' }),
    ).toHaveAttribute('aria-checked', 'true')
    expect(
      within(submenu).getByRole('menuitemradio', { name: 'Modules' }),
    ).toHaveAttribute('aria-checked', 'false')
    expect(
      within(submenu).getByRole('menuitemradio', { name: /^Packages/ }),
    ).toHaveAttribute('aria-checked', 'true')
    expect(
      within(submenu).getByRole('menuitemcheckbox', { name: /^Test code/ }),
    ).toHaveTextContent('3')
    expect(within(submenu).getByRole('group', { name: 'Level' })).toBeVisible()
    expect(
      within(submenu).getByRole('group', { name: 'Filters' }),
    ).toBeVisible()
  })

  it('the filters are no longer at the top level', async () => {
    await openMenu()

    const top = screen.getByRole('menu')
    expect(within(top).queryByRole('menuitemcheckbox')).toBeNull()
    expect(within(top).queryByRole('menuitemradio')).toBeNull()
  })

  it('Show code toggles the code layer and the row announces it', async () => {
    const user = await openMenu()
    const submenu = await openWithKeys(user, /^Code,/)

    await user.click(
      within(submenu).getByRole('menuitemcheckbox', { name: 'Show code' }),
    )

    expect(row('Code, 9 modules, not shown')).toBeVisible()
    expect(
      within(screen.getAllByRole('menu')[1] as HTMLElement).getByRole(
        'menuitemcheckbox',
        { name: 'Show code' },
      ),
    ).toHaveAttribute('aria-checked', 'false')
  })

  it('reports the layer it toggles', async () => {
    const onLayer = vi.fn()
    const user = await openMenu({ onLayer })
    const submenu = await openWithKeys(user, /^Code,/)

    await user.click(
      within(submenu).getByRole('menuitemcheckbox', { name: 'Show code' }),
    )

    expect(onLayer).toHaveBeenCalledExactlyOnceWith('code', false)
  })

  it('keeps the level’s change and says how many modules Packages folds', async () => {
    const onLevelChange = vi.fn()
    const user = await openMenu({ onLevelChange, level: 'package', folded: 24 })
    const submenu = await openWithKeys(user, /^Code,/)

    expect(
      within(submenu).getByRole('menuitemradio', { name: /^Packages/ }),
    ).toHaveTextContent('24 folded')
    await user.click(
      within(submenu).getByRole('menuitemradio', { name: 'Modules' }),
    )
    expect(onLevelChange).toHaveBeenCalledExactlyOnceWith('module')
  })

  it('counts the import edges not drawn under the filters', async () => {
    const user = await openMenu({ edgesNotDrawn: 4 })
    const submenu = await hover(user, /^Code,/)

    expect(
      within(submenu).getByRole('group', { name: 'Filters' }),
    ).toHaveAccessibleDescription('4 import edges not drawn')
  })
})

describe('the Code submenu before the saved view is read', () => {
  it('has its items disabled', async () => {
    const user = pointer()
    const { rerender } = render(<Harness />)
    await user.click(screen.getByRole('button', { name: 'Options' }))
    await screen.findByRole('menu')
    // the menu is open on a repository whose saved view is not read (a switch to another)
    const submenu = await openWithKeys(user, /^Code,/)

    rerender(<Harness viewReady={false} />)

    for (const item of [
      within(submenu).getByRole('menuitemcheckbox', { name: 'Show code' }),
      within(submenu).getByRole('menuitemradio', { name: 'Modules' }),
      within(submenu).getByRole('menuitemradio', { name: 'Packages' }),
    ]) {
      expect(item).toHaveAttribute('aria-disabled', 'true')
    }
  })
})

describe('Structural model ›', () => {
  it('offers Show structural model and Components as a radio', async () => {
    const user = await openMenu()
    const submenu = await hover(user, /^Structural model/)

    expect(
      within(submenu).getByRole('menuitemcheckbox', {
        name: 'Show structural model',
      }),
    ).toHaveAttribute('aria-checked', 'true')
    expect(
      within(submenu).getByRole('menuitemradio', { name: 'Components' }),
    ).toHaveAttribute('aria-checked', 'true')
  })
})

describe('the submenus by keyboard', () => {
  it('submenus open with ArrowRight and close with ArrowLeft and Escape, keeping focus', async () => {
    const user = await openMenu()
    const code = row(/^Code,/)
    code.focus()
    expect(code).toHaveFocus()

    // → opens the submenu and moves focus to its first item
    await user.keyboard('{ArrowRight}')
    const showCode = await screen.findByRole('menuitemcheckbox', {
      name: 'Show code',
    })
    await waitFor(() => expect(showCode).toHaveFocus())

    // ← closes it, and focus is back on the row that opened it
    await user.keyboard('{ArrowLeft}')
    await waitFor(() => expect(screen.getAllByRole('menu')).toHaveLength(1))
    expect(row(/^Code,/)).toHaveFocus()

    // → again, then Escape closes the submenu only
    await user.keyboard('{ArrowRight}')
    await screen.findByRole('menuitemcheckbox', { name: 'Show code' })
    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.getAllByRole('menu')).toHaveLength(1))
    expect(row(/^Code,/)).toHaveFocus()
  })

  it('opens Structural model with Enter too', async () => {
    const user = await openMenu()
    row(/^Structural model/).focus()

    await user.keyboard('{Enter}')

    expect(
      await screen.findByRole('menuitemcheckbox', {
        name: 'Show structural model',
      }),
    ).toBeVisible()
  })
})
