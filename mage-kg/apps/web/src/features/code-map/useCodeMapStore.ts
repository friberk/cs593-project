import { create } from 'zustand'
import { DEFAULT_LAYERS, type Grouping, type Layers } from './layers'
import type { LayoutMemory, Pin, Point } from './layout/types'
import type {
  RepositoryView,
  SavedLayout,
  SavedView,
  SavedViewport,
} from './persistence/types'
import { isModelNodeId } from './projection/structural'
import type { FilterKey, Level } from './projection/types'
import { seedExpanded } from './projection/viewProjection'

// What a user chose to see of one repository's code map, and where its nodes and its view were left:
// which packages and folders are open, what the filters hide, each grouping's last layout (positions
// and memory) and viewport, and the pins of the nodes they dragged in it. A grouping is what holds
// the nodes (the code's packages, or a structural model's components): a node has a different place
// in each, so each remembers its own. It is client-owned state, not shareable
// state (the selection and the level live in the URL). This store is its working copy, per
// repository; the engine keeps it across reloads and restarts as an opaque document
// (`persistence/`, ADR 0025), read into here before a repository's first layout and written back as
// it changes. It lives here, outside the canvas, because the canvas is unmounted and mounted again
// (a hidden pane, a change of layout, a switch to another repository and back) and a map must come
// back as it was left.

/** What a repository remembers for each of its groupings. */
type ByGrouping<T> = { readonly [G in Grouping]?: T }

/** A node that something outside the canvas (the details card's links, a deep link) wants brought
 * into view: the canvas pans to it and gives it focus once it is drawn, then answers with
 * `clearReveal`. */
export type RevealRequest = {
  repositoryId: string
  id: string
  /** The level that can answer it, when the ask is for another level: a map drawn at a
   * different one (the old level, until the new one arrives) is not the answer. */
  level?: Level
  /** A deep link's ask on load: when the map comes back as it was left, the view stays and pans
   * only as far as the node needs (`reveal`), where a link in the details card centres it. */
  restoring?: true
}

/** A fresh layout that something outside the canvas (the header's `Reset layout`) wants: the canvas
 * resets once its map is on screen, then answers with `clearReset`. */
export type ResetRequest = { repositoryId: string }

