import { DEFAULT_LAYERS, type Grouping, type Layers } from '../layers'
import { compareIds } from '../layout/nodeTree'
import type {
  AncestorGrowth,
  DragGrowth,
  Expansion,
  LayoutMemory,
  Pin,
  Point,
  Shift,
  Size,
} from '../layout/types'
import type { FilterKey } from '../projection/types'
import type {
  SavedGrouping,
  SavedLayout,
  SavedView,
  SavedViewport,
} from './types'

// A repository's code map view, as the engine keeps it (ADR 0025): one JSON document the engine
// treats as opaque but for its integer `version`. The shape is the client's own, so it is written
// here by hand and never generated. Every field but `version` is optional and takes its first-visit
// default when absent: `{"version": 1}` is the empty view.
//
// - A `Set` is a sorted array (ids in code-unit order); a `Map` keyed by id is an object whose keys
//   are written in that order. A `Point` is `[x, y]`, a `Size` `[width, height]`, a `Shift`
//   `[before, after]`. Numbers are written as JavaScript gives them, never rounded: the collapse
//   rule compares positions with `===`.
// - `version` is written first, as the engine stores it.
// - `expanded` is written once the first view has been applied (`seeded`), so a document without
//   it still gets the first view.
// - The layout memory's `dragGrowths` (Phase 4.6) is written only when there is one, in order, so a
//   document from before it, or with none, is the same document.
// - `layers` (Phase 5A) is written only when a layer is off, so a document from before it, or with
//   every layer on, is the same document; absent, it reads as every layer on.
// - `layouts` (Phase 5A) holds the positions, memory, pins and viewport of each grouping other than
//   the code, by grouping (`structural:components`). The code grouping's are the top-level keys, as
//   every document before groupings had them, so a document without `layouts` loses nothing. It is
//   written only when such a grouping has a layout or a pin.
// - Decoding is strict and total: another `version`, or any field of the wrong shape, is "nothing
//   saved" (`null`), and the next save overwrites it. A future version adds its migration here.

type Pair = [number, number]
type ShiftV1 = [Pair, Pair]

type GrowthV1 = {
  group: string
  before: Pair
  after: Pair
  shifts: Record<string, ShiftV1>
}

type ExpansionV1 = {
  order: number
  shifts: Record<string, ShiftV1>
  ancestors: GrowthV1[]
}

type DragGrowthV1 = { order: number; growths: GrowthV1[] }

export type LayoutMemoryV1 = {
  sizes: Record<string, Pair>
  parents: Record<string, string | null>
  expansions: Record<string, ExpansionV1>
  dragGrowths?: DragGrowthV1[]
}

type PinV1 = { parent: string | null; at: Pair }

/** What one grouping other than the code remembers: the same keys as the document's top level. */
export type GroupingV1 = {
  positions?: Record<string, Pair>
  memory?: LayoutMemoryV1
  pins?: Record<string, PinV1>
  viewport?: SavedViewport | null
}

export type CodeMapViewV1 = GroupingV1 & {
  version: 1
  expanded?: string[]
  showTests?: boolean
  hiddenKinds?: FilterKey[]
  layers?: Layers
  /** The layouts and pins of the groupings other than the code, by grouping
   * (`structural:components`); the code's are the top-level keys. */
  layouts?: Record<string, GroupingV1>
}

/** The most the engine keeps, in bytes of its compact UTF-8 encoding (it answers 413 above it). */
export const VIEW_DOCUMENT_MAX_BYTES = 1_048_576

/** Room kept under that limit: the engine measures its own encoding, which writes some numbers a
 * byte longer than JavaScript does (`1e-07` for `1e-7`), and a 413 stops saving for good. */
export const VIEW_DOCUMENT_MARGIN_BYTES = 1_024

const FILTER_KEYS: ReadonlySet<string> = new Set<FilterKey>([
  'directory',
  'package',
  'module',
  'external',
  'stdlib',
])

const sortedIds = (ids: Iterable<string>): string[] => [...ids].sort(compareIds)

