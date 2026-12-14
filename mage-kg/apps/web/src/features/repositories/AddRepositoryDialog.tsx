import { keepPreviousData, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import {
  ArrowUpIcon,
  ChevronRightIcon,
  FolderGit2Icon,
  FolderIcon,
  FolderLockIcon,
  FolderXIcon,
} from 'lucide-react'
import { type RefObject, useEffect, useId, useRef, useState } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Command,
  CommandEmpty,
  CommandInput,
  CommandItem,
  CommandList,
  CommandShortcut,
} from '@/components/ui/command'
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from '@/components/ui/empty'
import { Skeleton } from '@/components/ui/skeleton'
import { Spinner } from '@/components/ui/spinner'
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from '@/components/ui/tooltip'
import {
  getBrowseDirectoriesQueryOptions,
  useBrowseDirectories,
} from '@/shared/api/generated/endpoints/browse/browse'
import {
  getGetRepositoryQueryKey,
  getListRepositoriesQueryKey,
  type getRepositoryResponseSuccess,
  useAddRepository,
  useListRepositories,
} from '@/shared/api/generated/endpoints/repositories/repositories'
import { detectPlatform, matchShortcut } from '@/shared/commands/registry'
import { searchForRepository } from '@/shared/routing/searchForRepository'
import { pageHeading } from '@/shared/ui/pageHeading'
import { useAddRepositoryDialog } from './addRepositoryStore'
import { FolderCrumbs } from './FolderCrumbs'
import {
  type Failure,
  failureOf,
  failureText,
  InlineProblem,
  slugOf,
} from './InlineProblem'
import { pathCrumbs } from './pathCrumbs'

type ChoosePath = () => Promise<string | null>

const PARENT_SHORTCUT = { key: 'ArrowUp', mod: true } as const
const ADD_SHORTCUT = { key: 'Enter', mod: true } as const

// The engine refuses these for this folder, so pressing Add again cannot work until it changes.
const FINAL_FOR_FOLDER = new Set([
  'folder-not-allowed',
  'bare-repository',
  'repository-already-added',
])

const MAC_PRIVACY =
  'If macOS asked whether MAGE may open this folder and access was not allowed, allow it in System Settings ›\u00a0Privacy & Security › Files and Folders, then try again.'
const OTHER_PRIVACY =
  'Check that your user can read this folder, then try again.'

function privacyAdvice(): string {
  return detectPlatform() === 'mac' ? MAC_PRIVACY : OTHER_PRIVACY
}

const folderPlurals = new Intl.PluralRules('en-US')
const count = new Intl.NumberFormat('en-US')

/**
 * The one dialog that adds a repository: walk folders the way a file panel works, from where the
 * engine starts up to `/`, open the folder with the code, press Add. Any folder the engine can read
 * can be added; git is shown as information. `choosePath` is the native folder picker (desktop
 * only); without it there is no "Choose folder…" button.
 */
export function AddRepositoryDialog({
  choosePath,
}: {
  choosePath?: ChoosePath
}) {
  const open = useAddRepositoryDialog((state) => state.open)
  const setOpen = useAddRepositoryDialog((state) => state.setOpen)
  // After an add the workspace heading takes focus, not whatever opened the dialog.
  const added = useRef(false)
  const filterRef = useRef<HTMLInputElement>(null)
  useEffect(() => {
    if (open) added.current = false
  }, [open])

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent
        className="gap-3 sm:max-w-lg"
        // Not autoFocus on the input: the dialog could then not tell what had focus before it.
        initialFocus={filterRef}
        finalFocus={() => (added.current ? (pageHeading() ?? true) : true)}
      >
        <AddRepositoryForm
          filterRef={filterRef}
          choosePath={choosePath}
          onAdded={() => {
            added.current = true
          }}
          close={() => setOpen(false)}
        />
      </DialogContent>
    </Dialog>
  )
}

