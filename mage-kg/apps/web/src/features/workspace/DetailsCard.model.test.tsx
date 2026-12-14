import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { componentNodeId } from '@/features/code-map/projection/structural'
import { dddCode } from '@/features/code-map/projection/structuralFixtures'
import type { CodeMapData } from '@/features/code-map/useCodeMap'
import { getListRunsMockHandler } from '@/shared/api/generated/endpoints/runs/runs.msw'
import type { ModelOut } from '@/shared/api/generated/model/modelOut'
import { nodeFixture, serveExcerpts, serveNodes } from '@/test/codeNodes'
import {
  publishedDerive,
  pyDddModel,
  runningDerive,
  supersededDerive,
} from '@/test/models'
import { server } from '@/test/msw/server'
import { renderInWorkspaceRoute } from '@/test/renderInWorkspaceRoute'
import { readyIndexFixture } from '@/test/repositories'
import { runNodeId } from './cardSelection'
import { DetailsCard } from './DetailsCard'
import { DetailsSheet } from './DetailsSheet'

// The details card over a structural model (Phase 5A): a selection that is a component or `Not in
// the model`, and a module's or a package's `Part of` row. The model is a prop; the card is given it
// directly, since the workspace reads none until the data path (U4) passes one.

const MAP: CodeMapData = {
  input: dddCode,
  treeId: 'tree-1',
  indexedAt: null,
  counts: readyIndexFixture().counts,
  fidelity: [],
}

const API_MAIN = nodeFixture({
  id: 'py:mod:api.main',
  name: 'main',
  parent: 'py:pkg:api',
  path: 'src/api/main.py',
  file: 'src/api/main.py',
})
const SEEDWORK = nodeFixture({
  id: 'py:pkg:seedwork',
  kind: 'package',
  language_kind: 'package',
  name: 'seedwork',
  path: 'src/seedwork',
  file: 'src/seedwork/__init__.py',
})

// a folder that is no package: a source root, as `py-flat`'s `my-tools` is a plain folder
const SRC_FOLDER = nodeFixture({
  id: 'dir:src',
  kind: 'directory',
  language_kind: 'source root',
  name: 'src',
  path: 'src',
})

const DOMAIN_PACKAGE = nodeFixture({
  id: 'py:pkg:modules.catalog.domain',
  kind: 'package',
  language_kind: 'namespace package',
  name: 'domain',
  path: 'src/modules/catalog/domain',
})

const CATALOG_PACKAGE = nodeFixture({
  id: 'py:pkg:modules.catalog',
  kind: 'package',
  language_kind: 'namespace package',
  name: 'catalog',
  path: 'src/modules/catalog',
})

const API_PACKAGE = nodeFixture({
  id: 'py:pkg:api',
  kind: 'package',
  language_kind: 'package',
  name: 'api',
  path: 'src/api',
  file: 'src/api/__init__.py',
})

/** The card over py-ddd's map for the selected node, with the model it is given. */
async function openCard(
  selected: string,
  {
    model = pyDddModel,
    onSelect = () => {},
  }: { model?: ModelOut | null; onSelect?: (id: string | null) => void } = {},
) {
  serveNodes([
    API_MAIN,
    SEEDWORK,
    SRC_FOLDER,
    DOMAIN_PACKAGE,
    CATALOG_PACKAGE,
    API_PACKAGE,
  ])
  serveExcerpts([])
  return renderInWorkspaceRoute(() => (
    <DetailsCard
      repositoryId="shop"
      map={MAP}
      behind={false}
      model={model}
      selected={selected}
      level="module"
      onSelect={onSelect}
    />
  ))
}

const asideNamed = (name: string) =>
  screen.findByRole('complementary', { name })

