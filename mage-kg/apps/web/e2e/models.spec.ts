import {
  type APIRequestContext,
  expect,
  type Locator,
  type Page,
} from '@playwright/test'
import { DIMMED } from '../src/features/code-map/nodes/surfaces.ts'
import { AUTHORIZATION } from './engine.ts'
import { test, waitForModel } from './seed.ts'

// Models as layers on the code map (Phase 5A), against the real engine: a derive of `py-ddd`, the
// eight components it draws, and the Show menu that turns a layer on and off. The component names
// and counts are the corpus oracle's (`py-ddd`'s row of the plan): eight components, no `modules`
// component (a namespace container with no code of its own), and `catalog` realized by three files.
//
// The journeys share one repository, `py-ddd-models-<project>`, and run in order (serial): the first
// one derives its model, and the ones after it browse that model. Each leaves the view as the next
// expects it (both layers on), so the Code-off journey is last and turns Code back on at its end.
// Dimming is asserted through the classes `nodes/surfaces.ts` gives, as the unit tests do, never
// through a computed colour.

test.describe.configure({ mode: 'serial' })
test.use({ viewport: { width: 1440, height: 900 } })

const INDEX_WAIT = 30_000

// The meta line's own piece, `derived moments ago` or `derived 3 minutes ago`. A bare `derived` also
// matches the `Models are being derived` that Derive models carries (visually hidden) while a derive
// runs, which is there before the model is.
const DERIVED_AGO = /derived (moments|\d+ \w+) ago/

/** A component or a module by its accessible name: the whole of a string, or what a pattern matches. */
function item(page: Page, name: string | RegExp): Locator {
  return page.getByRole('treeitem', { name, exact: typeof name === 'string' })
}

/** The header strip: the one `header` with the page's heading in it. */
function strip(page: Page): Locator {
  return page.locator('header', {
    has: page.getByRole('heading', { level: 1 }),
  })
}

/** The details card: the page's one `complementary` region, named for what it describes. */
function card(page: Page, name: string): Locator {
  return page.getByRole('complementary', { name })
}

async function openMap(page: Page, repositoryId: string) {
  await page.goto(`/repos/${repositoryId}`)
  await expect(page.getByRole('treeitem').first()).toBeVisible({
    timeout: INDEX_WAIT,
  })
}

/** The header's "…" button, found by its start: a filter that hides something adds to its name. */
function moreButton(page: Page): Locator {
  return strip(page).getByRole('button', { name: /^More for / })
}

/** Opens the "…" menu and returns it. */
async function openMenu(page: Page): Promise<Locator> {
  await moreButton(page).click()
  const menu = page.getByRole('menu').first()
  await expect(menu.getByRole('group', { name: 'Show' })).toBeVisible()
  return menu
}

/** The Show row of a layer (`Code`, `Structural model`), by its name's start. */
function layerRow(menu: Locator, layer: string): Locator {
  return menu.getByRole('menuitem', { name: new RegExp(`^${layer}\\b`) })
}

/** Turns a layer on or off from its submenu (hover the row, click the checkbox), then closes the menu. */
async function setLayer(
  page: Page,
  layer: 'Code' | 'Structural model',
  shown: boolean,
) {
  const menu = await openMenu(page)
  await layerRow(menu, layer).hover()
  const toggle = page.getByRole('menuitemcheckbox', {
    name: layer === 'Code' ? 'Show code' : 'Show structural model',
  })
  await expect(toggle).toBeVisible()
  if ((await toggle.getAttribute('aria-checked')) !== String(shown)) {
    await toggle.click()
  }
  await expect(toggle).toHaveAttribute('aria-checked', String(shown))
  await page.keyboard.press('Escape')
  await page.keyboard.press('Escape')
  await expect(page.getByRole('menu')).toHaveCount(0)
}

/** The repository's model against its current tree, as the API serves it (the 204 is `null`). */
async function modelOf(request: APIRequestContext, repositoryId: string) {
  const repository = await request.get(`/api/repositories/${repositoryId}`, {
    headers: AUTHORIZATION,
  })
  const treeId = (await repository.json()).tree.id
  const model = await request.get(
    `/api/repositories/${repositoryId}/model?tree=${treeId}`,
    { headers: AUTHORIZATION },
  )
  return model.status() === 200 ? await model.json() : null
}

