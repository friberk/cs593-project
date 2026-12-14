import { QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import { createElement, type ReactNode } from 'react'
import { beforeEach, describe, expect, it } from 'vitest'
import { createTestQueryClient } from '@/test/queryClient'
import { useCodeMapViewPersistence } from './persistence/useCodeMapViewPersistence'
import { srcLayout } from './projection/fixtures'
import { revealNode } from './revealNode'
import { selectView, useCodeMapStore } from './useCodeMapStore'

const TEST_MODULE = srcLayout.nodes.find((node) => node.roles.includes('test'))
const MODULE = srcLayout.nodes.find(
  (node) => node.kind === 'module' && node.roles.length === 0,
)
const PACKAGE = srcLayout.nodes.find((node) => node.kind === 'package')

beforeEach(async () => {
  useCodeMapStore.setState({ reveal: null, views: {}, layouts: {} })
  // the map of 'repo' reads its saved view the way the page does (the default handler: nothing saved)
  const client = createTestQueryClient()
  const { result } = renderHook(() => useCodeMapViewPersistence('repo'), {
    wrapper: ({ children }: { children: ReactNode }) =>
      createElement(QueryClientProvider, { client }, children),
  })
  await waitFor(() => expect(result.current.ready).toBe(true))
})

describe('revealNode', () => {
  it('asks for nothing before the repository’s saved view has been read', () => {
    if (MODULE === undefined) throw new Error('no module in the fixture')

    revealNode({
      repositoryId: 'unread',
      input: srcLayout,
      id: MODULE.id,
      level: 'module',
    })

    // opening the view would make the read skip the saved one, which the next save overwrites
    expect(useCodeMapStore.getState().views.unread).toBeUndefined()
    expect(useCodeMapStore.getState().reveal).toBeNull()
  })

  it('opens every ancestor and asks the canvas to bring the node into view', () => {
    if (MODULE === undefined) throw new Error('no module in the fixture')

    revealNode({
      repositoryId: 'repo',
      input: srcLayout,
      id: MODULE.id,
      level: 'module',
    })

    const ancestors = new Set<string>()
    for (
      let parent = MODULE.parent;
      parent !== null;
      parent =
        srcLayout.nodes.find((node) => node.id === parent)?.parent ?? null
    ) {
      ancestors.add(parent)
    }
    expect(ancestors.size).toBeGreaterThan(0)
    const view = selectView(useCodeMapStore.getState(), 'repo')
    expect([...ancestors].every((id) => view.expanded.has(id))).toBe(true)
    expect(useCodeMapStore.getState().reveal).toEqual({
      repositoryId: 'repo',
      id: MODULE.id,
    })
  })

  it('shows test code when the node is test code', () => {
    if (TEST_MODULE === undefined) throw new Error('no test module')

    revealNode({
      repositoryId: 'repo',
      input: srcLayout,
      id: TEST_MODULE.id,
      level: 'module',
    })

    expect(selectView(useCodeMapStore.getState(), 'repo').showTests).toBe(true)
  })

  it('says a module needs the Modules level, and asks for a map at that level', () => {
    if (MODULE === undefined) throw new Error('no module in the fixture')

    const result = revealNode({
      repositoryId: 'repo',
      input: srcLayout,
      id: MODULE.id,
      level: 'package',
    })

    expect(result).toEqual({ needsModules: true })
    expect(useCodeMapStore.getState().reveal).toEqual({
      repositoryId: 'repo',
      id: MODULE.id,
      level: 'module',
    })
  })

  it('asks for no level when the caller does not switch it, so the first current map answers', () => {
    if (MODULE === undefined) throw new Error('no module in the fixture')

    revealNode({
      repositoryId: 'repo',
      input: srcLayout,
      id: MODULE.id,
      level: 'package',
      switchLevel: false,
    })

    expect(useCodeMapStore.getState().reveal).toEqual({
      repositoryId: 'repo',
      id: MODULE.id,
    })
  })

  it('marks the ask as a restoring one when a deep link on load makes it', () => {
    if (MODULE === undefined) throw new Error('no module in the fixture')

    revealNode({
      repositoryId: 'repo',
      input: srcLayout,
      id: MODULE.id,
      level: 'module',
      restoring: true,
    })

    expect(useCodeMapStore.getState().reveal).toEqual({
      repositoryId: 'repo',
      id: MODULE.id,
      restoring: true,
    })
  })

  it('keeps the Packages level for a package', () => {
    if (PACKAGE === undefined) throw new Error('no package in the fixture')

    const result = revealNode({
      repositoryId: 'repo',
      input: srcLayout,
      id: PACKAGE.id,
      level: 'package',
    })

    expect(result).toEqual({ needsModules: false })
    expect(useCodeMapStore.getState().reveal).toEqual({
      repositoryId: 'repo',
      id: PACKAGE.id,
    })
  })

  it('asks for nothing when the map does not hold the node', () => {
    const result = revealNode({
      repositoryId: 'repo',
      input: srcLayout,
      id: 'py:mod:not.there',
      level: 'module',
    })

    expect(result).toEqual({ needsModules: false })
    expect(useCodeMapStore.getState().reveal).toBeNull()
  })
})
