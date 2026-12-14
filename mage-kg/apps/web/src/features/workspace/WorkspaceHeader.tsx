import {
  BoxesIcon,
  CircleStopIcon,
  CopyIcon,
  EllipsisIcon,
  RotateCcwIcon,
} from 'lucide-react'
import {
  Breadcrumb,
  BreadcrumbItem,
  BreadcrumbList,
  BreadcrumbPage,
  BreadcrumbSeparator,
} from '@/components/ui/breadcrumb'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from '@/components/ui/tooltip'
import { CanvasOptions } from '@/features/code-map/controls/CanvasOptions'
import { drawsModel, menuMarks } from '@/features/code-map/layers'
import { useCodeMapViewReady } from '@/features/code-map/persistence/useCodeMapViewPersistence'
import type { StructuralInput } from '@/features/code-map/projection/structuralTypes'
import type { CodeMapInput, Level } from '@/features/code-map/projection/types'
import { type CodeMapState, drawableMap } from '@/features/code-map/useCodeMap'
import { useCodeMapStore, useLayers } from '@/features/code-map/useCodeMapStore'
import { useLayerCounts } from '@/features/code-map/useLayerCounts'
import { useViewHidden } from '@/features/code-map/useViewHidden'
import { useRepositoryActionFailures } from '@/features/repositories/repositoryActions'
import { useRepositoryActions } from '@/features/repositories/useRepositoryActions'
import type { RepositoryOut } from '@/shared/api/generated/model'
import type { ModelOut } from '@/shared/api/generated/model/modelOut'
import { UnavailableAction } from '@/shared/components/UnavailableAction'
import { ShellHeader } from '@/shared/layout/ShellHeader'
import { pageHeadingRef } from '@/shared/ui/pageHeading'
import { runNodeId } from './cardSelection'
import { MetaLine } from './MetaLine'

export type WorkspaceHeaderProps = {
  repository: RepositoryOut
  /** The code map's state, which the page asks for once (`useCodeMap`), so that the strip and the
   * canvas never disagree. */
  codeMap: CodeMapState
  /** The URL's `level`, which the "…" menu chooses. */
  level: Level
  onLevelChange: (level: Level) => void
  /** The structural model against the map's tree (`useModel`), if the repository has one. */
  model: ModelOut | null
  /** That model in the projection's vocabulary: the menu's counts are read against it. */
  structural: StructuralInput | null
  /** Selects a node of the details card (the URL's `node`): a derive run opens in it. */
  onSelect: (id: string | null) => void
}

/** Why Derive models cannot be used now, or `null` when it can: the first that holds. */
function deriveUnavailable(
  repository: RepositoryOut,
  deriving: boolean,
  scanning: boolean,
): string | null {
  if (deriving) return 'Models are being derived'
  if (scanning) return 'Available once the scan finishes'
  if (repository.index.ready === null) {
    return 'Available once this repository is indexed'
  }
  return null
}

/** What the "…" menu says of a canvas that is not there yet: no nodes, so every filter covers none. */
const NO_MAP: CodeMapInput = { nodes: [], edges: [], sccs: [] }

/**
 * The header strip of a repository's workspace: the breadcrumb, the code map's quiet meta line,
 * Derive models and a "…" menu. The menu holds two groups: `Canvas` (Snap to grid, Reset layout,
 * the level, the filters and the minimap: everything the code map used to carry above its canvas)
 * and the repository's own (Rescan or Stop scan, and Copy path). The canvas's pill keeps the
 * pointer's instruments: Select and Pan, zoom (with Zoom to fit) and the lock.
 */
