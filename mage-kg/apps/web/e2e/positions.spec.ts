import { expect, test } from '@playwright/test'
import { positionsOf, viewportOf } from './folders.ts'

// The measuring the code map's journeys rely on, tried on a page of its own that has React Flow's
// structure: a canvas (the tree) holding a viewport that is moved by one transform, and nodes placed
// inside it. The boxes are in flow px, so panning or zooming the view between two readings moves
// none of them.

const canvas = (transform: string) => `
  <div role="tree" aria-label="Code map" class="react-flow"
       style="position:relative;left:30px;top:40px;width:800px;height:600px">
    <div class="react-flow__viewport"
         style="position:absolute;transform-origin:0 0;transform:${transform}">
      <div class="react-flow__node" data-id="group"
           style="position:absolute;transform:translate(100px,60px)">
        <div role="treeitem" aria-level="1" aria-expanded="true"
             style="width:300px;height:200px"></div>
      </div>
      <div class="react-flow__node" data-id="inner"
           style="position:absolute;transform:translate(140px,100px)">
        <div role="treeitem" aria-level="2" aria-expanded="false"
             style="width:100px;height:40px"></div>
      </div>
    </div>
  </div>`

const DRAWN = [
  { id: 'group', parent: null, x: 100, y: 60, width: 300, height: 200 },
  { id: 'inner', parent: 'group', x: 140, y: 100, width: 100, height: 40 },
]

test('the nodes are measured in flow px, where the view puts them', async ({
  page,
}) => {
  await page.setContent(canvas('translate(10px, 20px) scale(0.5)'))

  const placed = await positionsOf(page)

  expect(placed.map(({ id, parent }) => ({ id, parent }))).toEqual([
    { id: 'group', parent: null },
    { id: 'inner', parent: 'group' },
  ])
  for (const [index, box] of DRAWN.entries()) {
    for (const key of ['x', 'y', 'width', 'height'] as const) {
      expect(placed[index]?.[key], `${box.id} ${key}`).toBeCloseTo(box[key], 1)
    }
  }
})

test('panning and zooming the view moves none of the nodes', async ({
  page,
}) => {
  await page.setContent(canvas('translate(10px, 20px) scale(0.5)'))
  const before = await positionsOf(page)

  await page.locator('.react-flow__viewport').evaluate((viewport) => {
    viewport.style.transform = 'translate(-46.33px, 7px) scale(0.8)'
  })
  const after = await positionsOf(page)

  for (const [index, was] of before.entries()) {
    for (const key of ['x', 'y', 'width', 'height'] as const) {
      expect(after[index]?.[key], `${was.id} ${key}`).toBeCloseTo(was[key], 1)
    }
  }
})

test('the view is read as the viewport transform it is', async ({ page }) => {
  await page.setContent(canvas('translate(-14.5px, 263.25px) scale(0.5456)'))

  const view = await viewportOf(page)

  expect(view.x).toBeCloseTo(-14.5, 3)
  expect(view.y).toBeCloseTo(263.25, 3)
  expect(view.zoom).toBeCloseTo(0.5456, 4)
})
