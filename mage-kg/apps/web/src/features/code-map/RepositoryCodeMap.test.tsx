import { QueryClientProvider } from '@tanstack/react-query'
import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { HttpResponse, http } from 'msw'
import { describe, expect, it, vi } from 'vitest'
import { getGetCodeMapQueryKey } from '@/shared/api/generated/endpoints/trees/trees'
import {
  getGetCodeMapMockHandler,
  getGetCodeMapMockHandler404,
} from '@/shared/api/generated/endpoints/trees/trees.msw'
import {
  ContextualCommandsProvider,
  useRegisteredCommands,
} from '@/shared/commands/contextual'
import { renderCodeMap } from '@/test/codeMap'
import { server } from '@/test/msw/server'
import { createTestQueryClient } from '@/test/queryClient'
import {
  codeMapFixture,
  hashingRun,
  indexedRepositoryFixture,
  indexFailureFixture,
  problemFixture,
  readyIndexFixture,
  repositoryFixture,
  runFixture,
  SHOP_CART,
  SHOP_PACKAGE,
  TREE_ID,
  treeFixture,
  unscannedRepositoryFixture,
} from '@/test/repositories'
import {
  RepositoryCodeMap,
  type RepositoryCodeMapProps,
} from './RepositoryCodeMap'
import { useCodeMap } from './useCodeMap'
import { selectPins, selectView, useCodeMapStore } from './useCodeMapStore'

const NEW_TREE = 'tre_newer0000000000000000000000'

const NOT_INDEXED = problemFixture('tree-not-indexed', {
  status: 404,
  title: 'This version is not indexed',
  detail: `The tree ${TREE_ID} is not indexed.`,
})

function mapFor(treeId = TREE_ID) {
  return getGetCodeMapMockHandler(({ params }) =>
    codeMapFixture(String(params.treeId ?? treeId)),
  )
}

/** The page's own wiring: the code map state is asked for once and handed to the pane. */
function Mounted(props: Omit<RepositoryCodeMapProps, 'state'>) {
  const state = useCodeMap(props.repository)
  return <RepositoryCodeMap {...props} state={state} />
}

function props(overrides: Partial<Omit<RepositoryCodeMapProps, 'state'>> = {}) {
  return {
    repository: indexedRepositoryFixture(),
    selected: null,
    level: 'module' as const,
    onSelect: vi.fn(),
    onLevelChange: vi.fn(),
    ...overrides,
  }
}

function renderMap(
  overrides: Partial<Omit<RepositoryCodeMapProps, 'state'>> = {},
  queryClient = createTestQueryClient(),
) {
  const element = (next: typeof overrides) => (
    <QueryClientProvider client={queryClient}>
      <Mounted {...props({ ...overrides, ...next })} />
    </QueryClientProvider>
  )
  const view = renderCodeMap(element({}))
  return {
    ...view,
    queryClient,
    again: (next: typeof overrides) => view.rerender(element(next)),
  }
}

const VIEW_URL = '*/api/repositories/:repositoryId/code-map-view'

/** The saved view's read, held until `answer` is given what the engine says. */
function heldView() {
  let answer: (response: Response) => void = () => {}
  server.use(
    http.get(
      VIEW_URL,
      () =>
        new Promise<Response>((resolve) => {
          answer = resolve
        }),
    ),
  )
  return (document: object) => answer(HttpResponse.json(document))
}

/** A saved view with nothing open: the first view would open the lone package. */
const NOTHING_OPEN = {
  version: 1,
  expanded: [],
  showTests: false,
  hiddenKinds: [],
  pins: {},
}

