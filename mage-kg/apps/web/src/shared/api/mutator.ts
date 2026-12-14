import { type ApiPath, apiFetch } from './engine'
import type { Problem } from './generated/model'

/** The answers an operation declares besides its 2xx; Orval passes them as the third argument. */
export interface DeclaredErrors {
  errorResponses: { status: number; contentType: string }[]
}

const PROBLEM_JSON = 'application/problem+json'

/** A non-2xx answer that is not a problem document, such as a health report with status 503. */
export class HttpError<
  E extends { data: unknown; status: number } = {
    data: unknown
    status: number
  },
> extends Error {
  readonly status: E['status']
  readonly data: E['data']
  readonly headers: Headers

  constructor(status: E['status'], data: E['data'], headers: Headers) {
    super(`The engine answered ${status}`)
    this.name = 'HttpError'
    this.status = status
    this.data = data
    this.headers = headers
  }
}

/** An `application/problem+json` answer. */
export class ProblemError extends Error {
  readonly status: number
  readonly problem: Problem
  readonly headers: Headers

  constructor(status: number, problem: Problem, headers: Headers) {
    super(problem.title)
    this.name = 'ProblemError'
    this.status = status
    this.problem = problem
    this.headers = headers
  }
}

/** Whether an error is the engine's problem answer with this slug, such as `tree-not-indexed`
 * (a problem's `type` is `urn:magetk:problem:<slug>`). */
export function isProblem(error: unknown, slug: string): boolean {
  return (
    error instanceof ProblemError && error.problem.type.endsWith(`:${slug}`)
  )
}

/** What a generated hook's `error` is: Orval wraps each operation's declared answers in this. */
export type ErrorType<E> = [E] extends [never]
  ? Error
  : E extends { data: Problem; status: number }
    ? ProblemError
    : E extends { data: unknown; status: number }
      ? HttpError<E>
      : Error

async function readBody(response: Response): Promise<unknown> {
  const text = await response.text()
  if (text === '') return undefined
  try {
    return JSON.parse(text)
  } catch {
    return text
  }
}

/**
 * Every generated call goes through here, so `apiFetch` keeps deciding where the engine is and how
 * to authenticate. A 2xx comes back as Orval's `{ data, status, headers }`; every other answer
 * throws: a `ProblemError` for problem+json, an `HttpError` for anything else.
 */
export const mutator = async <T>(
  url: string,
  init?: RequestInit,
  _declared?: DeclaredErrors,
): Promise<T> => {
  const response = await apiFetch(url as ApiPath, init)
  const data = await readBody(response)
  if (response.ok) {
    return { data, status: response.status, headers: response.headers } as T
  }
  const contentType = response.headers.get('content-type') ?? ''
  if (contentType.startsWith(PROBLEM_JSON)) {
    throw new ProblemError(response.status, data as Problem, response.headers)
  }
  throw new HttpError(response.status, data, response.headers)
}
