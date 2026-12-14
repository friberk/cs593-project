import { PlusIcon } from 'lucide-react'
import type { ReactNode } from 'react'
import { commandShortcut } from '@/app/commands/appCommands'
import {
  Breadcrumb,
  BreadcrumbItem,
  BreadcrumbList,
  BreadcrumbPage,
} from '@/components/ui/breadcrumb'
import { Button } from '@/components/ui/button'
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from '@/components/ui/empty'
import { Item, ItemActions, ItemContent, ItemGroup } from '@/components/ui/item'
import { Skeleton } from '@/components/ui/skeleton'
import { useAddRepositoryDialog } from '@/features/repositories/addRepositoryStore'
import { useListRepositories } from '@/shared/api/generated/endpoints/repositories/repositories'
import { ShortcutKeys } from '@/shared/commands/ShortcutKeys'
import { ShellHeader } from '@/shared/layout/ShellHeader'

type ShortcutRow = { label: string; keys: ReactNode }

const SHORTCUTS: ShortcutRow[] = [
  {
    label: 'Open the command palette',
    keys: <ShortcutKeys shortcut={commandShortcut('palette.open')} />,
  },
  {
    label: 'Toggle the sidebar',
    keys: <ShortcutKeys shortcut={commandShortcut('sidebar.toggle')} />,
  },
]

export function Landing() {
  const openAdd = useAddRepositoryDialog((state) => state.setOpen)
  const repositories = useListRepositories()
  // The page says what is true: nothing about repositories until the engine has answered, and the
  // failure when it could not.
  const known = repositories.data?.data
  const hasRepositories = known !== undefined && known.length > 0

  return (
    <>
      <ShellHeader>
        <Breadcrumb>
          <BreadcrumbList>
            <BreadcrumbItem>
              <BreadcrumbPage>Home</BreadcrumbPage>
            </BreadcrumbItem>
          </BreadcrumbList>
        </Breadcrumb>
      </ShellHeader>
      <div className="flex min-h-0 flex-1 overflow-auto">
        <Empty
          aria-busy={repositories.isPending ? true : undefined}
          className="gap-8 px-4 py-12"
        >
          <EmptyHeader className="gap-2">
            <EmptyMedia
              aria-hidden="true"
              className="mb-3 size-10 rounded-lg bg-primary text-base font-semibold text-primary-foreground"
            >
              M
            </EmptyMedia>
            <p className="text-lg font-semibold tracking-wide">MAGE</p>
            {known !== undefined ? (
              <>
                <EmptyTitle className="text-base text-balance">
                  <h1>
                    {hasRepositories
                      ? 'Open a repository'
                      : 'Add a repository to get started'}
                  </h1>
                </EmptyTitle>
                <EmptyDescription className="max-w-xs">
                  {hasRepositories
                    ? 'Choose one in the sidebar, or add another.'
                    : 'MAGE indexes a local git repository into a code map and derives models you can read as layers on that map.'}
                </EmptyDescription>
              </>
            ) : repositories.isPending ? (
              <>
                {/* The page has its heading in every state; while the list loads it is only
                    for assistive technology, and the skeleton stands in for the rest. */}
                <h1 className="sr-only">Loading repositories</h1>
                <Skeleton className="h-5 w-56" />
                <Skeleton className="h-4 w-64" />
              </>
            ) : (
              <>
                <EmptyTitle className="text-base text-balance">
                  <h1>Could not load repositories</h1>
                </EmptyTitle>
                <EmptyDescription className="max-w-xs">
                  The engine did not answer. Try again in a moment.
                </EmptyDescription>
              </>
            )}
          </EmptyHeader>
          <EmptyContent>
            {known !== undefined ? (
              // With repositories present the sidebar holds the main path, so this steps back.
              <Button
                variant={hasRepositories ? 'secondary' : 'default'}
                onClick={() => openAdd(true)}
              >
                <PlusIcon data-icon="inline-start" />
                Add repository
              </Button>
            ) : repositories.isPending ? (
              <Skeleton className="h-7 w-32" />
            ) : (
              <Button
                variant="link"
                size="sm"
                onClick={() => void repositories.refetch()}
              >
                Try again
              </Button>
            )}
          </EmptyContent>
          <section
            aria-labelledby="landing-shortcuts"
            className="flex w-full max-w-xs flex-col gap-2 text-left"
          >
            <h2
              id="landing-shortcuts"
              className="px-3 text-xs font-medium text-muted-foreground"
            >
              Keyboard shortcuts
            </h2>
            <ItemGroup className="gap-0 rounded-lg border">
              {SHORTCUTS.map((shortcut) => (
                <Item
                  key={shortcut.label}
                  role="listitem"
                  size="xs"
                  className="rounded-none border-0 not-last:border-b not-last:border-border"
                >
                  <ItemContent>{shortcut.label}</ItemContent>
                  <ItemActions>{shortcut.keys}</ItemActions>
                </Item>
              ))}
            </ItemGroup>
          </section>
        </Empty>
      </div>
    </>
  )
}
