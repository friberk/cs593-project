import { QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { HttpResponse, http } from 'msw'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useRepositoryActionFailures } from '@/features/repositories/repositoryActions'
import type { EngineConnection } from '@/shared/api/engine'
import type { EventStreamStatus } from '@/shared/api/events'
import { getGetHealthQueryKey } from '@/shared/api/generated/endpoints/health/health'
import { getListRepositoriesQueryKey } from '@/shared/api/generated/endpoints/repositories/repositories'
import { useEventStreamStore } from '@/shared/api/useEventStream'
import { useFakeClock } from '@/test/fakeClock'
import { healthyBody } from '@/test/msw/handlers'
import { server } from '@/test/msw/server'
import { createTestQueryClient } from '@/test/queryClient'
import { repositoryFixture, serveRepositories } from '@/test/repositories'
import { installTauri } from '@/test/tauri'
import { ShellAlertsView, useShellAlerts } from './ShellAlerts'

function setStream(status: EventStreamStatus) {
  act(() => useEventStreamStore.setState({ status }))
}

// The shell calls the hook once and its pages draw the view; here one component does both.
function ShellAlerts() {
  return <ShellAlertsView alerts={useShellAlerts()} />
}

function renderAlerts() {
  const queryClient = createTestQueryClient()
  render(
    <QueryClientProvider client={queryClient}>
      <ShellAlerts />
    </QueryClientProvider>,
  )
  return queryClient
}

const alerts = () => screen.queryByRole('region', { name: 'Alerts' })

// The health request has been answered (or has failed).
async function healthSettled(queryClient: ReturnType<typeof renderAlerts>) {
  await waitFor(() => {
    const state = queryClient.getQueryState(getGetHealthQueryKey())
    expect(state?.dataUpdateCount).toBeGreaterThan(0)
  })
}

function degradedBody(
  components: { name: string; ok: boolean; detail?: string | null }[],
) {
  return HttpResponse.json(
    {
      status: 'degraded',
      components: components.map((c) => ({ detail: null, ...c })),
    },
    { status: 503 },
  )
}

const starting: EngineConnection = {
  state: 'starting',
  url: null,
  token: null,
  reason: null,
}

// What the desktop shell reports when the engine dies: a sentence that ends in an absolute path.
const FAILURE_REASON =
  'The engine exited with code 2 (a usage error, or uv failing before the engine started). ' +
  'See /Users/ada/Library/Application Support/MAGE/logs/engine-console.log'

