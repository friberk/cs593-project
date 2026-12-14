import { Link } from '@tanstack/react-router'
import { cn } from 'cn'
import { SearchIcon, SettingsIcon } from 'lucide-react'
import { commandShortcut } from '@/app/commands/appCommands'
import { Button } from '@/components/ui/button'
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarRail,
  useSidebar,
} from '@/components/ui/sidebar'
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from '@/components/ui/tooltip'
import { RepositoryList } from '@/features/repositories/RepositoryList'
import { ariaKeyShortcut, detectPlatform } from '@/shared/commands/registry'
import { ShortcutKeys } from '@/shared/commands/ShortcutKeys'
import { dragRegion } from '@/shared/platform/desktop'
import { ThemeToggle } from '@/shared/theme/ThemeToggle'

export function AppSidebar({ onSearch }: { onSearch: () => void }) {
  const shortcut = commandShortcut('palette.open')
  const { isMobile, state } = useSidebar()
  // In the icon rail the footer stacks, so a tooltip above one button would cover the other.
  const tooltipSide = state === 'collapsed' && !isMobile ? 'right' : 'top'

  return (
    <Sidebar collapsible="icon">
      <nav aria-label="Main" className="flex min-h-0 flex-1 flex-col">
        <SidebarHeader
          // On desktop the traffic lights float over this strip, so the wordmark starts after them.
          // The strip is 48px with its hairline, like the shell header's. Over the icon rail it
          // takes the page surface and covers the rail's right hairline, so neither a line nor a
          // grey surface runs under the lights.
          className={cn(
            'h-12 shrink-0 border-b border-sidebar-border pb-0 desktop:pl-22',
            'desktop:group-data-[collapsible=icon]:relative desktop:group-data-[collapsible=icon]:z-10',
            'desktop:group-data-[collapsible=icon]:-mr-px desktop:group-data-[collapsible=icon]:bg-background',
            'desktop:group-data-[collapsible=icon]:pl-2',
          )}
          {...dragRegion()}
        >
          <SidebarMenu>
            <SidebarMenuItem>
              <SidebarMenuButton
                render={<Link to="/" />}
                tooltip="MAGE"
                // The icon rail is narrower than the lights; its tile would sit under them.
                className="gap-2.5 p-1 group-data-[collapsible=icon]:p-1! desktop:group-data-[collapsible=icon]:invisible"
              >
                <span
                  aria-hidden="true"
                  className="flex size-6 shrink-0 items-center justify-center rounded-md bg-sidebar-primary font-semibold text-sidebar-primary-foreground"
                >
                  M
                </span>
                <span className="font-semibold tracking-wide">MAGE</span>
              </SidebarMenuButton>
            </SidebarMenuItem>
          </SidebarMenu>
        </SidebarHeader>

        <SidebarContent>
          <SidebarGroup className="pt-2">
            <SidebarMenu>
              <SidebarMenuItem>
                <SidebarMenuButton
                  tooltip="Search"
                  aria-keyshortcuts={ariaKeyShortcut(
                    shortcut,
                    detectPlatform(),
                  )}
                  onClick={onSearch}
                  className="text-muted-foreground hover:text-sidebar-accent-foreground"
                >
                  <SearchIcon />
                  <span>Search</span>
                  <ShortcutKeys
                    shortcut={shortcut}
                    aria-hidden="true"
                    className="ml-auto opacity-0 group-focus-within/menu-item:opacity-100 group-hover/menu-item:opacity-100 group-data-[collapsible=icon]:hidden motion-safe:transition-opacity"
                  />
                </SidebarMenuButton>
              </SidebarMenuItem>
            </SidebarMenu>
          </SidebarGroup>

          <RepositoryList />
        </SidebarContent>

        <SidebarFooter className="flex-row items-center border-t border-sidebar-border group-data-[collapsible=icon]:flex-col">
          <Tooltip>
            <TooltipTrigger
              render={
                <Button
                  variant="ghost"
                  size="icon-sm"
                  aria-label="Settings"
                  // the tooltip is not read to assistive technology, so the button says it itself
                  aria-description="Coming soon"
                  // A placeholder until there is something to set (ADR 0023): it has no handler.
                />
              }
            >
              <SettingsIcon />
            </TooltipTrigger>
            <TooltipContent side={tooltipSide}>Settings</TooltipContent>
          </Tooltip>
          <ThemeToggle tooltipSide={tooltipSide} />
        </SidebarFooter>
      </nav>
      {/* Below the title bar on desktop, where the lights hover over the rail's edge. */}
      <SidebarRail className="desktop:top-12" />
    </Sidebar>
  )
}