function AddRepositoryForm({
  filterRef,
  choosePath,
  onAdded,
  close,
}: {
  filterRef: RefObject<HTMLInputElement | null>
  choosePath?: ChoosePath
  onAdded: () => void
  close: () => void
}) {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const candidateId = useId()
  const problemId = useId()
  const chooseRef = useRef<HTMLButtonElement>(null)
  const addRef = useRef<HTMLButtonElement>(null)
  const focusAddNext = useRef(false)

  // The folder asked for; undefined asks for the engine's start folder.
  const [path, setPath] = useState<string>()
  const [filter, setFilter] = useState('')
  const [failure, setFailure] = useState<Failure | null>(null)
  // Where the problem came from. Add's own refusal is about the folder Add would add; the picker's
  // is about another folder, while the list stays on this one and Add still adds it.
  const [failureOfAdd, setFailureOfAdd] = useState(false)
  function fail(error: unknown, ofAdd: boolean) {
    setFailure(failureOf(error))
    setFailureOfAdd(ofAdd)
  }

  const browse = useBrowseDirectories(
    path === undefined ? undefined : { path },
    // A person is looking at the answer: show a refusal at once, and keep the old rows while the
    // next folder loads.
    { query: { placeholderData: keepPreviousData, retry: false } },
  )
  const listing = browse.data?.data
  const moving = browse.isPlaceholderData
  const places = useRemembered(listing?.places)
  const current = path ?? listing?.path

  const repositories = useListRepositories().data?.data
  const added = new Set(repositories?.map((repository) => repository.path))

  const add = useAddRepository({
    mutation: {
      // Even when the dialog was closed meanwhile, the new repository is known at once.
      onSuccess: ({ data, headers }) => {
        queryClient.setQueryData<getRepositoryResponseSuccess>(
          getGetRepositoryQueryKey(data.repository.id),
          { data: data.repository, status: 200, headers },
        )
        void queryClient.invalidateQueries({
          queryKey: getListRepositoriesQueryKey(),
        })
      },
    },
  })

  const crumbs = current === undefined ? [] : pathCrumbs(current)
  const parent = crumbs.length > 1 ? crumbs.at(-2)?.path : undefined
  const wayOut = parent ?? places[0]?.path ?? '/'
  // The candidate is the folder the path bar ends on, once the engine has listed it.
  const candidate = current !== undefined && !browse.isError
  const listed = candidate && listing !== undefined && !moving
  const isRepository = listed && listing.is_git_repository
  // Add's own problem is what describes Add while it shows (the picker's does not).
  const addProblem = failure !== null && failureOfAdd
  // The engine refused this folder, the one Add would add, for good.
  const slug = addProblem ? slugOf(failure) : undefined
  const refused = slug !== undefined && FINAL_FOR_FOLDER.has(slug)
  const canAdd = listed && !add.isPending && !refused

  // After the picker the user is done choosing: the next thing to press is Add.
  useEffect(() => {
    if (focusAddNext.current && canAdd) {
      focusAddNext.current = false
      addRef.current?.focus()
    }
  })

  function goTo(next: string) {
    setPath(next)
    setFilter('')
    setFailure(null)
  }

  function submit() {
    if (!canAdd || current === undefined) return
    setFailure(null)
    add.mutate(
      { data: { path: current } },
      {
        onSuccess: async ({ data }) => {
          onAdded()
          await navigate({
            to: '/repos/$repoId',
            params: { repoId: data.repository.id },
            search: (prev) => searchForRepository(prev, false),
          })
          close()
        },
        onError: (error) => fail(error, true),
      },
    )
  }

  async function choose() {
    if (!choosePath) return
    let chosen: string | null
    try {
      chosen = await choosePath()
    } catch (error) {
      fail(error, false)
      return
    }
    if (chosen === null) {
      chooseRef.current?.focus()
      return
    }
    try {
      // Only a folder the engine can list becomes the current one; a refusal leaves the list where
      // it was and is shown beside it.
      // Not retried: a person is waiting, and a refusal is the engine's answer.
      await queryClient.fetchQuery({
        ...getBrowseDirectoriesQueryOptions({ path: chosen }),
        retry: false,
      })
    } catch (error) {
      fail(error, false)
      return
    }
    focusAddNext.current = true
    setPath(chosen)
    setFilter('')
    setFailure(null)
  }

  function onKeyDownCapture(event: React.KeyboardEvent) {
    const platform = detectPlatform()
    if (matchShortcut(event.nativeEvent, PARENT_SHORTCUT, platform)) {
      event.preventDefault()
      if (parent !== undefined && !add.isPending) goTo(parent)
    } else if (matchShortcut(event.nativeEvent, ADD_SHORTCUT, platform)) {
      // Not the list's own Enter, which opens the highlighted folder.
      event.preventDefault()
      event.stopPropagation()
      submit()
    }
  }

  const entries = listing?.entries ?? []

  return (
    <div className="grid gap-3" onKeyDownCapture={onKeyDownCapture}>
      <DialogHeader>
        <DialogTitle>Add repository</DialogTitle>
        <DialogDescription>
          Choose a folder with code. MAGE reads it in place and never changes
          it.
        </DialogDescription>
      </DialogHeader>

      <div className="flex min-h-7 min-w-0 items-center gap-1.5">
        <Tooltip>
          <TooltipTrigger
            render={
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label="Parent folder"
                disabled={parent === undefined || add.isPending}
                onClick={() => parent !== undefined && goTo(parent)}
              />
            }
          >
            <ArrowUpIcon />
          </TooltipTrigger>
          <TooltipContent side="bottom">Parent folder</TooltipContent>
        </Tooltip>
        {places.map((place) => (
          <Button
            key={place.path}
            // Outlined, so a place reads as a jump and not as the first crumb beside it.
            variant="outline"
            size="sm"
            className="shrink-0"
            disabled={add.isPending}
            onClick={() => goTo(place.path)}
          >
            {place.name}
          </Button>
        ))}
        {current === undefined ? (
          // A start folder the engine could not list leaves no path to show, and no placeholder.
          browse.isError ? null : (
            <Skeleton className="h-4 w-48" />
          )
        ) : (
          <FolderCrumbs
            path={current}
            disabled={add.isPending}
            onNavigate={goTo}
          />
        )}
        {moving ? <Spinner aria-label="Loading folder" /> : null}
        {isRepository && !moving ? (
          <Badge variant="outline">Repository</Badge>
        ) : null}
      </div>

      <Command
        label="Filter folders"
        className="h-auto rounded-lg border bg-transparent p-0"
        // cmdk's own matching is fuzzy; a folder is found by the letters in its name.
        filter={(value, search) =>
          value.toLowerCase().includes(search.trim().toLowerCase()) ? 1 : 0
        }
      >
        <CommandInput
          ref={filterRef}
          placeholder="Filter folders"
          value={filter}
          onValueChange={setFilter}
        />
        {browse.isError ? (
          <FolderProblem
            failure={failureOf(browse.error)}
            onRetry={() => void browse.refetch()}
            onParent={
              // The way out: the parent, else the first place, else (nothing was ever listed, so
              // there is no path bar to use) the filesystem root.
              wayOut !== current ? () => goTo(wayOut) : undefined
            }
          />
        ) : listing === undefined ? (
          <div aria-busy="true" className="grid h-72 content-start gap-1 p-1">
            {Array.from({ length: 5 }, (_, row) => (
              <Skeleton key={row} className="h-8" />
            ))}
          </div>
        ) : entries.length === 0 ? (
          <Empty className="h-72 rounded-none p-6">
            <EmptyHeader>
              <EmptyTitle>No folders here</EmptyTitle>
              <EmptyDescription>
                This folder has no subfolders. Hidden folders are not listed.
              </EmptyDescription>
            </EmptyHeader>
          </Empty>
        ) : (
          <CommandList
            label="Folders"
            aria-busy={moving}
            className="h-[min(18rem,45svh)] max-h-none"
          >
            <CommandEmpty>{`No folders match "${filter}"`}</CommandEmpty>
            {entries.map((entry) => (
              <CommandItem
                key={entry.path}
                value={entry.name}
                disabled={add.isPending}
                onSelect={() => goTo(entry.path)}
              >
                {entry.is_git_repository ? (
                  <FolderGit2Icon className="size-4" />
                ) : (
                  <FolderIcon className="size-4" />
                )}
                <span className="truncate">{entry.name}</span>
                {/* The shortcut slot is where the row keeps what it knows about the folder. */}
                <CommandShortcut className="flex items-center gap-1.5 tracking-normal">
                  {added.has(entry.path) ? (
                    <Badge variant="outline">Added</Badge>
                  ) : null}
                  {entry.is_git_repository ? (
                    <Badge variant="outline">Repository</Badge>
                  ) : null}
                  <ChevronRightIcon className="size-3.5 text-muted-foreground" />
                </CommandShortcut>
              </CommandItem>
            ))}
          </CommandList>
        )}
      </Command>

      <p className="min-h-4 text-muted-foreground">
        {listing && !browse.isError ? (
          <>
            <span className="font-sans tabular-nums">
              {count.format(entries.length)}
            </span>{' '}
            {folderPlurals.select(entries.length) === 'one'
              ? 'folder'
              : 'folders'}{' '}
            · hidden folders not shown
          </>
        ) : null}
      </p>

      {failure ? (
        <AddProblem
          id={problemId}
          failure={failure}
          onOpen={async (repositoryId) => {
            await navigate({
              to: '/repos/$repoId',
              params: { repoId: repositoryId },
              search: (prev) => searchForRepository(prev, false),
            })
            close()
          }}
        />
      ) : null}

      {/* While Add's own problem shows, it describes Add and the candidate line (which would say "Adds
          <path>" beside a problem that often holds the same long path) steps aside. */}
      {addProblem ? null : (
        <p id={candidateId} className="min-w-0 text-muted-foreground">
          {candidate ? (
            <>
              Adds <span className="font-mono break-all">{current}</span>
            </>
          ) : (
            'Choose a folder to add.'
          )}
        </p>
      )}

      {/* The buttons stay in the order they are drawn and Tab walks them (no CSS `order`): Choose
          folder… at the left, Cancel then Add at the right; stacked on a phone, in the same order. */}
      <DialogFooter className="flex-col sm:flex-row sm:items-center sm:justify-end">
        {choosePath ? (
          <Button
            ref={chooseRef}
            variant="outline"
            disabled={add.isPending}
            onClick={() => void choose()}
            className="sm:mr-auto"
          >
            Choose folder…
          </Button>
        ) : null}
        <DialogClose render={<Button variant="outline" />}>Cancel</DialogClose>
        <Button
          ref={addRef}
          disabled={!canAdd}
          // While the request is out, focus stays on the button it was pressed on.
          focusableWhenDisabled={add.isPending}
          aria-describedby={addProblem ? problemId : candidateId}
          onClick={submit}
        >
          {add.isPending ? (
            <>
              <Spinner aria-hidden="true" data-icon="inline-start" />
              Adding…
            </>
          ) : (
            'Add'
          )}
        </Button>
      </DialogFooter>
    </div>
  )
}

