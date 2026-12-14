import { delimiter } from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineConfig } from '@playwright/test'
import {
  BASE_URL,
  E2E_PORT,
  E2E_TOKEN,
  fixturesDir,
  STORAGE_STATE,
  SUPPORT_DIR,
} from './engine.ts'

// `mise run e2e` builds the UI into the run's own folder and makes a throwaway data folder. The config
// starts the real engine on it, serving that build, builds the fixture repositories, and signs in
// once. Every spec runs in Chromium, Firefox and WebKit (the engine behind Tauri's macOS webview),
// all against that one engine, so no spec may assume an empty app: each project adds its own copies
// of the fixture folders.
const repoRoot = fileURLToPath(new URL('../../..', import.meta.url))
const dataDir = process.env.MAGE_E2E_DATA_DIR
if (!dataDir) {
  throw new Error(
    'MAGE_E2E_DATA_DIR is not set; run the suite with `mise run e2e`.',
  )
}

// The build is the run's own (`MAGE_E2E_WEB_DIST`, inside the data folder), so no run rewrites
// files that another run's engine is serving.
const webDist = process.env.MAGE_E2E_WEB_DIST
if (!webDist) {
  throw new Error(
    'MAGE_E2E_WEB_DIST is not set; run the suite with `mise run e2e`.',
  )
}

// The add dialog starts in the fixtures folder (`MAGE_BROWSE_START`), so it lists the folders the suite
// built; the engine could browse any folder.
const fixtures = fixturesDir()

// The projects deliberately skip Playwright's `devices` presets: Desktop Chrome fakes a Windows user
// agent, and the app reads its platform from `userAgentData` / `navigator.platform` (Cmd or Ctrl),
// while the specs' `ControlOrMeta` follows the host OS. Without a preset each engine reports its
// real platform, so the two agree. (Playwright always gives WebKit a macOS user agent, but the
// app does not read the user agent.)
const signedIn = { baseURL: BASE_URL, storageState: STORAGE_STATE }

export default defineConfig({
  testDir: '.',
  outputDir: 'test-results',
  reporter: 'list',
  use: { baseURL: BASE_URL },
  webServer: {
    command: `uv run mage daemon --profile e2e --data-dir "${dataDir}" --port ${E2E_PORT}`,
    cwd: repoRoot,
    env: {
      MAGE_ENGINE_TOKEN: E2E_TOKEN,
      MAGE_BROWSE_START: fixtures,
      // A `git` that is the real one, except that it can hold a scan open at `ls-files` (see `hold.ts`).
      PATH: `${SUPPORT_DIR}${delimiter}${process.env.PATH}`,
      MAGE_E2E_GATE_DIR: fixtures,
      MAGE_WEB_DIST: webDist,
    },
    // A 401 from the health check means the engine is up and wants a token.
    url: `${BASE_URL}/api/health`,
    reuseExistingServer: false,
    timeout: 120_000,
    // Let the engine remove its discovery file and release its lock.
    gracefulShutdown: { signal: 'SIGINT', timeout: 10_000 },
  },
  projects: [
    { name: 'fixtures', testMatch: /fixtures\.setup\.ts/ },
    { name: 'setup', testMatch: /auth\.setup\.ts/, dependencies: ['fixtures'] },
    {
      name: 'chromium',
      use: { ...signedIn, browserName: 'chromium' },
      dependencies: ['setup'],
    },
    {
      name: 'firefox',
      use: { ...signedIn, browserName: 'firefox' },
      dependencies: ['setup'],
    },
    {
      name: 'webkit',
      use: { ...signedIn, browserName: 'webkit' },
      dependencies: ['setup'],
    },
  ],
})
