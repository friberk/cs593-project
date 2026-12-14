import type { Command, Shortcut } from '@/shared/commands/registry'
import { SIDEBAR_TOGGLE_SHORTCUT } from '@/shared/commands/shortcuts'
import type { Theme } from '@/shared/theme/ThemeProvider'

function themeCommand(theme: Theme, title: string): Command {
  return {
    id: `theme.${theme}`,
    title,
    group: 'Theme',
    keywords: ['appearance', 'colour'],
    isAvailable: () => true,
    run: (ctx) => ctx.setTheme(theme),
  }
}

export const appCommands: Command[] = [
  {
    id: 'palette.open',
    title: 'Open command palette',
    group: 'Navigation',
    shortcut: { key: 'k', mod: true },
    inPalette: false,
    isAvailable: () => true,
    run: (ctx) => ctx.openPalette(),
  },
  {
    id: 'nav.home',
    title: 'Go to home',
    group: 'Navigation',
    keywords: ['landing', 'start'],
    isAvailable: () => true,
    run: (ctx) => ctx.navigate('/'),
  },
  {
    id: 'sidebar.toggle',
    title: 'Toggle sidebar',
    group: 'View',
    shortcut: SIDEBAR_TOGGLE_SHORTCUT,
    // The sidebar binds Mod+B itself; binding it here too would toggle twice.
    bindGlobally: false,
    keywords: ['collapse', 'expand'],
    isAvailable: () => true,
    run: (ctx) => ctx.toggleSidebar(),
  },
  themeCommand('light', 'Theme: Light'),
  themeCommand('dark', 'Theme: Dark'),
  themeCommand('system', 'Theme: System'),
  {
    id: 'repository.add',
    title: 'Add repository',
    group: 'Repository',
    keywords: ['new', 'import'],
    isAvailable: () => true,
    run: (ctx) => ctx.openAddRepository(),
  },
]

/** The shortcut of a command, so hints and bindings never drift apart. */
export function commandShortcut(id: string): Shortcut {
  const shortcut = appCommands.find((command) => command.id === id)?.shortcut
  if (!shortcut) throw new Error(`Command ${id} has no shortcut`)
  return shortcut
}
