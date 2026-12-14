import { cn } from 'cn'
import { createContext, type ReactNode, useContext } from 'react'
import { Separator } from '@/components/ui/separator'
import { SidebarTrigger, useSidebar } from '@/components/ui/sidebar'
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from '@/components/ui/tooltip'
import { ariaKeyShortcut, detectPlatform } from '@/shared/commands/registry'
import { ShortcutKeys } from '@/shared/commands/ShortcutKeys'
import { SIDEBAR_TOGGLE_SHORTCUT } from '@/shared/commands/shortcuts'
import { dragRegion } from '@/shared/platform/desktop'

const BelowHeaderContext = createContext<ReactNode>(null)

/**
 * What the shell shows directly under every page's header strip (its alerts). The strip is the
 * page's, and it owns the title bar (the desktop window's controls and drag region), so the shell
 * cannot put anything above it or beside it. It fills this slot and the strip draws it.
 */
export const BelowHeaderProvider = BelowHeaderContext.Provider

// The header strip every page opens with: sidebar toggle, a title area, and page actions.
export function ShellHeader({
  children,
  actions,
}: {
  children: ReactNode
  actions?: ReactNode
}) {
  const { isMobile, state } = useSidebar()
  const below = useContext(BelowHeaderContext)
  // On desktop the traffic lights float over the top-left corner. Past the open sidebar nothing
  // is under them, but the icon rail is narrower than they are and a sheet leaves the header at
  // the window's edge, so the toggle moves right of them.
  const clearTrafficLights = isMobile
    ? 'desktop:pl-24'
    : state === 'collapsed' && 'desktop:pl-12'

  return (
    <>
      <header
        className={cn(
          // a container, so what the strip holds can fit itself to the strip (`@5xl/header:`)
          '@container/header flex h-12 shrink-0 items-center gap-2 border-b px-3',
          clearTrafficLights,
        )}
        {...dragRegion()}
      >
        <Tooltip>
          <TooltipTrigger
            render={
              <SidebarTrigger
                aria-label="Toggle sidebar"
                aria-keyshortcuts={ariaKeyShortcut(
                  SIDEBAR_TOGGLE_SHORTCUT,
                  detectPlatform(),
                )}
                className="-ml-1"
              />
            }
          />
          <TooltipContent side="bottom">
            Toggle sidebar
            <ShortcutKeys shortcut={SIDEBAR_TOGGLE_SHORTCUT} />
          </TooltipContent>
        </Tooltip>
        <Separator
          orientation="vertical"
          className="mr-1 data-vertical:h-4 data-vertical:self-auto"
        />
        <div className="flex min-w-0 flex-1 items-center">{children}</div>
        {actions ? (
          <div className="flex shrink-0 items-center gap-2">{actions}</div>
        ) : null}
      </header>
      {below}
    </>
  )
}
