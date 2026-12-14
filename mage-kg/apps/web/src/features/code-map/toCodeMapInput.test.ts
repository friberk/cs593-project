import { describe, expect, it } from 'vitest'
import type { CodeMapOut } from '@/shared/api/generated/model'
import { toCodeMapInput } from './toCodeMapInput'

const counts = { classes: 0, functions: 0, modules: 0 }

const payload: CodeMapOut = {
  tree_id: 'tre_1',
  format: 1,
  cone_hashes: {},
  levels: {},
  counts: {
    directories: 1,
    packages: 1,
    modules: 2,
    classes: 3,
    functions: 4,
    test_modules: 1,
  },
  fidelity: [],
  nodes: [
    {
      id: 'dir:src',
      kind: 'directory',
      name: 'src',
      parent: null,
      language: null,
      language_kind: 'source-root',
      path: 'src',
      roles: [],
      counts: { classes: 3, functions: 4, modules: 2 },
    },
    {
      id: 'py:pkg:shop',
      kind: 'package',
      name: 'shop',
      parent: 'dir:src',
      language: 'python',
      language_kind: 'package',
      path: 'src/shop',
      roles: [],
      counts: { classes: 3, functions: 4, modules: 2 },
    },
    {
      id: 'py:mod:shop.cart',
      kind: 'module',
      name: 'cart',
      parent: 'py:pkg:shop',
      language: 'python',
      language_kind: 'module',
      path: 'src/shop/cart.py',
      roles: ['test'],
      counts,
    },
    {
      id: 'py:ext:json',
      kind: 'external',
      name: 'json',
      parent: null,
      language: 'python',
      language_kind: 'stdlib',
      path: null,
      roles: [],
      counts,
    },
  ],
  edges: [
    {
      source: 'py:mod:shop.cart',
      target: 'py:ext:json',
      count: 2,
      type_only: true,
    },
  ],
  sccs: [['py:mod:shop.cart', 'py:mod:shop.order']],
}

describe('toCodeMapInput', () => {
  it('maps every node, edge and scc', () => {
    const input = toCodeMapInput(payload)

    expect(input.nodes).toEqual([
      {
        id: 'dir:src',
        kind: 'directory',
        name: 'src',
        parent: null,
        languageKind: 'source-root',
        path: 'src',
        roles: [],
        counts: { modules: 2, classes: 3, functions: 4 },
      },
      {
        id: 'py:pkg:shop',
        kind: 'package',
        name: 'shop',
        parent: 'dir:src',
        languageKind: 'package',
        path: 'src/shop',
        roles: [],
        counts: { modules: 2, classes: 3, functions: 4 },
      },
      {
        id: 'py:mod:shop.cart',
        kind: 'module',
        name: 'cart',
        parent: 'py:pkg:shop',
        languageKind: 'module',
        path: 'src/shop/cart.py',
        roles: ['test'],
        counts: { modules: 0, classes: 0, functions: 0 },
      },
      {
        id: 'py:ext:json',
        kind: 'external',
        name: 'json',
        parent: null,
        languageKind: 'stdlib',
        path: null,
        roles: [],
        counts: { modules: 0, classes: 0, functions: 0 },
      },
    ])
    expect(input.edges).toEqual([
      {
        source: 'py:mod:shop.cart',
        target: 'py:ext:json',
        count: 2,
        typeOnly: true,
      },
    ])
    expect(input.sccs).toEqual([['py:mod:shop.cart', 'py:mod:shop.order']])
  })
})
