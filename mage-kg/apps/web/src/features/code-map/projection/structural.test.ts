import { describe, expect, it } from 'vitest'
import {
  codeMap,
  cycleLayout,
  dirNode,
  extNode,
  hiddenCounts,
  ids,
  importEdge,
  modNode,
  pkgNode,
  scriptNode,
  TEST,
} from './fixtures'
import { MAX_VISIBLE_NODES, project } from './project'
import {
  componentNodeId,
  isModelNodeId,
  NOT_IN_THE_MODEL,
  projectStructural,
  UNMAPPED_NODE_ID,
} from './structural'
import {
  dddCode,
  dddModel,
  dependsOn,
  flatCode,
  flatModel,
  structuralOptions,
} from './structuralFixtures'
import type { StructuralInput } from './structuralTypes'
import type { CodeMapInput, MapNodeKind, VisibleGraph } from './types'

/** A visible edge's id: its two ends as a JSON array, so no two pairs share one. */
const edgeId = (source: string, target: string) =>
  JSON.stringify([source, target])

const component = componentNodeId

describe('the ids of the model’s own nodes', () => {
  it('are told from a code node’s id, which starts with its scheme', () => {
    expect(isModelNodeId(componentNodeId('modules.catalog'))).toBe(true)
    expect(isModelNodeId(UNMAPPED_NODE_ID)).toBe(true)
    expect(isModelNodeId('py:mod:shop.models~2')).toBe(false)
    expect(isModelNodeId('dir:src')).toBe(false)
    expect(isModelNodeId('py:ext:fastapi')).toBe(false)
  })
})

function visibleNode(graph: VisibleGraph<MapNodeKind>, id: string) {
  const found = graph.nodes.find((each) => each.id === id)
  if (found === undefined) throw new Error(`${id} is not visible`)
  return found
}

function edge(
  graph: VisibleGraph<MapNodeKind>,
  source: string,
  target: string,
) {
  const found = graph.edges.find((each) => each.id === edgeId(source, target))
  if (found === undefined) throw new Error(`${source} → ${target} is not drawn`)
  return found
}

function pairs(graph: VisibleGraph<MapNodeKind>, kind: 'import' | 'relation') {
  return graph.edges
    .filter((each) => each.kind === kind)
    .map((each) => [each.source, each.target])
}

/** A model of one top-level component, realized by the folder of its name, with the members the
 * engine lists for it. */
function oneComponent(
  id: string,
  modules: string[],
  folders: string[] = [],
): StructuralInput {
  return {
    components: [
      {
        id,
        label: id,
        parent: null,
        realizedBy: [{ kind: 'folder', path: id }],
        files: modules.length,
        modules,
        folders,
        realized: true,
      },
    ],
    relations: [],
  }
}

/** Every package and folder of the code open: what `project` counts with nothing left closed. */
function allOpen(input: CodeMapInput): string[] {
  return input.nodes
    .filter((node) => node.kind === 'package' || node.kind === 'directory')
    .map((node) => node.id)
}

