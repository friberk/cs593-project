import { holdings } from '@/features/code-map/nodes/nodeVocabulary'
import { formatCount } from '@/shared/format/count'

// The words the details card writes about a node (the Details brief, "Copy"). Pure, so
// each form is pinned by a test.

const SHOWN_LINES = 5

/** `line 3`, `lines 3, 17, 42`, and over five `lines 3, 17, 42, 56, 61 and 4 more`. */
export function linesText(
  lines: readonly number[],
  { full = false }: { full?: boolean } = {},
): string {
  if (lines.length === 1) return `line ${lines[0]}`
  if (full || lines.length <= SHOWN_LINES) return `lines ${lines.join(', ')}`
  const rest = lines.length - SHOWN_LINES
  return `lines ${lines.slice(0, SHOWN_LINES).join(', ')} and ${formatCount(rest)} more`
}

type Span = { start_line: number; end_line: number }

/** `12–48`, or `12` for one line. */
export function spanText(span: Span | null): string | null {
  if (span === null) return null
  return span.start_line === span.end_line
    ? `${span.start_line}`
    : `${span.start_line}–${span.end_line}`
}

/** `lines 12 to 48`, or `line 12`: the span as a screen reader hears it. */
export function spanWords(span: Span | null): string | null {
  if (span === null) return null
  return span.start_line === span.end_line
    ? `line ${span.start_line}`
    : `lines ${span.start_line} to ${span.end_line}`
}

/** `12 modules · 48 classes · 210 functions`, zeros left out; `No classes or functions` if all are.
 * The words are `holdings`', which the canvas's tooltip says too. */
export function countsText(counts: {
  modules: number
  classes: number
  functions: number
}): string {
  const parts = holdings(counts).map(
    ({ n, noun }) => `${formatCount(n)}\u00a0${noun}`,
  )
  return parts.length === 0 ? 'No classes or functions' : parts.join(' · ')
}

/** How many classes and functions a list of definitions holds (a method is a function). The one
 * source of the counts a node's header and its definitions section both give. */
export function definitionCounts(definitions: readonly { kind: string }[]): {
  classes: number
  functions: number
} {
  return {
    classes: definitions.filter((definition) => definition.kind === 'class')
      .length,
    functions: definitions.filter(
      (definition) => definition.kind === 'function',
    ).length,
  }
}

/**
 * The name of a row of a package's Contents: `catalog, 3 modules, namespace package`. A row shows
 * its name and then the count of its modules (`catalog 3`), so the name starts with those words in
 * that order (WCAG 2.5.3, label in name); what a glyph says (the kind, test code) follows.
 * `modules` is null for a node that shows no count; `kind` is the kind word in lower case.
 */
export function contentsLabel({
  name,
  kind,
  modules,
  test,
}: {
  name: string
  kind: string
  modules: number | null
  test: boolean
}): string {
  return [
    name,
    modules === null
      ? null
      : `${modules} ${modules === 1 ? 'module' : 'modules'}`,
    kind,
    test ? 'test code' : null,
  ]
    .filter((part): part is string => part !== null)
    .join(', ')
}

/** A node's name as the code writes it: the id without its scheme and kind tag (`shop.cart`). */
export function qualifiedOf(id: string): string {
  if (id.startsWith('dir:')) return id.slice(4)
  const first = id.indexOf(':')
  const second = id.indexOf(':', first + 1)
  return second < 0 ? id : id.slice(second + 1)
}
