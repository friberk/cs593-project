import { glyphOf } from '@/features/code-map/nodes/glyphs'
import { kindWord } from '@/features/code-map/nodes/nodeVocabulary'
import type { CodeNodeKind } from '@/features/code-map/projection/types'
import type { CodeNodeOut } from '@/shared/api/generated/model'

/**
 * The glyph and the word a node is introduced by, in the canvas's own vocabulary: a class or a
 * function is not a node of the map, so it says its own kind.
 */
export function kindOf(details: CodeNodeOut) {
  const structure =
    details.kind === 'class' || details.kind === 'function'
      ? undefined
      : (details.kind as CodeNodeKind)
  const shape = {
    kind: structure ?? ('module' as CodeNodeKind),
    languageKind: details.language_kind,
  }
  return {
    Glyph: glyphOf(shape),
    word: structure === undefined ? details.kind : kindWord(shape),
  }
}