describe('projectStructural: outlines', () => {
  it('regroups modules into component outlines', () => {
    const graph = projectStructural(dddCode, dddModel, structuralOptions())

    expect(
      visibleNode(graph, component('modules.catalog.domain')),
    ).toMatchObject({ kind: 'component', name: 'domain', isGroup: true })
    expect(
      visibleNode(graph, 'py:mod:modules.catalog.domain.product').group,
    ).toBe(component('modules.catalog.domain'))
    expect(
      graph.nodes.filter(
        (node) => node.kind === 'package' || node.kind === 'directory',
      ),
    ).toEqual([])
  })

  it("nests contained components inside their parent's outline", () => {
    const graph = projectStructural(dddCode, dddModel, structuralOptions())

    expect(ids(graph)).toEqual([
      component('api'),
      'py:mod:api.__main__',
      'py:mod:api.main',
      'py:mod:api.routes',
      component('modules.catalog'),
      component('modules.catalog.application'),
      'py:mod:modules.catalog.application.list_products',
      component('modules.catalog.domain'),
      'py:mod:modules.catalog.domain.product',
      component('modules.catalog.infrastructure'),
      'py:mod:modules.catalog.infrastructure.repo',
      component('modules.ordering'),
      component('modules.ordering.application'),
      'py:mod:modules.ordering.application.place',
      component('seedwork'),
      'py:mod:seedwork.entity',
      'py:ext:dataclasses',
      'py:ext:fastapi',
    ])
    for (const part of ['application', 'domain', 'infrastructure']) {
      expect(
        visibleNode(graph, component(`modules.catalog.${part}`)),
      ).toMatchObject({
        group: component('modules.catalog'),
        parent: component('modules.catalog'),
        depth: 1,
        isGroup: true,
      })
    }
    expect(visibleNode(graph, component('modules.catalog'))).toMatchObject({
      group: null,
      parent: null,
      depth: 0,
      isGroup: true,
      component: { realized: true, parts: 3 },
    })
    expect(
      visibleNode(graph, 'py:mod:modules.catalog.application.list_products'),
    ).toMatchObject({
      group: component('modules.catalog.application'),
      depth: 2,
    })
  })

  it('draws relations between outlines with their import counts', () => {
    const graph = projectStructural(dddCode, dddModel, structuralOptions())

    expect(pairs(graph, 'relation')).toEqual(
      [
        ['api', 'modules.catalog'],
        ['modules.catalog', 'modules.ordering'],
        ['modules.catalog', 'seedwork'],
        ['modules.catalog.application', 'modules.catalog.domain'],
        ['modules.catalog.domain', 'modules.catalog.infrastructure'],
        ['modules.ordering', 'modules.catalog'],
      ]
        .map(([source, target]) => [component(source), component(target)])
        .sort((a, b) => (JSON.stringify(a) < JSON.stringify(b) ? -1 : 1)),
    )
    expect(
      edge(graph, component('api'), component('modules.catalog')),
    ).toMatchObject({ kind: 'relation', count: 1, typeOnly: false })
  })

  it('folds imports that cross components into the relation', () => {
    const graph = projectStructural(dddCode, dddModel, structuralOptions())

    // every import between two components lifts to one of the six relations
    const crossing = graph.edges.filter(
      (each) =>
        each.kind === 'import' &&
        each.source.startsWith('py:mod:') &&
        each.target.startsWith('py:mod:'),
    )
    expect(crossing.map((each) => [each.source, each.target])).toEqual([
      ['py:mod:api.main', 'py:mod:api.routes'],
    ])
    expect(graph.hidden.edges).toBe(0)
  })

  it('keeps a crossing import the model has no relation for as a module edge', () => {
    // a model derived before product.py imported seedwork: its relation is not there
    const stale: StructuralInput = {
      ...dddModel,
      relations: dddModel.relations.filter(
        (each) => each.target !== 'seedwork',
      ),
    }
    const graph = projectStructural(dddCode, stale, structuralOptions())

    expect(
      edge(
        graph,
        'py:mod:modules.catalog.domain.product',
        'py:mod:seedwork.entity',
      ),
    ).toMatchObject({ kind: 'import', count: 1 })
    expect(pairs(graph, 'relation')).toHaveLength(5)
  })

  it('draws a relation whose every import is type-only as type-only', () => {
    const model: StructuralInput = {
      ...dddModel,
      relations: dddModel.relations.map((each) =>
        each.target === 'seedwork' ? { ...each, typeOnly: true } : each,
      ),
    }
    const graph = projectStructural(dddCode, model, structuralOptions())

    expect(
      edge(graph, component('modules.catalog'), component('seedwork')),
    ).toMatchObject({ kind: 'relation', typeOnly: true })
    expect(
      edge(graph, component('api'), component('modules.catalog')).typeOnly,
    ).toBe(false)
  })

  it('keeps imports within one component as module edges', () => {
    const graph = projectStructural(dddCode, dddModel, structuralOptions())

    expect(edge(graph, 'py:mod:api.main', 'py:mod:api.routes')).toMatchObject({
      kind: 'import',
      count: 1,
      typeOnly: false,
    })
  })

  it("draws a package's own imports at its component's outline", () => {
    const graph = projectStructural(flatCode, flatModel, structuralOptions())

    const inEdgeOrder = (expected: string[][]) =>
      expected.sort((a, b) => (JSON.stringify(a) < JSON.stringify(b) ? -1 : 1))
    expect(pairs(graph, 'import')).toEqual(
      inEdgeOrder([
        ['py:mod:app.core.db', 'py:ext:sqlite3'],
        ['py:mod:fix', 'py:mod:app.core.db'],
        ['py:mod:run', 'py:ext:sys'],
        ['py:mod:run', 'py:mod:app.core.db'],
        ['py:mod:run', 'py:mod:shop.items'],
        // `from shop import …` and `from shop import extras`: the packages' own files
        ['py:mod:run', component('shop')],
        ['py:mod:run', component('shop.extras')],
        ['py:mod:setup', 'py:ext:setuptools'],
        ['py:mod:shop.__main__', 'py:mod:shop.cart'],
        ['py:mod:shop.__main__', component('shop')],
        ['py:mod:shop.cart', 'py:mod:shop.items'],
        [component('shop'), 'py:mod:shop.cart'],
        // between a container and its part: internal to `shop` (ruling R3), so no relation
        [component('shop'), component('shop.models')],
      ]),
    )
    expect(pairs(graph, 'relation')).toEqual([
      [component('shop'), component('legacy')],
    ])
  })

  it('puts a package the engine lists for a component in it, below a folder or not', () => {
    // the engine lists `tools` (below the folder `app/2024`) with `app`
    const code = codeMap(
      [
        pkgNode('py:pkg:app', null, { path: 'app' }),
        dirNode('dir:app/2024', 'py:pkg:app'),
        pkgNode('py:pkg:tools', 'dir:app/2024', { path: 'app/2024/tools' }),
        modNode('py:mod:tools.fix', 'py:pkg:tools'),
        modNode('py:mod:app.core', 'py:pkg:app'),
      ],
      [importEdge('py:pkg:tools', 'py:mod:app.core')],
    )
    const graph = projectStructural(
      code,
      oneComponent('app', ['py:mod:app.core'], ['py:pkg:app', 'py:pkg:tools']),
      structuralOptions(),
    )

    expect(pairs(graph, 'import')).toEqual([
      [component('app'), 'py:mod:app.core'],
    ])
  })

  it('a package stands at the outline of the component that lists it', () => {
    // shop.extras is no component here: the engine lists it with `shop`, and its package file (a
    // function) counts toward `shop`
    const model: StructuralInput = {
      ...flatModel,
      components: flatModel.components
        .filter((each) => each.id !== 'shop.extras')
        .map((each) =>
          each.id === 'shop'
            ? { ...each, folders: [...each.folders, 'py:pkg:shop.extras'] }
            : each,
        ),
    }
    const graph = projectStructural(
      flatCode,
      model,
      structuralOptions({ showTests: true }),
    )

    expect(visibleNode(graph, component('shop')).counts).toEqual({
      modules: 4,
      classes: 5,
      functions: 3,
    })
    expect(pairs(graph, 'import')).toContainEqual([
      'py:mod:run',
      component('shop'),
    ])
    expect(
      graph.nodes.some((each) => each.id === component('shop.extras')),
    ).toBe(false)
  })

  it('a package no component lists is not in the model', () => {
    const model = oneComponent('elsewhere', [])
    const graph = projectStructural(dddCode, model, structuralOptions())

    expect(visibleNode(graph, UNMAPPED_NODE_ID).counts.modules).toBe(8)
  })

  it('a module is placed by the model’s modules list, not by its folder', () => {
    // the model lists api.main under seedwork, though api's folder holds it
    const model: StructuralInput = {
      ...dddModel,
      components: dddModel.components.map((each) =>
        each.id === 'api'
          ? {
              ...each,
              modules: each.modules.filter((m) => m !== 'py:mod:api.main'),
            }
          : each.id === 'seedwork'
            ? { ...each, modules: [...each.modules, 'py:mod:api.main'] }
            : each,
      ),
    }
    const graph = projectStructural(dddCode, model, structuralOptions())

    expect(visibleNode(graph, 'py:mod:api.main').group).toBe(
      component('seedwork'),
    )
  })

  it('a file rule’s module sits in its component though its folder belongs to another', () => {
    const model: StructuralInput = {
      ...dddModel,
      components: [
        ...dddModel.components.map((each) =>
          each.id === 'api'
            ? {
                ...each,
                modules: each.modules.filter((m) => m !== 'py:mod:api.main'),
              }
            : each,
        ),
        {
          id: 'entry',
          label: 'entry',
          parent: null,
          realizedBy: [{ kind: 'file', path: 'src/api/main.py' }],
          files: 1,
          modules: ['py:mod:api.main'],
          folders: [],
          realized: true,
        },
      ],
    }
    const graph = projectStructural(dddCode, model, structuralOptions())

    expect(visibleNode(graph, 'py:mod:api.main').group).toBe(component('entry'))
    expect(visibleNode(graph, 'py:mod:api.routes').group).toBe(component('api'))
  })

  it('never puts a test package in a component', () => {
    const code = codeMap(
      [
        pkgNode('py:pkg:app', null, { path: 'app' }),
        modNode('py:mod:app.core', 'py:pkg:app'),
        pkgNode('py:pkg:app.tests', 'py:pkg:app', {
          ...TEST,
          path: 'app/tests',
        }),
        modNode('py:mod:app.tests.test_core', 'py:pkg:app.tests', TEST),
      ],
      [importEdge('py:pkg:app.tests', 'py:mod:app.core')],
    )
    const model = oneComponent('app', ['py:mod:app.core'])

    const shown = projectStructural(
      code,
      model,
      structuralOptions({ showTests: true }),
    )
    expect(pairs(shown, 'import')).toEqual([
      [UNMAPPED_NODE_ID, 'py:mod:app.core'],
    ])
    const hidden = projectStructural(code, model, structuralOptions())
    expect(hidden.edges).toEqual([])
    expect(hidden.hidden).toEqual(hiddenCounts({ tests: 1, edges: 1 }))
  })

  it('puts unmapped modules in Not in the model', () => {
    const graph = projectStructural(flatCode, flatModel, structuralOptions())

    expect(visibleNode(graph, UNMAPPED_NODE_ID)).toMatchObject({
      kind: 'unmapped',
      name: NOT_IN_THE_MODEL,
      group: null,
      isGroup: true,
    })
    expect(NOT_IN_THE_MODEL).toBe('Not in the model')
    expect(
      graph.nodes
        .filter((node) => node.group === UNMAPPED_NODE_ID)
        .map((node) => node.id),
    ).toEqual([
      'py:mod:conf',
      'py:mod:fix',
      'py:mod:ref',
      'py:mod:run',
      'py:mod:setup',
    ])
  })

  it('has no Not in the model group when every module is mapped', () => {
    const graph = projectStructural(dddCode, dddModel, structuralOptions())

    expect(ids(graph)).not.toContain(UNMAPPED_NODE_ID)
  })

  it('has no Not in the model group while the filters hide all it holds', () => {
    // py-src's unmapped code is test code and one script
    const code = codeMap([
      pkgNode('py:pkg:shop', null),
      modNode('py:mod:shop.orders', 'py:pkg:shop'),
      dirNode('dir:tests', null, TEST),
      modNode('py:mod:test_orders', 'dir:tests', TEST),
    ])
    const model = oneComponent('shop', ['py:mod:shop.orders'])

    const hidden = projectStructural(code, model, structuralOptions())
    expect(ids(hidden)).toEqual([component('shop'), 'py:mod:shop.orders'])
    expect(hidden.hidden.tests).toBe(1)
    const shown = projectStructural(
      code,
      model,
      structuralOptions({ showTests: true }),
    )
    expect(visibleNode(shown, 'py:mod:test_orders').group).toBe(
      UNMAPPED_NODE_ID,
    )
  })

  it('puts all the code in Not in the model when the model has no component', () => {
    // like py-root-package: an __init__.py at the root makes modules of no package
    const code = codeMap(
      [
        modNode('py:mod:__init__', null),
        modNode('py:mod:a', null),
        modNode('py:mod:b', null),
      ],
      [importEdge('py:mod:a', 'py:mod:b')],
    )
    const empty: StructuralInput = { components: [], relations: [] }

    const graph = projectStructural(code, empty, structuralOptions())
    expect(ids(graph)).toEqual([
      UNMAPPED_NODE_ID,
      'py:mod:__init__',
      'py:mod:a',
      'py:mod:b',
    ])
    expect(pairs(graph, 'import')).toEqual([['py:mod:a', 'py:mod:b']])
    expect(
      projectStructural(code, empty, structuralOptions({ code: false })),
    ).toEqual({ nodes: [], edges: [], hidden: hiddenCounts() })
  })

  it('draws an unrealized component as an empty outline', () => {
    const graph = projectStructural(flatCode, flatModel, structuralOptions())

    expect(visibleNode(graph, component('legacy'))).toMatchObject({
      kind: 'component',
      name: 'legacy',
      group: null,
      isGroup: false,
      component: { realized: false, parts: 0 },
      counts: { modules: 0, classes: 0, functions: 0 },
    })
    expect(
      graph.nodes.filter((node) => node.group === component('legacy')),
    ).toEqual([])
  })
})

