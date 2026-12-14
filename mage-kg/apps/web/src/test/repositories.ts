import { HttpResponse, http } from 'msw'
import type {
  CodeMapOut,
  FidelityOut,
  IndexChangedPayload,
  IndexFailureOut,
  ObservationOut,
  Problem,
  ReadyIndexOut,
  RepositoryOut,
  RunEventOut,
  RunOut,
  RunStepOut,
  TreeChangedPayload,
  TreeOut,
} from '@/shared/api/generated/model'
import { server } from './msw/server'

// The one fixture module for repositories, runs, steps and events. Payloads are explicit: nothing
// here is random, so a test can read its expectation off the value it passed in. Times are built
// from local components, so what the screen writes (`14:02:11`) is the same in any time zone.

export const REPOSITORY_ID = 'repo_01jbz4w7d8k2q9m5x3t6v1n0ra'
export const RUN_ID = 'run_01jbz4w7d8k2q9m5x3t6v1n0ra'
export const TREE_ID = 'tre_6oeybhv4iwvfghdcbf4bpfp2mg'
export const OBSERVATION_ID = 'obs_01jbz4w7d8k2q9m5x3t6v1n0ra'
export const ROOT_HASH =
  '3f9a2c1d4e5f60718293a4b5c6d7e8f90123456789abcdef0123456789abcdef'

const START = new Date(2026, 9, 28, 14, 2, 9).getTime()

/** The ISO 8601 instant `seconds` after 14:02:09 local time on 28 October 2026. */
export function at(seconds: number): string {
  return new Date(START + seconds * 1_000).toISOString()
}

/** The epoch milliseconds of the same instant, for a clock a test sets. */
export function atMs(seconds: number): number {
  return START + seconds * 1_000
}

export function treeFixture(overrides: Partial<TreeOut> = {}): TreeOut {
  return {
    id: TREE_ID,
    root_hash: ROOT_HASH,
    file_count: 5_310,
    total_bytes: 50_541_363,
    ...overrides,
  }
}

/** What the watcher or a scan saw: the tree and what it left out. */
export function observationFixture(
  overrides: Partial<ObservationOut> = {},
): ObservationOut {
  return {
    id: OBSERVATION_ID,
    tree_id: TREE_ID,
    observed_at: at(14),
    skipped: [],
    error: null,
    ...overrides,
  }
}

export function stepFixture(
  name: string,
  overrides: Partial<RunStepOut> = {},
): RunStepOut {
  return {
    name,
    status: 'pending',
    done: null,
    total: null,
    started_at: null,
    finished_at: null,
    error: null,
    ...overrides,
  }
}

/** A scan that was just queued: nothing has started. */
export function runFixture(overrides: Partial<RunOut> = {}): RunOut {
  return {
    id: RUN_ID,
    repository_id: REPOSITORY_ID,
    kind: 'scan',
    trigger: 'added',
    tree_id: null,
    status: 'queued',
    created_at: at(0),
    started_at: null,
    finished_at: null,
    error: null,
    steps: [stepFixture('list'), stepFixture('hash'), stepFixture('index')],
    ...overrides,
  }
}

/** A scan that has listed the files and is hashing them. */
export function hashingRun(
  done: number,
  total: number | null,
  overrides: Partial<RunOut> = {},
): RunOut {
  return runFixture({
    status: 'running',
    started_at: at(2),
    steps: [
      stepFixture('list', {
        status: 'succeeded',
        started_at: at(2),
        finished_at: at(2.2),
      }),
      stepFixture('hash', {
        status: 'running',
        started_at: at(2.2),
        done,
        total,
      }),
      stepFixture('index'),
    ],
    ...overrides,
  })
}

/** A scan that finished: both steps done, and a tree made. */
export function succeededRun(overrides: Partial<RunOut> = {}): RunOut {
  return runFixture({
    status: 'succeeded',
    started_at: at(2),
    finished_at: at(14),
    tree_id: TREE_ID,
    steps: [
      stepFixture('list', {
        status: 'succeeded',
        started_at: at(2),
        finished_at: at(2.2),
        done: 5_310,
        total: 5_310,
      }),
      stepFixture('hash', {
        status: 'succeeded',
        started_at: at(2.2),
        finished_at: at(14),
        done: 5_310,
        total: 5_310,
      }),
      // the keeper had indexed the tree already, so the step reports no count
      stepFixture('index', {
        status: 'succeeded',
        started_at: at(14),
        finished_at: at(14.1),
      }),
    ],
    ...overrides,
  })
}

