import { filterCounts } from './projection/filterCounts'
import type { CodeMapInput, HiddenCounts } from './projection/types'

// The layers a repository's code map can show (design §22.2): the code, and the models derived
// from it. Which are on is part of a repository's saved view (ADR 0025), so it comes back as it was
// left. Nothing here draws anything: the menu, the palette and the pane read it.

/** What a layer is called in the view document and the store. */
export type LayerKey = 'code' | 'structural' | 'behavioral' | 'quantitative'

/** Which layers the map shows, and which structural model groups it (only Components in
 * Phase 5: a module sits in one grouping at a time). */
export type Layers = {
  code: boolean
  structural: boolean
  structuralModel: 'components'
  behavioral: boolean
  quantitative: boolean
}

/**
 * What groups the map's nodes, which is what a layout's positions and a drop's pins belong to
 * (Phase 5A): the code's own packages and folders, or a structural model's components. A node has
 * a different place in each, so each remembers its own.
 */
export type Grouping = 'code' | `structural:${string}`

/** The grouping the layers draw: a structural model's while its layer is on (the code beside it or
 * not), else the code's. */
export function groupingOf(layers: Layers): Grouping {
  return layers.structural ? `structural:${layers.structuralModel}` : 'code'
}

/** Whether the structural model is what groups the map: its layer is on, and there is a model to
 * draw. A layer that is on with no model draws the code alone. */
export function drawsModel(layers: Layers, hasModel: boolean): boolean {
  return layers.structural && hasModel
}

/** The grouping the layers and the model give the map: the model's components while they are
 * drawn, else the code's own packages. */
export function groupingDrawn(layers: Layers, hasModel: boolean): Grouping {
  return groupingOf({ ...layers, structural: drawsModel(layers, hasModel) })
}

/** How many things each layer holds. Behavioral and quantitative models are 0 until they exist. */
export type LayerCounts = {
  /** The code's modules, which is what the menu counts. */
  code: number
  /** The code holds something: a package or a module. A map of packages alone has 0 modules and
   * is still drawn (a regular package's `__init__.py` is on the package node). */
  codeHeld: boolean
  structural: number
  behavioral: 0
  quantitative: 0
}

/** A first visit shows every layer. A layer with nothing in it (no model yet) draws nothing. */
export const DEFAULT_LAYERS: Layers = {
  code: true,
  structural: true,
  structuralModel: 'components',
  behavioral: true,
  quantitative: true,
}

/** What the menu, the palette and the header's mark call each layer. */
export const LAYER_NAMES: Readonly<Record<LayerKey, string>> = {
  code: 'Code',
  structural: 'Structural model',
  behavioral: 'Behavioral models',
  quantitative: 'Quantitative models',
}

const LAYER_KEYS: readonly LayerKey[] = [
  'code',
  'structural',
  'behavioral',
  'quantitative',
]

/** What each layer holds for this map. The code is its modules (tests included: the filters decide
 * which are drawn); `structural` is the model's component count, 0 while there is no model. */
export function layerCounts(
  input: CodeMapInput,
  { structural = 0 }: { structural?: number } = {},
): LayerCounts {
  return {
    code: filterCounts(input).kinds.module,
    codeHeld: input.nodes.some(
      (node) => node.kind === 'module' || node.kind === 'package',
    ),
    structural,
    behavioral: 0,
    quantitative: 0,
  }
}

/** Whether a layer holds anything at all. The code does while the map has a package or a module
 * (the code map's own empty state is for a map with neither). */
export function holds(counts: LayerCounts, layer: LayerKey): boolean {
  return layer === 'code' ? counts.codeHeld : counts[layer] > 0
}

/** Whether the map has nothing to draw: the code is off and no other layer that is on holds
 * anything. The code that is on but empty is the code map's own empty state, not this one. */
export function nothingShown(layers: Layers, counts: LayerCounts): boolean {
  if (layers.code) return false
  return !LAYER_KEYS.some((key) => layers[key] && holds(counts, key))
}

/** The layers that are off although they hold something: what the header's "…" button marks. A
 * layer with nothing in it hides nothing, so turning it off is not worth a mark. */
export function layersOff(layers: Layers, counts: LayerCounts): LayerKey[] {
  return LAYER_KEYS.filter((key) => !layers[key] && holds(counts, key))
}

/** Whether a filter, never the level, hides something: what the mark on the header's "…" says. */
export function filtersHide(hidden: HiddenCounts): boolean {
  return hidden.tests + hidden.kinds.external + hidden.kinds.stdlib > 0
}

/** Why the header's "…" button is marked: the filters that hide something, and the layers that are
 * off although they hold something. */
export type MenuMarks = {
  filters: boolean
  layers: LayerKey[]
  /** The same, as the button's name says it: `filters on`, `Code is off`. */
  words: string[]
}

/**
 * What marks the "…" button. The filters are the code layer's, so with the code off they hide
 * nothing more and are not blamed; a layer with nothing in it (no model yet) hides nothing by being
 * off, so it is not marked either. The level is shown as chosen and never marks.
 */
export function menuMarks(
  layers: Layers,
  counts: LayerCounts,
  hidden: HiddenCounts,
): MenuMarks {
  const filters = layers.code && filtersHide(hidden)
  const off = layersOff(layers, counts)
  return {
    filters,
    layers: off,
    words: [
      ...(filters ? ['filters on'] : []),
      ...off.map((layer) => `${LAYER_NAMES[layer]} is off`),
    ],
  }
}
