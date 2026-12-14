import { describe, expect, it } from 'vitest'
import { anchorLayout, GAP, GROUP_PADDING } from './anchorLayout'
import { clampToFrame } from './clampToFrame'
import {
  at,
  boxesOf,
  boxOf,
  flippedPairs,
  freshOf,
  group,
  inputOf,
  leaf,
  minimumGap,
  pinsOf,
  previousOf,
  sizeOf,
} from './layout.fixtures'
import type {
  FreshLayout,
  LayoutInput,
  LayoutNode,
  LayoutResult,
  Pin,
  Point,
  Size,
} from './types'

describe('anchorLayout: a first layout, and a layout where nothing changed', () => {
  const nodes = [
    leaf('a'),
    leaf('b'),
    group('g'),
    leaf('c', 'g'),
    leaf('d', 'g'),
  ]
  const fresh = freshOf(
    { a: [0, 0], b: [124, 0], g: [0, 64], c: [12, 32], d: [136, 32] },
    { g: [264, 84] },
  )

  it('takes the fresh layout when there is no previous one', () => {
    const result = anchorLayout(inputOf(nodes), fresh)
    expect(result.positions).toEqual(fresh.positions)
    expect(sizeOf(result, 'a')).toEqual({ width: 100, height: 40 })
    expect(sizeOf(result, 'g')).toEqual({ width: 264, height: 84 })
  })

  it('leaves every node where it was when nothing was added or removed', () => {
    const previous = previousOf(
      nodes,
      { a: [500, 500], b: [700, 40], g: [90, 10], c: [20, 40], d: [150, 60] },
      { g: [400, 300] },
    )
    const result = anchorLayout(inputOf(nodes, previous), fresh)
    expect(result.positions).toEqual(previous.positions)
    expect(sizeOf(result, 'g')).toEqual({ width: 400, height: 300 })
  })
})

describe('anchorLayout: removal and groups', () => {
  it('moves no persisting node when a node is removed (S9)', () => {
    const before = [leaf('a'), leaf('b'), leaf('c')]
    const previous = previousOf(before, {
      a: [0, 0],
      b: [124, 0],
      c: [248, 0],
    })
    const result = anchorLayout(
      inputOf([leaf('a'), leaf('c')], previous),
      freshOf({ a: [0, 0], c: [124, 0] }),
    )
    expect(result.positions).toEqual(
      new Map([
        ['a', { x: 0, y: 0 }],
        ['c', { x: 248, y: 0 }],
      ]),
    )
  })

  it('keeps a group as large as it was when a child is removed (S9)', () => {
    const before = [group('g'), leaf('c', 'g'), leaf('d', 'g')]
    const previous = previousOf(
      before,
      { g: [10, 10], c: [12, 32], d: [136, 32] },
      { g: [264, 84] },
    )
    const result = anchorLayout(
      inputOf([group('g'), leaf('c', 'g')], previous),
      freshOf({ g: [0, 0], c: [12, 32] }, { g: [140, 84] }),
    )
    expect(sizeOf(result, 'g')).toEqual({ width: 264, height: 84 })
    expect(at(result, 'c')).toEqual({ x: 12, y: 32 })
  })

  it('takes the fresh size and inner positions of a group that was a leaf', () => {
    const previous = previousOf([leaf('p')], { p: [50, 50] })
    const result = anchorLayout(
      inputOf([group('p'), leaf('c', 'p'), leaf('d', 'p')], previous),
      freshOf({ p: [0, 0], c: [12, 32], d: [136, 32] }, { p: [264, 84] }),
    )
    expect(at(result, 'p')).toEqual({ x: 50, y: 50 })
    expect(sizeOf(result, 'p')).toEqual({ width: 264, height: 84 })
    expect(at(result, 'c')).toEqual({ x: 12, y: 32 })
    expect(at(result, 'd')).toEqual({ x: 136, y: 32 })
  })
})

describe('anchorLayout: a new node', () => {
  it('is put at its offset from the nearest persisting neighbour', () => {
    const previous = previousOf([leaf('a'), leaf('b')], {
      a: [0, 0],
      b: [300, 0],
    })
    const result = anchorLayout(
      inputOf([leaf('a'), leaf('b'), leaf('n')], previous),
      freshOf({ a: [0, 0], b: [124, 0], n: [250, 0] }),
    )
    // n is nearest to b in the fresh layout (126 px against 250), and 126 px right of it there
    expect(at(result, 'n')).toEqual({ x: 426, y: 0 })
  })

  it('breaks a tie between two neighbours by id in code units', () => {
    // 'B' < 'a' in code units; localeCompare would put 'a' first
    const nodes = [leaf('a'), leaf('B'), leaf('n')]
    const previous = previousOf(nodes.slice(0, 2), {
      a: [0, 0],
      B: [1000, 0],
    })
    const result = anchorLayout(
      inputOf(nodes, previous),
      freshOf({ a: [0, 0], B: [200, 0], n: [100, 100] }),
    )
    expect(at(result, 'n')).toEqual({ x: 900, y: 100 })
  })

  it('slides down past a kept node it would overlap', () => {
    const previous = previousOf([leaf('a')], { a: [0, 0] })
    const result = anchorLayout(
      inputOf([leaf('a'), leaf('n')], previous),
      freshOf({ a: [0, 0], n: [10, 0] }),
    )
    expect(at(result, 'n')).toEqual({ x: 10, y: 64 })
  })

  it('slides past a column of boxes, none more than 24 px apart', () => {
    const column = ['k0', 'k1', 'k2', 'k3', 'k4'].map((id) => leaf(id))
    const spots = Object.fromEntries(
      column.map((node, row): [string, [number, number]] => [
        node.id,
        [0, 60 * row],
      ]),
    )
    const previous = previousOf(column, spots)
    const result = anchorLayout(
      inputOf([...column, leaf('n')], previous),
      freshOf({ ...spots, n: [0, 0] }),
    )
    // the last box ends at 240 + 40 = 280
    expect(at(result, 'n')).toEqual({ x: 0, y: 304 })
  })

  it('places several new nodes in id order, each clear of the ones before', () => {
    // 'Z' < 'a' in code units, so Z takes the spot and a slides below it
    const previous = previousOf([leaf('k')], { k: [0, 0] })
    const result = anchorLayout(
      inputOf([leaf('k'), leaf('a'), leaf('Z')], previous),
      freshOf({ k: [0, 0], a: [150, 0], Z: [150, 0] }),
    )
    expect(at(result, 'Z')).toEqual({ x: 150, y: 0 })
    expect(at(result, 'a')).toEqual({ x: 150, y: 64 })
  })

  it('is new when its id moves to another parent', () => {
    const before = [group('p1'), leaf('m', 'p1'), group('p2'), leaf('n', 'p2')]
    const previous = previousOf(
      before,
      { p1: [0, 0], m: [12, 32], p2: [400, 0], n: [12, 32] },
      { p1: [124, 84], p2: [124, 84] },
    )
    const after = [group('p1'), group('p2'), leaf('n', 'p2'), leaf('m', 'p2')]
    const result = anchorLayout(
      inputOf(after, previous),
      freshOf(
        { p1: [0, 0], p2: [400, 0], n: [12, 32], m: [150, 32] },
        { p1: [124, 84], p2: [262, 84] },
      ),
    )
    expect(at(result, 'm')).toEqual({ x: 150, y: 32 })
  })

  it('keeps a new child inside its group, below the label and clear of the others', () => {
    const before = [group('g'), leaf('c', 'g')]
    const previous = previousOf(
      before,
      { g: [0, 0], c: [12, 32] },
      { g: [124, 84] },
    )
    const result = anchorLayout(
      inputOf([...before, leaf('n', 'g')], previous),
      freshOf({ g: [0, 0], c: [150, 32], n: [12, 32] }, { g: [262, 84] }),
    )
    // its offset from c would put it at x = -126; it is held at the left padding and slid below c
    expect(at(result, 'n')).toEqual({ x: 12, y: 96 })
  })

  it('brings a new group along with the fresh positions of its children', () => {
    const previous = previousOf([leaf('a')], { a: [0, 0] })
    const result = anchorLayout(
      inputOf([leaf('a'), group('g'), leaf('c', 'g')], previous),
      freshOf({ a: [0, 0], g: [124, 0], c: [12, 32] }, { g: [124, 84] }),
    )
    expect(at(result, 'g')).toEqual({ x: 124, y: 0 })
    expect(at(result, 'c')).toEqual({ x: 12, y: 32 })
    expect(sizeOf(result, 'g')).toEqual({ width: 124, height: 84 })
  })
})

describe('anchorLayout: growth', () => {
  const opens = (id: string) => [
    group(id),
    leaf(`${id}1`, id),
    leaf(`${id}2`, id),
  ]

  it('moves what lies right of or below a group that opens by one vector, and nothing else (S2, S3)', () => {
    const before = ['A', 'R', 'D', 'RD', 'U', 'X', 'L'].map((id) => leaf(id))
    const previous = previousOf(before, {
      A: [0, 0],
      R: [200, 0],
      D: [0, 100],
      RD: [200, 100],
      U: [200, -100],
      X: [0, -100],
      L: [-200, 0],
    })
    const after = [...opens('A'), ...before.slice(1)]
    const result = anchorLayout(
      inputOf(after, previous),
      freshOf({ A: [0, 0], A1: [12, 32], A2: [160, 32] }, { A: [300, 150] }),
    )
    expect(at(result, 'A')).toEqual({ x: 0, y: 0 })
    expect(sizeOf(result, 'A')).toEqual({ width: 300, height: 150 })
    // the opened group grew by (200, 110)
    expect(at(result, 'R')).toEqual({ x: 400, y: 0 })
    expect(at(result, 'D')).toEqual({ x: 0, y: 210 })
    expect(at(result, 'RD')).toEqual({ x: 400, y: 210 })
    expect(at(result, 'U')).toEqual({ x: 400, y: -100 })
    expect(at(result, 'X')).toEqual({ x: 0, y: -100 })
    expect(at(result, 'L')).toEqual({ x: -200, y: 0 })
  })

  it('moves a node by the sum of every grown sibling it lies right of or below (S3)', () => {
    const before = ['A', 'B', 'C', 'E'].map((id) => leaf(id))
    const previous = previousOf(before, {
      A: [0, 0],
      B: [300, 0],
      C: [700, 0],
      E: [0, 300],
    })
    const ids = ['A', 'B', 'C', 'E']
    const result = anchorLayout(
      inputOf([...opens('A'), ...opens('B'), leaf('C'), leaf('E')], previous),
      freshOf(
        {
          A: [0, 0],
          B: [0, 0],
          A1: [12, 32],
          A2: [160, 32],
          B1: [12, 32],
          B2: [140, 32],
        },
        { A: [300, 150], B: [250, 90] },
      ),
    )
    // A grew by (200, 110), B by (150, 50)
    expect(at(result, 'A')).toEqual({ x: 0, y: 0 })
    expect(at(result, 'B')).toEqual({ x: 500, y: 0 })
    expect(at(result, 'C')).toEqual({ x: 1050, y: 0 })
    expect(at(result, 'E')).toEqual({ x: 0, y: 460 })
    expect(flippedPairs(boxesOf(previous, ids), boxesOf(result, ids))).toEqual(
      [],
    )
    expect(minimumGap(boxesOf(result, ids))).toBeGreaterThanOrEqual(24)
  })

  it('moves siblings only along the axis a group grew on', () => {
    const before = [leaf('P', null, 300, 40), leaf('Q'), leaf('S')]
    const previous = previousOf(before, { P: [0, 0], Q: [400, 0], S: [0, 100] })
    const result = anchorLayout(
      inputOf([...opens('P'), leaf('Q'), leaf('S')], previous),
      freshOf({ P: [0, 0], P1: [12, 32], P2: [100, 32] }, { P: [200, 84] }),
    )
    // narrower than the leaf it was, taller by 44
    expect(at(result, 'Q')).toEqual({ x: 400, y: 0 })
    expect(at(result, 'S')).toEqual({ x: 0, y: 144 })
  })

  it('grows a group a new child does not fit in, and moves its siblings, not its children (S6)', () => {
    const before = [group('g'), leaf('c', 'g'), leaf('r'), leaf('b')]
    const previous = previousOf(
      before,
      { g: [0, 0], c: [12, 32], r: [200, 0], b: [0, 150] },
      { g: [124, 84] },
    )
    const result = anchorLayout(
      inputOf([...before, leaf('n', 'g')], previous),
      freshOf(
        { g: [0, 0], c: [12, 32], n: [136, 32], r: [0, 0], b: [0, 0] },
        { g: [248, 84] },
      ),
    )
    expect(at(result, 'c')).toEqual({ x: 12, y: 32 })
    expect(at(result, 'n')).toEqual({ x: 136, y: 32 })
    expect(sizeOf(result, 'g')).toEqual({ width: 248, height: 84 })
    expect(at(result, 'r')).toEqual({ x: 324, y: 0 })
    expect(at(result, 'b')).toEqual({ x: 0, y: 150 })
  })

  it('grows a group downward when a new child slides below the others', () => {
    const before = [group('g'), leaf('c', 'g'), leaf('b')]
    const previous = previousOf(
      before,
      { g: [0, 0], c: [12, 32], b: [0, 150] },
      { g: [124, 84] },
    )
    const result = anchorLayout(
      inputOf([...before, leaf('n', 'g')], previous),
      freshOf(
        { g: [0, 0], c: [12, 32], n: [12, 32], b: [0, 0] },
        { g: [124, 148] },
      ),
    )
    expect(at(result, 'n')).toEqual({ x: 12, y: 96 })
    expect(sizeOf(result, 'g')).toEqual({ width: 124, height: 148 })
    expect(at(result, 'b')).toEqual({ x: 0, y: 214 })
  })

  it('grows an inner group, then the outer one, then the outer one’s siblings (nested, S3 to S5)', () => {
    const before = [
      group('O'),
      group('I', 'O'),
      leaf('m1', 'I'),
      leaf('J', 'O'),
      leaf('K', 'O'),
      leaf('R'),
      leaf('B'),
    ]
    const previous = previousOf(
      before,
      {
        O: [0, 0],
        I: [12, 32],
        m1: [12, 32],
        J: [200, 32],
        K: [12, 160],
        R: [400, 0],
        B: [0, 300],
      },
      { O: [300, 212], I: [150, 100] },
    )
    const result = anchorLayout(
      inputOf([...before, leaf('m2', 'I')], previous),
      freshOf(
        { O: [0, 0], I: [12, 32], m1: [12, 32], m2: [136, 32], R: [0, 0] },
        { O: [300, 212], I: [248, 84] },
      ),
    )
    // m2 does not fit in I: I grows from 150 to 248 wide, so J (right of it) moves by 98
    expect(at(result, 'm1')).toEqual({ x: 12, y: 32 })
    expect(at(result, 'm2')).toEqual({ x: 136, y: 32 })
    expect(sizeOf(result, 'I')).toEqual({ width: 248, height: 100 })
    expect(at(result, 'J')).toEqual({ x: 298, y: 32 })
    expect(at(result, 'K')).toEqual({ x: 12, y: 160 })
    // J now ends at 398, so O grows from 300 to 410 wide, and R (right of it) moves by 110
    expect(sizeOf(result, 'O')).toEqual({ width: 410, height: 212 })
    expect(at(result, 'R')).toEqual({ x: 510, y: 0 })
    expect(at(result, 'B')).toEqual({ x: 0, y: 300 })
    const inside = ['I', 'J', 'K']
    expect(
      flippedPairs(boxesOf(previous, inside), boxesOf(result, inside)),
    ).toEqual([])
    expect(minimumGap(boxesOf(result, inside))).toBeGreaterThanOrEqual(24)
  })

  it('moves what lies right of a leaf that is drawn larger than before', () => {
    const previous = previousOf([leaf('A'), leaf('R')], {
      A: [0, 0],
      R: [200, 0],
    })
    const result = anchorLayout(
      inputOf([leaf('A', null, 160), leaf('R')], previous),
      freshOf({ A: [0, 0], R: [200, 0] }),
    )
    expect(at(result, 'R')).toEqual({ x: 260, y: 0 })
  })
})

