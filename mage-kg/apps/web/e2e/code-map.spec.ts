import {
  type APIRequestContext,
  expect,
  type Locator,
  type Page,
} from '@playwright/test'
import { AUTHORIZATION } from './engine.ts'
import {
  addModule,
  type Placed,
  positionsOf,
  type Viewport,
  viewportOf,
  writePythonRepo,
} from './folders.ts'
import { addFolder, pyEditName, test, waitUntilReady } from './seed.ts'
import {
  expectInnerNodesStill,
  expectOrderKept,
  expectStableAfterGrowth,
} from './stability.ts'
import { resetView } from './view.ts'

// The code map on the Python corpus (`py-ddd`, `py-cycle`, `py-src`), against the real engine, its
// watcher and its indexer. A repository's first scan and index are the engine's own work, so every
// wait for the map is an auto-waiting `expect` with an explicit timeout (an index may take up to 30 s,
// the first one with a cold worker) and none is a sleep.
//
// The canvas is one tab stop of a WAI-ARIA tree, so every node is a `treeitem` named by what it is
// (`api, package, 3 modules`). Its edges are decoration with no accessible form (the details card lists
// the imports), so they are found by the test id React Flow gives them.

const INDEX_WAIT = 30_000

test.use({ viewport: { width: 1440, height: 900 } })

/** A node by its accessible name: the whole of a string, or what a pattern matches. */
function item(page: Page, name: string | RegExp): Locator {
  return page.getByRole('treeitem', { name, exact: true })
}

async function openMap(page: Page, repositoryId: string) {
  await page.goto(`/repos/${repositoryId}`)
  await expect(page.getByRole('treeitem').first()).toBeVisible({
    timeout: INDEX_WAIT,
  })
}

/**
 * Opens a closed package with the keyboard: Right on its node. A package that holds a whole cycle
 * stops saying so once it is open (its members are drawn, so the cycle is no longer folded inside
 * it), so the open node may be named differently: `openName`.
 */
async function open(page: Page, name: string, openName = name) {
  await item(page, name).focus()
  await page.keyboard.press('ArrowRight')
  await expect(item(page, openName)).toHaveAttribute('aria-expanded', 'true')
}

/** The header strip: the one `header` with the page's heading in it (the shell's own is no banner). */
function strip(page: Page): Locator {
  return page.locator('header', {
    has: page.getByRole('heading', { level: 1 }),
  })
}

/**
 * The header's "…" button. The sidebar's rows have buttons of the same start, so it is found in the
 * strip, and by its start, since a filter that hides something adds `, filters on` to its name.
 */
function moreButton(page: Page): Locator {
  return strip(page).getByRole('button', { name: /^More for / })
}

/** The edge from one node to another: React Flow's own test id, since an edge has no role or name. */
function edge(page: Page, source: string, target: string): Locator {
  return page.getByTestId(`rf__edge-${JSON.stringify([source, target])}`)
}

/** React Flow's view before anything has moved it: no pan, no zoom. */
const UNFITTED: Viewport = { x: 0, y: 0, zoom: 1 }

/**
 * The boxes of every node (in flow px) and the view, once the first fit has landed and neither has
 * changed since: two reads in a row agree. The nodes are drawn, and visible, in the frames before
 * the page renders the fit (the view is then React Flow's own start, which a fit never ends on),
 * and under load those frames last long enough for two reads to agree on them. So a view that is
 * still the start is not settled. What it returns is the reading that agreed, so the boxes and the
 * view are of one moment.
 */
async function settledMap(page: Page): Promise<{
  boxes: Placed[]
  view: Viewport
}> {
  let last = ''
  let reading = { boxes: [] as Placed[], view: { x: 0, y: 0, zoom: 1 } }
  await expect
    .poll(
      async () => {
        reading = {
          boxes: await positionsOf(page),
          view: await viewportOf(page),
        }
        const fitted = JSON.stringify(reading.view) !== JSON.stringify(UNFITTED)
        const now = JSON.stringify(reading)
        const same = now === last
        last = now
        return fitted && same
      },
      {
        message: 'the first fit lands and the nodes and the view stop moving',
        timeout: 10_000,
      },
    )
    .toBe(true)
  return reading
}

/** The boxes of every node once they have stopped moving, in flow px: where the layout put them. */
async function settledBoxes(page: Page): Promise<Placed[]> {
  return (await settledMap(page)).boxes
}

/** A box in flow px, as the view shows it: in px from the canvas's corner. */
const onScreen = (box: Placed, view: Viewport): Placed => ({
  ...box,
  x: box.x * view.zoom + view.x,
  y: box.y * view.zoom + view.y,
  width: box.width * view.zoom,
  height: box.height * view.zoom,
})

