import { QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import { HttpResponse, http } from 'msw'
import type { ReactNode } from 'react'
import { describe, expect, it } from 'vitest'
import { applyEvent } from '@/shared/api/eventCache'
import {
  getGetModelMockHandler,
  getGetModelMockHandler204,
} from '@/shared/api/generated/endpoints/models/models.msw'
import type { RunEventOut } from '@/shared/api/generated/model'
import { pyDddModel } from '@/test/models'
import { server } from '@/test/msw/server'
import { createTestQueryClient } from '@/test/queryClient'
import { useModel } from './useModel'

type Props = { tree: string | null; repository?: string }

function setup(treeId: string | null) {
  const queryClient = createTestQueryClient()
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  )
  const hook = renderHook(
    ({
      tree,
      repository = 'repo_a',
    }: {
      tree: string | null
      repository?: string
    }) => useModel(repository, tree),
    { wrapper, initialProps: { tree: treeId } as Props },
  )
  return { queryClient, ...hook }
}

describe('useModel', () => {
  it('reads the model for the shown tree', async () => {
    const asked: (string | null)[] = []
    server.use(
      http.get('*/api/repositories/:repositoryId/model', ({ request }) => {
        asked.push(new URL(request.url).searchParams.get('tree'))
        return HttpResponse.json({ ...pyDddModel, shown_tree_id: 'tre_1' })
      }),
    )

    const { result } = setup('tre_1')

    expect(result.current).toEqual({ model: null, isLoading: true })
    await waitFor(() =>
      expect(result.current.model).toEqual({
        ...pyDddModel,
        shown_tree_id: 'tre_1',
      }),
    )
    expect(result.current.isLoading).toBe(false)
    expect(asked).toEqual(['tre_1'])
  })

  it('204 is no model', async () => {
    server.use(getGetModelMockHandler204())

    const { result } = setup('tre_1')

    await waitFor(() => expect(result.current.isLoading).toBe(false))
    expect(result.current.model).toBeNull()
  })

  it('asks nothing while no map is shown', async () => {
    const asked: string[] = []
    server.use(
      http.get(
        '*/api/repositories/:repositoryId/model',
        ({ request, params }) => {
          const tree = new URL(request.url).searchParams.get('tree')
          asked.push(`${params.repositoryId}:${tree}`)
          return HttpResponse.json(pyDddModel)
        },
      ),
    )
    const { result, queryClient } = setup(null)
    expect(result.current).toEqual({ model: null, isLoading: false })

    // a second reader of the same client, with a map: once its answer is in, a request that the
    // first had asked for would have been made (and answered) before it
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    )
    const other = renderHook(() => useModel('repo_b', 'tre_9'), { wrapper })
    await waitFor(() => expect(other.result.current.model).not.toBeNull())

    expect(asked).toEqual(['repo_b:tre_9'])
    expect(result.current).toEqual({ model: null, isLoading: false })
  })

  it('stays the same model until the engine says it changed', async () => {
    const { result, rerender } = (() => {
      server.use(
        getGetModelMockHandler({ ...pyDddModel, shown_tree_id: 'tre_1' }),
      )
      return setup('tre_1')
    })()
    await waitFor(() => expect(result.current.model).not.toBeNull())
    const first = result.current.model

    rerender({ tree: 'tre_1' })

    expect(result.current.model).toBe(first)
  })

  it('keeps the previous tree’s model while the next tree’s loads', async () => {
    let release: () => void = () => {}
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    server.use(
      http.get(
        '*/api/repositories/:repositoryId/model',
        async ({ request }) => {
          const tree = new URL(request.url).searchParams.get('tree')
          if (tree === 'tre_2') await gate
          return HttpResponse.json({ ...pyDddModel, shown_tree_id: tree })
        },
      ),
    )
    const { result, rerender } = setup('tre_1')
    await waitFor(() =>
      expect(result.current.model?.shown_tree_id).toBe('tre_1'),
    )

    rerender({ tree: 'tre_2' })

    // the map is drawn from the previous model meanwhile, never from none
    expect(result.current.model?.shown_tree_id).toBe('tre_1')
    release()
    await waitFor(() =>
      expect(result.current.model?.shown_tree_id).toBe('tre_2'),
    )
  })

  it('calls the previous tree’s model stale while the next tree’s loads, and current once it lands', async () => {
    let release: () => void = () => {}
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    server.use(
      http.get(
        '*/api/repositories/:repositoryId/model',
        async ({ request }) => {
          const tree = new URL(request.url).searchParams.get('tree')
          if (tree === 'tre_2') await gate
          return HttpResponse.json({
            ...pyDddModel,
            shown_tree_id: tree,
            stale: false,
          })
        },
      ),
    )
    const { result, rerender } = setup('tre_1')
    await waitFor(() =>
      expect(result.current.model?.shown_tree_id).toBe('tre_1'),
    )
    expect(result.current.model?.stale).toBe(false)

    rerender({ tree: 'tre_2' })

    // still the previous tree's answer, and no longer taken for the shown tree's
    expect(result.current.model?.shown_tree_id).toBe('tre_1')
    expect(result.current.model?.stale).toBe(true)
    release()
    await waitFor(() =>
      expect(result.current.model?.shown_tree_id).toBe('tre_2'),
    )
    expect(result.current.model?.stale).toBe(false)
  })

  it('gives no model once no map is shown, though the previous one was', async () => {
    server.use(
      getGetModelMockHandler({ ...pyDddModel, shown_tree_id: 'tre_1' }),
    )
    const { result, rerender } = setup('tre_1')
    await waitFor(() => expect(result.current.model).not.toBeNull())

    rerender({ tree: null })

    expect(result.current).toEqual({ model: null, isLoading: false })
  })

  it('never shows one repository’s model for another', async () => {
    let release: () => void = () => {}
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    server.use(
      http.get('*/api/repositories/:repositoryId/model', async ({ params }) => {
        if (params.repositoryId === 'repo_b') await gate
        return HttpResponse.json(pyDddModel)
      }),
    )
    const { result, rerender } = setup('tre_1')
    await waitFor(() => expect(result.current.model).not.toBeNull())

    rerender({ tree: 'tre_9', repository: 'repo_b' })

    expect(result.current).toEqual({ model: null, isLoading: true })
    release()
    await waitFor(() => expect(result.current.model).not.toBeNull())
  })

  it('refetches on repository.model_changed', async () => {
    server.use(getGetModelMockHandler(pyDddModel))
    const { result, queryClient } = setup('tre_1')
    await waitFor(() =>
      expect(result.current.model?.revision_id).toBe('revision-1'),
    )

    server.use(
      getGetModelMockHandler({ ...pyDddModel, revision_id: 'revision-2' }),
    )
    applyEvent(queryClient, {
      id: 7,
      type: 'repository.model_changed',
      payload: { repository_id: 'repo_a', revision_id: 'revision-2' },
      at: '2026-11-03T09:05:00Z',
      run_id: null,
      repository_id: 'repo_a',
    } as RunEventOut)

    await waitFor(() =>
      expect(result.current.model?.revision_id).toBe('revision-2'),
    )
  })
})
