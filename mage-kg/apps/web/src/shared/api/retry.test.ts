import { describe, expect, it } from 'vitest'
import { HttpError, ProblemError } from './mutator'
import { retryUnlessAnswered } from './retry'

const problem = new ProblemError(
  404,
  {
    type: 'urn:magetk:problem:repository-not-found',
    title: 'Repository not found',
    status: 404,
    detail: 'No such repository.',
  },
  new Headers(),
)

describe('retryUnlessAnswered', () => {
  it('never retries a problem the engine answered with', () => {
    expect(retryUnlessAnswered(0, problem)).toBe(false)
  })

  it('retries a failure to reach the engine, twice', () => {
    const network = new TypeError('Failed to fetch')
    expect(retryUnlessAnswered(0, network)).toBe(true)
    expect(retryUnlessAnswered(1, network)).toBe(true)
    expect(retryUnlessAnswered(2, network)).toBe(false)
  })

  it('retries an answer that is not a problem document, twice', () => {
    const refused = new HttpError(502, undefined, new Headers())
    expect(retryUnlessAnswered(1, refused)).toBe(true)
    expect(retryUnlessAnswered(2, refused)).toBe(false)
  })
})
