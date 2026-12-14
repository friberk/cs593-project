// Explicit `ModelOut` payloads, as the engine serves `GET /api/repositories/{id}/model` for the
// `py-ddd` corpus fixture: the component oracle of the Phase 5A plan (eight components, six
// `depends-on` relations with one import site each) with the import sites and lines of the
// fixture's `expected.yaml`. `models.test.ts` holds them to that oracle and to the structural
// projection's own fixture (`structuralFixtures.ts`).

import type { ComponentOut } from '@/shared/api/generated/model/componentOut'
import type { DeriveRunOut } from '@/shared/api/generated/model/deriveRunOut'
import type { ModelOut } from '@/shared/api/generated/model/modelOut'
import type { RelationOut } from '@/shared/api/generated/model/relationOut'
import type { RunOut } from '@/shared/api/generated/model/runOut'
import type { SiteOut } from '@/shared/api/generated/model/siteOut'

function component(
  id: string,
  label: string,
  parent: string | null,
  folder: string,
  files: number,
  modules: string[],
): ComponentOut {
  return {
    id,
    label,
    parent,
    description: null,
    realized_by: [{ kind: 'folder', path: folder }],
    modules,
    folders: [`py:pkg:${id}`],
    files,
    realized: true,
    correspondence: 'derived',
    intent_source: 'code-only',
    basis: 'observed',
  }
}

function dependsOn(
  source: string,
  target: string,
  site: { from: string; to: string; line: number },
): RelationOut {
  const sites: SiteOut[] = [
    {
      source: `py:mod:${site.from}`,
      target: `py:mod:${site.to}`,
      lines: [site.line],
      type_only: false,
    },
  ]
  return {
    id: `${source}>${target}`,
    source,
    target,
    type: 'depends-on',
    import_count: sites.length,
    sites,
    status: null,
  }
}

const CATALOG = 'modules.catalog'
const ORDERING = 'modules.ordering'

/** `py-ddd` derived on the tree it is shown against. Every module is mapped; `modules` is no
 * component (a namespace container with no code of its own). */
export const pyDddModel: ModelOut = {
  revision_id: 'revision-1',
  base: 'base-1',
  concern: 'structure',
  level: 1,
  derived_at: '2026-11-03T09:00:00Z',
  derived_tree_id: 'tree-1',
  shown_tree_id: 'tree-1',
  stale: false,
  components: [
    component('api', 'api', null, 'src/api', 4, [
      'py:mod:api.__main__',
      'py:mod:api.main',
      'py:mod:api.routes',
    ]),
    component(CATALOG, 'catalog', null, 'src/modules/catalog', 0, []),
    component(
      `${CATALOG}.application`,
      'application',
      CATALOG,
      'src/modules/catalog/application',
      1,
      ['py:mod:modules.catalog.application.list_products'],
    ),
    component(
      `${CATALOG}.domain`,
      'domain',
      CATALOG,
      'src/modules/catalog/domain',
      1,
      ['py:mod:modules.catalog.domain.product'],
    ),
    component(
      `${CATALOG}.infrastructure`,
      'infrastructure',
      CATALOG,
      'src/modules/catalog/infrastructure',
      1,
      ['py:mod:modules.catalog.infrastructure.repo'],
    ),
    component(ORDERING, 'ordering', null, 'src/modules/ordering', 0, []),
    component(
      `${ORDERING}.application`,
      'application',
      ORDERING,
      'src/modules/ordering/application',
      1,
      ['py:mod:modules.ordering.application.place'],
    ),
    component('seedwork', 'seedwork', null, 'src/seedwork', 2, [
      'py:mod:seedwork.entity',
    ]),
  ],
  relations: [
    dependsOn('api', CATALOG, {
      from: 'api.main',
      to: 'modules.catalog.application.list_products',
      line: 3,
    }),
    dependsOn(CATALOG, ORDERING, {
      from: 'modules.catalog.infrastructure.repo',
      to: 'modules.ordering.application.place',
      line: 1,
    }),
    dependsOn(ORDERING, CATALOG, {
      from: 'modules.ordering.application.place',
      to: 'modules.catalog.application.list_products',
      line: 1,
    }),
    dependsOn(CATALOG, 'seedwork', {
      from: 'modules.catalog.domain.product',
      to: 'seedwork.entity',
      line: 4,
    }),
    dependsOn(`${CATALOG}.application`, `${CATALOG}.domain`, {
      from: 'modules.catalog.application.list_products',
      to: 'modules.catalog.domain.product',
      line: 1,
    }),
    dependsOn(`${CATALOG}.domain`, `${CATALOG}.infrastructure`, {
      from: 'modules.catalog.domain.product',
      to: 'modules.catalog.infrastructure.repo',
      line: 3,
    }),
  ],
  unmapped: [],
  findings: [],
  checks: [],
  run: {
    run_id: 'run-1',
    tree_id: 'tree-1',
    concern: 'structure',
    level: 1,
    ruleset_version: 1,
    clerk_version: 1,
    outcome: 'published',
    llm: false,
  },
}

