import { existsSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { appBinary, engineStatus } from './helpers.ts'

const here = path.dirname(fileURLToPath(import.meta.url))
const spec = (name: string) => path.join(here, 'specs', `${name}.spec.ts`)

export const config: WebdriverIO.Config = {
  runner: 'local',
  // With one instance the service starts a single app for the whole run, and every spec drives
  // it. lifecycle.spec.ts quits that app, so it runs last.
  specs: [
    spec('launch'),
    spec('single-instance'),
    spec('code-map'),
    spec('lifecycle'),
  ],
  maxInstances: 1,
  capabilities: [
    {
      browserName: 'tauri',
      'tauri:options': { application: appBinary },
    } as WebdriverIO.Capabilities,
  ],
  // The embedded provider talks to tauri-plugin-wdio-webdriver inside the app: no tauri-driver.
  services: [
    [
      '@wdio/tauri-service',
      { driverProvider: 'embedded', captureBackendLogs: true },
    ],
  ],
  framework: 'mocha',
  reporters: ['spec'],
  logLevel: 'warn',
  // The first spec waits up to 120 s for a cold start (uv resolves, then the engine boots).
  mochaOpts: { ui: 'bdd', timeout: 150_000 },

  // Runs before the service starts the app.
  async onPrepare() {
    if (!existsSync(appBinary)) {
      throw new Error(
        `${appBinary} is missing. Build it with: mise run e2e:desktop`,
      )
    }
    const engine = await engineStatus()
    if (engine.running) {
      throw new Error(
        `An e2e engine is already running (pid ${engine.pid}): stop the running e2e engine first.`,
      )
    }
  },
}
