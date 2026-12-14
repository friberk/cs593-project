import { describe, expect, it } from 'vitest'
import {
  DEFAULT_LAYERS,
  drawsModel,
  groupingDrawn,
  groupingOf,
  type LayerCounts,
  layerCounts,
  layersOff,
  menuMarks,
  nothingShown,
} from './layers'
import {
  codeMap,
  hiddenCounts,
  modNode,
  pkgNode,
  srcLayout,
} from './projection/fixtures'

const COUNTS: LayerCounts = {
  code: 9,
  codeHeld: true,
  structural: 3,
  behavioral: 0,
  quantitative: 0,
}

describe('layerCounts', () => {
  it('counts the code in modules, tests included, and has no model yet', () => {
    const input = codeMap([
      pkgNode('py:pkg:p'),
      modNode('py:mod:p.a', 'py:pkg:p'),
      modNode('py:mod:p.b', 'py:pkg:p'),
    ])

    expect(layerCounts(input)).toEqual({
      code: 2,
      codeHeld: true,
      structural: 0,
      behavioral: 0,
      quantitative: 0,
    })
  })

  it('holds code in a map of packages alone, with no module to count', () => {
    // a regular package's `__init__.py` is on the package node, and the map is drawn for it
    const counts = layerCounts(codeMap([pkgNode('py:pkg:p')]))

    expect(counts.code).toBe(0)
    expect(counts.codeHeld).toBe(true)
  })

  it('holds no code in a map with no package and no module', () => {
    expect(layerCounts(codeMap([])).codeHeld).toBe(false)
  })

  it('takes the component count it is given', () => {
    expect(layerCounts(srcLayout, { structural: 4 }).structural).toBe(4)
  })
})

describe('nothingShown', () => {
  it('is false while the code is shown', () => {
    expect(nothingShown(DEFAULT_LAYERS, COUNTS)).toBe(false)
  })

  it('is false while the code is off but a model with something in it is on', () => {
    expect(nothingShown({ ...DEFAULT_LAYERS, code: false }, COUNTS)).toBe(false)
  })

  it('is true once the code is off and no layer that is on has anything in it', () => {
    expect(
      nothingShown(
        { ...DEFAULT_LAYERS, code: false },
        { ...COUNTS, structural: 0 },
      ),
    ).toBe(true)
  })

  it('is true once every layer is off', () => {
    expect(
      nothingShown(
        {
          ...DEFAULT_LAYERS,
          code: false,
          structural: false,
          behavioral: false,
          quantitative: false,
        },
        COUNTS,
      ),
    ).toBe(true)
  })

  it('counts the code as shown even when it has no modules: that is the code map’s own empty state', () => {
    expect(nothingShown(DEFAULT_LAYERS, { ...COUNTS, code: 0 })).toBe(false)
  })
})

describe('layersOff', () => {
  it('lists the code layer off in a map of packages alone', () => {
    expect(
      layersOff(
        { ...DEFAULT_LAYERS, code: false },
        { ...COUNTS, code: 0, codeHeld: true },
      ),
    ).toEqual(['code'])
  })

  it('leaves out the code layer when the map has no code at all', () => {
    expect(
      layersOff(
        { ...DEFAULT_LAYERS, code: false },
        { ...COUNTS, code: 0, codeHeld: false },
      ),
    ).toEqual([])
  })

  it('lists the layers that are off and have something in them', () => {
    expect(
      layersOff({ ...DEFAULT_LAYERS, code: false, structural: false }, COUNTS),
    ).toEqual(['code', 'structural'])
  })

  it('leaves out a layer with nothing in it', () => {
    expect(
      layersOff(
        { ...DEFAULT_LAYERS, behavioral: false, quantitative: false },
        COUNTS,
      ),
    ).toEqual([])
  })

  it('is empty while every layer is on', () => {
    expect(layersOff(DEFAULT_LAYERS, COUNTS)).toEqual([])
  })
})

describe('menuMarks', () => {
  const counts = COUNTS
  const hiding = hiddenCounts({ tests: 3 })

  it('names the filters that hide something while the code is shown', () => {
    expect(menuMarks(DEFAULT_LAYERS, counts, hiding)).toEqual({
      filters: true,
      layers: [],
      words: ['filters on'],
    })
  })

  it('names a layer that is off and holds something', () => {
    expect(
      menuMarks({ ...DEFAULT_LAYERS, code: false }, counts, hiddenCounts()),
    ).toEqual({ filters: false, layers: ['code'], words: ['Code is off'] })
  })

  it('does not blame the filters for what an off code layer already hides', () => {
    expect(
      menuMarks({ ...DEFAULT_LAYERS, code: false }, counts, hiding).words,
    ).toEqual(['Code is off'])
  })

  it('leaves out a layer with nothing in it', () => {
    expect(
      menuMarks(
        { ...DEFAULT_LAYERS, behavioral: false },
        counts,
        hiddenCounts(),
      ),
    ).toEqual({ filters: false, layers: [], words: [] })
  })

  it('lists every reason, the filters first', () => {
    expect(
      menuMarks({ ...DEFAULT_LAYERS, structural: false }, counts, hiding).words,
    ).toEqual(['filters on', 'Structural model is off'])
  })
})

describe('groupingOf', () => {
  it('is the code grouping while the structural layer is off', () => {
    expect(groupingOf({ ...DEFAULT_LAYERS, structural: false })).toBe('code')
    expect(
      groupingOf({ ...DEFAULT_LAYERS, code: false, structural: false }),
    ).toBe('code')
  })

  it('names the structural model while the structural layer is on, whether or not the code is', () => {
    expect(groupingOf(DEFAULT_LAYERS)).toBe('structural:components')
    expect(groupingOf({ ...DEFAULT_LAYERS, code: false })).toBe(
      'structural:components',
    )
  })
})

describe('what the layers and a model draw', () => {
  it('draws the model while its layer is on and there is one', () => {
    expect(drawsModel(DEFAULT_LAYERS, true)).toBe(true)
    expect(drawsModel(DEFAULT_LAYERS, false)).toBe(false)
    expect(drawsModel({ ...DEFAULT_LAYERS, structural: false }, true)).toBe(
      false,
    )
  })

  it('groups the map by the model only while it is drawn', () => {
    expect(groupingDrawn(DEFAULT_LAYERS, true)).toBe('structural:components')
    // a layer that is on with nothing to draw draws the code, and its positions are the code's
    expect(groupingDrawn(DEFAULT_LAYERS, false)).toBe('code')
    expect(groupingDrawn({ ...DEFAULT_LAYERS, structural: false }, true)).toBe(
      'code',
    )
  })
})