/** The same revision shown against a newer tree than the one it was derived from. */
export const staleModel: ModelOut = {
  ...pyDddModel,
  shown_tree_id: 'tree-2',
  stale: true,
}

/** What `useModel` gives for a repository with no model (the engine answers 204). */
export const noModel = null

/** The derive run that made `pyDddModel`: its four steps, all done. */
export const publishedDerive: RunOut = {
  id: 'run-1',
  repository_id: 'shop',
  kind: 'derive',
  trigger: 'manual',
  tree_id: 'tree-1',
  status: 'succeeded',
  created_at: '2026-11-03T08:59:58Z',
  started_at: '2026-11-03T08:59:59Z',
  finished_at: '2026-11-03T09:00:00Z',
  error: null,
  steps: ['pin', 'candidates', 'admit', 'publish'].map((name) => ({
    name,
    status: 'succeeded',
    done: null,
    total: null,
    started_at: '2026-11-03T08:59:59Z',
    finished_at: '2026-11-03T09:00:00Z',
    error: null,
  })),
}

/** A derive run in its second step: it pinned the version and is finding components. */
export const runningDerive: RunOut = {
  ...publishedDerive,
  id: 'run-2',
  status: 'running',
  finished_at: null,
  steps: publishedDerive.steps.map((step, index) => ({
    ...step,
    status: index === 0 ? 'succeeded' : index === 1 ? 'running' : 'pending',
    finished_at: index === 0 ? step.finished_at : null,
    started_at: index <= 1 ? step.started_at : null,
  })),
}

/** A derive run that stopped at its third step, in the engine's own words. */
export const supersededDerive: RunOut = {
  ...publishedDerive,
  id: 'run-3',
  status: 'failed',
  error: {
    type: 'tree-superseded',
    detail: 'The code changed while the models were derived. Derive again.',
  },
  steps: publishedDerive.steps.map((step, index) => ({
    ...step,
    status: index < 2 ? 'succeeded' : index === 2 ? 'failed' : 'pending',
    finished_at: index <= 2 ? step.finished_at : null,
    started_at: index <= 2 ? step.started_at : null,
    error:
      index === 2
        ? {
            type: 'tree-superseded',
            detail:
              'The code changed while the models were derived. Derive again.',
          }
        : null,
  })),
}

/** A model for the `shop` map of `test/repositories.ts` (`codeMapFixture`): one component, `shop`,
 * realized by the folder of that name, holding the package and both modules, derived by
 * `publishedDerive` on the tree it is shown against. */
export function shopModel(treeId: string): ModelOut {
  return {
    ...pyDddModel,
    derived_tree_id: treeId,
    shown_tree_id: treeId,
    stale: false,
    components: [
      {
        ...component('shop', 'shop', null, 'shop', 3, [
          'py:mod:shop.cart',
          'py:mod:shop.order',
        ]),
        folders: ['py:pkg:shop'],
      },
    ],
    relations: [],
    run: { ...(pyDddModel.run as DeriveRunOut), tree_id: treeId },
  }
}
