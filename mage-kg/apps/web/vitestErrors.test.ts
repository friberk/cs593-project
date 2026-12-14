import { describe, expect, it } from 'vitest'
import { isAbortAfterAnswer } from './vitestErrors.ts'

// What msw 3's fetch interceptor throws when a request is aborted just after the mock answered it.
function interceptorError(message: string) {
  return Object.assign(new Error(message), { name: 'InterceptorError' })
}

describe('isAbortAfterAnswer', () => {
  it('recognises an abort that reached a request msw had already answered', () => {
    expect(
      isAbortAfterAnswer(
        interceptorError(
          'Failed to error the "GET http://localhost:3000/api/repositories" request with "AbortError: This operation was aborted": the request has already been handled (2)',
        ),
      ),
    ).toBe(true)
  })

  it('recognises it after it crossed from the test worker as a plain object', () => {
    expect(
      isAbortAfterAnswer({
        name: 'InterceptorError',
        message:
          'Failed to error the "GET http://localhost:3000/api/repositories" request with "AbortError: This operation was aborted": the request has already been handled (2)',
        stack: 'InterceptorError: ...',
      }),
    ).toBe(true)
  })

  it('does not hide an interceptor error about anything else', () => {
    expect(
      isAbortAfterAnswer(
        interceptorError(
          'Failed to respond to the "GET http://localhost:3000/api/health" request: the request has already been handled (2)',
        ),
      ),
    ).toBe(false)
  })

  it('does not hide an interceptor error whose reason is not an abort', () => {
    // The same sentence, but the request failed for another reason: that is a real failure.
    expect(
      isAbortAfterAnswer(
        interceptorError(
          'Failed to error the "GET http://localhost:3000/api/repositories" request with "TypeError: Failed to fetch": the request has already been handled (2)',
        ),
      ),
    ).toBe(false)
  })

  it('does not take a reason that only mentions an abort for one', () => {
    expect(
      isAbortAfterAnswer(
        interceptorError(
          'Failed to error the "GET http://localhost:3000/api/repositories" request with "TypeError: not an AbortError": the request has already been handled (2)',
        ),
      ),
    ).toBe(false)
  })

  it('does not take an abort in the url for the reason', () => {
    expect(
      isAbortAfterAnswer(
        interceptorError(
          'Failed to error the "GET http://localhost:3000/api/AbortError" request with "Error: boom": the request has already been handled (2)',
        ),
      ),
    ).toBe(false)
  })

  it('does not hide an error of another kind with the same words', () => {
    expect(
      isAbortAfterAnswer(
        new Error(
          'Failed to error the "GET /x" request with "AbortError": the request has already been handled (2)',
        ),
      ),
    ).toBe(false)
  })

  it('does not hide what is not an error', () => {
    expect(isAbortAfterAnswer('AbortError')).toBe(false)
    expect(isAbortAfterAnswer(undefined)).toBe(false)
  })
})
