import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

// How the e2e suite reaches its engine. The address and token are shared by the Playwright config
// (which starts the engine) and the sign-in setup (which presents the token).

export const E2E_PORT = Number(process.env.MAGE_E2E_PORT ?? 48765)

// Not a secret: the engine listens on loopback in a throwaway data folder.
export const E2E_TOKEN =
  process.env.MAGE_E2E_TOKEN ?? 'e2e-token-not-a-secret-0000000000000000000'

// The engine takes the bearer token on any request; a cookie-authenticated write would also need
// the page's origin.
export const AUTHORIZATION = { Authorization: `Bearer ${E2E_TOKEN}` }

// Always the numeric address, never `localhost`: the engine's session cookie is host-scoped, so the
// page and the sign-in must agree on the host.
export const BASE_URL = `http://127.0.0.1:${E2E_PORT}`

// Where the signed-in browser state (the session cookie) is saved for the projects to reuse, in
// Playwright's gitignored output folder.
export const STORAGE_STATE = fileURLToPath(
  new URL('./test-results/.auth/engine.json', import.meta.url),
)

// The fixture repositories the suite adds. `mise run e2e` makes the folder; the `fixtures` setup
// project fills it and saves what it built in `corpus.json` beside the repositories.
export function fixturesDir(): string {
  const dir = process.env.MAGE_E2E_FIXTURES_DIR
  if (!dir) {
    throw new Error(
      'MAGE_E2E_FIXTURES_DIR is not set; run the suite with `mise run e2e`.',
    )
  }
  return dir
}

export type BuiltFixture = { path: string; head: string }

export function readCorpus(): Record<string, BuiltFixture> {
  return JSON.parse(readFileSync(join(fixturesDir(), 'corpus.json'), 'utf8'))
}

// The folder holding the `git` shim that the e2e engine runs first on its PATH (`hold.ts`).
export const SUPPORT_DIR = fileURLToPath(new URL('./support', import.meta.url))