export function WorkspaceHeader({
  repository,
  codeMap,
  level,
  onLevelChange,
  model,
  structural,
  onSelect,
}: WorkspaceHeaderProps) {
  const map = drawableMap(codeMap)
  const actions = useRepositoryActions(repository)
  const requestReset = useCodeMapStore((state) => state.requestReset)
  const resetting = useCodeMapStore((state) =>
    state.resetting.has(repository.id),
  )
  const reportFailure = useRepositoryActionFailures((state) => state.report)
  // Until the saved view has been read, nothing may write the repository's view (frontend.md).
  const viewRead = useCodeMapViewReady(repository.id)
  const hidden = useViewHidden(repository.id, map?.input, level, structural)
  const layers = useLayers(repository.id)
  const counts = useLayerCounts(map?.input, structural)
  const marks = menuMarks(layers, counts, hidden)
  const marked = marks.words.length > 0
  const moreLabel = `More for ${repository.name}`
  const unavailable = deriveUnavailable(
    repository,
    actions.deriving,
    actions.scanning,
  )

  // A refused copy has no menu left to say so in (the menu closed when it was chosen), so it is
  // said in the shell's alerts, as a Rescan that did not start is.
  function copyPath() {
    const refused = () =>
      reportFailure({
        repositoryId: repository.id,
        action: 'copy',
        title: `Could not copy the path of ${repository.name}`,
        detail: 'The clipboard did not accept it. Try again in a moment.',
      })
    try {
      void navigator.clipboard.writeText(repository.path).catch(refused)
    } catch {
      // no clipboard at all (an insecure page)
      refused()
    }
  }

  const deriveLabel = (
    <>
      <BoxesIcon data-icon="inline-start" />
      {/* Below `sm` the repository name needs the room more than the label does. */}
      <span className="sr-only sm:not-sr-only">Derive models</span>
    </>
  )

  return (
    <ShellHeader
      actions={
        <>
          {unavailable === null ? (
            <Button
              variant="outline"
              size="sm"
              disabled={actions.pending}
              onClick={actions.derive}
            >
              {deriveLabel}
            </Button>
          ) : (
            <UnavailableAction variant="outline" size="sm" reason={unavailable}>
              {deriveLabel}
            </UnavailableAction>
          )}
          <DropdownMenu>
            <Tooltip>
              <TooltipTrigger
                render={
                  <DropdownMenuTrigger
                    render={
                      <Button
                        variant="outline"
                        size="icon-sm"
                        className="relative"
                        aria-label={
                          marked
                            ? `${moreLabel}, ${marks.words.join(', ')}`
                            : moreLabel
                        }
                      >
                        <EllipsisIcon />
                        {/* The dot is for the eye: the name says it for everyone else. */}
                        {marked ? (
                          <span
                            aria-hidden="true"
                            className="absolute top-0.5 right-0.5 size-1.5 rounded-full bg-foreground ring-2 ring-background"
                          />
                        ) : null}
                      </Button>
                    }
                  />
                }
              />
              <TooltipContent side="bottom">{moreLabel}</TooltipContent>
            </Tooltip>
            <DropdownMenuContent align="end" className="w-72">
              <CanvasOptions
                repositoryId={repository.id}
                input={map?.input ?? NO_MAP}
                structural={structural}
                level={level}
                hidden={hidden}
                onLevelChange={onLevelChange}
                viewReady={viewRead}
                // there is no layout to reset until a map is on screen and its view is read
                // (a reset asked for earlier is dropped by the canvas)
                canReset={map !== undefined && viewRead}
                onReset={() => requestReset(repository.id)}
              />
              <DropdownMenuSeparator />
              <DropdownMenuGroup>
                {/* a long name is cut, not wrapped: the menu keeps its width */}
                <DropdownMenuLabel className="truncate" title={repository.name}>
                  {repository.name}
                </DropdownMenuLabel>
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
                <DropdownMenuItem onClick={copyPath}>
                  <CopyIcon />
                  Copy path
                </DropdownMenuItem>
              </DropdownMenuGroup>
            </DropdownMenuContent>
          </DropdownMenu>
        </>
      }
    >
      {/* The breadcrumb shows the repository; the heading names the page for assistive tech, and
          takes focus when a repository has just been added. */}
      <h1 ref={pageHeadingRef} tabIndex={-1} className="sr-only">
        {repository.name}
      </h1>
      {/* The name gives way first, then the meta line: the breadcrumb shrinks far faster, and clips
          what does not fit, so nothing of the strip is drawn under another. The Repositories step
          goes where the strip (not the window, which the sidebar takes room from) is narrow. */}
      <Breadcrumb className="min-w-20 shrink-[100] overflow-hidden">
        <BreadcrumbList className="flex-nowrap">
          <BreadcrumbItem className="hidden shrink-0 @2xl/header:inline-flex">
            Repositories
          </BreadcrumbItem>
          <BreadcrumbSeparator className="hidden @2xl/header:block" />
          <BreadcrumbItem className="min-w-0">
            <BreadcrumbPage
              title={repository.name}
              className="block truncate text-xs"
            >
              {repository.name}
            </BreadcrumbPage>
          </BreadcrumbItem>
        </BreadcrumbList>
      </Breadcrumb>
      <MetaLine
        repository={repository}
        codeMap={codeMap}
        actions={{
          rescan: actions.rescan,
          pending: actions.pending,
          deriving: actions.deriving,
        }}
        resetting={resetting}
        model={model}
        showsModel={drawsModel(layers, model !== null)}
        onOpenRun={(runId) => onSelect(runNodeId(runId))}
      />
    </ShellHeader>
  )
}
