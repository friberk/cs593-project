import { expect, test as setup } from '@playwright/test'
import { E2E_TOKEN, STORAGE_STATE } from './engine.ts'
import { shellReady } from './shell.ts'

// The engine answers `/?token=…` with a redirect that sets its HttpOnly session cookie. Signing in
// once and saving the browser state spares every spec from presenting the token.
setup('sign in to the engine', async ({ page }) => {
  await page.goto(`/?token=${E2E_TOKEN}`)

  await expect(page).toHaveURL('/')
  await shellReady(page)
  await page.context().storageState({ path: STORAGE_STATE })
})
