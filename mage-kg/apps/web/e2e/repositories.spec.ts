import { expect, type Locator, type Page, test } from '@playwright/test'
import { appMounted } from './app.ts'
import { settle, violationsOf } from './axe.ts'
import { AUTHORIZATION } from './engine.ts'
import { holdScan } from './hold.ts'
import {
  addFixture,
  LONG_NAME_VARIANT,
  seedName,
  waitUntilReady,
} from './seed.ts'
import { shellReady } from './shell.ts'

// The repository journeys on real fixture folders. MAGE reads a folder in place. Each browser
// project has its own copy of every fixture the journeys use, so a journey in one never touches
// another's repository: `plain-<project>`, `small-<project>`, `small-sub-<project>` and
// `small-held-<project>`. Every test brings the repository it needs (adding one the engine already
// has answers 409, which `addFixture` takes), so none depends on another's leftovers. The config sets
// no `retries`, and a retry would meet a repository the first attempt had already removed: do not
// turn them on for this file.
//
// Waits are Playwright's auto-waiting `expect` with a bound, never a sleep.
const SCAN_FINISHES = 30_000

/** The fixture folder of a project's copy: `small-<project>`, or `small-<variant>-<project>`. */
function copyName(project: string, variant?: string): string {
  return variant === undefined ? `small-${project}` : seedName(project, variant)
}

async function openAddDialog(page: Page) {
  await page.goto('/')
  await appMounted(page)
  await page.keyboard.press('ControlOrMeta+k')
  await page.getByRole('option', { name: 'Add repository' }).click()
  const dialog = page.getByRole('dialog', { name: 'Add repository' })
  await expect(dialog).toBeVisible()
  return dialog
}

async function openFolder(dialog: Locator, name: string) {
  await dialog.getByRole('option', { name: new RegExp(`^${name}\\b`) }).click()
}

function addButton(dialog: Locator) {
  return dialog.getByRole('button', { name: 'Add', exact: true })
}

function sidebarRow(page: Page, name: string) {
  return page
    .getByRole('navigation', { name: 'Main' })
    .getByRole('link', { name: new RegExp(`^${name}\\b`) })
}

/**
 * The sidebar row of a repository by its id, for a folder name that several repositories share.
 * A CSS locator on the link's href, because no accessible query tells same-named rows apart.
 */
function sidebarRowOf(page: Page, repositoryId: string) {
  return page
    .getByRole('navigation', { name: 'Main' })
    .locator(`a[href*="/repos/${repositoryId}"]`)
}

