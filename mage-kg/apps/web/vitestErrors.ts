/**
 * Whether `error` is msw's fetch interceptor failing to abort a request it had already answered.
 *
 * A component test that unmounts the app while a request is in flight aborts that request. When
 * the abort lands in the instant after msw's handler produced its response, the interceptor
 * tries to error a request that is no longer pending and throws, from a place no test can catch.
 * The request was answered and nothing is lost, so Vitest is told not to count it. Anything else
 * the interceptor throws, and every other unhandled error, still fails the run.
 *
 * The error reaches Vitest's main process from the test worker as a plain object, not an `Error`,
 * so it is recognised by its shape.
 */
export function isAbortAfterAnswer(error: unknown): boolean {
  if (typeof error !== 'object' || error === null) return false
  const { name, message } = error as { name?: unknown; message?: unknown }
  return (
    name === 'InterceptorError' &&
    typeof message === 'string' &&
    // The reason is an AbortError itself (`AbortError: This operation was aborted`), not a
    // reason that mentions one.
    /^Failed to error the ".*" request with "AbortError(: [^"]*)?": the request has already been handled/.test(
      message,
    )
  )
}