test.describe('the code map of a Python repository', () => {
  test('the map shows the packages and modules of a Python repository', async ({
    page,
    dddRepositoryId,
  }) => {
    await openMap(page, dddRepositoryId)

    await expect(item(page, 'src, source root, 8 modules')).toHaveAttribute(
      'aria-expanded',
      'true',
    )
    await expect(item(page, 'api, package, 3 modules')).toBeVisible()
    await expect(item(page, 'seedwork, package, 1 module')).toBeVisible()
    await expect(
      item(
        page,
        'modules, namespace package, 4 modules, contains an import cycle',
      ),
    ).toBeVisible()

    await open(page, 'api, package, 3 modules')
    for (const module of [
      'main, module',
      'routes, module',
      '__main__, module',
    ]) {
      await expect(item(page, module)).toBeVisible()
    }
  })

  test('the map draws an import edge between two modules', async ({
    page,
    dddRepositoryId,
  }) => {
    await openMap(page, dddRepositoryId)
    await open(page, 'api, package, 3 modules')

    // api/main.py imports `.routes` (a multi-line import), and nothing imports the other way
    await expect(
      edge(page, 'py:mod:api.main', 'py:mod:api.routes'),
    ).toBeVisible()
    await expect(
      edge(page, 'py:mod:api.routes', 'py:mod:api.main'),
    ).toHaveCount(0)
  })

  test('the map shows an external package node for a standard-library import', async ({
    page,
    dddRepositoryId,
  }) => {
    await openMap(page, dddRepositoryId)

    await expect(item(page, 'dataclasses, standard library')).toBeVisible()
    await expect(item(page, 'fastapi, third-party package')).toBeVisible()
    await expect(
      edge(page, 'py:pkg:modules', 'py:ext:dataclasses'),
    ).toBeVisible()
  })

  test('the map marks a cycle', async ({ page, cycleRepositoryId }) => {
    await openMap(page, cycleRepositoryId)

    // pkg.a and pkg.b import each other at run time; pkg.b imports pkg.c only under TYPE_CHECKING,
    // so the type-only edge closes no second cycle and c is not on one
    await expect(item(page, 'a, module, in an import cycle')).toBeVisible()
    await expect(item(page, 'b, module, in an import cycle')).toBeVisible()
    await expect(item(page, 'c, module')).toBeVisible()
    await expect(item(page, 'pkg, package, 3 modules')).toBeVisible()
  })

  test('no node name of 24 characters or fewer is cut off', async ({
    page,
    dddRepositoryId,
  }) => {
    await openMap(page, dddRepositoryId)
    await open(
      page,
      'modules, namespace package, 4 modules, contains an import cycle',
      'modules, namespace package, 4 modules',
    )
    await open(page, 'api, package, 3 modules')
    await expect(
      item(page, /^catalog, namespace package, 3 modules/),
    ).toBeVisible()

    // the name is the one span of a row that truncates: whole when it fits, wider than its box
    // when the row was laid out too narrow for it
    const names = await page
      .locator('[role="treeitem"] span.truncate')
      .evaluateAll((spans) =>
        spans.map((span) => ({
          name: span.textContent ?? '',
          clipped: span.scrollWidth > span.clientWidth,
        })),
      )

    expect(names.length, 'names measured').toBeGreaterThan(10)
    expect(
      names.filter(({ name, clipped }) => name.length <= 24 && clipped),
    ).toEqual([])
  })

  test.describe('without motion', () => {
    test.use({ reducedMotion: 'reduce' })

    test('expanding a package keeps the stability property of open question 7', async ({
      page,
      dddRepositoryId,
    }) => {
      await openMap(page, dddRepositoryId)
      // `modules` has a sibling above it (api), siblings below it (seedwork, and the outside
      // packages below its folder), and a closed folder around it that grows: the nested case
      const before = await settledBoxes(page)

      await open(
        page,
        'modules, namespace package, 4 modules, contains an import cycle',
        'modules, namespace package, 4 modules',
      )
      await expect(
        item(page, /^catalog, namespace package, 3 modules/),
      ).toBeVisible()
      const after = await settledBoxes(page)

      expectStableAfterGrowth(before, after)
      expectOrderKept(before, after)
      // the property is observed, not vacuous: something stood still and something made room
      const moved = before.filter((was) => {
        const now = after.find(({ id }) => id === was.id)
        return (
          now !== undefined &&
          (Math.abs(now.y - was.y) > 0.5 || Math.abs(now.x - was.x) > 0.5)
        )
      })
      expect(moved.length, 'nodes that made room').toBeGreaterThan(0)
      const persisted = before.filter((was) =>
        after.some(({ id }) => id === was.id),
      )
      expect(
        persisted.length - moved.length,
        'nodes that stood still',
      ).toBeGreaterThan(0)
    })
  })

  test('the details card shows a module’s details, its imports and an excerpt, clear of the node', async ({
    page,
    dddRepositoryId,
  }) => {
    await openMap(page, dddRepositoryId)
    await open(page, 'api, package, 3 modules')
    // The first view opens at up to 150%, so the opened package can reach past the pane's edge. The
    // keyboard brings a node into view, as a user's would (Right goes into the package, Down to the
    // next module: `__main__`, then `main`).
    await page.keyboard.press('ArrowRight')
    await page.keyboard.press('ArrowDown')
    await expect(item(page, 'main, module')).toBeFocused()

    await item(page, 'main, module').click()

    const card = page.getByRole('complementary')
    await expect(
      card.getByRole('heading', { level: 2, name: 'main' }),
    ).toBeVisible({ timeout: INDEX_WAIT })
    await expect(card.getByText('src/api/main.py')).toBeVisible()
    // the card is 384px wide, 16px in from the canvas's right edge
    const box = await card.boundingBox()
    expect(box?.width).toBe(384)
    // the view pans, just enough, so that the node the card describes is not under it
    await expect
      .poll(async () => {
        const node = await item(page, 'main, module').boundingBox()
        const now = await card.boundingBox()
        return (node?.x ?? 0) + (node?.width ?? 0) <= (now?.x ?? 0)
      })
      .toBe(true)
    // the imports, one row each, with the lines they are on
    await expect(
      card.getByRole('link', { name: 'api.routes, line 5' }),
    ).toBeVisible()
    await expect(
      card.getByRole('link', { name: 'fastapi, line 1' }),
    ).toBeVisible()
    await expect(
      card.getByRole('link', {
        name: 'modules.catalog.application.list_products, line 3',
      }),
    ).toBeVisible()
    // the excerpt: the file as the map's version has it
    await card.getByRole('button', { name: 'Source' }).click()
    await expect(
      card.getByRole('region', { name: 'Source of src/api/main.py' }),
    ).toContainText('app = FastAPI()', { timeout: INDEX_WAIT })
  })

  test('the card closes from its close button, Escape and the empty map, and the minimap is back', async ({
    page,
    dddRepositoryId,
  }) => {
    await openMap(page, dddRepositoryId)
    const card = page.getByRole('complementary')
    const minimap = page.getByRole('img', { name: 'Code map overview' })
    await expect(minimap).toBeVisible()
    const stop = page.locator('[role="treeitem"][tabindex="0"]')

    // Enter on a node opens the card, and the minimap makes way for it
    await stop.focus()
    await page.keyboard.press('Enter')
    await expect(card).toBeVisible({ timeout: INDEX_WAIT })
    await expect(minimap).toBeHidden()

    // the close button, with focus going back to the node
    await card.getByRole('button', { name: 'Close details' }).click()
    await expect(card).toBeHidden()
    await expect(minimap).toBeVisible()
    await expect(page.locator('[role="treeitem"]:focus')).toHaveCount(1)

    // Escape from inside the card
    await page.locator('[role="treeitem"]:focus').press('Enter')
    await expect(card).toBeVisible()
    await card.getByRole('button', { name: 'Close details' }).focus()
    await page.keyboard.press('Escape')
    await expect(card).toBeHidden()
    await expect(page.locator('[role="treeitem"]:focus')).toHaveCount(1)

    // a click on the empty map
    await page.locator('[role="treeitem"]:focus').press('Enter')
    await expect(card).toBeVisible()
    // a point that is empty: the page itself says the pane is the topmost thing there, so the click
    // is on no node, edge, panel or the card
    const empty = await page.evaluate(() => {
      const pane = document.querySelector('.react-flow__pane')
      if (!(pane instanceof HTMLElement)) return null
      const box = pane.getBoundingClientRect()
      for (let y = box.top + 24; y < box.bottom - 24; y += 24) {
        for (let x = box.left + 24; x < box.right - 24; x += 24) {
          if (document.elementFromPoint(x, y) === pane) return { x, y }
        }
      }
      return null
    })
    expect(empty, 'a point of the pane with nothing on it').not.toBeNull()
    await page.mouse.click(empty?.x ?? 0, empty?.y ?? 0)
    await expect(card).toBeHidden()
  })

  test('Tab runs from the map to the card, then the pill', async ({
    page,
    dddRepositoryId,
  }) => {
    await openMap(page, dddRepositoryId)
    const stop = page.locator('[role="treeitem"][tabindex="0"]')
    await stop.focus()
    await page.keyboard.press('Enter')
    const card = page.getByRole('complementary')
    await expect(card).toBeVisible({ timeout: INDEX_WAIT })
    // opening the card takes no focus
    await expect(page.locator('[role="treeitem"]:focus')).toHaveCount(1)

    await page.keyboard.press('Tab')
    await expect(
      card.getByRole('button', { name: 'Close details' }),
    ).toBeFocused()
    // on through the card's own controls, and out of it to the pill
    const pill = page.getByRole('toolbar', { name: 'Canvas controls' })
    for (let presses = 0; presses < 30; presses++) {
      await page.keyboard.press('Tab')
      if (await pill.locator(':focus').count()) break
    }
    await expect(pill.locator(':focus')).toHaveCount(1)
  })

  test('test code is hidden until its filter is on', async ({
    page,
    pythonRepositoryId,
  }) => {
    await openMap(page, pythonRepositoryId)
    // the folder of tests is hidden, and the header's "…" menu says so: a mark on its button, and
    // how many modules the filter covers
    const tests = item(page, 'tests, folder, 3 modules, test code')
    await expect(tests).toHaveCount(0)
    await expect(moreButton(page)).toHaveAccessibleName(/, filters on$/)
    await moreButton(page).click()
    // the filters are under Code ›: → on its row opens the submenu (a hover would too, but a click
    // that jumps from the row into the submenu is a pointer that left it)
    await page.getByRole('menuitem', { name: /^Code\b/ }).focus()
    await page.keyboard.press('ArrowRight')
    const filter = page.getByRole('menuitemcheckbox', { name: /^Test code/ })
    await expect(filter).toContainText('3')

    await filter.click()

    await expect(tests).toBeVisible()
    // nothing is hidden by a filter any more, so the mark goes. One Escape closes the submenu only,
    // the next the menu: the button is out of reach of its name while the menu is open
    await page.keyboard.press('Escape')
    await page.keyboard.press('Escape')
    await expect(page.getByRole('menu')).toHaveCount(0)
    await expect(moreButton(page)).not.toHaveAccessibleName(/, filters on$/)
  })

  test('Tab from the header enters the map on its one tab stop, then the pill, and Shift+Tab goes back', async ({
    page,
    dddRepositoryId,
  }) => {
    await openMap(page, dddRepositoryId)

    // the last control of the header strip comes right before the map in the tab order. The strip is
    // the one `header` with the page's heading in it: the shell's `header` is inside `main`, so it is
    // no banner landmark.
    await strip(page).getByRole('button').last().focus()
    await page.keyboard.press('Tab')

    const stop = page.locator('[role="treeitem"][tabindex="0"]')
    await expect(stop).toHaveCount(1)
    await expect(stop).toBeFocused()
    // then the canvas pill, which is one tab stop: its buttons are reached by the arrow keys
    await page.keyboard.press('Tab')
    const pill = page.getByRole('toolbar', { name: 'Canvas controls' })
    await expect(pill.getByRole('button', { name: 'Select' })).toBeFocused()
    await page.keyboard.press('ArrowRight')
    await expect(pill.getByRole('button', { name: 'Pan' })).toBeFocused()
    await page.keyboard.press('ArrowRight')
    await expect(pill.getByRole('button', { name: 'Zoom out' })).toBeFocused()
    await page.keyboard.press('Shift+Tab')
    await expect(stop).toBeFocused()
  })

  test('the keyboard moves between nodes and opens a package', async ({
    page,
    dddRepositoryId,
  }) => {
    await openMap(page, dddRepositoryId)

    // one tab stop in the map, a node; the arrows move between nodes from wherever it is
    const stop = page.locator('[role="treeitem"][tabindex="0"]')
    await expect(stop).toHaveCount(1)
    await stop.focus()
    await expect(stop).toBeFocused()
    await page.keyboard.press('Home')
    await expect(item(page, 'src, source root, 8 modules')).toBeFocused()
    await page.keyboard.press('ArrowDown')
    await expect(item(page, 'api, package, 3 modules')).toBeFocused()

    await page.keyboard.press('ArrowRight')
    await expect(item(page, 'api, package, 3 modules')).toHaveAttribute(
      'aria-expanded',
      'true',
    )
    await expect(item(page, 'main, module')).toBeVisible()

    await page.keyboard.press('ArrowLeft')
    await expect(item(page, 'api, package, 3 modules')).toHaveAttribute(
      'aria-expanded',
      'false',
    )
  })

  test('a folder with no Python says so', async ({
    page,
    noPythonRepositoryId,
  }) => {
    await page.goto(`/repos/${noPythonRepositoryId}`)

    await expect(page.getByText('No Python found')).toBeVisible({
      timeout: INDEX_WAIT,
    })
    await expect(page.getByRole('treeitem')).toHaveCount(0)
  })
})

