import type { Grouping, Layers } from '../layers'
import type { LayoutMemory, Pin, Point } from '../layout/types'
import type { FilterKey } from '../projection/types'

// The parts of a repository's code map view that come back with it: what the store keeps as the
// working copy, and what the view document carries to the engine and back (ADR 0025). They live
// apart from both, so the store and the document each import them and never each other.

/** What a user chose to see of a repository's map. */
export type RepositoryView = {
  /** The open packages and folders. */
  expanded: ReadonlySet<string>
  /** The first view (see `initialExpanded`) has been applied, or the user has opened or closed
   * something, which is a choice the first view must not undo. */
  seeded: boolean
  showTests: boolean
  hiddenKinds: ReadonlySet<FilterKey>
  /** Which layers the map shows: the code, and the models derived from it. */
  layers: Layers
}

/** Where the view was left: React Flow's `Viewport`. */
export type SavedViewport = { x: number; y: number; zoom: number }

/** What a repository's map needs to come back where it was: the layout's own record of where
 * everything is and how it got there, and the viewport. */
export type SavedLayout = {
  positions: ReadonlyMap<string, Point>
  /** Absent only for a layout saved without it (its document was too large to keep it): the next
   * layout then anchors by positions alone. */
  memory?: LayoutMemory
  /** `null` until the view has been fitted or moved. */
  viewport: SavedViewport | null
}

/** What one grouping other than the code remembers (a `layouts` entry of the view document): its
 * layout, if it has been laid out, and the pins of the nodes dragged in it. */
export type SavedGrouping = {
  layout: SavedLayout | null
  pins: ReadonlyMap<string, Pin>
}

/** What a repository's map needs to come back as it was left: the store's view, and the layout and
 * pins of each grouping. `layout` and `pins` are the code grouping's (the document's top-level
 * keys, as every document before groupings had them); `layouts` holds the others by grouping, and
 * is absent while none has anything to remember. */
export type SavedView = {
  view: RepositoryView
  layout: SavedLayout | null
  pins: ReadonlyMap<string, Pin>
  layouts?: ReadonlyMap<Grouping, SavedGrouping>
}
