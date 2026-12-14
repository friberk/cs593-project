import { screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { modNode, TEST } from '@/features/code-map/projection/fixtures'
import { componentNodeId } from '@/features/code-map/projection/structural'
import { dddCode } from '@/features/code-map/projection/structuralFixtures'
import type { CodeMapInput } from '@/features/code-map/projection/types'
import type { ComponentOut } from '@/shared/api/generated/model/componentOut'
import type { ModelOut } from '@/shared/api/generated/model/modelOut'
import { pyDddModel } from '@/test/models'
import { renderInWorkspaceRoute } from '@/test/renderInWorkspaceRoute'
import { ComponentDetails } from './ComponentDetails'

/** The body of the card for a component (or `Not in the model`) of `model`, over py-ddd's map. */
async function openComponent(
  id: string | null,
  {
    model = pyDddModel,
    input = dddCode,
    onSelect = () => {},
  }: {
    model?: ModelOut
    input?: CodeMapInput
    onSelect?: (id: string | null) => void
  } = {},
) {
  return renderInWorkspaceRoute(() => (
    <ComponentDetails
      repositoryId="shop"
      input={input}
      level="module"
      model={model}
      selection={id === null ? { kind: 'unmapped' } : { kind: 'component', id }}
      onSelect={onSelect}
    />
  ))
}

/** The paragraph that says it, whole: the folder's path is set in mono inside it. */
const saying = (text: string) => (_: string, element: Element | null) =>
  element?.tagName === 'P' && element.textContent?.replace(/\s+/g, ' ') === text

/** `py-ddd`'s model with one component changed. */
function withComponent(id: string, change: Partial<ComponentOut>) {
  return {
    ...pyDddModel,
    components: pyDddModel.components.map((each) =>
      each.id === id ? { ...each, ...change } : each,
    ),
  }
}

describe('a component in the details card', () => {
  it('shows the purpose', async () => {
    await openComponent('seedwork', {
      model: withComponent('seedwork', {
        description: 'Entities and values every context shares.',
      }),
    })

    expect(
      await screen.findByText('Entities and values every context shares.'),
    ).toBeVisible()
    expect(screen.queryByText('No purpose yet')).toBeNull()
  })

  it('says No purpose yet when it has none', async () => {
    await openComponent('seedwork')

    expect(await screen.findByText('No purpose yet')).toBeVisible()
  })

  it('shows the derived and code-only labels', async () => {
    await openComponent('seedwork')

    expect(await screen.findByText('Derived')).toBeVisible()
    expect(screen.getByText('Code-only')).toBeVisible()
  })

  it('shows nothing for an intent source the engine leaves null', async () => {
    await openComponent('seedwork', {
      model: withComponent('seedwork', { intent_source: null }),
    })

    expect(await screen.findByText('Derived')).toBeVisible()
    expect(screen.queryByText('Intent')).toBeNull()
  })

  it('shows nothing for a correspondence the engine leaves null', async () => {
    await openComponent('seedwork', {
      model: withComponent('seedwork', { correspondence: null }),
    })

    expect(await screen.findByText('Code-only')).toBeVisible()
    expect(screen.queryByText('Correspondence')).toBeNull()
  })

  it('names the other correspondences and intent sources in the same words', async () => {
    await openComponent('seedwork', {
      model: withComponent('seedwork', {
        correspondence: 'checked',
        intent_source: 'declared',
      }),
    })

    expect(await screen.findByText('Checked')).toBeVisible()
    expect(screen.getByText('Declared')).toBeVisible()
  })

  it('says Realized by 3 files · src/modules/catalog for catalog', async () => {
    await openComponent('modules.catalog')

    expect(
      await screen.findByText(
        saying('Realized by 3 files · src/modules/catalog'),
      ),
    ).toBeVisible()
  })

  it('says 2 files · src/seedwork for a component of one folder', async () => {
    await openComponent('seedwork')

    expect(
      await screen.findByText(saying('Realized by 2 files · src/seedwork')),
    ).toBeVisible()
  })

  it('says 1 file when one file realizes it', async () => {
    await openComponent('modules.ordering.application')

    expect(
      await screen.findByText(
        saying('Realized by 1 file · src/modules/ordering/application'),
      ),
    ).toBeVisible()
  })

  it('says how many rules, not a folder, with two rules', async () => {
    await openComponent('seedwork', {
      model: withComponent('seedwork', {
        realized_by: [
          { kind: 'file', path: 'src/entry.py' },
          { kind: 'folder', path: 'src/seedwork' },
        ],
        files: 3,
      }),
    })

    expect(
      await screen.findByText(saying('Realized by 3 files · 2 rules')),
    ).toBeVisible()
  })

  it('counts the files of its parts with its own', async () => {
    await openComponent('modules.catalog', {
      model: withComponent('modules.catalog', { files: 2 }),
    })

    expect(
      await screen.findByText(
        saying('Realized by 5 files · src/modules/catalog'),
      ),
    ).toBeVisible()
  })

  it('says Not realized in the code for an unrealized component', async () => {
    await openComponent('seedwork', {
      model: withComponent('seedwork', { realized: false, modules: [] }),
    })

    expect(await screen.findByText('Not realized in the code')).toBeVisible()
    expect(screen.queryByText(/Realized by/)).toBeNull()
  })

  it('lists its modules, and selecting one selects it on the map', async () => {
    const { user, selected } = await openComponent('api')

    const modules = await screen.findByRole('region', { name: 'Modules' })
    expect(within(modules).getAllByRole('link')).toHaveLength(3)
    await user.click(within(modules).getByRole('link', { name: 'api.main' }))

    expect(selected()).toBe('py:mod:api.main')
  })

  it('has no Modules section when it holds no module of its own', async () => {
    await openComponent('modules.catalog')

    await screen.findByText(saying('Realized by 3 files · src/modules/catalog'))
    expect(screen.queryByRole('region', { name: 'Modules' })).toBeNull()
  })

  it('lists its modules by qualified name, whatever order the model has them in', async () => {
    const [first, second, third] = ['__main__', 'main', 'routes'].map(
      (name) => `py:mod:api.${name}`,
    )
    await openComponent('api', {
      model: withComponent('api', {
        modules: [third, first, second] as string[],
      }),
    })

    const modules = await screen.findByRole('region', { name: 'Modules' })
    expect(
      within(modules)
        .getAllByRole('link')
        .map((link) => link.getAttribute('aria-label')),
    ).toEqual(['api.__main__', 'api.main', 'api.routes'])
  })

  it('lists its parts by label, whatever order the model has them in', async () => {
    const reversed: ModelOut = {
      ...pyDddModel,
      components: [...pyDddModel.components].reverse(),
    }
    await openComponent('modules.catalog', { model: reversed })

    const parts = await screen.findByRole('region', { name: 'Parts' })
    expect(
      within(parts)
        .getAllByRole('link')
        .map((link) => link.getAttribute('aria-label')?.split(',')[0]),
    ).toEqual(['application', 'domain', 'infrastructure'])
  })

  it('lists a test module of its own with its name and a flask', async () => {
    const input: CodeMapInput = {
      ...dddCode,
      nodes: [
        ...dddCode.nodes,
        modNode('py:mod:api.test_main', 'py:pkg:api', {
          ...TEST,
          path: 'src/api/test_main.py',
        }),
      ],
    }
    await openComponent('api', {
      model: withComponent('api', {
        modules: [
          'py:mod:api.__main__',
          'py:mod:api.main',
          'py:mod:api.routes',
          'py:mod:api.test_main',
        ],
      }),
      input,
    })

    const modules = await screen.findByRole('region', { name: 'Modules' })
    const test = within(modules).getByRole('link', {
      name: 'api.test_main, test code',
    })
    expect(test.querySelector('.lucide-flask-conical')).not.toBeNull()
    const code = within(modules).getByRole('link', { name: 'api.main' })
    expect(code.querySelector('.lucide-flask-conical')).toBeNull()
  })

  it('lists the parts it contains, and selecting one selects it', async () => {
    const { user, selected } = await openComponent('modules.catalog')

    const parts = await screen.findByRole('region', { name: 'Parts' })
    expect(within(parts).getAllByRole('link')).toHaveLength(3)
    await user.click(
      within(parts).getByRole('link', { name: /^domain, 1 file, component/ }),
    )

    expect(selected()).toBe(componentNodeId('modules.catalog.domain'))
  })

  it('says in a part’s row how many files realize it, its own and its parts’', async () => {
    const model: ModelOut = {
      ...pyDddModel,
      components: [
        ...pyDddModel.components.map((each) =>
          each.id === 'modules.catalog.domain' ? { ...each, files: 2 } : each,
        ),
        {
          ...pyDddModel.components[0],
          id: 'modules.catalog.domain.entities',
          label: 'entities',
          parent: 'modules.catalog.domain',
          realized_by: [
            { kind: 'folder', path: 'src/modules/catalog/domain/entities' },
          ],
          files: 3,
          modules: [],
        },
      ],
    }
    await openComponent('modules.catalog', { model })

    const parts = await screen.findByRole('region', { name: 'Parts' })
    const domain = within(parts).getByRole('link', {
      name: 'domain, 5 files, component',
    })
    expect(domain).toHaveTextContent('5')
    expect(
      within(parts).getByRole('link', {
        name: 'application, 1 file, component',
      }),
    ).toHaveTextContent('1')
  })

  it('names a part by its label, though another component has the same one', async () => {
    const { user, selected } = await openComponent('modules.catalog')

    const parts = await screen.findByRole('region', { name: 'Parts' })
    await user.click(
      within(parts).getByRole('link', {
        name: /^application, 1 file, component/,
      }),
    )

    expect(selected()).toBe(componentNodeId('modules.catalog.application'))
  })

  it('says in a part’s row that no code realizes it', async () => {
    await openComponent('modules.catalog', {
      model: withComponent('modules.catalog.domain', {
        realized: false,
        modules: [],
      }),
    })

    const parts = await screen.findByRole('region', { name: 'Parts' })
    expect(
      within(parts).getByRole('link', {
        name: 'domain, component, not realized in the code',
      }),
    ).toHaveTextContent('Not realized in the code')
  })

  it('names the component it is part of, and the link selects that component', async () => {
    const { user, selected } = await openComponent('modules.catalog.domain')

    await user.click(
      await screen.findByRole('link', { name: 'Part of catalog' }),
    )

    expect(selected()).toBe(componentNodeId('modules.catalog'))
  })

  it('says nothing of a parent for a top-level component', async () => {
    await openComponent('api')

    await screen.findByText(saying('Realized by 4 files · src/api'))
    expect(screen.queryByText(/^Part of/)).toBeNull()
  })
})

describe('a component’s relations', () => {
  it('lists its relations with their import counts', async () => {
    await openComponent('modules.catalog')

    const relations = await screen.findByRole('region', { name: 'Relations' })
    expect(
      within(relations).getByRole('button', {
        name: 'ordering · 1 import, outgoing',
      }),
    ).toBeVisible()
    expect(
      within(relations).getByRole('button', {
        name: 'seedwork · 1 import, outgoing',
      }),
    ).toBeVisible()
  })

  it('lists what it depends on first, then what depends on it, each by name', async () => {
    const reversed: ModelOut = {
      ...pyDddModel,
      relations: [...pyDddModel.relations].reverse(),
    }
    await openComponent('modules.catalog', { model: reversed })

    const relations = await screen.findByRole('region', { name: 'Relations' })
    expect(
      within(relations)
        .getAllByRole('button')
        .map((row) => row.textContent),
    ).toEqual([
      'ordering · 1 import, outgoing',
      'seedwork · 1 import, outgoing',
      'api · 1 import, incoming',
      'ordering · 1 import, incoming',
    ])
  })

  it('shows the direction of a relation as an arrow glyph that is hidden from assistive technology, with the direction after the visible label, for assistive technology', async () => {
    await openComponent('modules.catalog')

    const relations = await screen.findByRole('region', { name: 'Relations' })
    const out = within(relations).getByRole('button', {
      name: 'ordering · 1 import, outgoing',
    })
    const into = within(relations).getByRole('button', {
      name: 'api · 1 import, incoming',
    })

    // the name begins with the words on the screen (WCAG 2.5.3), the direction coming after them
    expect(within(out).getByText('ordering · 1 import')).toBeVisible()
    expect(out.querySelector('svg.lucide-arrow-right')).toHaveAttribute(
      'aria-hidden',
      'true',
    )
    expect(into.querySelector('svg.lucide-arrow-left')).toHaveAttribute(
      'aria-hidden',
      'true',
    )
    expect(out.textContent).not.toMatch(/[→←]/)
    expect(into.textContent).not.toMatch(/[→←]/)
  })

  it('lists the relations that reach it too, as coming from the other end', async () => {
    await openComponent('modules.catalog')

    const relations = await screen.findByRole('region', { name: 'Relations' })
    expect(
      within(relations).getByRole('button', {
        name: 'api · 1 import, incoming',
      }),
    ).toBeVisible()
    expect(
      within(relations).getByRole('button', {
        name: 'ordering · 1 import, incoming',
      }),
    ).toBeVisible()
  })

  it('shows every import site of a relation when it is expanded', async () => {
    const { user } = await openComponent('modules.catalog')
    const relations = await screen.findByRole('region', { name: 'Relations' })
    const row = within(relations).getByRole('button', {
      name: 'ordering · 1 import, outgoing',
    })
    expect(row).toHaveAttribute('aria-expanded', 'false')
    expect(
      within(relations).queryByText(/modules.catalog.infrastructure.repo →/),
    ).toBeNull()

    await user.click(row)

    expect(row).toHaveAttribute('aria-expanded', 'true')
    expect(
      within(relations).getByText(
        'modules.catalog.infrastructure.repo → modules.ordering.application.place · line 1',
      ),
    ).toBeVisible()
  })

  it('writes several lines of one site as lines 3, 7 and marks a type-only site', async () => {
    const model: ModelOut = {
      ...pyDddModel,
      relations: pyDddModel.relations.map((relation) =>
        relation.id === 'api>modules.catalog'
          ? {
              ...relation,
              import_count: 3,
              sites: [
                { ...relation.sites[0], lines: [3, 7] },
                {
                  source: 'py:mod:api.routes',
                  target: 'py:mod:modules.catalog.domain.product',
                  lines: [2],
                  type_only: true,
                },
              ],
            }
          : relation,
      ),
    }
    const { user } = await openComponent('api', { model })
    const relations = await screen.findByRole('region', { name: 'Relations' })

    await user.click(
      within(relations).getByRole('button', {
        name: 'catalog · 3 imports, outgoing',
      }),
    )

    expect(
      within(relations).getByText(
        'api.main → modules.catalog.application.list_products · lines 3, 7',
      ),
    ).toBeVisible()
    const typeOnly = within(relations)
      .getByText('api.routes → modules.catalog.domain.product · line 2')
      .closest('li')
    expect(within(typeOnly as HTMLElement).getByText('Type only')).toBeVisible()
    // a site that runs is not marked: only a type-only one is
    const runtime = within(relations)
      .getByText(
        'api.main → modules.catalog.application.list_products · lines 3, 7',
      )
      .closest('li')
    expect(within(runtime as HTMLElement).queryByText('Type only')).toBeNull()
  })

  it('says a relation has no imports left, and has nothing to expand', async () => {
    const model: ModelOut = {
      ...pyDddModel,
      relations: pyDddModel.relations.map((relation) =>
        relation.id === 'api>modules.catalog'
          ? { ...relation, import_count: 0, sites: [] }
          : relation,
      ),
    }
    await openComponent('api', { model })

    const relations = await screen.findByRole('region', { name: 'Relations' })
    const row = within(relations).getByText('catalog · no imports')
    expect(row).toBeVisible()
    expect(row.closest('li')).toHaveTextContent(
      'catalog · no imports, outgoing',
    )
    expect(within(relations).queryByRole('button')).toBeNull()
  })

  it('has no Relations section when it has no relation', async () => {
    await openComponent('modules.ordering.application')

    await screen.findByText(
      saying('Realized by 1 file · src/modules/ordering/application'),
    )
    expect(screen.queryByRole('region', { name: 'Relations' })).toBeNull()
  })

  it('leaves out a relation whose far end is not in the model, and counts only the rows it draws', async () => {
    const [first] = pyDddModel.relations
    if (first === undefined) throw new Error('the fixture has relations')
    const model: ModelOut = {
      ...pyDddModel,
      relations: [
        ...pyDddModel.relations,
        { ...first, id: 'api>ghost', target: 'ghost' },
        { ...first, id: 'ghost>api', source: 'ghost', target: 'api' },
      ],
    }
    await openComponent('api', { model })

    const relations = await screen.findByRole('region', { name: 'Relations' })
    expect(within(relations).getAllByRole('button')).toHaveLength(1)
    expect(within(relations).getByText('1')).toBeVisible()
    expect(within(relations).queryByText(/ghost/)).toBeNull()
  })

  it('has no Relations section when every relation reaches a component the model does not hold', async () => {
    const [first] = pyDddModel.relations
    if (first === undefined) throw new Error('the fixture has relations')
    const model: ModelOut = {
      ...pyDddModel,
      relations: [{ ...first, id: 'api>ghost', target: 'ghost' }],
    }
    await openComponent('api', { model })

    await screen.findByText('Realized by', { exact: false })
    expect(screen.queryByRole('region', { name: 'Relations' })).toBeNull()
  })

  it('tells two components of one label apart by their packages', async () => {
    const model: ModelOut = {
      ...pyDddModel,
      relations: [
        ...pyDddModel.relations,
        {
          ...pyDddModel.relations[0],
          id: 'api>modules.ordering.application',
          target: 'modules.ordering.application',
        },
      ],
    }
    await openComponent('api', { model })

    const relations = await screen.findByRole('region', { name: 'Relations' })
    expect(
      within(relations).getByRole('button', {
        name: 'modules.ordering.application · 1 import, outgoing',
      }),
    ).toBeVisible()
  })
})

describe('Not in the model in the details card', () => {
  const unmappedModel: ModelOut = {
    ...pyDddModel,
    components: pyDddModel.components.filter((each) => each.id !== 'api'),
    relations: [],
    unmapped: ['py:mod:api.__main__', 'py:mod:api.main', 'py:mod:api.routes'],
  }

  it('shows how many modules it holds', async () => {
    await openComponent(null, { model: unmappedModel })

    expect(await screen.findByText('3 modules')).toBeVisible()
  })

  it('lists its modules, and selecting one selects it on the map', async () => {
    const { user, selected } = await openComponent(null, {
      model: unmappedModel,
    })

    const modules = await screen.findByRole('region', { name: 'Modules' })
    expect(within(modules).getAllByRole('link')).toHaveLength(3)
    await user.click(within(modules).getByRole('link', { name: 'api.routes' }))

    expect(selected()).toBe('py:mod:api.routes')
  })

  it('does not fail when nothing is unmapped', async () => {
    await openComponent(null)

    expect(await screen.findByText('0 modules')).toBeVisible()
    expect(screen.queryByRole('region', { name: 'Modules' })).toBeNull()
  })
})

describe('a component the model does not hold', () => {
  it('says so and offers to clear the selection', async () => {
    const onSelect = vi.fn()
    const { user } = await openComponent('gone', { onSelect })

    expect(await screen.findByText('Not in this model')).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Clear selection' }))

    expect(onSelect).toHaveBeenCalledWith(null)
  })
})
