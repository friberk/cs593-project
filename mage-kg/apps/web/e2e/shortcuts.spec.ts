import { expect, type Page } from '@playwright/test'
import { appMounted } from './app.ts'
import { test } from './seed.ts'

// These run under every browser engine: engines differ in which bindings they reserve for
// themselves (for example Firefox on Linux maps Ctrl+I to Page Info). Each test asserts the app's
// own toggle happened, so a binding the engine swallowed fails here.

// Keys pressed before the app mounts would go nowhere, so wait for the landing page first.
async function openLanding(page: Page) {
  await page.goto('/')
  await appMounted(page)
}

test('Mod+K opens the command palette', async ({ page }) => {
  await openLanding(page)

  await page.keyboard.press('ControlOrMeta+k')

  const palette = page.getByRole('dialog', { name: 'Command palette' })
  await expect(palette).toBeVisible()
  await expect(
    palette.getByRole('combobox', { name: 'Search commands' }),
  ).toBeFocused()
})

test('Mod+K closes the command palette when it is open', async ({ page }) => {
  await openLanding(page)
  await page.keyboard.press('ControlOrMeta+k')
  const palette = page.getByRole('dialog', { name: 'Command palette' })
  await expect(palette).toBeVisible()

  await page.keyboard.press('ControlOrMeta+k')

  await expect(palette).toBeHidden()
})

test('Mod+B collapses and restores the sidebar', async ({ page }) => {
  await openLanding(page)
  const sidebar = page.locator('[data-slot="sidebar"]')
  await expect(sidebar).toHaveAttribute('data-state', 'expanded')

  await page.keyboard.press('ControlOrMeta+b')
  await expect(sidebar).toHaveAttribute('data-state', 'collapsed')

  await page.keyboard.press('ControlOrMeta+b')
  await expect(sidebar).toHaveAttribute('data-state', 'expanded')
})

test('Mod+I is no shortcut in the workspace: there is no inspector to toggle', async ({
  page,
  repositoryId,
}) => {
  await page.goto(`/repos/${repositoryId}`)
  await expect(page.getByRole('region', { name: 'Code map' })).toBeVisible()

  await page.keyboard.press('ControlOrMeta+i')

  await expect(page.getByRole('complementary')).toHaveCount(0)
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(
    page.getByRole('button', { name: 'Toggle inspector' }),
  ).toHaveCount(0)
})

test('Mod+K still closes the palette while a query is typed in its text field', async ({
  page,
}) => {
  await openLanding(page)
  await page.keyboard.press('ControlOrMeta+k')
  const input = page.getByRole('combobox', { name: 'Search commands' })
  await input.fill('theme')
  await expect(input).toHaveValue('theme')

  await page.keyboard.press('ControlOrMeta+k')

  await expect(
    page.getByRole('dialog', { name: 'Command palette' }),
  ).toBeHidden()
})
