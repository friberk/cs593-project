import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { HttpResponse, http } from 'msw'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useCodeMapStore } from '@/features/code-map/useCodeMapStore'
import { getListRunsMockHandler } from '@/shared/api/generated/endpoints/runs/runs.msw'
import {
  getGetCodeExcerptMockHandler404,
  getGetCodeMapMockHandler,
} from '@/shared/api/generated/endpoints/trees/trees.msw'
import {
  CART_CLASS,
  CART_NODE,
  CART_SUMMARY,
  excerptFixture,
  JSON_NODE,
  JSON_SUMMARY,
  nodeFixture,
  ORDER_SUMMARY,
  SHOP_NODE,
  serveExcerpts,
  serveNodes,
  summaryFixture,
} from '@/test/codeNodes'
import { server } from '@/test/msw/server'
import { renderApp, workspaceSearch } from '@/test/renderApp'
import {
  codeMapFixture,
  indexedRepositoryFixture,
  JSON_EXTERNAL,
  problemFixture,
  SHOP_CART,
  SHOP_HOLDINGS,
  SHOP_ORDER,
  SHOP_PACKAGE,
  serveRepositories,
  treeFixture,
} from '@/test/repositories'

const NODES = [SHOP_NODE, CART_NODE, JSON_NODE]

/** The workspace of the `shop` repository with a node selected in the URL. */
async function openNode(
  id: string | null,
  {
    repository = indexedRepositoryFixture({ id: 'shop', name: 'shop' }),
    nodes = NODES,
    map = codeMapFixture(),
    level,
  }: {
    repository?: ReturnType<typeof indexedRepositoryFixture>
    nodes?: typeof NODES
    map?: ReturnType<typeof codeMapFixture>
    level?: 'package'
  } = {},
) {
  serveRepositories([repository])
  server.use(getGetCodeMapMockHandler(map), getListRunsMockHandler([]))
  serveNodes(nodes)
  serveExcerpts([])
  const params = [
    ...(id === null ? [] : [`node=${encodeURIComponent(id)}`]),
    ...(level === undefined ? [] : [`level=${level}`]),
  ]
  return renderApp({
    path: `/repos/shop${params.length === 0 ? '' : `?${params.join('&')}`}`,
  })
}

// the details card: the one aside of the workspace, named by the node it describes
const detailsCard = () => screen.findByRole('complementary')
const section = async (name: string) =>
  within(await detailsCard()).findByRole('region', { name })

afterEach(() => {
  vi.restoreAllMocks()
})

