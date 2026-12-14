import { act, renderHook } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { setMediaFeatures } from '@/test/matchMedia'
import { useMediaQuery } from './useMediaQuery'

describe('useMediaQuery', () => {
  it('reports the current match on first render', () => {
    setMediaFeatures({ width: 900 })
    const { result } = renderHook(() => useMediaQuery('(min-width: 1024px)'))
    expect(result.current).toBe(false)
  })

  it('tracks the query across a width change', () => {
    const { result } = renderHook(() => useMediaQuery('(min-width: 1024px)'))
    expect(result.current).toBe(true)

    act(() => setMediaFeatures({ width: 1000 }))
    expect(result.current).toBe(false)

    act(() => setMediaFeatures({ width: 1300 }))
    expect(result.current).toBe(true)
  })

  it('follows a new query when the argument changes', () => {
    const { result, rerender } = renderHook(
      ({ query }) => useMediaQuery(query),
      { initialProps: { query: '(min-width: 1024px)' } },
    )
    expect(result.current).toBe(true)
    rerender({ query: '(min-width: 1600px)' })
    expect(result.current).toBe(false)
  })
})
