import { describe, expect, it } from 'vitest'
import { REPOSITORY_SCOPED, searchForRepository } from './searchForRepository'

describe('searchForRepository', () => {
  it('keeps every param within one repository', () => {
    const prev = { other: 'x', node: 'a' }
    expect(searchForRepository(prev, true, ['node'])).toEqual(prev)
  })

  it('drops the scoped params across repositories', () => {
    const prev = { other: 'x', node: 'a' }
    expect(searchForRepository(prev, false, ['node'])).toEqual({
      other: 'x',
    })
  })

  it('keeps params that are not scoped across repositories', () => {
    const prev = { other: 'x' }
    expect(searchForRepository(prev, false, ['node'])).toEqual(prev)
  })

  // TanStack hands `prev` as undefined when the page has no route match to take a search from.
  it('gives an empty search across repositories when there is no previous search', () => {
    expect(searchForRepository(undefined, false, ['node'])).toEqual({})
  })

  it('gives an empty search within a repository when there is no previous search', () => {
    expect(searchForRepository(undefined, true, ['node'])).toEqual({})
  })

  it('defaults to REPOSITORY_SCOPED', () => {
    const scoped = Object.fromEntries(
      REPOSITORY_SCOPED.map((key) => [key, 'x']),
    )
    expect(searchForRepository({ ...scoped, other: 'x' }, false)).toEqual({
      other: 'x',
    })
  })
})
