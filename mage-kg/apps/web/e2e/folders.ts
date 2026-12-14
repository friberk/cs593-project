import { mkdirSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import type { Page } from '@playwright/test'
import { fixturesDir, readCorpus } from './engine.ts'

// What the journeys do to a fixture folder after MAGE has added it: edit a file, put it back.
// MAGE reads folders in place and never writes to them, so only the suite does, and the engine's
// watcher then notices on its own.

function pathOf(folder: string, file: string): string {
  return join(readCorpus()[folder].path, file)
}

/**
 * Writes a new file `file` (a path in the repository, its folders made if they are missing) in the
 * fixture `folder`, which the engine's watcher then notices: a module added to a repository.
 */
export function addModule(folder: string, file: string, source: string): void {
  const path = pathOf(folder, file)
  mkdirSync(dirname(path), { recursive: true })
  writeFileSync(path, source)
}

/**
 * Writes a Python repository of `files` (paths in it, with their source) in a folder of the
 * fixtures' own, named `name`, which MAGE can then add: a repository of the shape a test needs and
 * the corpus does not have. Returns its path.
 */
export function writePythonRepo(
  name: string,
  files: Record<string, string>,
): string {
  const root = join(fixturesDir(), name)
  for (const [file, source] of Object.entries(files)) {
    mkdirSync(dirname(join(root, file)), { recursive: true })
    writeFileSync(join(root, file), source)
  }
  return root
}

/** A node of the code map as drawn: its id, its parent's id and its box in flow px. */
export type Placed = {
  id: string
  parent: string | null
  x: number
  y: number
  width: number
  height: number
}

/**
 * Every node the code map draws, each with its box in flow px: measured from the canvas's own top
 * left corner (so a strip above the canvas appearing or going never reads as a move), then with the
 * viewport's transform taken out, so that panning or zooming the view moves none of them (only the
 * layout does). The canvas is a tree whose items sit in one flat layer, so a node's parent is found
 * the way the tree states it: the open group one level up that holds its box (the smallest, if more
 * than one does).
 */
export async function positionsOf(page: Page): Promise<Placed[]> {
  return page.getByRole('tree', { name: 'Code map' }).evaluate((tree) => {
    const flow = tree.closest('.react-flow')
    const canvas = flow?.getBoundingClientRect()
    const viewport = flow?.querySelector('.react-flow__viewport')
    if (canvas === undefined || !viewport) {
      throw new Error('the tree is not in a canvas with a viewport')
    }
    const view = new DOMMatrixReadOnly(getComputedStyle(viewport).transform)
    type Item = {
      id: string
      level: number
      open: boolean
      x: number
      y: number
      width: number
      height: number
    }
    const items: Item[] = [...tree.querySelectorAll('[role="treeitem"]')].map(
      (element) => {
        const box = element.getBoundingClientRect()
        const id = element.closest('.react-flow__node')?.getAttribute('data-id')
        if (id === null || id === undefined) {
          throw new Error(
            `a treeitem has no React Flow node id: ${element.getAttribute('aria-label')}`,
          )
        }
        return {
          id,
          level: Number(element.getAttribute('aria-level')),
          open: element.getAttribute('aria-expanded') === 'true',
          x: (box.x - canvas.x - view.e) / view.a,
          y: (box.y - canvas.y - view.f) / view.d,
          width: box.width / view.a,
          height: box.height / view.d,
        }
      },
    )
    const holds = (group: Item, node: Item) =>
      group.x <= node.x + 0.5 &&
      group.y <= node.y + 0.5 &&
      group.x + group.width >= node.x + node.width - 0.5 &&
      group.y + group.height >= node.y + node.height - 0.5
    return items.map((node) => {
      const holder = items
        .filter(
          (group) =>
            group.open && group.level === node.level - 1 && holds(group, node),
        )
        .sort((a, b) => a.width * a.height - b.width * b.height)[0]
      return {
        id: node.id,
        parent: holder?.id ?? null,
        x: node.x,
        y: node.y,
        width: node.width,
        height: node.height,
      }
    })
  })
}

/** Where the view is: React Flow's viewport transform, a translation in px and a zoom. */
export type Viewport = { x: number; y: number; zoom: number }

export async function viewportOf(page: Page): Promise<Viewport> {
  return page.locator('.react-flow__viewport').evaluate((viewport) => {
    const view = new DOMMatrixReadOnly(getComputedStyle(viewport).transform)
    return { x: view.e, y: view.f, zoom: view.a }
  })
}
