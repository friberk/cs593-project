import { expect, test } from '@playwright/test'
import { appMounted } from './app.ts'

test.describe('with a dark OS', () => {
  test.use({ colorScheme: 'dark' })

  test('the first load is dark', async ({ page }) => {
    await page.goto('/')

    await expect(page.locator('html')).toHaveClass(/(^|\s)dark(\s|$)/)
  })

  test('the first paint is already dark before the app script runs', async ({
    page,
  }) => {
    // Block every script request, so only the inline script in index.html can have set the class.
    // (The built page loads hashed bundles from /assets, so no one URL names the entry.)
    let entryBlocked = false
    await page.route('**/*', (route) => {
      if (route.request().resourceType() !== 'script') return route.continue()
      entryBlocked = true
      return route.abort()
    })

    await page.goto('/')

    expect(entryBlocked).toBe(true)
    await expect(page.locator('#root')).toBeEmpty()
    await expect(page.locator('html')).toHaveClass(/(^|\s)dark(\s|$)/)
  })

  test('choosing Theme: Light from the palette persists across a reload', async ({
    page,
  }) => {
    await page.goto('/')
    await expect(page.locator('html')).toHaveClass(/(^|\s)dark(\s|$)/)
    await appMounted(page)

    await page.keyboard.press('ControlOrMeta+k')
    await page.getByRole('option', { name: 'Theme: Light' }).click()
    await expect(page.locator('html')).not.toHaveClass(/(^|\s)dark(\s|$)/)

    await page.reload()

    await appMounted(page)
    await expect(page.locator('html')).not.toHaveClass(/(^|\s)dark(\s|$)/)
    expect(await page.evaluate(() => localStorage.getItem('mage-theme'))).toBe(
      'light',
    )
  })
})

test.describe('with a light OS', () => {
  test.use({ colorScheme: 'light' })

  test('the sidebar toggle switches to dark and persists across a reload', async ({
    page,
  }) => {
    await page.goto('/')
    await expect(page.locator('html')).not.toHaveClass(/(^|\s)dark(\s|$)/)
    await appMounted(page)

    await page.getByRole('button', { name: 'Switch to dark theme' }).click()
    await expect(page.locator('html')).toHaveClass(/(^|\s)dark(\s|$)/)

    await page.reload()

    await appMounted(page)
    await expect(page.locator('html')).toHaveClass(/(^|\s)dark(\s|$)/)
    await expect(
      page.getByRole('button', { name: 'Switch to light theme' }),
    ).toBeVisible()
    expect(await page.evaluate(() => localStorage.getItem('mage-theme'))).toBe(
      'dark',
    )
  })
})