describe('ShellAlerts', () => {
  it('shows nothing while the engine is healthy and live', async () => {
    setStream('connected')
    const queryClient = renderAlerts()
    await healthSettled(queryClient)
    expect(queryClient.getQueryData(getGetHealthQueryKey())).toMatchObject({
      status: 'ok',
    })
    expect(alerts()).not.toBeInTheDocument()
  })

  it('shows nothing while the health check is still pending', async () => {
    setStream('connected')
    let release: () => void = () => {}
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    server.use(
      http.get('/api/health', async () => {
        await gate
        return HttpResponse.json(healthyBody)
      }),
    )
    const queryClient = renderAlerts()
    await waitFor(() =>
      expect(
        queryClient.getQueryState(getGetHealthQueryKey())?.fetchStatus,
      ).toBe('fetching'),
    )
    expect(alerts()).not.toBeInTheDocument()
    release()
    await healthSettled(queryClient)
  })

  it('shows Starting engine while the desktop shell starts it', async () => {
    installTauri({ connection: starting })
    setStream('connected')
    renderAlerts()
    const status = await screen.findByRole('status')
    expect(status).toHaveTextContent('Starting engine…')
    expect(alerts()).toBeInTheDocument()
  })

  it('shows Engine not running with the shell’s reason, wrapping a long path', async () => {
    installTauri({
      connection: {
        state: 'failed',
        url: null,
        token: null,
        reason: FAILURE_REASON,
      },
    })
    setStream('connected')
    renderAlerts()

    const alert = await screen.findByRole('alert')
    expect(within(alert).getByText('Engine not running')).toBeInTheDocument()
    const reason = within(alert).getByText(FAILURE_REASON)
    // The unit tests load no stylesheet, so there is no layout to measure: the wrapping class is
    // the contract here, and `e2e/desktop-chrome.spec.ts` checks the real box.
    expect(reason).toHaveClass('wrap-anywhere')
  })

  it('explains a failed engine that gave no reason', async () => {
    installTauri({
      connection: { state: 'failed', url: null, token: null, reason: null },
    })
    setStream('connected')
    renderAlerts()
    expect(
      await screen.findByText('The engine stopped without saying why'),
    ).toBeInTheDocument()
  })

  it('shows API unreachable only once the health request has failed, and keeps it while it is retried', async () => {
    setStream('connected')
    server.use(http.get('/api/health', () => HttpResponse.error()))
    const queryClient = renderAlerts()

    const alert = await screen.findByRole('alert')
    expect(within(alert).getByText('API unreachable')).toBeInTheDocument()
    expect(
      within(alert).getByText(
        'MAGE cannot reach the engine. It keeps trying; until then, what you see may be out of date.',
      ),
    ).toBeInTheDocument()

    // The next request is on its way and has not answered: the alert stays.
    let release: () => void = () => {}
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    server.use(
      http.get('/api/health', async () => {
        await gate
        return HttpResponse.json(healthyBody)
      }),
    )
    // Not awaited: the request is held until the gate opens.
    await act(async () => {
      void queryClient.refetchQueries({ queryKey: getGetHealthQueryKey() })
    })
    await waitFor(() =>
      expect(
        queryClient.getQueryState(getGetHealthQueryKey())?.fetchStatus,
      ).toBe('fetching'),
    )
    expect(screen.getByText('API unreachable')).toBeInTheDocument()

    await act(async () => release())
    await waitFor(() => expect(alerts()).not.toBeInTheDocument())
  })

  it('clears the alert when the engine answers again', async () => {
    setStream('connected')
    server.use(
      http.get('/api/health', () =>
        degradedBody([{ name: 'database', ok: false }]),
      ),
    )
    const queryClient = renderAlerts()
    expect(await screen.findByText('Degraded: database')).toBeInTheDocument()

    server.use(http.get('/api/health', () => HttpResponse.json(healthyBody)))
    await act(() =>
      queryClient.refetchQueries({ queryKey: getGetHealthQueryKey() }),
    )

    await waitFor(() => expect(alerts()).not.toBeInTheDocument())
  })

  it('names the failing components when the engine is degraded', async () => {
    setStream('connected')
    server.use(
      http.get('/api/health', () =>
        degradedBody([
          { name: 'database', ok: false, detail: 'connection refused' },
          { name: 'jobs', ok: true },
          { name: 'watcher', ok: false },
        ]),
      ),
    )
    renderAlerts()

    const alert = await screen.findByRole('alert')
    expect(
      within(alert).getByText('Degraded: database, watcher'),
    ).toBeInTheDocument()
    expect(
      within(alert).getByText('database: connection refused'),
    ).toBeInTheDocument()
    expect(within(alert).getByText('watcher: failing')).toBeInTheDocument()
    expect(within(alert).queryByText(/jobs/)).not.toBeInTheDocument()
  })

  it('shows plain Degraded when no component is reported failing', async () => {
    setStream('connected')
    server.use(
      http.get('/api/health', () => degradedBody([{ name: 'jobs', ok: true }])),
    )
    renderAlerts()
    expect(await screen.findByText('Degraded')).toBeInTheDocument()
  })

  describe('live updates', () => {
    beforeEach(() => useFakeClock())
    afterEach(() => vi.useRealTimers())

    it('does not show Reconnecting during the first second', () => {
      // The store starts as `reconnecting`: live updates are not arriving before the first
      // connection either, but that is not worth a flash of warning on every page load.
      renderAlerts()
      expect(screen.queryByText('Reconnecting…')).not.toBeInTheDocument()

      act(() => vi.advanceTimersByTime(999))
      expect(screen.queryByText('Reconnecting…')).not.toBeInTheDocument()

      act(() => vi.advanceTimersByTime(1))
      const status = screen.getByRole('status')
      expect(status).toHaveTextContent('Reconnecting…')
      expect(status).toHaveTextContent(
        'MAGE lost its live connection to the engine and is reconnecting. What you see may be out of date.',
      )
    })

    it('never shows a connection that came back within the second', () => {
      renderAlerts()
      act(() => vi.advanceTimersByTime(600))
      setStream('connected')
      act(() => vi.advanceTimersByTime(5_000))
      expect(alerts()).not.toBeInTheDocument()
    })
  })

  it('shows Live updates stopped when the stream is offline', async () => {
    setStream('offline')
    renderAlerts()
    const alert = await screen.findByRole('alert')
    expect(within(alert).getByText('Live updates stopped')).toBeInTheDocument()
    expect(
      within(alert).getByText(
        "MAGE cannot reach the engine's live updates. It keeps trying; until then, what you see may be out of date.",
      ),
    ).toBeInTheDocument()
  })

  it('shows no live-updates alert while the engine is reported down', async () => {
    setStream('offline')
    server.use(http.get('/api/health', () => HttpResponse.error()))
    renderAlerts()

    expect(await screen.findByText('API unreachable')).toBeInTheDocument()
    expect(screen.queryByText('Live updates stopped')).not.toBeInTheDocument()
  })

  it('shows no live-updates alert while the desktop shell starts the engine', async () => {
    installTauri({ connection: starting })
    setStream('offline')
    renderAlerts()
    expect(await screen.findByText('Starting engine…')).toBeInTheDocument()
    expect(screen.queryByText('Live updates stopped')).not.toBeInTheDocument()
  })

  it('shows both a degraded engine and stopped live updates', async () => {
    setStream('offline')
    server.use(
      http.get('/api/health', () =>
        degradedBody([{ name: 'database', ok: false }]),
      ),
    )
    renderAlerts()
    expect(await screen.findByText('Degraded: database')).toBeInTheDocument()
    expect(screen.getByText('Live updates stopped')).toBeInTheDocument()
  })

  describe('after a rescan or a stop that did not work', () => {
    it('shows a rescan that failed until it is dismissed', async () => {
      setStream('connected')
      serveRepositories([repositoryFixture({ id: 'r1', name: 'shop' })])
      const user = userEvent.setup()
      const queryClient = renderAlerts()
      await healthSettled(queryClient)

      act(() =>
        useRepositoryActionFailures.getState().report({
          repositoryId: 'r1',
          action: 'rescan',
          title: 'Could not rescan shop',
          detail: 'The engine did not answer. Try again in a moment.',
        }),
      )

      const alert = await screen.findByRole('alert')
      expect(
        within(alert).getByText('Could not rescan shop'),
      ).toBeInTheDocument()
      expect(
        within(alert).getByText(
          'The engine did not answer. Try again in a moment.',
        ),
      ).toBeInTheDocument()

      await user.click(within(alert).getByRole('button', { name: 'Dismiss' }))

      expect(alerts()).not.toBeInTheDocument()
    })

    it('drops a failure of a repository that has been removed', async () => {
      setStream('connected')
      serveRepositories([repositoryFixture({ id: 'r1', name: 'shop' })])
      const queryClient = renderAlerts()
      act(() =>
        useRepositoryActionFailures.getState().report({
          repositoryId: 'r1',
          action: 'stop',
          title: 'Could not stop the scan of shop',
          detail: 'The engine did not answer. Try again in a moment.',
        }),
      )
      expect(
        await screen.findByText('Could not stop the scan of shop'),
      ).toBeInTheDocument()

      serveRepositories([])
      await act(() =>
        queryClient.refetchQueries({ queryKey: getListRepositoriesQueryKey() }),
      )

      await waitFor(() => expect(alerts()).not.toBeInTheDocument())
      expect(useRepositoryActionFailures.getState().failures).toEqual([])
    })
  })
})
