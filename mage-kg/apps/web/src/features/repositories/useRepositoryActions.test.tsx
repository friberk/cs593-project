import { QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import { HttpResponse, http } from 'msw'
import type { ReactNode } from 'react'
import { describe, expect, it } from 'vitest'
import type { RepositoryOut } from '@/shared/api/generated/model'
import { server } from '@/test/msw/server'
import { createTestQueryClient } from '@/test/queryClient'
import {
  problemFixture,
  repositoryFixture,
  runFixture,
  succeededRun,
} from '@/test/repositories'
import { useRepositoryActionFailures } from './repositoryActions'
import { useRepositoryActions } from './useRepositoryActions'

function setup(repository: RepositoryOut) {
  const queryClient = createTestQueryClient()
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  )
  return renderHook(() => useRepositoryActions(repository), { wrapper })
}

const failures = () => useRepositoryActionFailures.getState().failures

const IDLE = repositoryFixture({ id: 'repo_a', name: 'shop' })
const SCANNING = repositoryFixture({
  id: 'repo_a',
  name: 'shop',
  last_run: runFixture({ id: 'run_live', status: 'running' }),
})

function conflict(slug: string, detail: string) {
  return HttpResponse.json(
    problemFixture(slug, { status: 409, title: 'Conflict', detail }),
    {
      status: 409,
      headers: { 'Content-Type': 'application/problem+json' },
    },
  )
}

const DERIVING = repositoryFixture({
  id: 'repo_a',
  name: 'shop',
  last_run: runFixture({ id: 'run_derive', kind: 'derive', status: 'running' }),
})

