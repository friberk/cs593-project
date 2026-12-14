import { describe, expect, it } from 'vitest'
import {
  contentsLabel,
  countsText,
  definitionCounts,
  linesText,
  qualifiedOf,
  spanText,
  spanWords,
} from './nodeText'

describe('linesText', () => {
  it('writes one line', () => {
    expect(linesText([3])).toBe('line 3')
  })

  it('lists up to five lines', () => {
    expect(linesText([3, 17, 42])).toBe('lines 3, 17, 42')
    expect(linesText([1, 2, 3, 4, 5])).toBe('lines 1, 2, 3, 4, 5')
  })

  it('shortens a longer list and counts what it leaves out', () => {
    expect(linesText([3, 17, 42, 56, 61, 70, 71, 80, 90])).toBe(
      'lines 3, 17, 42, 56, 61 and 4 more',
    )
  })

  it('writes the full list when asked', () => {
    expect(linesText([1, 2, 3, 4, 5, 6], { full: true })).toBe(
      'lines 1, 2, 3, 4, 5, 6',
    )
  })
})

describe('spanText and spanWords', () => {
  it('writes a span with an en dash, and a one-line span as one number', () => {
    expect(spanText({ start_line: 12, end_line: 48 })).toBe('12–48')
    expect(spanText({ start_line: 52, end_line: 52 })).toBe('52')
  })

  it('says it in words for a screen reader', () => {
    expect(spanWords({ start_line: 12, end_line: 48 })).toBe('lines 12 to 48')
    expect(spanWords({ start_line: 52, end_line: 52 })).toBe('line 52')
  })

  it('writes nothing for a node without a span', () => {
    expect(spanText(null)).toBeNull()
    expect(spanWords(null)).toBeNull()
  })
})

// a count and its noun are joined by a non-breaking space, so a line never splits them
const plain = (text: string) => text.replaceAll('\u00a0', ' ')

describe('countsText', () => {
  it('leaves zeros out and writes singulars', () => {
    expect(
      plain(countsText({ modules: 12, classes: 48, functions: 210 })),
    ).toBe('12 modules · 48 classes · 210 functions')
    expect(plain(countsText({ modules: 1, classes: 1, functions: 1 }))).toBe(
      '1 module · 1 class · 1 function',
    )
    expect(plain(countsText({ modules: 0, classes: 2, functions: 9 }))).toBe(
      '2 classes · 9 functions',
    )
  })

  it('says so when there is nothing in it', () => {
    expect(countsText({ modules: 0, classes: 0, functions: 0 })).toBe(
      'No classes or functions',
    )
  })
})

describe('definitionCounts', () => {
  it('counts classes and functions, methods being functions', () => {
    expect(
      definitionCounts([
        { kind: 'class' },
        { kind: 'function' },
        { kind: 'function' },
        { kind: 'class' },
        { kind: 'function' },
      ]),
    ).toEqual({ classes: 2, functions: 3 })
  })

  it('is nothing for no definitions', () => {
    expect(definitionCounts([])).toEqual({ classes: 0, functions: 0 })
  })
})

describe('contentsLabel', () => {
  // the row shows `catalog 3` (the name, then the count of its modules), so the name a screen reader
  // is given must hold those words in that order (WCAG 2.5.3, label in name)
  it('says the name and the count of modules first, then the kind', () => {
    expect(
      contentsLabel({
        name: 'catalog',
        kind: 'namespace package',
        modules: 3,
        test: false,
      }),
    ).toBe('catalog, 3 modules, namespace package')
  })

  it('writes one module as a singular', () => {
    expect(
      contentsLabel({
        name: 'models',
        kind: 'package',
        modules: 1,
        test: false,
      }),
    ).toBe('models, 1 module, package')
  })

  it('ends with test code', () => {
    expect(
      contentsLabel({ name: 'unit', kind: 'folder', modules: 2, test: true }),
    ).toBe('unit, 2 modules, folder, test code')
  })

  it('has no count for what does not show one', () => {
    expect(
      contentsLabel({
        name: 'cart',
        kind: 'module',
        modules: null,
        test: false,
      }),
    ).toBe('cart, module')
    expect(
      contentsLabel({
        name: 'test_cart',
        kind: 'module',
        modules: null,
        test: true,
      }),
    ).toBe('test_cart, module, test code')
  })

  it('contains the words the row shows, so its name holds its visible text', () => {
    const label = contentsLabel({
      name: 'catalog',
      kind: 'namespace package',
      modules: 3,
      test: false,
    })

    expect(label.replaceAll(',', '')).toContain('catalog 3')
  })
})

describe('qualifiedOf', () => {
  it('is the dotted name after the scheme and the tag', () => {
    expect(qualifiedOf('py:mod:shop.cart')).toBe('shop.cart')
    expect(qualifiedOf('py:ext:json')).toBe('json')
    expect(qualifiedOf('dir:src/a')).toBe('src/a')
    expect(qualifiedOf('py:fn:shop.cart:Cart.add')).toBe('shop.cart:Cart.add')
  })
})
