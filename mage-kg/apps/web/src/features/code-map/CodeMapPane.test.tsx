import { act, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { renderCodeMap } from '@/test/codeMap'
import { pyDddModel } from '@/test/models'
import { CodeMapPane } from './CodeMapPane'
import { srcLayout } from './projection/fixtures'
import { dddCode, dddModel } from './projection/structuralFixtures'
import { toStructuralInput } from './projection/structuralTypes'
import { selectLayout, useCodeMapStore } from './useCodeMapStore'

const canvas = {
  repositoryId: 'repo',
  input: srcLayout,
  level: 'module' as const,
  selected: null,
  onSelect: vi.fn(),
}

describe('the code map pane', () => {
  // This runs first: React caches a lazy component once it has loaded, so only the first render in
  // a file can see the skeleton that stands in for the chunk.
  it('loads the canvas lazily behind a skeleton', async () => {
    useCodeMapStore.getState().seed('repo', new Set(['dir:src']))
    const view = renderCodeMap(<CodeMapPane canvas={canvas} />)

    // the chunk has not arrived: the skeleton stands in, and no canvas has been drawn
    expect(
      screen.getByRole('status', { name: 'Loading the code map' }),
    ).toBeInTheDocument()
    expect(view.container.querySelector('.react-flow')).toBeNull()

    expect(await screen.findByRole('tree', { name: 'Code map' })).toBeVisible()
    expect(
      screen.queryByRole('status', { name: 'Loading the code map' }),
    ).toBeNull()
  })

  it('is the code map region, with the canvas in it', async () => {
    useCodeMapStore.getState().seed('repo', new Set(['dir:src']))
    renderCodeMap(<CodeMapPane canvas={canvas} />)

    const tree = await screen.findByRole('tree', { name: 'Code map' })

    expect(screen.getByRole('region', { name: 'Code map' })).toContainElement(
      tree,
    )
  })

  it('has no title, search or strip of its own: those are the header’s', async () => {
    useCodeMapStore.getState().seed('repo', new Set(['dir:src']))
    renderCodeMap(<CodeMapPane canvas={canvas} />)
    await screen.findByRole('tree', { name: 'Code map' })

    expect(screen.queryByRole('heading')).toBeNull()
    expect(
      screen.queryByRole('button', { name: 'Search the code map' }),
    ).toBeNull()
    expect(screen.queryByRole('button', { name: 'Filters' })).toBeNull()
  })

  it('shows its empty state until it is given a map', () => {
    renderCodeMap(<CodeMapPane />)

    expect(screen.getByText('No code map yet')).toBeVisible()
    expect(screen.queryByRole('tree')).toBeNull()
    expect(screen.getByRole('region', { name: 'Code map' })).toBeVisible()
  })

  it('shows what stands in for the map when it is given one', () => {
    renderCodeMap(<CodeMapPane fallback={<p>Indexing…</p>} />)

    expect(screen.getByText('Indexing…')).toBeVisible()
    expect(screen.queryByText('No code map yet')).toBeNull()
  })

  it('with nothing shown the map says Nothing is shown. Choose what to show in the … menu.', async () => {
    useCodeMapStore.getState().seed('repo', new Set(['dir:src']))
    useCodeMapStore.getState().setLayer('repo', 'code', false)
    const view = renderCodeMap(<CodeMapPane canvas={canvas} />)

    expect(screen.getByText('Nothing is shown')).toBeVisible()
    expect(screen.getByText('Choose what to show in the … menu.')).toBeVisible()
    // no canvas is mounted, so nothing is laid out and the saved layout is left as it is
    expect(view.container.querySelector('.react-flow')).toBeNull()
    expect(screen.queryByRole('tree')).toBeNull()
    // it is the code map's own region still, so the page keeps its landmark
    expect(screen.getByRole('region', { name: 'Code map' })).toBeVisible()
  })

  it('draws the map again as soon as the code is shown', async () => {
    useCodeMapStore.getState().seed('repo', new Set(['dir:src']))
    useCodeMapStore.getState().setLayer('repo', 'code', false)
    renderCodeMap(<CodeMapPane canvas={canvas} />)

    act(() => useCodeMapStore.getState().setLayer('repo', 'code', true))

    expect(await screen.findByRole('tree', { name: 'Code map' })).toBeVisible()
    expect(screen.queryByText(/Nothing is shown/)).toBeNull()
  })

  describe('given a structural model', () => {
    const modelled = { ...canvas, input: dddCode, structural: dddModel }

    it('draws its components over the code, and as single nodes with the code off', async () => {
      useCodeMapStore.getState().seed('repo', new Set())
      renderCodeMap(<CodeMapPane canvas={modelled} />)
      const tree = await screen.findByRole('tree', { name: 'Code map' })
      expect(
        await within(tree).findByRole('treeitem', { name: /^Component api,/ }),
      ).toBeVisible()
      expect(
        within(tree).getByRole('treeitem', { name: 'main, module' }),
      ).toBeVisible()

      act(() => useCodeMapStore.getState().setLayer('repo', 'code', false))

      await vi.waitFor(() =>
        expect(
          within(tree).queryByRole('treeitem', { name: 'main, module' }),
        ).toBeNull(),
      )
      expect(
        within(tree).getByRole('treeitem', { name: /^Component api,/ }),
      ).toBeVisible()
    })

    it('a derived model draws its outlines: the engine’s ModelOut, as component tree items', async () => {
      useCodeMapStore.getState().seed('repo', new Set())
      renderCodeMap(
        <CodeMapPane
          canvas={{
            ...canvas,
            input: dddCode,
            structural: toStructuralInput(pyDddModel),
          }}
        />,
      )

      const tree = await screen.findByRole('tree', { name: 'Code map' })

      for (const name of [
        /^Component api,/,
        /^Component catalog,/,
        /^Component ordering,/,
        /^Component seedwork,/,
      ]) {
        expect(
          await within(tree).findByRole('treeitem', { name }),
        ).toBeVisible()
      }
    })

    it('says nothing is shown with the code off and the structural layer off', () => {
      useCodeMapStore.getState().setLayer('repo', 'code', false)
      useCodeMapStore.getState().setLayer('repo', 'structural', false)
      renderCodeMap(<CodeMapPane canvas={modelled} />)

      expect(screen.getByText('Nothing is shown')).toBeVisible()
      expect(screen.queryByRole('tree')).toBeNull()
    })
  })

  it('leaves the saved layout and viewport as they are while nothing is shown', () => {
    const { setLayer, saveLayout, saveViewport } = useCodeMapStore.getState()
    saveLayout('repo', 'code', new Map([['dir:src', { x: 12, y: 34 }]]), {
      sizes: new Map(),
      parents: new Map(),
      expansions: new Map(),
    })
    saveViewport('repo', 'code', { x: -40, y: 12, zoom: 0.85 })
    const saved = selectLayout(useCodeMapStore.getState(), 'repo', 'code')
    setLayer('repo', 'code', false)

    renderCodeMap(<CodeMapPane canvas={canvas} />)

    // no canvas is mounted to lay the map out and save over them
    expect(selectLayout(useCodeMapStore.getState(), 'repo', 'code')).toBe(saved)
    expect(saved?.positions.get('dir:src')).toEqual({ x: 12, y: 34 })
    expect(saved?.viewport).toEqual({ x: -40, y: 12, zoom: 0.85 })
  })
})
