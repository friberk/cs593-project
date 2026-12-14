import { ProblemError } from './mutator'

/**
 * A query's `retry`: ask again (twice) when the engine could not be reached, but never when it
 * answered with a problem. "No such repository" is its answer, and asking again cannot change it
 * while the person waits for the page to say so.
 */
export function retryUnlessAnswered(
  failureCount: number,
  error: unknown,
): boolean {
  return !(error instanceof ProblemError) && failureCount < 2
}