/** The repository's derive runs, newest first, as the runs list gives them. */
async function derivesOf(request: APIRequestContext, repositoryId: string) {
  const runs = await request.get(
    `/api/runs?repository_id=${repositoryId}&limit=50`,
    { headers: AUTHORIZATION },
  )
  const all: { id: string; kind: string; status: string }[] = await runs.json()
  return all.filter((run) => run.kind === 'derive')
}

const COMPONENTS = [
  /^Component api, 3 modules/,
  /^Component catalog, 3 modules/,
  /^Component application, 1 module, (in an import cycle, )?in catalog$/,
  /^Component domain, 1 module$/,
  /^Component infrastructure, 1 module$/,
  /^Component ordering, 1 module/,
  /^Component application, 1 module, (in an import cycle, )?in ordering$/,
  /^Component seedwork, 1 module$/,
]

test('derive models draws the eight components of py-ddd', async ({
  page,
  dddModelsRepositoryId,
}) => {
  await openMap(page, dddModelsRepositoryId)
  // before a derive, the map holds code alone
  await expect(page.getByRole('treeitem', { name: /^Component / })).toHaveCount(
    0,
  )
  await expect(strip(page)).not.toContainText(DERIVED_AGO)
  // `Deriving…` may last a few frames: a watcher in the page records that the meta line said it
  await page.evaluate(() => {
    const seen = { deriving: false }
    ;(window as unknown as { __meta: typeof seen }).__meta = seen
    new MutationObserver(() => {
      // the page's strip: the header that holds the heading (nodes and the card have headers too)
      const header = document.querySelector('h1')?.closest('header')
      if (header?.textContent?.includes('Deriving…')) seen.deriving = true
    }).observe(document.body, {
      subtree: true,
      childList: true,
      characterData: true,
    })
  })

  await page.getByRole('button', { name: 'Derive models' }).click()

  // the run ends (`Deriving…` goes), and then the model's own piece of the line is there
  await expect(strip(page)).not.toContainText('Deriving…', {
    timeout: INDEX_WAIT,
  })
  await expect(strip(page)).toContainText(DERIVED_AGO, { timeout: INDEX_WAIT })
  await expect
    .poll(
      () =>
        page.evaluate(
          () => (window as unknown as { __meta: { deriving: boolean } }).__meta,
        ),
      { message: 'the meta line said Deriving…' },
    )
    .toEqual({ deriving: true })
  await expect(strip(page)).toContainText('Components')
  for (const name of COMPONENTS) {
    await expect(item(page, name)).toBeVisible()
  }
  await expect(page.getByRole('treeitem', { name: /^Component / })).toHaveCount(
    COMPONENTS.length,
  )
  // `modules` is no component, and py-ddd has no code the model leaves out
  await expect(
    page.getByRole('treeitem', { name: /^Component modules/ }),
  ).toHaveCount(0)
  await expect(
    page.getByRole('treeitem', { name: 'Not in the model' }),
  ).toHaveCount(0)
})

test('selecting catalog opens its card and lights its code', async ({
  page,
  dddModelsRepositoryId,
}) => {
  await openMap(page, dddModelsRepositoryId)

  await item(page, /^Component catalog,/)
    .getByText('catalog', { exact: true })
    .click()

  const details = card(page, 'catalog')
  await expect(details).toBeVisible()
  // the count is joined to its noun by a non-breaking space, which `\s` matches
  await expect(
    details.getByText(/^Realized by 3\sfiles\s·\ssrc\/modules\/catalog$/),
  ).toBeVisible()
  // what is not its code is faded: waiting for that first means the lens has landed
  await expect(item(page, 'main, module')).toHaveClass(faded(DIMMED.node))
  await expect(item(page, /^Component api,/)).toHaveClass(faded(DIMMED.outline))
  // its code is lit: its three modules and itself are not faded
  for (const name of [
    'list_products, module',
    'product, module',
    'repo, module',
  ]) {
    const module = item(page, name)
    await expect(module).toBeVisible()
    await expect(module).not.toHaveClass(faded(DIMMED.node))
  }
  await expect(item(page, /^Component catalog,/)).not.toHaveClass(
    faded(DIMMED.outline),
  )
})

