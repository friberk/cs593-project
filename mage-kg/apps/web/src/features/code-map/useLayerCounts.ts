import { useMemo } from 'react'
import { type LayerCounts, layerCounts } from './layers'
import type { StructuralInput } from './projection/structuralTypes'
import type { CodeMapInput } from './projection/types'

const NO_MAP: CodeMapInput = { nodes: [], edges: [], sccs: [] }

/**
 * What each layer holds for a repository's map: the one place the menu, the header's mark and the
 * pane read it from, the same object while the map is. `input` is `undefined` while no map is on
 * screen, when nothing is held.
 */
export function useLayerCounts(
  input: CodeMapInput | undefined,
  structural: StructuralInput | null = null,
): LayerCounts {
  return useMemo(
    () =>
      layerCounts(input ?? NO_MAP, {
        structural: structural?.components.length ?? 0,
      }),
    [input, structural],
  )
}