/** A map keyed by id, as an object whose keys are in id order. */
function byId<T, U>(
  map: ReadonlyMap<string, T>,
  encode: (value: T) => U,
): Record<string, U> {
  return Object.fromEntries(
    sortedIds(map.keys()).map((id) => [id, encode(map.get(id) as T)]),
  )
}

const pointOf = ({ x, y }: Point): Pair => [x, y]
const sizeOf = ({ width, height }: Size): Pair => [width, height]
const shiftOf = ({ before, after }: Shift): ShiftV1 => [
  pointOf(before),
  pointOf(after),
]

const growthOf = (growth: AncestorGrowth): GrowthV1 => ({
  group: growth.group,
  before: sizeOf(growth.before),
  after: sizeOf(growth.after),
  shifts: byId(growth.shifts, shiftOf),
})

function encodeMemory(memory: LayoutMemory): LayoutMemoryV1 {
  const dragGrowths = memory.dragGrowths ?? []
  return {
    sizes: byId(memory.sizes, sizeOf),
    parents: byId(memory.parents, (parent) => parent),
    expansions: byId(memory.expansions, (expansion) => ({
      order: expansion.order,
      shifts: byId(expansion.shifts, shiftOf),
      ancestors: expansion.ancestors.map(growthOf),
    })),
    ...(dragGrowths.length === 0
      ? {}
      : {
          dragGrowths: dragGrowths.map((drag) => ({
            order: drag.order,
            growths: drag.growths.map(growthOf),
          })),
        }),
  }
}

const sameLayers = (a: Layers, b: Layers): boolean =>
  a.code === b.code &&
  a.structural === b.structural &&
  a.structuralModel === b.structuralModel &&
  a.behavioral === b.behavioral &&
  a.quantitative === b.quantitative

const pinOf = (pin: Pin): PinV1 => ({
  parent: pin.parent,
  at: pointOf(pin.position),
})

const viewportOf = (viewport: SavedViewport | null): SavedViewport | null =>
  viewport === null
    ? null
    : { x: viewport.x, y: viewport.y, zoom: viewport.zoom }

/** A layout's positions and memory, and where the view was left: the keys a grouping shares with
 * the document's top level, in the order the top level writes them. */
function encodeLayout(layout: SavedLayout) {
  return {
    positions: byId(layout.positions, pointOf),
    ...(layout.memory === undefined
      ? {}
      : { memory: encodeMemory(layout.memory) }),
  }
}

/** A grouping other than the code, which writes nothing for what it does not have. */
function encodeGrouping({ layout, pins }: SavedGrouping): GroupingV1 {
  return {
    ...(layout === null ? {} : encodeLayout(layout)),
    ...(pins.size === 0 ? {} : { pins: byId(pins, pinOf) }),
    ...(layout === null ? {} : { viewport: viewportOf(layout.viewport) }),
  }
}

const remembers = ({ layout, pins }: SavedGrouping): boolean =>
  layout !== null || pins.size > 0

/** The document for a repository's saved view, `version` first. */
export function encodeView({
  view,
  layout,
  pins,
  layouts = new Map(),
}: SavedView): CodeMapViewV1 {
  const others = new Map([...layouts].filter(([, each]) => remembers(each)))
  return {
    version: 1,
    ...(view.seeded ? { expanded: sortedIds(view.expanded) } : {}),
    showTests: view.showTests,
    hiddenKinds: sortedIds(view.hiddenKinds) as FilterKey[],
    ...(sameLayers(view.layers, DEFAULT_LAYERS) ? {} : { layers: view.layers }),
    ...(layout === null ? {} : encodeLayout(layout)),
    pins: byId(pins, pinOf),
    ...(layout === null ? {} : { viewport: viewportOf(layout.viewport) }),
    ...(others.size === 0 ? {} : { layouts: byId(others, encodeGrouping) }),
  }
}

/** Thrown by a reader on the first field of the wrong shape; `decodeView` answers it with `null`. */
class Malformed extends Error {}

function malformed(): never {
  throw new Malformed()
}

type Fields = Record<string, unknown>

function fields(value: unknown): Fields {
  if (typeof value !== 'object' || value === null || Array.isArray(value))
    malformed()
  return value as Fields
}

function finite(value: unknown): number {
  if (typeof value !== 'number' || !Number.isFinite(value)) malformed()
  return value
}

