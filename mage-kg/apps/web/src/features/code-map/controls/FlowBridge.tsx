import { type FitViewOptions, useReactFlow, useStoreApi } from '@xyflow/react'
import { type RefObject, useEffect } from 'react'
import { useMediaQuery } from '@/shared/hooks/useMediaQuery'
import { NAMES_FROM_ZOOM } from '../nodes/nodeVocabulary'
import { nearestToCentre, panToKeep } from './resetAnchor'
import { centreClearOf, type Obstacle, revealInView } from './revealInView'

/** How the view is fitted to the map: by the first view and by the user's own `Zoom to fit`. The bottom is
 * left clear for the pill (36 px tall, 15 px in from the edge), so the fitted map is not drawn under
 * it. The minimap (150 px tall and 15 px in, at the bottom right; hidden in a canvas narrower than
 * 48rem) is not cleared: a map that runs to the bottom right corner may sit under it, and the
 * minimap can be hidden from the header's "…" menu. */
export const FIT_OPTIONS: FitViewOptions = {
  padding: { x: 0.12, top: 0.12, bottom: '72px' },
  maxZoom: 1.5,
}

/**
 * How the first view is fitted: to what the repository wrote (folders, packages, modules and loose
 * scripts), never below the zoom at which names are drawn. The packages it imports stand in a block
 * at the foot of the map that can still be wider than the repository's own nodes, and fitting it too
 * leaves the map too small to read; they stay drawn, reached by panning and in the minimap. If the
 * repository's own nodes do not fit at that zoom the view opens at it, centred on them. The user's
 * own `Zoom to fit` is `FIT_OPTIONS`, which fits everything.
 */
export function firstViewFit(
  nodes: readonly { id: string; kind: string }[],
): FitViewOptions {
  const own = nodes.filter((node) => node.kind !== 'external')
  return {
    ...FIT_OPTIONS,
    minZoom: NAMES_FROM_ZOOM,
    // a fit of no nodes would fit nothing: a map of nothing but outside packages is fitted whole
    ...(own.length === 0 ? {} : { nodes: own.map(({ id }) => ({ id })) }),
  }
}

/** What the keyboard and the reveals ask of the view. Pans and zooms from controls are 150-200 ms,
 * and none under reduced motion. */
export type FlowApi = {
  zoomIn(): void
  zoomOut(): void
  fit(): void
  /** Zooms to `ratio` (1 is 100%), about the centre of the pane. */
  zoomTo(ratio: number): void
  /** Pans, just enough, to show the node and its focus outline clear of the canvas's panels, from
   * where the view is going if a move is under way. `ms` is how long the pan takes (150 by default). */
  reveal(id: string, ms?: number): void
  /** Pans to centre the node, kept clear of the canvas's panels (the details card). Never zooms. */
  centre(id: string): void
  /**
   * The node a reset keeps in place and where it is on the canvas: the first of `prefer` that is
   * drawn, else the node nearest the centre of the pane.
   */
  anchorOf(prefer: readonly (string | null)[]): Anchor | null
  /** Pans so that the anchor is where it was on screen, after the layout moved it. Never zooms. */
  keepInPlace(anchor: Anchor): void
}

/** A node and where it was on the canvas (absolute), before a layout moved it. */
export type Anchor = { id: string; at: { x: number; y: number } }

const ZOOM_MS = 200
const REVEAL_MS = 150
/** The pan that keeps a node clear of the details card, as long as a centring (the card opens or
 * the selection moves, and a pan that long is one a user can follow). */
export const CARD_PAN_MS = 200
const CENTRE_MS = 200

type View = { x: number; y: number; zoom: number }

/** The pane's panels (the pill, the minimap, the details card) as boxes in the pane's own
 * coordinates, which a node must be kept out from under. */
function panelBoxes(pane: HTMLElement): Obstacle[] {
  const origin = pane.getBoundingClientRect()
  return [...pane.querySelectorAll('.react-flow__panel')].map((panel) => {
    const rect = panel.getBoundingClientRect()
    return {
      x: rect.x - origin.x,
      y: rect.y - origin.y,
      width: rect.width,
      height: rect.height,
      // a panel says which way a node is moved to clear it (the details card: sideways)
      ...(panel.getAttribute('data-clears') === 'x'
        ? { clears: 'x' as const }
        : {}),
    }
  })
}