type CodeMapState = {
  reveal: RevealRequest | null
  resetRequest: ResetRequest | null
  /** The repositories whose layout is being reset: begun by the canvas when it takes up the ask (or
   * the palette's), ended by the layout that lands, fails or is overtaken. The one place the busy
   * state lives, so the canvas, the header and the palette cannot disagree. */
  resetting: ReadonlySet<string>
  views: Readonly<Record<string, RepositoryView>>
  layouts: Readonly<Record<string, ByGrouping<SavedLayout>>>
  /** Opens a closed package or folder, or closes an open one. */
  toggle(repositoryId: string, id: string): void
  /** Opens every one of `ids` (a node's ancestors, to reveal it). */
  expandAncestors(repositoryId: string, ids: readonly string[]): void
  /** Asks the canvas to bring a node into view. Every ask is a new one, even for the same node. */
  requestReveal(
    repositoryId: string,
    id: string,
    options?: { level?: Level; restoring?: boolean },
  ): void
  /** Answers an ask. Ignored when the ask has since been replaced by a newer one. */
  clearReveal(request: RevealRequest | null): void
  /** Asks the canvas to lay the map out afresh. Every ask is a new one. */
  requestReset(repositoryId: string): void
  /** Answers an ask. Ignored when the ask has since been replaced by a newer one. */
  clearReset(request: ResetRequest | null): void
  /** Sets or clears a repository's busy state: the layout begins a reset, and ends it when a layout
   * lands or fails. */
  setResetting(repositoryId: string, resetting: boolean): void
  /** Shows or hides test code (`Test code` in the filters). */
  setShowTests(repositoryId: string, show: boolean): void
  /** Shows or hides a layer of the map (the "…" menu's `Show` group, the palette). */
  setLayer(
    repositoryId: string,
    layer: Exclude<keyof Layers, 'structuralModel'>,
    shown: boolean,
  ): void
  /** Hides or shows the nodes a kind filter covers. */
  setKindHidden(repositoryId: string, key: FilterKey, hidden: boolean): void
  /** Applies a repository's first view, once, on top of whatever is already open. After the user
   * has opened or closed something, or a first view has been applied, it changes nothing. */
  seed(repositoryId: string, expanded: ReadonlySet<string>): void
  /** Keeps the layout a repository's map was last drawn with in a grouping, and the viewport it
   * had. */
  saveLayout(
    repositoryId: string,
    grouping: Grouping,
    positions: ReadonlyMap<string, Point>,
    memory: LayoutMemory,
  ): void
  /** Keeps where the view was left in a grouping; ignored until the grouping has a layout to come
   * back to. */
  saveViewport(
    repositoryId: string,
    grouping: Grouping,
    viewport: SavedViewport,
  ): void
  /** The dragged nodes of each repository's groupings, by id. `saveLayout` never touches them. */
  pins: Readonly<Record<string, ByGrouping<ReadonlyMap<string, Pin>>>>
  /** A drop: pins the node where it was left (in `parent`'s frame), and moves it there in the
   * grouping's saved layout, so the next layout starts from it. A position that is not finite is
   * ignored. */
  moveNode(
    repositoryId: string,
    grouping: Grouping,
    id: string,
    parent: string | null,
    position: Point,
  ): void
  /** Forgets every pin of the repository's grouping (`Reset layout`); the others keep theirs. */
  clearPins(repositoryId: string, grouping: Grouping): void
  /** Keeps only the pins and the open groups of nodes the repository's new map still has (`ids`,
   * every node of its payload). The model's own nodes, which the code map has no id for, keep their
   * pins. Changes nothing when nothing is gone. */
  prune(repositoryId: string, ids: ReadonlySet<string>): void
  /** Takes a repository's view, layout and pins from what the engine kept (before its first
   * layout), only when nothing of the repository is in memory: within a session the store is the
   * working copy, and newer. The view comes back as saved, `seeded` included: a document with open
   * groups on record has had its first view, and one without them (`{"version": 1}`) has not. */
  hydrate(repositoryId: string, saved: SavedView): void
}

const FIRST_VISIT: RepositoryView = {
  expanded: new Set(),
  seeded: false,
  showTests: false,
  hiddenKinds: new Set(),
  layers: DEFAULT_LAYERS,
}

/** A repository's view, or the one a first visit starts with. */
export function selectView(
  state: Pick<CodeMapState, 'views'>,
  repositoryId: string,
): RepositoryView {
  return state.views[repositoryId] ?? FIRST_VISIT
}

const NO_PINS: ReadonlyMap<string, Pin> = new Map()

/** A repository's pins in a grouping; none until a node has been dragged there. */
export function selectPins(
  state: Pick<CodeMapState, 'pins'>,
  repositoryId: string,
  grouping: Grouping,
): ReadonlyMap<string, Pin> {
  return state.pins[repositoryId]?.[grouping] ?? NO_PINS
}

/** A repository's saved layout in a grouping; nothing until its map has been drawn in it. */
export function selectLayout(
  state: Pick<CodeMapState, 'layouts'>,
  repositoryId: string,
  grouping: Grouping,
): SavedLayout | undefined {
  return state.layouts[repositoryId]?.[grouping]
}

/** What a repository remembers per grouping, with one grouping's entry set. */
function withGrouping<T>(
  byRepository: Readonly<Record<string, ByGrouping<T>>>,
  repositoryId: string,
  grouping: Grouping,
  value: T,
): Record<string, ByGrouping<T>> {
  return {
    ...byRepository,
    [repositoryId]: { ...byRepository[repositoryId], [grouping]: value },
  }
}

function withView(
  state: CodeMapState,
  repositoryId: string,
  change: Partial<RepositoryView>,
) {
  const view = selectView(state, repositoryId)
  return {
    views: { ...state.views, [repositoryId]: { ...view, ...change } },
  }
}