function text(value: unknown): string {
  if (typeof value !== 'string') malformed()
  return value
}

function textOrNull(value: unknown): string | null {
  return value === null ? null : text(value)
}

function list<T>(value: unknown, read: (item: unknown) => T): T[] {
  if (!Array.isArray(value)) malformed()
  return value.map(read)
}

function pair(value: unknown): Pair {
  if (!Array.isArray(value) || value.length !== 2) malformed()
  return [finite(value[0]), finite(value[1])]
}

const point = (value: unknown): Point => {
  const [x, y] = pair(value)
  return { x, y }
}

const size = (value: unknown): Size => {
  const [width, height] = pair(value)
  return { width, height }
}

function shift(value: unknown): Shift {
  if (!Array.isArray(value) || value.length !== 2) malformed()
  return { before: point(value[0]), after: point(value[1]) }
}

/** An object keyed by id, as a map in the document's key order. */
function mapOf<T>(value: unknown, read: (item: unknown) => T): Map<string, T> {
  return new Map(
    Object.entries(fields(value)).map(([id, item]) => [id, read(item)]),
  )
}

function ancestor(value: unknown): AncestorGrowth {
  const growth = fields(value)
  return {
    group: text(growth.group),
    before: size(growth.before),
    after: size(growth.after),
    shifts: mapOf(growth.shifts, shift),
  }
}

function expansion(value: unknown): Expansion {
  const record = fields(value)
  return {
    order: finite(record.order),
    shifts: mapOf(record.shifts, shift),
    ancestors: list(record.ancestors, ancestor),
  }
}

function dragGrowth(value: unknown): DragGrowth {
  const record = fields(value)
  return {
    order: finite(record.order),
    growths: list(record.growths, ancestor),
  }
}

function layoutMemory(value: unknown): LayoutMemory {
  const record = fields(value)
  return {
    sizes: mapOf(record.sizes, size),
    parents: mapOf(record.parents, textOrNull),
    expansions: mapOf(record.expansions, expansion),
    ...(record.dragGrowths === undefined
      ? {}
      : { dragGrowths: list(record.dragGrowths, dragGrowth) }),
  }
}

function pin(value: unknown): Pin {
  const record = fields(value)
  return { parent: textOrNull(record.parent), position: point(record.at) }
}

function viewport(value: unknown): SavedViewport | null {
  if (value === null) return null
  const record = fields(value)
  const zoom = finite(record.zoom)
  if (zoom <= 0) malformed()
  return { x: finite(record.x), y: finite(record.y), zoom }
}

function filterKey(value: unknown): FilterKey {
  const key = text(value)
  if (!FILTER_KEYS.has(key)) malformed()
  return key as FilterKey
}

function boolean(value: unknown): boolean {
  if (typeof value !== 'boolean') malformed()
  return value
}

function layers(value: unknown): Layers {
  const record = fields(value)
  const flag = (key: Exclude<keyof Layers, 'structuralModel'>): boolean =>
    record[key] === undefined ? DEFAULT_LAYERS[key] : boolean(record[key])
  // only Components groups the map in Phase 5; another grouping is a later version's
  if (
    record.structuralModel !== undefined &&
    record.structuralModel !== 'components'
  )
    malformed()
  return {
    code: flag('code'),
    structural: flag('structural'),
    structuralModel: 'components',
    behavioral: flag('behavioral'),
    quantitative: flag('quantitative'),
  }
}

/** A field of a record, read, or `undefined` while the record does not have it. */
function optionalIn<T>(
  record: Fields,
  key: string,
  read: (value: unknown) => T,
): T | undefined {
  return record[key] === undefined ? undefined : read(record[key])
}

/** The layout a record holds, in the keys the top level and a grouping share. Positions are what
 * makes a layout: without them the memory and viewport have nothing to hold. */
function layoutOf(record: Fields): SavedLayout | null {
  const positions = optionalIn(record, 'positions', (value) =>
    mapOf(value, point),
  )
  const memory = optionalIn(record, 'memory', layoutMemory)
  const saved = optionalIn(record, 'viewport', viewport)
  return positions === undefined
    ? null
    : {
        positions,
        ...(memory === undefined ? {} : { memory }),
        viewport: saved ?? null,
      }
}

