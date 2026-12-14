import '@testing-library/jest-dom/vitest'
import { cleanup, configure } from '@testing-library/react'
import { afterAll, afterEach, beforeAll, vi } from 'vitest'
import { resetCodeMapViewPersistence } from '@/features/code-map/persistence/useCodeMapViewPersistence'
import { useCodeMapStore } from '@/features/code-map/useCodeMapStore'
import { useAddRepositoryDialog } from '@/features/repositories/addRepositoryStore'
import { useRepositoryActionFailures } from '@/features/repositories/repositoryActions'
import { resetEventStreamStatus } from '@/shared/api/useEventStream'
import { layoutDefaults, useLayoutStore } from '@/shared/layout/layoutStore'
import { installMatchMedia, setMediaFeatures } from './matchMedia'
import { server } from './msw/server'
import { uninstallTauri } from './tauri'

installMatchMedia()

// A wait that is right at 1 s on an idle machine ends past it when several test suites share the
// CPU (the engine's event, then the refetch, then the render). A wait that is wrong still fails,
// after 5 s instead of 1 s. 5 s is a ceiling, not a delay: a wait that matches returns at once.
// The test timeout (vite.config.ts) is longer, so the element error shows.
configure({ asyncUtilTimeout: 5_000 })

// `vi.waitFor` is the same wait with its own default, 1 s, which Testing Library's setting does not
// reach. Measured under 28 busy processes, the slowest of 706 waits in the suite took 829 ms (a
// map drawn, in the first test of a file), so the same ceiling is given here. A test that passes a
// timeout of its own keeps it.
const waitFor = vi.waitFor
vi.waitFor = (callback, options) =>
  waitFor(
    callback,
    typeof options === 'number' ? options : { timeout: 5_000, ...options },
  )

// jsdom does not implement scrolling; the router calls it on navigation.
window.scrollTo = () => {}

// jsdom does not implement scrollIntoView; cmdk scrolls the selected command into view.
window.HTMLElement.prototype.scrollIntoView = () => {}

// jsdom has no ResizeObserver; React Flow and the sidebar observe their boxes with one.
class ResizeObserverStub implements ResizeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}
window.ResizeObserver = ResizeObserverStub

// jsdom has no DOMMatrixReadOnly; React Flow reads the zoom out of its viewport's transform with it.
class DOMMatrixReadOnlyStub {
  m22: number
  constructor(transform?: string) {
    const scale = transform?.match(/scale\(([\d.]+)\)/)?.[1]
    this.m22 = scale === undefined ? 1 : Number(scale)
  }
}
window.DOMMatrixReadOnly =
  DOMMatrixReadOnlyStub as unknown as typeof DOMMatrixReadOnly

// A custom onUnhandledFrame callback that returns normally lets msw pass the request through to
// the real network (and `defaults.error()` only prints). Throwing makes msw error the request
// locally instead, which a component cannot tell from an outage. So record every unhandled
// request, throw, and fail the run from the hooks below.
const unhandled: string[] = []

function failOnUnhandledRequests() {
  const seen = unhandled.splice(0)
  if (seen.length > 0) {
    throw new Error(`Unhandled requests:\n${seen.join('\n')}`)
  }
}

beforeAll(() =>
  server.listen({
    async onUnhandledFrame({ frame }) {
      const message = await frame.getUnhandledMessage()
      unhandled.push(message)
      throw new Error(`Unhandled request: ${message}`)
    },
  }),
)
afterEach(() => {
  cleanup()
  // Every page is a browser page unless a test installs the Tauri shell.
  uninstallTauri()
  // Theme and layout persist here; every test starts from a first visit, and the layout store
  // (which a test may have changed in memory, a hidden minimap for one) starts from its defaults.
  useLayoutStore.setState(layoutDefaults())
  localStorage.clear()
  // The event stream's status is app-wide state; every test starts before the first connection.
  resetEventStreamStatus()
  // A rescan that failed in one test is not an alert in the next.
  useRepositoryActionFailures.setState({ failures: [] })
  // A dialog one test left open is not open in the next.
  useAddRepositoryDialog.setState({ open: false })
  // What a test opened on a code map, and the layouts and pins it saved, are not there in the next.
  useCodeMapStore.setState({
    views: {},
    layouts: {},
    pins: {},
    reveal: null,
    resetRequest: null,
    resetting: new Set(),
  })
  // Nor are the saved views a test read, or the saves it had waiting.
  resetCodeMapViewPersistence()
  setMediaFeatures({
    width: 1440,
    prefersDark: false,
    prefersReducedMotion: false,
  })
  server.resetHandlers()
  failOnUnhandledRequests()
})
afterAll(() => {
  // Catches requests that arrived after the file's last test.
  try {
    failOnUnhandledRequests()
  } finally {
    server.close()
  }
})
