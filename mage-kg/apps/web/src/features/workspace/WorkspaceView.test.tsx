import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import type userEvent from '@testing-library/user-event'
import { HttpResponse, http } from 'msw'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createSyncLayout } from '@/features/code-map/layout/syncLayout'
import type { LayoutEngine } from '@/features/code-map/layout/types'
import {
  selectLayout,
  selectPins,
  selectView,
  useCodeMapStore,
} from '@/features/code-map/useCodeMapStore'
import { getGetModelMockHandler } from '@/shared/api/generated/endpoints/models/models.msw'
import { getListRunsMockHandler } from '@/shared/api/generated/endpoints/runs/runs.msw'
import { getGetCodeMapQueryKey } from '@/shared/api/generated/endpoints/trees/trees'
import { getGetCodeMapMockHandler } from '@/shared/api/generated/endpoints/trees/trees.msw'
import {
  CART_NODE,
  SHOP_NODE,
  serveExcerpts,
  serveNodes,
} from '@/test/codeNodes'
import { setMediaFeatures } from '@/test/matchMedia'
import { publishedDerive, shopModel } from '@/test/models'
import { server } from '@/test/msw/server'
import { VISUALLY_HIDDEN } from '@/test/queries'
import { renderApp, workspaceSearch } from '@/test/renderApp'
import {
  codeMapFixture,
  indexedRepositoryFixture,
  problemFixture,
  repositoryFixture,
  runFixture,
  SHOP_CART,
  SHOP_PACKAGE,
  serveRepositories,
  TREE_ID,
  treeFixture,
  unscannedRepositoryFixture,
} from '@/test/repositories'
import { settled } from '@/test/settled'

const REPOSITORY = repositoryFixture({
  id: 'repo_01jbz4w7d8k2q9m5x3t6v1n0rd',
  name: 'python-ddd',
  path: '/Users/ana/code/python-ddd',
  tree: treeFixture({ file_count: 128, total_bytes: 2_097_152 }),
})
const PATH = `/repos/${REPOSITORY.id}`

// The workspace of a repository the engine knows: rendered once the engine has answered for it.
async function renderWorkspace({
  path = PATH,
  repositories = [REPOSITORY],
}: {
  path?: string
  repositories?: (typeof REPOSITORY)[]
} = {}) {
  serveRepositories(repositories)
  const view = await renderApp({ path })
  await screen.findByRole('heading', { level: 1 })
  return view
}

