import { describe, expect, it } from 'vitest'
import {
  codeMap,
  cycleLayout,
  dddLayout,
  dirNode,
  extNode,
  ids,
  importEdge,
  mediumLayout,
  modNode,
  options,
  pkgNode,
  scriptNode,
  sourceRootNode,
  srcLayout,
  TEST,
  visibleNode,
} from './fixtures'
import {
  FIRST_VIEW_MAX_CHILDREN,
  FIRST_VIEW_NODE_BUDGET,
  initialExpanded,
  MAX_VISIBLE_NODES,
  project,
} from './project'
import type {
  CodeMapInput,
  MapNode,
  ProjectionOptions,
  VisibleGraph,
} from './types'

const EXTERNALS = ['py:ext:httpx', 'py:ext:json', 'py:ext:pytest']

/** A visible edge's id: its two ends as a JSON array, so no two pairs share one. */
const edgeId = (source: string, target: string) =>
  JSON.stringify([source, target])

describe('project: structure', () => {
  it('shows top-level nodes only when nothing is expanded', () => {
    const graph = project(srcLayout, options({ showTests: true }))

    expect(ids(graph)).toEqual([
      'dir:scripts',
      'dir:src',
      'dir:tests',
      ...EXTERNALS,
    ])
    for (const each of graph.nodes) {
      expect(each).toMatchObject({
        group: null,
        depth: 0,
        isGroup: false,
        expanded: false,
      })
    }
  })

  it("shows an expanded package's children inside it as a group", () => {
    const graph = project(
      srcLayout,
      options({ expanded: ['dir:src', 'py:pkg:shop'] }),
    )

    expect(ids(graph)).toEqual([
      'dir:scripts',
      'dir:src',
      'py:pkg:shop',
      'py:pkg:shop.models',
      'py:mod:shop.orders',
      'py:mod:shop.payments',
      ...EXTERNALS,
    ])
    expect(visibleNode(graph, 'py:pkg:shop')).toMatchObject({
      group: 'dir:src',
      depth: 1,
      isGroup: true,
      expanded: true,
    })
    for (const child of [
      'py:pkg:shop.models',
      'py:mod:shop.orders',
      'py:mod:shop.payments',
    ]) {
      expect(visibleNode(graph, child)).toMatchObject({
        group: 'py:pkg:shop',
        depth: 2,
      })
    }
    expect(visibleNode(graph, 'py:pkg:shop.models')).toMatchObject({
      isGroup: false,
      expanded: false,
    })
  })

  it("shows an expanded directory's children", () => {
    const graph = project(srcLayout, options({ expanded: ['dir:src'] }))

    expect(ids(graph)).toEqual([
      'dir:scripts',
      'dir:src',
      'py:pkg:shop',
      ...EXTERNALS,
    ])
    expect(visibleNode(graph, 'dir:src')).toMatchObject({
      isGroup: true,
      expanded: true,
    })
    expect(visibleNode(graph, 'py:pkg:shop')).toMatchObject({
      group: 'dir:src',
      depth: 1,
    })
  })

  it('ignores an expanded id whose ancestor is collapsed', () => {
    const graph = project(srcLayout, options({ expanded: ['py:pkg:shop'] }))

    expect(graph).toEqual(project(srcLayout, options()))
  })

  it('never shows modules at the package level', () => {
    const graph = project(
      srcLayout,
      options({
        expanded: [
          'dir:src',
          'py:pkg:shop',
          'py:pkg:shop.models',
          'dir:scripts',
        ],
        level: 'package',
      }),
    )

    expect(ids(graph)).toEqual([
      'dir:scripts',
      'dir:src',
      'py:pkg:shop',
      'py:pkg:shop.models',
      ...EXTERNALS,
    ])
  })

  it('hides test code unless showTests is on', () => {
    const expanded = ['dir:tests', 'dir:tests/unit']
    const tests = [
      'dir:tests',
      'dir:tests/unit',
      'py:mod:conftest~2',
      'py:mod:test_orders',
      'py:mod:conftest',
    ]

    const hidden = project(srcLayout, options({ expanded }))
    const shown = project(srcLayout, options({ expanded, showTests: true }))

    expect(ids(hidden)).toEqual(['dir:scripts', 'dir:src', ...EXTERNALS])
    expect(ids(shown)).toEqual([
      'dir:scripts',
      'dir:src',
      ...tests,
      ...EXTERNALS,
    ])
  })

  it('hides a filtered kind', () => {
    const graph = project(srcLayout, options({ hiddenKinds: ['external'] }))

    expect(ids(graph)).toEqual(['dir:scripts', 'dir:src', 'py:ext:json'])
  })

  it('filters the standard library apart from other externals', () => {
    const graph = project(srcLayout, options({ hiddenKinds: ['stdlib'] }))

    expect(ids(graph)).toEqual([
      'dir:scripts',
      'dir:src',
      'py:ext:httpx',
      'py:ext:pytest',
    ])
  })

  it('hides what a hidden container holds', () => {
    const graph = project(
      srcLayout,
      options({
        expanded: ['dir:src', 'py:pkg:shop'],
        hiddenKinds: ['package'],
      }),
    )

    expect(ids(graph)).toEqual(['dir:scripts', 'dir:src', ...EXTERNALS])
  })

  it('marks packages with children as expandable', () => {
    const input = codeMap([
      pkgNode('py:pkg:app'),
      modNode('py:mod:app.main', 'py:pkg:app'),
      pkgNode('py:pkg:empty'),
      extNode('json', 'stdlib'),
    ])

    const graph = project(input, options())

    expect(visibleNode(graph, 'py:pkg:app').expandable).toBe(true)
    expect(visibleNode(graph, 'py:pkg:empty').expandable).toBe(false)
    expect(visibleNode(graph, 'py:ext:json').expandable).toBe(false)
  })

  it('shows a package whose children are all hidden as closed, even when expanded', () => {
    const input = codeMap([
      pkgNode('py:pkg:app'),
      modNode('py:mod:app.main', 'py:pkg:app'),
      dirNode('dir:app/fixtures', 'py:pkg:app', TEST),
    ])
    const expanded = ['py:pkg:app']

    const allHidden = project(input, options({ expanded, level: 'package' }))
    const testsShown = project(
      input,
      options({ expanded, level: 'package', showTests: true }),
    )

    expect(ids(allHidden)).toEqual(['py:pkg:app'])
    expect(visibleNode(allHidden, 'py:pkg:app')).toMatchObject({
      expandable: false,
      expanded: false,
      isGroup: false,
    })
    expect(visibleNode(testsShown, 'py:pkg:app')).toMatchObject({
      expandable: true,
      expanded: true,
      isGroup: true,
    })
  })

  it('orders siblings by kind, then by the code points of their names', () => {
    const input = codeMap([
      extNode('a', 'third-party'),
      modNode('py:mod:B'),
      pkgNode('py:pkg:z'),
      dirNode('dir:𐀀'),
      dirNode('dir:ｚ'),
      dirNode('dir:a'),
      dirNode('dir:B'),
    ])

    const graph = project(input, options())

    expect(ids(graph)).toEqual([
      'dir:B',
      'dir:a',
      'dir:ｚ',
      'dir:𐀀',
      'py:pkg:z',
      'py:mod:B',
      'py:ext:a',
    ])
  })

  it('gives the same output for the same input in any order', () => {
    const reordered: CodeMapInput = {
      nodes: [...dddLayout.nodes].reverse(),
      edges: [
        ...dddLayout.edges.slice(5),
        ...dddLayout.edges.slice(0, 5),
      ].reverse(),
      sccs: dddLayout.sccs.map((scc) => [...scc].reverse()).reverse(),
    }
    const everything = dddLayout.nodes.map((each) => each.id)

    for (const given of [
      options(),
      options({ expanded: everything }),
      options({ expanded: everything, level: 'package' }),
      options({
        expanded: ['dir:src', 'py:pkg:modules'],
        hiddenKinds: ['stdlib'],
      }),
    ]) {
      expect(project(reordered, given)).toEqual(project(dddLayout, given))
    }
  })
})

