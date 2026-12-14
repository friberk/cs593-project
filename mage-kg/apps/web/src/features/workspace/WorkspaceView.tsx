import { type ReactNode, useMemo } from 'react'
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
  EmptyTitle,
} from '@/components/ui/empty'
import { useCodeMapViewReady } from '@/features/code-map/persistence/useCodeMapViewPersistence'
import { toStructuralInput } from '@/features/code-map/projection/structuralTypes'
import type { Level } from '@/features/code-map/projection/types'
import { RepositoryCodeMap } from '@/features/code-map/RepositoryCodeMap'
import { drawableMap, useCodeMap } from '@/features/code-map/useCodeMap'
import { useLayers } from '@/features/code-map/useCodeMapStore'
import { useModel } from '@/features/code-map/useModel'
import { useRepositoryCommands } from '@/features/repositories/useRepositoryCommands'
import { useGetRepository } from '@/shared/api/generated/endpoints/repositories/repositories'
import type { RepositoryOut } from '@/shared/api/generated/model'
import { ProblemError } from '@/shared/api/mutator'
import { retryUnlessAnswered } from '@/shared/api/retry'
import { useMediaQuery } from '@/shared/hooks/useMediaQuery'
import { ShellHeader } from '@/shared/layout/ShellHeader'
import { cardSelectionOf, selectionDrawn } from './cardSelection'
import { DetailsCard } from './DetailsCard'
import { DetailsSheet } from './DetailsSheet'
import { WorkspaceHeader } from './WorkspaceHeader'

/** From this width the selected node's details float over the map as a card; below it they are a
 * sheet, because a card (384 px) would cover most of the map. */
const CARD_QUERY = '(min-width: 768px)'

type WorkspaceViewProps = {
  repoId: string
  /** The URL's `node`: the code map's selection, which the details card shows. */
  selected: string | null
  /** The URL's `level`. */
  level: Level
  onSelect: (id: string | null) => void
  onLevelChange: (level: Level) => void
}

/** The workspace of one repository, once the engine has said what that repository is. */
export function WorkspaceView({ repoId, ...rest }: WorkspaceViewProps) {
  const query = useGetRepository(repoId, {
    query: { retry: retryUnlessAnswered },
  })
  if (query.data) {
    return <LoadedWorkspace repository={query.data.data} {...rest} />
  }
  if (query.isPending) return <WorkspacePlaceholder />
  const unknown =
    query.error instanceof ProblemError && query.error.status === 404
  return unknown ? (
    <WorkspacePlaceholder>
      <Empty>
        <EmptyHeader>
          <EmptyTitle>
            <h1>Repository not found</h1>
          </EmptyTitle>
          <EmptyDescription>
            It may have been removed. Choose another repository in the sidebar.
          </EmptyDescription>
        </EmptyHeader>
      </Empty>
    </WorkspacePlaceholder>
  ) : (
    <WorkspacePlaceholder>
      <Empty>
        <EmptyHeader>
          <EmptyTitle>
            <h1>Could not load this repository</h1>
          </EmptyTitle>
          <EmptyDescription>
            The engine did not answer. Try again in a moment.
          </EmptyDescription>
        </EmptyHeader>
        <EmptyContent>
          <Button
            variant="outline"
            size="sm"
            onClick={() => void query.refetch()}
          >
            Try again
          </Button>
        </EmptyContent>
      </Empty>
    </WorkspacePlaceholder>
  )
}

// What the work area shows before there is a repository to show: only the section's name.
function WorkspacePlaceholder({ children }: { children?: ReactNode }) {
  return (
    <>
      <ShellHeader>
        <Breadcrumb>
          <BreadcrumbList>
            <BreadcrumbItem>
              <BreadcrumbPage>Repositories</BreadcrumbPage>
            </BreadcrumbItem>
          </BreadcrumbList>
        </Breadcrumb>
      </ShellHeader>
      <div
        aria-busy={children ? undefined : true}
        className="flex min-h-0 flex-1 items-center justify-center overflow-auto"
      >
        {children}
      </div>
    </>
  )
}

function LoadedWorkspace({
  repository,
  selected,
  level,
  onSelect,
  onLevelChange,
}: Omit<WorkspaceViewProps, 'repoId'> & { repository: RepositoryOut }) {
  useRepositoryCommands(repository)
  const card = useMediaQuery(CARD_QUERY)
  // One state for the header, the pane and the details, so that they never disagree.
  const codeMap = useCodeMap(repository)
  // The details describe a node of the map the canvas draws: with no map there is nothing to
  // select, so no card and no sheet. The map is the previous version's while a new one is made.
  const map = drawableMap(codeMap)
  // The sheet's links open the map's view (a node's ancestors): it waits, as the map does, until
  // the repository's saved view has been read. The card is the canvas's own, drawn only then.
  const viewRead = useCodeMapViewReady(repository.id)
  const behind = codeMap.kind === 'updating' || codeMap.kind === 'failed'
  // The structural model, read against the tree the map shows (none while it loads, and none for a
  // repository that has not been derived). The pane, the header's counts and the details all read
  // this one, so they never disagree.
  const { model } = useModel(repository.id, map?.treeId ?? null)
  const structural = useMemo(
    () => (model === null ? null : toStructuralInput(model)),
    [model],
  )
  // The details describe a node the map draws: a code node while Code is on, a component or `Not in
  // the model` while the model is drawn (Code on or off). With the code layer off the canvas shows
  // no code node, so its details have no map to describe: no card (the canvas's own) and no sheet.
  const layers = useLayers(repository.id)
  const detailed =
    selected !== null &&
    selectionDrawn(cardSelectionOf(selected), layers, model !== null)
  // The map takes the whole of the work area, and the selected node's details float over it. Models
  // are layers on the map, not a pane of their own (ADR 0028).
  return (
    <>
      <WorkspaceHeader
        repository={repository}
        codeMap={codeMap}
        level={level}
        onLevelChange={onLevelChange}
        model={model}
        structural={structural}
        onSelect={onSelect}
      />
      <div className="min-h-0 flex-1">
        <RepositoryCodeMap
          repository={repository}
          state={codeMap}
          structural={structural}
          selected={selected}
          level={level}
          onSelect={onSelect}
          onLevelChange={onLevelChange}
          details={
            card && detailed && map !== undefined ? (
              <DetailsCard
                repositoryId={repository.id}
                map={map}
                behind={behind}
                model={model}
                selected={selected}
                level={level}
                onSelect={onSelect}
              />
            ) : undefined
          }
        />
      </div>
      {card || !detailed || map === undefined || !viewRead ? null : (
        <DetailsSheet
          repositoryId={repository.id}
          map={map}
          behind={behind}
          model={model}
          selected={selected}
          level={level}
          onSelect={onSelect}
        />
      )}
    </>
  )
}
