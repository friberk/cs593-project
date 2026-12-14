import type { Theme } from '@/shared/theme/ThemeProvider'

export type Platform = 'mac' | 'other'

/**
 * `key` is compared case-insensitively with `KeyboardEvent.key`. `mod` is ⌘ on macOS and Ctrl
 * elsewhere.
 */
export interface Shortcut {
  key: string
  mod?: boolean
  shift?: boolean
  alt?: boolean
}

export type CommandGroup =
  | 'Navigation'
  | 'View'
  | 'Code map'
  | 'Theme'
  | 'Repository'

export interface CommandContext {
  routeId: string
  navigate(to: '/'): void
  setTheme(theme: Theme): void
  toggleSidebar(): void
  openAddRepository(): void
  /** Opens the palette, or closes it when it is already open: its shortcut is a toggle. */
  openPalette(): void
}

export interface Command {
  id: string
  title: string
  group: CommandGroup
  shortcut?: Shortcut
  /** Whether the global shortcut hook runs this command. Defaults to true. */
  bindGlobally?: boolean
  /** Whether the palette lists this command. Defaults to true. */
  inPalette?: boolean
  keywords?: string[]
  /** False hides the command. */
  isAvailable(ctx: CommandContext): boolean
  /** False shows the command, disabled. */
  isEnabled?(ctx: CommandContext): boolean
  /** Why the command is disabled, shown next to it. */
  disabledReason?: string
  run(ctx: CommandContext): void
}

type KeyEvent = Pick<
  KeyboardEvent,
  'key' | 'metaKey' | 'ctrlKey' | 'shiftKey' | 'altKey'
>

export function matchShortcut(
  event: KeyEvent,
  shortcut: Shortcut,
  platform: Platform,
): boolean {
  const mac = platform === 'mac'
  const mod = shortcut.mod ?? false
  return (
    event.key.toLowerCase() === shortcut.key.toLowerCase() &&
    event.metaKey === (mod && mac) &&
    event.ctrlKey === (mod && !mac) &&
    event.shiftKey === (shortcut.shift ?? false) &&
    event.altKey === (shortcut.alt ?? false)
  )
}

/**
 * Why `added` cannot join `existing`, or `null`: an id is taken (by `existing` or twice in `added`),
 * or a command that binds its shortcut globally uses keys another one binds. Both sets are checked
 * as one, so the app's own commands and a mounted feature's cannot collide.
 */
export function commandClash(
  existing: readonly Command[],
  added: readonly Command[],
): string | null {
  const taken = new Map<string, Command>()
  const bound = new Map<string, Command>()
  const claim = (command: Command): string | null => {
    if (taken.has(command.id)) {
      return `The command id "${command.id}" is already in use`
    }
    taken.set(command.id, command)
    if (command.shortcut === undefined || command.bindGlobally === false) {
      return null
    }
    const keys = formatShortcut(command.shortcut, 'other').join('+')
    const holder = bound.get(keys)
    if (holder !== undefined) {
      return `The command "${command.id}" binds ${keys}, which "${holder.id}" binds already`
    }
    bound.set(keys, command)
    return null
  }
  for (const command of [...existing, ...added]) {
    const clash = claim(command)
    if (clash !== null) return clash
  }
  return null
}

const KEY_LEGENDS: Record<string, string> = {
  ArrowLeft: '←',
  ArrowRight: '→',
  ArrowUp: '↑',
  ArrowDown: '↓',
  Escape: 'Esc',
  Enter: '↵',
}

/** The legends to draw on keycaps, modifiers first: `['⌘', 'K']` or `['Ctrl', 'K']`. */
export function formatShortcut(
  shortcut: Shortcut,
  platform: Platform,
): string[] {
  const mac = platform === 'mac'
  const legends: string[] = []
  if (shortcut.mod) legends.push(mac ? '⌘' : 'Ctrl')
  if (shortcut.shift) legends.push(mac ? '⇧' : 'Shift')
  if (shortcut.alt) legends.push(mac ? '⌥' : 'Alt')
  legends.push(KEY_LEGENDS[shortcut.key] ?? shortcut.key.toUpperCase())
  return legends
}

/** A shortcut as plain text, where keycaps would be too heavy (a menu item's end): `⇧1` on macOS,
 * whose menus run the legends together, and `Shift+1` elsewhere. */
export function shortcutText(shortcut: Shortcut, platform: Platform): string {
  return formatShortcut(shortcut, platform).join(platform === 'mac' ? '' : '+')
}

/** The value for `aria-keyshortcuts`: `Meta+K` or `Control+K`. */
export function ariaKeyShortcut(
  shortcut: Shortcut,
  platform: Platform,
): string {
  const parts: string[] = []
  if (shortcut.mod) parts.push(platform === 'mac' ? 'Meta' : 'Control')
  if (shortcut.shift) parts.push('Shift')
  if (shortcut.alt) parts.push('Alt')
  parts.push(
    shortcut.key.length === 1 ? shortcut.key.toUpperCase() : shortcut.key,
  )
  return parts.join('+')
}

export function detectPlatform(): Platform {
  const hinted = (navigator as { userAgentData?: { platform?: string } })
    .userAgentData?.platform
  const platform = hinted ?? navigator.platform
  return /mac|iphone|ipad|ipod/i.test(platform) ? 'mac' : 'other'
}

/**
 * How well a command matches what was typed, for cmdk's `filter`: 0 hides it. Every word of the
 * query must appear in the title or the keywords, so scattered letters never match. The start of
 * a title word scores highest, then the middle of one, then a keyword.
 */
export function searchScore(
  title: string,
  query: string,
  keywords: readonly string[] = [],
): number {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean)
  if (words.length === 0) return 1
  const lowerTitle = title.toLowerCase()
  const lowerKeywords = keywords.join(' ').toLowerCase()

  let total = 0
  for (const word of words) {
    if (startsAWord(lowerTitle, word)) total += 3
    else if (lowerTitle.includes(word)) total += 2
    else if (lowerKeywords.includes(word)) total += 1
    else return 0
  }
  return total / words.length
}

function startsAWord(text: string, prefix: string): boolean {
  return text.split(/[^\p{L}\p{N}]+/u).some((word) => word.startsWith(prefix))
}