function repositoryIdOf(page: Page): string {
  const id = /\/repos\/(repo_[^/?#]+)/.exec(page.url())?.[1]
  expect(id, `the page is on a repository: ${page.url()}`).toBeDefined()
  return id ?? ''
}

/** The row's name when it is ready: just `<name>`. Every other state adds its word after a comma
 * (`<name>, Scanning, …`), so the bare name is the proof that the scan has finished. */
function ready(name: string) {
  return new RegExp(`^${name}$`)
}

test('adds a folder without git and scans it', async ({ page }, testInfo) => {
  const name = `plain-${testInfo.project.name}`
  const dialog = await openAddDialog(page)
  await openFolder(dialog, name)
  // The Add button is described by the line that names the folder it will add.
  await expect(addButton(dialog)).toHaveAccessibleDescription(
    new RegExp(`^Adds .*${name}$`),
  )

  await addButton(dialog).click()

  await expect(dialog).toBeHidden()
  await expect(sidebarRow(page, name)).toHaveAccessibleName(ready(name), {
    timeout: SCAN_FINISHES,
  })
  await expect(page.getByRole('heading', { level: 1, name })).toBeAttached()
})

test('adds a subfolder of a repository', async ({ page }, testInfo) => {
  const folder = copyName(testInfo.project.name, 'sub')
  const dialog = await openAddDialog(page)
  await openFolder(dialog, folder)
  await openFolder(dialog, 'src')
  await expect(addButton(dialog)).toHaveAccessibleDescription(
    new RegExp(`^Adds .*${folder}/src$`),
  )

  await addButton(dialog).click()

  await expect(dialog).toBeHidden()
  // Every project's subfolder is named `src`, so its row is found by the repository's id.
  const row = sidebarRowOf(page, repositoryIdOf(page))
  await expect(row).toHaveAccessibleName(ready('src'), {
    timeout: SCAN_FINISHES,
  })
})

test('rescans from the sidebar row’s menu', async ({
  page,
  request,
}, testInfo) => {
  const name = copyName(testInfo.project.name)
  const id = await addFixture(request, name)
  await waitUntilReady(request, id)
  await page.goto(`/repos/${id}`)
  await shellReady(page)
  const sidebar = page.getByRole('navigation', { name: 'Main' })

  await sidebar.getByRole('button', { name: `More for ${name}` }).click()
  const scan = page.waitForResponse(
    (response) =>
      response.request().method() === 'POST' &&
      new URL(response.url()).pathname === `/api/repositories/${id}/scan`,
  )
  await page.getByRole('menuitem', { name: 'Rescan' }).click()

  expect((await scan).status()).toBe(202)
  // The scan the menu started is a manual one, and it finishes.
  await expect
    .poll(
      async () => {
        const runs = await request.get(`/api/runs?repository_id=${id}`, {
          headers: AUTHORIZATION,
        })
        return ((await runs.json()) as { trigger: string; status: string }[])
          .filter((run) => run.trigger === 'manual')
          .map((run) => run.status)
      },
      { timeout: SCAN_FINISHES },
    )
    .toContain('succeeded')
  // No alert says it went wrong.
  await expect(page.getByRole('region', { name: 'Alerts' })).toHaveCount(0)
})

test('refuses a folder that is already added, inline', async ({
  page,
  request,
}, testInfo) => {
  const name = copyName(testInfo.project.name)
  await addFixture(request, name)
  const dialog = await openAddDialog(page)
  await openFolder(dialog, name)

  await addButton(dialog).click()

  const problem = dialog.getByRole('alert')
  await expect(problem).toContainText('Already added')
  await expect(problem).toContainText('is already added.')
  await expect(dialog).toBeVisible()
  await expect(addButton(dialog)).toBeDisabled()
})

test('the open Add repository dialog has no accessibility violations', async ({
  page,
}) => {
  const dialog = await openAddDialog(page)
  await expect(dialog.getByRole('option').first()).toBeVisible()
  await settle(page)

  expect(await violationsOf(page)).toEqual([])
})

test('removes a repository after confirmation', async ({
  page,
  request,
}, testInfo) => {
  const name = copyName(testInfo.project.name)
  const id = await addFixture(request, name)
  await waitUntilReady(request, id)
  await page.goto('/')
  await shellReady(page)
  const row = sidebarRow(page, name)
  await row.click()
  await expect(page).toHaveURL(new RegExp(`/repos/${id}`))

  await row.hover()
  // the workspace's header strip has a menu of the same name, so the sidebar's is found in its own
  // group (its landmark is the navigation, the strip's the page's)
  await page
    .getByRole('group', { name: 'Repositories' })
    .getByRole('button', { name: `More for ${name}` })
    .click()
  await page.getByRole('menuitem', { name: 'Remove repository' }).click()
  const confirm = page.getByRole('alertdialog', { name: `Remove ${name}?` })
  await expect(confirm).toBeVisible()
  await expect(confirm).toContainText('The folder on disk is not touched.')
  await confirm.getByRole('button', { name: 'Remove' }).click()

  await expect(confirm).toBeHidden()
  await expect(row).toHaveCount(0)
  await expect(page).toHaveURL('/')

  // The workspace of a repository that is gone says so.
  await page.goto(`/repos/${id}`)
  await expect(
    page.getByRole('heading', { level: 1, name: 'Repository not found' }),
  ).toBeVisible()
})

test('stops a held scan from the sidebar row’s menu', async ({
  page,
  request,
}, testInfo) => {
  // A folder whose scan is held at its List files step by the git shim on the engine's PATH
  // (`support/git` holds `ls-files`), so the scan is there to be stopped however fast the machine
  // is. It is added through the API, as the dialog journeys cover adding.
  const name = copyName(testInfo.project.name, 'held')
  const hold = holdScan(name)
  try {
    await page.goto('/')
    await appMounted(page)
    await shellReady(page)

    const id = await addFixture(request, name)

    // The row says the scan is under way (the event stream brings the new repository to the list,
    // which under three browsers' load takes longer than a default wait), and its menu offers to
    // stop it, not to rescan.
    const row = sidebarRowOf(page, id)
    await expect(row).toHaveAccessibleName(/, (Scanning|Queued)/, {
      timeout: SCAN_FINISHES,
    })
    const sidebar = page.getByRole('navigation', { name: 'Main' })
    await sidebar.getByRole('button', { name: `More for ${name}` }).click()
    await expect(page.getByRole('menuitem', { name: 'Rescan' })).toHaveCount(0)

    await page.getByRole('menuitem', { name: 'Stop scan' }).click()

    await expect(row).toHaveAccessibleName(/, Cancelled/, {
      timeout: SCAN_FINISHES,
    })
    await expect(page.getByRole('region', { name: 'Alerts' })).toHaveCount(0)
  } finally {
    hold.release()
  }
})

// A folder with a very long name, opened in the dialog, makes its path bar longer than the dialog.
// The dialog, its buttons and its filter must stay inside the window at a wide and a phone-width
// viewport. It adds nothing, so it needs no cleanup.
test('keeps the add dialog inside the window at a very long folder name', async ({
  page,
}, testInfo) => {
  const folder = seedName(testInfo.project.name, LONG_NAME_VARIANT)
  expect(folder.length).toBeGreaterThanOrEqual(60)

  for (const size of [
    { width: 1440, height: 900 },
    { width: 390, height: 844 },
  ]) {
    await page.setViewportSize(size)
    const dialog = await openAddDialog(page)
    await openFolder(dialog, folder)
    await expect(addButton(dialog)).toBeEnabled()

    const box = await dialog.boundingBox()
    expect(box).not.toBeNull()
    const edge = (box?.x ?? 0) + (box?.width ?? 0)
    expect(edge).toBeLessThanOrEqual(size.width)
    for (const control of [
      addButton(dialog),
      dialog.getByRole('button', { name: 'Cancel' }),
      dialog.getByRole('combobox', { name: 'Filter folders' }),
    ]) {
      const controlBox = await control.boundingBox()
      expect(
        (controlBox?.x ?? 0) + (controlBox?.width ?? 0),
      ).toBeLessThanOrEqual(edge)
    }
    // Nothing is clipped: the dialog's content is no wider than the dialog.
    expect(
      await dialog.evaluate((el) => el.scrollWidth - el.clientWidth),
    ).toBeLessThanOrEqual(0)
    // The path stays whole in its title, even though the bar shows its last folder cut.
    await expect(dialog.getByTitle(new RegExp(`/${folder}$`))).toBeAttached()
    await page.keyboard.press('Escape')
    await expect(dialog).toBeHidden()
  }
})
