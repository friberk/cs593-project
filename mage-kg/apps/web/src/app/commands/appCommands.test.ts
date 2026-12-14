import { afterEach, describe, expect, it, vi } from 'vitest'
import { type CommandContext, formatShortcut } from '@/shared/commands/registry'
import { SIDEBAR_TOGGLE_SHORTCUT } from '@/shared/commands/shortcuts'
import { appCommands, commandShortcut } from './appCommands'

function context(overrides: Partial<CommandContext> = {}): CommandContext {
  return {
    routeId: '/',
    navigate: vi.fn(),
    setTheme: vi.fn(),
    toggleSidebar: vi.fn(),
    openAddRepository: vi.fn(),
    openPalette: vi.fn(),
    ...overrides,
  }
}

function command(id: string) {
  const found = appCommands.find((candidate) => candidate.id === id)
  if (!found) throw new Error(`No command ${id}`)
  return found
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('appCommands', () => {
  it('has the commands of the first phase', () => {
    expect(appCommands.map((candidate) => candidate.id)).toEqual([
      'palette.open',
      'nav.home',
      'sidebar.toggle',
      'theme.light',
      'theme.dark',
      'theme.system',
      'repository.add',
    ])
  })

  it('gives every command a unique id', () => {
    const ids = appCommands.map((candidate) => candidate.id)
    expect(new Set(ids).size).toBe(ids.length)
  })

  it('binds no two global shortcuts to the same keys', () => {
    const bound = appCommands
      .filter((candidate) => candidate.bindGlobally !== false)
      .flatMap((candidate) => (candidate.shortcut ? [candidate.shortcut] : []))
      .map((shortcut) => formatShortcut(shortcut, 'other').join('+'))
    expect(new Set(bound).size).toBe(bound.length)
  })

  it('leaves Mod+B to the sidebar itself', () => {
    const toggle = command('sidebar.toggle')
    expect(toggle.bindGlobally).toBe(false)
    expect(toggle.shortcut).toEqual({ key: 'b', mod: true })
  })

  it('shares the sidebar shortcut with the header that hints it', () => {
    expect(command('sidebar.toggle').shortcut).toBe(SIDEBAR_TOGGLE_SHORTCUT)
  })

  it('has no inspector command: the details card follows the selection, so there is nothing to toggle', () => {
    expect(
      appCommands.filter((candidate) =>
        /inspector/i.test(candidate.id + candidate.title),
      ),
    ).toEqual([])
    expect(
      appCommands.some((candidate) => candidate.shortcut?.key === 'i'),
    ).toBe(false)
  })

  it('offers Add repository, enabled, with no shortcut of its own', () => {
    const add = command('repository.add')
    expect(add.isAvailable(context())).toBe(true)
    expect(add.isEnabled?.(context()) ?? true).toBe(true)
    expect(add.disabledReason).toBeUndefined()
    expect(add.shortcut).toBeUndefined()
  })

  it('offers every other command everywhere, enabled', () => {
    for (const candidate of appCommands) {
      expect(candidate.isAvailable(context())).toBe(true)
      expect(candidate.isEnabled?.(context()) ?? true).toBe(true)
    }
  })

  it('runs each command against the context', () => {
    const ctx = context()
    command('palette.open').run(ctx)
    command('nav.home').run(ctx)
    command('sidebar.toggle').run(ctx)
    command('theme.light').run(ctx)
    command('theme.dark').run(ctx)
    command('theme.system').run(ctx)
    command('repository.add').run(ctx)

    expect(ctx.openPalette).toHaveBeenCalledTimes(1)
    expect(ctx.navigate).toHaveBeenCalledWith('/')
    expect(ctx.toggleSidebar).toHaveBeenCalledTimes(1)
    expect(ctx.openAddRepository).toHaveBeenCalledTimes(1)
    expect(vi.mocked(ctx.setTheme).mock.calls).toEqual([
      ['light'],
      ['dark'],
      ['system'],
    ])
  })

  it('titles the commands as the palette lists them', () => {
    expect(
      appCommands.map((candidate) => [candidate.group, candidate.title]),
    ).toEqual([
      ['Navigation', 'Open command palette'],
      ['Navigation', 'Go to home'],
      ['View', 'Toggle sidebar'],
      ['Theme', 'Theme: Light'],
      ['Theme', 'Theme: Dark'],
      ['Theme', 'Theme: System'],
      ['Repository', 'Add repository'],
    ])
  })
})

describe('commandShortcut', () => {
  it('returns the shortcut of a command', () => {
    expect(commandShortcut('palette.open')).toEqual({ key: 'k', mod: true })
  })

  it('refuses a command that has none', () => {
    expect(() => commandShortcut('nav.home')).toThrow(/nav\.home/)
    expect(() => commandShortcut('nope')).toThrow(/nope/)
  })
})
