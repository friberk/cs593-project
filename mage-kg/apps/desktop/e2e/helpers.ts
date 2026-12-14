import { execFile, spawn } from 'node:child_process'
import { realpathSync } from 'node:fs'
import path from 'node:path'
import { setTimeout as sleep } from 'node:timers/promises'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'

// Node-side helpers for the desktop smoke tests: the engine, the app's processes and the app menu.
// Nothing here imports WebdriverIO, so `helpers.test.ts` runs under plain `node --test`.

const execFileAsync = promisify(execFile)

export const repoRoot = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  '../../..',
)

/**
 * The e2e build's binary. `mainBinaryName` in `tauri.e2e.conf.json` renames it, so that its WebKit
 * storage (kept under the executable name) is separate from the developer's `tauri dev` window.
 */
export const appBinary = path.join(
  repoRoot,
  'target',
  'debug',
  'mage-desktop-e2e',
)

export interface MageResult {
  exitCode: number
  stdout: string
  stderr: string
}

export type MageRunner = (args: readonly string[]) => Promise<MageResult>

/** `uv run mage <args>` from the repo root. A non-zero exit is a result, not an error. */
export const runMage: MageRunner = async (args) => {
  try {
    const { stdout, stderr } = await execFileAsync(
      'uv',
      ['run', 'mage', ...args],
      { cwd: repoRoot },
    )
    return { exitCode: 0, stdout, stderr }
  } catch (error) {
    if (isExitError(error)) {
      const { code: exitCode, stdout, stderr } = error
      return { exitCode, stdout, stderr }
    }
    throw error
  }
}

function isExitError(
  error: unknown,
): error is { code: number; stdout: string; stderr: string } {
  return (
    typeof error === 'object' &&
    error !== null &&
    'code' in error &&
    typeof error.code === 'number' &&
    'stdout' in error &&
    typeof error.stdout === 'string' &&
    'stderr' in error &&
    typeof error.stderr === 'string'
  )
}

export interface EngineStatus {
  running: boolean
  pid: number | null
  url: string | null
}

/**
 * The e2e profile's engine, from `mage status --profile e2e --json`. `dataDir` points the question
 * at another folder (the tests use it so they never depend on a real engine).
 */
export async function engineStatus({
  run = runMage,
  dataDir,
}: {
  run?: MageRunner
  dataDir?: string
} = {}): Promise<EngineStatus> {
  const args = ['status', '--profile', 'e2e', '--json']
  if (dataDir) args.push('--data-dir', dataDir)
  const { exitCode, stdout, stderr } = await run(args)
  // Status exits 1 when no engine runs and still prints the facts; anything else is a failure.
  if (exitCode > 1) {
    throw new Error(`mage status failed (exit ${exitCode}): ${stderr.trim()}`)
  }
  let facts: { running?: unknown; pid?: unknown; url?: unknown }
  try {
    facts = JSON.parse(stdout)
  } catch {
    throw new Error(
      `mage status printed no JSON (exit ${exitCode}): ${(stderr || stdout).trim()}`,
    )
  }
  return {
    running: facts.running === true,
    pid: typeof facts.pid === 'number' ? facts.pid : null,
    url: typeof facts.url === 'string' ? facts.url : null,
  }
}

/**
 * Whether a process with this id exists (signal 0 only checks). Any error other than "no such
 * process" or "not yours" says nothing about the process, so it is rethrown, not read as "gone".
 */
export function isAlive(pid: number): boolean {
  try {
    process.kill(pid, 0)
    return true
  } catch (error) {
    switch ((error as NodeJS.ErrnoException).code) {
      case 'ESRCH':
        return false
      case 'EPERM':
        // The process exists but belongs to someone else.
        return true
      default:
        throw error
    }
  }
}

/** Polls until `condition` holds, or rejects with `message` at the deadline. */
export async function waitUntil(
  condition: () => boolean | Promise<boolean>,
  {
    timeout,
    interval = 250,
    message,
  }: { timeout: number; interval?: number; message: string },
): Promise<void> {
  const deadline = Date.now() + timeout
  while (!(await condition())) {
    if (Date.now() >= deadline) {
      throw new Error(`${message} (waited ${timeout} ms)`)
    }
    await sleep(interval)
  }
}

