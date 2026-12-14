import { describe, expect, it } from 'vitest'
import { standsOf } from '@/features/code-map/projection/project'
import type {
  CodeMapInput,
  FilterKey,
  Level,
  MapEdge,
  MapNode,
} from '@/features/code-map/projection/types'
import { packageImports } from './packageImports'

const node = (
  id: string,
  kind: MapNode['kind'],
  parent: string | null,
  roles: MapNode['roles'] = [],
): MapNode => ({
  id,
  kind,
  name: id.split(/[.:]/).pop() ?? id,
  parent,
  languageKind: kind,
  path: null,
  roles,
  counts: { modules: 0, classes: 0, functions: 0 },
})

const edge = (
  source: string,
  target: string,
  count = 1,
  typeOnly = false,
): MapEdge => ({ source, target, count, typeOnly })

const input = (edges: MapEdge[]): CodeMapInput => ({
  nodes: [
    node('py:pkg:shop', 'package', null),
    node('py:mod:shop.cart', 'module', 'py:pkg:shop'),
    node('py:mod:shop.order', 'module', 'py:pkg:shop'),
    node('py:pkg:infra', 'package', null),
    node('py:mod:infra.db', 'module', 'py:pkg:infra'),
    node('py:mod:infra.http', 'module', 'py:pkg:infra'),
    node('py:mod:infra.test_db', 'module', 'py:pkg:infra', ['test']),
    node('py:ext:json', 'external', null),
  ],
  edges,
  sccs: [],
})

/** What the map draws for these options: where each end of an import is lifted to. */
const drawn = (
  of: CodeMapInput,
  {
    expanded = ['py:pkg:shop', 'py:pkg:infra'],
    level = 'module',
    hiddenKinds = [],
    showTests = true,
  }: {
    expanded?: string[]
    level?: Level
    hiddenKinds?: FilterKey[]
    showTests?: boolean
  } = {},
) =>
  standsOf(of, {
    expanded: new Set(expanded),
    level,
    hiddenKinds: new Set(hiddenKinds),
    showTests,
  })

const rowsOf = (
  edges: MapEdge[],
  direction: 'out' | 'in',
  options?: Parameters<typeof drawn>[1],
  packageId = 'py:pkg:shop',
) => {
  const map = input(edges)
  return packageImports(map, packageId, direction, drawn(map, options))
}

describe('packageImports', () => {
  it('sums the imports of a package’s modules into one row per outside end', () => {
    const rows = rowsOf(
      [
        edge('py:mod:shop.cart', 'py:mod:infra.db', 2),
        edge('py:mod:shop.order', 'py:mod:infra.db', 3),
      ],
      'out',
    )

    expect(rows).toEqual([
      {
        outer: 'py:mod:infra.db',
        count: 5,
        typeOnly: false,
        via: ['py:mod:shop.cart', 'py:mod:shop.order'],
        pairs: [
          { inner: 'py:mod:shop.cart', far: 'py:mod:infra.db' },
          { inner: 'py:mod:shop.order', far: 'py:mod:infra.db' },
        ],
      },
    ])
  })

  it('is type only only when every merged import is', () => {
    const both = rowsOf(
      [
        edge('py:mod:shop.cart', 'py:ext:json', 1, true),
        edge('py:mod:shop.order', 'py:ext:json', 1, true),
      ],
      'out',
    )
    const mixed = rowsOf(
      [
        edge('py:mod:shop.cart', 'py:ext:json', 1, true),
        edge('py:mod:shop.order', 'py:ext:json', 1, false),
      ],
      'out',
    )

    expect(both[0]?.typeOnly).toBe(true)
    expect(mixed[0]?.typeOnly).toBe(false)
  })

  it('leaves out the imports between the package’s own modules', () => {
    expect(
      rowsOf([edge('py:mod:shop.cart', 'py:mod:shop.order')], 'out'),
    ).toEqual([])
  })

  it('counts an import of the package’s own __init__ as the package’s', () => {
    const rows = rowsOf([edge('py:pkg:shop', 'py:ext:json')], 'out')

    expect(rows.map((row) => row.via)).toEqual([['py:pkg:shop']])
  })

  it('lifts an outside end inside a closed package to that package', () => {
    const rows = rowsOf(
      [
        edge('py:mod:shop.cart', 'py:mod:infra.db', 1),
        edge('py:mod:shop.order', 'py:mod:infra.http', 1),
      ],
      'out',
      { expanded: ['py:pkg:shop'] },
    )

    expect(rows).toHaveLength(1)
    expect(rows[0]).toMatchObject({ outer: 'py:pkg:infra', count: 2 })
    expect(rows[0]?.pairs).toHaveLength(2)
  })

  it('keeps an end the map draws inside an open package as itself', () => {
    const rows = rowsOf([edge('py:mod:shop.cart', 'py:mod:infra.db', 1)], 'out')

    expect(rows.map((row) => row.outer)).toEqual(['py:mod:infra.db'])
  })

  it('keeps hidden test code under an open parent as itself, never as the parent', () => {
    const rows = rowsOf(
      [edge('py:mod:shop.cart', 'py:mod:infra.test_db', 1)],
      'out',
      { showTests: false },
    )

    expect(rows.map((row) => row.outer)).toEqual(['py:mod:infra.test_db'])
  })

  it('lifts a module the Packages level folds to the package that stands for it', () => {
    const rows = rowsOf(
      [
        edge('py:mod:shop.cart', 'py:mod:infra.db', 1),
        edge('py:mod:shop.order', 'py:mod:infra.http', 1),
      ],
      'out',
      { level: 'package' },
    )

    expect(rows).toHaveLength(1)
    expect(rows[0]).toMatchObject({ outer: 'py:pkg:infra', count: 2 })
  })

  it('keeps an outside end a filter hides as itself', () => {
    const rows = rowsOf([edge('py:mod:shop.cart', 'py:ext:json')], 'out', {
      hiddenKinds: ['external'],
    })

    expect(rows.map((row) => row.outer)).toEqual(['py:ext:json'])
  })

  it('reads the imports into the package the other way round', () => {
    const rows = rowsOf(
      [
        edge('py:mod:infra.db', 'py:mod:shop.cart', 4),
        edge('py:mod:shop.cart', 'py:mod:infra.http', 1),
      ],
      'in',
    )

    expect(rows).toEqual([
      {
        outer: 'py:mod:infra.db',
        count: 4,
        typeOnly: false,
        via: ['py:mod:shop.cart'],
        pairs: [{ inner: 'py:mod:shop.cart', far: 'py:mod:infra.db' }],
      },
    ])
  })

  it('lists the rows by the outside end’s name', () => {
    const rows = rowsOf(
      [
        edge('py:mod:shop.cart', 'py:mod:infra.http'),
        edge('py:mod:shop.cart', 'py:ext:json'),
        edge('py:mod:shop.cart', 'py:mod:infra.db'),
      ],
      'out',
    )

    expect(rows.map((row) => row.outer)).toEqual([
      'py:mod:infra.db',
      'py:mod:infra.http',
      'py:ext:json',
    ])
  })
})
