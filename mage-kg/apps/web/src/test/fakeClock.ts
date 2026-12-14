import { vi } from 'vitest'

// For tests that wait out a backoff without waiting. Timers are fake, so 15 s takes no time. The
// requests underneath (msw, streams, undici) are real I/O that keeps its own zero- and
// one-millisecond timers, so the clock is driven in one-millisecond ticks while a test waits for
// them: time passes only when the test says so.

/** Fakes the timers and `Date`. Call in `beforeEach`, and `vi.useRealTimers()` in `afterEach`. */
export function useFakeClock() {
  vi.useFakeTimers({
    toFake: [
      'setTimeout',
      'clearTimeout',
      'setInterval',
      'clearInterval',
      'Date',
    ],
  })
}

// A real macrotask: a message on a channel, which the fake timers leave alone.
function macrotask() {
  return new Promise<void>((resolve) => {
    const { port1, port2 } = new MessageChannel()
    port1.onmessage = () => {
      port1.close()
      resolve()
    }
    port2.postMessage(null)
  })
}

/** One millisecond of fake time, then a real macrotask for the I/O under it. */
export async function tick() {
  await vi.advanceTimersByTimeAsync(1)
  await macrotask()
}

/** Ticks, with a deadline in ticks, until `condition` holds. */
export async function until(condition: () => boolean, what: string) {
  for (let turn = 0; turn < 2_000; turn += 1) {
    if (condition()) return
    await tick()
  }
  throw new Error(`Gave up waiting for ${what}`)
}

/** Lets the clock run `ms` and the I/O under it finish, for a check that something did not happen. */
export async function elapse(ms: number) {
  await vi.advanceTimersByTimeAsync(ms)
  for (let turn = 0; turn < 50; turn += 1) await tick()
}
