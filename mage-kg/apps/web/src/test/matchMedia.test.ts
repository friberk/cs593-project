import { describe, expect, it, vi } from 'vitest'
import { setMediaFeatures } from './matchMedia'

describe('setMediaFeatures', () => {
  it('reports prefers-reduced-motion against the set preference', () => {
    expect(window.matchMedia('(prefers-reduced-motion: reduce)').matches).toBe(
      false,
    )
    setMediaFeatures({ prefersReducedMotion: true })
    expect(window.matchMedia('(prefers-reduced-motion: reduce)').matches).toBe(
      true,
    )
  })

  it('reports min-width queries against the set width', () => {
    setMediaFeatures({ width: 1100 })
    expect(window.matchMedia('(min-width: 1024px)').matches).toBe(true)
    expect(window.matchMedia('(min-width: 1280px)').matches).toBe(false)
  })

  it('reports max-width queries against the set width', () => {
    setMediaFeatures({ width: 700 })
    expect(window.matchMedia('(max-width: 767px)').matches).toBe(true)
    expect(window.matchMedia('(max-width: 600px)').matches).toBe(false)
  })

  it('fires change on a width query only when its result flips', () => {
    const mql = window.matchMedia('(min-width: 1024px)')
    const onChange = vi.fn()
    mql.addEventListener('change', onChange)
    setMediaFeatures({ width: 1300 })
    expect(onChange).not.toHaveBeenCalled()
    setMediaFeatures({ width: 900 })
    expect(onChange).toHaveBeenCalledTimes(1)
    expect(onChange).toHaveBeenCalledWith(
      expect.objectContaining({ matches: false }),
    )
  })

  it('stops notifying a removed listener', () => {
    const mql = window.matchMedia('(prefers-color-scheme: dark)')
    const onChange = vi.fn()
    mql.addEventListener('change', onChange)
    mql.removeEventListener('change', onChange)
    setMediaFeatures({ prefersDark: true })
    expect(onChange).not.toHaveBeenCalled()
  })

  it('keeps window.innerWidth in step with the set width', () => {
    setMediaFeatures({ width: 700 })
    expect(window.innerWidth).toBe(700)
  })

  it('starts each test from a 1440px light-scheme window', () => {
    expect(window.innerWidth).toBe(1440)
    expect(window.matchMedia('(min-width: 1440px)').matches).toBe(true)
    expect(window.matchMedia('(prefers-color-scheme: dark)').matches).toBe(
      false,
    )
  })

  it('fires change when prefers-color-scheme flips', () => {
    const mql = window.matchMedia('(prefers-color-scheme: dark)')
    const onChange = vi.fn()
    mql.addEventListener('change', onChange)
    setMediaFeatures({ prefersDark: true })
    expect(onChange).toHaveBeenCalledWith(
      expect.objectContaining({ matches: true }),
    )
  })
})