describe('the saved view of a repository', () => {
  const repositoryId = indexedRepositoryFixture().id
  const mapLoaded = (
    queryClient: ReturnType<typeof renderMap>['queryClient'],
  ) =>
    waitFor(() =>
      expect(
        queryClient.getQueryState(getGetCodeMapQueryKey(TREE_ID))?.status,
      ).toBe('success'),
    )

  it('shows the skeleton until the saved view has been read, then the map as it was left', async () => {
    const answer = heldView()
    server.use(mapFor())
    const { queryClient } = renderMap()
    await mapLoaded(queryClient)

    expect(
      screen.getByRole('status', { name: 'Loading the code map' }),
    ).toBeVisible()
    expect(screen.queryByRole('tree')).toBeNull()
    // no canvas has been drawn: it would have applied the first view
    expect(useCodeMapStore.getState().views[repositoryId]).toBeUndefined()

    answer(NOTHING_OPEN)
    const shop = await screen.findByRole('treeitem', { name: /^shop, package/ })
    expect(shop).toHaveAttribute('aria-expanded', 'false')
  })

  it('registers the palette’s code map commands (which write the view) only once the saved view has been read', async () => {
    const answer = heldView()
    server.use(mapFor())
    function Registered() {
      return (
        <ul aria-label="commands">
          {useRegisteredCommands().map((command) => (
            <li key={command.id}>{command.id}</li>
          ))}
        </ul>
      )
    }
    const queryClient = createTestQueryClient()
    renderCodeMap(
      <QueryClientProvider client={queryClient}>
        <ContextualCommandsProvider base={[]}>
          <Mounted {...props()} />
          <Registered />
        </ContextualCommandsProvider>
      </QueryClientProvider>,
    )
    await waitFor(() =>
      expect(
        queryClient.getQueryState(getGetCodeMapQueryKey(TREE_ID))?.status,
      ).toBe('success'),
    )

    expect(screen.getByRole('list', { name: 'commands' })).toBeEmptyDOMElement()

    answer(NOTHING_OPEN)
    await waitFor(() =>
      expect(screen.getByRole('list', { name: 'commands' })).toHaveTextContent(
        'code-map.tests',
      ),
    )
    expect(screen.getByRole('list', { name: 'commands' })).toHaveTextContent(
      'code-map.reset',
    )
  })

  it('reveals a deep link’s node only once the saved view has been read', async () => {
    const answer = heldView()
    server.use(mapFor())
    const { queryClient } = renderMap({ selected: SHOP_CART })
    await mapLoaded(queryClient)

    // the link would open the node's ancestors: nothing is written before the read
    expect(useCodeMapStore.getState().views[repositoryId]).toBeUndefined()

    answer(NOTHING_OPEN)
    expect(
      await screen.findByRole('treeitem', { name: /^cart, module/ }),
    ).toBeVisible()
  })

  it('drops the pins and open groups of nodes the map no longer has', async () => {
    server.use(
      mapFor(),
      http.get(VIEW_URL, () =>
        HttpResponse.json({
          ...NOTHING_OPEN,
          expanded: [SHOP_PACKAGE, 'py:pkg:gone'],
          positions: {},
          pins: {
            'py:mod:gone.x': { parent: 'py:pkg:gone', at: [1, 2] },
            [SHOP_CART]: { parent: SHOP_PACKAGE, at: [12, 32] },
          },
          viewport: null,
        }),
      ),
    )
    renderMap()
    await screen.findByRole('tree', { name: 'Code map' })

    await waitFor(() =>
      expect([
        ...selectPins(useCodeMapStore.getState(), repositoryId, 'code').keys(),
      ]).toEqual([SHOP_CART]),
    )
    expect(
      selectView(useCodeMapStore.getState(), repositoryId).expanded,
    ).toEqual(new Set([SHOP_PACKAGE]))
  })
})