const pinsOf = (record: Fields): Map<string, Pin> =>
  optionalIn(record, 'pins', (value) => mapOf(value, pin)) ?? new Map()

/** The grouping a `layouts` key names: a structural model's. The code's is the top level. */
function groupingKey(key: string): Grouping {
  if (!key.startsWith('structural:') || key === 'structural:') malformed()
  return key as Grouping
}

function otherGroupings(value: unknown): Map<Grouping, SavedGrouping> {
  return new Map(
    Object.entries(fields(value)).map(([key, entry]) => {
      const record = fields(entry)
      return [
        groupingKey(key),
        { layout: layoutOf(record), pins: pinsOf(record) },
      ]
    }),
  )
}

function decodeV1(document: Fields): SavedView {
  const optional = <T>(key: string, read: (value: unknown) => T) =>
    optionalIn(document, key, read)
  const expanded = optional('expanded', (value) => list(value, text))
  const others = optional('layouts', otherGroupings)
  return {
    view: {
      expanded: new Set(expanded),
      // the open groups are written once the first view has been applied
      seeded: expanded !== undefined,
      showTests: optional('showTests', boolean) ?? false,
      hiddenKinds: new Set(optional('hiddenKinds', (v) => list(v, filterKey))),
      layers: optional('layers', layers) ?? DEFAULT_LAYERS,
    },
    layout: layoutOf(document),
    pins: pinsOf(document),
    ...(others === undefined ? {} : { layouts: others }),
  }
}

/** A saved view from what the engine served, or `null` for anything this client cannot read. */
export function decodeView(document: unknown): SavedView | null {
  try {
    const record = fields(document)
    if (record.version !== 1) return null
    return decodeV1(record)
  } catch (error) {
    if (error instanceof Malformed) return null
    throw error
  }
}

const bytesOf = (document: CodeMapViewV1): number =>
  new TextEncoder().encode(JSON.stringify(document)).byteLength

const BUDGET_BYTES = VIEW_DOCUMENT_MAX_BYTES - VIEW_DOCUMENT_MARGIN_BYTES

/** The document without the layout memory of the groupings but the code's. */
function withoutStructuralMemory(document: CodeMapViewV1): CodeMapViewV1 {
  const { layouts } = document
  if (layouts === undefined) return document
  return {
    ...document,
    layouts: Object.fromEntries(
      Object.entries(layouts).map(
        ([grouping, { memory: _memory, ...kept }]) => [grouping, kept],
      ),
    ),
  }
}

/** The document without any grouping's layout memory, the code's and the others'. */
function withoutMemory(document: CodeMapViewV1): CodeMapViewV1 {
  const { memory: _dropped, ...rest } = withoutStructuralMemory(document)
  return rest
}

/** What `fitDocument` left out to make a document fit: nothing, the layout memory of the groupings
 * but the code's, or every grouping's. */
export type Dropped = 'nothing' | 'structural' | 'all'

export type FittedDocument = { document: CodeMapViewV1; dropped: Dropped }

const hasStructuralMemory = ({ layouts }: CodeMapViewV1): boolean =>
  Object.values(layouts ?? {}).some((entry) => entry.memory !== undefined)

/**
 * The document as the engine will take it, and what was left out of it: as it is when it is within
 * the limit (less the margin); else without the layout memory of the groupings but the code's (the
 * components' outlines are always open, so what they remember is the cheapest to lose); else
 * without any grouping's layout memory (the next layout then anchors by positions alone); else
 * `null`: it is not saved.
 */
export function fitDocument(document: CodeMapViewV1): FittedDocument | null {
  if (bytesOf(document) <= BUDGET_BYTES) {
    return { document, dropped: 'nothing' }
  }
  if (hasStructuralMemory(document)) {
    const lighter = withoutStructuralMemory(document)
    if (bytesOf(lighter) <= BUDGET_BYTES) {
      return { document: lighter, dropped: 'structural' }
    }
  }
  const lightest = withoutMemory(document)
  return bytesOf(lightest) <= BUDGET_BYTES
    ? { document: lightest, dropped: 'all' }
    : null
}
