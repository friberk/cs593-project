import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  ariaKeyShortcut,
  type Command,
  commandClash,
  detectPlatform,
  formatShortcut,
  matchShortcut,
  searchScore,
  shortcutText,
} from './registry'

function keydown(init: Partial<KeyboardEventInit> & { key: string }) {
  return {
    metaKey: false,
    ctrlKey: false,
    shiftKey: false,
    altKey: false,
    ...init,
  }
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('matchShortcut', () => {
  const modK = { key: 'k', mod: true }

  it('matches Command+K on macOS, ignoring the case of the key', () => {
    expect(
      matchShortcut(keydown({ key: 'K', metaKey: true }), modK, 'mac'),
    ).toBe(true)
  })

  it('matches Control+K elsewhere', () => {
    expect(
      matchShortcut(keydown({ key: 'k', ctrlKey: true }), modK, 'other'),
    ).toBe(true)
  })

  it('does not match Control+K on macOS', () => {
    expect(
      matchShortcut(keydown({ key: 'k', ctrlKey: true }), modK, 'mac'),
    ).toBe(false)
  })

  it('does not match Command+K elsewhere', () => {
    expect(
      matchShortcut(keydown({ key: 'k', metaKey: true }), modK, 'other'),
    ).toBe(false)
  })

  it('does not match when shift differs', () => {
    expect(
      matchShortcut(
        keydown({ key: 'k', metaKey: true, shiftKey: true }),
        modK,
        'mac',
      ),
    ).toBe(false)
    expect(
      matchShortcut(
        keydown({ key: 'k', metaKey: true }),
        { ...modK, shift: true },
        'mac',
      ),
    ).toBe(false)
  })

  it('does not match when alt differs', () => {
    expect(
      matchShortcut(
        keydown({ key: 'k', metaKey: true, altKey: true }),
        modK,
        'mac',
      ),
    ).toBe(false)
  })

  it('does not match another key', () => {
    expect(
      matchShortcut(keydown({ key: 'j', metaKey: true }), modK, 'mac'),
    ).toBe(false)
  })

  it('does not match a bare key against a Mod shortcut', () => {
    expect(matchShortcut(keydown({ key: 'k' }), modK, 'other')).toBe(false)
  })

  it('does not match a Mod chord against a bare-key shortcut', () => {
    expect(
      matchShortcut(
        keydown({ key: 'ArrowLeft', ctrlKey: true }),
        { key: 'ArrowLeft' },
        'other',
      ),
    ).toBe(false)
    expect(
      matchShortcut(
        keydown({ key: 'ArrowLeft' }),
        { key: 'ArrowLeft' },
        'other',
      ),
    ).toBe(true)
  })
})

describe('shortcutText', () => {
  it('runs the legends together on macOS, as the menus there draw them: ⇧1', () => {
    expect(shortcutText({ key: '1', shift: true }, 'mac')).toBe('⇧1')
    expect(shortcutText({ key: 'k', mod: true }, 'mac')).toBe('⌘K')
  })

  it('joins them with a plus elsewhere: Shift+1', () => {
    expect(shortcutText({ key: '1', shift: true }, 'other')).toBe('Shift+1')
    expect(shortcutText({ key: 'k', mod: true }, 'other')).toBe('Ctrl+K')
  })
})

describe('formatShortcut', () => {
  it('uses the Command symbol on macOS', () => {
    expect(formatShortcut({ key: 'k', mod: true }, 'mac')).toEqual(['⌘', 'K'])
  })

  it('uses Ctrl elsewhere', () => {
    expect(formatShortcut({ key: 'k', mod: true }, 'other')).toEqual([
      'Ctrl',
      'K',
    ])
  })

  it('draws an arrow key as an arrow', () => {
    expect(formatShortcut({ key: 'ArrowLeft' }, 'other')).toEqual(['←'])
    expect(formatShortcut({ key: 'ArrowRight' }, 'mac')).toEqual(['→'])
  })

  it('orders modifiers before the key', () => {
    expect(
      formatShortcut({ key: 'p', mod: true, shift: true, alt: true }, 'mac'),
    ).toEqual(['⌘', '⇧', '⌥', 'P'])
    expect(
      formatShortcut({ key: 'p', mod: true, shift: true, alt: true }, 'other'),
    ).toEqual(['Ctrl', 'Shift', 'Alt', 'P'])
  })
})

describe('ariaKeyShortcut', () => {
  it('names Meta on macOS and Control elsewhere', () => {
    expect(ariaKeyShortcut({ key: 'k', mod: true }, 'mac')).toBe('Meta+K')
    expect(ariaKeyShortcut({ key: 'k', mod: true }, 'other')).toBe('Control+K')
  })

  it('lists shift and alt, and leaves other key names as they are', () => {
    expect(
      ariaKeyShortcut(
        { key: 'ArrowLeft', mod: true, shift: true, alt: true },
        'other',
      ),
    ).toBe('Control+Shift+Alt+ArrowLeft')
  })
})

describe('detectPlatform', () => {
  it('reads navigator.platform', () => {
    vi.spyOn(navigator, 'platform', 'get').mockReturnValue('MacIntel')
    expect(detectPlatform()).toBe('mac')
    vi.spyOn(navigator, 'platform', 'get').mockReturnValue('Linux x86_64')
    expect(detectPlatform()).toBe('other')
  })

  it('prefers userAgentData.platform when the browser has it', () => {
    vi.spyOn(navigator, 'platform', 'get').mockReturnValue('Linux x86_64')
    Object.defineProperty(navigator, 'userAgentData', {
      configurable: true,
      value: { platform: 'macOS' },
    })
    try {
      expect(detectPlatform()).toBe('mac')
    } finally {
      Reflect.deleteProperty(navigator, 'userAgentData')
    }
  })

  it('counts iOS devices as Apple platforms', () => {
    vi.spyOn(navigator, 'platform', 'get').mockReturnValue('iPad')
    expect(detectPlatform()).toBe('mac')
  })
})

describe('searchScore', () => {
  it('shows everything for an empty query', () => {
    expect(searchScore('Go to home', '')).toBeGreaterThan(0)
    expect(searchScore('Go to home', '   ')).toBeGreaterThan(0)
  })

  it('matches the start of a word in the title, ignoring case', () => {
    expect(searchScore('Theme: Dark', 'dark')).toBeGreaterThan(0)
    expect(searchScore('Toggle sidebar', 'SIDE')).toBeGreaterThan(0)
  })

  it('does not match letters scattered through the title', () => {
    expect(searchScore('Go to home', 'add')).toBe(0)
    expect(searchScore('Toggle sidebar', 'add')).toBe(0)
    expect(searchScore('Theme: Light', 'dark')).toBe(0)
  })

  it('needs every word of the query to match', () => {
    expect(searchScore('Toggle sidebar', 'toggle side')).toBeGreaterThan(0)
    expect(searchScore('Toggle sidebar', 'toggle dark')).toBe(0)
  })

  it('matches keywords, but ranks them below the title', () => {
    expect(
      searchScore('Theme: Dark', 'appearance', ['appearance']),
    ).toBeGreaterThan(0)
    expect(searchScore('Theme: Dark', 'appearance')).toBe(0)
    expect(searchScore('Theme: Dark', 'dark', ['darkness'])).toBeGreaterThan(
      searchScore('Theme: Light', 'dark', ['dark mode']),
    )
  })

  it('ranks the start of a word above the middle of one', () => {
    expect(searchScore('Toggle inspector', 'insp')).toBeGreaterThan(
      searchScore('Toggle inspector', 'spec'),
    )
    expect(searchScore('Toggle inspector', 'spec')).toBeGreaterThan(0)
  })
})

describe('commandClash', () => {
  const command = (id: string, extra: Partial<Command> = {}): Command => ({
    id,
    title: id,
    group: 'View',
    isAvailable: () => true,
    run: () => {},
    ...extra,
  })

  it('finds nothing when the commands are distinct', () => {
    expect(
      commandClash([command('a')], [command('b'), command('c')]),
    ).toBeNull()
  })

  it('names an id that is already taken', () => {
    expect(commandClash([command('a')], [command('b'), command('a')])).toMatch(
      /"a".*already/,
    )
  })

  it('names an id repeated within the added commands', () => {
    expect(commandClash([], [command('a'), command('a')])).toMatch(/"a"/)
  })

  it('names a global shortcut that is already bound', () => {
    const bound = command('a', { shortcut: { key: 'k', mod: true } })
    const same = command('b', { shortcut: { key: 'K', mod: true } })
    expect(commandClash([bound], [same])).toMatch(/"b".*"a"/)
  })

  it('does not count a shortcut that is not bound globally', () => {
    // a keycap shown in the palette for a key a component binds itself
    const shown = command('a', { shortcut: { key: '/' }, bindGlobally: false })
    const same = command('b', { shortcut: { key: '/' }, bindGlobally: false })
    expect(commandClash([shown], [same])).toBeNull()
    expect(
      commandClash([command('c', { shortcut: { key: '/' } })], [same]),
    ).toBeNull()
  })

  it('tells a modifier from none', () => {
    const plain = command('a', { shortcut: { key: 'k' } })
    const mod = command('b', { shortcut: { key: 'k', mod: true } })
    expect(commandClash([plain], [mod])).toBeNull()
  })
})
