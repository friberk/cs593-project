import { describe, expect, it } from 'vitest'
import { installTauri } from '@/test/tauri'
import {
  dragRegion,
  isDesktop,
  markDesktop,
  TRAFFIC_LIGHT_KEEP_OUT,
} from './desktop'

describe('desktop platform', () => {
  it('marks the document only inside Tauri', () => {
    const browserRoot = document.createElement('html')
    markDesktop(browserRoot)
    expect(browserRoot).not.toHaveAttribute('data-desktop')

    installTauri({ connection: 'missing' })
    const desktopRoot = document.createElement('html')
    markDesktop(desktopRoot)
    expect(desktopRoot).toHaveAttribute('data-desktop')
  })

  it('knows whether it runs inside Tauri', () => {
    expect(isDesktop()).toBe(false)
    installTauri({ connection: 'missing' })
    expect(isDesktop()).toBe(true)
  })

  it('offers the window drag region only inside Tauri', () => {
    expect(dragRegion()).toEqual({})
    installTauri({ connection: 'missing' })
    expect(dragRegion()).toEqual({ 'data-tauri-drag-region': 'deep' })
  })

  it('keeps clear of the macOS traffic lights, 77 px wide and centred in 48 px', () => {
    expect(TRAFFIC_LIGHT_KEEP_OUT).toEqual({ width: 88, height: 48 })
  })
})