/** A repository just added: nothing scanned, no run yet. */
export function unscannedRepositoryFixture(
  overrides: Partial<RepositoryOut> = {},
): RepositoryOut {
  return {
    id: REPOSITORY_ID,
    name: 'mage-toolkit',
    path: '/Users/ana/code/mage-toolkit',
    added_at: at(-60),
    tree: null,
    observation: null,
    updates: 'live',
    last_run: null,
    index: { ready: null, last_failure: null },
    ...overrides,
  }
}

/** A repository that has been scanned once: a succeeded scan, its tree and what it saw. */
export function repositoryFixture(
  overrides: Partial<RepositoryOut> = {},
): RepositoryOut {
  const id = overrides.id ?? REPOSITORY_ID
  return unscannedRepositoryFixture({
    id,
    tree: treeFixture(),
    observation: observationFixture(),
    last_run: succeededRun({ repository_id: id }),
    ...overrides,
  })
}

export function fidelityFixture(
  overrides: Partial<FidelityOut> = {},
): FidelityOut {
  return {
    language: 'python',
    level: 'imports-resolved',
    partial_files: 0,
    unresolved_imports: 0,
    conflicts: [],
    ...overrides,
  }
}

/** The ready index of a tree: a package, two modules and a few classes and functions. */
export function readyIndexFixture(
  overrides: Partial<ReadyIndexOut> = {},
): ReadyIndexOut {
  return {
    tree_id: TREE_ID,
    indexed_at: at(20),
    counts: {
      directories: 0,
      packages: 1,
      modules: 2,
      classes: 1,
      functions: 3,
      test_modules: 0,
    },
    fidelity: [fidelityFixture()],
    ...overrides,
  }
}

export function indexFailureFixture(
  overrides: Partial<IndexFailureOut> = {},
): IndexFailureOut {
  return {
    attempt_id: 'att_1',
    tree_id: TREE_ID,
    error: {
      type: 'worker-failed',
      detail: 'The index worker stopped with exit status 1.',
    },
    ...overrides,
  }
}

/** A scanned repository whose current tree is indexed. */
export function indexedRepositoryFixture(
  overrides: Partial<RepositoryOut> = {},
): RepositoryOut {
  return repositoryFixture({
    index: { ready: readyIndexFixture(), last_failure: null },
    ...overrides,
  })
}

export const SHOP_PACKAGE = 'py:pkg:shop'
/** What the map counts below the package `shop` (`codeMapFixture`), as the tooltip on the canvas and
 * the details card both say it. */
export const SHOP_HOLDINGS = '2 modules · 1 class · 3 functions'
export const SHOP_CART = 'py:mod:shop.cart'
export const SHOP_ORDER = 'py:mod:shop.order'
export const JSON_EXTERNAL = 'py:ext:json'

const NO_COUNTS = { modules: 0, classes: 0, functions: 0 }

/**
 * The payload of a small Python repository: the package `shop` with the modules `cart` and
 * `order`, `cart` importing `order`, and `order` importing the standard library's `json`.
 */
export function codeMapFixture(
  treeId: string = TREE_ID,
  overrides: Partial<CodeMapOut> = {},
): CodeMapOut {
  const ready = readyIndexFixture({ tree_id: treeId })
  return {
    tree_id: treeId,
    format: 1,
    cone_hashes: {},
    levels: {},
    counts: ready.counts,
    fidelity: ready.fidelity,
    nodes: [
      {
        id: SHOP_PACKAGE,
        kind: 'package',
        name: 'shop',
        parent: null,
        language: 'python',
        language_kind: 'package',
        path: 'shop',
        roles: [],
        counts: { modules: 2, classes: 1, functions: 3 },
      },
      {
        id: SHOP_CART,
        kind: 'module',
        name: 'cart',
        parent: SHOP_PACKAGE,
        language: 'python',
        language_kind: 'module',
        path: 'shop/cart.py',
        roles: [],
        counts: NO_COUNTS,
      },
      {
        id: SHOP_ORDER,
        kind: 'module',
        name: 'order',
        parent: SHOP_PACKAGE,
        language: 'python',
        language_kind: 'module',
        path: 'shop/order.py',
        roles: [],
        counts: NO_COUNTS,
      },
      {
        id: JSON_EXTERNAL,
        kind: 'external',
        name: 'json',
        parent: null,
        language: 'python',
        language_kind: 'stdlib',
        path: null,
        roles: [],
        counts: NO_COUNTS,
      },
    ],
    edges: [
      { source: SHOP_CART, target: SHOP_ORDER, count: 1, type_only: false },
      { source: SHOP_ORDER, target: JSON_EXTERNAL, count: 1, type_only: false },
    ],
    sccs: [],
    ...overrides,
  }
}