/** The ids of the processes running exactly `binary`, from `ps -axo pid=,comm=` output. */
export function parseAppPids(psOutput: string, binary: string): number[] {
  return psOutput.split('\n').flatMap((line) => {
    const match = /^\s*(\d+)\s+(.+?)\s*$/.exec(line)
    return match?.[2] === binary ? [Number(match[1])] : []
  })
}

/** The ids of the running processes of `binary`, oldest-first as `ps` lists them. */
export async function appPids(binary = appBinary): Promise<number[]> {
  const { stdout } = await execFileAsync('ps', ['-axo', 'pid=,comm='])
  return parseAppPids(stdout, realpathSync(binary))
}

/** Runs a command to its end, killing it (and rejecting) if it outlives `timeout`. */
export function runToExit(
  command: string,
  args: readonly string[],
  timeout: number,
): Promise<{ code: number | null; signal: NodeJS.Signals | null }> {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, { stdio: 'ignore' })
    const timer = setTimeout(() => {
      child.kill('SIGKILL')
      reject(
        new Error(
          `${path.basename(command)} did not exit within ${timeout} ms`,
        ),
      )
    }, timeout)
    child.once('error', (error) => {
      clearTimeout(timer)
      reject(error)
    })
    child.once('exit', (code, signal) => {
      clearTimeout(timer)
      resolve({ code, signal })
    })
  })
}

/**
 * Quits the app through Tauri's own exit command, which is `app.exit(0)`: the call the Quit menu
 * item and the tray's Quit make, so `RunEvent::Exit` runs and the shell stops its engine. It needs
 * no keystroke, no focus and no macOS permission, and unlike SIGTERM it is a graceful exit. The app
 * dies before it can reply, so the returned promise settles with an error, or never. Do not await it:
 * wait for the process to go.
 */
export function quitApp(browser: WebdriverIO.Browser): Promise<unknown> {
  return browser.tauri
    .execute(({ core }) => core.invoke('plugin:app|exit', { code: 0 }))
    .then(
      () => undefined,
      (error: unknown) => error,
    )
}

/**
 * After the app has quit, its WebDriver server has gone with it, so the session cannot be deleted:
 * WebdriverIO's runner would try, get ECONNREFUSED and fail the spec file. Drop the session id, as
 * the runner does itself once it has deleted a session, and it has nothing left to do. The
 * `browser` that `@wdio/globals` exports is a read-only proxy, so the write happens inside a
 * command, which runs on the real browser.
 *
 * A harness workaround tied to the WebdriverIO versions pinned in the lockfile (`@wdio/runner`'s
 * `endSession` deletes the session without catching). Delete it when an upgrade makes the runner
 * tolerate a dead server. Call it only once the app process is known to be gone.
 */
export async function forgetSession(
  browser: WebdriverIO.Browser,
): Promise<void> {
  browser.addCommand('forgetSession', function (this: { sessionId?: string }) {
    this.sessionId = undefined
  })
  await (
    browser as unknown as { forgetSession(): Promise<void> }
  ).forgetSession()
}

/** Whether the main window is shown (a closed MAGE window is hidden, not destroyed). */
export async function isMainWindowVisible(
  browser: WebdriverIO.Browser,
): Promise<boolean> {
  const visible = await browser.tauri.execute(({ core }) =>
    core.invoke('plugin:window|is_visible', { label: 'main' }),
  )
  return visible === true
}

/**
 * Closes the main window through Tauri, which raises `CloseRequested` like the red button does. It
 * is not WebDriver's closeWindow, which would end the session.
 */
export async function closeMainWindow(
  browser: WebdriverIO.Browser,
): Promise<void> {
  await browser.tauri.execute(({ core }) =>
    core.invoke('plugin:window|close', { label: 'main' }),
  )
}
