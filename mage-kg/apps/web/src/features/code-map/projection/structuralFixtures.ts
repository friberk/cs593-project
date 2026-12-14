// Test fixtures for the structural projection: two corpus layouts as the code map gives them (the
// indexer's nodes and edges, from each fixture's `expected.yaml`), with the structural model of
// each as the engine serves it (the component oracle in the Phase 5A plan), in the projection's
// own vocabulary.
import {
  codeMap,
  dirNode,
  extNode,
  importEdge,
  modNode,
  pkgNode,
  scriptNode,
  sourceRootNode,
  TEST,
} from './fixtures'
import type {
  StructuralInput,
  StructuralOptions,
  StructuralRelation,
} from './structuralTypes'
import type { CodeMapInput, FilterKey, Level, MapNode } from './types'

const NAMESPACE = { languageKind: 'namespace package' } as const

/** What a node defines itself (a module, or a package's `__init__.py`), as the payload counts it. */
function defines(classes: number, functions: number) {
  return { counts: { modules: 0, classes, functions } }
}

/** Adds what each node defines itself to every node above it, as the payload counts classes and
 * functions (`codeMap` fills the module counts only). */
function withHoldings(input: CodeMapInput): CodeMapInput {
  const byId = new Map(input.nodes.map((each) => [each.id, each]))
  const below = new Map<string, { classes: number; functions: number }>()
  for (const each of input.nodes) {
    for (let up = each.parent; up !== null; up = byId.get(up)?.parent ?? null) {
      const sum = below.get(up) ?? { classes: 0, functions: 0 }
      sum.classes += each.counts.classes
      sum.functions += each.counts.functions
      below.set(up, sum)
    }
  }
  return {
    ...input,
    nodes: input.nodes.map((each): MapNode => {
      const inside = below.get(each.id) ?? { classes: 0, functions: 0 }
      return {
        ...each,
        counts: {
          modules: each.counts.modules,
          classes: each.counts.classes + inside.classes,
          functions: each.counts.functions + inside.functions,
        },
      }
    }),
  }
}

/** `py-ddd` as the indexer gives it: bounded contexts in namespace packages under `src/modules`, a
 * layer violation in `catalog` (domain imports infrastructure) and a module cycle through two
 * contexts. The indexer lacks `api.__main__ → api.main` (a graphify gap). */
