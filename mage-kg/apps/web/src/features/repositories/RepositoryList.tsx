import { Link, useNavigate, useParams } from '@tanstack/react-router'
import {
  CircleStopIcon,
  EllipsisIcon,
  PlusIcon,
  RotateCcwIcon,
  Trash2Icon,
} from 'lucide-react'
import { type ReactNode, useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import {
  SidebarGroup,
  SidebarGroupAction,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarMenu,
  SidebarMenuAction,
  SidebarMenuBadge,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarMenuSkeleton,
  useSidebar,
} from '@/components/ui/sidebar'
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from '@/components/ui/tooltip'
import { useListRepositories } from '@/shared/api/generated/endpoints/repositories/repositories'
import type { RepositoryOut } from '@/shared/api/generated/model'
import {
  isLargeFolder,
  LARGE_FOLDER_NOTICE,
  skipsSentence,
} from '@/shared/format/version'
import { searchForRepository } from '@/shared/routing/searchForRepository'
import { useAddRepositoryDialog } from './addRepositoryStore'
import { describeStatus } from './describeStatus'
import { RemoveRepositoryDialog } from './RemoveRepositoryDialog'
import { RepositoryStatus, StatusGlyph } from './RepositoryStatus'
import { useRepositoryActions } from './useRepositoryActions'

// A name is found where the eye expects it, whatever its letter case.
function byName(a: RepositoryOut, b: RepositoryOut): number {
  const left = a.name.toLowerCase()
  const right = b.name.toLowerCase()
  if (left === right) return a.id < b.id ? -1 : 1
  return left < right ? -1 : 1
}

/** The sidebar's Repositories group: every repository, its state and its actions. */
export function RepositoryList() {
  const query = useListRepositories()
  const openAdd = useAddRepositoryDialog((state) => state.setOpen)
  const navigate = useNavigate()
  const openRepoId = useParams({ strict: false }).repoId
  const repositories = query.data?.data.toSorted(byName)

  const links = useRef(new Map<string, HTMLElement>())
  const menuTriggers = useRef(new Map<string, HTMLElement>())
  const addAction = useRef<HTMLButtonElement>(null)
  // Where focus goes once the removal dialog closes: the neighbouring row after a removal.
  const afterRemoval = useRef<HTMLElement | null>(null)
  // The repository as it was when asked about, and which opening this is: each opening is a new
  // dialog, so nothing (an earlier failure) carries over from one to the next.
  const [removing, setRemoving] = useState<RepositoryOut | null>(null)
  const [openings, setOpenings] = useState(0)
  const [removeOpen, setRemoveOpen] = useState(false)
  // What the dialog says follows the live list (a scan may start while it is open); the repository
  // as asked about stands in once it is gone from the list.
  const removingNow =
    repositories?.find((row) => row.id === removing?.id) ?? removing

  function askToRemove(repository: RepositoryOut) {
    afterRemoval.current = null
    setRemoving(repository)
    setOpenings((count) => count + 1)
    setRemoveOpen(true)
  }

  function removed(repository: RepositoryOut) {
    const rows = repositories ?? []
    const index = rows.findIndex((row) => row.id === repository.id)
    const neighbour = rows[index + 1] ?? rows[index - 1]
    afterRemoval.current =
      (neighbour ? links.current.get(neighbour.id) : undefined) ??
      addAction.current
    if (openRepoId === repository.id) void navigate({ to: '/' })
  }

  let content: ReactNode
  if (query.isPending) {
    content = (
      <SidebarMenu aria-busy="true">
        {[0, 1, 2].map((placeholder) => (
          <SidebarMenuItem key={placeholder}>
            <SidebarMenuSkeleton />
          </SidebarMenuItem>
        ))}
      </SidebarMenu>
    )
  } else if (repositories === undefined) {
    content = (
      <div className="flex flex-col items-start gap-1 px-2 py-1 group-data-[collapsible=icon]:hidden">
        <p className="text-muted-foreground">Could not load repositories</p>
        <Button
          variant="link"
          size="sm"
          className="h-auto p-0"
          onClick={() => void query.refetch()}
        >
          Try again
        </Button>
      </div>
    )
  } else if (repositories.length === 0) {
    content = (
      <p className="px-2 py-1 text-muted-foreground group-data-[collapsible=icon]:hidden">
        No repositories yet
      </p>
    )
  } else {
    content = (
      <SidebarMenu>
        {repositories.map((repository) => (
          <RepositoryRow
            key={repository.id}
            repository={repository}
            active={repository.id === openRepoId}
            linkRef={(element) => {
              if (element) links.current.set(repository.id, element)
              else links.current.delete(repository.id)
            }}
            triggerRef={(element) => {
              if (element) menuTriggers.current.set(repository.id, element)
              else menuTriggers.current.delete(repository.id)
            }}
            onRemove={() => askToRemove(repository)}
          />
        ))}
      </SidebarMenu>
    )
  }

  return (
    // A named group, busy until the list has loaded, so a test or a screen reader can tell when it
    // is ready.
    <SidebarGroup
      role="group"
      aria-label="Repositories"
      aria-busy={query.isPending}
    >
      <SidebarGroupLabel>
        Repositories
        {repositories && repositories.length > 0 ? (
          <span className="ml-1.5 font-sans tabular-nums">
            {repositories.length}
          </span>
        ) : null}
      </SidebarGroupLabel>
      <Tooltip>
        <TooltipTrigger
          render={
            <SidebarGroupAction
              ref={addAction}
              aria-label="Add repository"
              className="top-2.5"
              onClick={() => openAdd(true)}
            />
          }
        >
          <PlusIcon />
        </TooltipTrigger>
        <TooltipContent side="right">Add repository</TooltipContent>
      </Tooltip>
      <SidebarGroupContent>{content}</SidebarGroupContent>
      {removing && removingNow ? (
        <RemoveRepositoryDialog
          key={openings}
          repository={removingNow}
          open={removeOpen}
          onOpenChange={setRemoveOpen}
          onRemoved={removed}
          finalFocus={() =>
            afterRemoval.current ??
            menuTriggers.current.get(removing.id) ??
            true
          }
        />
      ) : null}
    </SidebarGroup>
  )
}

function RepositoryRow({
  repository,
  active,
  linkRef,
  triggerRef,
  onRemove,
}: {
  repository: RepositoryOut
  active: boolean
  linkRef: (element: HTMLElement | null) => void
  triggerRef: (element: HTMLElement | null) => void
  onRemove: () => void
}) {
  const { isMobile } = useSidebar()
  const status = describeStatus(repository)
  const actions = useRepositoryActions(repository)

  return (
    <SidebarMenuItem>
      <SidebarMenuButton
        render={
          <Link
            ref={linkRef}
            to="/repos/$repoId"
            params={{ repoId: repository.id }}
            search={(prev) => searchForRepository(prev, active)}
          />
        }
        isActive={active}
        // Room for the value at the right edge, which the menu action takes over on hover.
        className="group-has-data-[sidebar=menu-action]/menu-item:pr-38 md:group-has-data-[sidebar=menu-action]/menu-item:pr-30"
        tooltip={{
          hidden: isMobile,
          children: <RowTooltip repository={repository} />,
        }}
      >
        <StatusGlyph state={status.state} />
        <span className="truncate">{repository.name}</span>
        {status.phrase === '' ? null : (
          <span className="sr-only">, {status.phrase}</span>
        )}
      </SidebarMenuButton>
      {/* The value and the menu action share the right edge: the action replaces the value while
          it shows (hover, focus inside, menu open). The value stays in the glyph's row name. A
          ready repository has none: its row is its name. */}
      {status.value === '' ? null : (
        <SidebarMenuBadge
          aria-hidden="true"
          className="right-7 font-sans tabular-nums text-muted-foreground md:right-1 md:group-focus-within/menu-item:hidden md:group-hover/menu-item:hidden md:group-has-[[aria-expanded=true]]/menu-item:hidden"
        >
          {status.value}
        </SidebarMenuBadge>
      )}
      <DropdownMenu>
        <DropdownMenuTrigger
          render={
            <SidebarMenuAction
              ref={triggerRef}
              showOnHover
              aria-label={`More for ${repository.name}`}
            />
          }
        >
          <EllipsisIcon />
        </DropdownMenuTrigger>
        <DropdownMenuContent side="right" align="start" className="w-auto">
          {actions.scanning ? (
            <DropdownMenuItem
              disabled={actions.pending}
              onClick={actions.stopScan}
            >
              <CircleStopIcon />
              Stop scan
            </DropdownMenuItem>
          ) : (
            <DropdownMenuItem
              disabled={actions.pending || actions.deriving}
              onClick={actions.rescan}
            >
              <RotateCcwIcon />
              Rescan
            </DropdownMenuItem>
          )}
          <DropdownMenuSeparator />
          <DropdownMenuItem variant="destructive" onClick={onRemove}>
            <Trash2Icon />
            Remove repository
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </SidebarMenuItem>
  )
}

function RowTooltip({ repository }: { repository: RepositoryOut }) {
  const { tree, observation } = repository
  const skipped = observation?.skipped ?? []
  const { reason } = describeStatus(repository)
  return (
    <div className="flex max-w-64 flex-col gap-0.5">
      <p className="font-medium">{repository.name}</p>
      <p className="font-mono break-all text-background/70">
        {repository.path}
      </p>
      <RepositoryStatus repository={repository} toned={false} />
      {reason === null ? null : (
        <p className="wrap-anywhere text-background/70">{reason}</p>
      )}
      {skipped.length > 0 ? (
        <p className="text-background/70">{skipsSentence(skipped)}</p>
      ) : null}
      {isLargeFolder(tree) ? (
        <p className="text-background/70">{LARGE_FOLDER_NOTICE}</p>
      ) : null}
      {repository.updates === 'limited' ? (
        <p className="text-background/70">Live updates limited</p>
      ) : null}
    </div>
  )
}
