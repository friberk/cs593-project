import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { Command, CommandContext } from '@/shared/commands/registry'
import { useLayoutStore } from '@/shared/layout/layoutStore'
import { setMediaFeatures } from '@/test/matchMedia'
import { renderApp } from '@/test/renderApp'
import { useGlobalShortcuts } from './useGlobalShortcuts'

function context(overrides: Partial<CommandContext> = {}): CommandContext {
  return {
    routeId: '/repos/$repoId',
    navigate: vi.fn(),
    setTheme: vi.fn(),
    toggleSidebar: vi.fn(),
    openAddRepository: vi.fn(),
    openPalette: vi.fn(),
    ...overrides,
  }
}

function fakeCommands() {
  const run = {
    palette: vi.fn(),
    panel: vi.fn(),
    sidebar: vi.fn(),
    locked: vi.fn(),
    bare: vi.fn(),
  }
  const commands: Command[] = [
    {
      id: 'palette.open',
      title: 'Open',
      group: 'Navigation',
      shortcut: { key: 'k', mod: true },
      isAvailable: () => true,
      run: run.palette,
    },
    {
      id: 'panel.toggle',
      title: 'Panel',
      group: 'View',
      shortcut: { key: 'i', mod: true },
      isAvailable: (ctx) => ctx.routeId === '/repos/$repoId',
      run: run.panel,
    },
    {
      id: 'sidebar.toggle',
      title: 'Sidebar',
      group: 'View',
      shortcut: { key: 'b', mod: true },
      bindGlobally: false,
      isAvailable: () => true,
      run: run.sidebar,
    },
    {
      id: 'locked',
      title: 'Locked',
      group: 'Repository',
      shortcut: { key: 'l', mod: true },
      isAvailable: () => true,
      isEnabled: () => false,
      run: run.locked,
    },
    {
      id: 'bare',
      title: 'Bare',
      group: 'View',
      shortcut: { key: 'g' },
      isAvailable: () => true,
      run: run.bare,
    },
  ]
  return { commands, run }
}

function Harness({
  commands,
  ctx,
  platform = 'other',
}: {
  commands: Command[]
  ctx: CommandContext
  platform?: 'mac' | 'other'
}) {
  useGlobalShortcuts(commands, ctx, platform)
  return <input aria-label="Notes" />
}

function renderHarness(
  ctx: CommandContext = context(),
  platform: 'mac' | 'other' = 'other',
) {
  const { commands, run } = fakeCommands()
  render(<Harness commands={commands} ctx={ctx} platform={platform} />)
  const input = screen.getByRole('textbox', { name: 'Notes' })
  input.focus()
  return { run, input, user: userEvent.setup() }
}

