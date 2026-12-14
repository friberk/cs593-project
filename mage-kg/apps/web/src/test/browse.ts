import { HttpResponse, http } from 'msw'
import type {
  DirectoryEntryOut,
  DirectoryListingOut,
  Problem,
} from '@/shared/api/generated/model'
import { server } from './msw/server'

export const HOME = '/Users/ana'

export function folder(
  parent: string,
  name: string,
  isGitRepository = false,
): DirectoryEntryOut {
  return {
    name,
    path: `${parent}/${name}`,
    is_git_repository: isGitRepository,
  }
}

export function listing(
  path: string,
  entries: DirectoryEntryOut[],
  overrides: Partial<DirectoryListingOut> = {},
): DirectoryListingOut {
  const places = overrides.places ?? [{ name: 'Home', path: HOME }]
  return {
    path,
    parent: path === '/' ? null : path.slice(0, path.lastIndexOf('/')) || '/',
    is_git_repository: false,
    places,
    entries,
    ...overrides,
  }
}

/**
 * `/api/browse` as a table: each key is the `path` query parameter (`''` for none, which the
 * engine answers with its start folder), each value the listing or the problem it answers with.
 * Handlers are persistent. Every request is recorded in `requested`.
 */
export function serveBrowse(
  answers: Record<string, DirectoryListingOut | Problem>,
): { requested: string[] } {
  const requested: string[] = []
  server.use(
    http.get('*/api/browse', ({ request }) => {
      const path = new URL(request.url).searchParams.get('path') ?? ''
      requested.push(path)
      const answer = answers[path]
      if (answer === undefined) {
        throw new Error(`serveBrowse has no answer for "${path}"`)
      }
      if ('entries' in answer) return HttpResponse.json(answer)
      return HttpResponse.json(answer, {
        status: answer.status,
        headers: { 'Content-Type': 'application/problem+json' },
      })
    }),
  )
  return { requested }
}