describe('projectStructural: cycles', () => {
  it('marks the components on a cycle of relations', () => {
    for (const code of [true, false]) {
      const graph = projectStructural(
        dddCode,
        dddModel,
        structuralOptions({ code }),
      )
      const onCycle = graph.nodes
        .filter((node) => node.inCycle)
        .map((node) => node.id)
      expect(onCycle).toEqual([
        component('modules.catalog'),
        component('modules.ordering'),
      ])
    }
  })

  it('lets a type-only relation close a cycle of relations, as the model counts it', () => {
    // ruling 8: type-only imports count for a relation, so the model's cycle question stands
    const model: StructuralInput = {
      ...dddModel,
      relations: dddModel.relations.map((each) =>
        each.source === 'modules.catalog' && each.target === 'modules.ordering'
          ? { ...each, typeOnly: true }
          : each,
      ),
    }
    const graph = projectStructural(dddCode, model, structuralOptions())

    expect(
      graph.nodes.filter((node) => node.inCycle).map((node) => node.id),
    ).toEqual([component('modules.catalog'), component('modules.ordering')])
  })

  it('marks a component that holds a cycle folded inside it', () => {
    // like py-cycle: loop.a and loop.b import each other, all inside one component
    const model = oneComponent('loop', [
      'py:mod:loop.a',
      'py:mod:loop.b',
      'py:mod:loop.c',
    ])
    const open = projectStructural(cycleLayout, model, structuralOptions())
    expect(visibleNode(open, component('loop')).containsCycle).toBe(false)
    expect(
      open.nodes.filter((node) => node.inCycle).map((node) => node.id),
    ).toEqual(['py:mod:loop.a', 'py:mod:loop.b'])

    for (const given of [{ level: 'package' as const }, { code: false }]) {
      const folded = projectStructural(
        cycleLayout,
        model,
        structuralOptions(given),
      )
      expect(visibleNode(folded, component('loop')).containsCycle).toBe(true)
      // py-ddd's cycle runs through two components: no one component holds it
      const ddd = projectStructural(dddCode, dddModel, structuralOptions(given))
      expect(ddd.nodes.filter((node) => node.containsCycle)).toEqual([])
    }
  })
})

