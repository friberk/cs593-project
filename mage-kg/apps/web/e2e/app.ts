import { expect, type Page } from '@playwright/test'

/**
 * Waits until the app has mounted. Keys pressed before that go nowhere. The landing page has a
 * level-one heading in every state, and so does a workspace.
 */
export async function appMounted(page: Page) {
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
}
