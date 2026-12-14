import { type APIRequestContext, test as base, expect } from '@playwright/test'
import { AUTHORIZATION, readCorpus } from './engine.ts'
import { resetView } from './view.ts'

// Specs that need a repository (the workspace, its shortcuts, its accessibility) add a real
// fixture one through the API instead of clicking through the dialog, which the journeys cover.
// The copy is `small-seed-<project>`: one per browser project, apart from the journeys' own copies
// (`small-<project>`, `small-held-<project>`, ...), so projects that share the engine never touch
// each other's repositories and a journey may edit or remove its own.

export type RepositoryJson = {
  id: string
  tree: { id: string; root_hash: string } | null
  last_run: { status: string } | null
}

// The copy for specs that need a repository whose name cannot fit a phone's width.
export const LONG_NAME_VARIANT =
  'seed-a-repository-with-a-very-long-name-that-cannot-fit'

/** The folder, and so the name, of a project's seed repository: `small-<variant>-<project>`. */
export function seedName(project: string, variant = 'seed'): string {
  return `small-${variant}-${project}`
}

/** The folder, and so the name, of a project's seed repository without Python: `py-none-seed-<project>`. */
export function noPythonName(project: string): string {
  return `py-none-seed-${project}`
}

/** The folder of a project's read-only `py-ddd` copy: `py-ddd-<project>`. */
export function pyDddName(project: string): string {
  return `py-ddd-${project}`
}

/** The folder of a project's read-only `py-cycle` copy: `py-cycle-<project>`. */
export function pyCycleName(project: string): string {
  return `py-cycle-${project}`
}

/** The folder of a project's read-only `py-src` copy: `py-src-<project>`. */
export function pySrcName(project: string): string {
  return `py-src-${project}`
}

/** The folder of the `py-src` copy a project's edit journey edits: `py-src-edit-<project>`. */
export function pyEditName(project: string): string {
  return `py-src-edit-${project}`
}

/** The folder of the `py-ddd` copy the accessibility scans draw: `py-ddd-a11y-<project>`. */
export function pyDddA11yName(project: string): string {
  return `py-ddd-a11y-${project}`
}

/** The folder of the `py-cycle` copy the accessibility scans draw: `py-cycle-a11y-<project>`. */
export function pyCycleA11yName(project: string): string {
  return `py-cycle-a11y-${project}`
}

/** The folder of the `py-ddd` copy whose nodes the drag journey moves: `py-ddd-drag-<project>`. */
export function pyDddDragName(project: string): string {
  return `py-ddd-drag-${project}`
}

/** The folder of the `py-ddd` copy whose groups the shrink-back journey grows: `py-ddd-shrink-<project>`. */
export function pyDddShrinkName(project: string): string {
  return `py-ddd-shrink-${project}`
}

/** The folder of the `py-ddd` copy the models journeys derive and browse: `py-ddd-models-<project>`. */
export function dddModelsFolder(project: string): string {
  return `py-ddd-models-${project}`
}

/** The folder of the `py-ddd` copy the models accessibility scans draw: `py-ddd-models-a11y-<project>`. */
export function dddModelsA11yFolder(project: string): string {
  return `py-ddd-models-a11y-${project}`
}

/**
 * Adds the fixture repository in `folder` (a key of `corpus.json`) through the API and returns its
 * id, without waiting for its first scan. Several spec files may add at once: a 409
 * `repository-already-added` is the answer to the slower ones, and names the repository.
 */
export async function addFixture(
  request: APIRequestContext,
  folder: string,
): Promise<string> {
  return addFolder(request, readCorpus()[folder].path)
}

/** Adds the folder at `path` through the API (a 409 names the repository it already is). */
export async function addFolder(
  request: APIRequestContext,
  path: string,
): Promise<string> {
  const added = await request.post('/api/repositories', {
    headers: AUTHORIZATION,
    data: { path },
  })
  if (added.status() === 409) {
    const problem = await added.json()
    expect(problem.type).toMatch(/repository-already-added$/)
    return problem.repository_id
  }
  expect(added.status(), await added.text()).toBe(201)
  return (await added.json()).repository.id
}

