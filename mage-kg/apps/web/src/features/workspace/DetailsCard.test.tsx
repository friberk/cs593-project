import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useCodeMapStore } from '@/features/code-map/useCodeMapStore'
import { getListRunsMockHandler } from '@/shared/api/generated/endpoints/runs/runs.msw'
import { getGetCodeMapMockHandler } from '@/shared/api/generated/endpoints/trees/trees.msw'
import {
  CART_NODE,
  JSON_NODE,
  SHOP_NODE,
  serveExcerpts,
  serveNodes,
} from '@/test/codeNodes'
import { setMediaFeatures } from '@/test/matchMedia'
import { server } from '@/test/msw/server'
import { renderApp, workspaceSearch } from '@/test/renderApp'
import {
  codeMapFixture,
  indexedRepositoryFixture,
  SHOP_CART,
  SHOP_PACKAGE,
  serveRepositories,
} from '@/test/repositories'

/** The workspace of the `shop` repository, with a node selected in the URL when `id` is given. */
async function openNode(id: string | null) {
  serveRepositories([indexedRepositoryFixture({ id: 'shop', name: 'shop' })])
  server.use(
    getGetCodeMapMockHandler(codeMapFixture()),
    getListRunsMockHandler([]),
  )
  serveNodes([SHOP_NODE, CART_NODE, JSON_NODE])
  serveExcerpts([])
  const view = await renderApp({
    path: `/repos/shop${id === null ? '' : `?node=${encodeURIComponent(id)}`}`,
  })
  // behind a modal sheet the map is hidden from the accessibility tree, and still there
  await screen.findByRole('tree', { name: 'Code map', hidden: true })
  return view
}

/** The card: an aside named by its heading, which is the node's name once the node has loaded. */
const card = (name: string | RegExp) =>
  screen.findByRole('complementary', { name })

afterEach(() => {
  vi.restoreAllMocks()
})

describe('the details card', () => {
  it('opens when a node is selected', async () => {
    const { router } = await openNode(null)
    expect(screen.queryByRole('complementary')).toBeNull()

    fireEvent.click(
      await screen.findByRole('treeitem', { name: /^shop, package/ }),
    )

    expect(await card('shop')).toBeVisible()
    expect(workspaceSearch(router)?.node).toBe(SHOP_PACKAGE)
  })

  it('stays closed while nothing is selected, so there is no empty card', async () => {
    await openNode(null)
    expect(screen.queryByRole('complementary')).toBeNull()
    expect(screen.queryByText('Nothing selected')).toBeNull()
  })

  it('shows the sections the brief lays out: the head, then Contents in one scroll', async () => {
    await openNode(SHOP_PACKAGE)

    const panel = await card('shop')
    // the head: the name is the heading, with the kind beside it and the close button at its end
    const head = within(panel).getByRole('heading', { level: 2, name: 'shop' })
    expect(within(panel).getByText('Package')).toBeVisible()
    expect(
      within(panel).getByRole('button', { name: 'Close details' }),
    ).toBeVisible()
    // the body: the path with Copy, then the sections, which are not tabs
    expect(
      within(panel).getByRole('button', { name: 'Copy path' }),
    ).toBeVisible()
    expect(
      await within(panel).findByRole('region', { name: 'Contents' }),
    ).toBeVisible()
    expect(within(panel).queryByRole('tablist')).toBeNull()
    // the name is the head's alone: the body does not say it again
    expect(within(panel).getAllByRole('heading', { level: 2 })).toEqual([head])
  })

  it('does not repeat a top-level package’s name as its qualified name', async () => {
    await openNode(SHOP_PACKAGE)

    const panel = await card('shop')
    await within(panel).findByRole('region', { name: 'Contents' })
    // `shop` is the path; its qualified name is the same word as its name, so it is not written
    expect(within(panel).getAllByText('shop', { selector: 'p' })).toHaveLength(
      1,
    )
  })

  it('writes a module’s qualified name, which is longer than its name', async () => {
    await openNode(SHOP_CART)

    const panel = await card('cart')
    expect(await within(panel).findByText('shop.cart')).toBeVisible()
  })

  it('closes from the close button', async () => {
    const { user, router } = await openNode(SHOP_PACKAGE)
    const panel = await card('shop')

    await user.click(
      within(panel).getByRole('button', { name: 'Close details' }),
    )

    await waitFor(() => expect(screen.queryByRole('complementary')).toBeNull())
    expect(workspaceSearch(router)?.node).toBeUndefined()
  })

  it('closing the card with Escape gives focus back to the selected node', async () => {
    const { user, router } = await openNode(SHOP_CART)
    const panel = await card('cart')
    const close = within(panel).getByRole('button', { name: 'Close details' })
    act(() => close.focus())

    await user.keyboard('{Escape}')

    await waitFor(() => expect(screen.queryByRole('complementary')).toBeNull())
    expect(workspaceSearch(router)?.node).toBeUndefined()
    expect(
      screen.getByRole('treeitem', { name: /^cart, module/ }),
    ).toHaveFocus()
  })

  it('gives focus back to the selected node when the close button closes it', async () => {
    const { user } = await openNode(SHOP_CART)
    const panel = await card('cart')

    await user.click(
      within(panel).getByRole('button', { name: 'Close details' }),
    )

    await waitFor(() =>
      expect(
        screen.getByRole('treeitem', { name: /^cart, module/ }),
      ).toHaveFocus(),
    )
  })

  it('gives focus to the map’s tab stop when the selected node is not drawn', async () => {
    const { user } = await openNode(SHOP_CART)
    const panel = await card('cart')
    // The deep link's reveal gives `cart` focus once the map has settled, and it may take focus
    // from any node of the tree: wait for it, or on a busy machine it lands after the focus moved
    // to `shop` below and ArrowLeft closes nothing.
    await waitFor(() =>
      expect(
        screen.getByRole('treeitem', { name: /^cart, module/ }),
      ).toHaveFocus(),
    )
    // closing `shop` takes `cart` off the map; the selection, and so the card, stay
    const shop = await screen.findByRole('treeitem', { name: /^shop, package/ })
    act(() => shop.focus())
    await user.keyboard('{ArrowLeft}')
    await waitFor(() =>
      expect(
        screen.queryByRole('treeitem', { name: /^cart, module/ }),
      ).toBeNull(),
    )
    expect(panel).toBeVisible()

    await user.click(
      within(panel).getByRole('button', { name: 'Close details' }),
    )

    await waitFor(() => expect(screen.queryByRole('complementary')).toBeNull())
    // not the page: the keyboard stays in the map, on its one tab stop
    await waitFor(() =>
      expect(
        document.querySelector('[role="treeitem"][tabindex="0"]'),
      ).toHaveFocus(),
    )
  })

  it('closes on a pane click', async () => {
    const { router } = await openNode(SHOP_PACKAGE)
    await card('shop')

    fireEvent.click(document.querySelector('.react-flow__pane') as Element)

    await waitFor(() => expect(screen.queryByRole('complementary')).toBeNull())
    expect(workspaceSearch(router)?.node).toBeUndefined()
  })

  it('opens the next node in the same card when the selection moves', async () => {
    const { router } = await openNode(SHOP_PACKAGE)
    await card('shop')

    fireEvent.click(
      await screen.findByRole('treeitem', { name: /^cart, module/ }),
    )

    expect(await card('cart')).toBeVisible()
    expect(screen.getAllByRole('complementary')).toHaveLength(1)
    expect(workspaceSearch(router)?.node).toBe(SHOP_CART)
  })

  it('takes no focus when it opens: the node keeps it and the card is the next tab stop', async () => {
    const { user } = await openNode(null)
    const node = await screen.findByRole('treeitem', { name: /^shop, package/ })
    act(() => node.focus())

    await user.keyboard('{Enter}')

    const panel = await card('shop')
    expect(panel).not.toContainElement(document.activeElement as HTMLElement)
    expect(node).toHaveFocus()
  })
})