/** What the user chose to see: opening, closing and the filters. It is a new choice, so a reveal
 * ask that was waiting on the map is dropped: what the choice draws is not what was asked for. */
function withChoice(
  state: CodeMapState,
  repositoryId: string,
  change: Partial<RepositoryView>,
) {
  return {
    ...withView(state, repositoryId, change),
    reveal: state.reveal?.repositoryId === repositoryId ? null : state.reveal,
  }
}

/** The busy set with a repository added or removed: the same set when nothing changes. */
function withResetting(
  resetting: ReadonlySet<string>,
  repositoryId: string,
  on: boolean,
): ReadonlySet<string> {
  if (resetting.has(repositoryId) === on) return resetting
  const next = new Set(resetting)
  if (on) next.add(repositoryId)
  else next.delete(repositoryId)
  return next
}

export const useCodeMapStore = create<CodeMapState>()((set) => ({
  reveal: null,
  resetRequest: null,
  resetting: new Set(),
  views: {},
  layouts: {},
  toggle: (repositoryId, id) =>
    set((state) => {
      const next = new Set(selectView(state, repositoryId).expanded)
      if (!next.delete(id)) next.add(id)
      return withChoice(state, repositoryId, { expanded: next, seeded: true })
    }),
  expandAncestors: (repositoryId, ids) =>
    set((state) => {
      const current = selectView(state, repositoryId).expanded
      if (ids.every((id) => current.has(id))) return state
      return withView(state, repositoryId, {
        expanded: new Set([...current, ...ids]),
      })
    }),
  requestReveal: (repositoryId, id, options) =>
    set({
      reveal: {
        repositoryId,
        id,
        ...(options?.level === undefined ? {} : { level: options.level }),
        ...(options?.restoring === true ? { restoring: true as const } : {}),
      },
    }),
  clearReveal: (request) =>
    set((state) => (state.reveal === request ? { reveal: null } : state)),
  requestReset: (repositoryId) => set({ resetRequest: { repositoryId } }),
  clearReset: (request) =>
    set((state) =>
      state.resetRequest === request ? { resetRequest: null } : state,
    ),
  setResetting: (repositoryId, resetting) =>
    set((state) => {
      const next = withResetting(state.resetting, repositoryId, resetting)
      return next === state.resetting ? state : { resetting: next }
    }),
  setShowTests: (repositoryId, show) =>
    set((state) => withChoice(state, repositoryId, { showTests: show })),
  setLayer: (repositoryId, layer, shown) =>
    set((state) => {
      const layers = selectView(state, repositoryId).layers
      if (layers[layer] === shown) return state
      // not `withChoice`: a layer does not change what a waiting reveal asks for, and showing the
      // code again is what brings the canvas that answers a deep link's
      return withView(state, repositoryId, {
        layers: { ...layers, [layer]: shown },
      })
    }),
  setKindHidden: (repositoryId, key, hidden) =>
    set((state) => {
      const next = new Set(selectView(state, repositoryId).hiddenKinds)
      if (hidden) next.add(key)
      else next.delete(key)
      return withChoice(state, repositoryId, { hiddenKinds: next })
    }),
  seed: (repositoryId, expanded) =>
    set((state) => {
      const view = selectView(state, repositoryId)
      if (view.seeded) return state
      return withView(state, repositoryId, {
        expanded: seedExpanded(expanded, view.expanded),
        seeded: true,
      })
    }),
  saveLayout: (repositoryId, grouping, positions, memory) =>
    set((state) => ({
      layouts: withGrouping(state.layouts, repositoryId, grouping, {
        positions,
        memory,
        viewport: selectLayout(state, repositoryId, grouping)?.viewport ?? null,
      }),
    })),
  saveViewport: (repositoryId, grouping, viewport) =>
    set((state) => {
      const layout = selectLayout(state, repositoryId, grouping)
      if (layout === undefined) return state
      const kept = layout.viewport
      if (
        kept !== null &&
        kept.x === viewport.x &&
        kept.y === viewport.y &&
        kept.zoom === viewport.zoom
      )
        return state
      return {
        layouts: withGrouping(state.layouts, repositoryId, grouping, {
          ...layout,
          viewport,
        }),
      }
    }),
  pins: {},
  moveNode: (repositoryId, grouping, id, parent, position) =>
    set((state) => {
      // a position JSON cannot write would cost the repository its whole saved view
      if (!Number.isFinite(position.x) || !Number.isFinite(position.y))
        return state
      const pins = new Map(selectPins(state, repositoryId, grouping))
      pins.set(id, { parent, position })
      const layout = selectLayout(state, repositoryId, grouping)
      return {
        pins: withGrouping(state.pins, repositoryId, grouping, pins),
        ...(layout === undefined
          ? {}
          : {
              layouts: withGrouping(state.layouts, repositoryId, grouping, {
                ...layout,
                positions: new Map(layout.positions).set(id, position),
              }),
            }),
      }
    }),
  clearPins: (repositoryId, grouping) =>
    set((state) => {
      const { [grouping]: cleared, ...kept } = state.pins[repositoryId] ?? {}
      if (cleared === undefined) return state
      return { pins: { ...state.pins, [repositoryId]: kept } }
    }),
  prune: (repositoryId, ids) =>
    set((state) => {
      const view = state.views[repositoryId]
      const viewGoes =
        view !== undefined && [...view.expanded].some((id) => !ids.has(id))
      // the model's own nodes (components, `Not in the model`) are no code map node: the code
      // map's ids cannot say they are gone
      const gone = (id: string) => !ids.has(id) && !isModelNodeId(id)
      const kept: [Grouping, ReadonlyMap<string, Pin>][] = []
      let pinsGo = false
      for (const [grouping, pins] of Object.entries(
        state.pins[repositoryId] ?? {},
      ) as [Grouping, ReadonlyMap<string, Pin>][]) {
        const left = new Map([...pins].filter(([id]) => !gone(id)))
        pinsGo ||= left.size !== pins.size
        kept.push([grouping, left])
      }
      if (!viewGoes && !pinsGo) return state
      return {
        ...(viewGoes
          ? withView(state, repositoryId, {
              expanded: new Set([...view.expanded].filter((id) => ids.has(id))),
            })
          : {}),
        ...(pinsGo
          ? {
              pins: {
                ...state.pins,
                [repositoryId]: Object.fromEntries(kept),
              },
            }
          : {}),
      }
    }),
  hydrate: (repositoryId, saved) =>
    set((state) => {
      if (
        state.views[repositoryId] !== undefined ||
        state.layouts[repositoryId] !== undefined
      )
        return state
      // the code grouping's layout and pins are the saved view's own; the others' come by grouping
      const layouts: [Grouping, SavedLayout][] = []
      const pins: [Grouping, ReadonlyMap<string, Pin>][] = []
      if (saved.layout !== null) layouts.push(['code', saved.layout])
      if (saved.pins.size > 0) pins.push(['code', saved.pins])
      for (const [grouping, each] of saved.layouts ?? []) {
        if (each.layout !== null) layouts.push([grouping, each.layout])
        if (each.pins.size > 0) pins.push([grouping, each.pins])
      }
      return {
        views: { ...state.views, [repositoryId]: saved.view },
        ...(layouts.length === 0
          ? {}
          : {
              layouts: {
                ...state.layouts,
                [repositoryId]: Object.fromEntries(layouts),
              },
            }),
        ...(pins.length === 0
          ? {}
          : {
              pins: {
                ...state.pins,
                [repositoryId]: Object.fromEntries(pins),
              },
            }),
      }
    }),
}))

/** Which layers a repository's map shows, re-rendering when they change. */
export function useLayers(repositoryId: string): Layers {
  return useCodeMapStore((state) => selectView(state, repositoryId).layers)
}

/** A repository's view, re-rendering when it changes. */
export function useRepositoryView(repositoryId: string): RepositoryView {
  return useCodeMapStore((state) => selectView(state, repositoryId))
}
