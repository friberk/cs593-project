import { beforeEach, describe, expect, it } from 'vitest'
import { useRepositoryActionFailures } from './repositoryActions'

const state = () => useRepositoryActionFailures.getState()

function fail(
  repositoryId: string,
  action: 'rescan' | 'stop',
  detail = 'It did not answer.',
) {
  state().report({
    repositoryId,
    action,
    title: `${action} ${repositoryId}`,
    detail,
  })
}

beforeEach(() => useRepositoryActionFailures.setState({ failures: [] }))

describe('repository action failures', () => {
  it('keeps one failure of an action per repository, the latest', () => {
    fail('a', 'rescan', 'first')
    fail('a', 'rescan', 'second')

    expect(state().failures.map((failure) => failure.detail)).toEqual([
      'second',
    ])
  })

  it('keeps the failures of other repositories and of the other action', () => {
    fail('a', 'rescan')
    fail('a', 'stop')
    fail('b', 'rescan')

    expect(
      state().failures.map((failure) => [failure.repositoryId, failure.action]),
    ).toEqual([
      ['a', 'rescan'],
      ['a', 'stop'],
      ['b', 'rescan'],
    ])
  })

  it('dismisses one failure by its id', () => {
    fail('a', 'rescan')
    fail('b', 'rescan')
    const [first] = state().failures

    state().dismiss(first?.id ?? -1)

    expect(state().failures.map((failure) => failure.repositoryId)).toEqual([
      'b',
    ])
  })

  it('drops the failures of repositories that are gone', () => {
    fail('a', 'rescan')
    fail('b', 'stop')
    fail('c', 'rescan')

    state().keepOnly(new Set(['b']))

    expect(state().failures.map((failure) => failure.repositoryId)).toEqual([
      'b',
    ])
  })
})