/** The zoom the view is at: the scale of React Flow's viewport. */
async function zoomOf(page: Page): Promise<number> {
  return (await viewportOf(page)).zoom
}

/** The zoom once a move to it has finished: two reads in a row agree. */
async function settledZoom(page: Page): Promise<number> {
  let last = Number.NaN
  let now = Number.NaN
  await expect
    .poll(async () => {
      now = await zoomOf(page)
      const same = now === last
      last = now
      return same
    })
    .toBe(true)
  return now
}

/** The code map's own canvas box and its nodes, split into the repository's and what it imports. */
async function firstViewOf(page: Page) {
  const { boxes, view } = await settledMap(page)
  const nodes = boxes.map((box) => onScreen(box, view))
  const canvas = await page
    .locator('.react-flow')
    .first()
    .evaluate((element) => {
      const box = element.getBoundingClientRect()
      return { width: box.width, height: box.height }
    })
  return {
    zoom: view.zoom,
    canvas,
    own: nodes.filter((node) => !node.id.startsWith('py:ext:')),
    outside: nodes.filter((node) => node.id.startsWith('py:ext:')),
  }
}

/** The left and the right of a set of boxes. */
const spanOf = (boxes: readonly Placed[]) => ({
  left: Math.min(...boxes.map((box) => box.x)),
  right: Math.max(...boxes.map((box) => box.x + box.width)),
})

