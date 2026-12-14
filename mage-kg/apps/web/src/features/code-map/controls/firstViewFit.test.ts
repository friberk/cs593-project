import { getViewportForBounds } from '@xyflow/react'
import { describe, expect, it } from 'vitest'
import { NAMES_FROM_ZOOM } from '../nodes/nodeVocabulary'
import { dddLayout, options, srcLayout } from '../projection/fixtures'
import { project } from '../projection/project'
import { FIT_OPTIONS, firstViewFit } from './FlowBridge'

// What the first view is fitted to. `Zoom to fit` fits everything (`FIT_OPTIONS`); the first view
// fits what the repository wrote, because the packages it imports stand in a row at the foot that can
// be wider than the rest put together, and fitting it too leaves the map too small to read.

const shop = project(
  srcLayout,
  options({ expanded: ['dir:src', 'py:pkg:shop'], showTests: true }),
)

describe('the first view’s fit', () => {
  it('is of the repository’s own nodes: folders, packages, modules and scripts', () => {
    const fit = firstViewFit(shop.nodes)

    const own = shop.nodes.filter((node) => node.kind !== 'external')
    expect(fit.nodes?.map((node) => node.id)).toEqual(
      own.map((node) => node.id),
    )
    expect(own.length).toBeGreaterThan(0)
  })

  it('leaves out every outside package, the standard library and third-party alike', () => {
    const fit = firstViewFit(shop.nodes)

    const outside = shop.nodes.filter((node) => node.kind === 'external')
    expect(outside.map((node) => node.languageKind).sort()).toEqual([
      'stdlib',
      'third-party',
      'third-party',
    ])
    for (const node of outside) {
      expect(fit.nodes?.map((fitted) => fitted.id)).not.toContain(node.id)
    }
  })

  it('never goes below the zoom at which names are drawn', () => {
    expect(NAMES_FROM_ZOOM).toBe(0.5)
    expect(firstViewFit(shop.nodes).minZoom).toBe(NAMES_FROM_ZOOM)
  })

  it('keeps the padding and the largest zoom of every fit', () => {
    const fit = firstViewFit(shop.nodes)

    expect(fit.padding).toEqual(FIT_OPTIONS.padding)
    expect(fit.maxZoom).toBe(FIT_OPTIONS.maxZoom)
  })

  it('opens a small map larger than life, up to 150%', () => {
    // py-ddd's first view, 184 x 188 px, in a 911 x 760 pane: at 100% it is a small island
    const bounds = { x: 0, y: 0, width: 184, height: 188 }
    const fit = firstViewFit(shop.nodes)

    const { zoom } = getViewportForBounds(
      bounds,
      911,
      760,
      fit.minZoom ?? 0,
      fit.maxZoom ?? 2,
      fit.padding ?? 0,
    )

    expect(FIT_OPTIONS.maxZoom).toBe(1.5)
    expect(zoom).toBe(1.5)
  })

  it('fits everything when the map has nothing but outside packages', () => {
    const outsideOnly = project(
      dddLayout,
      options({ hiddenKinds: ['directory', 'package', 'module'] }),
    ).nodes.filter((node) => node.kind === 'external')

    const fit = firstViewFit(outsideOnly)

    expect(outsideOnly.length).toBeGreaterThan(0)
    // an empty list of nodes would fit nothing
    expect(fit.nodes).toBeUndefined()
    expect(fit.minZoom).toBe(NAMES_FROM_ZOOM)
  })

  it('is not what Zoom to fit does', () => {
    expect(FIT_OPTIONS.nodes).toBeUndefined()
    expect(FIT_OPTIONS.minZoom).toBeUndefined()
  })
})