describe('projectStructural: truncation', () => {
  it('cuts at maxNodes in breadth-first order and counts what it leaves out', () => {
    const graph = projectStructural(
      dddCode,
      dddModel,
      structuralOptions({ maxNodes: 6 }),
    )

    // the top level: four components and the two externals
    expect(ids(graph)).toEqual([
      component('api'),
      component('modules.catalog'),
      component('modules.ordering'),
      component('seedwork'),
      'py:ext:dataclasses',
      'py:ext:fastapi',
    ])
    expect(graph.nodes.every((node) => !node.isGroup)).toBe(true)
    expect(pairs(graph, 'relation')).toHaveLength(4)
    // the two relations between catalog's parts, api.main → api.routes and the two imports of
    // externals; the crossing imports are in their relations, never counted
    expect(graph.hidden).toEqual(hiddenCounts({ truncated: 12, edges: 5 }))

    const collapsed = projectStructural(
      dddCode,
      dddModel,
      structuralOptions({ code: false, maxNodes: 2 }),
    )
    expect(ids(collapsed)).toEqual([
      component('api'),
      component('modules.catalog'),
    ])
    expect(collapsed.hidden).toEqual(hiddenCounts({ truncated: 2, edges: 3 }))
  })

  it('shows at most MAX_VISIBLE_NODES nodes by default', () => {
    const modules = Array.from({ length: MAX_VISIBLE_NODES + 10 }, (_, index) =>
      modNode(`py:mod:big.m${String(index).padStart(5, '0')}`, 'py:pkg:big'),
    )
    const code = codeMap([pkgNode('py:pkg:big', null), ...modules])
    const graph = projectStructural(
      code,
      oneComponent(
        'big',
        modules.map((each) => each.id),
      ),
      structuralOptions(),
    )

    // the outline is one of them
    expect(graph.nodes).toHaveLength(MAX_VISIBLE_NODES)
    expect(graph.hidden.truncated).toBe(11)
  })

  it('draws a component of more modules than one call takes arguments', () => {
    const size = 200_000
    const modules = Array.from({ length: size }, (_, index) =>
      modNode(`py:mod:big.m${String(index).padStart(6, '0')}`, 'py:pkg:big'),
    )
    const code = codeMap([pkgNode('py:pkg:big', null), ...modules])
    const graph = projectStructural(
      code,
      oneComponent(
        'big',
        modules.map((each) => each.id),
      ),
      structuralOptions(),
    )

    expect(graph.nodes).toHaveLength(MAX_VISIBLE_NODES)
    expect(graph.hidden.truncated).toBe(size + 1 - MAX_VISIBLE_NODES)
  })

  it('never spends the limit on hidden nodes', () => {
    // breadth first: the top's seven, core, shop's six, then Not in the model's modules, where
    // the hidden shop.cart_test comes first
    const graph = projectStructural(
      flatCode,
      flatModel,
      structuralOptions({ maxNodes: 15 }),
    )

    expect(ids(graph)).toContain('py:mod:conf')
    expect(graph.hidden).toMatchObject({ tests: 1, truncated: 5 })
  })
})

