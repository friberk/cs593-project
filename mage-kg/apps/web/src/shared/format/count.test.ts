import { describe, expect, it } from 'vitest'
import { formatCount, pluralize } from './count'

describe('formatCount', () => {
  it('groups thousands with commas, as the English copy around it does', () => {
    expect(formatCount(5_310)).toBe('5,310')
    expect(formatCount(1_234_567)).toBe('1,234,567')
  })

  it('leaves a small count alone', () => {
    expect(formatCount(412)).toBe('412')
    expect(formatCount(0)).toBe('0')
  })
})

describe('pluralize', () => {
  // The number and its noun never part at a line break.
  it('writes one in the singular and the rest in the plural', () => {
    expect(pluralize(1, 'earlier run', 'earlier runs')).toBe(
      '1\u00a0earlier run',
    )
    expect(pluralize(0, 'earlier run', 'earlier runs')).toBe(
      '0\u00a0earlier runs',
    )
    expect(pluralize(3, 'earlier run', 'earlier runs')).toBe(
      '3\u00a0earlier runs',
    )
  })

  it('groups the count', () => {
    expect(pluralize(1_200, 'symlink', 'symlinks')).toBe('1,200\u00a0symlinks')
  })
})
