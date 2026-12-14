import { expect, type Page } from '@playwright/test'
import { appMounted } from './app.ts'
import { settle, violationsOf } from './axe.ts'
import { seedName, test } from './seed.ts'
import { shellReady } from './shell.ts'

// The landing page is scanned with the list loaded and at least the project's own seeded
// repository in it, so what is scanned does not depend on which other projects have added theirs.
async function ready(page: Page, project: string) {
  // The real API is up in the e2e stack, so the shell shows no alert once the list has loaded.
  // First, so that the row below is waited for only once the list can have it, however loaded the
  // machine is with the other browsers.
  await shellReady(page)
  await expect(
    page
      .getByRole('navigation', { name: 'Main' })
      .getByRole('link', { name: new RegExp(`^${seedName(project)}\\b`) }),
  ).toBeVisible({ timeout: 15000 })
  await settle(page)
}

for (const colorScheme of ['light', 'dark'] as const) {
  test.describe(`axe, ${colorScheme} mode`, () => {
    test.use({ colorScheme })

    test('the landing page has no violations', async ({
      page,
      repositoryId,
    }, testInfo) => {
      expect(repositoryId).toBeTruthy()
      await page.goto('/')
      await ready(page, testInfo.project.name)

      expect(await violationsOf(page)).toEqual([])
    })

    test('the workspace has no violations', async ({
      page,
      repositoryId,
    }, testInfo) => {
      await page.goto(`/repos/${repositoryId}`)
      await expect(page.getByRole('region', { name: 'Code map' })).toBeVisible()
      await ready(page, testInfo.project.name)

      expect(await violationsOf(page)).toEqual([])
    })

    // The canvas may leave `color-contrast` under axe's `incomplete` (it cannot tell what is behind a
    // node), which is not a violation: only `violations` fail a scan.
    test('the populated code map has no accessibility violations', async ({
      page,
      a11yDddRepositoryId,
    }) => {
      await page.setViewportSize({ width: 1440, height: 900 })
      await page.goto(`/repos/${a11yDddRepositoryId}`)
      await expect(
        page.getByRole('treeitem', { name: 'api, package, 3 modules' }),
      ).toBeVisible({ timeout: 30_000 })
      await settle(page)

      expect(await violationsOf(page)).toEqual([])
    })

    test('the details card with an excerpt has no accessibility violations', async ({
      page,
      a11yDddRepositoryId,
    }) => {
      await page.setViewportSize({ width: 1440, height: 900 })
      await page.goto(`/repos/${a11yDddRepositoryId}`)
      const api = page.getByRole('treeitem', {
        name: 'api, package, 3 modules',
      })
      await expect(api).toBeVisible({ timeout: 30_000 })
      await api.focus()
      await page.keyboard.press('ArrowRight')
      await expect(api).toHaveAttribute('aria-expanded', 'true')
      // The first view opens at up to 150%, so the opened package can reach past the pane's edge,
      // where a click would land under the card. The keyboard brings a node into view, as a user's
      // would (Right goes into the package, Down to the next module: `__main__`, then `main`).
      await page.keyboard.press('ArrowRight')
      await page.keyboard.press('ArrowDown')
      const main = page.getByRole('treeitem', { name: 'main, module' })
      await expect(main).toBeFocused()
      await main.click()
      const card = page.getByRole('complementary')
      await card.getByRole('button', { name: 'Source' }).click()
      await expect(
        card.getByRole('region', { name: 'Source of src/api/main.py' }),
      ).toContainText('app = FastAPI()', { timeout: 30_000 })
      await settle(page)

      expect(await violationsOf(page)).toEqual([])
    })

    test('the details card of a package has no accessibility violations', async ({
      page,
      a11yDddRepositoryId,
    }) => {
      await page.setViewportSize({ width: 1440, height: 900 })
      await page.goto(`/repos/${a11yDddRepositoryId}`)
      const api = page.getByRole('treeitem', {
        name: 'api, package, 3 modules',
      })
      await expect(api).toBeVisible({ timeout: 30_000 })
      await api.click()
      // its imports with its modules, one row each with the count, the modules and the lines
      await expect(
        page
          .getByRole('complementary')
          .getByRole('link', { name: 'fastapi, 1 import via main' }),
      ).toBeVisible({ timeout: 30_000 })
      await settle(page)

      expect(await violationsOf(page)).toEqual([])
    })

    test('the details card of a namespace package, with its Contents rows, has no accessibility violations', async ({
      page,
      a11yDddRepositoryId,
    }) => {
      await page.setViewportSize({ width: 1440, height: 900 })
      await page.goto(`/repos/${a11yDddRepositoryId}`)
      const modules = page.getByRole('treeitem', {
        name: /^modules, namespace package/,
      })
      await expect(modules).toBeVisible({ timeout: 30_000 })
      await modules.focus()
      await page.keyboard.press('ArrowRight')
      await page
        .getByRole('treeitem', { name: /^catalog, namespace package/ })
        .click()
      // each row reads `domain 1`: its name starts with the name and the count, in that order
      await expect(
        page
          .getByRole('complementary')
          .getByRole('link', { name: 'domain, 1 module, namespace package' }),
      ).toBeVisible({ timeout: 30_000 })
      await settle(page)

      expect(await violationsOf(page)).toEqual([])
    })

    test('the header’s "…" menu, open, has no accessibility violations', async ({
      page,
      a11yDddRepositoryId,
    }) => {
      await page.setViewportSize({ width: 1440, height: 900 })
      await page.goto(`/repos/${a11yDddRepositoryId}`)
      await expect(
        page.getByRole('treeitem', { name: 'api, package, 3 modules' }),
      ).toBeVisible({ timeout: 30_000 })
      // the strip's own button: the sidebar's rows have buttons of the same start
      await page
        .locator('header', { has: page.getByRole('heading', { level: 1 }) })
        .getByRole('button', { name: /^More for / })
        .click()
      const menu = page.getByRole('menu')
      await expect(menu).toBeVisible()
      // the Canvas group, the level, the filters and the repository's own group are all in it
      await expect(menu.getByRole('group', { name: 'Canvas' })).toBeVisible()
      await expect(menu.getByRole('group', { name: 'Show' })).toBeVisible()
      await settle(page)

      // the menu is a popup, portaled outside every landmark: see `violationsOf`
      expect(await violationsOf(page, { popup: menu })).toEqual([])
    })

    test('the canvas pill, with Pan pressed and the lock on, has no accessibility violations', async ({
      page,
      a11yDddRepositoryId,
    }) => {
      await page.setViewportSize({ width: 1440, height: 900 })
      await page.goto(`/repos/${a11yDddRepositoryId}`)
      await expect(
        page.getByRole('treeitem', { name: 'api, package, 3 modules' }),
      ).toBeVisible({ timeout: 30_000 })
      const pill = page.getByRole('toolbar', { name: 'Canvas controls' })
      await pill.getByRole('button', { name: 'Pan' }).click()
      const lock = pill.getByRole('button', { name: 'Lock node positions' })
      await lock.click()
      // a toggle keeps its name: `aria-pressed` says it is on
      await expect(lock).toHaveAttribute('aria-pressed', 'true')
      await settle(page)

      expect(await violationsOf(page)).toEqual([])
    })

    test('the pill’s zoom menu, open, has no accessibility violations', async ({
      page,
      a11yDddRepositoryId,
    }) => {
      await page.setViewportSize({ width: 1440, height: 900 })
      await page.goto(`/repos/${a11yDddRepositoryId}`)
      await expect(
        page.getByRole('treeitem', { name: 'api, package, 3 modules' }),
      ).toBeVisible({ timeout: 30_000 })
      await page
        .getByRole('toolbar', { name: 'Canvas controls' })
        .getByRole('button', { name: /^Zoom: / })
        .click()
      const menu = page.getByRole('menu')
      await expect(menu).toBeVisible()
      // the names are the words alone: the keys are `aria-keyshortcuts` and hidden text
      await expect(
        menu.getByRole('menuitem', { name: 'Zoom to fit' }),
      ).toBeVisible()
      await expect(
        menu.getByRole('menuitem', { name: 'Zoom to 100%' }),
      ).toBeVisible()
      await settle(page)

      // a popup, portaled outside every landmark: see `violationsOf`
      expect(await violationsOf(page, { popup: menu })).toEqual([])
    })

    test('a map at a zoom other than 100% has no accessibility violations', async ({
      page,
      a11yDddRepositoryId,
    }) => {
      await page.setViewportSize({ width: 1440, height: 900 })
      await page.goto(`/repos/${a11yDddRepositoryId}`)
      await expect(
        page.getByRole('treeitem', { name: 'api, package, 3 modules' }),
      ).toBeVisible({ timeout: 30_000 })
      // the zoom menu's name says the zoom it shows, whatever the zoom is
      const zoom = page.getByRole('button', { name: /^Zoom: \d+%$/ })
      await page.getByRole('button', { name: 'Zoom out' }).click()
      await expect(zoom).not.toHaveText('100%')
      await settle(page)

      expect(await violationsOf(page)).toEqual([])
    })

    test('the details card of a module with a type-only import has no accessibility violations', async ({
      page,
      a11yCycleRepositoryId,
    }) => {
      await page.setViewportSize({ width: 1440, height: 900 })
      await page.goto(`/repos/${a11yCycleRepositoryId}`)
      // pkg.b imports pkg.c only under TYPE_CHECKING
      const b = page.getByRole('treeitem', {
        name: 'b, module, in an import cycle',
      })
      await expect(b).toBeVisible({ timeout: 30_000 })
      await b.click()
      await expect(
        page
          .getByRole('complementary')
          .getByRole('link', { name: 'pkg.c, line 5, type only' }),
      ).toBeVisible({ timeout: 30_000 })
      await settle(page)

      expect(await violationsOf(page)).toEqual([])
    })

    // The models scans draw `py-ddd-models-a11y-<project>`, which the fixture derives through the
    // API: the structural layer is on by default, so the map holds the model's eight components.
    test('the structural map has no accessibility violations', async ({
      page,
      a11yDddModelsRepositoryId,
    }) => {
      await page.setViewportSize({ width: 1440, height: 900 })
      await page.goto(`/repos/${a11yDddModelsRepositoryId}`)
      await expect(
        page.getByRole('treeitem', { name: /^Component catalog,/ }),
      ).toBeVisible({ timeout: 30_000 })
      await settle(page)

      expect(await violationsOf(page)).toEqual([])
    })

    test('the details card of a component has no accessibility violations', async ({
      page,
      a11yDddModelsRepositoryId,
    }) => {
      await page.setViewportSize({ width: 1440, height: 900 })
      await page.goto(`/repos/${a11yDddModelsRepositoryId}`)
      const catalog = page.getByRole('treeitem', {
        name: /^Component catalog,/,
      })
      await expect(catalog).toBeVisible({ timeout: 30_000 })
      await catalog.getByText('catalog', { exact: true }).click()
      const card = page.getByRole('complementary', { name: 'catalog' })
      // what realizes it, its parts and its relations are all in the card
      await expect(card.getByText(/^Realized by 3\sfiles/)).toBeVisible()
      await expect(card.getByRole('region', { name: 'Parts' })).toBeVisible()
      await settle(page)

      expect(await violationsOf(page)).toEqual([])
    })

    for (const layer of ['Code', 'Structural model'] as const) {
      test(`the open ${layer} submenu has no accessibility violations`, async ({
        page,
        a11yDddModelsRepositoryId,
      }) => {
        await page.setViewportSize({ width: 1440, height: 900 })
        await page.goto(`/repos/${a11yDddModelsRepositoryId}`)
        await expect(
          page.getByRole('treeitem', { name: /^Component catalog,/ }),
        ).toBeVisible({ timeout: 30_000 })
        await page
          .locator('header', { has: page.getByRole('heading', { level: 1 }) })
          .getByRole('button', { name: /^More for / })
          .click()
        const menu = page.getByRole('menu').first()
        // opened with the keyboard (→ on the row): `settle` parks the pointer in the corner, which
        // would close a submenu that hover opened
        const row = menu.getByRole('menuitem', {
          name: new RegExp(`^${layer}\\b`),
        })
        await row.focus()
        await page.keyboard.press('ArrowRight')
        const submenu = page.getByRole('menu').nth(1)
        await expect(
          submenu.getByRole('menuitemcheckbox', {
            name: layer === 'Code' ? 'Show code' : 'Show structural model',
          }),
        ).toBeVisible()
        await settle(page)

        // two popups, each portaled outside every landmark: see `violationsOf`
        expect(await violationsOf(page, { popup: [menu, submenu] })).toEqual([])
      })
    }

    test('the landing page has no violations with the palette open', async ({
      page,
      repositoryId,
    }, testInfo) => {
      expect(repositoryId).toBeTruthy()
      await page.goto('/')
      await ready(page, testInfo.project.name)
      await page.keyboard.press('ControlOrMeta+k')
      await expect(
        page.getByRole('dialog', { name: 'Command palette' }),
      ).toBeVisible()
      await settle(page)

      expect(await violationsOf(page)).toEqual([])
    })
  })
}

test.describe('motion', () => {
  async function menuAnimationDuration(page: Page) {
    await page.goto('/')
    await appMounted(page)
    await page.keyboard.press('ControlOrMeta+k')
    const menu = page.getByRole('dialog', { name: 'Command palette' })
    await expect(menu).toBeVisible()
    return menu.evaluate((el) => getComputedStyle(el).animationDuration)
  }

  test.describe('when the user prefers reduced motion', () => {
    test.use({ reducedMotion: 'reduce' })

    test('popups do not animate', async ({ page }) => {
      const duration = await menuAnimationDuration(page)

      expect(Number.parseFloat(duration)).toBeLessThanOrEqual(0.01)
    })
  })

  test.describe('when the user has no motion preference', () => {
    test.use({ reducedMotion: 'no-preference' })

    test('popups animate', async ({ page }) => {
      const duration = await menuAnimationDuration(page)

      expect(Number.parseFloat(duration)).toBeGreaterThan(0.01)
    })
  })
})
