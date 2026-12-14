import {
  type APIRequestContext,
  expect,
  type Locator,
  type Page,
} from '@playwright/test'
import { AUTHORIZATION } from './engine.ts'
import {
  type Placed,
  positionsOf,
  type Viewport,
  viewportOf,
} from './folders.ts'
import { test } from './seed.ts'

// A group shrinks back when its dragged child returns (Phase 4.6, "Groups shrink back" in
// `.claude/rules/frontend.md`). The unit and seeded tests hold the algorithm; these journeys hold
// the user's complaint in real browsers: "dragging `api` right grows its container, but dragging
// it back doesn't shrink it."
//
// The map is `py-ddd` (its own copy, `py-ddd-shrink-<project>`): `src` holds `api`, `modules` and
// `seedwork`, and two outside packages, `dataclasses` and `fastapi`, stand below it. The nodes are
// measured in flow px (`positionsOf`) under reduced motion, never with a sleep: every wait is an
// auto-waiting `expect` or `expect.poll`.
//
// A mouse drag maps screen px through the zoom, so a node is dragged by whole screen px, worked out
// from where it is and the zoom at that moment (the browsers round a fractional position
// differently; a whole number of px is the same in all three). Snap to grid is on by default and a
// node cannot be dropped back on an off-grid start with it, so the exact round trips turn it off
// through the header's "…" menu, as a user would, and compare within 0.5 px. One journey keeps it on.

const INDEX_WAIT = 30_000
const SRC = 'dir:src'
const API = 'py:pkg:api'
const DATACLASSES = 'py:ext:dataclasses'
const FASTAPI = 'py:ext:fastapi'
const API_ITEM = 'api, package, 3 modules'
const FASTAPI_ITEM = 'fastapi, third-party package'
const TOLERANCE = 0.5
const GRID = 16
// Screen px the pointer goes first in a drag, past the canvas's drag threshold (4 px).
const LEAD = 6

