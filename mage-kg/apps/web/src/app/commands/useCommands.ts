import { useMemo } from 'react'
import { useRegisteredCommands } from '@/shared/commands/contextual'
import type { Command } from '@/shared/commands/registry'
import { appCommands } from './appCommands'

/** Every command the palette lists and the shortcuts run: the app's own, then what a mounted
 * feature has registered (the code map's, while a map is on screen). */
export function useCommands(): Command[] {
  const registered = useRegisteredCommands()
  return useMemo(
    () =>
      registered.length === 0 ? appCommands : [...appCommands, ...registered],
    [registered],
  )
}
