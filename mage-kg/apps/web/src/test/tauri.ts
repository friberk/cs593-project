import { emit } from '@tauri-apps/api/event'
import { clearMocks, mockIPC } from '@tauri-apps/api/mocks'
import { dropEngineCache, type EngineConnection } from '@/shared/api/engine'

export const ENGINE_COMMAND = 'engine_connection'
export const ENGINE_EVENT = 'engine://state'
const DIALOG_OPEN = 'plugin:dialog|open'

export interface TauriShell {
  /** Every command the page invoked, in order (event plumbing excluded). */
  readonly commands: string[]
  /** The options of every native folder picker the page opened, in order. */
  readonly pickerRequests: Record<string, unknown>[]
  /** The shell's state changed: `engine_connection` now answers `next`, and the event fires. */
  changeEngine(next: EngineConnection): Promise<void>
  /** Lets the first `engine_connection` call answer, with the state it was asked in. */
  releaseFirstAnswer(): void
}

/**
 * Pretends the page runs inside the Tauri shell. `engine_connection` answers `connection`, or
 * rejects the way an unregistered command does when `connection` is `'missing'`.
 */
export function installTauri({
  connection,
  events = true,
  holdFirstAnswer = false,
  folderPicker = null,
}: {
  /** What the native folder picker answers: the chosen path, or null when the user cancels. */
  folderPicker?: string | null
  connection: EngineConnection | 'missing'
  /** False models a shell that refuses event subscriptions (no `core:event` permission). */
  events?: boolean
  /**
   * True models a slow shell: the first `engine_connection` call answers only at
   * `releaseFirstAnswer()`, with the state it was asked in, even if that changed meanwhile.
   */
  holdFirstAnswer?: boolean
}): TauriShell {
  let current = connection
  const commands: string[] = []
  const pickerRequests: Record<string, unknown>[] = []
  let releaseFirstAnswer = () => {}
  let firstAnswer: Promise<void> | null = holdFirstAnswer
    ? new Promise<void>((resolve) => {
        releaseFirstAnswer = resolve
      })
    : null
  Object.defineProperty(globalThis, 'isTauri', {
    configurable: true,
    value: true,
  })
  mockIPC(
    (command, payload) => {
      commands.push(command)
      if (command === DIALOG_OPEN) {
        pickerRequests.push(
          (payload as { options: Record<string, unknown> }).options,
        )
        return folderPicker
      }
      if (command !== ENGINE_COMMAND || current === 'missing') {
        // Tauri rejects an invoke with the error as a plain string.
        return Promise.reject(`Command ${command} not found`)
      }
      const answer = current
      if (firstAnswer === null) return answer
      const held = firstAnswer
      firstAnswer = null
      return held.then(() => answer)
    },
    { shouldMockEvents: events },
  )
  return {
    commands,
    pickerRequests,
    releaseFirstAnswer: () => releaseFirstAnswer(),
    async changeEngine(next) {
      current = next
      await emit(ENGINE_EVENT, { state: next.state, reason: next.reason })
    },
  }
}

/** Leaves the Tauri pretence: the page is a plain browser page again. */
export function uninstallTauri() {
  Reflect.deleteProperty(globalThis, 'isTauri')
  clearMocks()
  dropEngineCache()
}
