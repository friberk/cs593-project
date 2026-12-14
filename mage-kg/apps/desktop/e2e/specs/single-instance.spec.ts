import { browser, expect } from '@wdio/globals'
import {
  appBinary,
  appPids,
  closeMainWindow,
  isMainWindowVisible,
  runToExit,
  waitUntil,
} from '../helpers.ts'

describe('single instance', () => {
  it('a second launch focuses the existing window', async () => {
    const [first, ...others] = await appPids()
    expect(first).toBeDefined()
    expect(others).toEqual([])

    await closeMainWindow(browser)
    await waitUntil(async () => !(await isMainWindowVisible(browser)), {
      timeout: 15_000,
      message: 'closing the window left it visible',
    })

    // The second process hands its launch to the first and exits at once.
    const second = await runToExit(appBinary, [], 30_000)
    expect(second).toEqual({ code: 0, signal: null })

    await waitUntil(() => isMainWindowVisible(browser), {
      timeout: 15_000,
      message: 'the second launch did not bring the first window back',
    })
    expect(await appPids()).toEqual([first])
  })
})
