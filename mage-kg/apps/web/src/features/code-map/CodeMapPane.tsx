import { NetworkIcon } from 'lucide-react'
import { lazy, type ReactNode, Suspense } from 'react'
import {
  Empty,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from '@/components/ui/empty'
import { PANE_EMPTY_CLASS } from '@/shared/layout/paneEmpty'
import type { CodeMapCanvasProps } from './CodeMapCanvas'
import { NothingShownState } from './CodeMapEmpty'
import { CodeMapSkeleton } from './CodeMapSkeleton'
import { useLayerCommands } from './controls/useCodeMapCommands'
import { LayoutProvider } from './LayoutProvider'
import { nothingShown } from './layers'
import type { StructuralInput } from './projection/structuralTypes'
import { useLayers } from './useCodeMapStore'
import { useLayerCounts } from './useLayerCounts'

// React Flow, the graph's nodes and the layout are about 200 kB; they load when a map is first shown,
// not with the app. (ELK itself is a worker, fetched when the first layout is asked for.)
const CodeMapCanvas = lazy(() => import('./CodeMapCanvas'))

/** What the pane is given of the map: the canvas's props, less the layers, which it reads from the
 * repository's view itself, and the structural model, which is none until it is given one. */
export type PaneCanvasProps = Omit<
  CodeMapCanvasProps,
  'layers' | 'structural'
> & {
  structural?: StructuralInput | null
}

export type CodeMapPaneProps = {
  /** The map to draw. Until the pane is given one, it says there is none. */
  canvas?: PaneCanvasProps
  /** What stands in for the map when there is none (its states); `No code map yet` without. */
  fallback?: ReactNode
}

/**
 * The map across the pane, or the words that nothing is shown. The canvas is not mounted while the
 * layers on hold nothing: it would lay the map out for no one, and the layout it saves belongs to
 * the code. The map comes back as it was left (the store keeps the layout and the viewport).
 */
function MapArea({ canvas }: { canvas: PaneCanvasProps }) {
  const layers = useLayers(canvas.repositoryId)
  const structural = canvas.structural ?? null
  const counts = useLayerCounts(canvas.input, structural)
  // the layers' commands are the pane's, not the canvas's: `Show code` must be in the palette
  // exactly when there is no canvas
  useLayerCommands({ repositoryId: canvas.repositoryId, layers, counts })
  if (nothingShown(layers, counts)) return <NothingShownState />
  return (
    <div className="min-h-0 flex-1">
      <LayoutProvider>
        <Suspense fallback={<CodeMapSkeleton />}>
          <CodeMapCanvas {...canvas} structural={structural} layers={layers} />
        </Suspense>
      </LayoutProvider>
    </div>
  )
}

/**
 * The code map's place in the workspace: the canvas across the whole of it, or what stands in for
 * the canvas. Its controls are the header strip's and the canvas's own pill; nothing stacks above
 * the map.
 */
export function CodeMapPane({ canvas, fallback }: CodeMapPaneProps) {
  return (
    <section
      aria-label="Code map"
      className="@container flex h-full min-w-0 flex-col"
    >
      {canvas === undefined ? (
        (fallback ?? (
          <Empty className={PANE_EMPTY_CLASS}>
            <EmptyHeader>
              <EmptyMedia variant="icon">
                <NetworkIcon />
              </EmptyMedia>
              <EmptyTitle>No code map yet</EmptyTitle>
              <EmptyDescription>
                The code map appears once this repository has been indexed.
              </EmptyDescription>
            </EmptyHeader>
          </Empty>
        ))
      ) : (
        <MapArea canvas={canvas} />
      )}
    </section>
  )
}