describe('anchorLayout: collapse', () => {
  // Four packages: A and B in a row with R to their right, D below A.
  const closed = ['A', 'B', 'R', 'D'].map((id) => leaf(id))
  const start = previousOf(closed, {
    A: [0, 0],
    B: [200, 0],
    R: [400, 0],
    D: [0, 100],
  })

  /** Opens A (a 300 x 150 group: it grows by 200 x 110) or B (250 x 90: by 150 x 50). */
  function open(previous: LayoutResult, which: 'A' | 'B', rest: LayoutNode[]) {
    const members = [
      group(which),
      leaf(`${which}1`, which),
      leaf(`${which}2`, which),
    ]
    return anchorLayout(
      inputOf([...members, ...rest], previous),
      freshOf(
        { A1: [12, 32], A2: [160, 32], B1: [12, 32], B2: [138, 32] },
        { A: [300, 150], B: [250, 90] },
      ),
    )
  }

  function collapse(previous: LayoutResult, nodes: LayoutNode[]) {
    return anchorLayout(inputOf(nodes, previous), freshOf({}))
  }

  const only = (...ids: string[]) => closed.filter((n) => ids.includes(n.id))

  it('restores every position exactly when a group collapses right after it opened (S8)', () => {
    const opened = open(start, 'A', only('B', 'R', 'D'))
    expect(at(opened, 'B')).toEqual({ x: 400, y: 0 })
    const collapsed = collapse(opened, closed)
    for (const id of ['A', 'B', 'R', 'D'])
      expect(at(collapsed, id)).toEqual(at(start, id))
    expect(sizeOf(collapsed, 'A')).toEqual({ width: 100, height: 40 })
  })

  it('keeps order and spacing when a group collapses after a fresh layout (S4, S5, S8)', () => {
    // A Re-layout opened A and B in one go: nobody expanded them, so there is nothing to undo.
    const nodes = [group('A'), group('B'), leaf('R'), leaf('D')]
    const laidOut = previousOf(
      [...nodes, leaf('A1', 'A'), leaf('B1', 'B')],
      {
        A: [0, 0],
        B: [400, 0],
        R: [800, 0],
        D: [0, 250],
        A1: [12, 32],
        B1: [12, 32],
      },
      { A: [300, 150], B: [250, 90] },
    )
    const ids = ['A', 'B', 'R', 'D']
    const collapsed = collapse(laidOut, [
      leaf('A'),
      group('B'),
      leaf('B1', 'B'),
      leaf('R'),
      leaf('D'),
    ])
    // A keeps its top-left and nothing else moves
    expect(at(collapsed, 'A')).toEqual({ x: 0, y: 0 })
    for (const id of ['B', 'R', 'D'])
      expect(at(collapsed, id)).toEqual(at(laidOut, id))
    expect(
      flippedPairs(boxesOf(laidOut, ids), boxesOf(collapsed, ids)),
    ).toEqual([])
    expect(minimumGap(boxesOf(collapsed, ids))).toBeGreaterThanOrEqual(24)
  })

  it('keeps a group’s footprint when an expansion after it moved the same nodes', () => {
    const afterA = open(start, 'A', only('B', 'R', 'D'))
    const afterB = open(afterA, 'B', [
      group('A'),
      leaf('A1', 'A'),
      leaf('A2', 'A'),
      ...only('R', 'D'),
    ])
    expect(at(afterB, 'R')).toEqual({ x: 750, y: 0 })
    const collapsed = collapse(afterB, [
      leaf('A'),
      group('B'),
      leaf('B1', 'B'),
      leaf('B2', 'B'),
      ...only('R', 'D'),
    ])
    expect(at(collapsed, 'A')).toEqual({ x: 0, y: 0 })
    for (const id of ['B', 'R', 'D'])
      expect(at(collapsed, id)).toEqual(at(afterB, id))
  })

  it('restores every position exactly when the expansions are undone in reverse order', () => {
    const afterA = open(start, 'A', only('B', 'R', 'D'))
    const afterB = open(afterA, 'B', [
      group('A'),
      leaf('A1', 'A'),
      leaf('A2', 'A'),
      ...only('R', 'D'),
    ])
    const closedB = collapse(afterB, [
      group('A'),
      leaf('A1', 'A'),
      leaf('A2', 'A'),
      ...only('B', 'R', 'D'),
    ])
    expect(at(closedB, 'R')).toEqual({ x: 600, y: 0 })
    const closedA = collapse(closedB, closed)
    for (const id of ['A', 'B', 'R', 'D'])
      expect(at(closedA, id)).toEqual(at(start, id))
  })

  it('undoes the later expansion first when two groups collapse in one update', () => {
    const afterA = open(start, 'A', only('B', 'R', 'D'))
    const afterB = open(afterA, 'B', [
      group('A'),
      leaf('A1', 'A'),
      leaf('A2', 'A'),
      ...only('R', 'D'),
    ])
    const collapsed = collapse(afterB, closed)
    for (const id of ['A', 'B', 'R', 'D'])
      expect(at(collapsed, id)).toEqual(at(start, id))
  })

  it('still undoes an expansion after an unrelated update', () => {
    const afterA = open(start, 'A', only('B', 'R', 'D'))
    const withZ = anchorLayout(
      inputOf(
        [
          group('A'),
          leaf('A1', 'A'),
          leaf('A2', 'A'),
          ...only('B', 'R', 'D'),
          leaf('Z'),
        ],
        afterA,
      ),
      freshOf({
        A: [0, 0],
        B: [124, 0],
        R: [248, 0],
        D: [0, 100],
        Z: [900, 0],
      }),
    )
    expect(at(withZ, 'Z')).toEqual({ x: 1252, y: 0 })
    const collapsed = collapse(withZ, [...closed, leaf('Z')])
    for (const id of ['A', 'B', 'R', 'D'])
      expect(at(collapsed, id)).toEqual(at(start, id))
    expect(at(collapsed, 'Z')).toEqual({ x: 1252, y: 0 })
  })

  it('keeps the footprint when a node the expansion moved has been removed', () => {
    const afterA = open(start, 'A', only('B', 'R', 'D'))
    const collapsed = collapse(afterA, [leaf('A'), ...only('B', 'R')])
    expect(at(collapsed, 'B')).toEqual({ x: 400, y: 0 })
    expect(at(collapsed, 'R')).toEqual({ x: 600, y: 0 })
  })

  it('keeps the footprint when undoing would leave a sibling too close', () => {
    // A is drawn 300 wide once collapsed: B back at 200 would sit inside it
    const afterA = open(start, 'A', only('B', 'R', 'D'))
    const collapsed = collapse(afterA, [
      leaf('A', null, 300),
      ...only('B', 'R', 'D'),
    ])
    expect(at(collapsed, 'B')).toEqual({ x: 400, y: 0 })
    expect(at(collapsed, 'R')).toEqual({ x: 600, y: 0 })
  })

  it('moves the siblings of a group that collapses into a node wider than it was', () => {
    const afterA = open(start, 'A', only('B', 'R', 'D'))
    const collapsed = collapse(afterA, [
      leaf('A', null, 360),
      ...only('B', 'R', 'D'),
    ])
    // 60 wider than the 300 the group had: what lay right of it moves by 60
    expect(at(collapsed, 'B')).toEqual({ x: 460, y: 0 })
    expect(at(collapsed, 'R')).toEqual({ x: 660, y: 0 })
    expect(at(collapsed, 'D')).toEqual({ x: 0, y: 210 })
  })

  it('applies a collapse first, and grows from its result, when one group closes and another opens in one update', () => {
    const afterA = open(start, 'A', only('B', 'R', 'D'))
    const next = anchorLayout(
      inputOf(
        [
          leaf('A'),
          group('B'),
          leaf('B1', 'B'),
          leaf('B2', 'B'),
          ...only('R', 'D'),
        ],
        afterA,
      ),
      freshOf({ B1: [12, 32], B2: [138, 32] }, { B: [250, 90] }),
    )
    // A's collapse put B back at 200 and R, D where they were; then B grew by (150, 50)
    expect(at(next, 'A')).toEqual({ x: 0, y: 0 })
    expect(at(next, 'B')).toEqual({ x: 200, y: 0 })
    expect(sizeOf(next, 'B')).toEqual({ width: 250, height: 90 })
    expect(at(next, 'R')).toEqual({ x: 550, y: 0 })
    expect(at(next, 'D')).toEqual({ x: 0, y: 150 })

    // closing B afterwards restores the start
    const closedB = collapse(next, closed)
    for (const id of ['A', 'B', 'R', 'D'])
      expect(at(closedB, id)).toEqual(at(start, id))
  })
})

describe('anchorLayout: a group whose children are all replaced', () => {
  it('keeps the size it had when it was open', () => {
    const before = [group('g'), leaf('c', 'g'), leaf('d', 'g'), leaf('s')]
    const previous = previousOf(
      before,
      { g: [0, 0], c: [12, 32], d: [136, 32], s: [0, 350] },
      { g: [400, 300] },
    )
    const result = anchorLayout(
      inputOf([group('g'), leaf('e', 'g'), leaf('s')], previous),
      freshOf({ g: [0, 0], e: [12, 32], s: [0, 100] }, { g: [124, 84] }),
    )
    expect(at(result, 'e')).toEqual({ x: 12, y: 32 })
    expect(sizeOf(result, 'g')).toEqual({ width: 400, height: 300 })
    expect(at(result, 's')).toEqual({ x: 0, y: 350 })
  })
})

