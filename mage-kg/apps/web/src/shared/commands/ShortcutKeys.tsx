import type { ComponentProps } from 'react'
import { Kbd, KbdGroup } from '@/components/ui/kbd'
import { detectPlatform, formatShortcut, type Shortcut } from './registry'

// The keycaps for a shortcut, in the legends of the platform the page runs on.
export function ShortcutKeys({
  shortcut,
  ...props
}: { shortcut: Shortcut } & ComponentProps<typeof KbdGroup>) {
  return (
    <KbdGroup {...props}>
      {formatShortcut(shortcut, detectPlatform()).map((legend) => (
        <Kbd key={legend}>{legend}</Kbd>
      ))}
    </KbdGroup>
  )
}