// Python that imports the names it is given, one `import` a name.
const importing = (names: readonly string[]) =>
  `${names.map((name) => `import ${name}`).join('\n')}\n`

// The generated repositories the journeys only read are written and added once per worker: a journey
// that asks for one again gets the same repository, and the engine indexes and watches it once.
const generated = new Map<string, string>()

async function addGenerated(
  request: APIRequestContext,
  name: string,
  files: Record<string, string>,
): Promise<string> {
  const known = generated.get(name)
  // every visit saves the map's view: each journey starts from the first view
  if (known !== undefined) {
    await resetView(request, known)
    return known
  }
  const id = await addFolder(request, writePythonRepo(name, files))
  await waitUntilReady(request, id)
  await resetView(request, id)
  generated.set(name, id)
  return id
}

/**
 * Thirty packages side by side (about 4,000 px of nodes at full size, in a pane of a few hundred),
 * each with one module that imports `json`, as a repository added under `name`.
 */
async function addWideRepository(
  request: APIRequestContext,
  name: string,
): Promise<string> {
  const files: Record<string, string> = {}
  for (let index = 0; index < 30; index += 1) {
    const package_ = `package${String(index).padStart(2, '0')}`
    files[`${package_}/__init__.py`] = ''
    files[`${package_}/part.py`] = importing(['json'])
  }
  return addGenerated(request, name, files)
}

