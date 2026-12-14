import { Position } from '@xyflow/react'
import { describe, expect, it } from 'vitest'
import { importPath, labelTransform } from './importPath'

const down = {
  sourcePosition: Position.Bottom,
  targetPosition: Position.Top,
}

/** The numbers of an SVG path, in order. */
const numbersOf = (path: string) =>
  (path.match(/-?\d+(?:\.\d+)?/g) ?? []).map(Number)

/** The x and the y of every point a path visits, from its commands. */
const pointsOf = (path: string) => {
  const numbers = numbersOf(path)
  const points: [number, number][] = []
  for (let i = 0; i + 1 < numbers.length; i += 2) {
    points.push([numbers[i] as number, numbers[i + 1] as number])
  }
  return points
}

describe('an import edge path', () => {
  describe('down the page, from the importer’s bottom to the imported node’s top', () => {
    it('runs straight down when the two nodes stand one above the other', () => {
      const { path } = importPath({
        sourceX: 100,
        sourceY: 40,
        targetX: 100,
        targetY: 200,
        clearance: 80,
        side: 1,
        ...down,
      })

      const points = pointsOf(path)
      expect(points[0]).toEqual([100, 40])
      expect(points.at(-1)).toEqual([100, 200])
      // no sideways run: every point is on the line
      expect(new Set(points.map(([x]) => x))).toEqual(new Set([100]))
    })

    it('is ReUI’s smooth step: a 20px first run, a 12px radius and the cross run half way down', () => {
      const { path, labelX, labelY } = importPath({
        sourceX: 100,
        sourceY: 40,
        targetX: 300,
        targetY: 200,
        clearance: 80,
        side: 1,
        ...down,
      })

      // M and L are the straight runs; Q is a corner's rounding. A cubic (C) is a bezier's.
      expect(path).toBe(
        'M100 40L100 60L 100,108Q 100,120 112,120L 288,120Q 300,120 300,132L300 180L300 200',
      )
      // the horizontal run is half way down, and its label point is the middle of it
      expect([labelX, labelY]).toEqual([200, 120])
    })

    it('turns the corners the other way when the importer stands to the right', () => {
      const { path } = importPath({
        sourceX: 300,
        sourceY: 40,
        targetX: 100,
        targetY: 200,
        clearance: 80,
        side: 1,
        ...down,
      })

      expect(path).toBe(
        'M300 40L300 60L 300,108Q 300,120 288,120L 112,120Q 100,120 100,132L100 180L100 200',
      )
    })

    it('rounds less where a run is too short for the full radius', () => {
      // 50px between the nodes: the cross run is 25px down, 5px past the end of the 20px first run, so a
      // corner can only round by half of that
      const { path } = importPath({
        sourceX: 100,
        sourceY: 40,
        targetX: 300,
        targetY: 90,
        clearance: 80,
        side: 1,
        ...down,
      })

      expect(path).toBe(
        'M100 40L100 60L 100,62.5Q 100,65 102.5,65L 297.5,65Q 300,65 300,67.5L300 70L300 90',
      )
    })
  })

  describe('between the up handles', () => {
    // an import whose target lies wholly above its source leaves the source's top and enters the
    // target's bottom, so it never has to swing round the labels between them
    const up = { sourcePosition: Position.Top, targetPosition: Position.Bottom }
    const between = (side: 1 | -1) =>
      importPath({
        sourceX: 100,
        sourceY: 200,
        targetX: 100,
        targetY: 40,
        clearance: 80,
        side,
        ...up,
      })

    it('runs straight up, in a lane beside the middle of the nodes', () => {
      const points = pointsOf(between(1).path)

      expect(points[0]).toEqual([106, 200])
      expect(points.at(-1)).toEqual([106, 40])
      expect(new Set(points.map(([x]) => x))).toEqual(new Set([106]))
    })

    it('keeps ReUI’s corners and first run on a lane that has to cross', () => {
      const { path } = importPath({
        sourceX: 100,
        sourceY: 200,
        targetX: 300,
        targetY: 40,
        clearance: 80,
        side: 1,
        ...up,
      })

      expect(path).toBe(
        'M106 200L106 180L 106,132Q 106,120 118,120L 294,120Q 306,120 306,108L306 60L306 40',
      )
    })

    it('gives the two imports between a pair their own lanes, apart from the one running down', () => {
      const first = pointsOf(between(1).path)[0]
      const second = pointsOf(between(-1).path)[0]

      expect([first?.[0], second?.[0]]).toEqual([106, 94])
      // the one that runs down the other way is on the middle (100), between them
      const [downStart] = pointsOf(
        importPath({
          sourceX: 100,
          sourceY: 40,
          targetX: 100,
          targetY: 200,
          clearance: 80,
          side: 1,
          ...down,
        }).path,
      )
      expect(downStart?.[0]).toBe(100)
    })

    it('puts the label on the lane, halfway', () => {
      const { labelX, labelY } = between(1)

      expect(labelX).toBeCloseTo(106, 5)
      expect(labelY).toBeCloseTo((200 + 40) / 2, 5)
    })
  })

  describe('back up the page from the importer’s bottom to the imported node’s top', () => {
    // a package and what it holds: the target is no lower than the source, so a straight run
    // would cut through every node between them
    const swing = (side: 1 | -1) =>
      importPath({
        sourceX: 100,
        sourceY: 200,
        targetX: 100,
        targetY: 40,
        clearance: 80,
        side,
        ...down,
      })

    it('swings out to its side with right angles and rounded corners, clear of the nodes it passes', () => {
      const { path, labelX, labelY } = swing(1)

      const points = pointsOf(path)
      expect(path).not.toMatch(/C/)
      expect(path).toMatch(/Q/)
      expect(points[0]).toEqual([100, 200])
      expect(points.at(-1)).toEqual([100, 40])
      // the vertical run is the clearance away from the line the nodes are centred on
      expect(Math.max(...points.map(([x]) => x))).toBe(180)
      expect([labelX, labelY]).toEqual([180, 120])
    })

    it('takes ReUI’s radius and first run, with a corner capped at half of the run beside it', () => {
      const { path } = swing(1)

      expect(path).toBe(
        'M100 200L100 210Q 100,220 110,220L168 220Q 180,220 180,208L180 32Q 180,20 168,20L110 20Q 100,20 100,30L100 40',
      )
    })

    it('swings to the other side when asked, so two imports between a pair never share a path', () => {
      const { path, labelX } = swing(-1)

      expect(labelX).toBe(20)
      expect(Math.min(...pointsOf(path).map(([x]) => x))).toBe(20)
    })
  })
})

describe('where the count of a relation sits', () => {
  const middle = { labelX: 100, labelY: 120 }

  it('is beside the line, 8px clear of it, on the right for the side 1', () => {
    expect(labelTransform({ ...middle, side: 1 })).toBe(
      'translate(0, -50%) translate(108px, 120px)',
    )
  })

  it('is on the left for the side -1, its right edge 8px clear of the line', () => {
    expect(labelTransform({ ...middle, side: -1 })).toBe(
      'translate(-100%, -50%) translate(92px, 120px)',
    )
  })

  it('takes the two sides for the two edges of a pair, so their counts never lie one on the other', () => {
    // the edges between two nodes in opposite directions have opposite sides, and their middles
    // are only a lane (6px) apart: a badge on each side of the pair is two badges
    const [right, left] = [1, -1].map((side) =>
      labelTransform({
        labelX: 100 + side * 6,
        labelY: 120,
        side: side === 1 ? 1 : -1,
      }),
    )
    expect(right).toContain('translate(0,')
    expect(left).toContain('translate(-100%,')
  })
})