/** The places of the last listing, so a way back stays while the next folder fails. */
function useRemembered<T>(places: T[] | undefined): T[] {
  const remembered = useRef<T[]>([])
  useEffect(() => {
    if (places) remembered.current = places
  }, [places])
  return places ?? remembered.current
}

/** The list area when the engine would not list a folder. */
function FolderProblem({
  failure,
  onRetry,
  onParent,
}: {
  failure: Failure
  onRetry: () => void
  onParent?: () => void
}) {
  const { title, detail } = failureText(failure)
  const slug = slugOf(failure)
  const unreadable = slug === 'directory-unreadable'
  const retry = unreadable || failure.kind !== 'problem'
  const Icon = unreadable ? FolderLockIcon : FolderXIcon

  return (
    <Empty className="h-72 rounded-none p-6">
      <EmptyHeader>
        <EmptyMedia variant="icon">
          <Icon aria-hidden="true" />
        </EmptyMedia>
        <EmptyTitle>{title}</EmptyTitle>
        <EmptyDescription>{detail}</EmptyDescription>
        {unreadable ? (
          <EmptyDescription>{privacyAdvice()}</EmptyDescription>
        ) : null}
      </EmptyHeader>
      <EmptyContent className="flex-row justify-center">
        {retry ? (
          <Button variant="outline" size="sm" onClick={onRetry}>
            Try again
          </Button>
        ) : null}
        {onParent ? (
          <Button variant="outline" size="sm" onClick={onParent}>
            Parent folder
          </Button>
        ) : null}
      </EmptyContent>
    </Empty>
  )
}

/** The engine's answer to Add (or to the folder the picker chose), with what can be done next. */
function AddProblem({
  id,
  failure,
  onOpen,
}: {
  id: string
  failure: Failure
  onOpen: (repositoryId: string) => void
}) {
  const slug = slugOf(failure)
  const problem = failure.kind === 'problem' ? failure.problem : undefined

  let actions: React.ReactNode
  if (slug === 'repository-already-added' && problem?.repository_id) {
    const repositoryId = problem.repository_id
    actions = (
      <Button
        variant="link"
        size="sm"
        // Below `sm` the action sits under the detail: its own padding is taken back so the text
        // lines up with the detail's.
        className="max-sm:-ml-2"
        onClick={() => onOpen(repositoryId)}
      >
        Open repository
      </Button>
    )
  }

  return (
    <InlineProblem id={id} failure={failure} actions={actions}>
      {slug === 'directory-unreadable' ? (
        <p className="text-muted-foreground">{privacyAdvice()}</p>
      ) : null}
    </InlineProblem>
  )
}