/**
 * Six modules, which between them import sixty-four outside packages: a row at the foot much
 * wider than the folder and packages above it, as a repository added under `name`.
 */
async function addOutsideRepository(
  request: APIRequestContext,
  name: string,
): Promise<string> {
  const stdlib = [
    'abc',
    'argparse',
    'array',
    'ast',
    'asyncio',
    'base64',
    'bisect',
    'calendar',
    'cmath',
    'codecs',
    'collections',
    'colorsys',
    'contextlib',
    'copy',
    'csv',
    'dataclasses',
    'datetime',
    'decimal',
    'difflib',
    'enum',
    'errno',
    'fnmatch',
    'fractions',
    'functools',
    'glob',
    'hashlib',
    'heapq',
    'hmac',
    'html',
    'http',
    'inspect',
    'io',
    'itertools',
    'json',
    'locale',
    'logging',
    'math',
    'operator',
    'os',
    'pathlib',
    'pickle',
    'platform',
    'queue',
    'random',
    're',
    'secrets',
    'shlex',
    'shutil',
    'signal',
    'socket',
    'sqlite3',
    'string',
    'struct',
    'subprocess',
    'sys',
    'tempfile',
    'textwrap',
    'threading',
    'time',
    'typing',
    'unittest',
    'uuid',
    'weakref',
    'zlib',
  ]
  const names = stdlib
    .slice(0, 40)
    .concat(Array.from({ length: 24 }, (_, index) => `thirdparty${index}`))
  const files: Record<string, string> = { 'app/__init__.py': '' }
  for (let module = 0; module < 6; module += 1) {
    files[`app/module${module}.py`] = importing(
      names.filter((_, index) => index % 6 === module),
    )
  }
  return addGenerated(request, name, files)
}

