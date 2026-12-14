import { expect, test } from '@playwright/test'
import { shellReady } from './shell.ts'

test('the shell shows no alert while the API is healthy', async ({ page }) => {
  // Its own wait: the shell is quiet when all is well, so a healthy report is something this spec
  // has to see for itself.
  const healthy = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === '/api/health' &&
      response.status() === 200,
    { timeout: 15000 },
  )
  await page.goto('/')
  await healthy
  await shellReady(page)
})

test('the shell alerts that the API is unreachable when health requests fail', async ({
  page,
}) => {
  await page.route('**/api/health', (route) => route.abort())
  await page.goto('/')
  // The app retries twice with backoff before it gives up.
  await expect(page.getByRole('region', { name: 'Alerts' })).toContainText(
    'API unreachable',
    { timeout: 15000 },
  )
})
