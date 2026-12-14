// Test fixtures for the projection. The builders make payload-shaped nodes and edges; the layouts
// mirror the Python corpus (`py-src`, `py-ddd`, `py-cycle`): ids, kinds, language kinds, parents,
// test roles, type-only imports, externals and the payload's cycles, as the indexer gives them.
import type {
  CodeMapInput,
  CodeNodeKind,
  FilterKey,
  HiddenCounts,
  Level,
  MapEdge,
  MapNode,
  MapNodeKind,
  ProjectionOptions,
  VisibleGraph,
  VisibleNode,
} from './types'

type NodeExtra = Partial<Omit<MapNode, 'id' | 'kind' | 'parent'>>

/** The id's last segment without its `~n` suffix, as the payload names a node. */
function nameOf(id: string): string {
  const qualified = id.startsWith('dir:')
    ? id.slice(4)
    : id.slice(id.lastIndexOf(':') + 1)
  const last = qualified.split(/[./]/).pop() ?? qualified
  return last.replace(/~\d+$/, '')
}

function node(
  kind: CodeNodeKind,
  id: string,
  parent: string | null,
  languageKind: string,
  extra: NodeExtra,
): MapNode {
  return {
    id,
    kind,
    name: nameOf(id),
    parent,
    languageKind,
    path: null,
    roles: [],
    counts: { modules: 0, classes: 0, functions: 0 },
    ...extra,
  }
}

/** Test code: the role the indexer gives a node under `tests/` or named `test_*.py`. */
export const TEST: NodeExtra = { roles: ['test'] }

export function dirNode(
  id: string,
  parent: string | null = null,
  extra: NodeExtra = {},
) {
  return node('directory', id, parent, 'directory', {
    path: id.slice(4),
    ...extra,
  })
}

export function sourceRootNode(
  id: string,
  parent: string | null = null,
  extra: NodeExtra = {},
) {
  return node('directory', id, parent, 'source root', {
    path: id.slice(4),
    ...extra,
  })
}

export function pkgNode(
  id: string,
  parent: string | null = null,
  extra: NodeExtra = {},
) {
  return node('package', id, parent, 'package', extra)
}

export function modNode(
  id: string,
  parent: string | null = null,
  extra: NodeExtra = {},
) {
  return node('module', id, parent, 'module', extra)
}

export function scriptNode(
  id: string,
  parent: string | null = null,
  extra: NodeExtra = {},
) {
  return node('module', id, parent, 'script', extra)
}

export function extNode(name: string, languageKind: 'stdlib' | 'third-party') {
  return node('external', `py:ext:${name}`, null, languageKind, {})
}

export function importEdge(
  source: string,
  target: string,
  extra: Partial<Pick<MapEdge, 'count' | 'typeOnly'>> = {},
): MapEdge {
  return { source, target, count: 1, typeOnly: false, ...extra }
}

/** Fills each node's module count from its descendants, as the payload does. */
function withModuleCounts(nodes: MapNode[]): MapNode[] {
  const byId = new Map(nodes.map((each) => [each.id, each]))
  const modules = new Map<string, number>()
  for (const each of nodes) {
    if (each.kind !== 'module') continue
    for (let up = each.parent; up !== null; up = byId.get(up)?.parent ?? null) {
      modules.set(up, (modules.get(up) ?? 0) + 1)
    }
  }
  return nodes.map((each) => ({
    ...each,
    counts: { ...each.counts, modules: modules.get(each.id) ?? 0 },
  }))
}

export function codeMap(
  nodes: MapNode[],
  edges: MapEdge[] = [],
  sccs: string[][] = [],
): CodeMapInput {
  return { nodes: withModuleCounts(nodes), edges, sccs }
}

/** Like `py-src`: a `src/` layout with one package, `tests/` beside it, a loose script, a
 * type-only import and a stdlib and two third-party externals. */
