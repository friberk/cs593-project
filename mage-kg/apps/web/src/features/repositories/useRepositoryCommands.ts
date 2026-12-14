import { useMemo, useRef } from 'react'
import type { RepositoryOut } from '@/shared/api/generated/model'
import { useContextualCommands } from '@/shared/commands/contextual'
import type { Command } from '@/shared/commands/registry'
import { useRepositoryActions } from './useRepositoryActions'

/**
 * Registers the open repository's `Rescan repository` and `Stop scan` in the command palette for as
 * long as the caller is mounted: Rescan while no run is under way, Stop scan while a scan is (a derive
 * run is not a scan: it is not stopped here, and a Rescan would only be refused while it runs). They are
 * the keyboard's way to what the sidebar row's menu offers.
 */
export function useRepositoryCommands(repository: RepositoryOut): void {
  const actions = useRepositoryActions(repository)
  // The commands call the latest actions through a ref, so a changed list is registered only when
  // a scan starts or ends.
  const latest = useRef(actions)
  latest.current = actions
  const { scanning, deriving } = actions

  const commands = useMemo<Command[]>(
    () => [
      {
        id: 'repository.rescan',
        title: 'Rescan repository',
        group: 'Repository',
        keywords: ['scan', 'index', 'refresh', 'again'],
        isAvailable: () => !scanning && !deriving,
        run: () => latest.current.rescan(),
      },
      {
        id: 'repository.stop-scan',
        title: 'Stop scan',
        group: 'Repository',
        keywords: ['cancel', 'run', 'abort'],
        isAvailable: () => scanning,
        run: () => latest.current.stopScan(),
      },
    ],
    [scanning, deriving],
  )

  useContextualCommands(commands)
}