describe('project: edges', () => {
  const edgesOf = (graph: VisibleGraph) =>
    graph.edges.map(({ id, count, typeOnly }) => ({ id, count, typeOnly }))

  it('re-aggregates an edge to the deepest visible ancestor of each end', () => {
    const graph = project(
      dddLayout,
      options({
        expanded: ['dir:src', 'py:pkg:modules', 'py:pkg:modules.catalog'],
      }),
    )

    expect(graph.edges).toContainEqual({
      id: edgeId('py:pkg:modules.bidding', 'py:pkg:modules.catalog.domain'),
      source: 'py:pkg:modules.bidding',
      target: 'py:pkg:modules.catalog.domain',
      count: 1,
      typeOnly: false,
    })
    expect(graph.edges).toContainEqual({
      id: edgeId(
        'py:pkg:modules.catalog.application',
        'py:pkg:modules.bidding',
      ),
      source: 'py:pkg:modules.catalog.application',
      target: 'py:pkg:modules.bidding',
      count: 1,
      typeOnly: false,
    })
  })

  it('drops an edge whose ends meet in one visible node', () => {
    const graph = project(srcLayout, options({ expanded: ['dir:src'] }))

    expect(edgesOf(graph)).toEqual([
      { id: edgeId('dir:scripts', 'py:pkg:shop'), count: 1, typeOnly: false },
      { id: edgeId('py:pkg:shop', 'py:ext:httpx'), count: 2, typeOnly: false },
      { id: edgeId('py:pkg:shop', 'py:ext:json'), count: 1, typeOnly: false },
    ])
  })

  it('merges parallel edges and sums their counts', () => {
    const graph = project(dddLayout, options({ expanded: ['dir:src'] }))

    expect(edgesOf(graph)).toEqual([
      { id: edgeId('py:pkg:api', 'py:ext:fastapi'), count: 1, typeOnly: false },
      { id: edgeId('py:pkg:api', 'py:pkg:modules'), count: 2, typeOnly: false },
      {
        id: edgeId('py:pkg:modules', 'py:pkg:seedwork'),
        count: 2,
        typeOnly: false,
      },
      {
        id: edgeId('py:pkg:seedwork', 'py:ext:dataclasses'),
        count: 1,
        typeOnly: false,
      },
    ])
  })

  it('keeps typeOnly only when every merged edge is type-only', () => {
    const input = codeMap(
      [
        pkgNode('py:pkg:app'),
        modNode('py:mod:app.a', 'py:pkg:app'),
        modNode('py:mod:app.b', 'py:pkg:app'),
        pkgNode('py:pkg:types'),
        modNode('py:mod:types.t', 'py:pkg:types'),
        pkgNode('py:pkg:db'),
        modNode('py:mod:db.d', 'py:pkg:db'),
      ],
      [
        importEdge('py:mod:app.a', 'py:mod:types.t', { typeOnly: true }),
        importEdge('py:mod:app.b', 'py:mod:types.t', { typeOnly: true }),
        importEdge('py:mod:app.a', 'py:mod:db.d', { typeOnly: true }),
        importEdge('py:mod:app.b', 'py:mod:db.d'),
      ],
    )

    const graph = project(input, options())

    expect(edgesOf(graph)).toEqual([
      { id: edgeId('py:pkg:app', 'py:pkg:db'), count: 2, typeOnly: false },
      { id: edgeId('py:pkg:app', 'py:pkg:types'), count: 2, typeOnly: true },
    ])
  })

  it('names an edge by its two ends as a JSON array', () => {
    const input = codeMap(
      [pkgNode('py:pkg:a'), pkgNode('py:pkg:b')],
      [importEdge('py:pkg:a', 'py:pkg:b')],
    )

    expect(project(input, options()).edges.map((each) => each.id)).toEqual([
      '["py:pkg:a","py:pkg:b"]',
    ])
  })

  it('keeps apart two edges whose ends read the same joined by an arrow', () => {
    const input = codeMap(
      [pkgNode('x'), pkgNode('y->z'), pkgNode('x->y'), pkgNode('z')],
      [importEdge('x', 'y->z'), importEdge('x->y', 'z', { count: 2 })],
    )

    const shown = project(input, options())
    const hidden = project(input, options({ hiddenKinds: ['package'] }))

    expect(edgesOf(shown)).toEqual([
      { id: edgeId('x', 'y->z'), count: 1, typeOnly: false },
      { id: edgeId('x->y', 'z'), count: 2, typeOnly: false },
    ])
    expect(hidden.hidden.edges).toBe(2)
  })

  it('drops and counts an edge with a hidden end', () => {
    const expanded = ['dir:src', 'dir:tests', 'dir:tests/unit']

    const testsHidden = project(srcLayout, options({ expanded }))
    const stdlibHidden = project(
      srcLayout,
      options({ expanded, showTests: true, hiddenKinds: ['stdlib'] }),
    )

    expect(testsHidden.edges.map((each) => each.id)).toEqual([
      edgeId('dir:scripts', 'py:pkg:shop'),
      edgeId('py:pkg:shop', 'py:ext:httpx'),
      edgeId('py:pkg:shop', 'py:ext:json'),
    ])
    // test_orders -> shop, test_orders -> pytest and conftest -> shop
    expect(testsHidden.hidden.edges).toBe(3)
    expect(stdlibHidden.edges.map((each) => each.id)).not.toContain(
      edgeId('py:pkg:shop', 'py:ext:json'),
    )
    expect(stdlibHidden.hidden.edges).toBe(1)
  })

  it('counts each hidden edge of the view once, however many imports it merges', () => {
    const graph = project(srcLayout, options({ expanded: ['dir:src'] }))

    // test_orders -> shop.orders and conftest -> shop are both dir:tests -> shop here
    expect(graph.hidden.edges).toBe(2)
  })

  it('never draws the imports of hidden code on the package that holds it', () => {
    const input = codeMap(
      [
        pkgNode('py:pkg:app'),
        modNode('py:mod:app.main', 'py:pkg:app'),
        modNode('py:mod:app.test_main', 'py:pkg:app', TEST),
        extNode('json', 'stdlib'),
        extNode('pytest', 'third-party'),
      ],
      [
        importEdge('py:mod:app.main', 'py:ext:json'),
        importEdge('py:mod:app.test_main', 'py:ext:json', { count: 4 }),
        importEdge('py:mod:app.test_main', 'py:ext:pytest'),
      ],
    )

    const graph = project(input, options())

    expect(edgesOf(graph)).toEqual([
      { id: edgeId('py:pkg:app', 'py:ext:json'), count: 1, typeOnly: false },
    ])
    // app -> pytest is not drawn; app -> json is drawn, so it is not counted as hidden
    expect(graph.hidden.edges).toBe(1)
  })

  it('drops and counts the imports of a top-level module the package level hides', () => {
    const input = codeMap(
      [
        modNode('py:mod:setup'),
        pkgNode('py:pkg:app'),
        modNode('py:mod:app.main', 'py:pkg:app'),
      ],
      [
        importEdge('py:mod:setup', 'py:mod:app.main'),
        importEdge('py:mod:app.main', 'py:mod:setup'),
      ],
    )

    const graph = project(input, options({ level: 'package' }))

    expect(graph.edges).toEqual([])
    expect(graph.hidden.edges).toBe(2)
  })

  it('counts an import naming a node the input lacks as hidden, never drawing it', () => {
    const input = codeMap(
      [pkgNode('py:pkg:app')],
      [importEdge('py:pkg:app', 'py:mod:gone')],
    )

    const graph = project(input, options())

    expect(graph.edges).toEqual([])
    expect(graph.hidden.edges).toBe(1)
  })

  it('shows external nodes at the top', () => {
    const everything = srcLayout.nodes.map((each) => each.id)

    const graph = project(
      srcLayout,
      options({ expanded: everything, showTests: true }),
    )

    expect(ids(graph).slice(-3)).toEqual(EXTERNALS)
    for (const id of EXTERNALS) {
      expect(visibleNode(graph, id)).toMatchObject({ group: null, depth: 0 })
    }
    expect(graph.edges.map((each) => each.id)).toContain(
      edgeId('py:mod:shop.payments', 'py:ext:httpx'),
    )
  })
})

