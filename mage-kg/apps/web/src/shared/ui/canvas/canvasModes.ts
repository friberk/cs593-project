import type { Shortcut } from '@/shared/commands/registry'
import type { CanvasMode } from '@/shared/layout/layoutStore'

/** The letter that chooses each pointer mode on the canvas: the one source of `V` and `H` for the
 * pill's tooltips, the palette's commands and the canvas's own key handler. */
export const MODE_SHORTCUTS: Readonly<Record<CanvasMode, Shortcut>> = {
  select: { key: 'v' },
  pan: { key: 'h' },
}

/** The mode a typed key chooses, in either case, or `undefined` when it chooses none. */
export function modeOfKey(key: string): CanvasMode | undefined {
  const letter = key.toLowerCase()
  return (Object.keys(MODE_SHORTCUTS) as CanvasMode[]).find(
    (mode) => MODE_SHORTCUTS[mode].key === letter,
  )
}

/** The zoom menu's two keys, which ReUI's canvas gives its `Zoom to fit` and `Zoom to 100%`: Shift 1
 * and Shift 0. One source for the menu's key text, the palette's commands and the canvas's key
 * handler. */
export const ZOOM_SHORTCUTS = {
  fit: { key: '1', shift: true },
  actual: { key: '0', shift: true },
} as const satisfies Record<string, Shortcut>

/** The characters that zoom in (`+`, `=`) and out (`-`), however a layout types them. */
const STEP_ZOOM_CHARACTERS: ReadonlySet<string> = new Set(['+', '=', '-'])

/** The zoom a key event asks for, found by the key's place on the keyboard (`code`): Shift 1 types
 * `!` on a US layout and something else on others, and the menu shows `⇧1` and `⇧0`. The character
 * typed wins: on Swiss layouts Shift 1 types `+` and Shift 0 types `=`, and on German, Nordic and
 * Turkish Q layouts Shift 0 types `=`, so a key that types a step-zoom character is that zoom. */
export function zoomActionOf(event: {
  key: string
  code: string
  shiftKey: boolean
}): keyof typeof ZOOM_SHORTCUTS | undefined {
  if (!event.shiftKey) return undefined
  if (STEP_ZOOM_CHARACTERS.has(event.key)) return undefined
  if (event.code === 'Digit1') return 'fit'
  if (event.code === 'Digit0') return 'actual'
  return undefined
}
