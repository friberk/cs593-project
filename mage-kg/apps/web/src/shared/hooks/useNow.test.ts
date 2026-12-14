import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useNow } from './useNow'

describe('useNow', () => {
  afterEach(() => vi.useRealTimers())

  it('is the time now, and moves on with each interval', () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'Date'] })
    vi.setSystemTime(new Date('2026-11-03T12:00:00Z'))
    const { result } = renderHook(() => useNow(60_000))
    expect(result.current.toISOString()).toBe('2026-11-03T12:00:00.000Z')

    act(() => vi.advanceTimersByTime(60_000))

    expect(result.current.toISOString()).toBe('2026-11-03T12:01:00.000Z')
  })

  it('stops when it is no longer on screen', () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'Date'] })
    const { unmount } = renderHook(() => useNow(60_000))

    unmount()

    expect(vi.getTimerCount()).toBe(0)
  })
})
