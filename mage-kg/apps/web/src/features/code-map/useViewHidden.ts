import { useMemo } from 'react'
import { project } from './projection/project'
import { projectStructural } from './projection/structural'
import type { StructuralInput } from './projection/structuralTypes'
import type { CodeMapInput, HiddenCounts, Level } from './projection/types'
import { expandedFor, projectionOptions } from './projection/viewProjection'
import { selectView, useCodeMapStore } from './useCodeMapStore'

const NOTHING: HiddenCounts = {
  tests: 0,
  kinds: { directory: 0, package: 0, module: 0, external: 0, stdlib: 0 },
  level: 0,
  truncated: 0,
  edges: 0,
}

/**
 * What the repository's view leaves out, for the header's "…" menu (the mark on its button, the
 * packages the level folds, the edges not drawn). It is the projection of the map as the canvas
 * draws it (the same input, level, view and layers), asked of the store here rather than of the
 * canvas, so the menu says the same whether or not a canvas is mounted. While the structural
 * grouping is what is drawn (its layer is on and `structural` is the model), that is the structural
 * projection's count, with Code on or off; else the code's. Until the repository's first view has
 * been applied (the canvas seeds it), it is the first view the canvas will draw.
 */
export function useViewHidden(
  repositoryId: string,
  input: CodeMapInput | undefined,
  level: Level,
  structural: StructuralInput | null = null,
): HiddenCounts {
  const view = useCodeMapStore((state) => selectView(state, repositoryId))
  return useMemo(() => {
    if (input === undefined) return NOTHING
    const options = projectionOptions(
      { ...view, expanded: expandedFor(view, input) },
      level,
    )
    if (structural !== null && view.layers.structural) {
      return projectStructural(input, structural, {
        ...options,
        code: view.layers.code,
        structural: true,
      }).hidden
    }
    return project(input, options).hidden
  }, [input, view, level, structural])
}