describe('project: cycles', () => {
  const inCycle = (graph: VisibleGraph) =>
    graph.nodes.filter((each) => each.inCycle).map((each) => each.id)
  const containingCycles = (graph: VisibleGraph) =>
    graph.nodes.filter((each) => each.containsCycle).map((each) => each.id)

  it('marks the nodes of a visible cycle as in-cycle', () => {
    const graph = project(cycleLayout, options({ expanded: ['py:pkg:loop'] }))

    expect(inCycle(graph)).toEqual(['py:mod:loop.a', 'py:mod:loop.b'])
  })

  it('draws an edge between a group and a node inside it, which can close a cycle', () => {
    const input = codeMap(
      [pkgNode('py:pkg:app'), modNode('py:mod:app.models', 'py:pkg:app')],
      [
        importEdge('py:pkg:app', 'py:mod:app.models'),
        importEdge('py:mod:app.models', 'py:pkg:app'),
      ],
    )

    const graph = project(input, options({ expanded: ['py:pkg:app'] }))

    expect(graph.edges.map((each) => each.id)).toEqual([
      edgeId('py:mod:app.models', 'py:pkg:app'),
      edgeId('py:pkg:app', 'py:mod:app.models'),
    ])
    expect(inCycle(graph)).toEqual(['py:pkg:app', 'py:mod:app.models'])
  })

  it('leaves type-only edges out of cycles but still draws them', () => {
    const graph = project(cycleLayout, options({ expanded: ['py:pkg:loop'] }))

    expect(graph.edges).toContainEqual({
      id: edgeId('py:mod:loop.c', 'py:mod:loop.b'),
      source: 'py:mod:loop.c',
      target: 'py:mod:loop.b',
      count: 1,
      typeOnly: true,
    })
    expect(visibleNode(graph, 'py:mod:loop.c').inCycle).toBe(false)
  })

  it('finds a cycle between packages that no module cycle shows', () => {
    const graph = project(
      dddLayout,
      options({ expanded: ['dir:src', 'py:pkg:modules'] }),
    )

    expect(inCycle(graph)).toEqual([
      'py:pkg:modules.bidding',
      'py:pkg:modules.catalog',
    ])
    expect(dddLayout.sccs.flat()).not.toContain('py:pkg:modules.bidding')
  })

  it('marks a collapsed node holding a whole cycle as containing one', () => {
    const loop = project(cycleLayout, options())
    const ddd = project(
      dddLayout,
      options({ expanded: ['dir:src', 'py:pkg:modules'] }),
    )

    expect(visibleNode(loop, 'py:pkg:loop')).toMatchObject({
      containsCycle: true,
      inCycle: false,
    })
    expect(containingCycles(ddd)).toEqual(['py:pkg:modules.catalog'])
  })

  it('marks no node as containing a cycle whose members are shown apart', () => {
    const loop = project(cycleLayout, options({ expanded: ['py:pkg:loop'] }))
    const ddd = project(
      dddLayout,
      options({
        expanded: ['dir:src', 'py:pkg:modules', 'py:pkg:modules.catalog'],
      }),
    )

    expect(containingCycles(loop)).toEqual([])
    expect(containingCycles(ddd)).toEqual([])
    expect(inCycle(ddd)).toContain('py:pkg:modules.catalog.domain')
    expect(inCycle(ddd)).toContain('py:pkg:modules.catalog.infrastructure')
  })

  it('marks a group as containing a cycle the package level folds into it', () => {
    const input = codeMap(
      [
        pkgNode('py:pkg:app'),
        pkgNode('py:pkg:app.sub', 'py:pkg:app'),
        modNode('py:mod:app.sub.x', 'py:pkg:app.sub'),
        modNode('py:mod:app.a', 'py:pkg:app'),
        modNode('py:mod:app.b', 'py:pkg:app'),
      ],
      [
        importEdge('py:mod:app.a', 'py:mod:app.b'),
        importEdge('py:mod:app.b', 'py:mod:app.a'),
      ],
      [['py:mod:app.a', 'py:mod:app.b']],
    )

    const graph = project(
      input,
      options({ expanded: ['py:pkg:app'], level: 'package' }),
    )

    expect(visibleNode(graph, 'py:pkg:app')).toMatchObject({
      isGroup: true,
      containsCycle: true,
    })
  })

  it('leaves out a cycle through hidden code', () => {
    const input = codeMap(
      [
        pkgNode('py:pkg:app'),
        modNode('py:mod:app.main', 'py:pkg:app'),
        modNode('py:mod:app.test_a', 'py:pkg:app', TEST),
        modNode('py:mod:app.test_b', 'py:pkg:app', TEST),
      ],
      [
        importEdge('py:mod:app.test_a', 'py:mod:app.test_b'),
        importEdge('py:mod:app.test_b', 'py:mod:app.test_a'),
      ],
      [['py:mod:app.test_a', 'py:mod:app.test_b']],
    )

    const hidden = project(input, options())
    const shown = project(input, options({ showTests: true }))

    expect(containingCycles(hidden)).toEqual([])
    expect(containingCycles(shown)).toEqual(['py:pkg:app'])
  })
})

