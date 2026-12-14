import { describe, expect, it } from 'vitest'
import type { ModelOut } from '@/shared/api/generated/model/modelOut'
import { pyDddModel } from '@/test/models'
import { toStructuralInput } from './structuralTypes'

describe('toStructuralInput', () => {
  it('maps every component through the projection’s vocabulary', () => {
    const { components } = toStructuralInput(pyDddModel)

    expect(components.map((each) => each.id)).toEqual(
      pyDddModel.components.map((each) => each.id),
    )
    expect(components[0]).toEqual({
      id: 'api',
      label: 'api',
      parent: null,
      realizedBy: [{ kind: 'folder', path: 'src/api' }],
      files: 4,
      modules: ['py:mod:api.__main__', 'py:mod:api.main', 'py:mod:api.routes'],
      folders: ['py:pkg:api'],
      realized: true,
    })
  })

  it('maps a relation to its ends and its import count', () => {
    const [first] = toStructuralInput(pyDddModel).relations

    expect(first).toEqual({
      source: 'api',
      target: 'modules.catalog',
      importCount: 1,
      typeOnly: false,
    })
  })

  const withSites = (typeOnly: boolean[]): ModelOut => {
    const [relation] = pyDddModel.relations
    return {
      ...pyDddModel,
      relations: [
        {
          ...relation,
          import_count: typeOnly.length,
          sites: typeOnly.map((type_only, line) => ({
            source: 'a',
            target: 'b',
            lines: [line + 1],
            type_only,
          })),
        },
      ],
    }
  }

  it('is type-only when every import behind a relation is', () => {
    expect(
      toStructuralInput(withSites([true, true])).relations[0].typeOnly,
    ).toBe(true)
  })

  it('is not type-only when any import behind it is a real one', () => {
    expect(
      toStructuralInput(withSites([true, false])).relations[0].typeOnly,
    ).toBe(false)
  })

  it('is not type-only for a relation with no import left on the shown tree', () => {
    const [relation] = toStructuralInput(withSites([])).relations

    expect(relation).toMatchObject({ importCount: 0, typeOnly: false })
  })
})
