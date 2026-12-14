import { useNavigate, useRouterState } from '@tanstack/react-router'
import { type ReactNode, useMemo, useRef, useState } from 'react'
import {
  SidebarInset,
  SidebarProvider,
  useSidebar,
} from '@/components/ui/sidebar'
import { TooltipProvider } from '@/components/ui/tooltip'
import { AddRepositoryDialog } from '@/features/repositories/AddRepositoryDialog'
import { useAddRepositoryDialog } from '@/features/repositories/addRepositoryStore'
import { RunAnnouncements } from '@/features/runs/RunAnnouncements'
import { useEventStream } from '@/shared/api/useEventStream'
import { ContextualCommandsProvider } from '@/shared/commands/contextual'
import type { Command, CommandContext } from '@/shared/commands/registry'
import { useLayoutStore } from '@/shared/layout/layoutStore'
import { BelowHeaderProvider } from '@/shared/layout/ShellHeader'
import { isDesktop } from '@/shared/platform/desktop'
import { pickFolder } from '@/shared/platform/pickFolder'
import { useTheme } from '@/shared/theme/ThemeProvider'
import { hasOpenModal } from '@/shared/ui/modals'
import { appCommands } from '../commands/appCommands'
import { CommandPalette } from '../commands/CommandPalette'
import { useCommands } from '../commands/useCommands'
import { useGlobalShortcuts } from '../commands/useGlobalShortcuts'
import { AppSidebar } from './AppSidebar'
import { ShellAlertsView, useShellAlerts } from './ShellAlerts'

export function AppShell({ children }: { children: ReactNode }) {
  // The one live connection to the engine, for every page: it keeps the cache current.
  useEventStream()
  const sidebarOpen = useLayoutStore((state) => state.sidebarOpen)
  const setSidebarOpen = useLayoutStore((state) => state.setSidebarOpen)

  return (
    <TooltipProvider>
      {/* One row: the sidebar beside the work area. The sidebar's own container is fixed. */}
      <SidebarProvider
        open={sidebarOpen}
        onOpenChange={setSidebarOpen}
        className="grid h-svh min-h-0 grid-cols-[auto_minmax(0,1fr)] grid-rows-[minmax(0,1fr)] overflow-hidden"
      >
        <ContextualCommandsProvider base={appCommands}>
          <Frame>{children}</Frame>
        </ContextualCommandsProvider>
      </SidebarProvider>
    </TooltipProvider>
  )
}

// Behind the open palette every shortcut is still claimed, but only its own runs, to close it.
function behindPalette(commands: Command[]): Command[] {
  return commands.map((command) =>
    command.id === 'palette.open'
      ? command
      : { ...command, isEnabled: () => false },
  )
}

// Inside the sidebar provider, so the commands can reach the sidebar's own toggle.
function Frame({ children }: { children: ReactNode }) {
  const [paletteOpen, setPaletteOpen] = useState(false)
  const commands = useCommands()
  const commandsBehind = useMemo(() => behindPalette(commands), [commands])
  const opener = useRef<HTMLElement | null>(null)
  const routeId = useRouterState({
    select: (state) => state.matches.at(-1)?.routeId ?? '',
  })
  const navigate = useNavigate()
  const { setTheme } = useTheme()
  const { toggleSidebar } = useSidebar()
  const setAddRepositoryOpen = useAddRepositoryDialog((state) => state.setOpen)
  // The alerts' state lives here, not in the pages that draw them: it survives every page change.
  const alerts = useShellAlerts()

  // The palette focuses its input as it mounts, so remember here what had focus before it.
  function showPalette() {
    opener.current =
      document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null
    setPaletteOpen(true)
  }

  const ctx: CommandContext = {
    routeId,
    navigate: (to) => void navigate({ to }),
    setTheme,
    toggleSidebar,
    openAddRepository: () => setAddRepositoryOpen(true),
    openPalette: () => {
      if (paletteOpen) setPaletteOpen(false)
      // The palette does not stack on another modal; Escape closes that one first.
      else if (!hasOpenModal()) showPalette()
    },
  }
  useGlobalShortcuts(paletteOpen ? commandsBehind : commands, ctx)

  return (
    <>
      <AppSidebar onSearch={showPalette} />
      <SidebarInset className="col-start-2 row-start-1 min-h-0 overflow-hidden">
        {/* What is wrong right now sits under the page's header strip, which keeps the title bar
            (the desktop window's controls and drag region): the strip draws it. */}
        <BelowHeaderProvider value={<ShellAlertsView alerts={alerts} />}>
          {children}
        </BelowHeaderProvider>
      </SidebarInset>
      {/* The one live region for runs, mounted once for every page. */}
      <RunAnnouncements />
      <CommandPalette
        open={paletteOpen}
        onOpenChange={setPaletteOpen}
        commands={commands}
        ctx={ctx}
        returnFocusTo={opener}
      />
      <AddRepositoryDialog choosePath={isDesktop() ? pickFolder : undefined} />
    </>
  )
}