describe('project: truncation', () => {
  const everything = srcLayout.nodes.map((each) => each.id)

  it('cuts at maxNodes in breadth-first order', () => {
    const graph = project(
      srcLayout,
      options({ expanded: everything, showTests: true, maxNodes: 8 }),
    )

    // breadth first: the six top-level nodes, then release and shop
    expect(ids(graph)).toEqual([
      'dir:scripts',
      'py:mod:release',
      'dir:src',
      'py:pkg:shop',
      'dir:tests',
      ...EXTERNALS,
    ])
  })

  it('counts the nodes past maxNodes as truncated', () => {
    const cut = project(
      srcLayout,
      options({ expanded: everything, showTests: true, maxNodes: 8 }),
    )
    const whole = project(
      srcLayout,
      options({ expanded: everything, showTests: true }),
    )

    expect(cut.hidden.truncated).toBe(9)
    expect(whole.hidden.truncated).toBe(0)
  })

  it('shows at most MAX_VISIBLE_NODES nodes by default', () => {
    const input = codeMap(
      Array.from({ length: MAX_VISIBLE_NODES + 10 }, (_, index) =>
        extNode(`e${String(index).padStart(5, '0')}`, 'third-party'),
      ),
    )

    const graph = project(input, options())

    expect(graph.nodes).toHaveLength(MAX_VISIBLE_NODES)
    expect(graph.nodes.at(-1)?.id).toBe('py:ext:e01499')
    expect(graph.hidden.truncated).toBe(10)
  })

  it('never spends the limit on hidden nodes', () => {
    const graph = project(
      srcLayout,
      options({ expanded: everything, maxNodes: 6 }),
    )

    expect(ids(graph)).toEqual([
      'dir:scripts',
      'py:mod:release',
      'dir:src',
      ...EXTERNALS,
    ])
    expect(graph.hidden).toMatchObject({ tests: 3, truncated: 6 })
  })

  it('draws an expanded node whose children are all cut as a node, not a group', () => {
    const graph = project(
      srcLayout,
      options({ expanded: everything, maxNodes: 6 }),
    )

    expect(visibleNode(graph, 'dir:src')).toMatchObject({
      expandable: true,
      expanded: true,
      isGroup: false,
    })
    expect(visibleNode(graph, 'dir:scripts').isGroup).toBe(true)
  })

  it('drops and counts an edge with an end past maxNodes', () => {
    const graph = project(
      srcLayout,
      options({ expanded: everything, showTests: true, maxNodes: 8 }),
    )

    expect(graph.edges).toEqual([])
    expect(graph.hidden.edges).toBe(srcLayout.edges.length)
  })
})