export const dddCode: CodeMapInput = withHoldings(
  codeMap(
    [
      sourceRootNode('dir:src'),
      pkgNode('py:pkg:api', 'dir:src', { path: 'src/api' }),
      modNode('py:mod:api.__main__', 'py:pkg:api', {
        path: 'src/api/__main__.py',
      }),
      modNode('py:mod:api.main', 'py:pkg:api', { path: 'src/api/main.py' }),
      modNode('py:mod:api.routes', 'py:pkg:api', {
        path: 'src/api/routes.py',
        ...defines(0, 2),
      }),
      pkgNode('py:pkg:modules', 'dir:src', {
        path: 'src/modules',
        ...NAMESPACE,
      }),
      pkgNode('py:pkg:modules.catalog', 'py:pkg:modules', {
        path: 'src/modules/catalog',
        ...NAMESPACE,
      }),
      pkgNode('py:pkg:modules.catalog.application', 'py:pkg:modules.catalog', {
        path: 'src/modules/catalog/application',
        ...NAMESPACE,
      }),
      modNode(
        'py:mod:modules.catalog.application.list_products',
        'py:pkg:modules.catalog.application',
        {
          path: 'src/modules/catalog/application/list_products.py',
          ...defines(0, 1),
        },
      ),
      pkgNode('py:pkg:modules.catalog.domain', 'py:pkg:modules.catalog', {
        path: 'src/modules/catalog/domain',
        ...NAMESPACE,
      }),
      modNode(
        'py:mod:modules.catalog.domain.product',
        'py:pkg:modules.catalog.domain',
        { path: 'src/modules/catalog/domain/product.py', ...defines(1, 1) },
      ),
      pkgNode(
        'py:pkg:modules.catalog.infrastructure',
        'py:pkg:modules.catalog',
        { path: 'src/modules/catalog/infrastructure', ...NAMESPACE },
      ),
      modNode(
        'py:mod:modules.catalog.infrastructure.repo',
        'py:pkg:modules.catalog.infrastructure',
        {
          path: 'src/modules/catalog/infrastructure/repo.py',
          ...defines(0, 1),
        },
      ),
      pkgNode('py:pkg:modules.ordering', 'py:pkg:modules', {
        path: 'src/modules/ordering',
        ...NAMESPACE,
      }),
      pkgNode(
        'py:pkg:modules.ordering.application',
        'py:pkg:modules.ordering',
        { path: 'src/modules/ordering/application', ...NAMESPACE },
      ),
      modNode(
        'py:mod:modules.ordering.application.place',
        'py:pkg:modules.ordering.application',
        {
          path: 'src/modules/ordering/application/place.py',
          ...defines(0, 1),
        },
      ),
      pkgNode('py:pkg:seedwork', 'dir:src', { path: 'src/seedwork' }),
      modNode('py:mod:seedwork.entity', 'py:pkg:seedwork', {
        path: 'src/seedwork/entity.py',
        ...defines(1, 0),
      }),
      extNode('dataclasses', 'stdlib'),
      extNode('fastapi', 'third-party'),
    ],
    [
      importEdge('py:mod:api.main', 'py:ext:fastapi'),
      importEdge('py:mod:api.main', 'py:mod:api.routes'),
      importEdge(
        'py:mod:api.main',
        'py:mod:modules.catalog.application.list_products',
      ),
      importEdge(
        'py:mod:modules.catalog.application.list_products',
        'py:mod:modules.catalog.domain.product',
      ),
      importEdge('py:mod:modules.catalog.domain.product', 'py:ext:dataclasses'),
      importEdge(
        'py:mod:modules.catalog.domain.product',
        'py:mod:modules.catalog.infrastructure.repo',
      ),
      importEdge(
        'py:mod:modules.catalog.domain.product',
        'py:mod:seedwork.entity',
      ),
      importEdge(
        'py:mod:modules.catalog.infrastructure.repo',
        'py:mod:modules.ordering.application.place',
      ),
      importEdge(
        'py:mod:modules.ordering.application.place',
        'py:mod:modules.catalog.application.list_products',
      ),
    ],
    [
      [
        'py:mod:modules.catalog.application.list_products',
        'py:mod:modules.catalog.domain.product',
        'py:mod:modules.catalog.infrastructure.repo',
        'py:mod:modules.ordering.application.place',
      ],
    ],
  ),
)

/** A `depends-on` relation: one import, not type-only, unless a test says otherwise. */
export function dependsOn(
  source: string,
  target: string,
  given: Partial<Pick<StructuralRelation, 'importCount' | 'typeOnly'>> = {},
): StructuralRelation {
  return { source, target, importCount: 1, typeOnly: false, ...given }
}

/** `py-ddd`'s structural model: the eight components of the oracle (a package's own name as its
 * label; `modules` is no component) and its six relations with one import each. Every module is
 * mapped. */