describe('anchorLayout: collapse inside an open group', () => {
  // Folder F holds package P (closed) and Q; R lies right of F at the top level.
  const closed = [group('F'), leaf('P', 'F'), leaf('Q', 'F'), leaf('R')]
  const start = previousOf(
    closed,
    { F: [0, 0], P: [12, 32], Q: [136, 32], R: [300, 0] },
    { F: [248, 84] },
  )
  const openP = [
    group('F'),
    group('P', 'F'),
    leaf('p1', 'P'),
    leaf('p2', 'P'),
    leaf('Q', 'F'),
    leaf('R'),
  ]
  const freshP = freshOf({ p1: [12, 32], p2: [160, 32] }, { P: [300, 150] })
  const noFresh = freshOf({})

  it('restores every position and the folder’s size when a package inside it closes right after opening (S8)', () => {
    const opened = anchorLayout(inputOf(openP, start), freshP)
    // P grew by (200, 110): Q moved by 200, F grew to hold it, and R moved with F
    expect(at(opened, 'Q')).toEqual({ x: 336, y: 32 })
    expect(sizeOf(opened, 'F')).toEqual({ width: 448, height: 194 })
    expect(at(opened, 'R')).toEqual({ x: 500, y: 0 })

    const collapsed = anchorLayout(inputOf(closed, opened), noFresh)
    for (const id of ['F', 'P', 'Q', 'R'])
      expect(at(collapsed, id)).toEqual(at(start, id))
    expect(sizeOf(collapsed, 'F')).toEqual({ width: 248, height: 84 })
    expect(sizeOf(collapsed, 'P')).toEqual({ width: 100, height: 40 })
  })

  it('restores the size and shifts of every ancestor, innermost first, when the group is nested deeper', () => {
    const deepClosed = [
      group('G'),
      group('F', 'G'),
      leaf('P', 'F'),
      leaf('Q', 'F'),
      leaf('R'),
    ]
    const deepStart = previousOf(
      deepClosed,
      { G: [0, 0], F: [12, 32], P: [12, 32], Q: [136, 32], R: [320, 0] },
      { G: [272, 128], F: [248, 84] },
    )
    const opened = anchorLayout(
      inputOf(
        [
          group('G'),
          group('F', 'G'),
          group('P', 'F'),
          leaf('p1', 'P'),
          leaf('p2', 'P'),
          leaf('Q', 'F'),
          leaf('R'),
        ],
        deepStart,
      ),
      freshP,
    )
    expect(sizeOf(opened, 'G')).toEqual({ width: 472, height: 238 })
    expect(at(opened, 'R')).toEqual({ x: 520, y: 0 })

    const collapsed = anchorLayout(inputOf(deepClosed, opened), noFresh)
    for (const id of ['G', 'F', 'P', 'Q', 'R'])
      expect(at(collapsed, id)).toEqual(at(deepStart, id))
    expect(sizeOf(collapsed, 'F')).toEqual({ width: 248, height: 84 })
    expect(sizeOf(collapsed, 'G')).toEqual({ width: 272, height: 128 })
  })

  it('keeps the folder as large as it was when its neighbour has moved since', () => {
    const opened = anchorLayout(inputOf(openP, start), freshP)
    const moved = {
      ...opened,
      positions: new Map(opened.positions).set('R', { x: 510, y: 0 }),
    }
    const collapsed = anchorLayout(inputOf(closed, moved), noFresh)
    // the package's own undo holds, the folder's does not
    expect(at(collapsed, 'Q')).toEqual({ x: 136, y: 32 })
    expect(sizeOf(collapsed, 'F')).toEqual({ width: 448, height: 194 })
    expect(at(collapsed, 'R')).toEqual({ x: 510, y: 0 })
  })

  it('keeps the folder as large as it was when it has grown since', () => {
    const opened = anchorLayout(inputOf(openP, start), freshP)
    // a module is added below the open package: the folder grows to 448 x 258
    const withZ = anchorLayout(
      inputOf([...openP, leaf('Z', 'F')], opened),
      freshOf({ P: [12, 32], Q: [336, 32], Z: [12, 206] }),
    )
    expect(sizeOf(withZ, 'F')).toEqual({ width: 448, height: 258 })

    const collapsed = anchorLayout(
      inputOf([...closed, leaf('Z', 'F')], withZ),
      noFresh,
    )
    expect(at(collapsed, 'Q')).toEqual({ x: 136, y: 32 })
    expect(sizeOf(collapsed, 'F')).toEqual({ width: 448, height: 258 })
    expect(at(collapsed, 'R')).toEqual({ x: 500, y: 0 })
  })

  describe('with two packages in the folder', () => {
    // P1 and P2 side by side in F; P1 opens (F grows to 448 x 194), then P2 opens (to 598 x 194).
    const pair = [group('F'), leaf('P1', 'F'), leaf('P2', 'F'), leaf('R')]
    const pairStart = previousOf(
      pair,
      { F: [0, 0], P1: [12, 32], P2: [136, 32], R: [300, 0] },
      { F: [248, 84] },
    )
    const openP1 = [
      group('F'),
      group('P1', 'F'),
      leaf('a1', 'P1'),
      leaf('a2', 'P1'),
      leaf('P2', 'F'),
      leaf('R'),
    ]
    const openBoth = [
      group('F'),
      group('P1', 'F'),
      leaf('a1', 'P1'),
      leaf('a2', 'P1'),
      group('P2', 'F'),
      leaf('b1', 'P2'),
      leaf('b2', 'P2'),
      leaf('R'),
    ]
    const afterP1 = anchorLayout(
      inputOf(openP1, pairStart),
      freshOf({ a1: [12, 32], a2: [160, 32] }, { P1: [300, 150] }),
    )
    const afterBoth = anchorLayout(
      inputOf(openBoth, afterP1),
      freshOf({ b1: [12, 32], b2: [138, 32] }, { P2: [250, 90] }),
    )

    it('opens both, one growing the folder after the other', () => {
      expect(sizeOf(afterP1, 'F')).toEqual({ width: 448, height: 194 })
      expect(sizeOf(afterBoth, 'F')).toEqual({ width: 598, height: 194 })
      expect(at(afterBoth, 'R')).toEqual({ x: 650, y: 0 })
    })

    it('restores the folder through every expansion inside it, the later first, when they close together', () => {
      const collapsed = anchorLayout(inputOf(pair, afterBoth), freshOf({}))
      for (const id of ['F', 'P1', 'P2', 'R'])
        expect(at(collapsed, id)).toEqual(at(pairStart, id))
      expect(sizeOf(collapsed, 'F')).toEqual({ width: 248, height: 84 })
    })

    it('keeps the folder as large as the later expansion left it when only the earlier package closes', () => {
      const collapsed = anchorLayout(
        inputOf(
          [
            group('F'),
            leaf('P1', 'F'),
            group('P2', 'F'),
            leaf('b1', 'P2'),
            leaf('b2', 'P2'),
            leaf('R'),
          ],
          afterBoth,
        ),
        freshOf({}),
      )
      expect(sizeOf(collapsed, 'F')).toEqual({ width: 598, height: 194 })
      expect(at(collapsed, 'R')).toEqual({ x: 650, y: 0 })
    })
  })

  it('keeps the folder as large as it is when it grew since, though what grew it has gone', () => {
    const opened = anchorLayout(inputOf(openP, start), freshP)
    const withZ = anchorLayout(
      inputOf([...openP, leaf('Z', 'F')], opened),
      freshOf({ P: [12, 32], Q: [336, 32], Z: [12, 206] }),
    )
    // Z leaves: the folder does not shrink (it never does but by a collapse, or by giving back a
    // drag growth, which this one is not)
    const withoutZ = anchorLayout(inputOf(openP, withZ), noFresh)
    expect(sizeOf(withoutZ, 'F')).toEqual({ width: 448, height: 258 })

    const collapsed = anchorLayout(inputOf(closed, withoutZ), noFresh)
    // what the package's expansion moved is put back, but the folder is no longer the size that
    // expansion left it, so it is not
    expect(at(collapsed, 'Q')).toEqual({ x: 136, y: 32 })
    expect(sizeOf(collapsed, 'F')).toEqual({ width: 448, height: 258 })
    expect(at(collapsed, 'R')).toEqual({ x: 500, y: 0 })
  })

  it('keeps the folder large enough for a child added since', () => {
    const opened = anchorLayout(inputOf(openP, start), freshP)
    // Z lands in the folder's spare room, so the folder does not grow...
    const withZ = anchorLayout(
      inputOf([...openP, leaf('Z', 'F')], opened),
      freshOf({ P: [12, 32], Q: [336, 32], Z: [336, 100] }),
    )
    expect(at(withZ, 'Z')).toEqual({ x: 336, y: 100 })
    expect(sizeOf(withZ, 'F')).toEqual({ width: 448, height: 194 })

    // ...but the folder cannot shrink to 248 x 84 around it
    const collapsed = anchorLayout(
      inputOf([...closed, leaf('Z', 'F')], withZ),
      noFresh,
    )
    expect(sizeOf(collapsed, 'F')).toEqual({ width: 448, height: 194 })
    expect(at(collapsed, 'Z')).toEqual({ x: 336, y: 100 })
    expect(at(collapsed, 'R')).toEqual({ x: 500, y: 0 })
  })
})

describe('anchorLayout: inputs', () => {
  it('gives the same positions however the nodes are ordered (S1)', () => {
    const nodes = [
      group('g'),
      leaf('c', 'g'),
      leaf('n', 'g'),
      leaf('a'),
      leaf('B'),
      leaf('z'),
    ]
    const previous = previousOf(
      nodes.filter((node) => node.id !== 'n' && node.id !== 'z'),
      { g: [0, 0], c: [12, 32], a: [300, 0], B: [300, 100] },
      { g: [124, 84] },
    )
    const fresh = freshOf(
      {
        g: [0, 0],
        c: [12, 32],
        n: [12, 32],
        a: [300, 0],
        B: [300, 100],
        z: [300, 50],
      },
      { g: [124, 148] },
    )
    const result = anchorLayout(inputOf(nodes, previous), fresh)
    const reversed = anchorLayout(
      inputOf([...nodes].reverse(), previous),
      fresh,
    )
    expect(reversed.positions).toEqual(result.positions)
    expect(reversed.sizes).toEqual(result.sizes)
  })

  it('without a memory keeps every persisting node in place and sizes groups to hold their children', () => {
    const nodes = [
      leaf('A'),
      leaf('R'),
      group('g'),
      leaf('c', 'g'),
      leaf('n', 'g'),
    ]
    const result = anchorLayout(
      {
        nodes,
        edges: [],
        previous: new Map([
          ['A', { x: 0, y: 0 }],
          ['R', { x: 200, y: 0 }],
          ['g', { x: 0, y: 100 }],
          ['c', { x: 12, y: 32 }],
        ]),
      },
      freshOf({ c: [12, 32], n: [136, 32] }),
    )
    expect(at(result, 'R')).toEqual({ x: 200, y: 0 })
    expect(at(result, 'n')).toEqual({ x: 136, y: 32 })
    expect(sizeOf(result, 'g')).toEqual({ width: 248, height: 84 })
  })

  it('returns a memory that a caller changing the result’s sizes cannot reach', () => {
    const result = anchorLayout(inputOf([leaf('a')]), freshOf({ a: [0, 0] }))
    result.sizes.set('a', { width: 1, height: 1 })
    expect(result.memory.sizes.get('a')).toEqual({ width: 100, height: 40 })
  })

  it('lays out a group that holds nothing as a leaf of its own size', () => {
    const result = anchorLayout(
      inputOf([{ ...group('empty'), width: 80, height: 30 }]),
      freshOf({ empty: [0, 0] }),
    )
    expect(sizeOf(result, 'empty')).toEqual({ width: 80, height: 30 })
  })
})