describe('the details card’s body', () => {
  it('shows a package’s kind, path, counts and children', async () => {
    await openNode(SHOP_PACKAGE)

    const panel = await detailsCard()
    // the name and the kind are the card's head; the body starts at the path
    expect(
      await within(panel).findByRole('heading', { level: 2, name: 'shop' }),
    ).toBeVisible()
    expect(within(panel).getByText('Package')).toBeVisible()
    // the qualified name of a top-level package is its name, which is not written twice: the path
    // is the only line
    expect(within(panel).getAllByText('shop', { selector: 'p' })).toHaveLength(
      1,
    )
    expect(
      within(panel).getByRole('button', { name: 'Copy path' }),
    ).toBeVisible()
    // what the map counts below it, in the words of the canvas's tooltip for the same package
    expect(within(panel).getByText(SHOP_HOLDINGS)).toBeVisible()

    const contents = await section('Contents')
    const cart = within(contents).getByRole('link', { name: 'cart, module' })
    expect(cart).toHaveAttribute('href', expect.stringContaining('node='))
    expect(
      within(contents).getByRole('link', { name: 'order, module' }),
    ).toBeVisible()
  })

  /** The shop package, open, with a namespace package of three modules in it. */
  async function openShopWithModels() {
    const models = nodeFixture({
      id: 'py:pkg:shop.models',
      kind: 'package',
      language_kind: 'namespace package',
      name: 'models',
      parent: SHOP_PACKAGE,
    })
    const summary = summaryFixture({
      id: models.id,
      kind: 'package',
      language_kind: 'namespace package',
      name: 'models',
      parent: SHOP_PACKAGE,
    })
    const map = codeMapFixture()
    await openNode(SHOP_PACKAGE, {
      nodes: [{ ...SHOP_NODE, children: [CART_SUMMARY, summary] }, models],
      map: {
        ...map,
        nodes: [
          ...map.nodes,
          {
            id: models.id,
            kind: 'package',
            name: 'models',
            parent: SHOP_PACKAGE,
            language: 'python',
            language_kind: 'namespace package',
            path: 'shop/models',
            roles: [],
            counts: { modules: 3, classes: 0, functions: 0 },
          },
        ],
      },
    })
  }

  it('names a package’s Contents rows by their name and module count first, as the row reads', async () => {
    await openShopWithModels()

    const contents = await section('Contents')
    const row = within(contents).getByRole('link', {
      name: 'models, 3 modules, namespace package',
    })

    // the row reads `models 3`: its name holds those words, in that order (WCAG 2.5.3)
    expect(row.textContent).toContain('models 3')
  })

  it('sets a Contents row’s module count in Geist with tabular figures: a count is not code', async () => {
    await openShopWithModels()

    const row = within(await section('Contents')).getByRole('link', {
      name: 'models, 3 modules, namespace package',
    })

    const count = within(row).getByText('3')
    expect(count).toHaveClass('font-sans', 'tabular-nums')
    expect(count).not.toHaveClass('font-mono')
  })

  describe('the counts of what a node defines', () => {
    const SHOP_CLASS = summaryFixture({
      id: 'py:cls:shop:Shop',
      kind: 'class',
      language_kind: 'class',
      name: 'Shop',
      parent: SHOP_PACKAGE,
      path: 'shop/__init__.py',
      span: { start_line: 3, end_line: 9 },
    })
    const SHOP_HELPER = summaryFixture({
      id: 'py:fn:shop:helper',
      kind: 'function',
      language_kind: 'function',
      name: 'helper',
      parent: SHOP_PACKAGE,
      path: 'shop/__init__.py',
      span: { start_line: 11, end_line: 12 },
    })
    const SHOP_METHOD = summaryFixture({
      id: 'py:fn:shop:Shop.open',
      kind: 'function',
      language_kind: 'method',
      name: 'open',
      parent: SHOP_CLASS.id,
      path: 'shop/__init__.py',
      span: { start_line: 5, end_line: 6 },
    })
    it('says in a package’s header what the map counts below it, as the canvas’s tooltip does', async () => {
      await openNode(SHOP_PACKAGE, {
        nodes: [
          {
            ...SHOP_NODE,
            definitions: [SHOP_CLASS, SHOP_METHOD, SHOP_HELPER],
          },
        ],
      })

      const panel = await detailsCard()

      // its own file defines 1 class and 2 functions, which is not what the header counts: it
      // counts everything below the package, as the tooltip does
      expect(await within(panel).findByText(SHOP_HOLDINGS)).toBeVisible()
    })

    it('lists a package’s own definitions under the file they are in, counted as its own', async () => {
      await openNode(SHOP_PACKAGE, {
        nodes: [
          {
            ...SHOP_NODE,
            definitions: [SHOP_CLASS, SHOP_METHOD, SHOP_HELPER],
          },
        ],
      })

      const own = await section('Defined in __init__.py')

      // 1 class and 2 functions (a method is a function): the 3 rows the section counts
      expect(
        within(own).getByRole('heading', { level: 3 }).nextElementSibling,
      ).toHaveTextContent('3')
      expect(
        within(await detailsCard()).queryByRole('region', {
          name: 'Classes and functions',
        }),
      ).toBeNull()
    })

    it('leaves out the section of a package whose file defines nothing, though the map counts functions below it', async () => {
      await openNode(SHOP_PACKAGE)

      const panel = await detailsCard()

      expect(await within(panel).findByText(SHOP_HOLDINGS)).toBeVisible()
      expect(
        within(panel).queryByRole('region', { name: 'Classes and functions' }),
      ).toBeNull()
      expect(
        within(panel).queryByRole('region', { name: 'Defined in __init__.py' }),
      ).toBeNull()
    })

    it('leave no empty Classes and functions section for a module with no definitions', async () => {
      await openNode(SHOP_ORDER, {
        nodes: [
          nodeFixture({
            id: SHOP_ORDER,
            name: 'order',
            parent: SHOP_PACKAGE,
            path: 'shop/order.py',
            file: 'shop/order.py',
            content_hash: 'def',
          }),
        ],
      })

      const panel = await detailsCard()
      expect(
        await within(panel).findByText('No classes or functions'),
      ).toBeVisible()
      expect(
        within(panel).queryByRole('region', { name: 'Classes and functions' }),
      ).toBeNull()
      // its source is still there to open, with no heading over its one row (which says the same)
      const source = within(panel).getByRole('region', { name: 'Source' })
      expect(
        within(source).getByRole('button', { name: 'Source' }),
      ).toBeVisible()
      expect(within(source).queryByRole('heading')).toBeNull()
      expect(
        within(panel).queryByRole('heading', { name: 'Source' }),
      ).toBeNull()
    })

    it('keeps the heading over a list of definitions, which is more than one row', async () => {
      await openNode(SHOP_CART)

      const definitions = await section('Classes and functions')

      expect(
        within(definitions).getByRole('heading', {
          name: 'Classes and functions',
        }),
      ).toBeVisible()
    })
  })

  describe('a row whose other end is test code', () => {
    // test code is hidden on the map (a hidden end), but the details card lists what imports a node
    const TEST_CART = summaryFixture({
      id: 'py:mod:test_cart',
      name: 'test_cart',
      path: 'tests/test_cart.py',
      roles: ['test'],
    })
    const withTestImporter = () => {
      const map = codeMapFixture()
      return {
        ...map,
        nodes: [
          ...map.nodes,
          {
            id: TEST_CART.id,
            kind: 'module' as const,
            name: 'test_cart',
            parent: null,
            language: 'python',
            language_kind: 'script',
            path: 'tests/test_cart.py',
            roles: ['test' as const],
            counts: { modules: 0, classes: 0, functions: 0 },
          },
        ],
        edges: [
          ...map.edges,
          {
            source: TEST_CART.id,
            target: SHOP_CART,
            count: 1,
            type_only: false,
          },
        ],
      }
    }

    it('is marked as test code in a module’s imported-by list, in its name', async () => {
      await openNode(SHOP_CART, {
        nodes: [
          {
            ...CART_NODE,
            imports_in: [{ node: TEST_CART, lines: [2], type_only: false }],
          },
        ],
        map: withTestImporter(),
      })

      const importedBy = await section('Imported by')

      expect(
        within(importedBy).getByRole('link', {
          name: 'test_cart, line 2, test code',
        }),
      ).toBeVisible()
    })

    it('is marked as test code in a package’s imported-by rows too', async () => {
      await openNode(SHOP_PACKAGE, { map: withTestImporter() })

      const importedBy = await section('Imported by, with its modules')

      expect(
        within(importedBy).getByRole('link', {
          name: 'test_cart, 1 import via cart, test code',
        }),
      ).toBeVisible()
    })
  })

  it('lists a module’s classes and functions', async () => {
    await openNode(SHOP_CART)

    const definitions = await section('Classes and functions')
    expect(
      within(definitions).getByRole('button', {
        name: 'Cart, class, lines 12 to 48',
      }),
    ).toBeVisible()
    expect(
      within(definitions).getByRole('button', {
        name: 'add, method, lines 20 to 31',
      }),
    ).toBeVisible()
    expect(
      within(definitions).getByRole('button', {
        name: 'total, function, line 52',
      }),
    ).toBeVisible()
    expect(
      within(await detailsCard()).getByText('1 class · 2 functions'),
    ).toBeVisible()
  })

  it('draws a definition’s line numbers rather than writing them, its name has them in words', async () => {
    // The trigger is named `Cart, class, lines 12 to 48`. `12–48` written beside it would be visible
    // text its name does not contain (WCAG 2.5.3), so it is drawn from an attribute, as the canvas
    // draws a node's module count.
    await openNode(SHOP_CART)

    const definitions = await section('Classes and functions')
    const trigger = within(definitions).getByRole('button', {
      name: 'Cart, class, lines 12 to 48',
    })

    // the text of the row is its name and nothing else
    expect(trigger).toHaveTextContent(/^Cart$/)
    // and the numbers are still drawn: from the span's attribute, which has no accessible query
    const span = trigger.querySelector('[data-span]')
    expect(span).toHaveAttribute('data-span', '12–48')
    expect(span).toHaveAttribute('aria-hidden', 'true')
    expect(span).toBeEmptyDOMElement()
    expect(span).toHaveClass('after:content-[attr(data-span)]')
  })

  it('opens an excerpt in a code block', async () => {
    const { user } = await openNode(SHOP_CART)
    serveExcerpts([
      excerptFixture({ id: CART_CLASS.id, start_line: 12, end_line: 14 }),
    ])

    await user.click(
      await screen.findByRole('button', {
        name: 'Cart, class, lines 12 to 48',
      }),
    )

    expect(await screen.findByText(/class Cart:/)).toBeVisible()
    expect(screen.getByRole('button', { name: 'Copy code' })).toBeVisible()
    // a long line scrolls, and the keyboard can scroll it
    expect(screen.getByText(/class Cart:/).closest('pre')).toHaveAttribute(
      'tabindex',
      '0',
    )
  })

  it('opens the whole file from the Source row', async () => {
    const { user } = await openNode(SHOP_CART)
    serveExcerpts([
      excerptFixture({
        id: SHOP_CART,
        text: 'import json\n',
        end_line: 1,
        start_line: 1,
      }),
    ])

    await user.click(await screen.findByRole('button', { name: /^Source/ }))

    expect(await screen.findByText(/import json/)).toBeVisible()
  })

  it.each([
    ['lines', 'Showing the first 2,000 lines'],
    ['bytes', 'Showing the first 256 KiB'],
  ] as const)('says when an excerpt was cut (%s)', async (reason, words) => {
    const { user } = await openNode(SHOP_CART)
    serveExcerpts([
      excerptFixture({
        id: CART_CLASS.id,
        truncated: true,
        truncated_reason: reason,
      }),
    ])

    await user.click(
      await screen.findByRole('button', {
        name: 'Cart, class, lines 12 to 48',
      }),
    )

    expect(await screen.findByText(words)).toBeVisible()
  })

  it('says when the file changed since this version', async () => {
    const { user } = await openNode(SHOP_CART)
    serveExcerpts([
      excerptFixture({ id: CART_CLASS.id, changed: true, text: null }),
    ])

    await user.click(
      await screen.findByRole('button', {
        name: 'Cart, class, lines 12 to 48',
      }),
    )

    const note = await screen.findByText(
      'This file changed since this version. The map is about to update.',
    )
    expect(note).toBeVisible()
    // it is not an error
    expect(screen.queryByRole('alert')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Copy code' })).toBeNull()
  })

  it('says the file changed, not that the source failed, when the version was replaced', async () => {
    const { user } = await openNode(SHOP_CART)
    server.use(
      getGetCodeExcerptMockHandler404(
        problemFixture('tree-not-indexed', {
          status: 404,
          title: 'This version is not indexed',
          detail: 'The tree is not indexed.',
        }),
      ),
    )

    await user.click(
      await screen.findByRole('button', {
        name: 'Cart, class, lines 12 to 48',
      }),
    )

    expect(
      await screen.findByText(
        'This file changed since this version. The map is about to update.',
      ),
    ).toBeVisible()
    expect(screen.queryByText('Could not load the source')).toBeNull()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('says when the excerpt could not be loaded, and tries again', async () => {
    const { user } = await openNode(SHOP_CART)
    let asked = 0
    server.use(
      http.get('*/api/trees/:treeId/excerpt', () => {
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
          : HttpResponse.json(excerptFixture({ id: CART_CLASS.id }))
      }),
    )

    await user.click(
      await screen.findByRole('button', {
        name: 'Cart, class, lines 12 to 48',
      }),
    )
    expect(await screen.findByText('Could not load the source')).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Try again' }))

    expect(await screen.findByText(/class Cart:/)).toBeVisible()
  })

  it('says when the node is not in this version, and clears the selection', async () => {
    const { user, router } = await openNode('py:mod:gone')

    const panel = await detailsCard()
    expect(await within(panel).findByText('Not in this version')).toBeVisible()
    expect(
      within(panel).getByText('is not in the version the map shows.', {
        exact: false,
      }),
    ).toBeVisible()

    await user.click(
      within(panel).getByRole('button', { name: 'Clear selection' }),
    )

    await waitFor(() => expect(workspaceSearch(router)?.node).toBeUndefined())
    // the selection is gone, and so is the card
    await waitFor(() => expect(screen.queryByRole('complementary')).toBeNull())
  })

  it('lists imports out and in with their lines and the type-only mark', async () => {
    await openNode(SHOP_CART)

    const out = await section('Imports')
    expect(
      within(out).getByRole('link', { name: 'shop.order, line 3' }),
    ).toBeVisible()
    const json = within(out).getByRole('link', {
      name: 'json, lines 1, 5, type only',
    })
    expect(json).toBeVisible()
    expect(within(json).getByText('Type only')).toBeVisible()
    expect(within(json).getByText('lines 1, 5')).toBeVisible()
    // line numbers are code: they stay in mono, while a count is not
    expect(within(json).getByText('lines 1, 5')).toHaveClass('font-mono')

    const incoming = await section('Imported by')
    expect(
      within(incoming).getByRole('link', { name: 'shop.checkout, line 8' }),
    ).toBeVisible()
  })

  it('keeps a word break between an import’s module and its lines in the row’s text', async () => {
    // The row is named `shop.order, line 3`; its visible text must hold that name's words (WCAG
    // 2.5.3), and two spans with nothing between them read as `shop.orderline 3`.
    await openNode(SHOP_CART)

    const out = await section('Imports')
    expect(
      within(out).getByRole('link', { name: 'shop.order, line 3' }),
    ).toHaveTextContent('shop.order line 3')
  })

  it('keeps a word break before the Type only mark in a type-only import’s text', async () => {
    // the name is `json, lines 1, 5, type only`: the visible text needs the same words in a row
    await openNode(SHOP_CART)

    const out = await section('Imports')
    expect(
      within(out).getByRole('link', { name: 'json, lines 1, 5, type only' }),
    ).toHaveTextContent('json lines 1, 5 Type only')
  })

  it('shortens a long list of lines', async () => {
    await openNode(SHOP_CART, {
      nodes: [
        nodeFixture({
          ...CART_NODE,
          imports_out: [
            {
              node: ORDER_SUMMARY,
              lines: [3, 17, 42, 56, 61, 70, 71, 80, 90],
              type_only: false,
            },
          ],
        }),
      ],
    })

    const out = await section('Imports')
    expect(
      within(out).getByText('lines 3, 17, 42, 56, 61 and 4 more'),
    ).toBeVisible()
  })

  it('says None for a section with nothing in it', async () => {
    await openNode(SHOP_CART, {
      nodes: [nodeFixture({ ...CART_NODE, imports_in: [] })],
    })

    const incoming = await section('Imported by')
    expect(within(incoming).getByText('None')).toBeVisible()
  })

  it('selects the other end of an import', async () => {
    const { user, router } = await openNode(SHOP_CART)

    await user.click(
      await screen.findByRole('link', { name: 'shop.order, line 3' }),
    )

    await waitFor(() => expect(workspaceSearch(router)?.node).toBe(SHOP_ORDER))
  })

  it('lists a package’s imports with its modules, from every edge of the map', async () => {
    await openNode(SHOP_PACKAGE)

    const out = await section('Imports, with its modules')
    // `order` imports json; the import of `order` by `cart` is inside the package and not listed
    const json = within(out).getByRole('link', {
      name: 'json, 1 import via order',
    })
    expect(json).toBeVisible()
    expect(within(out).queryByRole('link', { name: /order,/ })).toBeNull()
    const incoming = await section('Imported by, with its modules')
    expect(within(incoming).getByText('None')).toBeVisible()
  })

  it('sets a package import’s count in Geist with tabular figures, its modules and lines in mono', async () => {
    await openNode(SHOP_PACKAGE)

    const json = within(await section('Imports, with its modules')).getByRole(
      'link',
      { name: 'json, 1 import via order' },
    )

    const count = within(json).getByText('1 import')
    expect(count).toHaveClass('font-sans', 'tabular-nums')
    expect(count).not.toHaveClass('font-mono')
    expect(within(json).getByText('json')).toHaveClass('font-mono')
    expect(within(json).getByText('order')).toHaveClass('font-mono')
  })

  it('says in its text what its name says: the module, the count with its noun, and the modules', async () => {
    // the name is `json, 1 import via order`; a bare `1` and no breaks read `json1via order`
    await openNode(SHOP_PACKAGE)

    const out = await section('Imports, with its modules')
    expect(
      within(out).getByRole('link', { name: 'json, 1 import via order' }),
    ).toHaveTextContent('json 1 import via order')
  })

  it('keeps a word break before the Type only mark in a package’s type-only import', async () => {
    await openNode(SHOP_PACKAGE, {
      map: codeMapFixture(undefined, {
        edges: [
          {
            source: SHOP_ORDER,
            target: JSON_EXTERNAL,
            count: 1,
            type_only: true,
          },
        ],
      }),
    })

    const out = await section('Imports, with its modules')
    expect(
      within(out).getByRole('link', {
        name: 'json, 1 import via order, type only',
      }),
    ).toHaveTextContent('json 1 import via order Type only')
  })

  it('lists the lines of a package’s import per module when the row opens', async () => {
    const { user } = await openNode(SHOP_PACKAGE, {
      nodes: [
        SHOP_NODE,
        nodeFixture({
          id: SHOP_ORDER,
          imports_out: [
            { node: JSON_SUMMARY, lines: [2, 9], type_only: false },
          ],
        }),
      ],
    })

    await user.click(
      await screen.findByRole('button', {
        name: 'Lines of the imports of json',
      }),
    )

    expect(await screen.findByText('lines 2, 9')).toBeVisible()
  })

  it('selects the outside end of a package’s import', async () => {
    const { user, router } = await openNode(SHOP_PACKAGE)

    await user.click(
      await screen.findByRole('link', { name: 'json, 1 import via order' }),
    )

    await waitFor(() =>
      expect(workspaceSearch(router)?.node).toBe(JSON_EXTERNAL),
    )
  })

  it('lists who imports an external', async () => {
    await openNode(JSON_EXTERNAL)

    const panel = await detailsCard()
    expect(
      await within(panel).findByText(
        'Outside this repository. MAGE records who imports it, not what it contains.',
      ),
    ).toBeVisible()
    expect(within(panel).getByText('Standard library')).toBeVisible()
    const incoming = await section('Imported by')
    expect(
      within(incoming).getByRole('link', { name: 'shop.order, line 2' }),
    ).toBeVisible()
    expect(
      within(panel).queryByRole('region', { name: 'Classes and functions' }),
    ).toBeNull()
  })

  it('names the previous version while the map updates', async () => {
    await openNode(SHOP_CART, {
      repository: indexedRepositoryFixture({
        id: 'shop',
        name: 'shop',
        tree: treeFixture({ id: 'tre_newer' }),
      }),
    })

    expect(
      await within(await detailsCard()).findByText(
        /^From the previous version, indexed/,
      ),
    ).toBeVisible()
  })

  it('sets the time the previous version was indexed in Geist with tabular figures: a time is not code', async () => {
    await openNode(SHOP_CART, {
      repository: indexedRepositoryFixture({
        id: 'shop',
        name: 'shop',
        tree: treeFixture({ id: 'tre_newer' }),
      }),
    })

    const note = await within(await detailsCard()).findByText(
      /^From the previous version, indexed/,
    )

    const time = within(note).getByText(/\d{2}:\d{2}:\d{2}/)
    expect(time).toHaveClass('font-sans', 'tabular-nums')
    expect(time).not.toHaveClass('font-mono')
  })

  describe('the import cycle mark', () => {
    const cycle = codeMapFixture(undefined, {
      edges: [
        { source: SHOP_CART, target: SHOP_ORDER, count: 1, type_only: false },
        { source: SHOP_ORDER, target: SHOP_CART, count: 1, type_only: false },
      ],
      sccs: [[SHOP_CART, SHOP_ORDER]],
    })

    it('is the canvas’s own, so a module on a cycle the map draws is marked', async () => {
      await openNode(SHOP_CART, { map: cycle })

      expect(
        await within(await detailsCard()).findByText('In an import cycle'),
      ).toBeVisible()
      expect(
        await screen.findByRole('treeitem', {
          name: /^cart, module, in an import cycle/,
        }),
      ).toBeVisible()
    })

    it('is absent where the map draws no cycle, as at the Packages level', async () => {
      await openNode(SHOP_CART, { map: cycle, level: 'package' })

      const panel = await detailsCard()
      expect(await within(panel).findByText('Module')).toBeVisible()
      expect(within(panel).queryByText('In an import cycle')).toBeNull()
    })
  })

  describe('a link that selects a node', () => {
    it('reveals the node on the map for a plain click', async () => {
      const { user } = await openNode(SHOP_CART)
      const asked: unknown[] = []
      const stop = useCodeMapStore.subscribe((state) => {
        if (state.reveal !== null) asked.push(state.reveal)
      })

      await user.click(
        await screen.findByRole('link', { name: 'shop.order, line 3' }),
      )
      stop()

      expect(asked).toContainEqual(expect.objectContaining({ id: SHOP_ORDER }))
    })

    it.each([
      ['a control click', { ctrlKey: true }],
      ['a command click', { metaKey: true }],
      ['a shift click', { shiftKey: true }],
      ['a middle click', { button: 1 }],
    ])(
      'asks nothing of the map for %s, which opens the link elsewhere',
      async (_name, init) => {
        await openNode(SHOP_CART)
        const link = await screen.findByRole('link', {
          name: 'shop.order, line 3',
        })
        const asked: unknown[] = []
        const stop = useCodeMapStore.subscribe((state) => {
          if (state.reveal !== null) asked.push(state.reveal)
        })

        fireEvent.click(link, init)
        stop()

        expect(asked).toEqual([])
      },
    )
  })

  it('gives the excerpt’s scroller a region role and a name', async () => {
    const { user } = await openNode(SHOP_CART)
    serveExcerpts([excerptFixture({ id: CART_CLASS.id })])

    await user.click(
      await screen.findByRole('button', {
        name: 'Cart, class, lines 12 to 48',
      }),
    )

    expect(
      await screen.findByRole('region', { name: 'Source of shop/cart.py' }),
    ).toHaveAttribute('tabindex', '0')
  })
})