describe('projectStructural: the level', () => {
  it('folds the modules into their outlines at the package level', () => {
    const graph = projectStructural(
      dddCode,
      dddModel,
      structuralOptions({ level: 'package' }),
    )

    expect(graph.nodes.filter((node) => node.kind === 'module')).toEqual([])
    expect(visibleNode(graph, component('api')).isGroup).toBe(false)
    expect(visibleNode(graph, component('modules.catalog')).isGroup).toBe(true)
    // api.main → api.routes is inside api now; the externals' imports leave the outlines
    expect(pairs(graph, 'import')).toEqual([
      [component('api'), 'py:ext:fastapi'],
      [component('modules.catalog.domain'), 'py:ext:dataclasses'],
    ])
    expect(pairs(graph, 'relation')).toHaveLength(6)
    expect(graph.hidden).toEqual(hiddenCounts({ level: 8 }))
  })

  it('folds unmapped modules into Not in the model at the package level', () => {
    const given = structuralOptions({ level: 'package' })
    const graph = projectStructural(flatCode, flatModel, given)

    expect(visibleNode(graph, UNMAPPED_NODE_ID).isGroup).toBe(false)
    // run → shop.items and run → shop's own file
    expect(edge(graph, UNMAPPED_NODE_ID, component('shop'))).toMatchObject({
      kind: 'import',
      count: 2,
    })
    expect(graph.hidden.level).toBe(
      project(flatCode, { ...given, expanded: new Set(allOpen(flatCode)) })
        .hidden.level,
    )
    expect(graph.hidden.level).toBe(10)
    // the hidden shop.cart_test's three imports land on that drawn pair: nothing is left out
    expect(graph.hidden.edges).toBe(0)
  })

  describe('imports merged into one pair', () => {
    // release.py and tool.py import shop's modules only in `if TYPE_CHECKING:`, report.py at run
    // time; both of shop's modules import `typing` only for types
    const code = codeMap(
      [
        pkgNode('py:pkg:shop', null),
        modNode('py:mod:shop.customers', 'py:pkg:shop'),
        modNode('py:mod:shop.orders', 'py:pkg:shop'),
        dirNode('dir:scripts'),
        scriptNode('py:mod:release', 'dir:scripts'),
        scriptNode('py:mod:report', 'dir:scripts'),
        scriptNode('py:mod:tool', 'dir:scripts'),
        extNode('typing', 'stdlib'),
      ],
      [
        importEdge('py:mod:release', 'py:mod:shop.orders', { typeOnly: true }),
        importEdge('py:mod:report', 'py:mod:shop.customers'),
        importEdge('py:mod:tool', 'py:mod:shop.orders', { typeOnly: true }),
        importEdge('py:mod:shop.customers', 'py:ext:typing', {
          typeOnly: true,
        }),
        importEdge('py:mod:shop.orders', 'py:ext:typing', { typeOnly: true }),
      ],
    )
    const model = oneComponent('shop', [
      'py:mod:shop.customers',
      'py:mod:shop.orders',
    ])
    const graph = projectStructural(
      code,
      model,
      structuralOptions({ level: 'package' }),
    )

    it('is not type-only when one of them runs', () => {
      expect(edge(graph, UNMAPPED_NODE_ID, component('shop'))).toMatchObject({
        count: 3,
        typeOnly: false,
      })
    })

    it('is type-only when every one of them is', () => {
      expect(edge(graph, component('shop'), 'py:ext:typing')).toMatchObject({
        count: 2,
        typeOnly: true,
      })
    })
  })
})

describe('projectStructural: counts', () => {
  it("counts a component's member code and its parts'", () => {
    const graph = projectStructural(
      flatCode,
      flatModel,
      structuralOptions({ showTests: true }),
    )
    const counts = (id: string) => visibleNode(graph, id).counts

    // shop's own modules (cart_test is a test: unmapped), and its parts' packages: shop.models'
    // __init__.py defines two classes and shop.extras' one function
    expect(counts(component('shop'))).toEqual({
      modules: 4,
      classes: 5,
      functions: 3,
    })
    expect(counts(component('shop.models'))).toEqual({
      modules: 0,
      classes: 2,
      functions: 0,
    })
    expect(counts(component('shop.extras'))).toEqual({
      modules: 0,
      classes: 0,
      functions: 1,
    })
    // app.core.db, through its part; fix.py in app/2024 is no part of app
    expect(counts(component('app'))).toEqual({
      modules: 1,
      classes: 0,
      functions: 1,
    })
    expect(counts(UNMAPPED_NODE_ID)).toEqual({
      modules: 6,
      classes: 0,
      functions: 3,
    })
  })
})