/** Waits until the repository is Ready: its first scan has succeeded, with a tree. */
export async function waitUntilReady(
  request: APIRequestContext,
  id: string,
): Promise<void> {
  await expect
    .poll(
      async () => {
        const response = await request.get(`/api/repositories/${id}`, {
          headers: AUTHORIZATION,
        })
        expect(
          response.status(),
          `GET /api/repositories/${id}: ${await response.text()}`,
        ).toBe(200)
        const repository: RepositoryJson = await response.json()
        return (
          repository.tree !== null &&
          repository.last_run?.status === 'succeeded'
        )
      },
      { message: `${id} reaches Ready`, timeout: 30_000 },
    )
    .toBe(true)
}

/** The repository as the API serves it. */
async function repositoryOf(
  request: APIRequestContext,
  id: string,
): Promise<RepositoryJson & { index: { ready: unknown | null } }> {
  const response = await request.get(`/api/repositories/${id}`, {
    headers: AUTHORIZATION,
  })
  expect(
    response.status(),
    `GET /api/repositories/${id}: ${await response.text()}`,
  ).toBe(200)
  return response.json()
}

const ENDED = ['succeeded', 'failed', 'cancelled', 'interrupted']

/** The status of `GET /model` for the repository's current tree: 200 with a model, 204 without. */
async function modelStatus(
  request: APIRequestContext,
  id: string,
): Promise<number | null> {
  const repository = await repositoryOf(request, id)
  if (repository.tree === null) return null
  const model = await request.get(
    `/api/repositories/${id}/model?tree=${repository.tree.id}`,
    { headers: AUTHORIZATION },
  )
  return model.status()
}

/**
 * Waits until the repository has a model for its current tree (`GET /model` answers 200, not 204)
 * and no run of it is active.
 */
export async function waitForModel(
  request: APIRequestContext,
  id: string,
): Promise<void> {
  await expect
    .poll(
      async () => {
        const repository = await repositoryOf(request, id)
        if (
          repository.tree === null ||
          repository.last_run === null ||
          !ENDED.includes(repository.last_run.status)
        ) {
          return 'no model yet, or a run is active'
        }
        const model = await request.get(
          `/api/repositories/${id}/model?tree=${repository.tree.id}`,
          { headers: AUTHORIZATION },
        )
        return model.status()
      },
      { message: `${id} has a model`, timeout: 30_000 },
    )
    .toBe(200)
}

/**
 * Derives the repository's model through the API: waits until the repository is indexed (a derive
 * before that is a 409), queues the run (a run already active is a 409, asked again), waits until
 * that run has ended, and then until the model for the current tree can be read.
 */
export async function deriveModel(
  request: APIRequestContext,
  id: string,
): Promise<void> {
  await expect
    .poll(async () => (await repositoryOf(request, id)).index.ready !== null, {
      message: `${id} is indexed`,
      timeout: 30_000,
    })
    .toBe(true)
  // a model for the current tree is already there (an earlier test derived this copy): done
  if ((await modelStatus(request, id)) === 200) return
  let runId = ''
  await expect
    .poll(
      async () => {
        const started = await request.post(`/api/repositories/${id}/derive`, {
          headers: AUTHORIZATION,
        })
        if (started.status() === 202) runId = (await started.json()).id
        return started.status()
      },
      { message: `a derive of ${id} is queued`, timeout: 30_000 },
    )
    .toBe(202)
  await expect
    .poll(
      async () => {
        const runs = await request.get(
          `/api/runs?repository_id=${id}&limit=50`,
          { headers: AUTHORIZATION },
        )
        const all: { id: string; status: string }[] = await runs.json()
        return all.find((run) => run.id === runId)?.status
      },
      { message: `the derive run of ${id} ends`, timeout: 30_000 },
    )
    .toBe('succeeded')
  await waitForModel(request, id)
}

/** Adds this project's seed repository (if it is not added yet), waits until it is Ready. */
export async function seedRepository(
  request: APIRequestContext,
  project: string,
  variant = 'seed',
): Promise<string> {
  const id = await addFixture(request, seedName(project, variant))
  await waitUntilReady(request, id)
  return id
}

/**
 * Adds the project's seed repository without any Python (the corpus fixture `py-none`) and waits
 * until it is Ready: a scanned folder whose index is ready and holds no packages or modules.
 */
export async function seedNoPythonRepository(
  request: APIRequestContext,
  project: string,
): Promise<string> {
  const id = await addFixture(request, noPythonName(project))
  await waitUntilReady(request, id)
  return id
}