test.use({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' })

function item(page: Page, name: string): Locator {
  return page.getByRole('treeitem', { name, exact: true })
}

/**
 * The header strip's "…" button. The sidebar's rows have buttons of the same start, so it is the
 * one in the main region; its name gains `, filters on` with a filter, so only its start is matched.
 */
function moreButton(page: Page): Locator {
  return page.getByRole('main').getByRole('button', { name: /^More for / })
}

/** React Flow's view before anything has moved it. */
const UNFITTED: Viewport = { x: 0, y: 0, zoom: 1 }

type Settled = { boxes: Map<string, Placed>; view: Viewport }

/** The boxes and the view once the first fit has landed and two reads in a row agree. */
async function settled(page: Page): Promise<Settled> {
  let last = ''
  let boxes: Placed[] = []
  let view = UNFITTED
  await expect
    .poll(
      async () => {
        boxes = await positionsOf(page)
        view = await viewportOf(page)
        const now = JSON.stringify({ boxes, view })
        const same = now === last
        last = now
        return same && JSON.stringify(view) !== JSON.stringify(UNFITTED)
      },
      {
        message: 'the first fit lands and the nodes and the view stop moving',
        timeout: 10_000,
      },
    )
    .toBe(true)
  return { boxes: new Map(boxes.map((box) => [box.id, box])), view }
}

async function openMap(page: Page, repositoryId: string): Promise<Settled> {
  await page.goto(`/repos/${repositoryId}`)
  await expect(item(page, API_ITEM)).toBeVisible({ timeout: INDEX_WAIT })
  return settled(page)
}

/** What the user does: turns Snap to grid off in the header's "…" menu, and sees it off. */
async function turnSnapOff(page: Page) {
  await moreButton(page).click()
  await page.getByRole('menuitemcheckbox', { name: 'Snap to grid' }).click()
  await closeMenu(page)
  await moreButton(page).click()
  await expect(
    page.getByRole('menuitemcheckbox', { name: 'Snap to grid' }),
  ).toHaveAttribute('aria-checked', 'false')
  await closeMenu(page)
}

/** Closes the "…" menu with Escape and waits until it is gone: a closing menu holds the pointer. */
async function closeMenu(page: Page) {
  await expect(async () => {
    await page.keyboard.press('Escape')
    await expect(page.getByRole('menu')).toHaveCount(0, { timeout: 1_000 })
  }).toPass({ timeout: 5_000 })
}

/** Waits for the page to draw two frames: an event it was handed has been acted on (no timer). */
function frames(page: Page): Promise<void> {
  return page.evaluate(
    () =>
      new Promise<void>((resolve) =>
        requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
      ),
  )
}

/** A node's box as the map shows it now. */
async function boxNow(page: Page, id: string): Promise<Placed> {
  const box = (await positionsOf(page)).find((placed) => placed.id === id)
  if (box === undefined) throw new Error(`${id} is not drawn`)
  return box
}

/**
 * Drags the node `id` from the whole-px middle of its box to where its corner is `to` (flow px),
 * in steps like a hand's. The distance is worked out from where the node is now and the zoom now,
 * in whole screen px, so the same drag moves the node the same in every browser. React Flow starts
 * a drag at the first move past the canvas's threshold and measures from there, so the pointer
 * first goes a whole `LEAD` px in the direction of the drag, and the node moves by the rest. With
 * `exact` (Snap to grid off, where the node follows the pointer px for px) the pointer is let go
 * only once the node has caught up with it, so the drop is where the hand put it.
 */
async function dragTo(
  page: Page,
  node: Locator,
  id: string,
  to: { x: number; y: number },
  { exact = true }: { exact?: boolean } = {},
) {
  const now = await boxNow(page, id)
  const view = await viewportOf(page)
  const box = await node.boundingBox()
  if (box === null) throw new Error('the node has no box on screen')
  const shift = {
    x: Math.round((to.x - now.x) * view.zoom),
    y: Math.round((to.y - now.y) * view.zoom),
  }
  const lead = { x: Math.sign(shift.x) * LEAD, y: Math.sign(shift.y) * LEAD }
  const from = {
    x: Math.round(box.x + box.width / 2),
    y: Math.round(box.y + box.height / 2),
  }
  await page.mouse.move(from.x, from.y)
  await page.mouse.down()
  await page.mouse.move(from.x + lead.x, from.y + lead.y)
  await frames(page)
  for (let step = 1; step <= 8; step += 1) {
    await page.mouse.move(
      Math.round(from.x + lead.x + (shift.x * step) / 8),
      Math.round(from.y + lead.y + (shift.y * step) / 8),
    )
    await frames(page)
  }
  if (exact)
    await expect
      .poll(
        async () => {
          const dragged = await boxNow(page, id)
          return Math.max(
            Math.abs(dragged.x - (now.x + shift.x / view.zoom)),
            Math.abs(dragged.y - (now.y + shift.y / view.zoom)),
          )
        },
        { message: 'the node follows the pointer to where it is let go' },
      )
      .toBeLessThanOrEqual(1)
  await page.mouse.up()
}

/** The widest gap, in flow px, between each node's box now and the box it should have. */
async function gapFrom(page: Page, expected: Map<string, Placed>) {
  const now = new Map((await positionsOf(page)).map((box) => [box.id, box]))
  let worst = 0
  for (const [id, want] of expected) {
    const have = now.get(id)
    if (have === undefined) return Number.POSITIVE_INFINITY
    for (const key of ['x', 'y', 'width', 'height'] as const)
      worst = Math.max(worst, Math.abs(have[key] - want[key]))
  }
  return worst
}

/** Every box in `expected` is drawn, within a half px, where it says (bounded, auto-waiting). */
async function expectBoxes(
  page: Page,
  expected: Map<string, Placed>,
  what: string,
) {
  await expect
    .poll(() => gapFrom(page, expected), { message: what, timeout: 10_000 })
    .toBeLessThanOrEqual(TOLERANCE)
}

/** How many drag growths the engine has saved for the repository's view (null: no view saved). */
async function savedGrowths(
  request: APIRequestContext,
  repositoryId: string,
): Promise<number | null> {
  const saved = await request.get(
    `/api/repositories/${repositoryId}/code-map-view`,
    { headers: AUTHORIZATION },
  )
  if (saved.status() !== 200) return null
  return (await saved.json()).memory?.dragGrowths?.length ?? 0
}

function boxOf(boxes: Map<string, Placed>, id: string): Placed {
  const box = boxes.get(id)
  if (box === undefined) throw new Error(`${id} is not drawn`)
  return box
}

test.describe('a group shrinks back when its dragged child returns', () => {
  test('src grows wider when api is dragged right past it, and returns to its box when api comes back', async ({
    page,
    request,
    shrinkRepositoryId,
  }) => {
    const first = await openMap(page, shrinkRepositoryId)
    await turnSnapOff(page)
    const src = boxOf(first.boxes, SRC)
    const api = boxOf(first.boxes, API)

    await dragTo(page, item(page, API_ITEM), API, { x: api.x + 100, y: api.y })

    // src grows to hold api past its edge, and the engine has the growth
    await expect
      .poll(async () => (await boxNow(page, SRC)).width, {
        message: 'src grows wider',
      })
      .toBeGreaterThan(src.width + 20)
    // (a soft check, so that a failing run goes on to the complaint itself and RED stays readable)
    await expect
      .configure({ soft: true })
      .poll(() => savedGrowths(request, shrinkRepositoryId), {
        message: 'the engine has the drag growth',
      })
      .toBeGreaterThan(0)

    // api comes back to where it was: src, and every node beside it, return to their boxes
    await dragTo(page, item(page, API_ITEM), API, { x: api.x, y: api.y })
    await expectBoxes(page, first.boxes, 'every box is back where it began')
    await expect
      .poll(() => savedGrowths(request, shrinkRepositoryId), {
        message: 'the engine has no drag growth left',
      })
      .toBe(0)

    // and it is so after a reload. (After a full return the boxes match a fresh layout anyway, so
    // this does not prove the saving: the "no drag growth" poll above and journey 2's pinned
    // fastapi do. It proves that a reload does not bring the growth back.)
    await page.reload()
    await expect(item(page, API_ITEM)).toBeVisible({ timeout: INDEX_WAIT })
    await settled(page)
    await expectBoxes(page, first.boxes, 'every box is the same after a reload')
  })

  test('the user’s sequence, api down, fastapi aside, api back, leaves src and dataclasses in their boxes and fastapi where it was dropped', async ({
    page,
    request,
    shrinkRepositoryId,
  }) => {
    const first = await openMap(page, shrinkRepositoryId)
    await turnSnapOff(page)
    const src = boxOf(first.boxes, SRC)
    const api = boxOf(first.boxes, API)
    const dataclasses = boxOf(first.boxes, DATACLASSES)

    // api down past src's bottom: src grows taller, and the outside packages below it move down
    await dragTo(page, item(page, API_ITEM), API, { x: api.x, y: api.y + 200 })
    await expect
      .poll(async () => (await boxNow(page, SRC)).height, {
        message: 'src grows taller',
      })
      .toBeGreaterThan(src.height + 50)
    await expect
      .poll(async () => (await boxNow(page, DATACLASSES)).y, {
        message: 'dataclasses moves down with src',
      })
      .toBeGreaterThan(dataclasses.y + 50)

    // fastapi moved down with the growth too, then goes somewhere else
    const fastapi = boxOf(first.boxes, FASTAPI)
    await expect
      .poll(async () => (await boxNow(page, FASTAPI)).y, {
        message: 'fastapi moves down with src',
      })
      .toBeGreaterThan(fastapi.y + 50)
    const beside = await boxNow(page, FASTAPI)
    await dragTo(page, item(page, FASTAPI_ITEM), FASTAPI, {
      x: beside.x + 160,
      y: beside.y - 60,
    })
    await expect
      .poll(async () => (await boxNow(page, FASTAPI)).x, {
        message: 'fastapi is dropped to the right',
      })
      .toBeGreaterThan(beside.x + 100)
    const dropped = await settled(page)
    const expected = new Map(first.boxes)
    expected.set(FASTAPI, boxOf(dropped.boxes, FASTAPI))

    // api back: src returns to its box, dataclasses to its own, and fastapi stays where it was dropped
    await dragTo(page, item(page, API_ITEM), API, { x: api.x, y: api.y })
    await expectBoxes(
      page,
      expected,
      'src and dataclasses are back, fastapi stays',
    )
    await expect
      .poll(() => savedGrowths(request, shrinkRepositoryId), {
        message: 'the engine has no drag growth left',
      })
      .toBe(0)

    // and it is so after a reload
    await page.reload()
    await expect(item(page, API_ITEM)).toBeVisible({ timeout: INDEX_WAIT })
    await settled(page)
    await expectBoxes(page, expected, 'the same boxes after a reload')
  })

  test('with Snap to grid on, src is within one grid step of its size once api is dragged back', async ({
    page,
    shrinkRepositoryId,
  }) => {
    const first = await openMap(page, shrinkRepositoryId)
    const src = boxOf(first.boxes, SRC)
    const api = boxOf(first.boxes, API)

    // Snap to grid is on by default; this journey is about it, so it checks that it is on
    await moreButton(page).click()
    await expect(
      page.getByRole('menuitemcheckbox', { name: 'Snap to grid' }),
    ).toHaveAttribute('aria-checked', 'true')
    await closeMenu(page)

    await dragTo(
      page,
      item(page, API_ITEM),
      API,
      { x: api.x + 100, y: api.y + 100 },
      { exact: false },
    )
    await expect
      .poll(async () => (await boxNow(page, SRC)).width, {
        message: 'src grows wider',
      })
      .toBeGreaterThan(src.width + 20)

    // back to where it began, a point off the grid, so it lands on the nearest grid point
    await dragTo(
      page,
      item(page, API_ITEM),
      API,
      { x: api.x, y: api.y },
      { exact: false },
    )
    await expect
      .poll(
        async () => {
          const now = await boxNow(page, SRC)
          return Math.max(now.width - src.width, now.height - src.height)
        },
        { message: 'src is back within a grid step of its size' },
      )
      .toBeLessThanOrEqual(GRID)
    const now = await boxNow(page, SRC)
    expect(
      now.width,
      'src is no narrower than it began',
    ).toBeGreaterThanOrEqual(src.width - TOLERANCE)
    expect(
      now.height,
      'src is no shorter than it began',
    ).toBeGreaterThanOrEqual(src.height - TOLERANCE)
  })
})