describe('the details card for a component', () => {
  it('is named for the component, with its kind beside the name', async () => {
    await openCard(componentNodeId('modules.catalog'))

    const card = await asideNamed('catalog')
    expect(
      within(card).getByRole('heading', { level: 2, name: 'catalog' }),
    ).toBeVisible()
    expect(within(card).getByText('Component')).toBeVisible()
    expect(
      within(card).getByRole('button', { name: 'Close details' }),
    ).toBeVisible()
  })

  it('is named by the label, as the map names it, though another component shares it', async () => {
    await openCard(componentNodeId('modules.ordering.application'))

    const card = await asideNamed('application')
    expect(
      await within(card).findByRole('link', { name: 'Part of ordering' }),
    ).toBeVisible()
  })

  it('shows what realizes the component, in the body', async () => {
    await openCard(componentNodeId('modules.catalog'))

    const card = await asideNamed('catalog')
    expect(
      await within(card).findByText(
        (_, element) =>
          element?.tagName === 'P' &&
          element.textContent?.replace(/\s+/g, ' ') ===
            'Realized by 3 files · src/modules/catalog',
      ),
    ).toBeVisible()
  })

  it('closes from the close button, as for a module', async () => {
    const onSelect = vi.fn()
    const { user } = await openCard(componentNodeId('api'), { onSelect })
    const card = await asideNamed('api')

    await user.click(
      within(card).getByRole('button', { name: 'Close details' }),
    )

    expect(onSelect).toHaveBeenCalledWith(null)
  })

  it('closes with Escape, as for a module', async () => {
    const onSelect = vi.fn()
    await openCard(componentNodeId('api'), { onSelect })
    const card = await asideNamed('api')

    fireEvent.keyDown(
      within(card).getByRole('button', { name: 'Close details' }),
      {
        key: 'Escape',
      },
    )

    expect(onSelect).toHaveBeenCalledWith(null)
  })

  it('is called Details, and says so, for a component the model does not hold', async () => {
    await openCard(componentNodeId('gone'))

    const card = await asideNamed('Details')
    expect(await within(card).findByText('Not in this model')).toBeVisible()
  })

  it('is called Details for Not in the model when it is given no model', async () => {
    await openCard('model:unmapped', { model: null })

    const card = await asideNamed('Details')
    expect(await within(card).findByText('Not in this model')).toBeVisible()
  })

  it('is called Details, and says so, when it is given no model', async () => {
    await openCard(componentNodeId('api'), { model: null })

    const card = await asideNamed('Details')
    expect(await within(card).findByText('Not in this model')).toBeVisible()
  })
})

describe('the details card for Not in the model', () => {
  const unmapped: ModelOut = {
    ...pyDddModel,
    unmapped: ['py:mod:api.main', 'py:mod:api.routes'],
  }

  it('is named Not in the model, with its module count and its modules', async () => {
    await openCard('model:unmapped', { model: unmapped })

    const card = await asideNamed('Not in the model')
    expect(
      within(card).getByRole('heading', { level: 2, name: 'Not in the model' }),
    ).toBeVisible()
    expect(await within(card).findByText('2 modules')).toBeVisible()
    const modules = within(card).getByRole('region', { name: 'Modules' })
    expect(within(modules).getAllByRole('link')).toHaveLength(2)
  })
})