describe('project: hidden counts', () => {
  const everything = srcLayout.nodes.map((each) => each.id)

  it('counts every node a filter hides', () => {
    const graph = project(
      srcLayout,
      options({ expanded: everything, hiddenKinds: ['external', 'stdlib'] }),
    )

    // its leaves: the three test modules and the three externals
    expect(graph.hidden).toMatchObject({
      tests: 3,
      kinds: { directory: 0, package: 0, module: 0, external: 2, stdlib: 1 },
      level: 0,
      truncated: 0,
    })
  })

  it('counts the test modules inside a closed hidden folder', () => {
    const closed = project(srcLayout, options())
    const opened = project(srcLayout, options({ expanded: ['dir:tests'] }))

    expect(closed.hidden.tests).toBe(3)
    expect(opened.hidden.tests).toBe(3)
  })

  it('leaves a test module inside a closed visible package uncounted until it opens', () => {
    const input = codeMap([
      pkgNode('py:pkg:app'),
      modNode('py:mod:app.main', 'py:pkg:app'),
      modNode('py:mod:app.test_main', 'py:pkg:app', TEST),
    ])

    const closed = project(input, options())
    const opened = project(input, options({ expanded: ['py:pkg:app'] }))

    expect(closed.hidden.tests).toBe(0)
    expect(opened.hidden.tests).toBe(1)
  })

  it('counts each hidden leaf once, under the outermost filter that hides it', () => {
    const input = codeMap([
      pkgNode('py:pkg:tests', null, TEST),
      modNode('py:mod:tests.test_a', 'py:pkg:tests', TEST),
      pkgNode('py:pkg:app'),
      modNode('py:mod:app.main', 'py:pkg:app'),
    ])

    const graph = project(
      input,
      options({
        expanded: ['py:pkg:tests', 'py:pkg:app'],
        hiddenKinds: ['package', 'module'],
      }),
    )

    expect(graph.hidden).toMatchObject({
      tests: 1,
      kinds: { directory: 0, package: 1, module: 0, external: 0, stdlib: 0 },
    })
  })

  it('counts the modules the package level hides', () => {
    const open = project(
      srcLayout,
      options({
        expanded: [
          'dir:src',
          'py:pkg:shop',
          'py:pkg:shop.models',
          'dir:scripts',
        ],
        level: 'package',
      }),
    )
    const closed = project(
      srcLayout,
      options({ expanded: ['dir:src'], level: 'package' }),
    )

    expect(open.hidden.level).toBe(5)
    expect(closed.hidden.level).toBe(0)
  })

  it('counts a module a filter hides under the filter, not the level', () => {
    const graph = project(
      srcLayout,
      options({ expanded: everything, level: 'package' }),
    )

    expect(graph.hidden).toMatchObject({ tests: 3, level: 5 })
  })

  // Brute-force oracles, independent of the projection: each walks every node's chain of
  // ancestors. A node is reached when every node above it is expanded.
  const cases = function* () {
    for (const input of [srcLayout, dddLayout, cycleLayout]) {
      const all = input.nodes.map((each) => each.id)
      for (const expanded of [[], ['dir:src'], all]) {
        for (const given of [
          options({ expanded }),
          options({ expanded, showTests: true, maxNodes: 4 }),
          options({ expanded, level: 'package', hiddenKinds: ['stdlib'] }),
          options({ expanded, hiddenKinds: ['package', 'external'] }),
          options({ expanded, hiddenKinds: ['directory', 'module'] }),
        ]) {
          yield { input, given }
        }
      }
    }
  }
  /** The node, then each node above it up to the top. */
  const chainOf = (input: CodeMapInput, node: MapNode) => {
    const byId = new Map(input.nodes.map((each) => [each.id, each]))
    const chain: MapNode[] = []
    let at: MapNode | undefined = node
    while (at !== undefined) {
      chain.push(at)
      at = at.parent === null ? undefined : byId.get(at.parent)
    }
    return chain
  }
  const isReached = (
    input: CodeMapInput,
    node: MapNode,
    given: ProjectionOptions,
  ) =>
    chainOf(input, node)
      .slice(1)
      .every((above) => given.expanded.has(above.id))
  const hiderOf = (node: MapNode, given: ProjectionOptions) => {
    if (!given.showTests && node.roles.includes('test')) return 'tests'
    const key =
      node.kind === 'external' && node.languageKind === 'stdlib'
        ? 'stdlib'
        : node.kind
    return given.hiddenKinds.has(key) ? key : null
  }

  it('counts every reached node no filter hides as shown, folded or cut', () => {
    for (const { input, given } of cases()) {
      const shown = input.nodes.filter(
        (node) =>
          isReached(input, node, given) &&
          chainOf(input, node).every((each) => hiderOf(each, given) === null),
      )

      const { nodes, hidden } = project(input, given)

      expect(nodes.length + hidden.level + hidden.truncated).toBe(shown.length)
    }
  })

  it('counts each hidden leaf under the outermost filter over it, once that node is reached', () => {
    for (const { input, given } of cases()) {
      const expected: Record<string, number> = {}
      for (const leaf of input.nodes) {
        if (leaf.kind !== 'module' && leaf.kind !== 'external') continue
        const outermost = chainOf(input, leaf).findLast(
          (each) => hiderOf(each, given) !== null,
        )
        if (outermost === undefined || !isReached(input, outermost, given)) {
          continue
        }
        const hider = hiderOf(outermost, given) ?? ''
        expected[hider] = (expected[hider] ?? 0) + 1
      }

      const { hidden } = project(input, given)

      expect({ tests: hidden.tests, ...hidden.kinds }).toEqual({
        tests: 0,
        directory: 0,
        package: 0,
        module: 0,
        external: 0,
        stdlib: 0,
        ...expected,
      })
    }
  })
})