export const dddModel: StructuralInput = {
  components: [
    {
      id: 'api',
      label: 'api',
      parent: null,
      realizedBy: [{ kind: 'folder', path: 'src/api' }],
      files: 4,
      folders: ['py:pkg:api'],
      modules: ['py:mod:api.__main__', 'py:mod:api.main', 'py:mod:api.routes'],
      realized: true,
    },
    {
      id: 'modules.catalog',
      label: 'catalog',
      parent: null,
      realizedBy: [{ kind: 'folder', path: 'src/modules/catalog' }],
      files: 0,
      folders: ['py:pkg:modules.catalog'],
      modules: [],
      realized: true,
    },
    {
      id: 'modules.catalog.application',
      label: 'application',
      parent: 'modules.catalog',
      realizedBy: [{ kind: 'folder', path: 'src/modules/catalog/application' }],
      files: 1,
      folders: ['py:pkg:modules.catalog.application'],
      modules: ['py:mod:modules.catalog.application.list_products'],
      realized: true,
    },
    {
      id: 'modules.catalog.domain',
      label: 'domain',
      parent: 'modules.catalog',
      realizedBy: [{ kind: 'folder', path: 'src/modules/catalog/domain' }],
      files: 1,
      folders: ['py:pkg:modules.catalog.domain'],
      modules: ['py:mod:modules.catalog.domain.product'],
      realized: true,
    },
    {
      id: 'modules.catalog.infrastructure',
      label: 'infrastructure',
      parent: 'modules.catalog',
      realizedBy: [
        { kind: 'folder', path: 'src/modules/catalog/infrastructure' },
      ],
      files: 1,
      folders: ['py:pkg:modules.catalog.infrastructure'],
      modules: ['py:mod:modules.catalog.infrastructure.repo'],
      realized: true,
    },
    {
      id: 'modules.ordering',
      label: 'ordering',
      parent: null,
      realizedBy: [{ kind: 'folder', path: 'src/modules/ordering' }],
      files: 0,
      folders: ['py:pkg:modules.ordering'],
      modules: [],
      realized: true,
    },
    {
      id: 'modules.ordering.application',
      label: 'application',
      parent: 'modules.ordering',
      realizedBy: [
        { kind: 'folder', path: 'src/modules/ordering/application' },
      ],
      files: 1,
      folders: ['py:pkg:modules.ordering.application'],
      modules: ['py:mod:modules.ordering.application.place'],
      realized: true,
    },
    {
      id: 'seedwork',
      label: 'seedwork',
      parent: null,
      realizedBy: [{ kind: 'folder', path: 'src/seedwork' }],
      files: 2,
      folders: ['py:pkg:seedwork'],
      modules: ['py:mod:seedwork.entity'],
      realized: true,
    },
  ],
  relations: [
    dependsOn('api', 'modules.catalog'),
    dependsOn('modules.catalog', 'modules.ordering'),
    dependsOn('modules.ordering', 'modules.catalog'),
    dependsOn('modules.catalog', 'seedwork'),
    dependsOn('modules.catalog.application', 'modules.catalog.domain'),
    dependsOn('modules.catalog.domain', 'modules.catalog.infrastructure'),
  ],
}

/** `py-flat` as the indexer gives it: packages at the top beside loose modules, a folder that is
 * no package (`app/2024`) inside the namespace package `app`, a module `shop.models~2` shadowed by
 * the package `shop.models`, a test module beside the code, and imports from and to packages
 * (their `__init__.py`). The indexer adds `shop.cart_test → shop` (a graphify extra). */
export const flatCode: CodeMapInput = withHoldings(
  codeMap(
    [
      pkgNode('py:pkg:app', null, { path: 'app', ...NAMESPACE }),
      dirNode('dir:app/2024', 'py:pkg:app'),
      scriptNode('py:mod:fix', 'dir:app/2024', {
        path: 'app/2024/fix.py',
        ...defines(0, 1),
      }),
      pkgNode('py:pkg:app.core', 'py:pkg:app', { path: 'app/core' }),
      modNode('py:mod:app.core.db', 'py:pkg:app.core', {
        path: 'app/core/db.py',
        ...defines(0, 1),
      }),
      dirNode('dir:my-tools'),
      scriptNode('py:mod:run', 'dir:my-tools', { path: 'my-tools/run.py' }),
      modNode('py:mod:conf', null, { path: 'conf.py' }),
      modNode('py:mod:ref', null, { path: 'ref.py', ...defines(0, 1) }),
      modNode('py:mod:setup', null, { path: 'setup.py' }),
      pkgNode('py:pkg:shop', null, { path: 'shop' }),
      modNode('py:mod:shop.__main__', 'py:pkg:shop', {
        path: 'shop/__main__.py',
      }),
      modNode('py:mod:shop.cart', 'py:pkg:shop', {
        path: 'shop/cart.py',
        ...defines(1, 1),
      }),
      modNode('py:mod:shop.cart_test', 'py:pkg:shop', {
        ...TEST,
        path: 'shop/cart_test.py',
        ...defines(0, 1),
      }),
      pkgNode('py:pkg:shop.extras', 'py:pkg:shop', {
        path: 'shop/extras',
        ...defines(0, 1),
      }),
      modNode('py:mod:shop.items', 'py:pkg:shop', {
        path: 'shop/items.py',
        ...defines(1, 1),
      }),
      pkgNode('py:pkg:shop.models', 'py:pkg:shop', {
        path: 'shop/models',
        ...defines(2, 0),
      }),
      modNode('py:mod:shop.models~2', 'py:pkg:shop', {
        path: 'shop/models.py',
        ...defines(1, 0),
      }),
      extNode('setuptools', 'third-party'),
      extNode('sqlite3', 'stdlib'),
      extNode('sys', 'stdlib'),
    ],
    [
      importEdge('py:mod:app.core.db', 'py:ext:sqlite3'),
      importEdge('py:mod:fix', 'py:mod:app.core.db'),
      importEdge('py:mod:run', 'py:ext:sys'),
      importEdge('py:mod:run', 'py:mod:app.core.db'),
      importEdge('py:mod:run', 'py:mod:shop.items'),
      importEdge('py:mod:run', 'py:pkg:shop'),
      importEdge('py:mod:run', 'py:pkg:shop.extras'),
      importEdge('py:mod:setup', 'py:ext:setuptools'),
      importEdge('py:mod:shop.__main__', 'py:mod:shop.cart'),
      importEdge('py:mod:shop.__main__', 'py:pkg:shop'),
      importEdge('py:mod:shop.cart', 'py:mod:shop.items'),
      importEdge('py:mod:shop.cart_test', 'py:mod:shop.cart'),
      importEdge('py:mod:shop.cart_test', 'py:mod:shop.items'),
      importEdge('py:mod:shop.cart_test', 'py:pkg:shop'),
      importEdge('py:pkg:shop', 'py:mod:shop.cart'),
      importEdge('py:pkg:shop', 'py:pkg:shop.models'),
    ],
  ),
)

