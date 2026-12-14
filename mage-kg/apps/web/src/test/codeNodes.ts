import { HttpResponse, http } from 'msw'
import type {
  CodeNodeOut,
  CodeNodeSummaryOut,
  ExcerptOut,
  Problem,
} from '@/shared/api/generated/model'
import { server } from './msw/server'
import {
  JSON_EXTERNAL,
  problemFixture,
  SHOP_CART,
  SHOP_ORDER,
  SHOP_PACKAGE,
} from './repositories'

// Fixtures for the nodes the details card shows, built over the small `shop` repository of
// `codeMapFixture`: the package `shop`, its modules `cart` and `order`, and the external `json`.

export function summaryFixture(
  overrides: Partial<CodeNodeSummaryOut> & Pick<CodeNodeSummaryOut, 'id'>,
): CodeNodeSummaryOut {
  return {
    kind: 'module',
    language_kind: 'module',
    name: overrides.id.split(/[.:]/).pop() ?? overrides.id,
    parent: null,
    path: null,
    roles: [],
    span: null,
    ...overrides,
  }
}

export const CART_SUMMARY = summaryFixture({
  id: SHOP_CART,
  name: 'cart',
  parent: SHOP_PACKAGE,
  path: 'shop/cart.py',
})
export const ORDER_SUMMARY = summaryFixture({
  id: SHOP_ORDER,
  name: 'order',
  parent: SHOP_PACKAGE,
  path: 'shop/order.py',
})
export const JSON_SUMMARY = summaryFixture({
  id: JSON_EXTERNAL,
  kind: 'external',
  language_kind: 'stdlib',
  name: 'json',
})

export const CART_CLASS = summaryFixture({
  id: 'py:cls:shop.cart:Cart',
  kind: 'class',
  language_kind: 'class',
  name: 'Cart',
  parent: SHOP_CART,
  path: 'shop/cart.py',
  span: { start_line: 12, end_line: 48 },
})
export const CART_METHOD = summaryFixture({
  id: 'py:fn:shop.cart:Cart.add',
  kind: 'function',
  language_kind: 'method',
  name: 'add',
  parent: CART_CLASS.id,
  path: 'shop/cart.py',
  span: { start_line: 20, end_line: 31 },
})
export const CART_FUNCTION = summaryFixture({
  id: 'py:fn:shop.cart:total',
  kind: 'function',
  language_kind: 'function',
  name: 'total',
  parent: SHOP_CART,
  path: 'shop/cart.py',
  span: { start_line: 52, end_line: 52 },
})

export function nodeFixture(
  overrides: Partial<CodeNodeOut> & Pick<CodeNodeOut, 'id'>,
): CodeNodeOut {
  return {
    children: [],
    content_hash: null,
    definitions: [],
    file: null,
    imports_in: [],
    imports_out: [],
    kind: 'module',
    language: 'python',
    language_kind: 'module',
    name: overrides.id.split(/[.:]/).pop() ?? overrides.id,
    parent: null,
    path: null,
    roles: [],
    span: null,
    ...overrides,
  }
}

/** The module `shop.cart`: a class with a method, a function, and two imports each way. */
export const CART_NODE = nodeFixture({
  id: SHOP_CART,
  name: 'cart',
  parent: SHOP_PACKAGE,
  path: 'shop/cart.py',
  file: 'shop/cart.py',
  content_hash: 'abc',
  definitions: [CART_CLASS, CART_METHOD, CART_FUNCTION],
  imports_out: [
    { node: ORDER_SUMMARY, lines: [3], type_only: false },
    { node: JSON_SUMMARY, lines: [1, 5], type_only: true },
  ],
  imports_in: [
    {
      node: summaryFixture({
        id: 'py:mod:shop.checkout',
        name: 'checkout',
        path: 'shop/checkout.py',
      }),
      lines: [8],
      type_only: false,
    },
  ],
})

export const SHOP_NODE = nodeFixture({
  id: SHOP_PACKAGE,
  kind: 'package',
  language_kind: 'package',
  name: 'shop',
  path: 'shop',
  file: 'shop/__init__.py',
  children: [CART_SUMMARY, ORDER_SUMMARY],
})

export const JSON_NODE = nodeFixture({
  id: JSON_EXTERNAL,
  kind: 'external',
  language_kind: 'stdlib',
  name: 'json',
  imports_in: [
    { node: ORDER_SUMMARY, lines: [2], type_only: false },
    { node: CART_SUMMARY, lines: [1, 5, 7], type_only: true },
  ],
})

export function excerptFixture(
  overrides: Partial<ExcerptOut> & Pick<ExcerptOut, 'id'>,
): ExcerptOut {
  return {
    changed: false,
    end_line: 14,
    path: 'shop/cart.py',
    start_line: 12,
    text: 'class Cart:\n    """A cart."""\n    items: list[str]\n',
    truncated: false,
    truncated_reason: null,
    ...overrides,
  }
}

export const NODE_NOT_FOUND = problemFixture('node-not-found', {
  status: 404,
  title: 'No such node',
  detail: 'No node has the id py:mod:gone.',
})

function problem(body: Problem, status = 404) {
  return HttpResponse.json(body, {
    status,
    headers: { 'Content-Type': 'application/problem+json' },
  })
}

/** Serves the nodes by id (`/api/trees/:treeId/node?id=`); an id not given is `node-not-found`. */
export function serveNodes(nodes: CodeNodeOut[]) {
  server.use(
    http.get('*/api/trees/:treeId/node', ({ request }) => {
      const id = new URL(request.url).searchParams.get('id')
      const found = nodes.find((node) => node.id === id)
      return found ? HttpResponse.json(found) : problem(NODE_NOT_FOUND)
    }),
  )
}

/** Serves excerpts by id (`/api/trees/:treeId/excerpt?id=`); an id not given is `node-not-found`. */
export function serveExcerpts(excerpts: ExcerptOut[]) {
  server.use(
    http.get('*/api/trees/:treeId/excerpt', ({ request }) => {
      const id = new URL(request.url).searchParams.get('id')
      const found = excerpts.find((excerpt) => excerpt.id === id)
      return found ? HttpResponse.json(found) : problem(NODE_NOT_FOUND)
    }),
  )
}