describe('anchorLayout: pins', () => {
  it('keeps a pinned node at its pin when a sibling group opens (P1, P3)', () => {
    // A opens to 300 x 150 (it grows by 200 x 110); R lies right of it, D below, RD both
    const before = ['A', 'R', 'D', 'RD'].map((id) => leaf(id))
    const previous = previousOf(before, {
      A: [0, 0],
      R: [200, 0],
      D: [0, 100],
      RD: [200, 100],
    })
    const pins = pinsOf({ A: [null, 0, 0], R: [null, 200, 0] })
    const result = anchorLayout(
      inputOf(
        [group('A'), leaf('A1', 'A'), leaf('A2', 'A'), ...before.slice(1)],
        previous,
        [],
        pins,
      ),
      freshOf({ A: [0, 0], A1: [12, 32], A2: [160, 32] }, { A: [300, 150] }),
    )
    // R is pinned: the growth leaves it where it was put, over the opened group
    expect(at(result, 'R')).toEqual({ x: 200, y: 0 })
    // A is pinned too, and still moves its unpinned siblings by the S3 rule
    expect(at(result, 'A')).toEqual({ x: 0, y: 0 })
    expect(at(result, 'D')).toEqual({ x: 0, y: 210 })
    expect(at(result, 'RD')).toEqual({ x: 400, y: 210 })
  })

  it('puts a pinned node back at its pin when it returns after being hidden (P2)', () => {
    // c was hidden by a filter: the last layout has only a and b
    const previous = previousOf([leaf('a'), leaf('b')], {
      a: [0, 0],
      b: [124, 0],
    })
    const result = anchorLayout(
      inputOf(
        [leaf('a'), leaf('b'), leaf('c')],
        previous,
        [],
        pinsOf({ c: [null, 500, 300] }),
      ),
      freshOf({ a: [0, 0], b: [124, 0], c: [248, 0] }),
    )
    expect(at(result, 'c')).toEqual({ x: 500, y: 300 })
    expect(at(result, 'a')).toEqual({ x: 0, y: 0 })
    expect(at(result, 'b')).toEqual({ x: 124, y: 0 })
  })

  it('keeps a pinned node at its pin through a collapse that would have moved it (P4)', () => {
    // A opens and moves B, R and D; the user then pins B where the expansion left it
    const closed = ['A', 'B', 'R', 'D'].map((id) => leaf(id))
    const start = previousOf(closed, {
      A: [0, 0],
      B: [200, 0],
      R: [400, 0],
      D: [0, 100],
    })
    const opened = anchorLayout(
      inputOf(
        [group('A'), leaf('A1', 'A'), leaf('A2', 'A'), ...closed.slice(1)],
        start,
      ),
      freshOf({ A1: [12, 32], A2: [160, 32] }, { A: [300, 150] }),
    )
    expect(at(opened, 'B')).toEqual({ x: 400, y: 0 })
    const pins = pinsOf({ B: [null, 400, 0] })

    const collapsed = anchorLayout(
      inputOf(closed, opened, [], pins),
      freshOf({}),
    )
    // the undo would move B: it is not taken, so A's level keeps its footprint
    expect(at(collapsed, 'B')).toEqual({ x: 400, y: 0 })
    expect(at(collapsed, 'R')).toEqual({ x: 600, y: 0 })
    expect(at(collapsed, 'D')).toEqual({ x: 0, y: 210 })
    expect(at(collapsed, 'A')).toEqual({ x: 0, y: 0 })
  })

  it('keeps a folder as large as it is when giving its growth back would move a pinned node (P4)', () => {
    // P opens inside folder F: Q moves right, F grows, and R (right of F) moves with it
    const closed = [group('F'), leaf('P', 'F'), leaf('Q', 'F'), leaf('R')]
    const start = previousOf(
      closed,
      { F: [0, 0], P: [12, 32], Q: [136, 32], R: [300, 0] },
      { F: [248, 84] },
    )
    const opened = anchorLayout(
      inputOf(
        [
          group('F'),
          group('P', 'F'),
          leaf('p1', 'P'),
          leaf('p2', 'P'),
          leaf('Q', 'F'),
          leaf('R'),
        ],
        start,
      ),
      freshOf({ p1: [12, 32], p2: [160, 32] }, { P: [300, 150] }),
    )
    expect(at(opened, 'R')).toEqual({ x: 500, y: 0 })

    const collapsed = anchorLayout(
      inputOf(closed, opened, [], pinsOf({ R: [null, 500, 0] })),
      freshOf({}),
    )
    // the package's own undo holds (Q is not pinned); the folder's would move R, so it is not taken
    expect(at(collapsed, 'Q')).toEqual({ x: 136, y: 32 })
    expect(sizeOf(collapsed, 'F')).toEqual({ width: 448, height: 194 })
    expect(at(collapsed, 'R')).toEqual({ x: 500, y: 0 })
  })

  it('slides a new node clear of a pinned node (P5)', () => {
    // p comes back at its pin, where the fresh layout would put the new node n
    const previous = previousOf([leaf('a')], { a: [0, 0] })
    const result = anchorLayout(
      inputOf(
        [leaf('a'), leaf('p'), leaf('n')],
        previous,
        [],
        pinsOf({ p: [null, 150, 0] }),
      ),
      freshOf({ a: [0, 0], p: [500, 0], n: [150, 0] }),
    )
    expect(at(result, 'p')).toEqual({ x: 150, y: 0 })
    // n is 150 px right of a, as in the fresh layout, slid down to 24 px below p
    expect(at(result, 'n')).toEqual({ x: 150, y: 64 })
  })

  it('places a new node by its unpinned neighbours, never by a pinned one', () => {
    // in the fresh layout n is nearest to p, which the user has dragged far away
    const previous = previousOf([leaf('a'), leaf('p')], {
      a: [0, 0],
      p: [1000, 0],
    })
    const result = anchorLayout(
      inputOf(
        [leaf('a'), leaf('p'), leaf('n')],
        previous,
        [],
        pinsOf({ p: [null, 1000, 0] }),
      ),
      freshOf({ a: [0, 0], p: [124, 0], n: [248, 0] }),
    )
    expect(at(result, 'n')).toEqual({ x: 248, y: 0 })
  })

  it('brings a package’s other children back at their fresh places when a pinned child returns with them', () => {
    // P was closed; it opens again, and m comes back at the pin it was dragged to
    const previous = previousOf([leaf('P', null, 160, 40), leaf('R')], {
      P: [0, 0],
      R: [300, 0],
    })
    const result = anchorLayout(
      inputOf(
        [group('P'), leaf('a', 'P'), leaf('b', 'P'), leaf('m', 'P'), leaf('R')],
        previous,
        [],
        pinsOf({ m: ['P', 400, 32] }),
      ),
      freshOf(
        { P: [0, 0], a: [12, 32], b: [136, 32], m: [260, 32], R: [396, 0] },
        { P: [372, 84] },
      ),
    )
    expect(at(result, 'm')).toEqual({ x: 400, y: 32 })
    expect(at(result, 'a')).toEqual({ x: 12, y: 32 })
    expect(at(result, 'b')).toEqual({ x: 136, y: 32 })
    // P holds m: 500 + 12 wide; it grew from 160 x 40 by 352 x 44, so R moves right by 352
    expect(sizeOf(result, 'P')).toEqual({ width: 512, height: 84 })
    expect(at(result, 'R')).toEqual({ x: 652, y: 0 })
  })

  describe('a drop beyond a group’s edge', () => {
    // Folder F holds package P (with m and k), Q below P and S right of it. At the top level R lies
    // right of F, B below it, and Z (pinned) right of and below it.
    const nodes = [
      group('F'),
      group('P', 'F'),
      leaf('m', 'P'),
      leaf('k', 'P'),
      leaf('Q', 'F'),
      leaf('S', 'F'),
      leaf('R'),
      leaf('B'),
      leaf('Z'),
    ]
    const beforeTheDrop = previousOf(
      nodes,
      {
        F: [0, 0],
        P: [12, 32],
        m: [12, 32],
        k: [136, 32],
        Q: [12, 140],
        S: [284, 32],
        R: [420, 0],
        B: [0, 216],
        Z: [420, 216],
      },
      { F: [396, 192], P: [248, 84] },
    )
    // the user drops m at (400, 32) in P: the store moves it and pins it there
    const dropped = {
      ...beforeTheDrop,
      positions: new Map(beforeTheDrop.positions).set('m', { x: 400, y: 32 }),
    }
    const pins = pinsOf({ m: ['P', 400, 32], Z: [null, 420, 216] })
    const afterTheDrop = anchorLayout(
      inputOf(nodes, dropped, [], pins),
      freshOf({}),
    )

    it('grows a group to hold a child pinned beyond its edge, then shifts the group’s siblings and grows its ancestors bottom-up (P6)', () => {
      expect(at(afterTheDrop, 'm')).toEqual({ x: 400, y: 32 })
      expect(at(afterTheDrop, 'k')).toEqual({ x: 136, y: 32 })
      // P holds m and its padding: 400 + 100 + 12 = 512 wide, so it grew by 264
      expect(sizeOf(afterTheDrop, 'P')).toEqual({ width: 512, height: 84 })
      // in F, S (right of P) moves by 264 and Q (below it, but P grew no taller) stays
      expect(at(afterTheDrop, 'S')).toEqual({ x: 548, y: 32 })
      expect(at(afterTheDrop, 'Q')).toEqual({ x: 12, y: 140 })
      // F holds S: 548 + 100 + 12 = 660 wide, so it grew by 264 and R moves by as much
      expect(sizeOf(afterTheDrop, 'F')).toEqual({ width: 660, height: 192 })
      expect(at(afterTheDrop, 'R')).toEqual({ x: 684, y: 0 })
      expect(at(afterTheDrop, 'B')).toEqual({ x: 0, y: 216 })
      // Z is pinned: it stays where it was put, though it lies right of F
      expect(at(afterTheDrop, 'Z')).toEqual({ x: 420, y: 216 })
      expect(afterTheDrop.memory.sizes.get('P')).toEqual({
        width: 512,
        height: 84,
      })
      expect(afterTheDrop.memory.sizes.get('F')).toEqual({
        width: 660,
        height: 192,
      })
    })

    it('records the grown sizes, so the next layout moves nothing (P8)', () => {
      const next = anchorLayout(
        inputOf(nodes, afterTheDrop, [], pins),
        freshOf({}),
      )
      expect(next.positions).toEqual(afterTheDrop.positions)
      expect(next.sizes).toEqual(afterTheDrop.sizes)
    })
  })

  it('grows a reopened folder to hold a package with a pinned module beyond its edge, and the next layout moves nothing (P6, P8)', () => {
    // G was closed (a 160 x 40 leaf); it opens again with package H still open inside it, and H's
    // module m comes back at the pin it was dragged to, beyond the edge of H's fresh size
    const closed = [leaf('G', null, 160, 40), leaf('R')]
    const before = previousOf(closed, { G: [0, 0], R: [300, 0] })
    const opened = [
      group('G'),
      group('H', 'G'),
      leaf('m', 'H'),
      leaf('s', 'G'),
      leaf('R'),
    ]
    const pins = pinsOf({ m: ['H', 400, 32] })
    const fresh = freshOf(
      { G: [0, 0], H: [12, 32], m: [12, 32], s: [160, 32], R: [396, 0] },
      { G: [272, 84], H: [124, 84] },
    )

    const reopened = anchorLayout(inputOf(opened, before, [], pins), fresh)
    // H holds m: 400 + 100 + 12 wide
    expect(sizeOf(reopened, 'H')).toEqual({ width: 512, height: 84 })
    expect(at(reopened, 'H')).toEqual({ x: 12, y: 32 })
    // s, new beside H, is slid clear of H as H is now, not as the fresh layout sized it
    expect(minimumGap(boxesOf(reopened, ['H', 's']))).toBeGreaterThanOrEqual(24)
    expect(at(reopened, 's')).toEqual({ x: 160, y: 140 })
    // G holds both: 12 + 512 + 12 wide, and s's foot (180) + 12 tall; R moves by G's growth
    expect(sizeOf(reopened, 'G')).toEqual({ width: 536, height: 192 })
    expect(at(reopened, 'R')).toEqual({ x: 676, y: 0 })

    const next = anchorLayout(inputOf(opened, reopened, [], pins), fresh)
    expect(next.positions).toEqual(reopened.positions)
    expect(next.sizes).toEqual(reopened.sizes)
  })

  it('refuses a fresh layout that gives no size for a group, rather than placing around it', () => {
    // the same reopened folder, with H's fresh size missing: H cannot be told to be at its fresh size
    const before = previousOf([leaf('G', null, 160, 40)], { G: [0, 0] })
    expect(() =>
      anchorLayout(
        inputOf(
          [group('G'), group('H', 'G'), leaf('m', 'H'), leaf('s', 'G')],
          before,
          [],
          pinsOf({ m: ['H', 400, 32] }),
        ),
        freshOf(
          { G: [0, 0], H: [12, 32], m: [12, 32], s: [160, 32] },
          { G: [272, 84] },
        ),
      ),
    ).toThrow('the fresh layout has no entry for H')
  })

  it('grows a newly opened folder to hold an open group moved into it, with no pins', () => {
    // P was open at the top level, grown past its fresh size; it now sits in folder B, which opens
    const before = previousOf(
      [group('P'), leaf('p1', 'P'), leaf('p2', 'P'), leaf('B', null, 160, 40)],
      { P: [0, 0], p1: [12, 32], p2: [160, 32], B: [400, 0] },
      { P: [300, 150] },
    )
    const result = anchorLayout(
      inputOf(
        [group('B'), group('P', 'B'), leaf('p1', 'P'), leaf('p2', 'P')],
        before,
      ),
      freshOf(
        { B: [400, 0], P: [12, 32], p1: [12, 32], p2: [136, 32] },
        { B: [272, 128], P: [248, 84] },
      ),
    )
    // P keeps the size it had open; B, new around it, holds it with its padding
    expect(sizeOf(result, 'P')).toEqual({ width: 300, height: 150 })
    expect(sizeOf(result, 'B')).toEqual({ width: 324, height: 194 })
  })

  it('ignores a pin whose parent is not the node’s parent', () => {
    const nodes = [group('g'), leaf('m', 'g'), leaf('n', 'g')]
    const previous = previousOf(
      nodes,
      { g: [0, 0], m: [12, 32], n: [136, 32] },
      { g: [248, 84] },
    )
    const result = anchorLayout(
      inputOf(
        nodes,
        previous,
        [],
        // m's pin was made at the top level; n's names the group n is in
        pinsOf({ m: [null, 300, 300], n: ['g', 136, 100] }),
      ),
      freshOf({}),
    )
    expect(at(result, 'm')).toEqual({ x: 12, y: 32 })
    expect(at(result, 'n')).toEqual({ x: 136, y: 100 })
  })

  it('moves nothing when a pinned node comes back under its pin’s parent, whatever size it had elsewhere', () => {
    // m was in G2, drawn 100 wide; it is back in G1, where it was pinned, drawn 300 wide
    const before = [group('G1'), leaf('s', 'G1'), group('G2'), leaf('m', 'G2')]
    const previous = previousOf(
      before,
      { G1: [0, 0], s: [400, 32], G2: [0, 200], m: [12, 32] },
      { G1: [512, 84], G2: [124, 84] },
    )
    const result = anchorLayout(
      inputOf(
        [group('G1'), leaf('s', 'G1'), leaf('m', 'G1', 300, 40)],
        previous,
        [],
        pinsOf({ m: ['G1', 12, 32] }),
      ),
      freshOf({ G1: [0, 0], s: [336, 32], m: [12, 32] }),
    )
    expect(at(result, 'm')).toEqual({ x: 12, y: 32 })
    // m did not grow here: it is new to G1, so s (right of it) stays where it was
    expect(at(result, 's')).toEqual({ x: 400, y: 32 })
  })

  it('leaves two overlapping pinned nodes where they were put', () => {
    const previous = previousOf([leaf('k')], { k: [0, 0] })
    const result = anchorLayout(
      inputOf(
        [leaf('k'), leaf('a'), leaf('b')],
        previous,
        [],
        pinsOf({ a: [null, 200, 0], b: [null, 210, 10] }),
      ),
      freshOf({ k: [0, 0], a: [124, 0], b: [248, 0] }),
    )
    expect(at(result, 'a')).toEqual({ x: 200, y: 0 })
    expect(at(result, 'b')).toEqual({ x: 210, y: 10 })
  })

  it('gives the same positions however the nodes are ordered, with pins (S1)', () => {
    const nodes = [
      group('g'),
      leaf('c', 'g'),
      leaf('n', 'g'),
      leaf('p', 'g'),
      leaf('a'),
      leaf('B'),
      leaf('q'),
      leaf('z'),
    ]
    const previous = previousOf(
      nodes.filter((node) => !['n', 'p', 'z'].includes(node.id)),
      { g: [0, 0], c: [12, 32], a: [300, 0], B: [300, 100], q: [600, 0] },
      { g: [124, 84] },
    )
    const fresh = freshOf(
      {
        g: [0, 0],
        c: [12, 32],
        n: [12, 32],
        p: [136, 32],
        a: [300, 0],
        B: [300, 100],
        q: [450, 0],
        z: [300, 50],
      },
      { g: [248, 148] },
    )
    // p comes back at its pin inside g; q has been dragged and stays
    const pins = pinsOf({ p: ['g', 12, 32], q: [null, 600, 0] })
    const result = anchorLayout(inputOf(nodes, previous, [], pins), fresh)
    const reversed = anchorLayout(
      inputOf([...nodes].reverse(), previous, [], pins),
      fresh,
    )
    expect(reversed.positions).toEqual(result.positions)
    expect(reversed.sizes).toEqual(result.sizes)
  })

  it('anchors a saved layout whose memory names nodes that are gone without moving the rest', () => {
    // the saved layout had package K open (holding k1), and K's expansion moved b and old; since
    // then k1 and old were deleted, so K is a leaf again, and old's pin names nothing
    const saved = previousOf(
      [leaf('a'), group('K'), leaf('k1', 'K'), leaf('b'), leaf('old')],
      { a: [0, 0], K: [200, 0], k1: [12, 32], b: [600, 0], old: [600, 100] },
      { K: [300, 150] },
      new Map([
        [
          'K',
          {
            order: 1,
            shifts: new Map([
              ['b', { before: { x: 400, y: 0 }, after: { x: 600, y: 0 } }],
              [
                'old',
                { before: { x: 400, y: 100 }, after: { x: 600, y: 100 } },
              ],
            ]),
            ancestors: [],
          },
        ],
      ]),
    )
    const result = anchorLayout(
      inputOf(
        [leaf('a'), leaf('K'), leaf('b')],
        saved,
        [],
        pinsOf({ old: [null, 5, 5] }),
      ),
      freshOf({ a: [0, 0], K: [124, 0], b: [248, 0] }),
    )
    expect(result.positions).toEqual(
      new Map([
        ['a', { x: 0, y: 0 }],
        ['K', { x: 200, y: 0 }],
        ['b', { x: 600, y: 0 }],
      ]),
    )
  })

  it('an empty pin map changes nothing (P7)', () => {
    // the fixture where nothing changed, and the one where a group opens (S2, S3)
    const still = [leaf('a'), leaf('b'), group('g'), leaf('c', 'g')]
    const stillBefore = previousOf(
      still,
      { a: [500, 500], b: [700, 40], g: [90, 10], c: [20, 40] },
      { g: [400, 300] },
    )
    const stillFresh = freshOf(
      { a: [0, 0], b: [124, 0], g: [0, 64], c: [12, 32] },
      { g: [124, 84] },
    )
    const growing = ['A', 'R', 'D'].map((id) => leaf(id))
    const growingBefore = previousOf(growing, {
      A: [0, 0],
      R: [200, 0],
      D: [0, 100],
    })
    const opened = [
      group('A'),
      leaf('A1', 'A'),
      leaf('A2', 'A'),
      leaf('R'),
      leaf('D'),
    ]
    const growingFresh = freshOf(
      { A: [0, 0], A1: [12, 32], A2: [160, 32] },
      { A: [300, 150] },
    )
    for (const [nodes, before, fresh] of [
      [still, stillBefore, stillFresh],
      [opened, growingBefore, growingFresh],
    ] as const) {
      const without = anchorLayout(inputOf(nodes, before), fresh)
      const empty = anchorLayout(inputOf(nodes, before, [], new Map()), fresh)
      expect(empty.positions).toEqual(without.positions)
      expect(empty.sizes).toEqual(without.sizes)
      expect(empty.memory).toEqual(without.memory)
    }
  })
})