describe('a module’s Part of row', () => {
  it('names the component the module is part of, and the link selects the component', async () => {
    const { user, selected } = await openCard('py:mod:api.main')
    const card = await asideNamed('main')

    await user.click(
      await within(card).findByRole('link', { name: 'Part of api' }),
    )

    expect(selected()).toBe(componentNodeId('api'))
  })

  it('says a package that is a component’s own rule package realizes it, and the link selects it', async () => {
    const { user, selected } = await openCard('py:pkg:seedwork')
    const card = await asideNamed('seedwork')

    await user.click(
      await within(card).findByRole('link', { name: 'Realizes seedwork' }),
    )

    expect(selected()).toBe(componentNodeId('seedwork'))
    expect(within(card).queryByText(/Part of/)).toBeNull()
  })

  it('says a namespace package that is one of a component’s folder rules realizes it', async () => {
    const { user, selected } = await openCard('py:pkg:modules.catalog')
    const card = await asideNamed('catalog')

    await user.click(
      await within(card).findByRole('link', { name: 'Realizes catalog' }),
    )

    expect(selected()).toBe(componentNodeId('modules.catalog'))
  })

  describe('a folder that is no package', () => {
    // a folder the engine lists in a component's `folders` is `Part of` it; one whose path is a
    // component's folder rule realizes it (a pure comparison of paths, not membership)
    const withRule = (path: string): ModelOut => ({
      ...pyDddModel,
      components: [
        ...pyDddModel.components,
        {
          ...pyDddModel.components[0],
          id: 'sources',
          label: 'sources',
          parent: null,
          realized_by: [{ kind: 'folder', path }],
          modules: [],
          folders: [],
        },
      ],
    })

    it('says a folder that is one of a component’s rules realizes it, and the link selects it', async () => {
      const { user, selected } = await openCard('dir:src', {
        model: withRule('src'),
      })
      const card = await asideNamed('src')

      await user.click(
        await within(card).findByRole('link', { name: 'Realizes sources' }),
      )

      expect(selected()).toBe(componentNodeId('sources'))
      expect(within(card).queryByText(/Part of/)).toBeNull()
    })

    it('says Part of for a plain folder a component’s folders list names', async () => {
      const model: ModelOut = {
        ...pyDddModel,
        components: pyDddModel.components.map((each) =>
          each.id === 'api'
            ? { ...each, folders: [...each.folders, 'dir:src'] }
            : each,
        ),
      }
      const { user, selected } = await openCard('dir:src', { model })
      const card = await asideNamed('src')

      await user.click(
        await within(card).findByRole('link', { name: 'Part of api' }),
      )

      expect(selected()).toBe(componentNodeId('api'))
      expect(within(card).queryByText(/Realizes/)).toBeNull()
    })

    it('says nothing when no component’s rule is its path', async () => {
      await openCard('dir:src', { model: withRule('lib') })
      const card = await asideNamed('src')

      await within(card).findByText('src', { selector: 'p' })
      expect(within(card).queryByText(/Realizes|Part of/)).toBeNull()
    })
  })

  it('says a folder that is the second of two rules realizes the component too', async () => {
    const model: ModelOut = {
      ...pyDddModel,
      components: pyDddModel.components.map((each) =>
        each.id === 'seedwork'
          ? {
              ...each,
              realized_by: [
                { kind: 'folder', path: 'src/api' },
                { kind: 'folder', path: 'src/seedwork' },
              ],
              folders: ['py:pkg:api', 'py:pkg:seedwork'],
            }
          : each.id === 'api'
            ? {
                ...each,
                realized_by: [{ kind: 'file', path: 'src/api/main.py' }],
                folders: [],
              }
            : each,
      ),
    }
    await openCard('py:pkg:api', { model })
    const card = await asideNamed('api')

    expect(
      await within(card).findByRole('link', { name: 'Realizes seedwork' }),
    ).toBeVisible()
  })

  it('names the component a package under another one’s rule is part of', async () => {
    // `domain` is no component here, so the engine lists its package with catalog's
    const model: ModelOut = {
      ...pyDddModel,
      components: pyDddModel.components
        .filter((each) => each.id !== 'modules.catalog.domain')
        .map((each) =>
          each.id === 'modules.catalog'
            ? {
                ...each,
                folders: [...each.folders, 'py:pkg:modules.catalog.domain'],
              }
            : each,
        ),
    }
    await openCard('py:pkg:modules.catalog.domain', { model })
    const card = await asideNamed('domain')

    expect(
      await within(card).findByRole('link', { name: 'Part of catalog' }),
    ).toBeVisible()
    expect(within(card).queryByText(/Realizes/)).toBeNull()
  })

  it('says a package a file rule names realizes nothing: only folder rules realize', async () => {
    // a file rule's path never makes a node read `Realizes`, even when it equals the node's path
    const model: ModelOut = {
      ...pyDddModel,
      components: pyDddModel.components.map((each) =>
        each.id === 'seedwork'
          ? { ...each, realized_by: [{ kind: 'file', path: 'src/seedwork' }] }
          : each,
      ),
    }
    await openCard('py:pkg:seedwork', { model })
    const card = await asideNamed('seedwork')

    await within(card).findByRole('link', { name: 'Part of seedwork' })
    expect(within(card).queryByText(/Realizes/)).toBeNull()
  })

  it('says a module is part of its component when a file rule names its file', async () => {
    // the rule's path is the module's own path, and a file is no folder: `Part of`, never `Realizes`
    const model: ModelOut = {
      ...pyDddModel,
      components: pyDddModel.components.map((each) =>
        each.id === 'api'
          ? {
              ...each,
              realized_by: [{ kind: 'file', path: 'src/api/main.py' }],
            }
          : each,
      ),
    }
    await openCard('py:mod:api.main', { model })
    const card = await asideNamed('main')

    await within(card).findByRole('link', { name: 'Part of api' })
    expect(within(card).queryByText(/Realizes/)).toBeNull()
  })

  it('says a module is part of its component, never that it realizes it', async () => {
    await openCard('py:mod:api.main')
    const card = await asideNamed('main')

    await within(card).findByRole('link', { name: 'Part of api' })
    expect(within(card).queryByText(/Realizes/)).toBeNull()
  })

  it('says nothing for a module no component lists', async () => {
    const model: ModelOut = {
      ...pyDddModel,
      components: pyDddModel.components.map((each) =>
        each.id === 'api'
          ? {
              ...each,
              modules: each.modules.filter((id) => id !== 'py:mod:api.main'),
            }
          : each,
      ),
      unmapped: ['py:mod:api.main'],
    }
    await openCard('py:mod:api.main', { model })
    const card = await asideNamed('main')

    await within(card).findByRole('region', { name: 'Imports' })
    expect(within(card).queryByText(/Part of/)).toBeNull()
    expect(within(card).queryByText(/Not in the model/)).toBeNull()
  })

  it('says nothing when there is no model', async () => {
    await openCard('py:mod:api.main', { model: null })
    const card = await asideNamed('main')

    await within(card).findByRole('region', { name: 'Imports' })
    expect(within(card).queryByText(/Part of/)).toBeNull()
  })
})

