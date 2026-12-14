import { expect, type Page } from '@playwright/test'

/**
 * The app is ready: the sidebar's Repositories group has loaded its list, and no alert is showing.
 * There is no "all is well" strip to wait for; an alert exists only while something is wrong, so
 * its absence is the signal. Fails if the list could not be loaded.
 */
export async function shellReady(page: Page) {
  const group = page
    .getByRole('navigation', { name: 'Main' })
    .getByRole('group', { name: 'Repositories' })
  await expect(group).toHaveAttribute('aria-busy', 'false', { timeout: 15000 })
  await expect(group.getByText('Could not load repositories')).toHaveCount(0)
  await expect(page.getByRole('region', { name: 'Alerts' })).toHaveCount(0)
}
