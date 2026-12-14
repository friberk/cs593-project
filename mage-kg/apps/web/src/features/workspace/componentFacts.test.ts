import { describe, expect, it } from 'vitest'
import {
  dddCode,
  dddModel,
  flatCode,
  flatModel,
} from '@/features/code-map/projection/structuralFixtures'
import { ComponentFacts } from './componentFacts'

describe('the component a code node is part of', () => {
  it('is the component whose modules list names the module', () => {
    expect(new ComponentFacts(dddModel, dddCode).idOf('py:mod:api.main')).toBe(
      'api',
    )
    expect(
      new ComponentFacts(dddModel, dddCode).idOf(
        'py:mod:modules.catalog.domain.product',
      ),
    ).toBe('modules.catalog.domain')
  })

  it('is none for a module no component lists, test code included', () => {
    expect(
      new ComponentFacts(flatModel, flatCode).idOf('py:mod:conf'),
    ).toBeNull()
    expect(
      new ComponentFacts(flatModel, flatCode).idOf('py:mod:shop.cart_test'),
    ).toBeNull()
  })

  it('is the component whose folder rule is at the package, or the nearest one above it', () => {
    expect(new ComponentFacts(dddModel, dddCode).idOf('py:pkg:seedwork')).toBe(
      'seedwork',
    )
    expect(
      new ComponentFacts(flatModel, flatCode).idOf('py:pkg:shop.extras'),
    ).toBe('shop.extras')
  })

  it('is the component whose folders list names a plain folder', () => {
    const model = {
      components: [
        ...flatModel.components,
        {
          id: 'my-tools',
          label: 'my-tools',
          parent: null,
          realizedBy: [{ kind: 'folder' as const, path: 'my-tools' }],
          files: 1,
          folders: ['dir:my-tools'],
          modules: ['py:mod:run'],
          realized: true,
        },
      ],
    }

    expect(new ComponentFacts(model, flatCode).idOf('dir:my-tools')).toBe(
      'my-tools',
    )
  })

  it('is none for a plain folder no component lists', () => {
    expect(
      new ComponentFacts(flatModel, flatCode).idOf('dir:app/2024'),
    ).toBeNull()
    expect(
      new ComponentFacts(flatModel, flatCode).idOf('dir:my-tools'),
    ).toBeNull()
  })

  it('is none for a package under no rule, and for a folder, an external or an unknown id', () => {
    expect(
      new ComponentFacts(dddModel, dddCode).idOf('py:pkg:modules'),
    ).toBeNull()
    expect(new ComponentFacts(dddModel, dddCode).idOf('dir:src')).toBeNull()
    expect(
      new ComponentFacts(dddModel, dddCode).idOf('py:ext:fastapi'),
    ).toBeNull()
    expect(new ComponentFacts(dddModel, dddCode).idOf('py:mod:gone')).toBeNull()
  })
})

describe('how many files a component is realized by', () => {
  it('counts its own files and its parts’', () => {
    const facts = new ComponentFacts(dddModel, dddCode)

    expect(facts.fileCount('api')).toBe(4)
    expect(facts.fileCount('seedwork')).toBe(2)
    // catalog has no file of its own; its three parts have one each
    expect(facts.fileCount('modules.catalog')).toBe(3)
    expect(facts.fileCount('modules.catalog.domain')).toBe(1)
  })

  it('counts parts at any depth', () => {
    const model = {
      ...dddModel,
      components: dddModel.components.map((each) =>
        each.id === 'modules.catalog.domain'
          ? { ...each, parent: 'modules.catalog.application' }
          : each,
      ),
    }

    expect(
      new ComponentFacts(model, dddCode).fileCount('modules.catalog'),
    ).toBe(3)
    expect(
      new ComponentFacts(model, dddCode).fileCount(
        'modules.catalog.application',
      ),
    ).toBe(2)
  })

  it('is none for a component no code realizes, and for one the model does not hold', () => {
    expect(
      new ComponentFacts(flatModel, flatCode).fileCount('legacy'),
    ).toBeNull()
    expect(new ComponentFacts(dddModel, dddCode).fileCount('nope')).toBeNull()
  })
})