describe('projectStructural: parts and order', () => {
  it('counts every component a component contains, at any depth', () => {
    // seedwork moved inside catalog's domain: catalog holds four parts, domain one
    const model: StructuralInput = {
      ...dddModel,
      components: dddModel.components.map((each) =>
        each.id === 'seedwork'
          ? { ...each, parent: 'modules.catalog.domain' }
          : each,
      ),
    }
    const graph = projectStructural(dddCode, model, structuralOptions())

    expect(visibleNode(graph, component('modules.catalog')).component).toEqual({
      realized: true,
      parts: 4,
    })
    expect(
      visibleNode(graph, component('modules.catalog.domain')).component,
    ).toEqual({ realized: true, parts: 1 })
    expect(visibleNode(graph, component('seedwork'))).toMatchObject({
      group: component('modules.catalog.domain'),
      depth: 2,
    })
  })

  it("gives a component its package's path, so two of one label are told apart", () => {
    // like py-multi-root: `shared` under two source roots, the second named `shared~2`
    const code = codeMap([
      dirNode('dir:packages/alpha/src'),
      pkgNode('py:pkg:shared', 'dir:packages/alpha/src', {
        path: 'packages/alpha/src/shared',
      }),
      modNode('py:mod:shared.util', 'py:pkg:shared'),
      dirNode('dir:packages/beta/src'),
      pkgNode('py:pkg:shared~2', 'dir:packages/beta/src', {
        path: 'packages/beta/src/shared',
      }),
      modNode('py:mod:shared~2.util', 'py:pkg:shared~2'),
    ])
    const model: StructuralInput = {
      components: [
        {
          id: 'shared',
          label: 'shared',
          parent: null,
          realizedBy: [{ kind: 'folder', path: 'packages/alpha/src/shared' }],
          files: 1,
          modules: ['py:mod:shared.util'],
          folders: [],
          realized: true,
        },
        {
          id: 'shared-7e2',
          label: 'shared',
          parent: null,
          realizedBy: [{ kind: 'folder', path: 'packages/beta/src/shared' }],
          files: 1,
          modules: ['py:mod:shared~2.util'],
          folders: [],
          realized: true,
        },
      ],
      relations: [],
    }
    const graph = projectStructural(
      code,
      model,
      structuralOptions({ code: false }),
    )

    expect(graph.nodes.map((node) => [node.name, node.path])).toEqual([
      ['shared', 'packages/alpha/src/shared'],
      ['shared', 'packages/beta/src/shared'],
    ])
    // a component whose package is gone has no path
    const flat = projectStructural(flatCode, flatModel, structuralOptions())
    expect(visibleNode(flat, component('legacy')).path).toBeNull()
  })

  it('orders components by their labels, then their ids', () => {
    const model: StructuralInput = {
      ...dddModel,
      components: dddModel.components.map((each) =>
        each.id === 'seedwork' ? { ...each, label: 'base' } : each,
      ),
    }
    const graph = projectStructural(
      dddCode,
      model,
      structuralOptions({ code: false }),
    )

    expect(graph.nodes.map((node) => node.name)).toEqual([
      'api',
      'base',
      'catalog',
      'ordering',
    ])
  })
})

describe('projectStructural: Code off', () => {
  it('collapses components to single nodes when Code is off', () => {
    const graph = projectStructural(
      dddCode,
      dddModel,
      structuralOptions({ code: false }),
    )

    expect(ids(graph)).toEqual([
      component('api'),
      component('modules.catalog'),
      component('modules.ordering'),
      component('seedwork'),
    ])
    for (const each of graph.nodes) {
      expect(each).toMatchObject({ isGroup: false, group: null, depth: 0 })
    }
    expect(graph.nodes.map((each) => [each.name, each.counts.modules])).toEqual(
      [
        ['api', 3],
        ['catalog', 3],
        ['ordering', 1],
        ['seedwork', 1],
      ],
    )
    expect(graph.edges.every((each) => each.kind === 'relation')).toBe(true)
    expect(graph.edges.map((each) => [each.source, each.target])).toEqual([
      [component('api'), component('modules.catalog')],
      [component('modules.catalog'), component('modules.ordering')],
      [component('modules.catalog'), component('seedwork')],
      [component('modules.ordering'), component('modules.catalog')],
    ])
  })

  it('draws no code with Code off, and its filters hide nothing', () => {
    const graph = projectStructural(
      flatCode,
      flatModel,
      structuralOptions({ code: false, hiddenKinds: ['external', 'stdlib'] }),
    )

    // no Not in the model and no externals: they are code
    expect(ids(graph)).toEqual([
      component('app'),
      component('legacy'),
      component('shop'),
    ])
    expect(visibleNode(graph, component('legacy')).component).toEqual({
      realized: false,
      parts: 0,
    })
    expect(graph.edges).toEqual([
      {
        id: edgeId(component('shop'), component('legacy')),
        source: component('shop'),
        target: component('legacy'),
        count: 0,
        typeOnly: false,
        kind: 'relation',
      },
    ])
    expect(graph.hidden).toEqual(hiddenCounts())
  })
})

describe('projectStructural: an import of no node', () => {
  it('counts an import whose end is no node as one edge not drawn, as project does', () => {
    const withGone: CodeMapInput = {
      ...flatCode,
      edges: [...flatCode.edges, importEdge('py:mod:shop.cart', 'py:mod:gone')],
    }
    const expanded = allOpen(flatCode)
    const before = projectStructural(flatCode, flatModel, structuralOptions())
    const after = projectStructural(withGone, flatModel, structuralOptions())

    expect(after.edges).toEqual(before.edges)
    expect(after.hidden.edges - before.hidden.edges).toBe(1)
    expect(
      project(withGone, structuralOptions({ expanded })).hidden.edges -
        project(flatCode, structuralOptions({ expanded })).hidden.edges,
    ).toBe(1)
  })
})