describe('the code map of a repository', () => {
  it('shows the map of the ready tree', async () => {
    server.use(mapFor())
    renderMap()

    const tree = await screen.findByRole('tree', { name: 'Code map' })
    expect(
      await within(tree).findByRole('treeitem', { name: /^shop,/ }),
    ).toBeVisible()
  })

  it('opens the ancestors of a deep-linked node, so the map draws it', async () => {
    useCodeMapStore.setState({ reveal: null, views: {}, layouts: {} })
    server.use(mapFor())
    renderMap({ selected: SHOP_CART })

    const tree = await screen.findByRole('tree', { name: 'Code map' })

    expect(
      await within(tree).findByRole('treeitem', { name: /^cart, module/ }),
    ).toBeVisible()
    expect(
      selectView(useCodeMapStore.getState(), indexedRepositoryFixture().id)
        .expanded,
    ).toContain(SHOP_PACKAGE)
  })

  it('asks for a deep link’s node as a restoring ask, so a reload keeps the saved view', async () => {
    useCodeMapStore.setState({ reveal: null, views: {}, layouts: {} })
    const asked: unknown[] = []
    const unsubscribe = useCodeMapStore.subscribe((state, before) => {
      if (state.reveal !== null && state.reveal !== before.reveal)
        asked.push(state.reveal)
    })
    server.use(mapFor())
    renderMap({ selected: SHOP_CART })
    await screen.findByRole('tree', { name: 'Code map' })
    await waitFor(() => expect(asked).toHaveLength(1))
    unsubscribe()

    expect(asked[0]).toEqual(expect.objectContaining({ restoring: true }))
  })

  it('honours the Packages level of a deep link, and leaves nothing waiting for a later switch', async () => {
    useCodeMapStore.setState({ reveal: null, views: {}, layouts: {} })
    server.use(mapFor())
    const view = renderMap({ selected: SHOP_CART, level: 'package' })
    const tree = await screen.findByRole('tree', { name: 'Code map' })
    await within(tree).findByRole('treeitem', { name: /^shop, package/ })

    // the map at the Packages level answers the ask, though it cannot draw a module
    await waitFor(() => expect(useCodeMapStore.getState().reveal).toBeNull())

    view.again({ selected: SHOP_CART, level: 'module' })
    const cart = await within(tree).findByRole('treeitem', {
      name: /^cart, module/,
    })
    for (let frame = 0; frame < 4; frame += 1) {
      await new Promise((resolve) => requestAnimationFrame(() => resolve(null)))
    }

    // nothing pans or takes focus now: the user switched levels, the link did not
    expect(cart).not.toHaveFocus()
    expect(useCodeMapStore.getState().reveal).toBeNull()
  })

  it('shows a skeleton while the map loads', async () => {
    server.use(
      http.get('*/api/trees/:treeId/code-map', () => new Promise(() => {})),
    )
    renderMap()

    expect(
      await screen.findByRole('status', { name: 'Loading the code map' }),
    ).toBeVisible()
  })

  it('says indexing before the first index', async () => {
    renderMap({ repository: repositoryFixture() })

    expect(await screen.findByText('Indexing…')).toBeVisible()
    expect(
      screen.getByText(
        'The code map appears once MAGE has read and indexed the Python in this folder.',
      ),
    ).toBeVisible()
    expect(screen.queryByRole('tree')).toBeNull()
    // nothing above the empty state: the header's meta line is where "previous version" is said
    expect(screen.queryByText(/previous version/)).toBeNull()
  })

  it('says indexing while a scan runs on a folder never indexed', async () => {
    renderMap({
      repository: unscannedRepositoryFixture({ last_run: hashingRun(10, 100) }),
    })

    expect(await screen.findByText('Indexing…')).toBeVisible()
  })

  describe('when there is no version to index', () => {
    it.each([
      [
        'never scanned',
        unscannedRepositoryFixture(),
        'The code map appears once this folder has been scanned and indexed.',
      ],
      [
        'a failed scan',
        unscannedRepositoryFixture({
          last_run: runFixture({
            status: 'failed',
            error: { type: 'internal-error', detail: 'x' },
          }),
        }),
        'The last scan failed, so there is nothing to index yet. Rescan once the problem is fixed.',
      ],
      [
        'a cancelled scan',
        unscannedRepositoryFixture({
          last_run: runFixture({ status: 'cancelled' }),
        }),
        'The last scan was cancelled before it finished. Scan the folder again to index it.',
      ],
      [
        'an interrupted scan',
        unscannedRepositoryFixture({
          last_run: runFixture({ status: 'interrupted' }),
        }),
        'The engine stopped during the last scan. Scan the folder again to index it.',
      ],
    ])('says why for %s, without a spinner', async (_name, repository, why) => {
      renderMap({ repository })

      expect(await screen.findByText('No code map yet')).toBeVisible()
      expect(screen.getByText(why)).toBeVisible()
      expect(screen.getByRole('button', { name: 'Rescan' })).toBeVisible()
      expect(screen.queryByRole('status')).toBeNull()
    })
  })

  it.each([
    ['failed', 'The last scan failed'],
    ['cancelled', 'The last scan was cancelled'],
    ['interrupted', 'The engine stopped during the last scan'],
  ] as const)(
    'does not blame a scan for a derive run that %s',
    async (status, scan) => {
      renderMap({
        repository: unscannedRepositoryFixture({
          last_run: runFixture({ kind: 'derive', status }),
        }),
      })

      expect(await screen.findByText('No code map yet')).toBeVisible()
      expect(
        screen.getByText(
          'The code map appears once this folder has been scanned and indexed.',
        ),
      ).toBeVisible()
      expect(screen.queryByText(new RegExp(scan))).toBeNull()
    },
  )

  it('names the problem a failed scan reported', async () => {
    renderMap({
      repository: unscannedRepositoryFixture({
        last_run: runFixture({
          status: 'failed',
          error: {
            type: 'internal-error',
            detail: 'The index worker crashed: out of memory.',
          },
        }),
      }),
    })

    expect(
      await screen.findByText('The index worker crashed: out of memory.'),
    ).toBeVisible()
  })

  it('names the problem of a folder that cannot be read', async () => {
    renderMap({
      repository: unscannedRepositoryFixture({
        observation: {
          id: 'obs_x',
          tree_id: null,
          observed_at: '2026-10-28T12:00:00Z',
          skipped: [],
          error: {
            type: 'folder-missing',
            detail: '/Users/ana/code/app no longer exists.',
          },
        },
      }),
    })

    expect(
      await screen.findByText('/Users/ana/code/app no longer exists.'),
    ).toBeVisible()
  })

  it('says nothing more for a failed scan that gave no error', async () => {
    renderMap({
      repository: unscannedRepositoryFixture({
        last_run: runFixture({ status: 'failed' }),
      }),
    })

    expect(await screen.findByText('No code map yet')).toBeVisible()
    expect(
      screen.getAllByText(/./, { selector: '[data-slot=empty-description]' }),
    ).toHaveLength(1)
  })

  it('says the folder cannot be read when it is missing', async () => {
    renderMap({
      repository: unscannedRepositoryFixture({
        observation: {
          id: 'obs_x',
          tree_id: null,
          observed_at: '2026-10-28T12:00:00Z',
          skipped: [],
          error: { type: 'folder-missing', detail: 'gone' },
        },
      }),
    })

    expect(
      await screen.findByText(
        'MAGE cannot read this folder (Folder missing), so it cannot index it.',
      ),
    ).toBeVisible()
  })

  it('keeps the previous map while updating, and says nothing of it above the map', async () => {
    // that the map is a previous one is the header's meta line to say, not a strip above the canvas
    server.use(mapFor())
    renderMap({
      repository: indexedRepositoryFixture({
        tree: treeFixture({ id: NEW_TREE }),
      }),
    })

    const tree = await screen.findByRole('tree', { name: 'Code map' })

    expect(tree).toBeVisible()
    expect(tree).toHaveAttribute('aria-busy', 'true')
    expect(screen.queryByText(/Updating…|previous version/)).toBeNull()
  })

  it('shows the failure of the current tree when there is no map', async () => {
    renderMap({
      repository: repositoryFixture({
        index: { ready: null, last_failure: indexFailureFixture() },
      }),
    })

    expect(
      await screen.findByText('The code map could not be built'),
    ).toBeVisible()
    expect(
      screen.getByText('The index worker stopped with exit status 1.'),
    ).toBeVisible()
    expect(screen.getByText('worker-failed')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Rescan' })).toBeVisible()
    expect(screen.queryByRole('tree')).toBeNull()
  })

  it('keeps the previous map when the current tree failed to index', async () => {
    server.use(mapFor())
    renderMap({
      repository: indexedRepositoryFixture({
        tree: treeFixture({ id: NEW_TREE }),
        index: {
          ready: readyIndexFixture(),
          last_failure: indexFailureFixture({ tree_id: NEW_TREE }),
        },
      }),
    })

    // the failure is the header's to say: the map stays whole and usable
    const tree = await screen.findByRole('tree', { name: 'Code map' })
    expect(tree).toBeVisible()
    expect(screen.queryByText('The code map could not be updated')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Rescan' })).toBeNull()
  })

  it('ignores a failure of a tree that is no longer the current one', async () => {
    server.use(mapFor())
    renderMap({
      repository: indexedRepositoryFixture({
        index: {
          ready: readyIndexFixture(),
          last_failure: indexFailureFixture({ tree_id: NEW_TREE }),
        },
      }),
    })

    expect(await screen.findByRole('tree', { name: 'Code map' })).toBeVisible()
    expect(screen.queryByText('The code map could not be updated')).toBeNull()
  })

  it('scans the folder again from a failed state', async () => {
    const user = userEvent.setup()
    let scans = 0
    server.use(
      http.post('*/api/repositories/:repositoryId/scan', () => {
        scans += 1
        return HttpResponse.json(runFixture(), { status: 202 })
      }),
    )
    renderMap({
      repository: repositoryFixture({
        index: { ready: null, last_failure: indexFailureFixture() },
      }),
    })

    await user.click(await screen.findByRole('button', { name: 'Rescan' }))

    await waitFor(() => expect(scans).toBe(1))
  })

  it('says why a rescan could not start, in place', async () => {
    const user = userEvent.setup()
    server.use(
      http.post('*/api/repositories/:repositoryId/scan', () =>
        HttpResponse.json(
          problemFixture('repository-not-found', {
            status: 404,
            title: 'Repository not found',
            detail: 'No repository has the id repo_missing.',
          }),
          {
            status: 404,
            headers: { 'Content-Type': 'application/problem+json' },
          },
        ),
      ),
    )
    renderMap({
      repository: repositoryFixture({
        index: { ready: null, last_failure: indexFailureFixture() },
      }),
    })

    await user.click(await screen.findByRole('button', { name: 'Rescan' }))

    expect(
      await screen.findByText('No repository has the id repo_missing.'),
    ).toBeVisible()
  })

  it('says nothing when a scan was already running', async () => {
    const user = userEvent.setup()
    let asked = 0
    server.use(
      http.post('*/api/repositories/:repositoryId/scan', () => {
        asked += 1
        return HttpResponse.json(
          problemFixture('run-already-active', {
            status: 409,
            title: 'A run is already active',
            detail: 'The repository already has an active run.',
          }),
          {
            status: 409,
            headers: { 'Content-Type': 'application/problem+json' },
          },
        )
      }),
    )
    renderMap({
      repository: repositoryFixture({
        index: { ready: null, last_failure: indexFailureFixture() },
      }),
    })

    await user.click(await screen.findByRole('button', { name: 'Rescan' }))

    await waitFor(() => expect(asked).toBe(1))
    expect(
      screen.queryByText('The repository already has an active run.'),
    ).toBeNull()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('says in place that the engine did not answer a rescan', async () => {
    const user = userEvent.setup()
    server.use(
      http.post('*/api/repositories/:repositoryId/scan', () =>
        HttpResponse.error(),
      ),
    )
    renderMap({
      repository: repositoryFixture({
        index: { ready: null, last_failure: indexFailureFixture() },
      }),
    })

    await user.click(await screen.findByRole('button', { name: 'Rescan' }))

    expect(
      await screen.findByText(
        'The engine did not answer. Try again in a moment.',
      ),
    ).toBeVisible()
    expect(screen.getByRole('alert')).toHaveTextContent(
      'The engine did not answer. Try again in a moment.',
    )
  })

  it('says no Python found', async () => {
    server.use(
      getGetCodeMapMockHandler(
        codeMapFixture(TREE_ID, {
          nodes: [],
          edges: [],
          counts: {
            directories: 0,
            packages: 0,
            modules: 0,
            classes: 0,
            functions: 0,
            test_modules: 0,
          },
        }),
      ),
    )
    renderMap({
      repository: indexedRepositoryFixture({
        index: {
          ready: readyIndexFixture({
            counts: {
              directories: 0,
              packages: 0,
              modules: 0,
              classes: 0,
              functions: 0,
              test_modules: 0,
            },
          }),
          last_failure: null,
        },
      }),
    })

    expect(await screen.findByText('No Python found')).toBeVisible()
    expect(
      screen.getByText('MAGE found no Python files in this folder.'),
    ).toBeVisible()
    expect(screen.queryByRole('tree')).toBeNull()
  })

  it('reads a tree-not-indexed answer after the ready tree moved on as updating', async () => {
    server.use(mapFor())
    const queryClient = createTestQueryClient()
    const view = renderMap({}, queryClient)
    await screen.findByRole('tree')

    // the ready tree moves on, and by the time the map is asked for it has moved on again
    server.use(getGetCodeMapMockHandler404(NOT_INDEXED))
    view.again({
      repository: indexedRepositoryFixture({
        tree: treeFixture({ id: NEW_TREE }),
        index: {
          ready: readyIndexFixture({ tree_id: NEW_TREE }),
          last_failure: null,
        },
      }),
    })

    // updating is the tree's own state, and the header's to say in words
    await waitFor(() =>
      expect(screen.getByRole('tree', { name: 'Code map' })).toHaveAttribute(
        'aria-busy',
        'true',
      ),
    )
    expect(screen.getByRole('tree', { name: 'Code map' })).toBeVisible()
    expect(screen.queryByText('Could not load the code map')).toBeNull()
  })

  it('reads a tree-not-indexed answer on the first load as indexing', async () => {
    server.use(getGetCodeMapMockHandler404(NOT_INDEXED))
    renderMap()

    expect(await screen.findByText('Indexing…')).toBeVisible()
    expect(screen.queryByText('Could not load the code map')).toBeNull()
  })

  it('says it could not load the map, and tries again', async () => {
    const user = userEvent.setup()
    let asked = 0
    server.use(
      http.get('*/api/trees/:treeId/code-map', () => {
        asked += 1
        return asked === 1
          ? HttpResponse.json(
              problemFixture('internal-error', {
                status: 500,
                title: 'Something went wrong in the engine',
                detail: 'x',
              }),
              {
                status: 500,
                headers: { 'Content-Type': 'application/problem+json' },
              },
            )
          : HttpResponse.json(codeMapFixture())
      }),
    )
    renderMap()

    expect(await screen.findByText('Could not load the code map')).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Try again' }))

    expect(await screen.findByRole('tree', { name: 'Code map' })).toBeVisible()
  })

  it('never refetches a tree’s map once it has it', async () => {
    let asked = 0
    server.use(
      http.get('*/api/trees/:treeId/code-map', () => {
        asked += 1
        return HttpResponse.json(codeMapFixture())
      }),
    )
    const queryClient = createTestQueryClient()
    const first = renderMap({}, queryClient)
    await screen.findByRole('tree')
    first.unmount()

    // the pane comes back (another pane, another page, and back): the map is already known
    renderMap({}, queryClient)
    await screen.findByRole('tree')

    expect(asked).toBe(1)
  })
})
