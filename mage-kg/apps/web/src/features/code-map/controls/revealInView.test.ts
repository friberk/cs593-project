import { describe, expect, it } from 'vitest'
import {
  type Box,
  centreClearOf,
  MARGIN,
  type Obstacle,
  revealInView,
} from './revealInView'

const pane = { width: 800, height: 600 }
const node = (x: number, y: number, width = 120, height = 32): Box => ({
  x,
  y,
  width,
  height,
})
/** The zoom panel (bottom left), the minimap (bottom right) and the attribution (top right). */
const zoomPanel: Box = { x: 8, y: 552, width: 260, height: 40 }
const minimap: Box = { x: 632, y: 492, width: 160, height: 100 }
const attribution: Box = { x: 700, y: 0, width: 100, height: 24 }
/** The details card: 384px wide, 16px in from the top, the right and the bottom. It says which way
 * it is cleared: sideways. */
const card: Obstacle = { x: 400, y: 16, width: 384, height: 568, clears: 'x' }

const reveal = (box: Box, obstacles: Obstacle[] = []) =>
  revealInView({ node: box, pane, obstacles })

/** Where the node ends up after the move. */
function after(box: Box, obstacles: Obstacle[] = []): Box {
  const move = reveal(box, obstacles)
  return move === null
    ? box
    : { ...box, x: box.x + move.dx, y: box.y + move.dy }
}

describe('bringing a node into view', () => {
  it('leaves a node that is in view where it is', () => {
    expect(reveal(node(300, 200))).toBeNull()
  })

  it('moves a node that is left of the pane in, with a margin', () => {
    expect(after(node(-200, 200)).x).toBe(MARGIN)
  })

  it('moves a node that is right of the pane in, with a margin', () => {
    expect(after(node(900, 200)).x).toBe(pane.width - MARGIN - 120)
  })

  it('moves a node that is above the pane in, with a margin', () => {
    expect(after(node(300, -90)).y).toBe(MARGIN)
  })

  it('moves a node that is below the pane in, with a margin', () => {
    expect(after(node(300, 900)).y).toBe(pane.height - MARGIN - 32)
  })

  it('moves along both axes when it is out on both', () => {
    const moved = after(node(-200, 900))
    expect(moved.x).toBe(MARGIN)
    expect(moved.y).toBe(pane.height - MARGIN - 32)
  })

  it('moves a node that only touches the edge, because its outline needs the margin', () => {
    expect(after(node(0, 200)).x).toBe(MARGIN)
    expect(after(node(300, pane.height - 32)).y).toBe(pane.height - MARGIN - 32)
  })

  it('moves no further than it has to', () => {
    // 3px short of the margin: a 3px move, not a centring
    expect(reveal(node(MARGIN - 3, 200))).toEqual({ dx: 3, dy: 0 })
  })

  it('shows the start of a node wider than the pane', () => {
    expect(after(node(-100, 200, 2000)).x).toBe(MARGIN)
  })

  it('moves a node out from under the zoom panel', () => {
    const moved = after(node(40, 560), [zoomPanel])
    // clear of the panel's top edge by the margin
    expect(moved.y + moved.height + MARGIN).toBeLessThanOrEqual(zoomPanel.y)
  })

  it('moves a node out from under the minimap', () => {
    const moved = after(node(650, 500), [minimap])
    expect(moved.y + moved.height + MARGIN).toBeLessThanOrEqual(minimap.y)
  })

  it('moves a node out from under the attribution, to below it', () => {
    const moved = after(node(710, 4), [attribution])
    expect(moved.y - MARGIN).toBeGreaterThanOrEqual(
      attribution.y + attribution.height,
    )
  })

  it('ignores a panel that the node is clear of', () => {
    expect(reveal(node(300, 540), [zoomPanel])).toBeNull()
    expect(reveal(node(40, 300), [zoomPanel, minimap, attribution])).toBeNull()
  })

  it('counts the margin around the node when it is next to a panel', () => {
    // 4px above the panel: inside the 8px margin
    const close = node(40, zoomPanel.y - 32 - 4)
    expect(after(close, [zoomPanel]).y).toBe(zoomPanel.y - 32 - MARGIN)
  })

  it('ignores a panel that has no size (a layout that is not there)', () => {
    expect(
      reveal(node(40, 300), [{ x: 0, y: 0, width: 0, height: 0 }]),
    ).toBeNull()
  })

  it('keeps a node in the pane when clearing a panel would push it out', () => {
    const small = { width: 300, height: 80 }
    const tall: Box = { x: 0, y: 40, width: 300, height: 40 }
    const move = revealInView({
      node: node(20, 30),
      pane: small,
      obstacles: [tall],
    })
    const y = 30 + (move?.dy ?? 0)
    expect(y).toBeGreaterThanOrEqual(MARGIN)
  })

  describe('clearing a panel that says it is cleared sideways', () => {
    it('moves a node out from under the details card, to its left', () => {
      const moved = after(node(500, 300), [card])
      expect(moved.x + moved.width + MARGIN).toBeLessThanOrEqual(card.x)
      // sideways only: the card is as tall as the pane, so no move along y could clear it
      expect(moved.y).toBe(300)
    })

    it('moves no further than it has to', () => {
      // 20px into the card's margin: a 20px move to the left
      const close = node(card.x - MARGIN - 120 + 20, 300)
      expect(reveal(close, [card])).toEqual({ dx: -20, dy: 0 })
    })

    it('moves a node that is half under the card, as a click on one near the edge is', () => {
      const moved = after(node(card.x - 60, 120), [card])
      expect(moved.x + moved.width + MARGIN).toBeLessThanOrEqual(card.x)
    })

    it('leaves a node that is clear of the card where it is', () => {
      expect(reveal(node(100, 300), [card])).toBeNull()
      expect(reveal(node(card.x - MARGIN - 120, 300), [card])).toBeNull()
    })

    it('moves a node out from under a panel at the left of the pane, to its right', () => {
      const left: Obstacle = {
        x: 16,
        y: 16,
        width: 384,
        height: 568,
        clears: 'x',
      }
      const moved = after(node(100, 300), [left])
      expect(moved.x - MARGIN).toBeGreaterThanOrEqual(left.x + left.width)
    })

    it('shows the start of a node wider than the room the card leaves', () => {
      // 600px wide, and the card leaves 400: it cannot be clear of the card and in the pane
      expect(after(node(300, 300, 600), [card]).x).toBe(MARGIN)
    })

    it('clears it sideways whatever its height: the panel says which way, its size does not', () => {
      // a short side panel, as a card on a short pane is
      const short: Obstacle = {
        x: 400,
        y: 100,
        width: 384,
        height: 80,
        clears: 'x',
      }
      const moved = after(node(500, 120), [short])
      expect(moved.x + moved.width + MARGIN).toBeLessThanOrEqual(short.x)
      expect(moved.y).toBe(120)
    })

    it('clears a panel that does not say along y, however tall it is', () => {
      const tall: Box = { x: 400, y: 16, width: 384, height: 568 }
      const moved = after(node(500, 300), [tall])
      // with nothing said the way is y, whatever the size (the pill, the minimap and the notices
      // never say), so the node does not move sideways
      expect(moved.x).toBe(500)
    })

    it('still moves along y for a panel that does not run the pane’s height', () => {
      const moved = after(node(650, 500), [minimap, card])
      expect(moved.y + moved.height + MARGIN).toBeLessThanOrEqual(minimap.y)
    })
  })
})