/**
 * Lives inside React Flow, where its hooks work, and hands the canvas (which renders React Flow and
 * so cannot call them) an imperative handle on the view. The canvas's key handler and the
 * reveals (the details card's links, a deep link) both go through it.
 */
export function FlowBridge({ api }: { api: RefObject<FlowApi | null> }) {
  const flow = useReactFlow()
  const store = useStoreApi()
  const reduced = useMediaQuery('(prefers-reduced-motion: reduce)')

  useEffect(() => {
    const ms = (duration: number) => (reduced ? 0 : duration)
    const boxOf = (id: string) => {
      const node = store.getState().nodeLookup.get(id)
      if (node === undefined) return null
      const { x, y } = node.internals.positionAbsolute
      return {
        x,
        y,
        width: node.measured.width ?? node.width ?? 0,
        height: node.measured.height ?? node.height ?? 0,
      }
    }
    // Where the view is going, while a move to it is under way. A pan computed from the transform
    // would start from where the view still is, and cut across the move: a reveal centres a
    // node and selects it in the same task, and the selection's reveal runs right after the centre.
    let heading: View | null = null
    const moveTo = (view: View, duration: number) => {
      heading = view
      void flow.setViewport(view, { duration }).finally(() => {
        if (heading === view) heading = null
      })
    }
    const viewNow = (): View => {
      if (heading !== null) return heading
      const [x, y, zoom] = store.getState().transform
      return { x, y, zoom }
    }
    const positionOf = (id: string) =>
      store.getState().nodeLookup.get(id)?.internals.positionAbsolute ?? null
    api.current = {
      zoomIn: () => void flow.zoomIn({ duration: ms(ZOOM_MS) }),
      zoomOut: () => void flow.zoomOut({ duration: ms(ZOOM_MS) }),
      fit: () => void flow.fitView({ ...FIT_OPTIONS, duration: ms(ZOOM_MS) }),
      zoomTo: (ratio) => void flow.zoomTo(ratio, { duration: ms(ZOOM_MS) }),
      reveal: (id, duration = REVEAL_MS) => {
        const box = boxOf(id)
        if (box === null) return
        const { width, height, domNode } = store.getState()
        const { x: tx, y: ty, zoom } = viewNow()
        const move = revealInView({
          node: {
            x: box.x * zoom + tx,
            y: box.y * zoom + ty,
            width: box.width * zoom,
            height: box.height * zoom,
          },
          pane: { width, height },
          obstacles: domNode === null ? [] : panelBoxes(domNode),
        })
        if (move === null) return
        moveTo({ x: tx + move.dx, y: ty + move.dy, zoom }, ms(duration))
      },
      anchorOf: (prefer) => {
        const { nodeLookup, transform, width, height } = store.getState()
        const chosen =
          prefer.find((id) => id !== null && nodeLookup.has(id)) ??
          nearestToCentre(
            [...nodeLookup].flatMap(([id, node]) => {
              const { x, y } = node.internals.positionAbsolute
              const zoom = transform[2]
              return [
                {
                  id,
                  x: x * zoom + transform[0],
                  y: y * zoom + transform[1],
                  width: (node.measured.width ?? 0) * zoom,
                  height: (node.measured.height ?? 0) * zoom,
                },
              ]
            }),
            { width, height },
          )
        const at =
          chosen === null || chosen === undefined ? null : positionOf(chosen)
        return chosen === null || chosen === undefined || at === null
          ? null
          : { id: chosen, at: { x: at.x, y: at.y } }
      },
      keepInPlace: ({ id, at }) => {
        const after = positionOf(id)
        if (after === null) return
        const keep = panToKeep(at, after, viewNow())
        moveTo(keep, ms(ZOOM_MS))
      },
      centre: (id) => {
        const box = boxOf(id)
        if (box === null) return
        const { transform, width, height, domNode } = store.getState()
        const zoom = transform[2]
        // one move to where centring puts the node, less what the panels over the pane take
        const { x, y } = centreClearOf({
          node: box,
          zoom,
          pane: { width, height },
          obstacles: domNode === null ? [] : panelBoxes(domNode),
        })
        moveTo({ x, y, zoom }, ms(CENTRE_MS))
      },
    }
    return () => {
      api.current = null
    }
  }, [api, flow, store, reduced])

  return null
}
