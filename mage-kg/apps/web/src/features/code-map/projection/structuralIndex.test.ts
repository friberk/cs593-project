import { describe, expect, it } from 'vitest'
import { dddCode, dddModel, flatCode, flatModel } from './structuralFixtures'
import { CodeIndex, ComponentTree, Membership } from './structuralIndex'
import type { StructuralComponent, StructuralInput } from './structuralTypes'
import type { CodeMapInput } from './types'

describe('ComponentTree: lifted', () => {
  const tree = new ComponentTree(dddModel.components)

  it('lifts two parts of one component to themselves', () => {
    expect(
      tree.lifted('modules.catalog.application', 'modules.catalog.domain'),
    ).toEqual(['modules.catalog.application', 'modules.catalog.domain'])
  })

  it('lifts components under two top-level ones to those', () => {
    expect(tree.lifted('modules.catalog.domain', 'seedwork')).toEqual([
      'modules.catalog',
      'seedwork',
    ])
    expect(
      tree.lifted(
        'modules.catalog.infrastructure',
        'modules.ordering.application',
      ),
    ).toEqual(['modules.catalog', 'modules.ordering'])
  })

  it('lifts nothing between a component and one it contains, nor itself (ruling R3)', () => {
    expect(tree.lifted('modules.catalog', 'modules.catalog.domain')).toBeNull()
    expect(tree.lifted('modules.catalog.domain', 'modules.catalog')).toBeNull()
    expect(tree.lifted('api', 'api')).toBeNull()
  })
})

describe('Membership', () => {
  /** Who each of `ids` is part of, by node id, over `code` and `model`. */
  function membersOf(
    model: StructuralInput,
    code: CodeMapInput,
    ids: string[],
  ): Record<string, string | null> {
    const index = new CodeIndex(code, {
      showTests: true,
      hiddenKinds: new Set<never>(),
    })
    const membership = new Membership(new ComponentTree(model.components))
    return Object.fromEntries(
      ids.map((id) => [id, membership.of(index.byId.get(id) as never)]),
    )
  }

  /** `dddModel` with `change` made to the component `id`. */
  function changing(
    id: string,
    change: Partial<StructuralComponent>,
  ): StructuralInput {
    return {
      ...dddModel,
      components: dddModel.components.map((each) =>
        each.id === id ? { ...each, ...change } : each,
      ),
    }
  }

  it('a package is part of the component whose packages list names it', () => {
    expect(
      membersOf(dddModel, dddCode, [
        'py:pkg:modules.catalog.domain',
        'py:pkg:modules.catalog',
        'py:pkg:seedwork',
      ]),
    ).toEqual({
      'py:pkg:modules.catalog.domain': 'modules.catalog.domain',
      'py:pkg:modules.catalog': 'modules.catalog',
      'py:pkg:seedwork': 'seedwork',
    })
  })

  it('a package no list names is part of no component', () => {
    expect(membersOf(dddModel, dddCode, ['py:pkg:modules'])).toEqual({
      'py:pkg:modules': null,
    })
  })

  it('a package follows the list, not the folder rule above it', () => {
    // `domain` is dropped from its list: the folder rule of its parent no longer places it
    expect(
      membersOf(changing('modules.catalog.domain', { folders: [] }), dddCode, [
        'py:pkg:modules.catalog.domain',
      ]),
    ).toEqual({ 'py:pkg:modules.catalog.domain': null })
  })

  it('never reads a rule’s path, so a rule that names no folder places the same', () => {
    expect(
      membersOf(
        changing('seedwork', {
          realizedBy: [{ kind: 'folder', path: 'py:pkg:api' }],
        }),
        dddCode,
        ['py:pkg:seedwork', 'py:pkg:api'],
      ),
    ).toEqual({ 'py:pkg:seedwork': 'seedwork', 'py:pkg:api': 'api' })
  })

  it('a module is placed by the model’s modules list', () => {
    // `product` lies in catalog's folder, but the model lists it under `seedwork`
    const model: StructuralInput = {
      ...dddModel,
      components: dddModel.components.map((each) => ({
        ...each,
        modules:
          each.id === 'seedwork'
            ? [...each.modules, 'py:mod:modules.catalog.domain.product']
            : each.modules.filter(
                (id) => id !== 'py:mod:modules.catalog.domain.product',
              ),
      })),
    }

    expect(
      membersOf(model, dddCode, [
        'py:mod:modules.catalog.domain.product',
        'py:mod:seedwork.entity',
      ]),
    ).toEqual({
      'py:mod:modules.catalog.domain.product': 'seedwork',
      'py:mod:seedwork.entity': 'seedwork',
    })
  })

  it('a file rule’s module sits in its component though its folder belongs to another', () => {
    // `api.main` is listed by a component that owns it by a file rule alone; `api` owns the folder
    const model: StructuralInput = {
      ...dddModel,
      components: [
        ...dddModel.components.map((each) =>
          each.id === 'api'
            ? {
                ...each,
                modules: each.modules.filter((id) => id !== 'py:mod:api.main'),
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

    expect(
      membersOf(model, dddCode, [
        'py:mod:api.main',
        'py:mod:api.routes',
        'py:pkg:api',
      ]),
    ).toEqual({
      'py:mod:api.main': 'entry',
      'py:mod:api.routes': 'api',
      'py:pkg:api': 'api',
    })
  })

  it('a folder that is no package is part of no component', () => {
    expect(
      membersOf(flatModel, flatCode, ['dir:app/2024', 'dir:my-tools']),
    ).toEqual({ 'dir:app/2024': null, 'dir:my-tools': null })
  })

  it('takes the first of two components listing one package, by id', () => {
    const model = changing('seedwork', { folders: ['py:pkg:api'] })

    expect(membersOf(model, dddCode, ['py:pkg:api'])).toEqual({
      'py:pkg:api': 'api',
    })
  })
})
