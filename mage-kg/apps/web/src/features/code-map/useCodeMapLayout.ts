import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { type Laid, layoutInputOf } from './codeMapFlow'
import { useLayoutEngine } from './LayoutProvider'
import { drawsModel, type Grouping, groupingDrawn, type Layers } from './layers'
import { projectStructural } from './projection/structural'
import type { StructuralInput } from './projection/structuralTypes'
import type {
  CodeMapInput,
  FilterKey,
  Level,
  MapNodeKind,
  VisibleGraph,
} from './projection/types'
import { projectionOptions } from './projection/viewProjection'
import { selectLayout, selectPins, useCodeMapStore } from './useCodeMapStore'

/**
 * How a map came to be drawn, which says what the view should do:
 * - `first`: the repository has no saved layout, so the view is fitted to the map;
 * - `return`: the repository has one (this canvas was mounted again, or switched back to it), so
 *   the view goes back to where it was left;
 * - `update`: a later layout of the map on screen, which never moves the view;
 * - `reset`: a fresh layout the user asked for, after which the view keeps one node where it was.
 */
export type Arrival = 'first' | 'return' | 'update' | 'reset'

/** A map that has been laid out: what to draw, and how it arrived. */
export type DrawnMap = Laid & {
  repositoryId: string
  /** What groups its nodes, which its layout, pins and viewport belong to. */
  grouping: Grouping
  arrival: Arrival
  /** The level it was laid out at, which is the page's until the page's next one arrives. */
  level: Level
}

type View = {
  repositoryId: string
  input: CodeMapInput
  level: Level
  /** `null` until the repository's first view is known. */
  expanded: ReadonlySet<string> | null
  showTests: boolean
  hiddenKinds: ReadonlySet<FilterKey>
  /** The structural model, when the repository has one. */
  structural: StructuralInput | null
  /** Which layers the map shows. */
  layers: Layers
  /** The most nodes drawn; the projection's own limit when left out. */
  maxNodes?: number
}

const NO_MODEL: StructuralInput = { components: [], relations: [] }

type Outcome = {
  drawn: DrawnMap | null
  /** Tagged with its repository, so another repository's map never shows it. */
  /** Tagged with the repository and with the projection it failed for. */
  failure: {
    repositoryId: string
    error: Error
    graph: VisibleGraph<MapNodeKind>
  } | null
}

export type LayoutOutcome = {
  drawn: DrawnMap | null
  failure: Error | null
  /** Lays the map out again from scratch (`Reset layout`), with the pins cleared. Only ever called
   * by the user. */
  reset: () => void
  /** A reset has been asked for and no layout has answered since. */
  resetting: boolean
  /**
   * What is on screen is not yet the map of the current inputs: a layout is running (or a reset is),
   * or the first view is not known yet. A map is current once `drawn.graph` is the projection of
   * the view, the level and the filters as they are now, and nothing is pending.
   */
  pending: boolean
}

function wasAborted(reason: unknown): boolean {
  return reason instanceof DOMException && reason.name === 'AbortError'
}

/**
 * The projection of the map, laid out. Each layout is given the last one's positions and memory,
 * which the store keeps per repository (the layout keeps what it can where it was, and a canvas
 * that is mounted again picks up where the last one stopped). What is drawn is the last layout that
 * finished, so the old map stays up until the new one is ready, and a node never flashes at the
 * origin.
 */
