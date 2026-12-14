import { HttpResponse, http } from 'msw'
import { describe, expect, expectTypeOf, it } from 'vitest'
import { server } from '@/test/msw/server'
import { installTauri } from '@/test/tauri'
import type { Problem } from './generated/model'
import {
  type ErrorType,
  HttpError,
  isProblem,
  mutator,
  ProblemError,
} from './mutator'

interface Envelope<T> {
  data: T
  status: number
  headers: Headers
}

// Orval passes the operation's declared error statuses as the third argument.
const declared = { errorResponses: [] }

describe('mutator', () => {
  it('calls the engine through apiFetch and wraps the answer', async () => {
    let credentials: RequestCredentials | undefined
    server.use(
      http.get('*/api/ping', ({ request }) => {
        credentials = request.credentials
        return HttpResponse.json({ pong: true })
      }),
    )

    const response = await mutator<Envelope<{ pong: boolean }>>(
      '/api/ping',
      { method: 'GET' },
      declared,
    )

    expect(response.status).toBe(200)
    expect(response.data).toEqual({ pong: true })
    expect(response.headers.get('content-type')).toContain('application/json')
    expect(credentials).toBe('same-origin')
  })

  it('sends the bearer token inside Tauri', async () => {
    installTauri({
      connection: {
        state: 'running',
        url: 'http://127.0.0.1:4321',
        token: 'secret-token',
        reason: null,
      },
    })
    const seen: { url: string; authorization: string | null }[] = []
    server.use(
      http.get('http://127.0.0.1:4321/api/ping', ({ request }) => {
        seen.push({
          url: request.url,
          authorization: request.headers.get('authorization'),
        })
        return HttpResponse.json({})
      }),
    )

    await mutator('/api/ping', { method: 'GET' }, declared)

    expect(seen).toEqual([
      {
        url: 'http://127.0.0.1:4321/api/ping',
        authorization: 'Bearer secret-token',
      },
    ])
  })

  it('returns undefined data for an answer without a body', async () => {
    server.use(
      http.delete(
        '*/api/things/1',
        () => new HttpResponse(null, { status: 204 }),
      ),
    )

    const response = await mutator<Envelope<undefined>>(
      '/api/things/1',
      { method: 'DELETE' },
      declared,
    )

    expect(response.status).toBe(204)
    expect(response.data).toBeUndefined()
  })

  it('throws a ProblemError for problem+json answers', async () => {
    const problem: Problem = {
      type: 'urn:magetk:problem:repository-already-added',
      title: 'Already added',
      status: 409,
      detail: 'Already added: /work/mage',
      repository_id: 'repo_01',
    }
    server.use(
      http.post('*/api/things', () =>
        HttpResponse.json(problem, {
          status: 409,
          headers: { 'Content-Type': 'application/problem+json' },
        }),
      ),
    )

    const error = await mutator('/api/things', { method: 'POST' }, declared)
      .then(() => null)
      .catch((thrown: unknown) => thrown)

    expect(error).toBeInstanceOf(ProblemError)
    expect(error).toMatchObject({
      status: 409,
      problem,
      message: 'Already added',
    })
  })

  it('takes the ProblemError status from the response, not from the body', async () => {
    const problem: Problem = {
      type: 'urn:magetk:problem:validation-error',
      title: 'Invalid request',
      status: 400,
      detail: 'The body is not valid',
    }
    server.use(
      http.post('*/api/things', () =>
        HttpResponse.json(problem, {
          status: 422,
          headers: { 'Content-Type': 'application/problem+json' },
        }),
      ),
    )

    const error = await mutator('/api/things', { method: 'POST' }, declared)
      .then(() => null)
      .catch((thrown: unknown) => thrown)

    expect(error).toMatchObject({ status: 422, problem })
  })

  it('throws an HttpError carrying the body for any other error answer', async () => {
    const report = { status: 'degraded', components: [] }
    server.use(
      http.get('*/api/things', () =>
        HttpResponse.json(report, { status: 503 }),
      ),
    )

    const error = await mutator('/api/things', { method: 'GET' }, declared)
      .then(() => null)
      .catch((thrown: unknown) => thrown)

    expect(error).toBeInstanceOf(HttpError)
    expect(error).toMatchObject({ status: 503, data: report })
    expect(error).not.toBeInstanceOf(ProblemError)
  })

  it('keeps an error body that is not JSON as text', async () => {
    server.use(
      http.get(
        '*/api/things',
        () =>
          new HttpResponse('<h1>Bad gateway</h1>', {
            status: 502,
            headers: { 'Content-Type': 'text/html' },
          }),
      ),
    )

    const error = await mutator('/api/things', { method: 'GET' }, declared)
      .then(() => null)
      .catch((thrown: unknown) => thrown)

    expect(error).toBeInstanceOf(HttpError)
    expect(error).toMatchObject({ status: 502, data: '<h1>Bad gateway</h1>' })
  })

  it('types a declared problem answer as ProblemError, and other answers as HttpError', () => {
    type Conflict = { data: Problem; status: 409 }
    type Degraded = { data: { status: string }; status: 503 }

    expectTypeOf<ErrorType<Conflict>>().toEqualTypeOf<ProblemError>()
    expectTypeOf<ErrorType<Degraded>>().toEqualTypeOf<HttpError<Degraded>>()
    expectTypeOf<ErrorType<never>>().toEqualTypeOf<Error>()
  })
})

describe('isProblem', () => {
  const problem = (slug: string) =>
    new ProblemError(
      404,
      {
        type: `urn:magetk:problem:${slug}`,
        title: 'Not found',
        status: 404,
        detail: 'No such thing.',
      },
      new Headers(),
    )

  it('names a problem by its slug', () => {
    expect(isProblem(problem('tree-not-indexed'), 'tree-not-indexed')).toBe(
      true,
    )
  })

  it('tells one problem from another', () => {
    expect(isProblem(problem('node-not-found'), 'tree-not-indexed')).toBe(false)
  })

  it('matches the whole slug, never the end of a longer one', () => {
    expect(isProblem(problem('tree-not-indexed'), 'not-indexed')).toBe(false)
  })

  it('is false for anything that is not a problem answer', () => {
    expect(isProblem(new Error('offline'), 'tree-not-indexed')).toBe(false)
    expect(isProblem(undefined, 'tree-not-indexed')).toBe(false)
  })
})
