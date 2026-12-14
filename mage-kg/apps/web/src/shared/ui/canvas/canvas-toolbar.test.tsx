import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { ReactFlow, ReactFlowProvider, useStoreApi } from '@xyflow/react'
import { MaximizeIcon } from 'lucide-react'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/tooltip'
import {
  ariaKeyShortcut,
  detectPlatform,
  shortcutText,
} from '@/shared/commands/registry'
import type { CanvasMode } from '@/shared/layout/layoutStore'
import { setMediaFeatures } from '@/test/matchMedia'
import {
  CanvasLockToggle,
  CanvasModeToggle,
  CanvasToolbar,
  CanvasToolbarButton,
  CanvasToolbarGroup,
  CanvasToolbarSeparator,
  ZoomControls,
} from './canvas-toolbar'
import { ZOOM_SHORTCUTS } from './canvasModes'

/** React Flow keeps the zoom in its store; the probe reads it back for a test. */
let zoomNow: () => number = () => 1
function ZoomProbe() {
  const store = useStoreApi()
  zoomNow = () => store.getState().transform[2]
  return null
}

/** The mode and the lock are the page's to keep; a test keeps them as the page does. */
function Instruments({ onFit }: { onFit: () => void }) {
  const [mode, setMode] = useState<CanvasMode>('select')
  const [locked, setLocked] = useState(false)
  return (
    <CanvasToolbar aria-label="Canvas controls">
      <CanvasModeToggle value={mode} onValueChange={setMode} />
      <CanvasToolbarSeparator />
      <CanvasToolbarGroup>
        <ZoomControls
          onFit={onFit}
          fitShortcut={ZOOM_SHORTCUTS.fit}
          actualShortcut={ZOOM_SHORTCUTS.actual}
        />
      </CanvasToolbarGroup>
      <CanvasToolbarSeparator />
      <CanvasLockToggle locked={locked} onLockedChange={setLocked} />
    </CanvasToolbar>
  )
}

function renderToolbar(
  toolbar: Partial<Parameters<typeof ZoomControls>[0]> & {
    onFit?: () => void
  } = {},
) {
  // d3 cannot animate in jsdom (a pane with no size), and the animation is what reduced motion
  // turns off
  setMediaFeatures({ prefersReducedMotion: true })
  const onFit = toolbar.onFit ?? vi.fn()
  render(
    <TooltipProvider>
      <ReactFlowProvider>
        <ReactFlow nodes={[]} edges={[]}>
          <ZoomProbe />
          {toolbar.presets === undefined ? (
            <Instruments onFit={onFit} />
          ) : (
            <CanvasToolbar aria-label="Canvas controls">
              <ZoomControls onFit={onFit} presets={toolbar.presets} />
            </CanvasToolbar>
          )}
        </ReactFlow>
      </ReactFlowProvider>
    </TooltipProvider>,
  )
  return { onFit, user: userEvent.setup() }
}