export function useCodeMapLayout({
  repositoryId,
  input,
  level,
  expanded,
  showTests,
  hiddenKinds,
  structural,
  layers,
  maxNodes,
}: View): LayoutOutcome {
  const engine = useLayoutEngine()
  const lens = drawsModel(layers, structural !== null)
  const grouping = groupingDrawn(layers, structural !== null)
  const showCode = layers.code
  const saveLayout = useCodeMapStore((state) => state.saveLayout)
  const clearPins = useCodeMapStore((state) => state.clearPins)
  // A drop pins a node (and moves it in the saved layout): the map is laid out again around it.
  const pins = useCodeMapStore((state) =>
    selectPins(state, repositoryId, grouping),
  )
  // The Code and Structural layers decide what is drawn (the design's §22.2 table): the code alone
  // is `project`, regrouped by the model's components when the structural layer and a model are.
  const graph = useMemo(
    () =>
      expanded === null
        ? null
        : projectStructural(input, structural ?? NO_MODEL, {
            ...projectionOptions(
              { expanded, showTests, hiddenKinds },
              level,
              maxNodes,
            ),
            code: showCode,
            structural: lens,
          }),
    [
      input,
      structural,
      lens,
      showCode,
      expanded,
      showTests,
      level,
      hiddenKinds,
      maxNodes,
    ],
  )
  // The repository and grouping this canvas last drew, to tell a map coming back (to a repository,
  // or to a grouping it drew before) from a map updating.
  const lastDrawn = useRef<string | null>(null)
  const [outcome, setOutcome] = useState<Outcome>({
    drawn: null,
    failure: null,
  })
  // A reset is a layout with nothing to anchor to. Asking for one runs the effect below again, which
  // reads and clears the ask; whatever layout answers next (that one, or a newer one that superseded
  // it) ends the wait.
  const [asked, setAsked] = useState(0)
  // Whether it is under way is the store's (`resetting`), which the header and the palette read too.
  const resetting = useCodeMapStore((state) =>
    state.resetting.has(repositoryId),
  )
  const setResetting = useCodeMapStore((state) => state.setResetting)
  const resetAsked = useRef(false)
  const reset = useCallback(() => {
    resetAsked.current = true
    setResetting(repositoryId, true)
    setAsked((count) => count + 1)
    // a reset is the fresh layout: no node keeps the place it was dragged to
    clearPins(repositoryId, grouping)
  }, [clearPins, setResetting, repositoryId, grouping])
  // A canvas that goes away (or turns to another repository) takes no answer: its wait ends with it.
  useEffect(
    () => () => setResetting(repositoryId, false),
    [setResetting, repositoryId],
  )

  useEffect(() => {
    if (graph === null) return
    let current = true
    void asked
    const fresh = resetAsked.current
    resetAsked.current = false
    const kept = selectLayout(
      useCodeMapStore.getState(),
      repositoryId,
      grouping,
    )
    // a saved layout may have come back without its memory (its document was cut to fit the
    // engine): it is then anchored by positions alone
    const memory = fresh ? undefined : kept?.memory
    engine
      .layout({
        ...layoutInputOf(graph),
        previous: fresh ? new Map() : (kept?.positions ?? new Map()),
        ...(memory === undefined ? {} : { memory }),
        ...(fresh || pins.size === 0 ? {} : { pins }),
      })
      .then(
        (result) => {
          if (!current) return
          setResetting(repositoryId, false)
          // a grouping with no layout of its own is a first layout (its view is fitted); one that
          // has been drawn before comes back as it was left, and only a map of the grouping on
          // screen updates
          const drawing = `${repositoryId}\n${grouping}`
          const arrival: Arrival = fresh
            ? 'reset'
            : kept === undefined
              ? 'first'
              : lastDrawn.current === drawing
                ? 'update'
                : 'return'
          lastDrawn.current = drawing
          saveLayout(repositoryId, grouping, result.positions, result.memory)
          setOutcome({
            drawn: { graph, result, repositoryId, grouping, arrival, level },
            failure: null,
          })
        },
        (reason: unknown) => {
          if (!current || wasAborted(reason)) return
          setResetting(repositoryId, false)
          const error =
            reason instanceof Error ? reason : new Error(String(reason))
          // The pane says it plainly; what the worker said is for whoever looks into it.
          console.error('The code map could not be laid out', error)
          setOutcome((before) => ({
            ...before,
            failure: { repositoryId, error, graph },
          }))
        },
      )
    return () => {
      current = false
    }
  }, [
    engine,
    graph,
    repositoryId,
    grouping,
    level,
    saveLayout,
    setResetting,
    asked,
    pins,
  ])

  // Another repository's map, or its failure, is not this one's to show.
  const drawnHere =
    outcome.drawn?.repositoryId === repositoryId ? outcome.drawn : null
  const failed =
    outcome.failure?.repositoryId === repositoryId ? outcome.failure : null
  return {
    reset,
    resetting,
    // a failed layout is final for the inputs it failed for, and only for those
    pending:
      failed?.graph !== graph &&
      (graph === null || drawnHere?.graph !== graph || resetting),
    drawn: drawnHere,
    failure: failed?.error ?? null,
  }
}
