import { type ReactNode, useEffect, useRef } from 'react'
import type { RepositoryOut } from '@/shared/api/generated/model'
import { NoMapState } from './CodeMapEmpty'
import { CodeMapPane } from './CodeMapPane'
import { CodeMapSkeleton } from './CodeMapSkeleton'
import { useCodeMapViewPersistence } from './persistence/useCodeMapViewPersistence'
import type { StructuralInput } from './projection/structuralTypes'
import type { Level } from './projection/types'
import { revealNode } from './revealNode'
import { type CodeMapData, type CodeMapState, drawableMap } from './useCodeMap'
import { useCodeMapStore } from './useCodeMapStore'

export type RepositoryCodeMapProps = {
  repository: RepositoryOut
  /** The repository's code map state (`useCodeMap`, called once by the page so that the header
   * strip, the canvas and the details never disagree). */
  state: CodeMapState
  /** The repository's structural model against the map's tree (`useModel`, through
   * `toStructuralInput`), if it has one; the canvas draws it when its layer is on. */
  structural?: StructuralInput | null
  /** The URL's `node`. */
  selected: string | null
  /** The URL's `level`. */
  level: Level
  onSelect: (id: string | null) => void
  onLevelChange: (level: Level) => void
  /** The selected node's details, drawn over the map (the canvas's `details` slot). */
  details?: ReactNode
}

/** A deep link (`?node=` on load) reveals its node once, when the first map is on screen. */
function useRevealSelectionOnce(
  repositoryId: string,
  map: CodeMapData | undefined,
  selected: string | null,
  level: Level,
) {
  const revealed = useRef(false)
  useEffect(() => {
    if (revealed.current || map === undefined) return
    revealed.current = true
    if (selected === null) return
    // the level is the URL's own: a module under the Packages level is simply not drawn, and the
    // ask is answered by the first current map rather than left waiting for another level
    revealNode({
      repositoryId,
      input: map.input,
      id: selected,
      level,
      switchLevel: false,
      restoring: true,
    })
  }, [repositoryId, map, selected, level])
}

/** Each new map drops the pins and open groups of nodes it no longer has (a stale saved view, or a
 * file deleted since). */
function usePruneToMap(repositoryId: string, map: CodeMapData | undefined) {
  const prune = useCodeMapStore((state) => state.prune)
  const input = map?.input
  useEffect(() => {
    if (input === undefined) return
    prune(repositoryId, new Set(input.nodes.map((node) => node.id)))
  }, [repositoryId, input, prune])
}

/**
 * The code map of one repository: its index, the ready tree's map, and every state between. The
 * selection and the level are the page's (the URL), handed in.
 *
 * The repository's saved view is read first (ADR 0025): until it has been, the map is the skeleton,
 * and nothing writes the repository's view (a deep link's reveal, the prune), so that its first
 * layout starts where the map was left.
 */
export function RepositoryCodeMap({
  repository,
  state,
  structural = null,
  selected,
  level,
  onSelect,
  onLevelChange,
  details,
}: RepositoryCodeMapProps) {
  const { ready } = useCodeMapViewPersistence(repository.id)
  const map = drawableMap(state)
  const writable = ready ? map : undefined
  useRevealSelectionOnce(repository.id, writable, selected, level)
  usePruneToMap(repository.id, writable)

  if (map !== undefined && !ready) {
    return <CodeMapPane fallback={<CodeMapSkeleton />} />
  }
  if (map !== undefined) {
    return (
      <CodeMapPane
        canvas={{
          repositoryId: repository.id,
          input: map.input,
          structural,
          level,
          selected,
          onSelect,
          onLevelChange,
          details,
          updating: state.kind === 'updating',
        }}
      />
    )
  }

  return (
    <CodeMapPane
      fallback={
        state.kind === 'loading' ? (
          <CodeMapSkeleton />
        ) : (
          <NoMapState repository={repository} state={state} />
        )
      }
    />
  )
}