describe('initialExpanded', () => {
  const opened = (input: CodeMapInput) => [...initialExpanded(input)].sort()

  it('opens the folders down to the packages on a first view', () => {
    expect(opened(dddLayout)).toEqual(['dir:src'])
  })

  describe('a lone package with many children', () => {
    const withModules = (count: number) =>
      codeMap([
        dirNode('dir:src'),
        pkgNode('py:pkg:big', 'dir:src'),
        ...Array.from({ length: count }, (_, index) =>
          modNode(`py:mod:big.m${index}`, 'py:pkg:big'),
        ),
      ])

    it('is named, so the first view is bounded', () => {
      expect(FIRST_VIEW_MAX_CHILDREN).toBe(30)
    })

    it('stays closed with one child more than the limit', () => {
      expect(opened(withModules(FIRST_VIEW_MAX_CHILDREN + 1))).toEqual([
        'dir:src',
      ])
    })

    it('opens at the limit', () => {
      expect(opened(withModules(FIRST_VIEW_MAX_CHILDREN))).toEqual([
        'dir:src',
        'py:pkg:big',
      ])
    })

    it('counts every direct child, subpackages included', () => {
      const input = codeMap([
        dirNode('dir:src'),
        pkgNode('py:pkg:big', 'dir:src'),
        ...Array.from({ length: FIRST_VIEW_MAX_CHILDREN }, (_, index) =>
          modNode(`py:mod:big.m${index}`, 'py:pkg:big'),
        ),
        pkgNode('py:pkg:big.sub', 'py:pkg:big'),
      ])

      expect(opened(input)).toEqual(['dir:src'])
    })

    it('does not open what lies inside a package it left closed', () => {
      const input = codeMap([
        dirNode('dir:src'),
        pkgNode('py:pkg:big', 'dir:src'),
        ...Array.from({ length: FIRST_VIEW_MAX_CHILDREN }, (_, index) =>
          modNode(`py:mod:big.m${index}`, 'py:pkg:big'),
        ),
        pkgNode('py:pkg:big.only', 'py:pkg:big'),
        modNode('py:mod:big.only.x', 'py:pkg:big.only'),
      ])

      expect(opened(input)).toEqual(['dir:src'])
    })
  })

  it('opens the lone package of each folder in a monorepo', () => {
    const input = codeMap([
      dirNode('dir:libs'),
      dirNode('dir:libs/a', 'dir:libs'),
      sourceRootNode('dir:libs/a/src', 'dir:libs/a'),
      pkgNode('py:pkg:a', 'dir:libs/a/src'),
      modNode('py:mod:a.core', 'py:pkg:a'),
      dirNode('dir:libs/b', 'dir:libs'),
      sourceRootNode('dir:libs/b/src', 'dir:libs/b'),
      pkgNode('py:pkg:b', 'dir:libs/b/src'),
      modNode('py:mod:b.core', 'py:pkg:b'),
    ])

    expect(opened(input)).toEqual([
      'dir:libs',
      'dir:libs/a',
      'dir:libs/a/src',
      'dir:libs/b',
      'dir:libs/b/src',
      'py:pkg:a',
      'py:pkg:b',
    ])
  })

  it('opens a package that its container holds alone, and so on down', () => {
    expect(opened(srcLayout)).toEqual([
      'dir:scripts',
      'dir:src',
      'dir:tests',
      'dir:tests/unit',
      'py:pkg:shop',
      'py:pkg:shop.models',
    ])
    expect(opened(cycleLayout)).toEqual(['py:pkg:loop'])
  })

  it('leaves test packages out of the count, as test code starts hidden', () => {
    const input = codeMap([
      pkgNode('py:pkg:app'),
      modNode('py:mod:app.main', 'py:pkg:app'),
      pkgNode('py:pkg:tests', null, TEST),
      modNode('py:mod:tests.test_main', 'py:pkg:tests', TEST),
    ])

    expect(opened(input)).toEqual(['py:pkg:app'])
  })

  it('opens no folder below a package', () => {
    const input = codeMap([
      pkgNode('py:pkg:app'),
      pkgNode('py:pkg:app.core', 'py:pkg:app'),
      pkgNode('py:pkg:app.api', 'py:pkg:app'),
      dirNode('dir:app/2024', 'py:pkg:app'),
      scriptNode('py:mod:fix', 'dir:app/2024'),
    ])

    expect(opened(input)).toEqual(['py:pkg:app'])
  })

  describe('the first view budget', () => {
    const ownNodes = (graph: VisibleGraph) =>
      graph.nodes.filter((node) => node.kind !== 'external')
    const shown = (input: CodeMapInput) =>
      project(input, options({ expanded: [...initialExpanded(input)] }))
    const packagesOpened = (input: CodeMapInput) =>
      [...initialExpanded(input)].filter((id) => id.startsWith('py:pkg:'))

    it('is named, so the first view is bounded as a whole', () => {
      expect(FIRST_VIEW_NODE_BUDGET).toBe(40)
    })

    it('opens none of five lone packages that would not fit together, and shows at most 40 nodes', () => {
      const input = mediumLayout([20, 22, 24, 26, 28])

      expect(packagesOpened(input)).toEqual([])
      expect(shown(input).nodes.length).toBeLessThanOrEqual(
        FIRST_VIEW_NODE_BUDGET,
      )
    })

    it('still opens the folders down to the packages when no package fits', () => {
      expect(
        [...initialExpanded(mediumLayout([20, 22, 24, 26, 28]))].sort(),
      ).toEqual([
        'dir:apps',
        'dir:apps/engine',
        'dir:apps/engine/src',
        'dir:packages',
        'dir:packages/lib1',
        'dir:packages/lib1/src',
        'dir:packages/lib2',
        'dir:packages/lib2/src',
        'dir:packages/lib3',
        'dir:packages/lib3/src',
        'dir:packages/lib4',
        'dir:packages/lib4/src',
        'dir:scripts',
        'dir:scripts/agent',
        'dir:scripts/git',
        'dir:tests',
      ])
    })

    it('skips a package that does not fit and opens a later one that does, in breadth-first order', () => {
      // 22 nodes stand once the folders are open: the first 12 fits (34), the next two do not (46),
      // the first 5 fits (39) and the second does not (44)
      const input = mediumLayout([12, 12, 12, 5, 5])

      expect(packagesOpened(input)).toEqual(['py:pkg:engine', 'py:pkg:lib3'])
      expect(ownNodes(shown(input)).length).toBeLessThanOrEqual(
        FIRST_VIEW_NODE_BUDGET,
      )
    })

    it('opens every folder before any package, however shallow the package', () => {
      // `app` is at the top and `tools/a` is two folders down, but the folders go first and use the
      // room: 2 nodes at the top, 1 for `tools/a`, and its 20 modules make 23, so `app`'s 25 do not fit
      const input = codeMap([
        pkgNode('py:pkg:app', null, { path: 'app' }),
        ...Array.from({ length: 25 }, (_, index) =>
          modNode(`py:mod:app.m${index}`, 'py:pkg:app'),
        ),
        dirNode('dir:tools'),
        dirNode('dir:tools/a', 'dir:tools'),
        ...Array.from({ length: 20 }, (_, index) =>
          scriptNode(`py:mod:t${index}`, 'dir:tools/a'),
        ),
      ])

      expect([...initialExpanded(input)].sort()).toEqual([
        'dir:tools',
        'dir:tools/a',
      ])
    })

    it('does not count outside packages, which every first view shows whatever it opens', () => {
      const withOutside = codeMap([
        dirNode('dir:src'),
        pkgNode('py:pkg:app', 'dir:src', { path: 'src/app' }),
        ...Array.from({ length: 10 }, (_, index) =>
          modNode(`py:mod:app.m${index}`, 'py:pkg:app'),
        ),
        ...Array.from({ length: 60 }, (_, index) =>
          extNode(`lib${index}`, 'third-party'),
        ),
      ])

      expect([...initialExpanded(withOutside)].sort()).toEqual([
        'dir:src',
        'py:pkg:app',
      ])
    })

    it('does not count test code, which starts hidden, and opens its folders for nothing', () => {
      const input = codeMap([
        dirNode('dir:src'),
        pkgNode('py:pkg:app', 'dir:src', { path: 'src/app' }),
        ...Array.from({ length: 30 }, (_, index) =>
          modNode(`py:mod:app.m${index}`, 'py:pkg:app'),
        ),
        dirNode('dir:tests', null, TEST),
        ...Array.from({ length: 60 }, (_, index) =>
          scriptNode(`py:mod:test_${index}`, 'dir:tests', TEST),
        ),
      ])

      expect([...initialExpanded(input)].sort()).toEqual([
        'dir:src',
        'dir:tests',
        'py:pkg:app',
      ])
    })

    it('opens nothing when the top alone is more than the budget', () => {
      const input = codeMap([
        dirNode('dir:src'),
        pkgNode('py:pkg:app', 'dir:src', { path: 'src/app' }),
        ...Array.from({ length: FIRST_VIEW_NODE_BUDGET + 1 }, (_, index) =>
          scriptNode(`py:mod:s${index}`),
        ),
      ])

      expect([...initialExpanded(input)]).toEqual([])
    })
  })
})
