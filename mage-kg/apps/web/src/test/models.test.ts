import { describe, expect, it } from 'vitest'
import { dddModel } from '@/features/code-map/projection/structuralFixtures'
import { noModel, pyDddModel, staleModel } from './models'

// The fixtures stand for the engine's answer on `py-ddd`, and are held to the projection's own
// fixture (`structuralFixtures.ts`), so neither can drift from the other.
//
// The import sites below are the corpus oracle's, written out by hand and not read from it (a YAML
// parser, or a read across packages, is not worth a dependency here): the file is
// `packages/infra/src/mage_infra/testing/python_corpus/py-ddd/expected.yaml`, lines 53 to 59 of its
// `imports:` list (`api.main -> list_products` at 53, `list_products -> product` at 54,
// `product -> repo` at 56, `product -> seedwork.entity` at 57, `repo -> place` at 58 and
// `place -> list_products` at 59), and the expected strings are copied from there. A change to those
// lines means changing this file with it, by a person: an oracle is never edited to match a test.

describe('the py-ddd model fixture', () => {
  it('has the oracle’s eight components, as the projection’s fixture has them', () => {
    expect(
      pyDddModel.components.map(
        ({
          id,
          label,
          parent,
          realized_by,
          files,
          modules,
          folders,
          realized,
        }) => ({
          id,
          label,
          parent,
          realizedBy: realized_by,
          files,
          modules,
          folders,
          realized,
        }),
      ),
    ).toEqual(dddModel.components)
  })

  it('has the oracle’s six depends-on relations with one import each', () => {
    expect(
      pyDddModel.relations.map(({ source, target, import_count: count }) => ({
        source,
        target,
        importCount: count,
      })),
    ).toEqual(
      dddModel.relations.map(({ source, target, importCount }) => ({
        source,
        target,
        importCount,
      })),
    )
  })

  it('gives every relation the import sites of the oracle, as many as its count', () => {
    const sites = Object.fromEntries(
      pyDddModel.relations.map((relation) => [
        `${relation.source} → ${relation.target}`,
        relation.sites.map(
          ({ source, target, lines }) =>
            `${source} → ${target}: ${lines.join(',')}`,
        ),
      ]),
    )
    expect(sites).toEqual({
      'api → modules.catalog': [
        'py:mod:api.main → py:mod:modules.catalog.application.list_products: 3',
      ],
      'modules.catalog → modules.ordering': [
        'py:mod:modules.catalog.infrastructure.repo → py:mod:modules.ordering.application.place: 1',
      ],
      'modules.ordering → modules.catalog': [
        'py:mod:modules.ordering.application.place → py:mod:modules.catalog.application.list_products: 1',
      ],
      'modules.catalog → seedwork': [
        'py:mod:modules.catalog.domain.product → py:mod:seedwork.entity: 4',
      ],
      'modules.catalog.application → modules.catalog.domain': [
        'py:mod:modules.catalog.application.list_products → py:mod:modules.catalog.domain.product: 1',
      ],
      'modules.catalog.domain → modules.catalog.infrastructure': [
        'py:mod:modules.catalog.domain.product → py:mod:modules.catalog.infrastructure.repo: 3',
      ],
    })
    for (const relation of pyDddModel.relations) {
      expect(relation.sites).toHaveLength(relation.import_count)
    }
  })

  it('is derived by the structural rules with nothing unmapped, fresh and not stale', () => {
    expect(pyDddModel.unmapped).toEqual([])
    expect(pyDddModel.stale).toBe(false)
    expect(pyDddModel.shown_tree_id).toBe(pyDddModel.derived_tree_id)
    expect(pyDddModel.run?.llm).toBe(false)
    for (const component of pyDddModel.components) {
      expect(component.correspondence).toBe('derived')
      expect(component.intent_source).toBe('code-only')
      expect(component.description).toBeNull()
    }
  })
})

describe('the stale and the empty model fixtures', () => {
  it('a stale model is shown against a tree it was not derived from', () => {
    expect(staleModel.stale).toBe(true)
    expect(staleModel.shown_tree_id).not.toBe(staleModel.derived_tree_id)
    expect(staleModel.components).toEqual(pyDddModel.components)
  })

  it('no model is what the engine’s 204 gives', () => {
    expect(noModel).toBeNull()
  })
})