describe('the details sheet for a component', () => {
  it('is a dialog named for the component, with the same body', async () => {
    const onSelect = vi.fn()
    serveNodes([])
    await renderInWorkspaceRoute(() => (
      <DetailsSheet
        repositoryId="shop"
        map={MAP}
        behind={false}
        model={pyDddModel}
        selected={componentNodeId('seedwork')}
        level="module"
        onSelect={onSelect}
      />
    ))

    const sheet = await screen.findByRole('dialog', { name: 'seedwork' })
    expect(await within(sheet).findByText('No purpose yet')).toBeVisible()
    expect(within(sheet).getByText('Component')).toBeVisible()
  })

  it('closes from the close button and clears the selection', async () => {
    const onSelect = vi.fn()
    serveNodes([])
    const { user } = await renderInWorkspaceRoute(() => (
      <DetailsSheet
        repositoryId="shop"
        map={MAP}
        behind={false}
        model={pyDddModel}
        selected="model:unmapped"
        level="module"
        onSelect={onSelect}
      />
    ))
    const sheet = await screen.findByRole('dialog', {
      name: 'Not in the model',
    })

    await user.click(
      within(sheet).getByRole('button', { name: 'Close details' }),
    )

    await waitFor(() => expect(onSelect).toHaveBeenCalledWith(null))
  })
})

describe('the details card for a derive run', () => {
  it('is named for the run, with its state, and lists its steps', async () => {
    server.use(getListRunsMockHandler([runningDerive]))
    await openCard(runNodeId('run-2'))

    const card = await asideNamed('Derive models')
    const steps = await within(card).findByRole('list', { name: 'Steps' })
    // the badge in the head, and the step under way
    expect(within(card).getAllByText('Running')).toHaveLength(2)
    expect(within(steps).getAllByText('Running')).toHaveLength(1)
  })

  it('shows the record of the run that made the model', async () => {
    server.use(getListRunsMockHandler([publishedDerive]))
    await openCard(runNodeId('run-1'))

    const card = await asideNamed('Derive models')
    expect(await within(card).findByText('No AI used')).toBeVisible()
  })

  it('says a run failed, with the engine’s words, in the card', async () => {
    server.use(getListRunsMockHandler([supersededDerive]))
    await openCard(runNodeId('run-3'), { model: null })

    const card = await asideNamed('Derive models')
    expect(await within(card).findByRole('alert')).toHaveTextContent(
      'The code changed while the models were derived. Derive again.',
    )
    // the badge in the head, and the step that failed
    expect(within(card).getAllByText('Failed')).toHaveLength(2)
  })

  it('says a run failed, with the engine’s words, in the sheet', async () => {
    server.use(getListRunsMockHandler([supersededDerive]))
    await renderInWorkspaceRoute(() => (
      <DetailsSheet
        repositoryId="shop"
        map={MAP}
        behind={false}
        model={null}
        selected={runNodeId('run-3')}
        level="module"
        onSelect={() => {}}
      />
    ))

    const sheet = await screen.findByRole('dialog', { name: 'Derive models' })
    expect(await within(sheet).findByRole('alert')).toHaveTextContent(
      'The code changed while the models were derived. Derive again.',
    )
  })

  it('closes from the close button, as for a node', async () => {
    server.use(getListRunsMockHandler([publishedDerive]))
    const onSelect = vi.fn()
    const { user } = await openCard(runNodeId('run-1'), { onSelect })
    const card = await asideNamed('Derive models')

    await user.click(
      within(card).getByRole('button', { name: 'Close details' }),
    )

    expect(onSelect).toHaveBeenCalledWith(null)
  })

  it('is a dialog in the sheet, with the same body', async () => {
    server.use(getListRunsMockHandler([publishedDerive]))
    await renderInWorkspaceRoute(() => (
      <DetailsSheet
        repositoryId="shop"
        map={MAP}
        behind={false}
        model={pyDddModel}
        selected={runNodeId('run-1')}
        level="module"
        onSelect={() => {}}
      />
    ))

    const sheet = await screen.findByRole('dialog', { name: 'Derive models' })
    expect(await within(sheet).findByText('No AI used')).toBeVisible()
  })
})