/** A pattern for the first class of a `DIMMED` string: each one names `--graph-dimmed`. */
function faded(classes: string): RegExp {
  const first = classes.split(' ')[0]
  return new RegExp(
    `(^|\\s)${first.replace(/[.*+?^${}()|[\]\\/]/g, '\\$&')}(\\s|$)`,
  )
}

test('a module’s card names its component', async ({
  page,
  dddModelsRepositoryId,
}) => {
  await openMap(page, dddModelsRepositoryId)

  await item(page, 'product, module').click()

  const details = card(page, 'product')
  await details.getByRole('link', { name: 'Part of domain' }).click()
  await expect(card(page, 'domain')).toBeVisible()
  await expect(card(page, 'domain').getByText('Component')).toBeVisible()
})

test('the Show menu opens its submenus by hover', async ({
  page,
  dddModelsRepositoryId,
}) => {
  await openMap(page, dddModelsRepositoryId)
  const menu = await openMenu(page)
  const code = layerRow(menu, 'Code')

  await code.hover()
  const showCode = page.getByRole('menuitemcheckbox', { name: 'Show code' })
  await expect(showCode).toBeVisible()

  // The pointer travels from the row to the submenu's items, in whole px: the submenu stays open
  // while it crosses into it and goes down it to an item, and a real click lands. (Base UI keeps a
  // submenu open along the pointer's way to it, inside the triangle from where it left the row;
  // leaving that triangle for the row below, as a pointer sent down the menu and then sideways does,
  // hands the menu to that row's own submenu, as in any menu.)
  const from = await centreOf(code)
  const into = await centreOf(showCode)
  const modules = page.getByRole('menuitemradio', { name: 'Modules' })
  const packages = page.getByRole('menuitemradio', { name: 'Packages' })
  const target = await centreOf(packages)
  await moveTo(page, from, into)
  await expect(showCode).toBeVisible()
  await moveTo(page, into, target)
  await expect(packages).toBeVisible()
  // a real click on an item: the Packages level, then the Modules level back, as the others expect
  await page.mouse.click(target.x, target.y)
  await expect(packages).toHaveAttribute('aria-checked', 'true')
  // a level click leaves the menu and its submenu open, in every browser: the next choice is one
  // click away, and a map that re-draws under the menu does not close it
  await expectMenuOpen(page)
  const back = await centreOf(modules)
  await moveTo(page, target, back)
  await page.mouse.click(back.x, back.y)
  await expect(modules).toHaveAttribute('aria-checked', 'true')
  await expectMenuOpen(page)

  // then hover `Structural model`, and its submenu opens
  await layerRow(menu, 'Structural model').hover()
  await expect(
    page.getByRole('menuitemcheckbox', { name: 'Show structural model' }),
  ).toBeVisible()
  await page.keyboard.press('Escape')
  await page.keyboard.press('Escape')
  await expect(page.getByRole('menu')).toHaveCount(0)
})

/** The "…" menu and the open submenu are both still there, with the layer's items in the submenu. */
async function expectMenuOpen(page: Page) {
  await expect(page.getByRole('menu')).toHaveCount(2)
  await expect(
    page.getByRole('menuitemcheckbox', { name: 'Show code' }),
  ).toBeVisible()
}

/** The centre of a box, in whole px. */
async function centreOf(locator: Locator) {
  const box = await locator.boundingBox()
  if (box === null) throw new Error('not drawn')
  return {
    x: Math.round(box.x + box.width / 2),
    y: Math.round(box.y + box.height / 2),
  }
}

/** A real pointer move in whole px, in steps of a few px, as a hand moves. */
async function moveTo(
  page: Page,
  from: { x: number; y: number },
  to: { x: number; y: number },
) {
  const steps = Math.max(
    1,
    Math.round(Math.hypot(to.x - from.x, to.y - from.y) / 8),
  )
  for (let step = 1; step <= steps; step += 1) {
    await page.mouse.move(
      Math.round(from.x + ((to.x - from.x) * step) / steps),
      Math.round(from.y + ((to.y - from.y) * step) / steps),
    )
  }
}

