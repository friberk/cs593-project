import { act, screen, waitFor } from '@testing-library/react'
import { http } from 'msw'
import { describe, expect, it } from 'vitest'
import { getListRepositoriesMockHandler } from '@/shared/api/generated/endpoints/repositories/repositories.msw'
import { getListRunsMockHandler } from '@/shared/api/generated/endpoints/runs/runs.msw'
import type { RepositoryOut } from '@/shared/api/generated/model'
import { useEventStreamStore } from '@/shared/api/useEventStream'
import { server } from '@/test/msw/server'
import { eventStream, frame } from '@/test/msw/sse'
import { renderApp } from '@/test/renderApp'
import {
  hashingRun,
  indexChangedEvent,
  indexedRepositoryFixture,
  indexFailureFixture,
  observationFixture,
  progressEvent,
  readyIndexFixture,
  repositoryFixture,
  runFinishedEvent,
  runFixture,
  runQueuedEvent,
  stepFixture,
  stepStartedEvent,
  succeededRun,
  treeChangedEvent,
  treeFixture,
  unscannedRepositoryFixture,
} from '@/test/repositories'
import { settled } from '@/test/settled'
import { installTauri } from '@/test/tauri'

// The page's repositories change as the test says; the stream stays open for events.
async function openPage(initial: RepositoryOut[]) {
  let repositories = initial
  const stream = eventStream([{ hold: true }])
  server.use(
    getListRepositoriesMockHandler(() => repositories),
    getListRunsMockHandler([]),
    stream.handler,
  )
  const page = await renderApp()
  await settled(page.queryClient)
  return {
    ...page,
    push: (...events: Parameters<typeof frame>[0][]) =>
      act(() => stream.push(events.map(frame).join(''))),
    serve: (next: RepositoryOut[]) => {
      repositories = next
    },
  }
}

const updates = () => screen.getByRole('status', { name: 'Run updates' })

// The announcements in the live region, one paragraph each, oldest first.
const heard = () => Array.from(updates().children, (child) => child.textContent)

