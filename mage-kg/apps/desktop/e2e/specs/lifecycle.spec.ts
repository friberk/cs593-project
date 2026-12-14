import { browser, expect } from '@wdio/globals'
import {
  appPids,
  closeMainWindow,
  engineStatus,
  forgetSession,
  isAlive,
  isMainWindowVisible,
  quitApp,
  waitUntil,
} from '../helpers.ts'

// The app starts the engine for this checkout (wdio.conf.ts refuses to start with one running),
// so quitting the app must stop it. This spec quits the shared app, so it runs last.
describe('lifecycle', () => {
  // Set by `before`; still undefined if `before` failed, which `after` must survive.
  let started: { appPid: number; enginePid: number } | undefined

  const processes = () => {
    if (!started) throw new Error('the before hook did not finish')
    return started
  }

  before(async () => {
    await waitUntil(async () => (await engineStatus()).running, {
      timeout: 120_000,
      message: 'the app never started its engine',
    })
    const pids = await appPids()
    expect(pids).toHaveLength(1)
    const { pid } = await engineStatus()
    expect(pid).not.toBeNull()
    started = { appPid: pids[0], enginePid: pid as number }
  })

  after(async () => {
    if (started !== undefined && !isAlive(started.appPid)) {
      await forgetSession(browser)
    }
  })

  it('closing the window keeps the engine answering', async () => {
    const { appPid, enginePid } = processes()

    await closeMainWindow(browser)
    await waitUntil(async () => !(await isMainWindowVisible(browser)), {
      timeout: 15_000,
      message: 'closing the window left it visible',
    })

    expect(isAlive(appPid)).toBe(true)
    expect(await engineStatus()).toMatchObject({
      running: true,
      pid: enginePid,
    })
  })

  it('quitting stops the engine the app started', async () => {
    const { appPid, enginePid } = processes()

    void quitApp(browser)

    await waitUntil(() => !isAlive(appPid), {
      timeout: 30_000,
      interval: 5,
      message: 'the app is still running after Quit',
    })
    // RunEvent::Exit stops the engine before the process exits, so it is gone at this instant. A
    // signal skips RunEvent::Exit, and the parent watchdog stops the engine a moment after the app.
    expect(isAlive(enginePid)).toBe(false)
    expect((await engineStatus()).running).toBe(false)
  })
})
