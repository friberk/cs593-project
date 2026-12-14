import {
  BlocksIcon,
  FlaskConicalIcon,
  Grid2x2Icon,
  LibraryIcon,
  MapIcon,
  RotateCcwIcon,
} from 'lucide-react'
import { useMemo } from 'react'
import {
  DropdownMenuCheckboxItem,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
} from '@/components/ui/dropdown-menu'
import { Spinner } from '@/components/ui/spinner'
import { useLayoutStore } from '@/shared/layout/layoutStore'
import { filterCounts } from '../projection/filterCounts'
import type { StructuralInput } from '../projection/structuralTypes'
import type { CodeMapInput, HiddenCounts, Level } from '../projection/types'
import { selectView, useCodeMapStore } from '../useCodeMapStore'
import { useLayerCounts } from '../useLayerCounts'
import { ShowMenu } from './ShowMenu'

export type CanvasOptionsProps = {
  repositoryId: string
  input: CodeMapInput
  /** The structural model, whose components the Show menu counts; none until the repository has
   * one. */
  structural?: StructuralInput | null
  level: Level
  /** What the map leaves out: the level's folded count and the edges not drawn. */
  hidden: HiddenCounts
  onLevelChange: (level: Level) => void
  /** Lays the map out afresh (`Reset layout`). */
  onReset: () => void
  /** There is a layout to reset: false while no map is on screen. */
  canReset?: boolean
  /** The repository's saved view has been read (`useCodeMapViewReady`). Until it has, the layers,
   * the level and the filters are out of reach: a change would write the view, `hydrate` would then skip the
   * saved one, and the next save would overwrite it. Snap to grid and the minimap are app-wide
   * preferences, not the repository's view, so they stay. */
  viewReady: boolean
}

/**
 * The first group of the header's "…" menu, `Canvas`: how the canvas behaves (`Snap to grid`,
 * `Reset layout`), what it draws (the `Show` group: the layers, and under `Code ›` the level and
 * the filters with how many nodes each covers, the one place the map says what it leaves out) and
 * its minimap. The level is shown as chosen, so it never marks the header's button; a filter that
 * hides something does (`filtersHide`, in `layers.ts`), and so does a layer that is off.
 */
export function CanvasOptions({
  repositoryId,
  input,
  structural = null,
  level,
  hidden,
  onLevelChange,
  onReset,
  canReset = true,
  viewReady,
}: CanvasOptionsProps) {
  const counts = useMemo(() => filterCounts(input), [input])
  const layerCounts = useLayerCounts(input, structural)
  const view = useCodeMapStore((state) => selectView(state, repositoryId))
  const setShowTests = useCodeMapStore((state) => state.setShowTests)
  const setKindHidden = useCodeMapStore((state) => state.setKindHidden)
  const setLayer = useCodeMapStore((state) => state.setLayer)
  const minimapOpen = useLayoutStore((state) => state.minimapOpen)
  const setMinimapOpen = useLayoutStore((state) => state.setMinimapOpen)
  const snapToGrid = useLayoutStore((state) => state.snapToGrid)
  const setSnapToGrid = useLayoutStore((state) => state.setSnapToGrid)
  // the menu closes when `Reset layout` is chosen, so this is what a person who opens it again sees
  const resetting = useCodeMapStore((state) =>
    state.resetting.has(repositoryId),
  )

  // each filter wears the glyph its nodes wear on the map, so the menu is also the map's legend
  const filters = [
    {
      name: 'Test code',
      glyph: <FlaskConicalIcon />,
      count: counts.tests,
      on: view.showTests,
      set: (on: boolean) => setShowTests(repositoryId, on),
    },
    {
      name: 'Third-party packages',
      glyph: <BlocksIcon />,
      count: counts.kinds.external,
      on: !view.hiddenKinds.has('external'),
      set: (on: boolean) => setKindHidden(repositoryId, 'external', !on),
    },
    {
      name: 'Standard library',
      glyph: <LibraryIcon />,
      count: counts.kinds.stdlib,
      on: !view.hiddenKinds.has('stdlib'),
      set: (on: boolean) => setKindHidden(repositoryId, 'stdlib', !on),
    },
  ]

  return (
    <DropdownMenuGroup>
      <DropdownMenuLabel>Canvas</DropdownMenuLabel>
      <DropdownMenuCheckboxItem
        checked={snapToGrid}
        onCheckedChange={setSnapToGrid}
        // a preference, so the menu stays for the next one
        closeOnClick={false}
      >
        <Grid2x2Icon />
        Snap to grid
      </DropdownMenuCheckboxItem>
      <DropdownMenuItem disabled={!canReset || resetting} onClick={onReset}>
        {resetting ? (
          <Spinner
            aria-hidden="true"
            className="size-3.5 motion-reduce:animate-none"
          />
        ) : (
          <RotateCcwIcon />
        )}
        {resetting ? 'Resetting layout…' : 'Reset layout'}
      </DropdownMenuItem>
      <DropdownMenuSeparator />
      <ShowMenu
        layers={view.layers}
        counts={layerCounts}
        onLayer={(layer, shown) => setLayer(repositoryId, layer, shown)}
        level={level}
        onLevelChange={onLevelChange}
        folded={hidden.level}
        filters={filters}
        edgesNotDrawn={hidden.edges}
        viewReady={viewReady}
      />
      <DropdownMenuSeparator />
      <DropdownMenuCheckboxItem
        checked={minimapOpen}
        onCheckedChange={setMinimapOpen}
        closeOnClick={false}
      >
        <MapIcon />
        Minimap
      </DropdownMenuCheckboxItem>
    </DropdownMenuGroup>
  )
}