describe('useGlobalShortcuts', () => {
  describe('while typing in a text field', () => {
    it('runs Mod+K', async () => {
      const { run, user } = renderHarness()
      await user.keyboard('{Control>}k{/Control}')
      expect(run.palette).toHaveBeenCalledTimes(1)
    })

    it('runs Mod+I when the command is available', async () => {
      const { run, user } = renderHarness()
      await user.keyboard('{Control>}i{/Control}')
      expect(run.panel).toHaveBeenCalledTimes(1)
    })

    it('runs no command for a plain letter, and the letter is typed', async () => {
      const { run, input, user } = renderHarness()
      await user.keyboard('i')
      await user.keyboard('k')
      expect(input).toHaveValue('ik')
      for (const fn of Object.values(run)) expect(fn).not.toHaveBeenCalled()
    })

    it('runs no command for a bare-key shortcut either', async () => {
      const { run, input, user } = renderHarness()
      await user.keyboard('g')
      expect(input).toHaveValue('g')
      expect(run.bare).not.toHaveBeenCalled()
    })
  })

  describe('with a bare-key shortcut outside a text field', () => {
    it('runs the command', () => {
      const { run } = renderHarness()
      ;(document.activeElement as HTMLElement).blur()
      fireEvent.keyDown(document.body, { key: 'g' })
      expect(run.bare).toHaveBeenCalledTimes(1)
    })
  })

  it('uses the platform to tell what Mod is', async () => {
    const { run, user } = renderHarness(context(), 'mac')
    await user.keyboard('{Control>}k{/Control}')
    expect(run.palette).not.toHaveBeenCalled()
    await user.keyboard('{Meta>}k{/Meta}')
    expect(run.palette).toHaveBeenCalledTimes(1)
  })

  it('prevents the browser default of a shortcut it ran', () => {
    const { input } = renderHarness()
    const notPrevented = fireEvent.keyDown(input, {
      key: 'k',
      ctrlKey: true,
    })
    expect(notPrevented).toBe(false)
  })

  it('holds back the browser for an unavailable command without running it', () => {
    const { run, input } = renderHarness(context({ routeId: '/' }))
    const notPrevented = fireEvent.keyDown(input, {
      key: 'i',
      ctrlKey: true,
    })
    expect(run.panel).not.toHaveBeenCalled()
    expect(notPrevented).toBe(false)
  })

  it('holds back the browser for a disabled command without running it', () => {
    const { run, input } = renderHarness()
    const notPrevented = fireEvent.keyDown(input, {
      key: 'l',
      ctrlKey: true,
    })
    expect(run.locked).not.toHaveBeenCalled()
    expect(notPrevented).toBe(false)
  })

  it('never runs a command that is not bound globally', () => {
    const { run, input } = renderHarness()
    const notPrevented = fireEvent.keyDown(input, {
      key: 'b',
      ctrlKey: true,
    })
    expect(run.sidebar).not.toHaveBeenCalled()
    expect(notPrevented).toBe(true)
  })

  it('ignores keys pressed while an IME is composing', () => {
    const { run, input } = renderHarness()
    const notPrevented = fireEvent.keyDown(input, {
      key: 'k',
      ctrlKey: true,
      isComposing: true,
    })
    expect(run.palette).not.toHaveBeenCalled()
    expect(notPrevented).toBe(true)
  })

  it('ignores the keys Safari sends while an IME composes (keyCode 229)', () => {
    const { run, input } = renderHarness()
    const notPrevented = fireEvent.keyDown(input, {
      key: 'k',
      ctrlKey: true,
      keyCode: 229,
    })
    expect(run.palette).not.toHaveBeenCalled()
    expect(notPrevented).toBe(true)
  })

  it('runs a held shortcut once, and still holds back the browser', () => {
    const { run, input } = renderHarness()
    fireEvent.keyDown(input, { key: 'k', ctrlKey: true })
    const notPrevented = fireEvent.keyDown(input, {
      key: 'k',
      ctrlKey: true,
      repeat: true,
    })
    expect(run.palette).toHaveBeenCalledTimes(1)
    expect(notPrevented).toBe(false)
  })

  it('runs commands against the latest context', () => {
    const first = context({ routeId: '/' })
    const second = context({ routeId: '/repos/$repoId' })
    const { commands, run } = fakeCommands()
    const { rerender } = render(<Harness commands={commands} ctx={first} />)
    fireEvent.keyDown(document.body, { key: 'i', ctrlKey: true })
    expect(run.panel).not.toHaveBeenCalled()

    rerender(<Harness commands={commands} ctx={second} />)
    fireEvent.keyDown(document.body, { key: 'i', ctrlKey: true })
    expect(run.panel).toHaveBeenCalledTimes(1)
    expect(run.panel).toHaveBeenCalledWith(second)
  })

  it('stops listening when it unmounts', () => {
    const { commands, run } = fakeCommands()
    const { unmount } = render(<Harness commands={commands} ctx={context()} />)
    unmount()
    fireEvent.keyDown(document.body, { key: 'k', ctrlKey: true })
    expect(run.palette).not.toHaveBeenCalled()
  })
})

describe('shortcuts in the app', () => {
  describe('while a modal is open', () => {
    it('does not stack the palette on the mobile sidebar sheet', async () => {
      setMediaFeatures({ width: 700 })
      const { user } = await renderApp()
      await user.click(
        await screen.findByRole('button', { name: 'Toggle sidebar' }),
      )
      const sheet = await screen.findByRole('dialog')

      await user.keyboard('{Control>}k{/Control}')

      expect(
        screen.queryByRole('dialog', { name: 'Command palette' }),
      ).not.toBeInTheDocument()
      expect(sheet).toBeVisible()
    })
  })

  it('collapses the sidebar exactly once on Mod+B', async () => {
    const { user } = await renderApp()
    const rail = document.querySelector('[data-slot="sidebar"]')
    expect(rail).toHaveAttribute('data-state', 'expanded')
    // Two toggles in one key press can land on the same value, so count the requests too.
    const requests = vi.fn()
    const unsubscribe = useLayoutStore.subscribe(requests)

    await user.keyboard('{Control>}b{/Control}')
    unsubscribe()
    expect(requests).toHaveBeenCalledTimes(1)
    expect(rail).toHaveAttribute('data-state', 'collapsed')

    await user.keyboard('{Control>}b{/Control}')
    expect(rail).toHaveAttribute('data-state', 'expanded')
  })
})