describe('RunAnnouncements', () => {
  it('announces progress politely', async () => {
    const page = await openPage([
      unscannedRepositoryFixture({ last_run: succeededRun() }),
    ])
    expect(updates()).toHaveAttribute('aria-live', 'polite')
    expect(updates()).toBeEmptyDOMElement()

    // A new scan is a new run.
    const next = { run_id: 'run_next' }
    page.serve([
      unscannedRepositoryFixture({ last_run: runFixture({ id: 'run_next' }) }),
    ])
    page.push(runQueuedEvent(1, next))
    await waitFor(() =>
      expect(updates()).toHaveTextContent('mage-toolkit: scan queued'),
    )

    page.push(stepStartedEvent(2, 'list', next))
    await waitFor(() =>
      expect(heard()).toEqual([
        'mage-toolkit: scan queued',
        'mage-toolkit: listing files',
      ]),
    )
  })

  it('announces the start and end of a scan run', async () => {
    const page = await openPage([
      repositoryFixture({ last_run: succeededRun() }),
    ])
    const next = { run_id: 'run_next' }
    page.serve([
      repositoryFixture({ last_run: runFixture({ id: 'run_next' }) }),
    ])
    page.push(runQueuedEvent(1, next))
    await waitFor(() => expect(heard()).toEqual(['mage-toolkit: scan queued']))

    page.serve([
      repositoryFixture({ last_run: succeededRun({ id: 'run_next' }) }),
    ])
    page.push(runFinishedEvent(2, 'succeeded', next))

    await waitFor(() =>
      expect(heard()).toEqual([
        'mage-toolkit: scan queued',
        'mage-toolkit: scan succeeded',
      ]),
    )
  })

  it('announces a derive run as a derive, not a scan', async () => {
    const derive = (overrides: Parameters<typeof runFixture>[0] = {}) =>
      repositoryFixture({
        last_run: runFixture({
          id: 'run_derive',
          kind: 'derive',
          ...overrides,
        }),
      })
    const page = await openPage([
      repositoryFixture({ last_run: succeededRun() }),
    ])
    const next = { run_id: 'run_derive' }
    page.serve([derive()])
    page.push(runQueuedEvent(1, next))
    await waitFor(() =>
      expect(heard()).toEqual(['mage-toolkit: derive queued']),
    )

    page.serve([
      derive({
        status: 'running',
        steps: [stepFixture('pin', { status: 'running' })],
      }),
    ])
    page.push(stepStartedEvent(2, 'pin', next))
    await waitFor(() =>
      expect(heard()).toEqual([
        'mage-toolkit: derive queued',
        'mage-toolkit: pinning the version',
      ]),
    )

    page.serve([derive({ status: 'succeeded' })])
    page.push(runFinishedEvent(3, 'succeeded', next))
    await waitFor(() =>
      expect(heard().at(-1)).toBe('mage-toolkit: models derived'),
    )
  })

  it('announces a derive run that failed', async () => {
    const page = await openPage([
      repositoryFixture({ last_run: succeededRun() }),
    ])
    const next = { run_id: 'run_derive' }
    page.serve([
      repositoryFixture({
        last_run: runFixture({
          id: 'run_derive',
          kind: 'derive',
          status: 'failed',
        }),
      }),
    ])
    page.push(runFinishedEvent(1, 'failed', next))

    await waitFor(() =>
      expect(heard()).toEqual(['mage-toolkit: derive failed']),
    )
  })

  it('announces the step that starts after another has finished', async () => {
    const page = await openPage([
      unscannedRepositoryFixture({
        last_run: runFixture({
          status: 'running',
          steps: [
            stepFixture('list', { status: 'succeeded' }),
            stepFixture('hash'),
          ],
        }),
      }),
    ])

    page.push(stepStartedEvent(1, 'hash'))

    await waitFor(() =>
      expect(updates()).toHaveTextContent('mage-toolkit: hashing files'),
    )
  })

  it('does not announce every progress tick', async () => {
    const page = await openPage([
      unscannedRepositoryFixture({ last_run: hashingRun(412, 5_310) }),
    ])
    const changes: MutationRecord[] = []
    const observer = new MutationObserver((records) => changes.push(...records))
    observer.observe(updates(), {
      childList: true,
      characterData: true,
      subtree: true,
    })

    page.push(progressEvent(1, 'hash', 1_000, 5_310))
    page.push(progressEvent(2, 'hash', 2_000, 5_310))
    page.push(progressEvent(3, 'hash', 3_000, 5_310))
    // The progress is in the sidebar row by then; the live region has nothing to add.
    await screen.findByRole('link', {
      name: 'mage-toolkit, Scanning, 3,000 of 5,310 files',
    })
    observer.disconnect()

    expect(changes).toEqual([])
  })

  it('does not announce what was already there when the page loaded', async () => {
    await openPage([
      unscannedRepositoryFixture({ last_run: hashingRun(412, 5_310) }),
    ])
    expect(updates()).toBeEmptyDOMElement()
  })

  it('announces a finished scan without a version', async () => {
    const page = await openPage([
      unscannedRepositoryFixture({ last_run: hashingRun(5_000, 5_310) }),
    ])

    page.serve([repositoryFixture({ last_run: succeededRun() })])
    page.push(runFinishedEvent(1, 'succeeded'))

    await waitFor(() =>
      expect(heard()).toEqual(['mage-toolkit: scan succeeded']),
    )
  })

  it.each([
    ['failed', 'scan failed'],
    ['cancelled', 'scan cancelled'],
    ['interrupted', 'scan interrupted'],
  ] as const)('announces a run that %s', async (status, sentence) => {
    const page = await openPage([
      unscannedRepositoryFixture({ last_run: hashingRun(412, 5_310) }),
    ])

    page.serve([
      unscannedRepositoryFixture({ last_run: runFixture({ status }) }),
    ])
    page.push(runFinishedEvent(1, status))

    await waitFor(() =>
      expect(updates()).toHaveTextContent(`mage-toolkit: ${sentence}`),
    )
  })

  describe('automatic updates', () => {
    const MOVED = observationFixture({ id: 'obs_2' })
    const GONE = observationFixture({
      id: 'obs_3',
      error: { type: 'folder-missing', detail: 'It is gone.' },
    })

    it('never announces a successful automatic update', async () => {
      const page = await openPage([repositoryFixture({ last_run: null })])

      page.serve([repositoryFixture({ last_run: null, observation: MOVED })])
      page.push(treeChangedEvent(1))

      // The update has reached the cache before silence is asserted.
      await waitFor(() =>
        expect(
          page.queryClient
            .getQueryCache()
            .getAll()
            .some((query) =>
              JSON.stringify(query.state.data).includes('obs_2'),
            ),
        ).toBe(true),
      )
      await settled(page.queryClient)
      expect(updates()).toBeEmptyDOMElement()
    })

    it('does not announce an automatic update that fixes an earlier failure', async () => {
      const page = await openPage([
        repositoryFixture({ last_run: null, observation: GONE }),
      ])

      page.serve([repositoryFixture({ last_run: null, observation: MOVED })])
      page.push(treeChangedEvent(1))

      await screen.findByRole('link', { name: 'mage-toolkit' })
      await settled(page.queryClient)
      expect(updates()).toBeEmptyDOMElement()
    })

    it('announces a failed automatic update', async () => {
      const page = await openPage([repositoryFixture({ last_run: null })])

      page.serve([repositoryFixture({ last_run: null, observation: GONE })])
      page.push(
        treeChangedEvent(1, {
          observation_id: 'obs_3',
          error: { type: 'folder-missing', detail: 'It is gone.' },
        }),
      )

      await waitFor(() =>
        expect(heard()).toEqual([
          'mage-toolkit: update failed, Folder missing',
        ]),
      )
    })

    it('announces a failed automatic update once', async () => {
      const page = await openPage([repositoryFixture({ last_run: null })])
      const failing = repositoryFixture({ last_run: null, observation: GONE })

      page.serve([failing])
      page.push(treeChangedEvent(1))
      await waitFor(() => expect(heard()).toHaveLength(1))
      page.push(treeChangedEvent(2))
      await settled(page.queryClient)

      expect(heard()).toHaveLength(1)
    })

    it('announces the scan that failed, and only that, when the first index fails', async () => {
      // no map has ever been made: the scan's own failure says all there is to say, so a second
      // line about the map would be the same news twice
      const page = await openPage([
        repositoryFixture({ last_run: hashingRun(412, 5_310) }),
      ])

      page.serve([
        repositoryFixture({
          last_run: runFixture({ status: 'failed', trigger: 'manual' }),
          index: { ready: null, last_failure: indexFailureFixture() },
        }),
      ])
      page.push(
        runFinishedEvent(1, 'failed'),
        indexChangedEvent(2, { state: 'failed' }),
      )

      await waitFor(() =>
        expect(heard()).toEqual(['mage-toolkit: scan failed']),
      )
      await settled(page.queryClient)
      expect(heard()).toEqual(['mage-toolkit: scan failed'])
    })

    it('announces an index that failed for the current version, when an earlier map is on screen', async () => {
      const page = await openPage([
        indexedRepositoryFixture({
          last_run: null,
          tree: treeFixture({ id: 'tre_previous' }),
          index: {
            ready: readyIndexFixture({ tree_id: 'tre_previous' }),
            last_failure: null,
          },
        }),
      ])

      page.serve([
        repositoryFixture({
          last_run: null,
          index: {
            ready: readyIndexFixture({ tree_id: 'tre_previous' }),
            last_failure: indexFailureFixture(),
          },
        }),
      ])
      page.push(indexChangedEvent(1, { state: 'failed' }))

      await waitFor(() =>
        expect(heard()).toEqual([
          'mage-toolkit: code map could not be updated',
        ]),
      )
    })

    it('announces a failed index once', async () => {
      const page = await openPage([repositoryFixture({ last_run: null })])
      const failing = repositoryFixture({
        last_run: null,
        index: {
          ready: readyIndexFixture({ tree_id: 'tre_previous' }),
          last_failure: indexFailureFixture(),
        },
      })

      page.serve([failing])
      page.push(indexChangedEvent(1, { state: 'failed' }))
      await waitFor(() => expect(heard()).toHaveLength(1))
      page.push(treeChangedEvent(2))
      await settled(page.queryClient)

      expect(heard()).toHaveLength(1)
    })

    it('never announces an index that became ready', async () => {
      const page = await openPage([repositoryFixture({ last_run: null })])

      page.serve([indexedRepositoryFixture({ last_run: null })])
      page.push(indexChangedEvent(1))
      await settled(page.queryClient)

      expect(heard()).toEqual([])
    })

    it('says nothing of a failure for a version that is no longer the current one', async () => {
      const page = await openPage([repositoryFixture({ last_run: null })])

      page.serve([
        repositoryFixture({
          last_run: null,
          index: {
            ready: null,
            last_failure: indexFailureFixture({ tree_id: 'tre_old' }),
          },
        }),
      ])
      page.push(indexChangedEvent(1, { state: 'failed' }))
      await settled(page.queryClient)

      expect(heard()).toEqual([])
    })

    it('leaves a scan that failed to its own announcement', async () => {
      const page = await openPage([
        repositoryFixture({ last_run: hashingRun(412, 5_310) }),
      ])

      page.serve([
        repositoryFixture({
          last_run: runFixture({ status: 'failed', trigger: 'manual' }),
          observation: GONE,
        }),
      ])
      page.push(
        runFinishedEvent(1, 'failed'),
        treeChangedEvent(2, { observation_id: 'obs_3' }),
      )

      await waitFor(() =>
        expect(heard()).toEqual(['mage-toolkit: scan failed']),
      )
      await settled(page.queryClient)
      expect(heard()).toEqual(['mage-toolkit: scan failed'])
    })
  })

  it('leaves it to the shell alert to say live updates stopped, and says only that they resumed', async () => {
    await openPage([])

    // the alert ("Live updates stopped" or "Reconnecting…") is a live region of its own
    await act(async () => useEventStreamStore.setState({ status: 'offline' }))
    expect(
      await screen.findByText('Live updates stopped', {
        selector: '[data-slot="alert-title"]',
      }),
    ).toBeVisible()
    expect(updates()).toBeEmptyDOMElement()

    act(() => useEventStreamStore.setState({ status: 'connected' }))
    await waitFor(() => expect(heard()).toEqual(['Live updates resumed']))
  })

  it('says nothing about live updates that never stopped', async () => {
    await openPage([])
    act(() => useEventStreamStore.setState({ status: 'connected' }))
    expect(updates()).toBeEmptyDOMElement()
  })

  it('says nothing when the first connection follows the shell saying it was reconnecting', async () => {
    // the page loaded with the stream not yet open: the store starts at `reconnecting`
    server.use(
      getListRepositoriesMockHandler([]),
      getListRunsMockHandler([]),
      http.get('*/api/events', () => new Promise(() => {})),
    )
    await renderApp()
    expect(
      await screen.findByText(
        'Reconnecting…',
        { selector: '[data-slot="alert-title"]' },
        { timeout: 3_000 },
      ),
    ).toBeVisible()

    await act(async () => useEventStreamStore.setState({ status: 'connected' }))

    expect(updates()).toBeEmptyDOMElement()
  })

  it('says nothing when live updates return while an engine alert hid theirs', async () => {
    const shell = installTauri({
      connection: {
        state: 'running',
        url: 'http://127.0.0.1:4321',
        token: 'secret-token',
        reason: null,
      },
    })
    await openPage([])
    await shell.changeEngine({
      state: 'starting',
      url: null,
      token: null,
      reason: null,
    })
    expect(
      await screen.findByText('Starting engine…', {
        selector: '[data-slot="alert-title"]',
      }),
    ).toBeVisible()

    await act(async () => useEventStreamStore.setState({ status: 'offline' }))
    expect(screen.queryByText('Live updates stopped')).toBeNull()
    await act(async () => useEventStreamStore.setState({ status: 'connected' }))

    expect(updates()).toBeEmptyDOMElement()
  })
})