export function problemFixture(
  slug: string,
  fields: Omit<Problem, 'type'>,
): Problem {
  return { type: `urn:magetk:problem:${slug}`, ...fields }
}

export const NOT_FOUND_PROBLEM = problemFixture('repository-not-found', {
  status: 404,
  title: 'Repository not found',
  detail: 'No repository has the id repo_missing.',
})

// Events as the engine writes them on `/api/events`.

type Scope = { run_id?: string; repository_id?: string }

export function progressEvent(
  id: number,
  step: string,
  done: number,
  total: number | null,
  scope: Scope = {},
): RunEventOut {
  return {
    id,
    type: 'step.progress',
    run_id: RUN_ID,
    repository_id: REPOSITORY_ID,
    at: at(id),
    payload: { step, done, total },
    ...scope,
  }
}

export function runQueuedEvent(id: number, scope: Scope = {}): RunEventOut {
  return {
    id,
    type: 'run.queued',
    run_id: RUN_ID,
    repository_id: REPOSITORY_ID,
    at: at(id),
    payload: { kind: 'scan' },
    ...scope,
  }
}

export function stepStartedEvent(
  id: number,
  step: string,
  scope: Scope = {},
): RunEventOut {
  return {
    id,
    type: 'step.started',
    run_id: RUN_ID,
    repository_id: REPOSITORY_ID,
    at: at(id),
    payload: { step },
    ...scope,
  }
}

/** The watcher saw the folder change: the payload carries the counts of each skip kind. */
export function treeChangedEvent(
  id: number,
  payload: Partial<TreeChangedPayload> = {},
  scope: Scope = {},
): RunEventOut {
  return {
    id,
    type: 'repository.tree_changed',
    run_id: null,
    repository_id: REPOSITORY_ID,
    at: at(id),
    payload: {
      repository_id: REPOSITORY_ID,
      observation_id: `obs_${id}`,
      tree_id: TREE_ID,
      skipped: {
        submodule: 0,
        nested_repository: 0,
        special_file: 0,
        unencodable_name: 0,
        case_collision: 0,
        unstable: 0,
        unreadable: 0,
        not_downloaded: 0,
      },
      error: null,
      ...payload,
    },
    ...(scope.repository_id ? { repository_id: scope.repository_id } : {}),
  }
}

/** The indexer finished an attempt for a tree: it is ready, or it failed. */
export function indexChangedEvent(
  id: number,
  payload: Partial<IndexChangedPayload> = {},
): RunEventOut {
  return {
    id,
    type: 'repository.index_changed',
    run_id: null,
    repository_id: REPOSITORY_ID,
    at: at(id),
    payload: {
      repository_id: REPOSITORY_ID,
      tree_id: TREE_ID,
      attempt_id: `att_${id}`,
      state: 'ready',
      error: null,
      ...payload,
    },
  }
}

export function runFinishedEvent(
  id: number,
  status: 'succeeded' | 'failed' | 'cancelled' | 'interrupted',
  scope: Scope = {},
): RunEventOut {
  return {
    id,
    type: 'run.finished',
    run_id: RUN_ID,
    repository_id: REPOSITORY_ID,
    at: at(id),
    payload: { status, tree_id: null, error: null },
    ...scope,
  }
}

/**
 * An in-memory engine for repositories: the list, each repository, and removal. Handlers are
 * persistent, so the refetch every connection of the event stream triggers is answered the same
 * way. The returned array is live: a test reads it after acting, or changes it to change what the
 * engine answers next.
 */
export function serveRepositories(initial: RepositoryOut[]): RepositoryOut[] {
  const repositories = [...initial]
  server.use(
    http.get('*/api/repositories', () => HttpResponse.json(repositories)),
    http.get('*/api/repositories/:repositoryId', ({ params }) => {
      const found = repositories.find(
        (repository) => repository.id === params.repositoryId,
      )
      if (found) return HttpResponse.json(found)
      return HttpResponse.json(NOT_FOUND_PROBLEM, {
        status: 404,
        headers: { 'Content-Type': 'application/problem+json' },
      })
    }),
    http.delete('*/api/repositories/:repositoryId', ({ params }) => {
      const index = repositories.findIndex(
        (repository) => repository.id === params.repositoryId,
      )
      if (index >= 0) repositories.splice(index, 1)
      return new HttpResponse(null, { status: 204 })
    }),
  )
  return repositories
}