describe('projectStructural: one edge per pair', () => {
  /** `py-ddd`'s model with one more relation, from a part to a top-level component: no lift
   * gives it, but a model someone edits can hold it. */
  const edited: StructuralInput = {
    ...dddModel,
    relations: [
      ...dddModel.relations,
      dependsOn('modules.catalog.domain', 'seedwork'),
    ],
  }

  it('merges the relations that meet at one pair when Code is off', () => {
    const graph = projectStructural(
      dddCode,
      edited,
      structuralOptions({ code: false }),
    )

    expect(
      edge(graph, component('modules.catalog'), component('seedwork')),
    ).toMatchObject({ kind: 'relation', count: 2 })
    expect(graph.edges).toHaveLength(4)
  })

  it('makes relations that meet at one pair type-only only when each one is', () => {
    const typeOnly = (relations: StructuralInput['relations']) =>
      edge(
        projectStructural(
          dddCode,
          { ...edited, relations },
          structuralOptions({ code: false }),
        ),
        component('modules.catalog'),
        component('seedwork'),
      ).typeOnly
    const toSeedwork = (each: StructuralInput['relations'][number]) =>
      each.target === 'seedwork'

    const both = edited.relations.map((each) =>
      toSeedwork(each) ? { ...each, typeOnly: true } : each,
    )
    expect(typeOnly(both)).toBe(true)
    const one = edited.relations.map((each) =>
      toSeedwork(each) && each.source === 'modules.catalog'
        ? { ...each, typeOnly: true }
        : each,
    )
    expect(typeOnly(one)).toBe(false)
  })

  it('draws an import that lands on a relation as that relation alone', () => {
    // only the part's relation to seedwork: product → entity lands on it at the package level
    const partOnly: StructuralInput = {
      ...edited,
      relations: edited.relations.filter(
        (each) =>
          !(each.source === 'modules.catalog' && each.target === 'seedwork'),
      ),
    }
    const graph = projectStructural(
      dddCode,
      partOnly,
      structuralOptions({ level: 'package' }),
    )

    expect(
      edge(graph, component('modules.catalog.domain'), component('seedwork')),
    ).toMatchObject({ kind: 'relation', count: 1 })
  })
})

describe('projectStructural: containment', () => {
  const acyclic: CodeMapInput = { ...dddCode, sccs: [] }
  const tops = (model: StructuralInput) =>
    projectStructural(
      acyclic,
      model,
      structuralOptions({ code: false }),
    ).nodes.map((node) => [node.name, node.counts.modules])

  it('puts a component whose parent the model does not hold at the top', () => {
    const model: StructuralInput = {
      components: dddModel.components.map((each) =>
        each.id === 'seedwork' ? { ...each, parent: 'gone' } : each,
      ),
      relations: [],
    }

    expect(tops(model)).toContainEqual(['seedwork', 1])
  })

  it('cuts a containment loop at its smallest id, so no component is lost', () => {
    const parents: Record<string, string> = {
      'modules.catalog': 'seedwork',
      seedwork: 'modules.catalog',
      'modules.ordering': 'modules.ordering',
    }
    const model: StructuralInput = {
      components: dddModel.components.map((each) => ({
        ...each,
        parent: parents[each.id] ?? each.parent,
      })),
      relations: [],
    }

    // seedwork now hangs under catalog, whose id is the smaller
    expect(tops(model)).toEqual([
      ['api', 3],
      ['catalog', 4],
      ['ordering', 1],
    ])
  })
})

describe('projectStructural: filters', () => {
  it('keeps externals at the top under their filters', () => {
    const shown = projectStructural(dddCode, dddModel, structuralOptions())
    for (const id of ['py:ext:dataclasses', 'py:ext:fastapi']) {
      expect(visibleNode(shown, id)).toMatchObject({ group: null, depth: 0 })
    }
    expect(edge(shown, 'py:mod:api.main', 'py:ext:fastapi')).toMatchObject({
      kind: 'import',
    })

    const thirdParty = projectStructural(
      dddCode,
      dddModel,
      structuralOptions({ hiddenKinds: ['external'] }),
    )
    expect(ids(thirdParty)).not.toContain('py:ext:fastapi')
    expect(ids(thirdParty)).toContain('py:ext:dataclasses')
    expect(thirdParty.hidden).toEqual(
      hiddenCounts({ kinds: { external: 1 }, edges: 1 }),
    )

    const stdlib = projectStructural(
      dddCode,
      dddModel,
      structuralOptions({ hiddenKinds: ['stdlib'] }),
    )
    expect(ids(stdlib)).not.toContain('py:ext:dataclasses')
    expect(stdlib.hidden).toEqual(
      hiddenCounts({ kinds: { stdlib: 1 }, edges: 1 }),
    )
  })

  describe('applies the test toggle and filters to modules inside outlines', () => {
    it('hides test code while test code is hidden, with its imports', () => {
      const graph = projectStructural(flatCode, flatModel, structuralOptions())

      expect(ids(graph)).not.toContain('py:mod:shop.cart_test')
      // shop.cart_test → shop.cart, → shop.items and → shop (the package: its outline)
      expect(graph.hidden).toEqual(hiddenCounts({ tests: 1, edges: 3 }))
    })

    it('puts test code in Not in the model while test code is shown', () => {
      const graph = projectStructural(
        flatCode,
        flatModel,
        structuralOptions({ showTests: true }),
      )

      expect(visibleNode(graph, 'py:mod:shop.cart_test').group).toBe(
        UNMAPPED_NODE_ID,
      )
      expect(graph.hidden).toEqual(hiddenCounts())
    })

    it('hides the modules inside outlines under a kind filter', () => {
      const graph = projectStructural(
        flatCode,
        flatModel,
        structuralOptions({ hiddenKinds: ['module'] }),
      )

      expect(graph.nodes.filter((node) => node.kind === 'module')).toEqual([])
    })

    it('counts what the filters hide as project does with every package open', () => {
      for (const given of [
        { showTests: false },
        { showTests: true },
        { hiddenKinds: ['module' as const] },
        { hiddenKinds: ['external' as const, 'stdlib' as const] },
      ]) {
        const structural = projectStructural(
          flatCode,
          flatModel,
          structuralOptions(given),
        ).hidden
        const code = project(
          flatCode,
          structuralOptions({ ...given, expanded: allOpen(flatCode) }),
        ).hidden
        expect({ tests: structural.tests, kinds: structural.kinds }).toEqual({
          tests: code.tests,
          kinds: code.kinds,
        })
      }
    })
  })
})

