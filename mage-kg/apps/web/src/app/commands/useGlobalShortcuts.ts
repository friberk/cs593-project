import { useEffect, useRef } from 'react'
import {
  type Command,
  type CommandContext,
  detectPlatform,
  matchShortcut,
  type Platform,
} from '@/shared/commands/registry'

function isTextEntry(target: EventTarget | null): boolean {
  return (
    target instanceof HTMLElement &&
    (target.isContentEditable ||
      target.matches('input, textarea, select, [contenteditable="true"]'))
  )
}

/**
 * One `keydown` listener on the window runs the command whose shortcut the key press matches.
 * A matching key press is always claimed (`preventDefault`), but the command runs only when it is
 * available and enabled. Commands with `bindGlobally: false` are left to whoever else binds them.
 * While typing in a text field only a shortcut with a modifier counts, so an unmodified key is
 * always just typed.
 */
export function useGlobalShortcuts(
  commands: Command[],
  ctx: CommandContext,
  platform: Platform = detectPlatform(),
): void {
  // The listener is registered once and reads the latest commands and context from here.
  const latest = useRef({ commands, ctx })
  useEffect(() => {
    latest.current = { commands, ctx }
  })

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      // An IME is composing text: its keys are not shortcuts. Safari ends composition before
      // it clears `isComposing`, and reports keyCode 229 for that last key.
      if (event.isComposing || event.keyCode === 229) return
      const { commands, ctx } = latest.current
      const typing = isTextEntry(event.target)

      const match = commands.find(
        (command) =>
          command.bindGlobally !== false &&
          command.shortcut !== undefined &&
          (command.shortcut.mod || !typing) &&
          matchShortcut(event, command.shortcut, platform),
      )
      if (!match) return

      // The app claims this key even when the command cannot run here, so the browser's own
      // binding for it (Page Info, mail page) never fires behind the app's back.
      event.preventDefault()
      // Holding the keys down repeats the event; the command runs once per press.
      if (event.repeat) return
      if (match.isAvailable(ctx) && (match.isEnabled?.(ctx) ?? true)) {
        match.run(ctx)
      }
    }

    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [platform])
}