function region(name: string) {
  return screen.getByRole('region', { name })
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('WorkspaceView', () => {
  describe('at full width', () => {
    it('shows the code map empty state, and no empty details beside it', async () => {
      // a folder that was never scanned has no version, so nothing can be indexed yet
      await renderWorkspace({
        repositories: [unscannedRepositoryFixture({ id: REPOSITORY.id })],
      })

      const codeMap = region('Code map')
      expect(within(codeMap).getByText('No code map yet')).toBeVisible()
      expect(
        within(codeMap).getByText(
          'The code map appears once this folder has been scanned and indexed.',
        ),
      ).toBeVisible()

      // the details float over a map when a node is selected; nothing is reserved for them
      expect(screen.queryByRole('complementary')).toBeNull()
      expect(screen.queryByText('Nothing selected')).toBeNull()
    })

    it('has no inspector toggle, no inspector region and no resize handle', async () => {
      await renderWorkspace()

      expect(
        screen.queryByRole('button', { name: 'Toggle inspector' }),
      ).toBeNull()
      expect(screen.queryByRole('region', { name: 'Inspector' })).toBeNull()
      expect(screen.queryByRole('separator', { name: /resize/i })).toBeNull()
      // the header keeps what it has: "…" and Derive models, with a map or without
      const header = within(
        screen
          .getByRole('heading', { level: 1 })
          .closest('header') as HTMLElement,
      )
      expect(
        header.getByRole('button', { name: `More for ${REPOSITORY.name}` }),
      ).toBeVisible()
      expect(
        header.getByRole('button', { name: 'Derive models' }),
      ).toBeVisible()
      expect(header.queryByRole('button', { name: /^Search/ })).toBeNull()
    })

    it('draws the map across the full width with no model pane', async () => {
      // models are layers on the map, not a pane of their own (ADR 0028)
      await renderWorkspace({
        repositories: [unscannedRepositoryFixture({ id: REPOSITORY.id })],
      })

      expect(screen.queryByRole('region', { name: 'Model' })).toBeNull()
      expect(screen.queryByText('No model yet')).toBeNull()
      // nothing to resize between the code map and a model, and no panes to switch between
      expect(
        screen.queryByRole('separator', { name: 'Resize code map and model' }),
      ).toBeNull()
      expect(screen.queryByRole('tablist', { name: 'Panes' })).toBeNull()
      // the code map is the work area's own: no column is docked beside it
      expect(region('Code map')).toBeVisible()
      expect(screen.queryByRole('separator', { name: /resize/i })).toBeNull()
    })

    it('keeps the map across the full width on a narrow screen, with no tabs', async () => {
      setMediaFeatures({ width: 700 })
      await renderWorkspace({
        repositories: [unscannedRepositoryFixture({ id: REPOSITORY.id })],
      })

      expect(screen.queryByRole('tablist', { name: 'Panes' })).toBeNull()
      expect(region('Code map')).toBeVisible()
      expect(screen.queryByRole('region', { name: 'Model' })).toBeNull()
    })

    it('says indexing while the scanned folder has no index yet', async () => {
      await renderWorkspace()

      expect(within(region('Code map')).getByText('Indexing…')).toBeVisible()
    })

    it('names the repository in the page heading', async () => {
      await renderWorkspace()
      expect(
        screen.getByRole('heading', { level: 1, name: 'python-ddd' }),
      ).toBeInTheDocument()
    })

    it('names the repository in the breadcrumb', async () => {
      await renderWorkspace()
      const crumbs = screen.getByRole('navigation', { name: 'breadcrumb' })
      expect(within(crumbs).getByText('python-ddd')).toBeInTheDocument()
    })

    it('marks Derive models with the Boxes icon, so the action names its result', async () => {
      await renderWorkspace()
      const derive = screen.getByRole('button', { name: 'Derive models' })
      // lucide gives every icon a class named after it; there is no accessible query for a glyph.
      expect(derive.querySelector('svg')).toHaveClass('lucide-boxes')
    })

    it('keeps the Derive models name but gives its label up to the repository name on narrow screens', async () => {
      await renderWorkspace()
      const derive = screen.getByRole('button', { name: 'Derive models' })
      // The label is visually hidden below the `sm` breakpoint (jsdom does no layout, so the
      // classes are what there is to read): the name is still there for assistive tech.
      const label = within(derive).getByText('Derive models')
      expect(label).toHaveClass('sr-only', 'sm:not-sr-only')
    })

    it('shows Derive models as unavailable, with the reason on focus', async () => {
      await renderWorkspace()
      const derive = screen.getByRole('button', { name: 'Derive models' })
      expect(derive).toHaveAttribute('aria-disabled', 'true')
      expect(derive).toHaveAccessibleDescription(
        'Available once this repository is indexed',
      )
      act(() => derive.focus())
      expect(
        await screen.findByText('Available once this repository is indexed', {
          ignore: VISUALLY_HIDDEN,
        }),
      ).toBeInTheDocument()
    })
  })

  describe('the repository', () => {
    function crumbs() {
      return within(screen.getByRole('navigation', { name: 'breadcrumb' }))
    }

    it('shows repository not found for an unknown id', async () => {
      serveRepositories([])
      await renderApp({ path: '/repos/repo_missing' })

      expect(await screen.findByText('Repository not found')).toBeVisible()
      expect(
        screen.getByText(
          'It may have been removed. Choose another repository in the sidebar.',
        ),
      ).toBeVisible()
      // Only the section is named; no repository or version controls.
      expect(crumbs().getByText('Repositories')).toBeVisible()
      expect(screen.queryByRole('region', { name: 'Code map' })).toBeNull()
    })

    it('waits for the engine before saying anything about the repository', async () => {
      server.use(
        http.get('*/api/repositories/:id', () => new Promise<never>(() => {})),
      )
      await renderApp({ path: PATH })

      expect(crumbs().getByText('Repositories')).toBeVisible()
      expect(screen.queryByText('Repository not found')).toBeNull()
      expect(screen.queryByText('Not scanned yet')).toBeNull()
    })

    it('says the repository could not be loaded, and tries again', async () => {
      server.use(
        http.get('*/api/repositories/:id', () =>
          HttpResponse.json(
            problemFixture('internal-error', {
              status: 500,
              title: 'Internal error',
              detail: 'Something went wrong.',
            }),
            {
              status: 500,
              headers: { 'Content-Type': 'application/problem+json' },
            },
          ),
        ),
      )
      const { user } = await renderApp({ path: PATH })

      expect(
        await screen.findByText('Could not load this repository'),
      ).toBeVisible()
      expect(
        screen.getByText('The engine did not answer. Try again in a moment.'),
      ).toBeVisible()

      serveRepositories([REPOSITORY])
      await user.click(screen.getByRole('button', { name: 'Try again' }))
      expect(
        await screen.findByRole('heading', { level: 1, name: 'python-ddd' }),
      ).toBeInTheDocument()
    })
  })

  describe('the command palette', () => {
    async function showPalette(
      user: Awaited<ReturnType<typeof renderApp>>['user'],
    ) {
      await user.keyboard('{Control>}k{/Control}')
      return screen.findByRole('dialog', { name: 'Command palette' })
    }

    it('offers Rescan repository when no scan is under way', async () => {
      const { user } = await renderWorkspace({
        repositories: [
          repositoryFixture({ id: REPOSITORY.id, last_run: null }),
        ],
      })

      const palette = await showPalette(user)

      expect(
        within(palette).getByRole('option', { name: /Rescan repository/ }),
      ).toBeVisible()
      expect(
        within(palette).queryByRole('option', { name: /Stop scan/ }),
      ).toBeNull()
    })

    it('offers Stop scan, and not Rescan repository, while a scan is under way', async () => {
      const { user } = await renderWorkspace({
        repositories: [
          repositoryFixture({
            id: REPOSITORY.id,
            last_run: runFixture({
              status: 'running',
              repository_id: REPOSITORY.id,
            }),
          }),
        ],
      })

      const palette = await showPalette(user)

      expect(
        within(palette).getByRole('option', { name: /Stop scan/ }),
      ).toBeVisible()
      expect(
        within(palette).queryByRole('option', { name: /Rescan repository/ }),
      ).toBeNull()
    })

    it('rescans the open repository from the palette', async () => {
      const scanned: string[] = []
      server.use(
        http.post('*/api/repositories/:repositoryId/scan', ({ params }) => {
          scanned.push(String(params.repositoryId))
          return HttpResponse.json(runFixture(), { status: 202 })
        }),
      )
      const { user } = await renderWorkspace({
        repositories: [
          repositoryFixture({ id: REPOSITORY.id, last_run: null }),
        ],
      })
      const palette = await showPalette(user)

      await user.click(
        within(palette).getByRole('option', { name: /Rescan repository/ }),
      )

      await waitFor(() => expect(scanned).toEqual([REPOSITORY.id]))
    })

    it('stops the open repository’s scan from the palette', async () => {
      const stopped: string[] = []
      server.use(
        http.post('*/api/runs/:runId/cancel', ({ params }) => {
          stopped.push(String(params.runId))
          return HttpResponse.json(runFixture({ status: 'cancelled' }))
        }),
      )
      const { user } = await renderWorkspace({
        repositories: [
          repositoryFixture({
            id: REPOSITORY.id,
            last_run: runFixture({
              id: 'run_live',
              status: 'running',
              repository_id: REPOSITORY.id,
            }),
          }),
        ],
      })
      const palette = await showPalette(user)

      await user.click(
        within(palette).getByRole('option', { name: /Stop scan/ }),
      )

      await waitFor(() => expect(stopped).toEqual(['run_live']))
    })

    it('offers neither on the landing page', async () => {
      serveRepositories([REPOSITORY])
      const { user } = await renderApp({ path: '/' })
      await screen.findByRole('heading', { level: 1 })

      const palette = await showPalette(user)

      expect(
        within(palette).queryByRole('option', { name: /Rescan repository/ }),
      ).toBeNull()
      expect(
        within(palette).queryByRole('option', { name: /Stop scan/ }),
      ).toBeNull()
    })
  })

  it('opens no details sheet, and writes nothing to the map’s view, until the saved view has been read', async () => {
    // a narrow screen draws the details as a sheet over the map: its links open the map's view
    setMediaFeatures({ width: 700 })
    let asked = false
    let answer: (response: Response) => void = () => {}
    server.use(
      getGetCodeMapMockHandler(codeMapFixture()),
      getListRunsMockHandler([]),
      http.get(
        '*/api/repositories/:repositoryId/code-map-view',
        () =>
          new Promise<Response>((resolve) => {
            asked = true
            answer = resolve
          }),
      ),
    )
    serveNodes([SHOP_NODE, CART_NODE])
    serveExcerpts([])
    const repository = indexedRepositoryFixture({
      id: REPOSITORY.id,
      name: REPOSITORY.name,
    })
    const { queryClient } = await renderWorkspace({
      path: `${PATH}?node=${encodeURIComponent(SHOP_CART)}`,
      repositories: [repository],
    })
    await waitFor(() => expect(asked).toBe(true))
    await waitFor(() =>
      expect(
        queryClient.getQueryState(getGetCodeMapQueryKey(TREE_ID))?.status,
      ).toBe('success'),
    )
    // everything else the page asks for has been answered: only the read is still out
    await waitFor(() => expect(queryClient.isFetching()).toBe(1))

    expect(screen.queryByRole('dialog')).toBeNull()
    expect(useCodeMapStore.getState().views[repository.id]).toBeUndefined()

    act(() => answer(new HttpResponse(null, { status: 204 })))
    expect(await screen.findByRole('dialog', { name: 'cart' })).toBeVisible()
  })

  it('keeps the saved layout and pins when a filter is tried in the header before the saved view is read', async () => {
    // The data-loss path: a filter chosen early wrote the view, `hydrate` then skipped the saved
    // one, and the next save overwrote the engine's copy.
    let answer: (response: Response) => void = () => {}
    let asked = false
    server.use(
      getGetCodeMapMockHandler(codeMapFixture()),
      getListRunsMockHandler([]),
      http.get(
        '*/api/repositories/:repositoryId/code-map-view',
        () =>
          new Promise<Response>((resolve) => {
            asked = true
            answer = resolve
          }),
      ),
    )
    const repository = indexedRepositoryFixture({
      id: REPOSITORY.id,
      name: REPOSITORY.name,
    })
    useCodeMapStore.setState({ views: {}, layouts: {} })
    const { user, queryClient } = await renderWorkspace({
      repositories: [repository],
    })
    await waitFor(() => expect(asked).toBe(true))
    await waitFor(() =>
      expect(
        queryClient.getQueryState(getGetCodeMapQueryKey(TREE_ID))?.status,
      ).toBe('success'),
    )

    // the header's menu: the Code layer, which holds the filters, is tried while the read is out
    await user.click(
      within(
        screen
          .getByRole('heading', { level: 1 })
          .closest('header') as HTMLElement,
      ).getByRole('button', { name: /^More for / }),
    )
    const code = await screen.findByRole('menuitem', { name: /^Code,/ })
    expect(code).toHaveAttribute('aria-disabled', 'true')
    await user.click(code)
    code.focus()
    await user.keyboard('{ArrowRight}')
    expect(screen.getAllByRole('menu')).toHaveLength(1)
    expect(useCodeMapStore.getState().views[repository.id]).toBeUndefined()

    // the saved view arrives: a layout with a pin, the standard library shown
    act(() =>
      answer(
        HttpResponse.json({
          version: 1,
          expanded: [SHOP_PACKAGE],
          showTests: false,
          hiddenKinds: [],
          positions: { [SHOP_PACKAGE]: [7, 9] },
          pins: { [SHOP_CART]: { parent: SHOP_PACKAGE, at: [12, 32] } },
          viewport: { x: -40, y: 12, zoom: 0.85 },
        }),
      ),
    )
    await screen.findByRole('tree', { name: 'Code map' })

    const state = useCodeMapStore.getState()
    expect(
      selectLayout(state, repository.id, 'code')?.positions.get(SHOP_PACKAGE),
    ).toEqual({ x: 7, y: 9 })
    expect(selectPins(state, repository.id, 'code').get(SHOP_CART)).toEqual({
      parent: SHOP_PACKAGE,
      position: { x: 12, y: 32 },
    })
    // and the filter the early click would have set is not on top of it
    expect(selectView(state, repository.id).hiddenKinds.has('stdlib')).toBe(
      false,
    )
  })

  it('reveals a deep-linked node once: not when the details change between card and sheet, nor for a later selection', async () => {
    // crossing 768px swaps the card for the sheet and back: the map stays, and must not ask to pan
    // to the node a second time
    useCodeMapStore.setState({ reveal: null, views: {}, layouts: {} })
    server.use(
      getGetCodeMapMockHandler(codeMapFixture()),
      getListRunsMockHandler([]),
    )
    serveNodes([SHOP_NODE, CART_NODE])
    serveExcerpts([])
    const asks = new Set<unknown>()
    const unsubscribe = useCodeMapStore.subscribe((state) => {
      if (state.reveal !== null) asks.add(state.reveal)
    })
    try {
      const repository = indexedRepositoryFixture({
        id: REPOSITORY.id,
        name: REPOSITORY.name,
      })
      const { queryClient } = await renderWorkspace({
        path: `${PATH}?node=${encodeURIComponent(SHOP_CART)}`,
        repositories: [repository],
      })
      await screen.findByRole('treeitem', { name: /^cart, module/ })
      await waitFor(() => expect(asks.size).toBe(1))

      act(() => setMediaFeatures({ width: 700 }))
      await screen.findByRole('dialog', { name: 'cart' })
      await settled(queryClient)

      act(() => setMediaFeatures({ width: 1440 }))
      await screen.findByRole('complementary', { name: 'cart' })
      await settled(queryClient)

      // and a later selection of the user's is no deep link: it asks for no pan either
      fireEvent.click(screen.getByRole('treeitem', { name: /^shop, package/ }))
      await screen.findByRole('complementary', { name: 'shop' })
      await settled(queryClient)

      expect(asks.size).toBe(1)
    } finally {
      unsubscribe()
    }
  })

  describe('with the code layer off', () => {
    // no canvas is mounted, so the details (the card is the canvas's own, the sheet is the page's)
    // have no map to describe
    async function renderDeepLink() {
      useCodeMapStore.setState({ reveal: null, views: {}, layouts: {} })
      useCodeMapStore.getState().setLayer(REPOSITORY.id, 'code', false)
      server.use(
        getGetCodeMapMockHandler(codeMapFixture()),
        getListRunsMockHandler([]),
      )
      serveNodes([SHOP_NODE, CART_NODE])
      serveExcerpts([])
      const repository = indexedRepositoryFixture({
        id: REPOSITORY.id,
        name: REPOSITORY.name,
      })
      return renderWorkspace({
        path: `${PATH}?node=${encodeURIComponent(SHOP_CART)}`,
        repositories: [repository],
      })
    }

    it('opens no details sheet for a ?node= link on a narrow screen, until Show code', async () => {
      setMediaFeatures({ width: 700 })
      const { queryClient } = await renderDeepLink()
      await settled(queryClient)

      expect(screen.getByText('Nothing is shown')).toBeVisible()
      expect(screen.queryByRole('dialog')).toBeNull()

      act(() =>
        useCodeMapStore.getState().setLayer(REPOSITORY.id, 'code', true),
      )

      expect(await screen.findByRole('dialog', { name: 'cart' })).toBeVisible()
    })

    it('keeps the deep link’s reveal waiting, and Show code answers it', async () => {
      const { queryClient } = await renderDeepLink()
      await settled(queryClient)
      await waitFor(() =>
        expect(useCodeMapStore.getState().reveal).toMatchObject({
          id: SHOP_CART,
        }),
      )

      act(() =>
        useCodeMapStore.getState().setLayer(REPOSITORY.id, 'code', true),
      )

      const cart = await screen.findByRole('treeitem', {
        name: /^cart, module/,
      })
      await waitFor(() => expect(cart).toHaveFocus())
      expect(useCodeMapStore.getState().reveal).toBeNull()
    })
  })

  describe('with a selection of the model and no model to draw', () => {
    // a component, and Not in the model, are nodes of the model: with no model drawn (the
    // repository has not been derived) there is no node for the details to describe, and the link
    // neither opens a card nor loses its selection
    async function renderModelLink(id: string) {
      useCodeMapStore.setState({ reveal: null, views: {}, layouts: {} })
      server.use(
        getGetCodeMapMockHandler(codeMapFixture()),
        getListRunsMockHandler([]),
      )
      serveNodes([SHOP_NODE, CART_NODE])
      serveExcerpts([])
      const repository = indexedRepositoryFixture({
        id: REPOSITORY.id,
        name: REPOSITORY.name,
      })
      return renderWorkspace({
        path: `${PATH}?node=${encodeURIComponent(id)}`,
        repositories: [repository],
      })
    }

    it.each(['model:component:api', 'model:unmapped'])(
      'opens no card for %s',
      async (id) => {
        const { queryClient, router } = await renderModelLink(id)
        await settled(queryClient)
        await screen.findByRole('tree', { name: 'Code map' })

        expect(screen.queryByRole('complementary')).toBeNull()
        expect(workspaceSearch(router)?.node).toBe(id)
      },
    )

    it.each(['model:component:api', 'model:unmapped'])(
      'opens no sheet for %s on a narrow screen',
      async (id) => {
        setMediaFeatures({ width: 700 })
        const { queryClient } = await renderModelLink(id)
        await settled(queryClient)
        await screen.findByRole('tree', { name: 'Code map', hidden: true })

        expect(screen.queryByRole('dialog')).toBeNull()
      },
    )
  })

  describe('with a derived model', () => {
    const COMPONENT = 'model:component:shop'

    /** An indexed repository whose map and model are served, with its workspace on screen. */
    async function renderDerived({
      node = null,
      code = true,
      model = shopModel(TREE_ID),
      repository = indexedRepositoryFixture({
        id: REPOSITORY.id,
        name: REPOSITORY.name,
      }),
    }: {
      node?: string | null
      code?: boolean
      model?: ReturnType<typeof shopModel>
      repository?: ReturnType<typeof indexedRepositoryFixture>
    } = {}) {
      useCodeMapStore.setState({ reveal: null, views: {}, layouts: {} })
      useCodeMapStore.getState().setLayer(REPOSITORY.id, 'code', code)
      server.use(
        getGetCodeMapMockHandler(codeMapFixture()),
        getGetModelMockHandler(model),
        getListRunsMockHandler([publishedDerive]),
      )
      serveNodes([SHOP_NODE, CART_NODE])
      serveExcerpts([])
      return renderWorkspace({
        path: node === null ? PATH : `${PATH}?node=${encodeURIComponent(node)}`,
        repositories: [repository],
      })
    }

    it('draws its outlines on the map', async () => {
      await renderDerived()

      const tree = await screen.findByRole('tree', { name: 'Code map' })

      expect(
        await within(tree).findByRole('treeitem', { name: /^Component shop,/ }),
      ).toBeVisible()
    })

    it('names the structural layer in the meta line and counts its components in the menu', async () => {
      const { user } = await renderDerived()
      await screen.findByRole('treeitem', { name: /^Component shop,/ })
      const header = within(
        screen
          .getByRole('heading', { level: 1 })
          .closest('header') as HTMLElement,
      )

      expect(await header.findByText('Components')).toBeVisible()
      await user.click(header.getByRole('button', { name: /^More for / }))
      expect(
        await screen.findByRole('menuitem', {
          name: 'Structural model · Components, 1 component, shown',
        }),
      ).toBeVisible()
    })

    it('draws the code alone while the model is still being read', async () => {
      useCodeMapStore.setState({ reveal: null, views: {}, layouts: {} })
      server.use(
        getGetCodeMapMockHandler(codeMapFixture()),
        http.get(
          '*/api/repositories/:repositoryId/model',
          () => new Promise<Response>(() => {}),
        ),
        getListRunsMockHandler([]),
      )
      await renderWorkspace({
        repositories: [
          indexedRepositoryFixture({
            id: REPOSITORY.id,
            name: REPOSITORY.name,
          }),
        ],
      })

      const tree = await screen.findByRole('tree', { name: 'Code map' })

      expect(
        await within(tree).findByRole('treeitem', { name: /^shop, package/ }),
      ).toBeVisible()
      expect(
        within(tree).queryByRole('treeitem', { name: /^Component/ }),
      ).toBeNull()
    })

    it('opens a component’s card from a ?node= link, with Code on', async () => {
      await renderDerived({ node: COMPONENT })

      const card = await screen.findByRole('complementary', { name: 'shop' })

      expect(within(card).getByText('Component')).toBeVisible()
    })

    it('opens a component’s card with Code off, which shows the components alone', async () => {
      await renderDerived({ node: COMPONENT, code: false })

      const card = await screen.findByRole('complementary', { name: 'shop' })

      expect(within(card).getByText('Component')).toBeVisible()
      // the model is the only thing on the map: its components, and no code node
      const tree = screen.getByRole('tree', { name: 'Code map' })
      expect(
        await within(tree).findByRole('treeitem', { name: /^Component shop,/ }),
      ).toBeVisible()
      expect(
        within(tree).queryByRole('treeitem', { name: /^cart, module/ }),
      ).toBeNull()
    })

    it('gives focus back to the map when a component’s card closes, with Code off', async () => {
      const { user } = await renderDerived({ node: COMPONENT, code: false })
      const card = await screen.findByRole('complementary', { name: 'shop' })

      await user.click(
        within(card).getByRole('button', { name: 'Close details' }),
      )

      await waitFor(() =>
        expect(screen.queryByRole('complementary')).toBeNull(),
      )
      await waitFor(() =>
        expect(
          screen.getByRole('treeitem', { name: /^Component shop,/ }),
        ).toHaveFocus(),
      )
    })

    it('opens a component’s sheet on a narrow screen, with Code off', async () => {
      setMediaFeatures({ width: 700 })
      await renderDerived({ node: COMPONENT, code: false })

      expect(await screen.findByRole('dialog', { name: 'shop' })).toBeVisible()
    })

    it('says derived <time> ago and opens the run record in the card', async () => {
      const { user, router } = await renderDerived({
        model: {
          ...shopModel(TREE_ID),
          derived_at: new Date(Date.now() - 3 * 60_000).toISOString(),
        },
      })
      await screen.findByRole('treeitem', { name: /^Component shop,/ })

      await user.click(
        await screen.findByRole('button', { name: 'derived 3 minutes ago' }),
      )

      const card = await screen.findByRole('complementary', {
        name: 'Derive models',
      })
      expect(await within(card).findByText('No AI used')).toBeVisible()
      expect(workspaceSearch(router)?.node).toBe('model:run:run-1')
    })
  })

  describe('the header strip and the map, in the page', () => {
    /** A repository whose map is served, with its workspace on screen. */
    async function renderIndexed() {
      useCodeMapStore.setState({ reveal: null, views: {}, layouts: {} })
      server.use(
        getGetCodeMapMockHandler(codeMapFixture()),
        getListRunsMockHandler([]),
      )
      const repository = indexedRepositoryFixture({
        id: REPOSITORY.id,
        name: REPOSITORY.name,
      })
      const view = await renderWorkspace({ repositories: [repository] })
      const tree = await screen.findByRole('tree', { name: 'Code map' })
      const nodes = await within(tree).findAllByRole('treeitem')
      return { ...view, tree, nodes }
    }

    it('has no search to open on slash from a node: the key stays on the node', async () => {
      const { user, nodes } = await renderIndexed()
      const node = nodes[0] as HTMLElement
      act(() => node.focus())

      await user.keyboard('/')

      expect(screen.queryByRole('combobox')).toBeNull()
      expect(node).toHaveFocus()
    })

    it('resets the map the header’s menu asks for: the canvas answers the ask', async () => {
      const asks: unknown[] = []
      const unsubscribe = useCodeMapStore.subscribe((state) => {
        if (state.resetRequest !== null) asks.push(state.resetRequest)
      })
      try {
        const { user } = await renderIndexed()
        // the keyboard opens the menu
        const more = within(
          screen
            .getByRole('heading', { level: 1 })
            .closest('header') as HTMLElement,
        ).getByRole('button', { name: /^More for / })
        act(() => more.focus())
        await user.keyboard('{Enter}')
        fireEvent.click(
          await screen.findByRole('menuitem', { name: 'Reset layout' }),
        )

        await waitFor(() => expect(asks).toHaveLength(1))
        await waitFor(() =>
          expect(useCodeMapStore.getState().resetRequest).toBeNull(),
        )
      } finally {
        unsubscribe()
      }
    })

    describe('while the layout is reset', () => {
      /** The synchronous engine, except that once armed it holds every layout until the test lands
       * it or fails it. */
      function reluctantEngine() {
        const real = createSyncLayout()
        let armed = false
        let release = () => {}
        let fail = () => {}
        const engine: LayoutEngine = {
          layout: async (input) => {
            const result = await real.layout(input)
            if (!armed) return result
            return new Promise((resolve, reject) => {
              release = () => resolve(result)
              fail = () => reject(new Error('the worker died'))
            })
          },
          dispose: () => {},
        }
        return {
          engine,
          arm: () => {
            armed = true
          },
          land: () => {
            armed = false
            act(() => release())
          },
          failNow: () => {
            armed = false
            act(() => fail())
          },
        }
      }

      async function renderReluctant() {
        useCodeMapStore.setState({ reveal: null, views: {}, layouts: {} })
        server.use(
          getGetCodeMapMockHandler(codeMapFixture()),
          getListRunsMockHandler([]),
        )
        const repository = indexedRepositoryFixture({
          id: REPOSITORY.id,
          name: REPOSITORY.name,
        })
        serveRepositories([repository])
        const reluctant = reluctantEngine()
        const view = await renderApp({ path: PATH, engine: reluctant.engine })
        await screen.findByRole('heading', { level: 1 })
        const tree = await screen.findByRole('tree', { name: 'Code map' })
        await within(tree).findAllByRole('treeitem')
        reluctant.arm()
        const banner = within(screen.getByRole('banner'))
        return { ...view, ...reluctant, banner }
      }

      async function chooseResetLayout(
        user: ReturnType<typeof userEvent.setup>,
      ) {
        const more = within(screen.getByRole('banner')).getByRole('button', {
          name: /^More for /,
        })
        await user.click(more)
        await user.click(
          await screen.findByRole('menuitem', { name: 'Reset layout' }),
        )
      }
      const words = (banner: ReturnType<typeof within>) =>
        banner.queryByText('Resetting layout…', { ignore: VISUALLY_HIDDEN })

      it('says so in the header from the moment Reset layout is chosen until the layout lands', async () => {
        const { user, banner, land } = await renderReluctant()
        expect(words(banner)).toBeNull()

        await chooseResetLayout(user)

        // the menu has closed; the line is what says the layout is being redrawn
        expect(screen.queryByRole('menu')).toBeNull()
        expect(
          await banner.findByText('Resetting layout…', {
            ignore: VISUALLY_HIDDEN,
          }),
        ).toBeVisible()
        expect(banner.getByRole('status')).toHaveTextContent(
          'Resetting layout…',
        )

        land()
        await waitFor(() => expect(words(banner)).toBeNull())
        expect(banner.getByRole('status')).toBeEmptyDOMElement()
      })

      it('shows the state in the menu when it is opened again, and cannot be asked again', async () => {
        const { user, land } = await renderReluctant()
        await chooseResetLayout(user)

        await user.click(
          within(screen.getByRole('banner')).getByRole('button', {
            name: /^More for /,
          }),
        )
        const busy = await screen.findByRole('menuitem', {
          name: 'Resetting layout…',
        })

        expect(busy).toHaveAttribute('aria-disabled', 'true')
        land()
      })

      it('clears the state when the layout fails, and the pane says so', async () => {
        const { user, banner, failNow } = await renderReluctant()
        await chooseResetLayout(user)
        // it has begun, and stays so until the layout answers
        expect(
          await banner.findByText('Resetting layout…', {
            ignore: VISUALLY_HIDDEN,
          }),
        ).toBeVisible()

        failNow()

        expect(await screen.findByRole('alert')).toHaveTextContent(
          'The code map could not be redrawn',
        )
        await waitFor(() => expect(words(banner)).toBeNull())
      })
    })
  })

  it('keeps a long repository name whole in the breadcrumb title', async () => {
    const longName = 'r'.repeat(120)
    const long = repositoryFixture({ id: 'repo_long', name: longName })
    await renderWorkspace({
      path: '/repos/repo_long',
      repositories: [long],
    })
    const crumbs = screen.getByRole('navigation', { name: 'breadcrumb' })
    expect(within(crumbs).getByText(longName)).toHaveAttribute(
      'title',
      longName,
    )
  })
})