export const srcLayout: CodeMapInput = codeMap(
  [
    sourceRootNode('dir:src'),
    pkgNode('py:pkg:shop', 'dir:src', { path: 'src/shop' }),
    pkgNode('py:pkg:shop.models', 'py:pkg:shop', { path: 'src/shop/models' }),
    modNode('py:mod:shop.models.customer', 'py:pkg:shop.models', {
      path: 'src/shop/models/customer.py',
    }),
    modNode('py:mod:shop.models.order', 'py:pkg:shop.models', {
      path: 'src/shop/models/order.py',
    }),
    modNode('py:mod:shop.orders', 'py:pkg:shop', {
      path: 'src/shop/orders.py',
    }),
    modNode('py:mod:shop.payments', 'py:pkg:shop', {
      path: 'src/shop/payments.py',
    }),
    dirNode('dir:tests', null, TEST),
    scriptNode('py:mod:conftest', 'dir:tests', {
      ...TEST,
      path: 'tests/conftest.py',
    }),
    dirNode('dir:tests/unit', 'dir:tests', TEST),
    scriptNode('py:mod:conftest~2', 'dir:tests/unit', {
      ...TEST,
      path: 'tests/unit/conftest.py',
    }),
    scriptNode('py:mod:test_orders', 'dir:tests/unit', {
      ...TEST,
      path: 'tests/unit/test_orders.py',
    }),
    dirNode('dir:scripts'),
    scriptNode('py:mod:release', 'dir:scripts', { path: 'scripts/release.py' }),
    extNode('httpx', 'third-party'),
    extNode('json', 'stdlib'),
    extNode('pytest', 'third-party'),
  ],
  [
    importEdge('py:mod:shop.orders', 'py:mod:shop.payments', { count: 2 }),
    importEdge('py:mod:shop.orders', 'py:mod:shop.models.order', {
      typeOnly: true,
    }),
    importEdge('py:mod:shop.payments', 'py:mod:shop.models.order'),
    importEdge('py:mod:shop.models.order', 'py:mod:shop.models.customer'),
    importEdge('py:mod:shop.orders', 'py:ext:json'),
    importEdge('py:mod:shop.payments', 'py:ext:httpx', { count: 2 }),
    importEdge('py:mod:test_orders', 'py:mod:shop.orders', { count: 2 }),
    importEdge('py:mod:test_orders', 'py:ext:pytest'),
    importEdge('py:mod:conftest', 'py:pkg:shop'),
    importEdge('py:mod:release', 'py:mod:shop.orders'),
  ],
)

/** Like `py-ddd`: bounded contexts under `src/modules`, each with its domain, application and
 * infrastructure layers; a layer violation that closes a module cycle in `catalog`, and imports
 * both ways between the two contexts that make a package cycle no module cycle shows. */
export const dddLayout: CodeMapInput = (() => {
  const nodes: MapNode[] = [
    sourceRootNode('dir:src'),
    pkgNode('py:pkg:api', 'dir:src', { path: 'src/api' }),
    modNode('py:mod:api.main', 'py:pkg:api', { path: 'src/api/main.py' }),
    pkgNode('py:pkg:modules', 'dir:src', { path: 'src/modules' }),
    pkgNode('py:pkg:seedwork', 'dir:src', { path: 'src/seedwork' }),
    modNode('py:mod:seedwork.application', 'py:pkg:seedwork', {
      path: 'src/seedwork/application.py',
    }),
    modNode('py:mod:seedwork.domain', 'py:pkg:seedwork', {
      path: 'src/seedwork/domain.py',
    }),
    extNode('dataclasses', 'stdlib'),
    extNode('fastapi', 'third-party'),
  ]
  const layers = [
    ['application', 'commands'],
    ['domain', 'entities'],
    ['infrastructure', 'repository'],
  ]
  for (const context of ['bidding', 'catalog']) {
    const name = `modules.${context}`
    nodes.push(
      pkgNode(`py:pkg:${name}`, 'py:pkg:modules', {
        path: `src/modules/${context}`,
      }),
    )
    for (const [layer, module] of layers) {
      const folder = `src/modules/${context}/${layer}`
      nodes.push(
        pkgNode(`py:pkg:${name}.${layer}`, `py:pkg:${name}`, { path: folder }),
        modNode(
          `py:mod:${name}.${layer}.${module}`,
          `py:pkg:${name}.${layer}`,
          {
            path: `${folder}/${module}.py`,
          },
        ),
      )
    }
  }
  const catalog = 'py:mod:modules.catalog'
  const bidding = 'py:mod:modules.bidding'
  return codeMap(
    nodes,
    [
      importEdge('py:mod:api.main', `${catalog}.application.commands`),
      importEdge('py:mod:api.main', `${bidding}.application.commands`),
      importEdge('py:mod:api.main', 'py:ext:fastapi'),
      importEdge(
        `${catalog}.application.commands`,
        `${catalog}.domain.entities`,
        { count: 3 },
      ),
      importEdge(
        `${catalog}.infrastructure.repository`,
        `${catalog}.domain.entities`,
      ),
      importEdge(
        `${catalog}.domain.entities`,
        `${catalog}.infrastructure.repository`,
      ),
      importEdge(
        `${bidding}.application.commands`,
        `${bidding}.domain.entities`,
      ),
      importEdge(
        `${bidding}.infrastructure.repository`,
        `${bidding}.domain.entities`,
      ),
      importEdge(
        `${bidding}.application.commands`,
        `${catalog}.domain.entities`,
      ),
      importEdge(
        `${catalog}.application.commands`,
        `${bidding}.domain.entities`,
      ),
      importEdge(`${catalog}.domain.entities`, 'py:mod:seedwork.domain'),
      importEdge(`${bidding}.domain.entities`, 'py:mod:seedwork.domain'),
      importEdge('py:mod:seedwork.domain', 'py:ext:dataclasses'),
    ],
    [[`${catalog}.domain.entities`, `${catalog}.infrastructure.repository`]],
  )
})()

