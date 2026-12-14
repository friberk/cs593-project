import type {
  LayoutEngine,
  LayoutInput,
  LayoutRequest,
  LayoutResponse,
  LayoutResult,
} from './types'

/** What `createWorkerLayout` needs of a `Worker`, so a test can stand one in. */
export type LayoutWorker = {
  postMessage(request: LayoutRequest): void
  terminate(): void
  addEventListener(
    type: 'message',
    listener: (event: MessageEvent<LayoutResponse>) => void,
  ): void
  addEventListener(type: 'error', listener: (event: ErrorEvent) => void): void
  addEventListener(type: 'messageerror', listener: () => void): void
}

// The `new URL` must stay inside `new Worker(...)`: that is the only form Vite builds as a worker
// (alone, it inlines the `.ts` file as a `data:` URL). Never `?worker&inline` either: it makes a
// `blob:` worker, which the desktop shell's CSP (`default-src 'self'`) refuses.
function spawnLayoutWorker(): LayoutWorker {
  return new Worker(new URL('./layout.worker.ts', import.meta.url), {
    type: 'module',
  })
}

type Waiter = {
  resolve: (result: LayoutResult) => void
  reject: (reason: Error) => void
}

/**
 * The layout engine for the app: ELK in a module worker, so a large graph never blocks the page.
 * The worker starts with the first layout. A newer layout supersedes an older one still running:
 * the older call waits for the newer one's answer and settles with it, so a caller never applies a
 * stale layout and never waits for one that will not come.
 */
export function createWorkerLayout(
  spawn: () => LayoutWorker = spawnLayoutWorker,
): LayoutEngine {
  let worker: LayoutWorker | undefined
  let disposed = false
  let lastId = 0
  let waiting: Waiter[] = []

  const settleAll = (settle: (waiter: Waiter) => void) => {
    const settled = waiting
    waiting = []
    for (const waiter of settled) settle(waiter)
  }
  const aborted = () =>
    new DOMException('The layout engine was disposed.', 'AbortError')

  const start = (): LayoutWorker => {
    const started = spawn()
    started.addEventListener('message', ({ data }) => {
      if (data.id !== lastId) return
      if ('error' in data) {
        const failure = new Error(data.error)
        settleAll((waiter) => waiter.reject(failure))
      } else settleAll((waiter) => waiter.resolve(data.result))
    })
    // A worker that cannot load its file fires `error` with an empty message.
    started.addEventListener('error', ({ message }) => {
      const failure = new Error(
        `The layout worker failed: ${message || 'the worker could not start'}`,
      )
      settleAll((waiter) => waiter.reject(failure))
      started.terminate()
      if (worker === started) worker = undefined
    })
    // An answer that cannot be deserialised names no request, so everyone waiting is let go; the
    // worker itself is fine.
    started.addEventListener('messageerror', () => {
      const failure = new Error(
        'The layout worker sent an answer that could not be read',
      )
      settleAll((waiter) => waiter.reject(failure))
    })
    return started
  }

  return {
    layout(input: LayoutInput) {
      if (disposed) return Promise.reject(aborted())
      worker ??= start()
      lastId += 1
      const request: LayoutRequest = { id: lastId, input }
      return new Promise<LayoutResult>((resolve, reject) => {
        waiting.push({ resolve, reject })
        worker?.postMessage(request)
      })
    },
    dispose() {
      disposed = true
      worker?.terminate()
      worker = undefined
      settleAll((waiter) => waiter.reject(aborted()))
    },
  }
}
