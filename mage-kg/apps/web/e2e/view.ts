import { type APIRequestContext, expect } from '@playwright/test'
import { AUTHORIZATION } from './engine.ts'

// The code map saves its view in the engine on every visit (ADR 0025): the open
// packages, the filters, where the nodes and the view were left, and the dragged nodes' pins. A spec
// that draws a repository's map starts from the empty view, `{"version": 1}`, so that what an
// earlier test left (in this file, or a retry) is not what this one sees.

/** The empty view: nothing open by choice, the first view still to come. */
const EMPTY_VIEW = { version: 1 }

/** Saves the empty view for the repository, and waits until the engine reads it back. */
export async function resetView(
  request: APIRequestContext,
  repositoryId: string,
): Promise<void> {
  const url = `/api/repositories/${repositoryId}/code-map-view`
  const saved = await request.put(url, {
    headers: AUTHORIZATION,
    data: EMPTY_VIEW,
  })
  expect(saved.status(), `PUT ${url}: ${await saved.text()}`).toBe(204)
  await expect
    .poll(
      async () => {
        const read = await request.get(url, { headers: AUTHORIZATION })
        return read.status() === 200 ? await read.json() : read.status()
      },
      { message: `${repositoryId} reads back the empty view` },
    )
    .toEqual(EMPTY_VIEW)
}
