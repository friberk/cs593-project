import { describe, expect, it } from 'vitest'
import { GROUP_PADDING } from './anchorLayout'
import { clampToFrame } from './clampToFrame'

describe('clampToFrame', () => {
  it('keeps a child below its group’s label and inside its left padding', () => {
    expect(clampToFrame('py:pkg:shop', { x: -40, y: 5 })).toEqual({
      x: GROUP_PADDING.left,
      y: GROUP_PADDING.top,
    })
    // right of and below the padding, a drop stands as it was made
    expect(clampToFrame('py:pkg:shop', { x: 300, y: 80 })).toEqual({
      x: 300,
      y: 80,
    })
  })

  it('leaves a top-level node where it was dropped', () => {
    expect(clampToFrame(null, { x: -40, y: -5 })).toEqual({ x: -40, y: -5 })
  })

  it('refuses a drop that is not a finite point', () => {
    // JSON writes NaN as null, and a saved view with one is not read back at all
    for (const parent of [null, 'py:pkg:shop'])
      for (const position of [
        { x: Number.NaN, y: 40 },
        { x: 40, y: Number.POSITIVE_INFINITY },
        { x: Number.NEGATIVE_INFINITY, y: 40 },
      ])
        expect(clampToFrame(parent, position)).toBeNull()
  })
})
