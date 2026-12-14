// What a node says about itself, in words and in pixels: its kind word, its accessible name, and
// the width the layout reserves for it. Pure, so the layout knows every size before anything renders.
import { formatCount, pluralize } from '@/shared/format/count'
import { NOT_IN_THE_MODEL } from '../projection/structural'
import type { MapNode, MapNodeKind, VisibleNode } from '../projection/types'

/** Every node is one 32px row, the sidebar row's height (DESIGN.md, Graph vocabulary). */
export const NODE_HEIGHT = 32
export const MIN_NODE_WIDTH = 112
export const MAX_NODE_WIDTH = 256

// A row is 8px of padding, a 16px glyph, an 8px gap, the name, an 8px gap and the marks (one span,
// 4px apart), then 8px of padding. These are the DOM's own numbers (`NodeLabel`), with the name's
// characters a little over what Geist's lower case needs, so a name never clips.
const ROW_CHROME = 8 + (16 + 8) + 8
const NAME_MARKS_GAP = 8
const NAME_CHARACTER = 7.5
// Geist Mono 12px (the module count) is 0.6em a character.
const COUNT_CHARACTER = 7.2
// Geist 12px (the words of an unrealized component) a little over 0.5em a character.
const WORDS_CHARACTER = 6.3
// A 16px mark and the 4px gap that follows it; a 24px chevron and its gap.
const MARK = 16 + 4
const CHEVRON = 24 + 4

/**
 * The zoom below which a module's or an outside package's name is not drawn: the node is its surface
 * and its stroke. At 12px a name at half size is 6px, so no name smaller than that is drawn. The
 * first view never opens below it (`firstViewFit`), so what it shows can be read.
 */
export const NAMES_FROM_ZOOM = 0.5

/** What the map says of a component no code realizes (the design's copy, verbatim): after its name,
 * and in its accessible name in lower case. */
export const NOT_REALIZED = 'Not realized in the code'

/** What a node is: a kind of code, or the model's own. */
type Kinded = { kind: MapNodeKind; languageKind: string }

/** The kind of a node, as the map's copy words it. */
export function kindWord(node: Kinded): string {
  switch (node.kind) {
    case 'directory':
      return node.languageKind === 'source root' ? 'Source root' : 'Folder'
    case 'package':
      return node.languageKind === 'namespace package'
        ? 'Namespace package'
        : 'Package'
    case 'module':
      return node.languageKind === 'script' ? 'Script' : 'Module'
    case 'external':
      return node.languageKind === 'stdlib'
        ? 'Standard library'
        : 'Third-party package'
    case 'component':
      return 'Component'
    case 'unmapped':
      return NOT_IN_THE_MODEL
  }
}

/** One kind of thing a node holds: how many, and the noun for it (`12`, `modules`). */
export type Holding = { n: number; noun: string }

/**
 * What a node holds, zeros left out, in the order modules, classes, functions: the one function the
 * canvas's tooltip and the details card both say it with, so the two never disagree about
 * the same node. A module's classes and functions are the ones it defines; a package's or a
 * folder's are everything below it.
 */
export function holdings(counts: MapNode['counts']): Holding[] {
  const all: Holding[] = [
    { n: counts.modules, noun: counts.modules === 1 ? 'module' : 'modules' },
    { n: counts.classes, noun: counts.classes === 1 ? 'class' : 'classes' },
    {
      n: counts.functions,
      noun: counts.functions === 1 ? 'function' : 'functions',
    },
  ]
  return all.filter(({ n }) => n > 0)
}

type Counted = Pick<VisibleNode<MapNodeKind>, 'kind' | 'counts' | 'component'>

/**
 * How many modules a node shows it holds, or `null` when it shows none: packages and folders, a
 * component and `Not in the model`. A component whose only code is its package file holds no
 * module of its own and still holds 1; one no code realizes holds none to count.
 */
export function moduleCountOf(node: Counted): number | null {
  switch (node.kind) {
    case 'package':
    case 'directory':
    case 'unmapped':
      return node.counts.modules
    case 'component':
      return node.component?.realized === false
        ? null
        : Math.max(1, node.counts.modules)
    default:
      return null
  }
}

/** Whether a node shows how many modules it holds. */
export function showsModuleCount(node: Counted): boolean {
  return moduleCountOf(node) !== null
}

export function isTest(node: Pick<MapNode, 'roles'>): boolean {
  return node.roles.includes('test')
}

/** What a component's row adds to a name that tells it from another of the same label. */
function inside(apart: string | null): string[] {
  return apart === null ? [] : [`in ${apart}`]
}

/**
 * `codegraph, package, 12 modules, in an import cycle`: everything a sighted reader gets from the
 * row's glyphs and marks, in words. A component leads with its kind (`Component catalog, 3
 * modules`) and says what it holds, or that no code realizes it; `Not in the model` is its own
 * kind. `apart` is what tells a component from another of its label (the component it is part of),
 * and comes last.
 */
export function accessibleName(
  node: VisibleNode<MapNodeKind>,
  apart: string | null = null,
): string {
  const heading =
    node.kind === 'component'
      ? [`${kindWord(node)} ${node.name}`]
      : node.kind === 'unmapped'
        ? [node.name]
        : [node.name, kindWord(node).toLowerCase()]
  const parts = [...heading]
  const modules = moduleCountOf(node)
  if (modules !== null) parts.push(pluralize(modules, 'module', 'modules'))
  else if (node.component?.realized === false) {
    parts.push(NOT_REALIZED.toLowerCase())
  }
  if (isTest(node)) parts.push('test code')
  if (node.inCycle) parts.push('in an import cycle')
  else if (node.containsCycle) parts.push('contains an import cycle')
  return [...parts, ...inside(apart)].join(', ')
}

/** The width of a node's row: its name and its marks, between the minimum and the maximum. A name
 * longer than that truncates, and the tooltip gives it whole. The words of a component no code
 * realizes come after that, so they never cost the name its room. */
export function nodeWidth(node: VisibleNode<MapNodeKind>): number {
  let marks = 0
  if (node.inCycle || node.containsCycle) marks += MARK
  if (isTest(node)) marks += MARK
  const modules = moduleCountOf(node)
  if (modules !== null) {
    marks += formatCount(modules).length * COUNT_CHARACTER + 4
  }
  if (node.expandable) marks += CHEVRON
  const row =
    ROW_CHROME +
    node.name.length * NAME_CHARACTER +
    (marks === 0 ? 0 : NAME_MARKS_GAP + marks)
  const clamped = Math.min(MAX_NODE_WIDTH, Math.max(MIN_NODE_WIDTH, row))
  // the words lead the marks: 8px from the name, else 4px from the marks that follow them
  const words =
    node.component?.realized === false
      ? (marks === 0 ? NAME_MARKS_GAP : 4) +
        NOT_REALIZED.length * WORDS_CHARACTER
      : 0
  return Math.ceil(clamped + words)
}
