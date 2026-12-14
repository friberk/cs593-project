import { describe, expect, it } from 'vitest'
import { indexFailureFixture } from '@/test/repositories'
import { codeMap } from './projection/fixtures'
import { type CodeMapData, type CodeMapState, drawableMap } from './useCodeMap'

const MAP: CodeMapData = {
  input: codeMap([]),
  treeId: 'tre_1',
  indexedAt: null,
  counts: {
    directories: 0,
    packages: 0,
    modules: 0,
    classes: 0,
    functions: 0,
    test_modules: 0,
  },
  fidelity: [],
}

describe('the map a code map state draws', () => {
  it.each<[string, CodeMapState]>([
    ['ready', { kind: 'ready', map: MAP }],
    ['updating', { kind: 'updating', map: MAP }],
    [
      'failed, with the map that came before',
      { kind: 'failed', failure: indexFailureFixture(), map: MAP },
    ],
  ])('is the map when the state is %s', (_name, state) => {
    expect(drawableMap(state)).toBe(MAP)
  })

  it.each<[string, CodeMapState]>([
    ['loading', { kind: 'loading' }],
    ['indexing', { kind: 'indexing' }],
    [
      'not loaded',
      {
        kind: 'load-failed',
        retry: () => {},
      },
    ],
    [
      'failed, with no map before it',
      { kind: 'failed', failure: indexFailureFixture(), map: null },
    ],
    // an index that found no Python has a map, and nothing to draw
    ['empty', { kind: 'empty', map: MAP }],
    ['missing', { kind: 'missing', reason: { kind: 'never-scanned' } }],
  ])('is nothing when the state is %s', (_name, state) => {
    expect(drawableMap(state)).toBeUndefined()
  })
})
