import { renderHook } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { codeMap, modNode, pkgNode, srcLayout } from './projection/fixtures'
import { useLayerCounts } from './useLayerCounts'

describe('useLayerCounts', () => {
  it('counts what the repository’s map holds', () => {
    const { result } = renderHook(() => useLayerCounts(srcLayout))

    expect(result.current).toMatchObject({ code: 8, codeHeld: true })
  })

  it('holds nothing while there is no map', () => {
    const { result } = renderHook(() => useLayerCounts(undefined))

    expect(result.current).toEqual({
      code: 0,
      codeHeld: false,
      structural: 0,
      behavioral: 0,
      quantitative: 0,
    })
  })

  it('is the same object for the same map, so what reads it does not redraw', () => {
    const { result, rerender } = renderHook(() => useLayerCounts(srcLayout))
    const first = result.current

    rerender()

    expect(result.current).toBe(first)
  })

  it('counts again for a new map', () => {
    const next = codeMap([
      pkgNode('py:pkg:p'),
      modNode('py:mod:p.a', 'py:pkg:p'),
    ])
    const { result, rerender } = renderHook(
      ({ input }) => useLayerCounts(input),
      { initialProps: { input: srcLayout } },
    )

    rerender({ input: next })

    expect(result.current.code).toBe(1)
  })
})