test('deriving again changes nothing', async ({
  page,
  request,
  dddModelsRepositoryId,
}) => {
  const before = await modelOf(request, dddModelsRepositoryId)
  const runsBefore = await derivesOf(request, dddModelsRepositoryId)
  await openMap(page, dddModelsRepositoryId)

  await page.getByRole('button', { name: 'Derive models' }).click()

  // the second run ends (a derive run is two in all), and the revision is the first one's
  await expect
    .poll(
      async () =>
        (await derivesOf(request, dddModelsRepositoryId)).map(
          (run) => run.status,
        ),
      { message: 'the second derive run ends', timeout: INDEX_WAIT },
    )
    .toEqual([...runsBefore.map(() => 'succeeded'), 'succeeded'])
  await waitForModel(request, dddModelsRepositoryId)
  const after = await modelOf(request, dddModelsRepositoryId)
  expect(after.revision_id).toBe(before.revision_id)
  // the record on the model is still the first run's: the second published nothing
  expect(after.run.run_id).toBe(before.run.run_id)
  await expect(strip(page)).not.toContainText('Deriving…', {
    timeout: INDEX_WAIT,
  })
  await expect(strip(page)).toContainText(DERIVED_AGO, { timeout: INDEX_WAIT })
  await expect(page.getByRole('treeitem', { name: /^Component / })).toHaveCount(
    COMPONENTS.length,
  )
})

test('a folder of a rule says it realizes the component', async ({
  page,
  dddModelsRepositoryId,
}) => {
  await openMap(page, dddModelsRepositoryId)
  // Code alone: the map is the code's own, and `modules` is a namespace package among them
  await setLayer(page, 'Structural model', false)
  try {
    const modules = item(page, /^modules, namespace package/)
    await expect(modules).toBeVisible()
    await modules.focus()
    await page.keyboard.press('ArrowRight')
    await expect(modules).toHaveAttribute('aria-expanded', 'true')

    await item(page, /^catalog, namespace package/).click()

    const details = card(page, 'catalog')
    await expect(
      details.getByRole('link', { name: 'Realizes catalog' }),
    ).toBeVisible()
  } finally {
    await setLayer(page, 'Structural model', true)
  }
})

test('the Show menu turns Code off and the components become single nodes', async ({
  page,
  request,
  dddModelsRepositoryId,
}) => {
  await openMap(page, dddModelsRepositoryId)
  await expect(item(page, 'product, module')).toBeVisible()

  await setLayer(page, 'Code', false)

  // the modules are gone, and no component is an outline: each is one node
  await expect(item(page, 'product, module')).toHaveCount(0)
  await expect(
    page.getByRole('treeitem', { name: /^Component / }).first(),
  ).toBeVisible()
  for (const component of await page
    .getByRole('treeitem', { name: /^Component / })
    .all()) {
    await expect(component).not.toHaveAttribute('aria-expanded', 'true')
  }
  // the choice is saved in the engine's view, and survives a reload
  await expect
    .poll(
      async () => {
        const saved = await request.get(
          `/api/repositories/${dddModelsRepositoryId}/code-map-view`,
          { headers: AUTHORIZATION },
        )
        return saved.status() === 200 ? (await saved.json()).layers : null
      },
      { message: 'the view holds Code off' },
    )
    .toMatchObject({ code: false })
  await page.reload()
  await expect(
    page.getByRole('treeitem', { name: /^Component / }).first(),
  ).toBeVisible({ timeout: INDEX_WAIT })
  await expect(item(page, 'product, module')).toHaveCount(0)
  // and the "…" button says Code is off, so the absence above is the layer's, not a slow map
  await expect(moreButton(page)).toHaveAccessibleName(/Code is off/)

  // leave the view as the others expect it
  await setLayer(page, 'Code', true)
  await expect(item(page, 'product, module')).toBeVisible()
})
