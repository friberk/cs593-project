import { describe, expect, it } from 'vitest'
import { nearestToCentre, panToKeep } from './resetAnchor'

const pane = { width: 800, height: 600 }
const box = (id: string, x: number, y: number, width = 100, height = 32) => ({
  id,
  x,
  y,
  width,
  height,
})

describe('the node a reset keeps in place', () => {
  it('is the node whose centre is nearest the centre of the pane', () => {
    const boxes = [
      box('left', 0, 284),
      box('middle', 350, 284),
      box('top', 350, 0),
    ]

    expect(nearestToCentre(boxes, pane)).toBe('middle')
  })

  it('counts a node by its centre, not by its corner', () => {
    // `wide` starts far left but its centre is on the pane's centre
    const boxes = [box('near', 300, 0, 10, 10), box('wide', 100, 290, 600, 20)]

    expect(nearestToCentre(boxes, pane)).toBe('wide')
  })

  it('breaks a tie by id in code units, not by locale', () => {
    const boxes = [box('b', 350, 100), box('a', 350, 468)]
    // both are 184 px above or below the centre
    expect(nearestToCentre(boxes, pane)).toBe('a')
    expect(nearestToCentre([...boxes].reverse(), pane)).toBe('a')
    // an uppercase id sorts before a lower-case one in code units
    expect(
      nearestToCentre([box('a', 350, 100), box('B', 350, 468)], pane),
    ).toBe('B')
  })

  it('is nothing on an empty map', () => {
    expect(nearestToCentre([], pane)).toBeNull()
  })
})

describe('keeping a node where it is on screen', () => {
  const viewport = { x: 40, y: -10, zoom: 0.5 }

  it('leaves the view when the node did not move', () => {
    expect(panToKeep({ x: 100, y: 80 }, { x: 100, y: 80 }, viewport)).toEqual(
      viewport,
    )
  })

  it('pans by the node’s displacement, at the zoom the view has', () => {
    // the node moved 100 right and 50 down on the canvas: 50 and 25 on screen at half zoom
    expect(panToKeep({ x: 100, y: 80 }, { x: 200, y: 130 }, viewport)).toEqual({
      x: -10,
      y: -35,
      zoom: 0.5,
    })
  })

  it('pans the other way for a node that moved up and left', () => {
    expect(panToKeep({ x: 200, y: 130 }, { x: 100, y: 80 }, viewport)).toEqual({
      x: 90,
      y: 15,
      zoom: 0.5,
    })
  })

  it('puts the node at the same place on screen', () => {
    const before = { x: 137, y: 61 }
    const after = { x: -20, y: 400 }
    const moved = panToKeep(before, after, viewport)

    const screenOf = (p: { x: number; y: number }, v: typeof viewport) => ({
      x: p.x * v.zoom + v.x,
      y: p.y * v.zoom + v.y,
    })
    expect(screenOf(after, moved)).toEqual(screenOf(before, viewport))
  })
})
