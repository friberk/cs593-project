import { describe, expect, it } from 'vitest'
import { formatAgo, formatIndexedAt } from './time'

// Built from local components, so what is written is the same in any time zone.
const local = (day: number, h: number, m: number, s: number) =>
  new Date(2026, 9, day, h, m, s)

describe('formatIndexedAt', () => {
  it('writes the clock time on the same local day', () => {
    expect(
      formatIndexedAt(local(30, 14, 2, 11).toISOString(), local(30, 18, 0, 0)),
    ).toBe('14:02:11')
  })

  it('adds the date on another day', () => {
    expect(
      formatIndexedAt(local(29, 14, 2, 11).toISOString(), local(30, 9, 0, 0)),
    ).toBe('Oct 29, 14:02:11')
  })
})

describe('formatAgo', () => {
  const now = new Date('2026-11-03T12:00:00Z')
  const before = (seconds: number) =>
    new Date(now.getTime() - seconds * 1_000).toISOString()

  it('says a moment under a minute', () => {
    expect(formatAgo(before(0), now)).toBe('moments')
    expect(formatAgo(before(59), now)).toBe('moments')
  })

  it('counts minutes, hours and days, rounding down', () => {
    expect(formatAgo(before(60), now)).toBe('1 minute')
    expect(formatAgo(before(3 * 60 + 59), now)).toBe('3 minutes')
    expect(formatAgo(before(60 * 60), now)).toBe('1 hour')
    expect(formatAgo(before(5 * 3600 + 1_800), now)).toBe('5 hours')
    expect(formatAgo(before(24 * 3600), now)).toBe('1 day')
    expect(formatAgo(before(10 * 24 * 3600), now)).toBe('10 days')
  })

  it('never says a time in the future', () => {
    expect(formatAgo(before(-30), now)).toBe('moments')
  })
})