test.describe('the first view', () => {
  test.use({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' })

  test('shows the names of a repository shaped like the corpus’s src layout', async ({
    page,
    pythonRepositoryId,
  }) => {
    await openMap(page, pythonRepositoryId)

    const view = await firstViewOf(page)

    // a name is drawn from half size up: the first view is never smaller than that
    expect(view.zoom).toBeGreaterThanOrEqual(0.5 - 1e-6)
    await expect(page.locator('[role="treeitem"] .invisible')).toHaveCount(0)
    await expect(item(page, 'orders, module')).toBeVisible()
  })

  test('is fitted to what the repository wrote, not to the packages it imports', async ({
    page,
    request,
  }, testInfo) => {
    const id = await addOutsideRepository(
      request,
      `gen-outside-${testInfo.project.name}`,
    )
    await openMap(page, id)

    const view = await firstViewOf(page)

    expect(view.outside.length, 'outside packages drawn').toBe(64)
    // they are drawn at the foot, reached by panning: they run well past the pane's edge
    const outside = spanOf(view.outside)
    expect(outside.right - outside.left).toBeGreaterThan(view.canvas.width)
    // and the repository's own nodes are what the view was fitted to, at a zoom that shows names
    expect(view.zoom).toBeGreaterThanOrEqual(0.5 - 1e-6)
    const own = spanOf(view.own)
    expect(own.left).toBeGreaterThanOrEqual(0)
    expect(own.right).toBeLessThanOrEqual(view.canvas.width)
    await expect(item(page, 'module0, module')).toBeVisible()
    await expect(
      page.locator('[role="treeitem"][aria-label^="module0"] .invisible'),
    ).toHaveCount(0)
  })

  test('opens at the zoom of names when the repository’s own nodes do not fit there, centred on them', async ({
    page,
    request,
  }, testInfo) => {
    const id = await addWideRepository(
      request,
      `gen-wide-${testInfo.project.name}`,
    )
    await openMap(page, id)

    const view = await firstViewOf(page)

    const own = spanOf(view.own)
    // more than the pane at the zoom of names: the whole of it could not have been fitted there
    expect(own.right - own.left).toBeGreaterThan(view.canvas.width)
    expect(view.zoom).toBeCloseTo(0.5, 2)
    // centred on the repository's own nodes
    const centre = (own.left + own.right) / 2
    expect(Math.abs(centre - view.canvas.width / 2)).toBeLessThan(8)
  })

  // A link that names a node asks to bring it into view before the map is drawn. The first fit
  // settles after the nodes are measured, and it must not land after the pan and undo it.
  test('a link to a node far from the first view brings the node into the pane', async ({
    page,
    request,
  }, testInfo) => {
    const id = await addWideRepository(
      request,
      `gen-wide-${testInfo.project.name}`,
    )

    await page.goto(`/repos/${id}?node=py:mod:package29.part`)

    await expectInThePane(page, 'py:mod:package29.part')
    // the pan does not zoom: the view is still at the zoom of names
    expect(await zoomOf(page)).toBeCloseTo(0.5, 2)
  })

  test('a link to an outside package that the first view does not show brings it into the pane', async ({
    page,
    request,
  }, testInfo) => {
    const id = await addOutsideRepository(
      request,
      `gen-outside-${testInfo.project.name}`,
    )
    // the outside package that lies furthest from the pane's centre in the first view
    await openMap(page, id)
    const first = await firstViewOf(page)
    const centre = first.canvas.width / 2
    const far = first.outside.reduce((furthest, node) =>
      Math.abs(node.x + node.width / 2 - centre) >
      Math.abs(furthest.x + furthest.width / 2 - centre)
        ? node
        : furthest,
    )
    expect(isInThePane(far, first.canvas), 'it starts out of the pane').toBe(
      false,
    )

    await page.goto(`/repos/${id}?node=${far.id}`)

    await expectInThePane(page, far.id)
  })
})

/** Whether a node's whole box lies inside the pane (its boxes are measured from the pane's corner). */
const isInThePane = (node: Placed, canvas: { width: number; height: number }) =>
  node.x >= 0 &&
  node.y >= 0 &&
  node.x + node.width <= canvas.width &&
  node.y + node.height <= canvas.height

/** Waits for a node's whole box to lie inside the code map's pane. */
async function expectInThePane(page: Page, nodeId: string) {
  await expect(page.getByRole('treeitem').first()).toBeVisible({
    timeout: INDEX_WAIT,
  })
  await expect
    .poll(
      async () => {
        const { canvas, own, outside } = await firstViewOf(page)
        const node = [...own, ...outside].find(({ id }) => id === nodeId)
        if (node === undefined) return 'not drawn'
        return isInThePane(node, canvas)
          ? 'inside'
          : `at ${Math.round(node.x)},${Math.round(node.y)} (${Math.round(node.width)}x${Math.round(node.height)}) in a pane of ${Math.round(canvas.width)}x${Math.round(canvas.height)}`
      },
      { message: `${nodeId} is inside the pane`, timeout: 10_000 },
    )
    .toBe('inside')
}

test.describe('an edit to the repository', () => {
  test.use({ reducedMotion: 'reduce' })

  test('an edit updates the map and unchanged nodes stay put', async ({
    page,
    editRepositoryId,
  }, testInfo) => {
    await openMap(page, editRepositoryId)
    const shop = item(page, 'shop, package, 7 modules')
    await expect(shop).toHaveAttribute('aria-expanded', 'true')
    const { boxes: before, view: viewBefore } = await settledMap(page)
    const loyalty = item(page, 'loyalty, module')
    await expect(loyalty).toHaveCount(0)

    addModule(
      pyEditName(testInfo.project.name),
      'src/shop/loyalty.py',
      'def points(total: int) -> int:\n    return total // 10\n',
    )

    // the watcher sees the file, the scan and the index follow: the new node arrives
    await expect(loyalty).toBeVisible({ timeout: INDEX_WAIT })
    const { boxes: after, view: viewAfter } = await settledMap(page)
    expect(after.find(({ id }) => id === 'py:mod:shop.loyalty')?.parent).toBe(
      'py:pkg:shop',
    )

    // an update never moves the view: not a pan, not a zoom, not a fit
    expect(viewAfter.x, 'the view moved in x by').toBeCloseTo(viewBefore.x, 1)
    expect(viewAfter.y, 'the view moved in y by').toBeCloseTo(viewBefore.y, 1)
    expect(viewAfter.zoom, 'the view zoomed by').toBeCloseTo(viewBefore.zoom, 3)

    expectStableAfterGrowth(before, after)
    expectOrderKept(before, after)
    // S6: adding a node never moves a node inside its group
    expectInnerNodesStill(before, after, 'py:pkg:shop')
  })
})

test.describe('a dragged node', () => {
  test.use({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' })

  const ROUTES = 'py:mod:api.routes'
  const boxOf = (boxes: Placed[]) => {
    const box = boxes.find(({ id }) => id === ROUTES)
    if (box === undefined) throw new Error(`${ROUTES} is not drawn`)
    return box
  }
  function expectSameBox(actual: Placed, expected: Placed, what: string) {
    expect(actual.parent, `${what}: its group`).toBe(expected.parent)
    expect(actual.x, `${what}: x`).toBeCloseTo(expected.x, 0)
    expect(actual.y, `${what}: y`).toBeCloseTo(expected.y, 0)
  }
  /** What the user does: opens the header's "…" menu and chooses `Reset layout`. */
  async function resetLayout(page: Page) {
    await moreButton(page).click()
    await page.getByRole('menuitem', { name: 'Reset layout' }).click()
  }

  /** Drags a node `by` px on screen from its middle, in steps like a hand's. */
  async function dragFromMiddle(
    page: Page,
    node: Locator,
    by: { x: number; y: number },
  ) {
    const box = await node.boundingBox()
    if (box === null) throw new Error('the node has no box on screen')
    const from = { x: box.x + box.width / 2, y: box.y + box.height / 2 }
    await page.mouse.move(from.x, from.y)
    await page.mouse.down()
    for (let step = 1; step <= 8; step += 1)
      await page.mouse.move(
        from.x + (by.x * step) / 8,
        from.y + (by.y * step) / 8,
      )
    await page.mouse.up()
  }

  test('a dragged node stays where it was left across a reload, and Reset layout puts it back', async ({
    page,
    request,
    dragRepositoryId,
  }) => {
    await openMap(page, dragRepositoryId)
    await open(page, 'api, package, 3 modules')
    // where a fresh layout puts the module, with its package open
    await resetLayout(page)
    const fresh = boxOf(await settledBoxes(page))

    // drag it by a fixed distance on screen, from its middle
    const routes = item(page, 'routes, module')
    const start = await routes.boundingBox()
    if (start === null) throw new Error('routes has no box on screen')
    const from = {
      x: start.x + start.width / 2,
      y: start.y + start.height / 2,
    }
    await page.mouse.move(from.x, from.y)
    await page.mouse.down()
    for (let step = 1; step <= 8; step += 1)
      await page.mouse.move(from.x + 18 * step, from.y + 10 * step)
    await page.mouse.up()
    // a drop places the node; it does not select it (the selection is the URL's `node`)
    await expect(page).not.toHaveURL(/[?&]node=/)
    const dropped = boxOf(await settledBoxes(page))
    expect(dropped.parent).toBe('py:pkg:api')
    expect(
      Math.hypot(dropped.x - fresh.x, dropped.y - fresh.y),
      'the module moved',
    ).toBeGreaterThan(40)

    // the engine has the pin before the page goes
    await expect
      .poll(async () => {
        const saved = await request.get(
          `/api/repositories/${dragRepositoryId}/code-map-view`,
          { headers: AUTHORIZATION },
        )
        return saved.status() === 200
          ? Object.keys((await saved.json()).pins ?? {})
          : []
      })
      .toContain(ROUTES)

    await page.reload()
    await expect(item(page, 'routes, module')).toBeVisible({
      timeout: INDEX_WAIT,
    })
    expectSameBox(boxOf(await settledBoxes(page)), dropped, 'after a reload')

    // folded and unfolded, it comes back to its pin
    await item(page, 'api, package, 3 modules').focus()
    await page.keyboard.press('ArrowLeft')
    await expect(item(page, 'routes, module')).toHaveCount(0)
    await page.keyboard.press('ArrowRight')
    await expect(item(page, 'routes, module')).toBeVisible()
    expectSameBox(
      boxOf(await settledBoxes(page)),
      dropped,
      'after a collapse and an expand',
    )

    // Reset layout forgets the pin: the fresh place again
    await resetLayout(page)
    await expect
      .poll(async () => {
        const now = boxOf(await positionsOf(page))
        return Math.hypot(now.x - fresh.x, now.y - fresh.y)
      })
      .toBeLessThan(1)
  })

  test('Pan pans from a node and selects nothing, and the lock keeps the nodes where they are', async ({
    page,
    dragRepositoryId,
  }) => {
    await openMap(page, dragRepositoryId)
    await open(page, 'api, package, 3 modules')
    const routes = item(page, 'routes, module')
    const api = item(page, 'api, package, 3 modules')
    const before = boxOf(await settledBoxes(page))
    const pill = page.getByRole('toolbar', { name: 'Canvas controls' })
    const selected = () => new URL(page.url()).searchParams.get('node')

    // a positive control: in Select this very click selects the node, so a click that selects
    // nothing, below, is Pan's doing and not a click that went nowhere
    await routes.click()
    await expect.poll(selected).toBe(ROUTES)
    await page.keyboard.press('Escape')
    await expect.poll(selected).toBeNull()

    // H, heard on a node, switches to Pan: the grab hand is over every node
    await routes.focus()
    await page.keyboard.press('h')
    await expect(pill.getByRole('button', { name: 'Pan' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    // (React Flow's own test id for the node's wrapper, which is what the cursor is drawn on)
    await expect(page.getByTestId(`rf__node-${ROUTES}`)).toHaveCSS(
      'cursor',
      'grab',
    )

    // a drag that starts on a node pans the view, and moves no node
    const viewBefore = await viewportOf(page)
    await dragFromMiddle(page, routes, { x: 120, y: 60 })
    await expect
      .poll(async () => (await viewportOf(page)).x - viewBefore.x)
      .toBeGreaterThan(60)
    expectSameBox(boxOf(await positionsOf(page)), before, 'after a drag in Pan')

    // so does one that starts on a package's disclosure chevron, though a click on it still opens
    // and closes the package
    const chevron = api.locator('button')
    const viewOnChevron = await viewportOf(page)
    await dragFromMiddle(page, chevron, { x: 90, y: 40 })
    await expect
      .poll(async () => (await viewportOf(page)).x - viewOnChevron.x)
      .toBeGreaterThan(40)
    await expect(api).toHaveAttribute('aria-expanded', 'true')
    await chevron.click()
    await expect(api).toHaveAttribute('aria-expanded', 'false')
    await chevron.click()
    await expect(api).toHaveAttribute('aria-expanded', 'true')

    // the same click that selected in Select selects nothing in Pan. The click took (the node has
    // the focus) and the page has had its frames to act on it before the URL is read
    await routes.click()
    await expect(routes).toBeFocused()
    await page.evaluate(
      () =>
        new Promise<void>((resolve) =>
          requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
        ),
    )
    expect(selected()).toBeNull()
    await expect(page.getByRole('complementary')).toHaveCount(0)

    // Select again (V), and the lock: no node moves, though the view still pans
    await page.keyboard.press('v')
    await expect(pill.getByRole('button', { name: 'Select' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    const lock = pill.getByRole('button', { name: 'Lock node positions' })
    await lock.click()
    // a toggle keeps its name: `aria-pressed` says it is on
    await expect(lock).toHaveAttribute('aria-pressed', 'true')
    const viewLocked = await viewportOf(page)
    await dragFromMiddle(page, routes, { x: -80, y: -40 })
    await expect
      .poll(async () => viewLocked.x - (await viewportOf(page)).x)
      .toBeGreaterThan(20)
    expectSameBox(
      boxOf(await positionsOf(page)),
      before,
      'after a drag, locked',
    )

    // the lock is remembered, across a reload
    await page.reload()
    await expect(item(page, 'routes, module')).toBeVisible({
      timeout: INDEX_WAIT,
    })
    await expect(lock).toHaveAttribute('aria-pressed', 'true')

    // unlocked, a click selects again
    await lock.click()
    await expect(lock).toHaveAttribute('aria-pressed', 'false')
    await item(page, 'routes, module').click()
    await expect.poll(selected).toBe(ROUTES)
  })

  test('the zoom menu is ReUI’s, and Shift 1 and Shift 0 do from a node what Zoom to fit and Zoom to 100% do', async ({
    page,
    dragRepositoryId,
  }) => {
    await openMap(page, dragRepositoryId)
    const pill = page.getByRole('toolbar', { name: 'Canvas controls' })
    // no Fit button in the pill: fitting is the zoom menu's
    await expect(pill.getByRole('button', { name: /fit/i })).toHaveCount(0)

    await pill.getByRole('button', { name: /^Zoom: / }).click()
    const menu = page.getByRole('menu')
    await expect(menu.getByRole('menuitem')).toHaveText([
      /^Zoom to fit\s*(⇧1|Shift\+1)$/,
      'Zoom to 50%',
      /^Zoom to 100%\s*(⇧0|Shift\+0)$/,
      'Zoom to 200%',
    ])
    // what the menu's Zoom to fit gives, to hold the key against
    await menu.getByRole('menuitem', { name: 'Zoom to fit' }).click()
    const fitted = await settledZoom(page)
    // not 100% or 50%, so that neither of the keys below could land on it by chance
    expect(Math.abs(fitted - 1)).toBeGreaterThan(0.01)
    expect(Math.abs(fitted - 0.5)).toBeGreaterThan(0.01)
    await pill.getByRole('button', { name: /^Zoom: / }).click()
    await menu.getByRole('menuitem', { name: 'Zoom to 50%' }).click()
    await expect.poll(() => zoomOf(page)).toBeCloseTo(0.5, 2)

    // Shift 1 is found by its place on the keyboard (a US layout types `!`), heard on a node
    await item(page, 'api, package, 3 modules').focus()
    await page.keyboard.press('Shift+Digit0')
    await expect.poll(() => zoomOf(page)).toBeCloseTo(1, 2)
    await page.keyboard.press('Shift+Digit1')
    // the same zoom the menu's item gave
    await expect.poll(() => zoomOf(page)).toBeCloseTo(fitted, 2)
  })

  test('the pill and the minimap sit on one line, in React Flow’s own corner margin', async ({
    page,
    dragRepositoryId,
  }) => {
    await openMap(page, dragRepositoryId)
    const pill = page.getByRole('toolbar', { name: 'Canvas controls' })
    const minimap = page.getByRole('img', { name: 'Code map overview' })
    await expect(minimap).toBeVisible()

    const pillBox = await pill.boundingBox()
    const minimapBox = await minimap.boundingBox()
    const paneBox = await page.locator('.react-flow').first().boundingBox()
    if (pillBox === null || minimapBox === null || paneBox === null)
      throw new Error('the pill, the minimap and the pane are drawn')
    // both bottom edges are the panel margin (15 px) above the pane's bottom edge
    const gap = (box: { y: number; height: number }) =>
      paneBox.y + paneBox.height - (box.y + box.height)
    expect(gap(pillBox)).toBeCloseTo(15, 0)
    expect(gap(minimapBox)).toBeCloseTo(15, 0)
    // and the pill's left edge is as far from the pane's as the minimap's right edge is from its
    expect(pillBox.x - paneBox.x).toBeCloseTo(15, 0)
    expect(
      paneBox.x + paneBox.width - (minimapBox.x + minimapBox.width),
    ).toBeCloseTo(15, 0)
  })

  test('Snap to grid lands a dropped node on the 16 px grid, and the grid is the header menu’s to turn off', async ({
    page,
    dragRepositoryId,
  }) => {
    await openMap(page, dragRepositoryId)
    await open(page, 'api, package, 3 modules')
    await moreButton(page).click()
    await expect(
      page.getByRole('menuitemcheckbox', { name: 'Snap to grid' }),
    ).toHaveAttribute('aria-checked', 'true')
    await page.keyboard.press('Escape')

    await dragFromMiddle(page, item(page, 'routes, module'), {
      x: 143,
      y: 83,
    })

    // the dot grid's step is the node's: its corner is a multiple of 16 in the map's own pixels
    const onGrid = (value: number) =>
      Math.abs(value / 16 - Math.round(value / 16)) * 16
    await expect
      .poll(async () => {
        const dropped = boxOf(await positionsOf(page))
        return Math.max(onGrid(dropped.x), onGrid(dropped.y))
      })
      .toBeLessThan(1)

    // it is still on the grid after a reload, where the pin brings it back
    await page.reload()
    await expect(item(page, 'routes, module')).toBeVisible({
      timeout: INDEX_WAIT,
    })
    const reloaded = boxOf(await settledBoxes(page))
    expect(Math.max(onGrid(reloaded.x), onGrid(reloaded.y))).toBeLessThan(1)
  })
})