describe('anchorLayout: groups shrink back', () => {
  // Folder F holds package P (with m and k), Q below P and S right of it. At the top level R lies
  // right of F and B below it.
  const nodes = [
    group('F'),
    group('P', 'F'),
    leaf('m', 'P'),
    leaf('k', 'P'),
    leaf('Q', 'F'),
    leaf('S', 'F'),
    leaf('R'),
    leaf('B'),
  ]
  const ids = nodes.map((node) => node.id)
  const start = previousOf(
    nodes,
    {
      F: [0, 0],
      P: [12, 32],
      m: [12, 32],
      k: [136, 32],
      Q: [12, 140],
      S: [284, 32],
      R: [420, 0],
      B: [0, 216],
    },
    { F: [396, 192], P: [248, 84] },
  )

  /** A drop, as the store makes it: the node is pinned where it was left and moved there in the
   * saved layout, and the map is laid out again (the pins are kept by the caller). */
  function drop(
    previous: LayoutResult,
    pins: Map<string, Pin>,
    id: string,
    parent: string | null,
    [x, y]: readonly [number, number],
    drawn: readonly LayoutNode[] = nodes,
  ): LayoutResult {
    pins.set(id, { parent, position: { x, y } })
    const moved = {
      ...previous,
      positions: new Map(previous.positions).set(id, { x, y }),
    }
    return anchorLayout(inputOf(drawn, moved, [], pins), freshOf({}))
  }

  it('a group grown by a dragged child shrinks back when the child returns, and its siblings move back (D2, D4)', () => {
    const pins = new Map<string, Pin>()
    const out = drop(start, pins, 'm', 'P', [400, 32])
    // P6: P grew by 264 to hold m, S moved with it, F grew by 264 and R moved with F
    expect(sizeOf(out, 'P')).toEqual({ width: 512, height: 84 })
    expect(at(out, 'S')).toEqual({ x: 548, y: 32 })
    expect(sizeOf(out, 'F')).toEqual({ width: 660, height: 192 })
    expect(at(out, 'R')).toEqual({ x: 684, y: 0 })

    const back = drop(out, pins, 'm', 'P', [12, 32])
    for (const id of ids) {
      expect(at(back, id)).toStrictEqual(at(start, id))
      expect(sizeOf(back, id)).toStrictEqual(sizeOf(start, id))
    }
    // a pin at the original spot is still a pin
    expect(pins.get('m')).toEqual({ parent: 'P', position: { x: 12, y: 32 } })
  })

  it('puts a sibling far across the map back exactly after a drop to a fraction of a pixel (D4)', () => {
    // past 1,024 px a growth added and taken away again is not always the number it started as, so
    // a sibling's way home is to where it was, not back by the amount it moved
    const far = previousOf(
      nodes,
      {
        ...Object.fromEntries(
          [...start.positions].map(([id, { x, y }]) => [id, [x, y] as const]),
        ),
        R: [1887, 0],
      },
      { F: [396, 192], P: [248, 84] },
    )
    const pins = new Map<string, Pin>()
    const out = drop(far, pins, 'm', 'P', [400.3, 32])
    expect(at(out, 'R').x).toBeGreaterThan(2000)
    const back = drop(out, pins, 'm', 'P', [12, 32])
    for (const id of ids) {
      expect(at(back, id)).toStrictEqual(at(far, id))
      expect(sizeOf(back, id)).toStrictEqual(sizeOf(far, id))
    }
  })

  it('records the growth: the group’s and each ancestor’s that grew in turn, innermost first (D1)', () => {
    const out = drop(start, new Map(), 'm', 'P', [400, 32])
    expect(out.memory.dragGrowths).toEqual([
      {
        order: 1,
        growths: [
          {
            group: 'P',
            before: { width: 248, height: 84 },
            after: { width: 512, height: 84 },
            shifts: new Map([
              ['S', { before: { x: 284, y: 32 }, after: { x: 548, y: 32 } }],
            ]),
          },
          {
            group: 'F',
            before: { width: 396, height: 192 },
            after: { width: 660, height: 192 },
            shifts: new Map([
              ['R', { before: { x: 420, y: 0 }, after: { x: 684, y: 0 } }],
            ]),
          },
        ],
      },
    ])
  })

  it('a partial return shrinks the group partially (D2)', () => {
    const pins = new Map<string, Pin>()
    const out = drop(start, pins, 'm', 'P', [400, 32])
    const partly = drop(out, pins, 'm', 'P', [300, 32])
    // P holds m at 300: 300 + 100 + 12 = 412 wide, 100 less than it grew to; all it moved comes
    // back by as much
    expect(sizeOf(partly, 'P')).toEqual({ width: 412, height: 84 })
    expect(at(partly, 'S')).toEqual({ x: 448, y: 32 })
    expect(sizeOf(partly, 'F')).toEqual({ width: 560, height: 192 })
    expect(at(partly, 'R')).toEqual({ x: 584, y: 0 })

    // and the rest of the way back ends exactly where it started
    const back = drop(partly, pins, 'm', 'P', [12, 32])
    for (const id of ids) {
      expect(at(back, id)).toStrictEqual(at(start, id))
      expect(sizeOf(back, id)).toStrictEqual(sizeOf(start, id))
    }
  })

  it('a group shrinks to fit when the sibling it pushed has moved since, and its folder as far as that sibling allows (D2)', () => {
    const pins = new Map<string, Pin>()
    const out = drop(start, pins, 'm', 'P', [400, 32])
    // P's growth moved S right, to 548; it has moved along that axis since
    const moved = {
      ...out,
      positions: new Map(out.positions).set('S', { x: 540, y: 32 }),
    }
    const back = drop(moved, pins, 'm', 'P', [12, 32])
    // P fits m again; S stays where it is now
    expect(sizeOf(back, 'P')).toEqual({ width: 248, height: 84 })
    expect(at(back, 'S')).toEqual({ x: 540, y: 32 })
    // F holds S where it is: 540 + 100 + 12 = 652 wide, 8 less than it grew to, and R comes back by 8
    expect(sizeOf(back, 'F')).toEqual({ width: 652, height: 192 })
    expect(at(back, 'R')).toEqual({ x: 676, y: 0 })
  })

  it('a sibling moved since along the other axis still goes back along the one the growth moved it (D2)', () => {
    const pins = new Map<string, Pin>()
    const out = drop(start, pins, 'm', 'P', [400, 32])
    // P's growth moved S right; S has moved down since, which the growth never touched
    const moved = {
      ...out,
      positions: new Map(out.positions).set('S', { x: 548, y: 40 }),
    }
    const back = drop(moved, pins, 'm', 'P', [12, 32])
    expect(sizeOf(back, 'P')).toEqual({ width: 248, height: 84 })
    expect(at(back, 'S')).toEqual({ x: 284, y: 40 })
    expect(sizeOf(back, 'F')).toEqual({ width: 396, height: 192 })
    expect(at(back, 'R')).toEqual({ x: 420, y: 0 })
  })

  it('a group shrinks to fit when a sibling it pushed has been dragged since, which stays at its pin (D2, P4)', () => {
    const pins = new Map<string, Pin>()
    const out = drop(start, pins, 'm', 'P', [400, 32])
    // S was moved aside by P's growth; the user then drops it where it is
    const pinned = drop(out, pins, 'S', 'F', [548, 32])
    const back = drop(pinned, pins, 'm', 'P', [12, 32])
    expect(sizeOf(back, 'P')).toEqual({ width: 248, height: 84 })
    expect(at(back, 'S')).toEqual({ x: 548, y: 32 })
    // F still holds S at its pin, so it keeps its width, and R stays
    expect(sizeOf(back, 'F')).toEqual({ width: 660, height: 192 })
    expect(at(back, 'R')).toEqual({ x: 684, y: 0 })
  })

  it('a group shrinks back past a pinned node dropped close to it, since shrinking brings it no nearer (D2)', () => {
    const pins = new Map<string, Pin>()
    const out = drop(start, pins, 'm', 'P', [400, 32])
    // Q is dropped 10 px below P's foot, closer than GAP
    const close = drop(out, pins, 'Q', 'F', [12, 126])
    const back = drop(close, pins, 'm', 'P', [12, 32])
    expect(sizeOf(back, 'P')).toEqual({ width: 248, height: 84 })
    expect(at(back, 'S')).toEqual({ x: 284, y: 32 })
    expect(sizeOf(back, 'F')).toEqual({ width: 396, height: 192 })
    expect(at(back, 'R')).toEqual({ x: 420, y: 0 })
  })

  it('moves a sibling back past a pin its growth moved it over, as the growth did (D2, P3)', () => {
    // Z is pinned 80 px right of R; F's growth moves R over it
    const withZ = [...nodes, leaf('Z')]
    const previous = previousOf(
      withZ,
      {
        ...Object.fromEntries(
          [...start.positions].map(([id, { x, y }]) => [id, [x, y] as const]),
        ),
        Z: [600, 0],
      },
      { F: [396, 192], P: [248, 84] },
    )
    const pins = pinsOf({ Z: [null, 600, 0] })
    const out = drop(previous, pins, 'm', 'P', [400, 32], withZ)
    expect(at(out, 'R')).toEqual({ x: 684, y: 0 })
    // part of the way back R still lies over Z, as the growth left it
    const partly = drop(out, pins, 'm', 'P', [300, 32], withZ)
    expect(at(partly, 'R')).toEqual({ x: 584, y: 0 })
    const back = drop(partly, pins, 'm', 'P', [12, 32], withZ)
    expect(at(back, 'R')).toEqual({ x: 420, y: 0 })
    expect(sizeOf(back, 'F')).toEqual({ width: 396, height: 192 })
  })

  it('records a pinned package whose module is dragged out, and the folder it grows, as one drag growth (D1)', () => {
    const pins = new Map<string, Pin>()
    // P itself was dragged once, and dropped where it was
    const pinned = drop(start, pins, 'P', 'F', [12, 32])
    const out = drop(pinned, pins, 'm', 'P', [400, 32])
    expect(
      out.memory.dragGrowths?.map(({ growths }) =>
        growths.map(({ group }) => group),
      ),
    ).toEqual([['P', 'F']])
  })

  it('takes a pinned package that opens past its folder’s edge as an expansion, not a drag (D1)', () => {
    const closed = [group('F'), leaf('P', 'F'), leaf('R')]
    const shut = previousOf(
      closed,
      { F: [0, 0], P: [12, 32], R: [148, 0] },
      { F: [124, 84] },
    )
    const pins = pinsOf({ P: ['F', 12, 32] })
    const opened = anchorLayout(
      inputOf(
        [group('F'), group('P', 'F'), leaf('p1', 'P'), leaf('R')],
        shut,
        [],
        pins,
      ),
      freshOf({ p1: [12, 32] }, { P: [300, 150] }),
    )
    expect(sizeOf(opened, 'F')).toEqual({ width: 324, height: 194 })
    expect(opened.memory.dragGrowths).toBeUndefined()
  })

  it('records a drag growth for a pinned node that comes back under its pin’s parent beyond its edge (D1, P2)', () => {
    // m was in G2, drawn 100 wide; it is back in G1, pinned past G1's edge, drawn 300 wide
    const before = [group('G1'), leaf('s', 'G1'), group('G2'), leaf('m', 'G2')]
    const previous = previousOf(
      before,
      { G1: [0, 0], s: [12, 32], G2: [0, 200], m: [12, 32] },
      { G1: [124, 84], G2: [124, 84] },
    )
    const result = anchorLayout(
      inputOf(
        [group('G1'), leaf('s', 'G1'), leaf('m', 'G1', 300, 40)],
        previous,
        [],
        pinsOf({ m: ['G1', 136, 32] }),
      ),
      freshOf({ m: [136, 32] }),
    )
    expect(sizeOf(result, 'G1')).toEqual({ width: 448, height: 84 })
    expect(result.memory.dragGrowths?.[0]?.growths[0]).toMatchObject({
      group: 'G1',
      before: { width: 124, height: 84 },
      after: { width: 448, height: 84 },
    })
  })

  it('records only the new growth of a drop that takes a growth back on one axis and grows on the other (D1)', () => {
    const pins = new Map<string, Pin>()
    const right = drop(start, pins, 'm', 'P', [400, 32])
    // m goes from past P's right edge to below its foot: P narrows back, and grows taller
    const below = drop(right, pins, 'm', 'P', [12, 140])
    expect(sizeOf(below, 'P')).toEqual({ width: 248, height: 192 })
    expect(at(below, 'S')).toEqual({ x: 284, y: 32 })
    expect(below.memory.dragGrowths?.map(({ growths }) => growths[0])).toEqual([
      expect.objectContaining({
        group: 'P',
        before: { width: 248, height: 84 },
        after: { width: 248, height: 192 },
      }),
    ])
  })

  it('a group never shrinks below its natural size (D3)', () => {
    // G has room to spare: it is 300 wide, and its child needs 124
    const spare = [group('G'), leaf('c', 'G'), leaf('R')]
    const roomy = previousOf(
      spare,
      { G: [0, 0], c: [12, 32], R: [324, 0] },
      { G: [300, 84] },
    )
    const pins = new Map<string, Pin>()
    const out = drop(roomy, pins, 'c', 'G', [400, 32], spare)
    expect(sizeOf(out, 'G')).toEqual({ width: 512, height: 84 })
    expect(at(out, 'R')).toEqual({ x: 536, y: 0 })

    const back = drop(out, pins, 'c', 'G', [12, 32], spare)
    expect(sizeOf(back, 'G')).toEqual({ width: 300, height: 84 })
    expect(at(back, 'R')).toEqual({ x: 324, y: 0 })
  })

  describe('with an expansion', () => {
    // Folder F holds package P (closed) and Q; R lies right of F. P opens to 300 x 150.
    const closed = [group('F'), leaf('P', 'F'), leaf('Q', 'F'), leaf('R')]
    const shut = previousOf(
      closed,
      { F: [0, 0], P: [12, 32], Q: [136, 32], R: [300, 0] },
      { F: [248, 84] },
    )
    const openP = [
      group('F'),
      group('P', 'F'),
      leaf('p1', 'P'),
      leaf('p2', 'P'),
      leaf('Q', 'F'),
      leaf('R'),
    ]
    const opened = anchorLayout(
      inputOf(openP, shut),
      freshOf({ p1: [12, 32], p2: [160, 32] }, { P: [300, 150] }),
    )

    it('opens P: Q moves aside, F grows, and R moves with F', () => {
      expect(at(opened, 'Q')).toEqual({ x: 336, y: 32 })
      expect(sizeOf(opened, 'F')).toEqual({ width: 448, height: 194 })
      expect(at(opened, 'R')).toEqual({ x: 500, y: 0 })
    })

    it('an expansion’s growth stays when a drag growth inside it is taken back (D3)', () => {
      const pins = new Map<string, Pin>()
      const out = drop(opened, pins, 'p2', 'P', [400, 32], openP)
      // P holds p2: 512 wide, so it grew by 212 past the size it opened to
      expect(sizeOf(out, 'P')).toEqual({ width: 512, height: 150 })
      expect(at(out, 'Q')).toEqual({ x: 548, y: 32 })
      expect(sizeOf(out, 'F')).toEqual({ width: 660, height: 194 })
      expect(at(out, 'R')).toEqual({ x: 712, y: 0 })

      const back = drop(out, pins, 'p2', 'P', [160, 32], openP)
      // back to the expansion's sizes and places, not to those before it
      for (const id of ['F', 'P', 'Q', 'R']) {
        expect(at(back, id)).toStrictEqual(at(opened, id))
        expect(sizeOf(back, id)).toStrictEqual(sizeOf(opened, id))
      }
      // and closing P still takes the expansion back
      const collapsed = anchorLayout(
        inputOf(closed, back, [], pins),
        freshOf({}),
      )
      for (const id of ['F', 'P', 'Q', 'R']) {
        expect(at(collapsed, id)).toStrictEqual(at(shut, id))
        expect(sizeOf(collapsed, id)).toStrictEqual(sizeOf(shut, id))
      }
    })

    it('a package that closes takes back what a drag inside it grew, then its expansion (D3)', () => {
      const pins = new Map<string, Pin>()
      const out = drop(opened, pins, 'p2', 'P', [400, 32], openP)
      const collapsed = anchorLayout(
        inputOf(closed, out, [], pins),
        freshOf({}),
      )
      for (const id of ['F', 'P', 'Q', 'R']) {
        expect(at(collapsed, id)).toStrictEqual(at(shut, id))
        expect(sizeOf(collapsed, id)).toStrictEqual(sizeOf(shut, id))
      }
      expect(collapsed.memory.dragGrowths).toBeUndefined()
    })

    it('an older drag growth waits while a later expansion’s growth stands, and goes back with it (D3)', () => {
      // Q is dragged past F's right edge first: F grows to 672 wide
      const pins = new Map<string, Pin>()
      const dragged = drop(shut, pins, 'Q', 'F', [560, 32], closed)
      expect(sizeOf(dragged, 'F')).toEqual({ width: 672, height: 84 })
      expect(at(dragged, 'R')).toEqual({ x: 724, y: 0 })
      // then P opens, and F grows taller around it
      const withP = anchorLayout(
        inputOf(openP, dragged, [], pins),
        freshOf({ p1: [12, 32], p2: [160, 32] }, { P: [300, 150] }),
      )
      expect(sizeOf(withP, 'F')).toEqual({ width: 672, height: 194 })

      // Q comes back while P is open: the later growth stands, so F keeps its width
      const back = drop(withP, pins, 'Q', 'F', [336, 32], openP)
      expect(sizeOf(back, 'F')).toEqual({ width: 672, height: 194 })
      expect(at(back, 'R')).toEqual({ x: 724, y: 0 })

      // P closes: the expansion's growth goes back, and the drag growth with it
      const collapsed = anchorLayout(
        inputOf(closed, back, [], pins),
        freshOf({}),
      )
      expect(sizeOf(collapsed, 'F')).toEqual({ width: 448, height: 84 })
      expect(at(collapsed, 'R')).toEqual({ x: 500, y: 0 })
    })
  })

  describe('nested three deep', () => {
    // G holds F and T; F holds P and S; P holds m and k. R lies right of G.
    const deep = [
      group('G'),
      group('F', 'G'),
      group('P', 'F'),
      leaf('m', 'P'),
      leaf('k', 'P'),
      leaf('S', 'F'),
      leaf('T', 'G'),
      leaf('R'),
    ]
    const deepIds = deep.map((node) => node.id)
    const deepStart = previousOf(
      deep,
      {
        G: [0, 0],
        F: [12, 32],
        P: [12, 32],
        m: [12, 32],
        k: [136, 32],
        S: [284, 32],
        T: [432, 32],
        R: [568, 0],
      },
      { G: [544, 172], F: [396, 128], P: [248, 84] },
    )

    it('nested groups shrink from the inside out (D2)', () => {
      const pins = new Map<string, Pin>()
      const out = drop(deepStart, pins, 'm', 'P', [400, 32], deep)
      // each level grew by 264 and moved what lay right of it
      expect(sizeOf(out, 'P')).toEqual({ width: 512, height: 84 })
      expect(at(out, 'S')).toEqual({ x: 548, y: 32 })
      expect(sizeOf(out, 'F')).toEqual({ width: 660, height: 128 })
      expect(at(out, 'T')).toEqual({ x: 696, y: 32 })
      expect(sizeOf(out, 'G')).toEqual({ width: 808, height: 172 })
      expect(at(out, 'R')).toEqual({ x: 832, y: 0 })

      const back = drop(out, pins, 'm', 'P', [12, 32], deep)
      for (const id of deepIds) {
        expect(at(back, id)).toStrictEqual(at(deepStart, id))
        expect(sizeOf(back, id)).toStrictEqual(sizeOf(deepStart, id))
      }
    })

    it('an ancestor shrinks to fit what is left when a sibling its child pushed has moved since (D2)', () => {
      const pins = new Map<string, Pin>()
      const out = drop(deepStart, pins, 'm', 'P', [400, 32], deep)
      // T, which F's growth moved right, has moved along that axis since
      const moved = {
        ...out,
        positions: new Map(out.positions).set('T', { x: 690, y: 32 }),
      }
      const back = drop(moved, pins, 'm', 'P', [12, 32], deep)
      // P and F shrink back and S comes back; T stays where it is now
      expect(sizeOf(back, 'P')).toEqual({ width: 248, height: 84 })
      expect(at(back, 'S')).toEqual({ x: 284, y: 32 })
      expect(sizeOf(back, 'F')).toEqual({ width: 396, height: 128 })
      expect(at(back, 'T')).toEqual({ x: 690, y: 32 })
      // G holds T where it is: 690 + 100 + 12 = 802 wide, so R comes back by 6
      expect(sizeOf(back, 'G')).toEqual({ width: 802, height: 172 })
      expect(at(back, 'R')).toEqual({ x: 826, y: 0 })
    })
  })

  describe('in a map shaped like py-ddd', () => {
    // src holds api, modules and seedwork; the outside packages dataclasses, fastapi and typing
    // lie below it. Dropping api lower in src makes src 68 px taller, and pushes all three down.
    const ddd = [
      group('src'),
      leaf('api', 'src', 112, 32),
      leaf('modules', 'src', 160, 32),
      leaf('seedwork', 'src', 148, 32),
      leaf('dataclasses', null, 123, 32),
      leaf('fastapi', null, 112, 32),
      leaf('typing', null, 100, 32),
    ]
    const dddStart = previousOf(
      ddd,
      {
        src: [0, 0],
        api: [36, 32],
        modules: [12, 88],
        seedwork: [18, 144],
        dataclasses: [0, 212],
        fastapi: [147, 212],
        typing: [283, 212],
      },
      { src: [184, 188] },
    )
    const down = (pins: Map<string, Pin>) =>
      drop(dddStart, pins, 'api', 'src', [36, 212], ddd)

    it('pushes the outside packages down when api is dropped lower in src', () => {
      const out = down(new Map())
      expect(sizeOf(out, 'src')).toEqual({ width: 184, height: 256 })
      for (const [id, x] of [
        ['dataclasses', 0],
        ['fastapi', 147],
        ['typing', 283],
      ] as const)
        expect(at(out, id)).toEqual({ x, y: 280 })
    })

    it('a group shrinks to fit even when a sibling it pushed has moved since (D2)', () => {
      const pins = new Map<string, Pin>()
      const out = down(pins)
      // fastapi has moved since, along the axis src's growth moved it
      const moved = {
        ...out,
        positions: new Map(out.positions).set('fastapi', { x: 147, y: 290 }),
      }
      const back = drop(moved, pins, 'api', 'src', [36, 32], ddd)
      expect(sizeOf(back, 'src')).toEqual({ width: 184, height: 188 })
      // the moved one stays put; the others come back exactly
      expect(at(back, 'fastapi')).toEqual({ x: 147, y: 290 })
      expect(at(back, 'dataclasses')).toStrictEqual(at(dddStart, 'dataclasses'))
      expect(at(back, 'typing')).toStrictEqual(at(dddStart, 'typing'))
      // and the next layout moves nothing
      const next = anchorLayout(inputOf(ddd, back, [], pins), freshOf({}))
      expect(next.positions).toEqual(back.positions)
      expect(next.sizes).toEqual(back.sizes)
    })

    it('the siblings a growth pushed come back together or not at all (D2)', () => {
      const pins = new Map<string, Pin>()
      const out = down(pins)
      // fastapi has moved since to where dataclasses, coming back, would be 17 px from it
      const moved = {
        ...out,
        positions: new Map(out.positions).set('fastapi', { x: 140, y: 250 }),
      }
      const back = drop(moved, pins, 'api', 'src', [36, 32], ddd)
      // src still fits its content; dataclasses cannot come back, so typing does not either
      expect(sizeOf(back, 'src')).toEqual({ width: 184, height: 188 })
      expect(at(back, 'dataclasses')).toEqual({ x: 0, y: 280 })
      expect(at(back, 'typing')).toEqual({ x: 283, y: 280 })
      expect(at(back, 'fastapi')).toEqual({ x: 140, y: 250 })
      // what did not come back stays where it is from then on
      const next = anchorLayout(inputOf(ddd, back, [], pins), freshOf({}))
      expect(next.positions).toEqual(back.positions)
      expect(next.sizes).toEqual(back.sizes)
      expect(next.memory.dragGrowths).toBeUndefined()
    })

    it('a refused shift-back is final (D2)', () => {
      const pins = new Map<string, Pin>()
      const out = down(pins)
      // fastapi has moved since to where dataclasses, coming back, would crowd it
      const crowded = {
        ...out,
        positions: new Map(out.positions).set('fastapi', { x: 140, y: 250 }),
      }
      // api part of the way up: src shrinks to 204, and nothing it pushed can come back
      const partly = drop(crowded, pins, 'api', 'src', [36, 160], ddd)
      expect(sizeOf(partly, 'src')).toEqual({ width: 184, height: 204 })
      expect(at(partly, 'dataclasses')).toEqual({ x: 0, y: 280 })
      expect(at(partly, 'typing')).toEqual({ x: 283, y: 280 })
      // fastapi then moves out of the way, and api comes home
      const clear = {
        ...partly,
        positions: new Map(partly.positions).set('fastapi', { x: 140, y: 500 }),
      }
      const back = drop(clear, pins, 'api', 'src', [36, 32], ddd)
      expect(sizeOf(back, 'src')).toEqual({ width: 184, height: 188 })
      // what was refused once stays where it is: it is no longer the growth's to take back
      expect(at(back, 'dataclasses')).toEqual({ x: 0, y: 280 })
      expect(at(back, 'typing')).toEqual({ x: 283, y: 280 })
      expect(back.memory.dragGrowths).toBeUndefined()
    })

    it('drag api down, drag fastapi aside, drag api back: src shrinks back, and only fastapi stays where it was put (D2)', () => {
      const pins = new Map<string, Pin>()
      const out = down(pins)
      const aside = drop(out, pins, 'fastapi', null, [400, 300], ddd)
      const back = drop(aside, pins, 'api', 'src', [36, 32], ddd)
      expect(sizeOf(back, 'src')).toStrictEqual(sizeOf(dddStart, 'src'))
      for (const id of [
        'src',
        'api',
        'modules',
        'seedwork',
        'dataclasses',
        'typing',
      ])
        expect(at(back, id)).toStrictEqual(at(dddStart, id))
      expect(at(back, 'fastapi')).toEqual({ x: 400, y: 300 })
      const next = anchorLayout(inputOf(ddd, back, [], pins), freshOf({}))
      expect(next.positions).toEqual(back.positions)
      expect(next.sizes).toEqual(back.sizes)
    })
  })

  it('brings a sibling pushed along both axes back exactly, through a later growth along one and a partial return along the other (D2, D4)', () => {
    // D lies right of and below F, so F's growth pushes it along both axes
    const withD = [...nodes, leaf('D')]
    const previous = previousOf(
      withD,
      {
        ...Object.fromEntries(
          [...start.positions].map(([id, { x, y }]) => [id, [x, y] as const]),
        ),
        D: [420, 216],
      },
      { F: [396, 192], P: [248, 84] },
    )
    const pins = new Map<string, Pin>()
    // past P's right edge and foot: F grows both ways, and D moves right and down
    const both = drop(previous, pins, 'm', 'P', [400, 100], withD)
    expect(at(both, 'D')).toEqual({ x: 684, y: 284 })
    // further right: a later growth moves D right again
    const wider = drop(both, pins, 'm', 'P', [500, 100], withD)
    expect(at(wider, 'D')).toEqual({ x: 784, y: 284 })
    // part of the way up: the first growth gives back some height, and D comes up
    const higher = drop(wider, pins, 'm', 'P', [500, 60], withD)
    expect(at(higher, 'D')).toEqual({ x: 784, y: 244 })
    // home: everything is where it started
    const back = drop(higher, pins, 'm', 'P', [12, 32], withD)
    for (const { id } of withD) {
      expect(at(back, id)).toStrictEqual(at(previous, id))
      expect(sizeOf(back, id)).toStrictEqual(sizeOf(previous, id))
    }
  })

  it('a drag growth on one axis goes back while a later one on the other axis stays (D2)', () => {
    const pins = new Map<string, Pin>()
    const right = drop(start, pins, 'm', 'P', [400, 32])
    // k is dropped below P's foot: P grows taller by 108, and Q (below P) and B (below F) move down
    const down = drop(right, pins, 'k', 'P', [136, 140])
    expect(sizeOf(down, 'P')).toEqual({ width: 512, height: 192 })
    expect(at(down, 'Q')).toEqual({ x: 12, y: 248 })
    expect(sizeOf(down, 'F')).toEqual({ width: 660, height: 300 })
    expect(at(down, 'B')).toEqual({ x: 0, y: 324 })

    // m comes back: the width goes back, the height k needs stays
    const back = drop(down, pins, 'm', 'P', [12, 32])
    expect(sizeOf(back, 'P')).toEqual({ width: 248, height: 192 })
    expect(at(back, 'S')).toEqual({ x: 284, y: 32 })
    expect(sizeOf(back, 'F')).toEqual({ width: 396, height: 300 })
    expect(at(back, 'R')).toEqual({ x: 420, y: 0 })
    expect(at(back, 'Q')).toEqual({ x: 12, y: 248 })
    expect(at(back, 'B')).toEqual({ x: 0, y: 324 })
  })

  it('a group grown by a dragged child shrinks when the child is hidden, and grows again when it comes back (D2)', () => {
    const pins = new Map<string, Pin>()
    const out = drop(start, pins, 'm', 'P', [400, 32])
    const withoutM = nodes.filter((node) => node.id !== 'm')
    const hidden = anchorLayout(inputOf(withoutM, out, [], pins), freshOf({}))
    for (const id of ids.filter((id) => id !== 'm')) {
      expect(at(hidden, id)).toStrictEqual(at(start, id))
      expect(sizeOf(hidden, id)).toStrictEqual(sizeOf(start, id))
    }
    // m comes back at its pin, and P grows to hold it again
    const shown = anchorLayout(inputOf(nodes, hidden, [], pins), freshOf({}))
    expect(shown.positions).toEqual(out.positions)
    expect(shown.sizes).toEqual(out.sizes)
  })

  it('the next layout after a shrink moves nothing (D5)', () => {
    const pins = new Map<string, Pin>()
    let last = drop(start, pins, 'm', 'P', [400, 32])
    // a partial return, then the rest of the way
    for (const spot of [
      [300, 32],
      [12, 32],
    ] as const) {
      const shrunk = drop(last, pins, 'm', 'P', spot)
      const next = anchorLayout(inputOf(nodes, shrunk, [], pins), freshOf({}))
      expect(next.positions).toEqual(shrunk.positions)
      expect(next.sizes).toEqual(shrunk.sizes)
      expect(next.memory).toEqual(shrunk.memory)
      last = shrunk
    }
  })

  it('Reset layout clears drag growths (D6)', () => {
    const out = drop(start, new Map(), 'm', 'P', [400, 32])
    expect(out.memory.dragGrowths).toHaveLength(1)
    // Reset layout: no previous positions, no memory and no pins
    const fresh = freshOf(
      {
        F: [0, 0],
        P: [12, 32],
        m: [12, 32],
        k: [136, 32],
        Q: [12, 140],
        S: [284, 32],
        R: [420, 0],
        B: [0, 216],
      },
      { F: [396, 192], P: [248, 84] },
    )
    const reset = anchorLayout(inputOf(nodes), fresh)
    expect(reset.memory.dragGrowths).toBeUndefined()
    expect(reset.positions).toEqual(fresh.positions)
  })
})