/** `py-flat`'s structural model (the oracle: `app` holding `app.core`, `shop` holding `shop.extras`
 * and `shop.models`, which only their `__init__.py` realizes; six modules no component lists:
 * `conf`, `fix`, `ref`, `run`, `setup` and the test `shop.cart_test`), with one more
 * component, `legacy`, whose package is gone since the derive: unrealized, and its relation from
 * `shop` has no import left. */
export const flatModel: StructuralInput = {
  components: [
    {
      id: 'app',
      label: 'app',
      parent: null,
      realizedBy: [{ kind: 'folder', path: 'app' }],
      files: 0,
      folders: ['py:pkg:app'],
      modules: [],
      realized: true,
    },
    {
      id: 'app.core',
      label: 'core',
      parent: 'app',
      realizedBy: [{ kind: 'folder', path: 'app/core' }],
      files: 2,
      folders: ['py:pkg:app.core'],
      modules: ['py:mod:app.core.db'],
      realized: true,
    },
    {
      id: 'legacy',
      label: 'legacy',
      parent: null,
      realizedBy: [{ kind: 'folder', path: 'legacy' }],
      files: 0,
      folders: [],
      modules: [],
      realized: false,
    },
    {
      id: 'shop',
      label: 'shop',
      parent: null,
      realizedBy: [{ kind: 'folder', path: 'shop' }],
      files: 5,
      folders: ['py:pkg:shop'],
      modules: [
        'py:mod:shop.__main__',
        'py:mod:shop.cart',
        'py:mod:shop.items',
        'py:mod:shop.models~2',
      ],
      realized: true,
    },
    {
      id: 'shop.extras',
      label: 'extras',
      parent: 'shop',
      realizedBy: [{ kind: 'folder', path: 'shop/extras' }],
      files: 1,
      folders: ['py:pkg:shop.extras'],
      modules: [],
      realized: true,
    },
    {
      id: 'shop.models',
      label: 'models',
      parent: 'shop',
      realizedBy: [{ kind: 'folder', path: 'shop/models' }],
      files: 1,
      folders: ['py:pkg:shop.models'],
      modules: [],
      realized: true,
    },
  ],
  relations: [dependsOn('shop', 'legacy', { importCount: 0 })],
}

/** The structural projection's options: Code and Structural shown, test code hidden, the Modules
 * level and no kind filter, unless a test says otherwise. */
export function structuralOptions(
  given: {
    code?: boolean
    structural?: boolean
    showTests?: boolean
    level?: Level
    hiddenKinds?: FilterKey[]
    expanded?: string[]
    maxNodes?: number
  } = {},
): StructuralOptions {
  return {
    code: given.code ?? true,
    structural: given.structural ?? true,
    expanded: new Set(given.expanded ?? []),
    showTests: given.showTests ?? false,
    level: given.level ?? 'module',
    hiddenKinds: new Set(given.hiddenKinds ?? []),
    ...(given.maxNodes === undefined ? {} : { maxNodes: given.maxNodes }),
  }
}
