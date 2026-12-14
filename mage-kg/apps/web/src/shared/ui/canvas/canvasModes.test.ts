import { describe, expect, it } from 'vitest'
import {
  MODE_SHORTCUTS,
  modeOfKey,
  ZOOM_SHORTCUTS,
  zoomActionOf,
} from './canvasModes'

/** A key event as a layout types it: the character, the key's place and Shift. */
const typed = (key: string, code: string, shiftKey: boolean) => ({
  key,
  code,
  shiftKey,
})

describe('canvasModes', () => {
  it('chooses Select with V and Pan with H, in either case', () => {
    expect(modeOfKey('v')).toBe('select')
    expect(modeOfKey('V')).toBe('select')
    expect(modeOfKey('h')).toBe('pan')
    expect(modeOfKey('H')).toBe('pan')
  })

  it('chooses nothing with any other key', () => {
    expect(modeOfKey('f')).toBeUndefined()
    expect(modeOfKey('Enter')).toBeUndefined()
  })

  it('is the one source of the shortcuts the pill and the palette show', () => {
    expect(MODE_SHORTCUTS).toEqual({
      select: { key: 'v' },
      pan: { key: 'h' },
    })
  })

  describe('the zoom keys', () => {
    it('are Shift 1 for Zoom to fit and Shift 0 for Zoom to 100%', () => {
      expect(ZOOM_SHORTCUTS).toEqual({
        fit: { key: '1', shift: true },
        actual: { key: '0', shift: true },
      })
    })

    it('are found by their place on the keyboard, not by the character a layout types', () => {
      expect(zoomActionOf(typed('!', 'Digit1', true))).toBe('fit')
      expect(zoomActionOf(typed(')', 'Digit0', true))).toBe('actual')
      expect(zoomActionOf(typed('1', 'Digit1', true))).toBe('fit')
    })

    // Swiss German and Swiss French type `+` on Shift 1 and `=` on Shift 0; German, Nordic and
    // Turkish Q type `=` on Shift 0: a character that zooms in or out is that zoom, so it wins
    it('leave the characters + = and - to zooming in and out, whatever key types them', () => {
      expect(zoomActionOf(typed('+', 'Digit1', true))).toBeUndefined()
      expect(zoomActionOf(typed('=', 'Digit0', true))).toBeUndefined()
      expect(zoomActionOf(typed('-', 'Digit1', true))).toBeUndefined()
    })

    it('need Shift', () => {
      expect(zoomActionOf(typed('1', 'Digit1', false))).toBeUndefined()
      expect(zoomActionOf(typed('0', 'Digit0', false))).toBeUndefined()
    })

    it('are no other key', () => {
      expect(zoomActionOf(typed('@', 'Digit2', true))).toBeUndefined()
      expect(zoomActionOf(typed('1', 'Numpad1', true))).toBeUndefined()
    })
  })
})