describe('anchorLayout: pins, over seeded runs of changes', () => {
  // A small map three groups deep: folders open and close, filters hide modules, nodes are dropped
  // (clamped as a drop is), and a saved layout sometimes comes back without its memory.
  const MAP: readonly (readonly [string, string | null, boolean])[] = [
    // each group comes first in its frame, so the fresh row has siblings right of it to make room for
    ['G', null, true],
    ['H', 'G', true],
    ['K', 'H', true],
    ['k1', 'K', false],
    ['h1', 'H', false],
    ['h2', 'H', false],
    ['g1', 'G', false],
    ['g2', 'G', false],
    ['a', null, false],
    ['J', null, true],
    ['j1', 'J', false],
    ['j2', 'J', false],
    ['b', null, false],
  ]
  const GROUPS = ['G', 'H', 'K', 'J']

  /** mulberry32: the same sequence on every machine. */
  function seeded(seed: number): () => number {
    let state = seed
    return () => {
      state = (state + 0x6d2b79f5) | 0
      let t = Math.imul(state ^ (state >>> 15), 1 | state)
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296
    }
  }

  /** What is drawn: a node whose parent is open and drawn, and not hidden. */
  function drawn(open: ReadonlySet<string>, hidden: ReadonlySet<string>) {
    const shown = new Set<string>()
    for (const [id, parent] of MAP)
      if (
        !hidden.has(id) &&
        (parent === null || (open.has(parent) && shown.has(parent)))
      )
        shown.add(id)
    return MAP.filter(([id]) => shown.has(id)).map(
      ([id, parent, folder]): LayoutNode => {
        const holds = MAP.some(([child, of]) => of === id && shown.has(child))
        return folder && holds
          ? group(id, parent)
          : leaf(id, parent, folder ? 160 : 100, 40)
      },
    )
  }

  /**
   * A fresh layout: every frame's nodes in a grid of `columns` columns (one row unless told
   * otherwise), `GAP` apart; a group as large as its grid. With more than one row, nodes lie below
   * one another, so growth moves siblings down as well as right.
   */
  function freshFor(
    nodes: readonly LayoutNode[],
    columns = Number.POSITIVE_INFINITY,
  ): FreshLayout {
    const positions = new Map<string, Point>()
    const sizes = new Map<string, Size>()
    const place = (frame: string | null): Size => {
      const top = frame === null ? 0 : GROUP_PADDING.top
      const left = frame === null ? 0 : GROUP_PADDING.left
      const held = nodes.filter((n) => n.parent === frame)
      const boxes = held.map((node) =>
        nodes.some((n) => n.parent === node.id)
          ? place(node.id)
          : { width: node.width, height: node.height },
      )
      const column = (k: number) => (k < columns ? k : k % columns)
      const row = (k: number) => (k < columns ? 0 : Math.floor(k / columns))
      const widths: number[] = []
      const heights: number[] = []
      boxes.forEach((box, k) => {
        widths[column(k)] = Math.max(widths[column(k)] ?? 0, box.width)
        heights[row(k)] = Math.max(heights[row(k)] ?? 0, box.height)
      })
      const xs: number[] = []
      let x = left
      for (const width of widths) {
        xs.push(x)
        x += width + GAP
      }
      const ys: number[] = []
      let y = top
      for (const height of heights) {
        ys.push(y)
        y += height + GAP
      }
      held.forEach((node, k) => {
        sizes.set(node.id, boxes[k] as Size)
        positions.set(node.id, {
          x: xs[column(k)] as number,
          y: ys[row(k)] as number,
        })
      })
      return {
        width: x - GAP + GROUP_PADDING.right,
        height: y - GAP + GROUP_PADDING.bottom,
      }
    }
    place(null)
    return { positions, sizes }
  }

  /** Even seeds lay frames out in two columns, odd ones in a row. */
  const columnsFor = (seed: number) =>
    seed % 2 === 0 ? 2 : Number.POSITIVE_INFINITY

  /** What is wrong with a layout of `input`, or nothing. */
  function problemWith(
    input: LayoutInput,
    fresh: FreshLayout,
    result: LayoutResult,
    { overlaps }: { overlaps: boolean },
  ): string | null {
    for (const node of input.nodes) {
      const pin = input.pins?.get(node.id)
      const now = result.positions.get(node.id)
      if (
        pin?.parent === node.parent &&
        (now?.x !== pin.position.x || now?.y !== pin.position.y)
      )
        return `${node.id} is not at its pin (P1)`
      const size = result.sizes.get(node.id) as Size
      for (const child of input.nodes.filter((n) => n.parent === node.id)) {
        const at = result.positions.get(child.id) as Point
        const inner = result.sizes.get(child.id) as Size
        if (
          at.x + inner.width + GROUP_PADDING.right > size.width ||
          at.y + inner.height + GROUP_PADDING.bottom > size.height
        )
          return `${node.id} does not hold ${child.id} (P6)`
      }
    }
    // Two siblings never overlap unless one is pinned (a growth may lie over a pin, P3). Without a
    // memory no growth is noticed at all (`LayoutInput.memory`): a layout that had none can leave an
    // overlap, which the layouts after it then keep where it is.
    const pinned = (node: LayoutNode) =>
      input.pins?.get(node.id)?.parent === node.parent
    for (const [first, second] of input.nodes.flatMap((a, i) =>
      input.nodes.slice(i + 1).map((b) => [a, b] as const),
    )) {
      if (!overlaps) break
      if (first.parent !== second.parent || pinned(first) || pinned(second))
        continue
      const a = boxOf(result, first.id)
      const b = boxOf(result, second.id)
      if (
        a.x < b.x + b.width &&
        b.x < a.x + a.width &&
        a.y < b.y + b.height &&
        b.y < a.y + a.height
      )
        return `${first.id} overlaps ${second.id}`
    }
    const next = anchorLayout(
      { ...input, previous: result.positions, memory: result.memory },
      fresh,
    )
    for (const node of input.nodes) {
      const [a, b] = [
        result.positions.get(node.id),
        next.positions.get(node.id),
      ]
      const [s, t] = [result.sizes.get(node.id), next.sizes.get(node.id)]
      if (
        a?.x !== b?.x ||
        a?.y !== b?.y ||
        s?.width !== t?.width ||
        s?.height !== t?.height
      )
        return `${node.id} moves in the next layout (P8)`
    }
    const reversed = anchorLayout(
      { ...input, nodes: [...input.nodes].reverse() },
      fresh,
    )
    for (const node of input.nodes) {
      const [a, b] = [
        result.positions.get(node.id),
        reversed.positions.get(node.id),
      ]
      if (a?.x !== b?.x || a?.y !== b?.y)
        return `${node.id} depends on the input order (S1)`
    }
    return null
  }

  function run(seed: number): string | null {
    const random = seeded(seed)
    const pick = <T>(items: readonly T[]) =>
      items[Math.floor(random() * items.length)] as T
    const open = new Set<string>()
    const hidden = new Set<string>()
    const pins = new Map<string, Pin>()
    let last: LayoutResult | undefined
    // a layout given positions but no memory: what a saved view cut down to fit the engine does
    let memoryLost = false
    for (let step = 0; step < 20; step += 1) {
      const action = random()
      if (action < 0.35) {
        const id = pick(GROUPS)
        if (!open.delete(id)) open.add(id)
      } else if (action < 0.5) {
        const [id] = pick(MAP.filter(([, , folder]) => !folder))
        if (!hidden.delete(id)) hidden.add(id)
      } else if (last !== undefined) {
        const node = pick(drawn(open, hidden))
        // anywhere, to the fraction of a pixel, as a pointer drops it
        const dropped = { x: random() * 700 - 50, y: random() * 400 - 20 }
        const position = clampToFrame(node.parent, dropped) as Point
        pins.set(node.id, { parent: node.parent, position })
        last = {
          ...last,
          positions: new Map(last.positions).set(node.id, position),
        }
      }
      const nodes = drawn(open, hidden)
      const fresh = freshFor(nodes, columnsFor(seed))
      const input: LayoutInput = {
        nodes,
        edges: [],
        previous: last?.positions ?? new Map(),
        // odd seeds sometimes lose the memory; even ones never do, so they check overlaps throughout
        ...(last !== undefined && (seed % 2 === 0 || random() > 0.15)
          ? { memory: last.memory }
          : {}),
        pins,
      }
      memoryLost ||= last !== undefined && input.memory === undefined
      const result = anchorLayout(input, fresh)
      const problem = problemWith(input, fresh, result, {
        overlaps: !memoryLost,
      })
      if (problem !== null) return `seed ${seed}, step ${step}: ${problem}`
      last = result
    }
    return null
  }

  it('keeps pins, holds them in their groups, overlaps no two unpinned siblings, and moves nothing in the layout after, for 1,000 seeded runs (P1, P6, P8, S1)', () => {
    const problems: string[] = []
    for (let seed = 1; seed <= 1_000; seed += 1) {
      const problem = run(seed)
      if (problem !== null) problems.push(problem)
    }
    expect(problems).toEqual([])
  })

  /**
   * Folders open and close and filters hide modules, with no drags; then, one after another, a node
   * is dropped somewhere a few times and dropped back where it was. Each return puts every node
   * back as it was before that node's first drop (D4), and every layout on the way holds P1, P6, P8
   * and S1 and overlaps no two unpinned siblings. Every drop is laid out as if the node had been
   * dropped there straight from where the trip started: how it got there leaves no trace, so a
   * partial return gives back exactly what it should, along each axis.
   */
  function roundTrips(seed: number): string | null {
    const random = seeded(seed)
    const pick = <T>(items: readonly T[]) =>
      items[Math.floor(random() * items.length)] as T
    const open = new Set<string>()
    const hidden = new Set<string>()
    const pins = new Map<string, Pin>()
    const layOut = (last: LayoutResult | undefined) => {
      const nodes = drawn(open, hidden)
      const fresh = freshFor(nodes, columnsFor(seed))
      const input: LayoutInput = {
        nodes,
        edges: [],
        previous: last?.positions ?? new Map(),
        ...(last === undefined ? {} : { memory: last.memory }),
        pins,
      }
      return { input, fresh, result: anchorLayout(input, fresh) }
    }

    let last = layOut(undefined).result
    for (let step = 0; step < 8; step += 1) {
      if (random() < 0.7) {
        const id = pick(GROUPS)
        if (!open.delete(id)) open.add(id)
      } else {
        const [id] = pick(MAP.filter(([, , folder]) => !folder))
        if (!hidden.delete(id)) hidden.add(id)
      }
      last = layOut(last).result
    }

    for (let trip = 0; trip < 4; trip += 1) {
      const nodes = drawn(open, hidden)
      const node = pick(nodes)
      const before = last
      const home = at(before, node.id)
      const drops = 1 + Math.floor(random() * 3)
      for (let drop = 0; drop <= drops; drop += 1) {
        // anywhere, to the fraction of a pixel, as a pointer drops it; the last drop is back home
        const position =
          drop === drops
            ? home
            : (clampToFrame(node.parent, {
                x: random() * 700 - 50,
                y: random() * 400 - 20,
              }) as Point)
        pins.set(node.id, { parent: node.parent, position })
        const moved = {
          ...last,
          positions: new Map(last.positions).set(node.id, position),
        }
        const { input, fresh, result } = layOut(moved)
        const problem = problemWith(input, fresh, result, { overlaps: true })
        if (problem !== null)
          return `seed ${seed}, trip ${trip}, drop ${drop}: ${problem}`
        // the same drop, straight from where the trip started
        const straight = layOut({
          ...before,
          positions: new Map(before.positions).set(node.id, position),
        }).result
        for (const { id } of nodes) {
          const [a, b] = [boxOf(result, id), boxOf(straight, id)]
          if (
            Math.abs(a.x - b.x) > 1e-6 ||
            Math.abs(a.y - b.y) > 1e-6 ||
            Math.abs(a.width - b.width) > 1e-6 ||
            Math.abs(a.height - b.height) > 1e-6
          )
            return `seed ${seed}, trip ${trip}, drop ${drop}: ${id} is not where a drop straight from the start puts it`
        }
        last = result
      }
      for (const { id } of nodes) {
        const [was, now] = [boxOf(before, id), boxOf(last, id)]
        if (
          was.x !== now.x ||
          was.y !== now.y ||
          was.width !== now.width ||
          was.height !== now.height
        )
          return `seed ${seed}, trip ${trip}: ${id} is not back as it was after ${node.id} came home (D4)`
      }
    }
    return null
  }

  it('puts every node back exactly when a dragged node is dropped back where it was, and lays out each drop as one straight from the start, for 1,000 seeded runs (D2, D4)', () => {
    const problems: string[] = []
    for (let seed = 1; seed <= 1_000; seed += 1) {
      const problem = roundTrips(seed)
      if (problem !== null) problems.push(problem)
    }
    expect(problems).toEqual([])
  })
})
