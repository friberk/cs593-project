import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { getListRunsMockHandler } from '@/shared/api/generated/endpoints/runs/runs.msw'
import { getGetCodeMapMockHandler } from '@/shared/api/generated/endpoints/trees/trees.msw'
import { searchForRepository } from '@/shared/routing/searchForRepository'
import { SHOP_NODE, serveNodes } from '@/test/codeNodes'
import { setMediaFeatures } from '@/test/matchMedia'
import { server } from '@/test/msw/server'
import { renderApp, workspaceSearch } from '@/test/renderApp'
import {
  codeMapFixture,
  indexedRepositoryFixture,
  repositoryFixture,
  SHOP_PACKAGE,
  serveRepositories,
} from '@/test/repositories'

// The workspace route shows a repository the engine knows.
const PYTHON_DDD = repositoryFixture({
  id: 'repo_python_ddd',
  name: 'python-ddd',
})
const PATH = `/repos/${PYTHON_DDD.id}`

describe('routes', () => {
  it('shows the landing page at the landing route', async () => {
    await renderApp()
    expect(
      await screen.findByRole('heading', {
        level: 1,
        name: 'Add a repository to get started',
      }),
    ).toBeInTheDocument()
  })

  it('shows the repository name in the workspace route', async () => {
    serveRepositories([PYTHON_DDD])
    await renderApp({ path: PATH })
    expect(
      await screen.findByRole('heading', { level: 1, name: 'python-ddd' }),
    ).toBeInTheDocument()
  })

  it('an old inspector=run link opens the workspace and drops the param', async () => {
    serveRepositories([PYTHON_DDD])
    const { router } = await renderApp({ path: `${PATH}?inspector=run` })
    expect(
      await screen.findByRole('heading', { level: 1, name: 'python-ddd' }),
    ).toBeInTheDocument()
    expect(router.state.location.search).toEqual({})
    expect(workspaceSearch(router)).toEqual({ level: 'module' })
  })

  it('shows the not-found view with a way home', async () => {
    await renderApp({ path: '/no/such/page' })
    expect(
      await screen.findByRole('heading', { name: 'Page not found' }),
    ).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Go to home' })).toHaveAttribute(
      'href',
      '/',
    )
  })

  it('moving to another repository closes the details sheet', async () => {
    setMediaFeatures({ width: 390 })
    serveRepositories([
      indexedRepositoryFixture({ id: 'a', name: 'a' }),
      indexedRepositoryFixture({ id: 'b', name: 'b' }),
    ])
    serveNodes([SHOP_NODE])
    server.use(
      getGetCodeMapMockHandler(codeMapFixture()),
      getListRunsMockHandler([]),
    )
    const { router } = await renderApp({
      path: `/repos/a?node=${encodeURIComponent(SHOP_PACKAGE)}`,
    })
    await screen.findByRole('dialog', { name: 'shop' })

    // every link to another repository builds its search with `searchForRepository`, which drops
    // the selection that was meant for this one
    await act(() =>
      router.navigate({
        to: '/repos/$repoId',
        params: { repoId: 'b' },
        search: (prev) => searchForRepository(prev, false),
      }),
    )

    expect(router.state.location.pathname).toBe('/repos/b')
    expect(workspaceSearch(router)?.node).toBeUndefined()
    await waitFor(() =>
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument(),
    )
    expect(
      await screen.findByRole('heading', { level: 1, name: 'b' }),
    ).toBeInTheDocument()
  })

  describe('the code map in the URL', () => {
    const SHOP = indexedRepositoryFixture({ id: 'shop_repo', name: 'shop' })
    const OTHER = indexedRepositoryFixture({ id: 'other_repo', name: 'other' })

    function serveShops() {
      serveRepositories([SHOP, OTHER])
      serveNodes([SHOP_NODE])
      server.use(
        getGetCodeMapMockHandler(codeMapFixture()),
        getListRunsMockHandler([]),
      )
    }

    it('selects the node in the URL', async () => {
      serveShops()
      const { router } = await renderApp({ path: '/repos/shop_repo' })
      const tree = await screen.findByRole('tree', { name: 'Code map' })

      fireEvent.click(
        await within(tree).findByRole('treeitem', { name: /^shop, package/ }),
      )

      await waitFor(() =>
        expect(workspaceSearch(router)?.node).toBe(SHOP_PACKAGE),
      )
      expect(router.state.location.search).toEqual({ node: SHOP_PACKAGE })
    })

    it('keeps the level in the URL', async () => {
      serveShops()
      const { router } = await renderApp({ path: '/repos/shop_repo' })
      // the level is in the header's "…" menu (the sidebar's rows have menus of their own)
      const header = (await screen.findByRole('heading', { level: 1 })).closest(
        'header',
      ) as HTMLElement
      fireEvent.click(
        await within(header).findByRole('button', { name: /^More for / }),
      )
      // the level is under Code ›, which opens with → once the saved view is read
      const code = await screen.findByRole('menuitem', { name: /^Code,/ })
      await waitFor(() =>
        expect(code).not.toHaveAttribute('aria-disabled', 'true'),
      )
      code.focus()
      fireEvent.keyDown(code, { key: 'ArrowRight' })
      fireEvent.click(
        await screen.findByRole('menuitemradio', { name: /^Packages/ }),
      )

      await waitFor(() =>
        expect(workspaceSearch(router)?.level).toBe('package'),
      )
      expect(router.state.location.search).toEqual({ level: 'package' })
    })

    it('strips the defaults', async () => {
      serveShops()
      const { router } = await renderApp({
        path: '/repos/shop_repo?level=module',
      })

      expect(router.state.location.search).toEqual({})
      expect(workspaceSearch(router)).toEqual({ level: 'module' })
    })

    it('keeps node and level within the repository', async () => {
      serveShops()
      const { router } = await renderApp({
        path: '/repos/shop_repo?level=package',
      })
      const tree = await screen.findByRole('tree', { name: 'Code map' })

      fireEvent.click(
        await within(tree).findByRole('treeitem', { name: /^shop, package/ }),
      )

      await waitFor(() =>
        expect(workspaceSearch(router)?.node).toBe(SHOP_PACKAGE),
      )
      expect(router.state.location.search).toEqual({
        node: SHOP_PACKAGE,
        level: 'package',
      })
    })

    it('drops node and level when another repository opens', async () => {
      serveShops()
      const { router, user } = await renderApp({
        path: `/repos/shop_repo?node=${encodeURIComponent(SHOP_PACKAGE)}&level=package`,
      })
      await screen.findByRole('tree', { name: 'Code map' })

      await user.click(await screen.findByRole('link', { name: /other/ }))

      await waitFor(() =>
        expect(router.state.location.pathname).toBe('/repos/other_repo'),
      )
      expect(router.state.location.search).toEqual({})
    })
  })
})