describe('projectStructural: filters over the code', () => {
  it('hides the code inside a hidden folder or package with it', () => {
    const graph = projectStructural(
      flatCode,
      flatModel,
      structuralOptions({ hiddenKinds: ['directory'] }),
    )
    // fix.py in app/2024 and run.py in my-tools: folders that are no packages
    expect(ids(graph)).not.toContain('py:mod:fix')
    expect(ids(graph)).not.toContain('py:mod:run')
    expect(graph.hidden.kinds.directory).toBe(2)

    for (const hiddenKinds of [['directory'], ['package']] as const) {
      const given = { hiddenKinds: [...hiddenKinds], showTests: true }
      const structural = projectStructural(
        flatCode,
        flatModel,
        structuralOptions(given),
      ).hidden
      const code = project(
        flatCode,
        structuralOptions({ ...given, expanded: allOpen(flatCode) }),
      ).hidden
      expect(structural.kinds).toEqual(code.kinds)
    }
  })
})

describe('projectStructural: layers', () => {
  it('draws the code map itself when only Code is shown', () => {
    for (const given of [
      structuralOptions({ structural: false }),
      structuralOptions({
        structural: false,
        expanded: ['dir:src', 'py:pkg:api'],
        level: 'package',
      }),
    ]) {
      expect(projectStructural(dddCode, dddModel, given)).toEqual(
        project(dddCode, given),
      )
    }
  })

  it('returns an empty graph when neither Code nor Structural is shown', () => {
    expect(
      projectStructural(
        dddCode,
        dddModel,
        structuralOptions({ code: false, structural: false }),
      ),
    ).toEqual({ nodes: [], edges: [], hidden: hiddenCounts() })
  })
})

describe('projectStructural: ids', () => {
  it('component ids cannot collide with code ids', () => {
    expect(componentNodeId('modules.catalog')).toBe(
      'model:component:modules.catalog',
    )
    expect(UNMAPPED_NODE_ID).toBe('model:unmapped')

    // components named like code ids and like the Not in the model group
    const rename: Record<string, string> = {
      shop: 'py:pkg:shop',
      'shop.extras': 'dir:shop',
      legacy: 'unmapped',
    }
    const renamed = (id: string) => rename[id] ?? id
    const adversarial: StructuralInput = {
      ...flatModel,
      components: flatModel.components.map((each) => ({
        ...each,
        id: renamed(each.id),
        parent: each.parent === null ? null : renamed(each.parent),
      })),
      relations: flatModel.relations.map((each) => ({
        ...each,
        source: renamed(each.source),
        target: renamed(each.target),
      })),
    }
    const graph = projectStructural(
      flatCode,
      adversarial,
      structuralOptions({ showTests: true }),
    )

    const drawn = ids(graph)
    expect(new Set(drawn).size).toBe(drawn.length)
    const code = new Set(flatCode.nodes.map((node) => node.id))
    for (const each of graph.nodes) {
      const own = each.kind === 'component' || each.kind === 'unmapped'
      expect(code.has(each.id)).toBe(!own)
    }
    expect(visibleNode(graph, component('py:pkg:shop')).kind).toBe('component')
    expect(visibleNode(graph, component('unmapped')).kind).toBe('component')
    expect(visibleNode(graph, UNMAPPED_NODE_ID).kind).toBe('unmapped')
  })
})

describe('projectStructural: determinism', () => {
  it('equal inputs give equal outputs', () => {
    const reorderedCode: CodeMapInput = {
      nodes: [...flatCode.nodes].reverse(),
      edges: [...flatCode.edges].reverse(),
      sccs: flatCode.sccs.map((scc) => [...scc].reverse()).reverse(),
    }
    const reorderedModel: StructuralInput = {
      components: [...flatModel.components]
        .map((each) => ({ ...each, modules: [...each.modules].reverse() }))
        .reverse(),
      relations: [...flatModel.relations].reverse(),
    }
    for (const given of [
      structuralOptions(),
      structuralOptions({ showTests: true }),
      structuralOptions({ code: false }),
      structuralOptions({ level: 'package' }),
    ]) {
      expect(projectStructural(reorderedCode, reorderedModel, given)).toEqual(
        projectStructural(flatCode, flatModel, given),
      )
      expect(
        projectStructural(
          structuredClone(dddCode),
          structuredClone(dddModel),
          given,
        ),
      ).toEqual(projectStructural(dddCode, dddModel, given))
    }
  })
})