describe('useRepositoryActions', () => {
  it('a derive run is not a scan', () => {
    const { result } = setup(DERIVING)

    expect(result.current.scanning).toBe(false)
    expect(result.current.deriving).toBe(true)
    expect(setup(SCANNING).result.current.deriving).toBe(false)
    expect(
      setup(
        repositoryFixture({
          last_run: runFixture({ kind: 'derive', status: 'queued' }),
        }),
      ).result.current.deriving,
    ).toBe(true)
    expect(
      setup(
        repositoryFixture({
          last_run: runFixture({ kind: 'derive', status: 'succeeded' }),
        }),
      ).result.current.deriving,
    ).toBe(false)
  })

  it('stops no scan while a derive runs', async () => {
    let asked = 0
    server.use(
      http.post('*/api/runs/:runId/cancel', () => {
        asked += 1
        return HttpResponse.json(runFixture({ status: 'cancelled' }))
      }),
    )
    const { result } = setup(DERIVING)

    act(() => result.current.stopScan())

    expect(result.current.pending).toBe(false)
    expect(asked).toBe(0)
  })

  it('derives the repository’s models', async () => {
    const asked: string[] = []
    server.use(
      http.post('*/api/repositories/:repositoryId/derive', ({ params }) => {
        asked.push(String(params.repositoryId))
        return HttpResponse.json(runFixture({ kind: 'derive' }), {
          status: 202,
        })
      }),
    )
    const { result } = setup(IDLE)

    act(() => result.current.derive())

    await waitFor(() => expect(asked).toEqual(['repo_a']))
    await waitFor(() => expect(result.current.pending).toBe(false))
    expect(failures()).toEqual([])
  })

  it('says nothing when a run is already under way', async () => {
    let asked = 0
    server.use(
      http.post('*/api/repositories/:repositoryId/derive', () => {
        asked += 1
        return conflict(
          'run-already-active',
          'The repository already has an active run.',
        )
      }),
    )
    const { result } = setup(IDLE)

    act(() => result.current.derive())

    await waitFor(() => expect(asked).toBe(1))
    await waitFor(() => expect(result.current.pending).toBe(false))
    expect(failures()).toEqual([])
  })

  it('reports a refused derive with the engine’s own detail', async () => {
    server.use(
      http.post('*/api/repositories/:repositoryId/derive', () =>
        conflict(
          'repository-not-indexed',
          'This repository is not indexed yet.',
        ),
      ),
    )
    const { result } = setup(IDLE)

    act(() => result.current.derive())

    await waitFor(() => expect(failures()).toHaveLength(1))
    expect(failures()[0]).toMatchObject({
      repositoryId: 'repo_a',
      action: 'derive',
      title: 'Could not derive models for shop',
      detail: 'This repository is not indexed yet.',
    })
  })

  it('reports an unanswered derive as a failure', async () => {
    server.use(
      http.post('*/api/repositories/:repositoryId/derive', () =>
        HttpResponse.error(),
      ),
    )
    const { result } = setup(IDLE)

    act(() => result.current.derive())

    await waitFor(() => expect(failures()).toHaveLength(1))
    expect(failures()[0]).toMatchObject({
      detail: 'The engine did not answer. Try again in a moment.',
    })
  })

  it('says it is scanning while the last run is queued or running', () => {
    expect(setup(IDLE).result.current.scanning).toBe(false)
    expect(setup(SCANNING).result.current.scanning).toBe(true)
    expect(
      setup(repositoryFixture({ last_run: runFixture({ status: 'queued' }) }))
        .result.current.scanning,
    ).toBe(true)
    expect(
      setup(repositoryFixture({ last_run: succeededRun() })).result.current
        .scanning,
    ).toBe(false)
  })

  it('rescans the repository', async () => {
    const asked: string[] = []
    server.use(
      http.post('*/api/repositories/:repositoryId/scan', ({ params }) => {
        asked.push(String(params.repositoryId))
        return HttpResponse.json(runFixture(), { status: 202 })
      }),
    )
    const { result } = setup(IDLE)

    act(() => result.current.rescan())

    await waitFor(() => expect(asked).toEqual(['repo_a']))
    await waitFor(() => expect(result.current.pending).toBe(false))
    expect(failures()).toEqual([])
  })

  it('says nothing when a scan is already under way', async () => {
    let asked = 0
    server.use(
      http.post('*/api/repositories/:repositoryId/scan', () => {
        asked += 1
        return conflict(
          'run-already-active',
          'The repository already has an active run.',
        )
      }),
    )
    const { result } = setup(IDLE)

    act(() => result.current.rescan())

    await waitFor(() => expect(asked).toBe(1))
    await waitFor(() => expect(result.current.pending).toBe(false))
    expect(failures()).toEqual([])
  })

  it('stops the active run', async () => {
    const stopped: string[] = []
    server.use(
      http.post('*/api/runs/:runId/cancel', ({ params }) => {
        stopped.push(String(params.runId))
        return HttpResponse.json(runFixture({ status: 'cancelled' }))
      }),
    )
    const { result } = setup(SCANNING)

    act(() => result.current.stopScan())

    await waitFor(() => expect(stopped).toEqual(['run_live']))
    await waitFor(() => expect(result.current.pending).toBe(false))
    expect(failures()).toEqual([])
  })

  it('says nothing when the run had already finished', async () => {
    let asked = 0
    server.use(
      http.post('*/api/runs/:runId/cancel', () => {
        asked += 1
        return conflict('run-not-cancellable', 'The run has already finished.')
      }),
    )
    const { result } = setup(SCANNING)

    act(() => result.current.stopScan())

    await waitFor(() => expect(asked).toBe(1))
    await waitFor(() => expect(result.current.pending).toBe(false))
    expect(failures()).toEqual([])
  })

  it('stops nothing when there is no run to stop', () => {
    const { result } = setup(repositoryFixture({ last_run: null }))

    act(() => result.current.stopScan())

    expect(result.current.pending).toBe(false)
    expect(failures()).toEqual([])
  })

  it('reports an unanswered rescan as a failure', async () => {
    server.use(
      http.post('*/api/repositories/:repositoryId/scan', () =>
        HttpResponse.error(),
      ),
    )
    const { result } = setup(IDLE)

    act(() => result.current.rescan())

    await waitFor(() => expect(failures()).toHaveLength(1))
    expect(failures()[0]).toMatchObject({
      repositoryId: 'repo_a',
      title: 'Could not rescan shop',
      detail: 'The engine did not answer. Try again in a moment.',
    })
  })

  it('reports a refused rescan with the engine’s own detail', async () => {
    server.use(
      http.post('*/api/repositories/:repositoryId/scan', () =>
        HttpResponse.json(
          problemFixture('repository-not-found', {
            status: 404,
            title: 'Repository not found',
            detail: 'No repository has the id repo_a.',
          }),
          {
            status: 404,
            headers: { 'Content-Type': 'application/problem+json' },
          },
        ),
      ),
    )
    const { result } = setup(IDLE)

    act(() => result.current.rescan())

    await waitFor(() => expect(failures()).toHaveLength(1))
    expect(failures()[0]).toMatchObject({
      title: 'Could not rescan shop',
      detail: 'No repository has the id repo_a.',
    })
  })

  it('reports an unanswered stop as a failure', async () => {
    server.use(
      http.post('*/api/runs/:runId/cancel', () => HttpResponse.error()),
    )
    const { result } = setup(SCANNING)

    act(() => result.current.stopScan())

    await waitFor(() => expect(failures()).toHaveLength(1))
    expect(failures()[0]).toMatchObject({
      repositoryId: 'repo_a',
      title: 'Could not stop the scan of shop',
      detail: 'The engine did not answer. Try again in a moment.',
    })
  })
})