/** Like `py-cycle`: a flat package whose modules `a` and `b` import each other, and a type-only
 * import from `c` back to `b` that would close a second cycle if it counted. */
export const cycleLayout: CodeMapInput = codeMap(
  [
    pkgNode('py:pkg:loop', null, { path: 'loop' }),
    modNode('py:mod:loop.a', 'py:pkg:loop', { path: 'loop/a.py' }),
    modNode('py:mod:loop.b', 'py:pkg:loop', { path: 'loop/b.py' }),
    modNode('py:mod:loop.c', 'py:pkg:loop', { path: 'loop/c.py' }),
    extNode('os', 'stdlib'),
    extNode('requests', 'third-party'),
  ],
  [
    importEdge('py:mod:loop.a', 'py:mod:loop.b'),
    importEdge('py:mod:loop.b', 'py:mod:loop.a'),
    importEdge('py:mod:loop.b', 'py:mod:loop.c'),
    importEdge('py:mod:loop.c', 'py:mod:loop.b', { typeOnly: true }),
    importEdge('py:mod:loop.a', 'py:ext:os'),
    importEdge('py:mod:loop.c', 'py:ext:requests'),
  ],
  [['py:mod:loop.a', 'py:mod:loop.b']],
)

/**
 * Shaped like this repository, which is what made a first view unreadable: `apps/engine` and each
 * of `packages/<name>` hold one lone package under a `src/` source root, and a folder of scripts and
 * the tests sit beside them. `sizes` is how many modules each lone package holds directly (the
 * first is the app's, the rest are the packages'); a few outside packages stand where the imports
 * from them would.
 */
export function mediumLayout(sizes: readonly number[]): CodeMapInput {
  const nodes: MapNode[] = [
    dirNode('dir:apps'),
    dirNode('dir:packages'),
    dirNode('dir:scripts'),
    dirNode('dir:scripts/agent', 'dir:scripts'),
    scriptNode('py:mod:prepare_dispatch', 'dir:scripts/agent'),
    dirNode('dir:scripts/git', 'dir:scripts'),
    scriptNode('py:mod:guard_ref_deletion', 'dir:scripts/git'),
    dirNode('dir:tests', null, TEST),
    scriptNode('py:mod:test_markers', 'dir:tests', TEST),
    extNode('json', 'stdlib'),
    extNode('pathlib', 'stdlib'),
    extNode('fastapi', 'third-party'),
  ]
  const holders = sizes.map((size, index) => ({
    size,
    folder: index === 0 ? 'apps/engine' : `packages/lib${index}`,
    parent: index === 0 ? 'dir:apps' : 'dir:packages',
    name: index === 0 ? 'engine' : `lib${index}`,
  }))
  for (const { size, folder, parent, name } of holders) {
    nodes.push(
      dirNode(`dir:${folder}`, parent),
      sourceRootNode(`dir:${folder}/src`, `dir:${folder}`),
      pkgNode(`py:pkg:${name}`, `dir:${folder}/src`, {
        path: `${folder}/src/${name}`,
      }),
      ...Array.from({ length: size }, (_, index) =>
        modNode(`py:mod:${name}.m${index}`, `py:pkg:${name}`),
      ),
    )
  }
  return codeMap(nodes)
}

export function options(
  given: {
    expanded?: string[]
    showTests?: boolean
    level?: Level
    hiddenKinds?: FilterKey[]
    maxNodes?: number
  } = {},
): ProjectionOptions {
  return {
    expanded: new Set(given.expanded ?? []),
    showTests: given.showTests ?? false,
    level: given.level ?? 'module',
    hiddenKinds: new Set(given.hiddenKinds ?? []),
    ...(given.maxNodes === undefined ? {} : { maxNodes: given.maxNodes }),
  }
}

/** What a view leaves out: nothing, unless a test says otherwise. */
export function hiddenCounts(
  change: Partial<Omit<HiddenCounts, 'kinds'>> & {
    kinds?: Partial<HiddenCounts['kinds']>
  } = {},
): HiddenCounts {
  return {
    tests: 0,
    level: 0,
    truncated: 0,
    edges: 0,
    ...change,
    kinds: {
      directory: 0,
      package: 0,
      module: 0,
      external: 0,
      stdlib: 0,
      ...change.kinds,
    },
  }
}

export function ids(graph: VisibleGraph<MapNodeKind>): string[] {
  return graph.nodes.map((each) => each.id)
}

export function visibleNode(graph: VisibleGraph, id: string): VisibleNode {
  const found = graph.nodes.find((each) => each.id === id)
  if (found === undefined) throw new Error(`${id} is not visible`)
  return found
}
