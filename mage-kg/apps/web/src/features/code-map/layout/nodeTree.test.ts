import { describe, expect, it } from 'vitest'
import { group, leaf } from './layout.fixtures'
import { compareIds, indexNodes } from './nodeTree'

describe('compareIds', () => {
  it('orders by code units, so an uppercase letter comes before a lowercase one', () => {
    expect(['a', 'B', 'c', 'A'].sort(compareIds)).toEqual(['A', 'B', 'a', 'c'])
  })
})

describe('indexNodes', () => {
  it('lists the deepest groups first, then the top level', () => {
    const tree = indexNodes([
      group('outer'),
      group('inner', 'outer'),
      group('other'),
      leaf('m', 'inner'),
      leaf('n', 'other'),
      leaf('top'),
    ])
    expect(tree.framesBottomUp()).toEqual(['inner', 'other', 'outer', null])
  })

  it('treats a group that holds nothing as a leaf', () => {
    const tree = indexNodes([group('empty'), leaf('a')])
    expect(tree.isContainer('empty')).toBe(false)
    expect(tree.framesBottomUp()).toEqual([null])
  })

  it('refuses two nodes with one id', () => {
    expect(() => indexNodes([leaf('a'), leaf('a')])).toThrow(
      'two nodes are called a',
    )
  })

  it('refuses a node whose parent is not in the layout', () => {
    expect(() => indexNodes([leaf('a', 'gone')])).toThrow(
      'a names a parent that is not in the layout: gone',
    )
  })

  it('refuses a node whose parent is not a group', () => {
    expect(() => indexNodes([leaf('p'), leaf('a', 'p')])).toThrow(
      'a names a parent that is not a group: p',
    )
  })

  it('refuses groups that hold each other', () => {
    expect(() => indexNodes([group('a', 'b'), group('b', 'a')])).toThrow(
      'groups hold each other: a',
    )
  })
})