describe('without a map to describe the node', () => {
  it('opens no sheet, below 768px, since the pane says what the map is in', async () => {
    setMediaFeatures({ width: 700 })
    serveRepositories([
      indexedRepositoryFixture({
        id: 'shop',
        name: 'shop',
        index: { ready: null, last_failure: null },
      }),
    ])
    server.use(getListRunsMockHandler([]))
    serveNodes([SHOP_NODE])
    await renderApp({
      path: `/repos/shop?node=${encodeURIComponent(SHOP_CART)}`,
    })

    expect(await screen.findByText('Indexing…')).toBeVisible()
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})

describe('below 768px', () => {
  it('uses the sheet below 768px', async () => {
    setMediaFeatures({ width: 700 })
    await openNode(SHOP_PACKAGE)

    const sheet = await screen.findByRole('dialog', { name: 'shop' })
    expect(
      await within(sheet).findByRole('region', { name: 'Contents' }),
    ).toBeVisible()
    // the card is not rendered
    expect(screen.queryByRole('complementary')).toBeNull()
  })

  it('has no sheet while nothing is selected', async () => {
    setMediaFeatures({ width: 700 })
    await openNode(null)
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('closes the sheet with Escape, clears the selection and gives focus back to the node', async () => {
    setMediaFeatures({ width: 700 })
    const { user, router } = await openNode(SHOP_CART)
    await screen.findByRole('dialog', { name: 'cart' })

    await user.keyboard('{Escape}')

    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(workspaceSearch(router)?.node).toBeUndefined()
    await waitFor(() =>
      expect(
        screen.getByRole('treeitem', { name: /^cart, module/ }),
      ).toHaveFocus(),
    )
  })

  it('gives focus to the map’s tab stop when the selected node is not drawn', async () => {
    setMediaFeatures({ width: 700 })
    const { user, router } = await openNode(SHOP_CART)
    const sheet = await screen.findByRole('dialog', { name: 'cart' })
    // closing `shop` takes `cart` off the map; the selection, and so the sheet, stay
    act(() => useCodeMapStore.getState().toggle('shop', SHOP_PACKAGE))
    await waitFor(() =>
      expect(
        screen.queryByRole('treeitem', { name: /^cart, module/, hidden: true }),
      ).toBeNull(),
    )

    await user.click(
      within(sheet).getByRole('button', { name: 'Close details' }),
    )

    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(workspaceSearch(router)?.node).toBeUndefined()
    // not the page: the keyboard stays in the map, on its one tab stop
    await waitFor(() =>
      expect(
        document.querySelector('[role="treeitem"][tabindex="0"]'),
      ).toHaveFocus(),
    )
  })

  it('changes between the sheet and the card when the window is resized', async () => {
    const { router } = await openNode(SHOP_PACKAGE)
    await card('shop')

    act(() => setMediaFeatures({ width: 700 }))
    expect(await screen.findByRole('dialog', { name: 'shop' })).toBeVisible()
    expect(screen.queryByRole('complementary')).toBeNull()

    act(() => setMediaFeatures({ width: 1440 }))
    expect(await card('shop')).toBeVisible()
    expect(workspaceSearch(router)?.node).toBe(SHOP_PACKAGE)
  })
})
