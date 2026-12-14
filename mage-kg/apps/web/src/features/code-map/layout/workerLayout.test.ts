import { describe, expect, it } from 'vitest'
import { inputOf, leaf, previousOf } from './layout.fixtures'
import type { LayoutRequest, LayoutResponse, LayoutResult } from './types'
import { createWorkerLayout, type LayoutWorker } from './workerLayout'

/** A worker the test drives by hand: it records what it is sent and answers when told to. */
class FakeWorker implements LayoutWorker {
  posted: LayoutRequest[] = []
  terminated = false
  private onMessage: ((event: MessageEvent<LayoutResponse>) => void)[] = []
  private onError: ((event: ErrorEvent) => void)[] = []
  private onUnreadable: (() => void)[] = []

  postMessage(request: LayoutRequest) {
    this.posted.push(request)
  }
  terminate() {
    this.terminated = true
  }
  addEventListener(
    type: 'message',
    listener: (event: MessageEvent<LayoutResponse>) => void,
  ): void
  addEventListener(type: 'error', listener: (event: ErrorEvent) => void): void
  addEventListener(type: 'messageerror', listener: () => void): void
  addEventListener(
    type: 'message' | 'error' | 'messageerror',
    listener: ((event: MessageEvent<LayoutResponse>) => void) &
      ((event: ErrorEvent) => void) &
      (() => void),
  ) {
    if (type === 'message') this.onMessage.push(listener)
    else if (type === 'error') this.onError.push(listener)
    else this.onUnreadable.push(listener)
  }

  answer(response: LayoutResponse) {
    for (const listener of this.onMessage)
      listener({ data: response } as MessageEvent<LayoutResponse>)
  }
  fail(message: string) {
    for (const listener of this.onError) listener({ message } as ErrorEvent)
  }
  /** An answer that arrived but could not be deserialised. */
  unreadable() {
    for (const listener of this.onUnreadable) listener()
  }
}

const input = (...ids: string[]) => inputOf(ids.map((id) => leaf(id)))
const resultFor = (...ids: string[]): LayoutResult =>
  previousOf(
    ids.map((id) => leaf(id)),
    Object.fromEntries(ids.map((id, i) => [id, [i * 200, 0] as const])),
  )

function engineWith() {
  const workers: FakeWorker[] = []
  const engine = createWorkerLayout(() => {
    const worker = new FakeWorker()
    workers.push(worker)
    return worker
  })
  return { engine, workers }
}

describe('createWorkerLayout', () => {
  it('sends the input to the worker and resolves with its result', async () => {
    const { engine, workers } = engineWith()
    const asked = input('a', 'b')
    const pending = engine.layout(asked)
    const [worker] = workers
    expect(worker?.posted).toEqual([{ id: expect.any(Number), input: asked }])

    const result = resultFor('a', 'b')
    worker?.answer({ id: worker.posted[0]?.id ?? -1, result })
    expect(await pending).toBe(result)
  })

  it('starts the worker only when the first layout is asked for', () => {
    const { engine, workers } = engineWith()
    expect(workers).toHaveLength(0)
    void engine.layout(input('a'))
    void engine.layout(input('a', 'b'))
    expect(workers).toHaveLength(1)
  })

  it('lets a newer layout supersede an older one', async () => {
    const { engine, workers } = engineWith()
    const older = engine.layout(input('a'))
    const newer = engine.layout(input('a', 'b'))
    const [worker] = workers
    const [first, second] = worker?.posted ?? []
    expect(first?.id).not.toBe(second?.id)

    // the answer to the older request arrives first, and settles nothing
    let settled = false
    void Promise.race([older, newer]).then(() => {
      settled = true
    })
    worker?.answer({ id: first?.id ?? -1, result: resultFor('a') })
    await Promise.resolve()
    expect(settled).toBe(false)

    // the newer one's answer settles both, with the newer result
    const result = resultFor('a', 'b')
    worker?.answer({ id: second?.id ?? -1, result })
    expect(await newer).toBe(result)
    expect(await older).toBe(result)
  })

  it('ignores an answer that arrives after a newer layout settled', async () => {
    const { engine, workers } = engineWith()
    const older = engine.layout(input('a'))
    const newer = engine.layout(input('a', 'b'))
    const [worker] = workers
    const [first, second] = worker?.posted ?? []
    const result = resultFor('a', 'b')
    worker?.answer({ id: second?.id ?? -1, result })
    worker?.answer({ id: first?.id ?? -1, result: resultFor('a') })
    expect(await older).toBe(result)
    expect(await newer).toBe(result)
  })

  it('rejects with the worker’s message when a layout fails', async () => {
    const { engine, workers } = engineWith()
    const pending = engine.layout(input('a'))
    const [worker] = workers
    worker?.answer({ id: worker.posted[0]?.id ?? -1, error: 'no such node' })
    await expect(pending).rejects.toThrow('no such node')
  })

  it('rejects the layouts waiting when the worker fails, and starts a new worker for the next', async () => {
    const { engine, workers } = engineWith()
    const pending = engine.layout(input('a'))
    workers[0]?.fail('could not load the layout worker')
    await expect(pending).rejects.toThrow(
      'The layout worker failed: could not load the layout worker',
    )
    expect(workers[0]?.terminated).toBe(true)

    void engine.layout(input('a'))
    expect(workers).toHaveLength(2)
  })

  it('says why when the worker fails without a message, as a module that cannot load does', async () => {
    const { engine, workers } = engineWith()
    const pending = engine.layout(input('a'))
    workers[0]?.fail('')
    await expect(pending).rejects.toThrow(
      'The layout worker failed: the worker could not start',
    )
  })

  it('rejects the layouts waiting when an answer cannot be read', {
    timeout: 500,
  }, async () => {
    const { engine, workers } = engineWith()
    const pending = engine.layout(input('a'))
    workers[0]?.unreadable()
    await expect(pending).rejects.toThrow(
      'The layout worker sent an answer that could not be read',
    )
    // the worker is still good: the next layout uses it
    void engine.layout(input('a'))
    expect(workers).toHaveLength(1)
    expect(workers[0]?.terminated).toBe(false)
  })

  it('terminates the worker on dispose', () => {
    const { engine, workers } = engineWith()
    void engine.layout(input('a')).catch(() => {})
    engine.dispose()
    expect(workers[0]?.terminated).toBe(true)
  })

  it('abandons the layouts waiting when it is disposed, and refuses new ones', async () => {
    const { engine } = engineWith()
    const pending = engine.layout(input('a'))
    engine.dispose()
    await expect(pending).rejects.toMatchObject({ name: 'AbortError' })
    await expect(engine.layout(input('a'))).rejects.toMatchObject({
      name: 'AbortError',
    })
  })
})