describe('centring a node', () => {
  const at = (x: number, y: number, width = 120, height = 32): Box => ({
    x,
    y,
    width,
    height,
  })

  it('puts the centre of the node at the centre of the pane, at the zoom it is given', () => {
    const view = centreClearOf({
      node: at(1000, 500),
      zoom: 1,
      pane,
      obstacles: [],
    })
    // the node's centre (1060, 516) lands on the pane's (400, 300)
    expect(view).toEqual({ x: 400 - 1060, y: 300 - 516 })
  })

  it('scales the node’s place by the zoom', () => {
    const view = centreClearOf({
      node: at(1000, 500),
      zoom: 0.5,
      pane,
      obstacles: [],
    })
    expect(view).toEqual({ x: 400 - 530, y: 300 - 258 })
  })

  it('centres a node larger than the pane on its middle when nothing is in the way', () => {
    // 2000px wide in an 800px pane: the middle is the pane's, and both its ends are out
    const view = centreClearOf({
      node: at(0, 0, 2000, 40),
      zoom: 1,
      pane,
      obstacles: [],
    })
    expect(view).toEqual({ x: 400 - 1000, y: 300 - 20 })
  })

  it('centres a node larger than the pane on its middle past a panel it is not under', () => {
    const view = centreClearOf({
      node: at(0, 0, 2000, 40),
      zoom: 1,
      pane,
      obstacles: [zoomPanel],
    })
    expect(view).toEqual({ x: 400 - 1000, y: 300 - 20 })
  })

  it('shows the start of a node larger than the room the card leaves, when it must clear the card', () => {
    const view = centreClearOf({
      node: at(0, 0, 2000, 40),
      zoom: 1,
      pane,
      obstacles: [card],
    })
    // its start at the margin, as a revealed node's is
    expect(view.x).toBe(MARGIN)
  })

  it('keeps the node out from under the details card, in the one move', () => {
    // centred, the node would span 340 to 460, under the card from 400
    const view = centreClearOf({
      node: at(1000, 500),
      zoom: 1,
      pane,
      obstacles: [card],
    })
    const left = 1000 + view.x
    expect(left + 120 + MARGIN).toBeLessThanOrEqual(card.x)
    // along y it is where centring put it
    expect(view.y).toBe(300 - 516)
  })
})