/** Adds `folder` and waits until it is Ready (its first scan has succeeded). */
async function seedFolder(
  request: APIRequestContext,
  folder: string,
): Promise<string> {
  const id = await addFixture(request, folder)
  await waitUntilReady(request, id)
  return id
}

/**
 * Adds `folder`, waits until it is Ready, and empties its saved code map view: every visit saves the
 * view, so a test that draws the map starts from the first view, whatever an earlier test left.
 */
async function seedMap(
  request: APIRequestContext,
  folder: string,
): Promise<string> {
  const id = await seedFolder(request, folder)
  await resetView(request, id)
  return id
}

/**
 * `test` with a `repositoryId` fixture, the id of the project's Ready seed repository, and the
 * Ready repositories of the Python corpus (each waits for the scan, not for the index: the map
 * says when it is ready). Each map repository starts from the empty saved view (`resetView`), and
 * no two spec files draw the same copy, since every visit saves its view:
 * - `noPythonRepositoryId`: the seed repository without Python (`py-none`);
 * - `dddRepositoryId` and `cycleRepositoryId`: `py-ddd` and `py-cycle`, read-only;
 * - `pythonRepositoryId`: `py-src`, read-only, which has test code;
 * - `editRepositoryId`: `py-src`, the copy the edit journey edits;
 * - `a11yDddRepositoryId` and `a11yCycleRepositoryId`: the accessibility scans' own copies;
 * - `dragRepositoryId`: `py-ddd`, the copy whose nodes the drag journey moves;
 * - `shrinkRepositoryId`: `py-ddd`, the copy whose groups the shrink-back journey grows and shrinks;
 * - `dddModelsRepositoryId`: `py-ddd`, the copy the models journeys derive and browse (no model yet);
 * - `a11yDddModelsRepositoryId`: `py-ddd`, the accessibility scans' own copy, already derived.
 */
export const test = base.extend<{
  repositoryId: string
  noPythonRepositoryId: string
  dddRepositoryId: string
  cycleRepositoryId: string
  pythonRepositoryId: string
  editRepositoryId: string
  a11yDddRepositoryId: string
  a11yCycleRepositoryId: string
  dragRepositoryId: string
  shrinkRepositoryId: string
  dddModelsRepositoryId: string
  a11yDddModelsRepositoryId: string
}>({
  dddRepositoryId: async ({ request }, use, testInfo) => {
    await use(await seedMap(request, pyDddName(testInfo.project.name)))
  },
  cycleRepositoryId: async ({ request }, use, testInfo) => {
    await use(await seedMap(request, pyCycleName(testInfo.project.name)))
  },
  pythonRepositoryId: async ({ request }, use, testInfo) => {
    await use(await seedMap(request, pySrcName(testInfo.project.name)))
  },
  editRepositoryId: async ({ request }, use, testInfo) => {
    await use(await seedMap(request, pyEditName(testInfo.project.name)))
  },
  a11yDddRepositoryId: async ({ request }, use, testInfo) => {
    await use(await seedMap(request, pyDddA11yName(testInfo.project.name)))
  },
  a11yCycleRepositoryId: async ({ request }, use, testInfo) => {
    await use(await seedMap(request, pyCycleA11yName(testInfo.project.name)))
  },
  dragRepositoryId: async ({ request }, use, testInfo) => {
    await use(await seedMap(request, pyDddDragName(testInfo.project.name)))
  },
  shrinkRepositoryId: async ({ request }, use, testInfo) => {
    await use(await seedMap(request, pyDddShrinkName(testInfo.project.name)))
  },
  dddModelsRepositoryId: async ({ request }, use, testInfo) => {
    await use(await seedMap(request, dddModelsFolder(testInfo.project.name)))
  },
  a11yDddModelsRepositoryId: async ({ request }, use, testInfo) => {
    const id = await seedMap(
      request,
      dddModelsA11yFolder(testInfo.project.name),
    )
    await deriveModel(request, id)
    await use(id)
  },
  repositoryId: async ({ request }, use, testInfo) => {
    await use(await seedRepository(request, testInfo.project.name))
  },
  noPythonRepositoryId: async ({ request }, use, testInfo) => {
    await use(await seedNoPythonRepository(request, testInfo.project.name))
  },
})