describe('CanvasToolbar', () => {
  it('names the toolbar and each button', () => {
    renderToolbar()

    const toolbar = screen.getByRole('toolbar', { name: 'Canvas controls' })
    const names = within(toolbar)
      .getAllByRole('button')
      .map((button) => button.getAttribute('aria-label'))
    expect(names).toEqual([
      'Select',
      'Pan',
      'Zoom out',
      'Zoom: 100%',
      'Zoom in',
      'Lock node positions',
    ])
  })

  it('shows a button’s shortcut in its tooltip', async () => {
    const { user } = renderToolbar()

    await user.hover(screen.getByRole('button', { name: 'Zoom in' }))

    // a Base UI tooltip has no role, so find it by the keycap it carries
    const key = await screen.findByText('+')
    expect(key.closest('[data-slot="tooltip-content"]')).toHaveTextContent(
      'Zoom in',
    )
  })

  it('is a React Flow panel, so the canvas treats it as an obstacle', () => {
    renderToolbar()

    expect(
      screen.getByRole('toolbar').closest('.react-flow__panel'),
    ).not.toBeNull()
  })

  it('names the zoom percentage in its tooltip', async () => {
    const { user } = renderToolbar()

    await user.hover(screen.getByRole('button', { name: 'Zoom: 100%' }))

    // the button's name is an attribute, so the only text of that name is the tooltip's
    expect(await screen.findByText('Zoom: 100%')).toBeVisible()
  })

  it('keeps one tab stop and moves between buttons with the arrow keys', async () => {
    const { user } = renderToolbar()
    const select = screen.getByRole('button', { name: 'Select' })

    await user.tab()
    expect(select).toHaveFocus()
    await user.keyboard('{ArrowRight}')
    expect(screen.getByRole('button', { name: 'Pan' })).toHaveFocus()
    await user.keyboard('{ArrowRight}')
    expect(screen.getByRole('button', { name: 'Zoom out' })).toHaveFocus()

    // the whole toolbar is one tab stop: Tab leaves it
    await user.tab()
    expect(screen.getByRole('toolbar')).not.toContainElement(
      document.activeElement as HTMLElement,
    )
  })

  it('opens a menu from inside the toolbar and returns focus to its trigger', async () => {
    const { user } = renderToolbar()
    const trigger = screen.getByRole('button', { name: /^Zoom: / })

    await user.click(trigger)
    const menu = await screen.findByRole('menu')
    expect(
      within(menu).getByRole('menuitem', { name: 'Zoom to fit' }),
    ).toBeVisible()

    await user.keyboard('{Escape}')
    expect(screen.queryByRole('menu')).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()
  })

  describe('the zoom', () => {
    it('is plain digits in the interface font, not monospace', () => {
      renderToolbar()

      const zoom = screen.getByRole('button', { name: /^Zoom: / })
      expect(zoom).toHaveClass('tabular-nums')
      expect(zoom).not.toHaveClass('font-mono')
    })
  })

  describe('the zoom menu', () => {
    async function openZoomMenu(user: ReturnType<typeof userEvent.setup>) {
      await user.click(screen.getByRole('button', { name: /^Zoom: / }))
      return screen.findByRole('menu')
    }

    it('offers Zoom to fit first, then the presets it is given', async () => {
      const { user } = renderToolbar({ presets: [0.5, 1, 2] })

      const menu = await openZoomMenu(user)

      const [fit, ...presets] = within(menu).getAllByRole('menuitem')
      expect(fit).toHaveTextContent(/^Zoom to fit/)
      expect(presets.map((item) => item.textContent)).toEqual([
        'Zoom to 50%',
        expect.stringMatching(/^Zoom to 100%/),
        'Zoom to 200%',
      ])
    })

    it('separates Zoom to fit from the presets with a hairline', async () => {
      const { user } = renderToolbar()

      const menu = await openZoomMenu(user)

      const items = within(menu).getAllByRole('menuitem')
      const separator = within(menu).getByRole('separator')
      expect(
        items[0]?.compareDocumentPosition(separator) &
          Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy()
      expect(
        separator.compareDocumentPosition(items[1] as HTMLElement) &
          Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy()
    })

    // The requirement changed (round 1 of review): ReUI's menu shows its keys as plain muted text at the
    // item's end (`⇧1`), not as keycap chips, which were heavier than the menu's own words.
    it('shows Shift 1 on Zoom to fit and Shift 0 on Zoom to 100% as plain text at the item’s end, and nothing on the others', async () => {
      const { user } = renderToolbar()

      const menu = await openZoomMenu(user)

      const [fit, fifty, hundred, twoHundred] =
        within(menu).getAllByRole('menuitem')
      const shortcut = (item: HTMLElement | undefined) =>
        item?.querySelector('[data-slot="dropdown-menu-shortcut"]')
      // the text is the registered shortcut's own, so it cannot drift from the key that does it
      expect(shortcut(fit)?.textContent).toBe(
        shortcutText(ZOOM_SHORTCUTS.fit, detectPlatform()),
      )
      expect(shortcut(hundred)?.textContent).toBe(
        shortcutText(ZOOM_SHORTCUTS.actual, detectPlatform()),
      )
      expect(shortcut(fit)?.textContent).toMatch(/^(⇧1|Shift\+1)$/)
      expect(shortcut(hundred)?.textContent).toMatch(/^(⇧0|Shift\+0)$/)
      expect(shortcut(fifty)).toBeNull()
      expect(shortcut(twoHundred)).toBeNull()
      // plain text: no keycap chips in the menu
      expect(menu.querySelector('[data-slot="kbd"]')).toBeNull()
    })

    // As the palette and the pill's buttons do: the key is told as `aria-keyshortcuts` and its text
    // is hidden from the name, so a screen reader hears `Zoom to fit`, not `Zoom to fit⇧1`
    it('names Zoom to fit and Zoom to 100% without their keys, and tells the keys as shortcuts', async () => {
      const { user } = renderToolbar()

      const menu = await openZoomMenu(user)

      const fit = within(menu).getByRole('menuitem', { name: 'Zoom to fit' })
      const hundred = within(menu).getByRole('menuitem', {
        name: 'Zoom to 100%',
      })
      expect(fit).toHaveAttribute(
        'aria-keyshortcuts',
        ariaKeyShortcut(ZOOM_SHORTCUTS.fit, detectPlatform()),
      )
      expect(hundred).toHaveAttribute(
        'aria-keyshortcuts',
        ariaKeyShortcut(ZOOM_SHORTCUTS.actual, detectPlatform()),
      )
      expect(
        within(menu).getByRole('menuitem', { name: 'Zoom to 50%' }),
      ).not.toHaveAttribute('aria-keyshortcuts')
    })

    // The component is shared: it shows only the keys its host handles
    it('shows no key on any item when its host passes none', async () => {
      const { user } = renderToolbar({ presets: [0.5, 1, 2] })

      const menu = await openZoomMenu(user)

      for (const item of within(menu).getAllByRole('menuitem')) {
        expect(item).not.toHaveAttribute('aria-keyshortcuts')
        expect(
          item.querySelector('[data-slot="dropdown-menu-shortcut"]'),
        ).toBeNull()
      }
      expect(
        within(menu).getByRole('menuitem', { name: 'Zoom to 100%' }),
      ).toBeVisible()
    })

    it('offers 50, 100 and 200 percent when it is given no presets', async () => {
      const { user } = renderToolbar()

      const menu = await openZoomMenu(user)

      expect(
        within(menu)
          .getAllByRole('menuitem')
          .slice(1)
          .map((item) => item.textContent),
      ).toEqual([
        'Zoom to 50%',
        expect.stringMatching(/^Zoom to 100%/),
        'Zoom to 200%',
      ])
    })

    it('zooms to a preset from the zoom menu', async () => {
      const { user } = renderToolbar({ presets: [0.5, 1, 2] })

      await user.click(
        await within(await openZoomMenu(user)).findByRole('menuitem', {
          name: 'Zoom to 50%',
        }),
      )

      expect(zoomNow()).toBeCloseTo(0.5)
      expect(screen.queryByRole('menu')).not.toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'Zoom: 50%' })).toBeVisible()
    })

    it('fits the map from the zoom menu', async () => {
      const { user, onFit } = renderToolbar()

      await user.click(
        within(await openZoomMenu(user)).getByRole('menuitem', {
          name: 'Zoom to fit',
        }),
      )

      expect(onFit).toHaveBeenCalledTimes(1)
    })

    it('zooms in and out with its buttons', async () => {
      const { user } = renderToolbar()

      await user.click(screen.getByRole('button', { name: 'Zoom in' }))
      expect(zoomNow()).toBeGreaterThan(1)

      await user.click(screen.getByRole('button', { name: 'Zoom out' }))
      await user.click(screen.getByRole('button', { name: 'Zoom out' }))
      expect(zoomNow()).toBeLessThan(1)
    })
  })

  describe('CanvasModeToggle', () => {
    it('offers Select and Pan as one group, with Select pressed to begin with', () => {
      renderToolbar()

      const group = screen.getByRole('group', { name: 'Canvas mode' })
      expect(
        within(group)
          .getAllByRole('button')
          .map((button) => [
            button.getAttribute('aria-label'),
            button.getAttribute('aria-pressed'),
          ]),
      ).toEqual([
        ['Select', 'true'],
        ['Pan', 'false'],
      ])
    })

    it('presses Pan and lets go of Select when Pan is chosen', async () => {
      const { user } = renderToolbar()

      await user.click(screen.getByRole('button', { name: 'Pan' }))

      expect(screen.getByRole('button', { name: 'Pan' })).toHaveAttribute(
        'aria-pressed',
        'true',
      )
      expect(screen.getByRole('button', { name: 'Select' })).toHaveAttribute(
        'aria-pressed',
        'false',
      )
    })

    it('tells the mode that is on by more than a tint: its glyph is ink, the other’s Graphite', () => {
      renderToolbar()

      for (const name of ['Select', 'Pan']) {
        const button = screen.getByRole('button', { name })
        expect(button).toHaveClass(
          'text-muted-foreground',
          'aria-pressed:text-foreground',
        )
      }
    })

    it('keeps a mode on: pressing the one that is on does not turn it off', async () => {
      const { user } = renderToolbar()

      await user.click(screen.getByRole('button', { name: 'Select' }))

      expect(screen.getByRole('button', { name: 'Select' })).toHaveAttribute(
        'aria-pressed',
        'true',
      )
      expect(screen.getByRole('button', { name: 'Pan' })).toHaveAttribute(
        'aria-pressed',
        'false',
      )
    })

    it('names Select and its V key in its tooltip and its keyboard shortcut', async () => {
      const { user } = renderToolbar()
      const select = screen.getByRole('button', { name: 'Select' })

      expect(select).toHaveAttribute('aria-keyshortcuts', 'V')
      await user.hover(select)

      const key = await screen.findByText('V')
      expect(key.closest('[data-slot="tooltip-content"]')).toHaveTextContent(
        'Select',
      )
    })

    it('names Pan and its H key in its tooltip and its keyboard shortcut', async () => {
      const { user } = renderToolbar()
      const pan = screen.getByRole('button', { name: 'Pan' })

      expect(pan).toHaveAttribute('aria-keyshortcuts', 'H')
      await user.hover(pan)

      const key = await screen.findByText('H')
      expect(key.closest('[data-slot="tooltip-content"]')).toHaveTextContent(
        'Pan',
      )
    })
  })

  describe('CanvasLockToggle', () => {
    it('says what it locks, and is not pressed to begin with', () => {
      renderToolbar()

      expect(
        screen.getByRole('button', { name: 'Lock node positions' }),
      ).toHaveAttribute('aria-pressed', 'false')
    })

    it('is Graphite until it is on, and ink once it is', () => {
      renderToolbar()

      expect(
        screen.getByRole('button', { name: 'Lock node positions' }),
      ).toHaveClass('text-muted-foreground', 'aria-pressed:text-foreground')
    })

    it('keeps its name once it is pressed: aria-pressed says the state, not the name', async () => {
      const { user } = renderToolbar()

      await user.click(
        screen.getByRole('button', { name: 'Lock node positions' }),
      )

      expect(
        screen.getByRole('button', { name: 'Lock node positions' }),
      ).toHaveAttribute('aria-pressed', 'true')
      expect(screen.queryByRole('button', { name: /^Unlock/ })).toBeNull()
    })

    it('shows the lock open until it is pressed, and closed once it is', async () => {
      const { user } = renderToolbar()
      const lock = () =>
        screen.getByRole('button', { name: 'Lock node positions' })
      expect(
        lock().querySelector('svg.lucide-lock-keyhole-open'),
      ).not.toBeNull()

      await user.click(lock())

      expect(lock().querySelector('svg.lucide-lock-keyhole')).not.toBeNull()
      expect(lock().querySelector('svg.lucide-lock-keyhole-open')).toBeNull()
    })

    it('says the same in its tooltip, pressed or not', async () => {
      const { user } = renderToolbar()
      const lock = () =>
        screen.getByRole('button', { name: 'Lock node positions' })
      const tip = () =>
        screen.findByText('Lock node positions', {
          selector: '[data-slot="tooltip-content"]',
        })

      await user.hover(lock())
      expect(await tip()).toBeVisible()
      // a press closes the tooltip; leaving and coming back opens it again, on the same words
      await user.click(lock())
      await user.unhover(lock())
      await user.hover(lock())

      expect(lock()).toHaveAttribute('aria-pressed', 'true')
      expect(await tip()).toBeVisible()
    })
  })

  describe('CanvasToolbarButton', () => {
    function renderButton(props: { busy?: boolean; disabled?: boolean }) {
      const onClick = vi.fn()
      render(
        <TooltipProvider>
          <ReactFlowProvider>
            <ReactFlow nodes={[]} edges={[]}>
              <CanvasToolbar aria-label="Canvas controls">
                <CanvasToolbarButton
                  label="Reset layout"
                  onClick={onClick}
                  {...props}
                >
                  <MaximizeIcon />
                </CanvasToolbarButton>
              </CanvasToolbar>
            </ReactFlow>
          </ReactFlowProvider>
        </TooltipProvider>,
      )
      return { onClick, user: userEvent.setup() }
    }

    it('runs its action when clicked', async () => {
      const { onClick, user } = renderButton({})

      await user.click(screen.getByRole('button', { name: 'Reset layout' }))

      expect(onClick).toHaveBeenCalledTimes(1)
    })

    it('says it is busy and ignores clicks while busy', async () => {
      const { onClick, user } = renderButton({ busy: true })
      const button = screen.getByRole('button', { name: 'Reset layout' })

      await user.click(button)

      expect(button).toHaveAttribute('aria-busy', 'true')
      expect(onClick).not.toHaveBeenCalled()
    })

    it('ignores clicks while disabled', async () => {
      const { onClick, user } = renderButton({ disabled: true })

      await user.click(screen.getByRole('button', { name: 'Reset layout' }))

      expect(onClick).not.toHaveBeenCalled()
    })
  })
})
