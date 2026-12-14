import ELK from 'elkjs/lib/elk.bundled.js'
import type { ElkNode } from 'elkjs/lib/elk-api'
import { describe, expect, it } from 'vitest'
import { layoutInputOf } from '../codeMapFlow'
import { projectStructural } from '../projection/structural'
import {
  dddCode,
  dddModel,
  flatCode,
  flatModel,
  structuralOptions,
} from '../projection/structuralFixtures'
import type { StructuralInput } from '../projection/structuralTypes'
import type { CodeMapInput } from '../projection/types'
import { answerLayoutRequest, layoutWithElk } from './elkLayout'
import {
  at,
  boxesOf,
  boxOf,
  codeMapFixture,
  flippedPairs,
  group,
  inputFor,
  inputOf,
  last,
  leaf,
  minimumGap,
  sizeOf,
} from './layout.fixtures'
import type { LayoutEdge, LayoutNode, LayoutResult } from './types'

// ELK is the real one, in this thread: the worker adds only a message around it.
const elk = new ELK()

const idsUnder = (nodes: readonly LayoutNode[], parent: string | null) =>
  nodes.filter((node) => node.parent === parent).map((node) => node.id)

/** An ELK that records every graph it is asked to lay out. */
function recorded() {
  const graphs: ElkNode[] = []
  return {
    graphs,
    elk: {
      layout: (graph: ElkNode) => {
        graphs.push(graph)
        return elk.layout(graph)
      },
    },
  }
}

describe('layoutWithElk', () => {
  it('lays out a layered graph with groups and no overlaps', async () => {
    const graph = codeMapFixture({ open: ['p0', 'p1'] })
    const result = await layoutWithElk(elk, inputFor(graph))

    for (const node of graph.nodes) {
      expect(result.positions.has(node.id)).toBe(true)
      expect(result.sizes.has(node.id)).toBe(true)
    }
    for (const frame of [null, 'p0', 'p1']) {
      const boxes = boxesOf(result, idsUnder(graph.nodes, frame))
      expect(minimumGap(boxes)).toBeGreaterThanOrEqual(24 - 1e-6)
    }
    // a group holds its children, below its label and clear of its edge
    for (const open of ['p0', 'p1']) {
      const size = sizeOf(result, open)
      for (const id of idsUnder(graph.nodes, open)) {
        const child = boxOf(result, id)
        expect(child.x).toBeGreaterThanOrEqual(12)
        expect(child.y).toBeGreaterThanOrEqual(32)
        expect(child.x + child.width + 12).toBeLessThanOrEqual(size.width)
        expect(child.y + child.height + 12).toBeLessThanOrEqual(size.height)
      }
    }
  })

  it('lays out top to bottom', async () => {
    const result = await layoutWithElk(
      elk,
      inputOf([leaf('a'), leaf('b')], undefined, [
        { id: 'e', source: 'a', target: 'b' },
      ]),
    )
    const a = boxOf(result, 'a')
    expect(boxOf(result, 'b').y).toBeGreaterThanOrEqual(a.y + a.height)
  })

  it('asks ELK for a layered layout that keeps hierarchy, with model order off', async () => {
    const asked: ElkNode[] = []
    const recording = {
      layout: (graph: ElkNode) => {
        asked.push(graph)
        return elk.layout(graph)
      },
    }
    await layoutWithElk(recording, inputFor(codeMapFixture({ open: ['p0'] })))
    expect(asked).toHaveLength(1)
    expect(asked[0]?.layoutOptions).toMatchObject({
      'elk.algorithm': 'layered',
      'elk.direction': 'DOWN',
      'elk.hierarchyHandling': 'INCLUDE_CHILDREN',
      'elk.layered.considerModelOrder.strategy': 'NONE',
    })
  })

  it('asks ELK to pack the nodes marked last in one block, in the last layer', async () => {
    const asked = recorded()
    await layoutWithElk(
      asked.elk,
      inputOf(
        [leaf('a'), group('p'), leaf('m', 'p'), last('x'), last('y')],
        undefined,
        [{ id: 'e0', source: 'a', target: 'm' }],
      ),
    )

    const top = asked.graphs[0]?.children ?? []
    expect(top.map((node) => node.id)).toEqual(['a', 'p', '<outside packages>'])
    const block = top[2]
    expect(block?.children?.map((node) => node.id)).toEqual(['x', 'y'])
    expect(block?.layoutOptions).toEqual({
      'elk.layered.layering.layerConstraint': 'LAST_SEPARATE',
      'elk.algorithm': 'rectpacking',
      'elk.aspectRatio': '3',
      'elk.spacing.nodeNode': '24',
      'elk.padding': '[top=0,left=0,bottom=0,right=0]',
    })
    // nothing else is held to a layer
    expect(top[0]?.layoutOptions).toBeUndefined()
    expect(JSON.stringify(top[1]?.layoutOptions)).not.toContain(
      'layerConstraint',
    )
  })

  it('does not ask ELK to route an import of an outside package', async () => {
    const asked = recorded()
    await layoutWithElk(
      asked.elk,
      inputOf([leaf('a'), leaf('b'), last('x')], undefined, [
        { id: 'a>b', source: 'a', target: 'b' },
        { id: 'a>x', source: 'a', target: 'x' },
        { id: 'b>x', source: 'b', target: 'x' },
      ]),
    )

    for (const graph of asked.graphs)
      expect(graph.edges?.map((edge) => edge.id)).toEqual(['a>b'])
  })

  it('does not ask ELK to route an import from an outside package', async () => {
    // an edge from the packed block to the rest would cross the block's edge, which crashes ELK
    const asked = recorded()
    await layoutWithElk(
      asked.elk,
      inputOf([leaf('a'), leaf('b'), last('x'), last('y')], undefined, [
        { id: 'a>b', source: 'a', target: 'b' },
        { id: 'x>a', source: 'x', target: 'a' },
        { id: 'x>y', source: 'x', target: 'y' },
      ]),
    )

    expect(asked.graphs.length).toBeGreaterThan(0)
    for (const graph of asked.graphs)
      expect(graph.edges?.map((edge) => edge.id)).toEqual(['a>b'])
  })

  it('stacks a chain of packages in one column, whichever outside packages they import', async () => {
    // py-ddd's first view: api, modules and seedwork in `src`. The imports of the outside packages
    // (fastapi to the left of dataclasses) used to pull the three apart into a staircase.
    const nodes = [
      group('src'),
      leaf('api', 'src', 112),
      leaf('modules', 'src', 160),
      leaf('seedwork', 'src', 148),
      last('dataclasses'),
      last('fastapi'),
    ]
    const edges: LayoutEdge[] = [
      { id: 'api>modules', source: 'api', target: 'modules' },
      { id: 'modules>seedwork', source: 'modules', target: 'seedwork' },
      { id: 'api>fastapi', source: 'api', target: 'fastapi' },
      { id: 'modules>dataclasses', source: 'modules', target: 'dataclasses' },
    ]

    const result = await layoutWithElk(elk, inputOf(nodes, undefined, edges))

    const centres = ['api', 'modules', 'seedwork'].map((id) => {
      const box = boxOf(result, id)
      return box.x + box.width / 2
    })
    expect(centres[1]).toBeCloseTo(centres[0] ?? 0, 6)
    expect(centres[2]).toBeCloseTo(centres[0] ?? 0, 6)
  })

  it('packs many outside packages in rows, not in one long row', async () => {
    const outside = Array.from({ length: 12 }, (_, index) =>
      last(`ext${index}`),
    )

    const result = await layoutWithElk(elk, inputOf([leaf('a'), ...outside]))

    const boxes = boxesOf(
      result,
      outside.map((node) => node.id),
    )
    const list = [...boxes.values()]
    expect(new Set(list.map((box) => box.y)).size).toBeGreaterThan(1)
    const right = Math.max(...list.map((box) => box.x + box.width))
    expect(right).toBeLessThan(12 * (100 + 24))
    expect(minimumGap(boxes)).toBeGreaterThanOrEqual(24 - 1e-6)
  })

  describe('the order of the outside packages', () => {
    /** The nodes in reading order: top to bottom, then left to right. */
    const readingOrder = (result: LayoutResult, ids: readonly string[]) =>
      [...ids].sort((a, b) => {
        const first = at(result, a)
        const second = at(result, b)
        return first.y - second.y || first.x - second.x
      })
    const centreX = (result: LayoutResult, id: string) => {
      const box = boxOf(result, id)
      return box.x + box.width / 2
    }

    it('follows where the packages that import them stand', async () => {
      // ELK stands the importers r, q, p from left to right (the reverse of the input), so the
      // outside packages in the order of their names (a1, a2, a3) would cross every import
      const nodes = [
        leaf('p'),
        leaf('q'),
        leaf('r'),
        last('a1'),
        last('a2'),
        last('a3'),
      ]
      const edges: LayoutEdge[] = [
        { id: 'p>a1', source: 'p', target: 'a1' },
        { id: 'q>a2', source: 'q', target: 'a2' },
        { id: 'r>a3', source: 'r', target: 'a3' },
      ]

      const result = await layoutWithElk(elk, inputOf(nodes, undefined, edges))

      expect(readingOrder(result, ['p', 'q', 'r'])).toEqual(['r', 'q', 'p'])
      expect(readingOrder(result, ['a1', 'a2', 'a3'])).toEqual([
        'a3',
        'a2',
        'a1',
      ])
    })

    it('measures an importer inside a group from the top of the map, not from its group', async () => {
      // `m` is 62 px in from its group's edge, left of the middle of the wide `r`, but the group
      // stands right of `r`: so `m`'s package goes after `r`'s
      const nodes = [
        group('g'),
        leaf('m', 'g'),
        leaf('r', null, 400, 40),
        last('a-of-m'),
        last('b-of-r'),
      ]
      const edges: LayoutEdge[] = [
        { id: 'm>a-of-m', source: 'm', target: 'a-of-m' },
        { id: 'r>b-of-r', source: 'r', target: 'b-of-r' },
      ]

      const result = await layoutWithElk(elk, inputOf(nodes, undefined, edges))

      expect(centreX(result, 'g')).toBeGreaterThan(centreX(result, 'r'))
      expect(readingOrder(result, ['a-of-m', 'b-of-r'])).toEqual([
        'b-of-r',
        'a-of-m',
      ])
    })

    it('breaks a tie by name, whatever order the input gives', async () => {
      const edges: LayoutEdge[] = [
        { id: 'm>b', source: 'm', target: 'b' },
        { id: 'm>a', source: 'm', target: 'a' },
      ]
      const forward = await layoutWithElk(
        elk,
        inputOf([leaf('m'), last('b'), last('a')], undefined, edges),
      )
      const reversed = await layoutWithElk(
        elk,
        inputOf([leaf('m'), last('a'), last('b')], undefined, edges),
      )

      expect(readingOrder(forward, ['a', 'b'])).toEqual(['a', 'b'])
      expect(reversed.positions).toEqual(forward.positions)
    })

    it('puts a package nothing imports after the ones that are imported', async () => {
      const nodes = [leaf('m'), last('a-unused'), last('z-used')]
      const edges: LayoutEdge[] = [
        { id: 'm>z-used', source: 'm', target: 'z-used' },
      ]

      const result = await layoutWithElk(elk, inputOf(nodes, undefined, edges))

      expect(readingOrder(result, ['a-unused', 'z-used'])).toEqual([
        'z-used',
        'a-unused',
      ])
    })

    it('does not lay out twice for a single outside package', async () => {
      const asked = recorded()
      await layoutWithElk(
        asked.elk,
        inputOf([leaf('m'), last('x')], undefined, [
          { id: 'm>x', source: 'm', target: 'x' },
        ]),
      )
      expect(asked.graphs).toHaveLength(1)
    })
  })

  it('puts every node marked last below the lowest of the rest, whoever imports it', async () => {
    // `a` imports `x`, and so does `m`, which is inside the group `p`; without the constraint ELK
    // puts `x` in the layer after its importer, beside `b`, well above `c` and the group's foot
    const nodes = [
      leaf('a'),
      leaf('b'),
      leaf('c'),
      group('p'),
      leaf('m1', 'p'),
      leaf('m2', 'p'),
      leaf('m3', 'p'),
      last('x'),
      last('y'),
    ]
    const edges: LayoutEdge[] = [
      { id: 'a>b', source: 'a', target: 'b' },
      { id: 'b>c', source: 'b', target: 'c' },
      { id: 'a>x', source: 'a', target: 'x' },
      { id: 'b>y', source: 'b', target: 'y' },
      { id: 'm1>m2', source: 'm1', target: 'm2' },
      { id: 'm2>m3', source: 'm2', target: 'm3' },
      { id: 'm1>x', source: 'm1', target: 'x' },
    ]

    const result = await layoutWithElk(elk, inputOf(nodes, undefined, edges))

    const lowest = Math.max(
      ...['a', 'b', 'c', 'p'].map((id) => {
        const box = boxOf(result, id)
        return box.y + box.height
      }),
    )
    for (const id of ['x', 'y']) {
      expect(at(result, id).y).toBeGreaterThanOrEqual(lowest)
    }
  })

  it('gives the same positions for the same input', async () => {
    const graph = codeMapFixture({ open: ['p0', 'p1'] })
    const first = await layoutWithElk(elk, inputFor(graph))
    const second = await layoutWithElk(new ELK(), inputFor(graph))
    expect(second.positions).toEqual(first.positions)
    expect(second.sizes).toEqual(first.sizes)
  })

  it('ignores an edge between a node and the group that holds it', async () => {
    const nodes = [group('p'), leaf('a', 'p'), leaf('b', 'p'), leaf('c')]
    const edges: LayoutEdge[] = [{ id: 'e1', source: 'a', target: 'c' }]
    const plain = await layoutWithElk(elk, inputOf(nodes, undefined, edges))
    const withUp = await layoutWithElk(
      elk,
      inputOf(nodes, undefined, [
        ...edges,
        { id: 'e2', source: 'a', target: 'p' },
      ]),
    )
    expect(withUp.positions).toEqual(plain.positions)
  })

  it('refuses an edge to a node that is not in the layout', async () => {
    await expect(
      layoutWithElk(
        elk,
        inputOf([leaf('a')], undefined, [
          { id: 'e1', source: 'a', target: 'ghost' },
        ]),
      ),
    ).rejects.toThrow('e1 names a node that is not in the layout: ghost')
  })
})

// The structural grouping is more groups and more edges between them than a package tree: outlines
// inside outlines, relations between two outlines, and imports between a module and an outline's
// neighbour. ELK is asked to lay it out as it is, and must hold every node inside its outline.
describe('layoutWithElk, a structural model’s outlines', () => {
  const laid = (code: CodeMapInput, model: StructuralInput) => {
    const graph = projectStructural(code, model, structuralOptions())
    return { graph, input: { ...layoutInputOf(graph), previous: new Map() } }
  }

  it('lays out py-ddd’s components, each module inside its outline and its parts inside theirs', async () => {
    const { graph, input } = laid(dddCode, dddModel)

    const result = await layoutWithElk(elk, input)

    for (const node of graph.nodes) {
      expect(result.positions.has(node.id)).toBe(true)
      expect(result.sizes.has(node.id)).toBe(true)
    }
    for (const node of input.nodes.filter((each) => each.isGroup)) {
      const size = sizeOf(result, node.id)
      for (const child of input.nodes.filter(
        (each) => each.parent === node.id,
      )) {
        const box = boxOf(result, child.id)
        expect(box.x).toBeGreaterThanOrEqual(12)
        expect(box.y).toBeGreaterThanOrEqual(32)
        expect(box.x + box.width).toBeLessThanOrEqual(size.width)
        expect(box.y + box.height).toBeLessThanOrEqual(size.height)
      }
    }
    // siblings keep their gap, in the outlines and at the top
    for (const frame of [
      null,
      ...input.nodes.filter((n) => n.isGroup).map((n) => n.id),
    ]) {
      expect(
        minimumGap(boxesOf(result, idsUnder(input.nodes, frame))),
      ).toBeGreaterThanOrEqual(24 - 1e-6)
    }
  })

  it('lays out py-flat’s, with an unrealized component and the modules no component lists', async () => {
    const { graph, input } = laid(flatCode, flatModel)

    const result = await layoutWithElk(elk, input)

    expect([...result.positions.keys()].sort()).toEqual(
      graph.nodes.map((node) => node.id).sort(),
    )
  })

  it('lays out each component as one node with the code off', async () => {
    const graph = projectStructural(
      dddCode,
      dddModel,
      structuralOptions({ code: false }),
    )

    const result = await layoutWithElk(elk, {
      ...layoutInputOf(graph),
      previous: new Map(),
    })

    expect(result.positions.size).toBe(graph.nodes.length)
    expect(
      minimumGap(
        boxesOf(
          result,
          graph.nodes.map((n) => n.id),
        ),
      ),
    ).toBeGreaterThanOrEqual(24 - 1e-6)
  })
})

describe('layoutWithElk, anchored to the previous layout', () => {
  /** What the rules say a change must do to the nodes of one frame, from the layouts around it. */
  function expectRigidShifts(
    before: LayoutResult,
    after: LayoutResult,
    frame: readonly string[],
    grown: readonly string[],
  ) {
    for (const id of frame) {
      const from = boxOf(before, id)
      let dx = 0
      let dy = 0
      for (const other of grown) {
        const old = boxOf(before, other)
        const now = boxOf(after, other)
        if (from.x >= old.x + old.width)
          dx += Math.max(0, now.width - old.width)
        if (from.y >= old.y + old.height)
          dy += Math.max(0, now.height - old.height)
      }
      expect(at(after, id)).toEqual({ x: from.x + dx, y: from.y + dy })
    }
  }

  it('keeps every other node in place when a package expands', async () => {
    const open = codeMapFixture({ open: ['p0', 'p1'] })
    const before = await layoutWithElk(elk, inputFor(open))
    const expanded = codeMapFixture({ open: ['p0', 'p1', 'p3'] })
    const after = await layoutWithElk(elk, inputFor(expanded, before))

    const top = idsUnder(open.nodes, null)
    const others = top.filter((id) => id !== 'p3')
    // S2, S3: what is not right of or below p3 has not moved; the rest moved by p3's growth
    expectRigidShifts(before, after, others, ['p3'])
    expect(at(after, 'p3')).toEqual(at(before, 'p3'))
    expect(sizeOf(after, 'p3').width).toBeGreaterThan(
      sizeOf(before, 'p3').width,
    )
    // nothing inside the groups that were already open moved
    for (const id of [
      ...idsUnder(open.nodes, 'p0'),
      ...idsUnder(open.nodes, 'p1'),
    ])
      expect(at(after, id)).toEqual(at(before, id))
    // S4, S5: order kept, siblings still 24 px apart
    expect(
      flippedPairs(boxesOf(before, others), boxesOf(after, others)),
    ).toEqual([])
    expect(minimumGap(boxesOf(after, top))).toBeGreaterThanOrEqual(24 - 1e-6)
  })

  it('moves no existing node when a module is added', async () => {
    const before = await layoutWithElk(
      elk,
      inputFor(codeMapFixture({ open: ['p0', 'p1'] })),
    )
    const graph = codeMapFixture({ open: ['p0', 'p1'], added: ['t10'] })
    const after = await layoutWithElk(elk, inputFor(graph, before))
    for (const [id, position] of before.positions)
      expect(at(after, id)).toEqual(position)
    // S5: the new module is clear of every other top-level node
    const top = idsUnder(graph.nodes, null)
    expect(minimumGap(boxesOf(after, top))).toBeGreaterThanOrEqual(24 - 1e-6)
  })

  it('moves nothing inside a group a module is added to, and its siblings only as it grows', async () => {
    const before = await layoutWithElk(
      elk,
      inputFor(codeMapFixture({ open: ['p0', 'p1'] })),
    )
    const graph = codeMapFixture({ open: ['p0', 'p1'], added: ['p1.m10'] })
    const after = await layoutWithElk(elk, inputFor(graph, before))
    for (const id of idsUnder(graph.nodes, 'p1').filter((m) => m !== 'p1.m10'))
      expect(at(after, id)).toEqual(at(before, id))
    for (const id of idsUnder(graph.nodes, 'p0'))
      expect(at(after, id)).toEqual(at(before, id))
    const top = idsUnder(graph.nodes, null)
    expectRigidShifts(before, after, top, ['p0', 'p1'])
    const inside = boxesOf(after, idsUnder(graph.nodes, 'p1'))
    expect(minimumGap(inside)).toBeGreaterThanOrEqual(24 - 1e-6)
  })

  it('grows the outer group, and moves its siblings, when a group inside it opens', async () => {
    const edges: LayoutEdge[] = [
      { id: 'e1', source: 'I', target: 'J' },
      { id: 'e2', source: 'O', target: 'R' },
    ]
    const closed = [
      group('O'),
      leaf('I', 'O', 160, 40),
      leaf('J', 'O'),
      leaf('R'),
    ]
    const opened = [
      group('O'),
      group('I', 'O'),
      leaf('i1', 'I'),
      leaf('i2', 'I'),
      leaf('i3', 'I'),
      leaf('J', 'O'),
      leaf('R'),
    ]
    const before = await layoutWithElk(elk, inputOf(closed, undefined, edges))
    const after = await layoutWithElk(elk, inputOf(opened, before, edges))

    expect(sizeOf(after, 'I').width).toBeGreaterThan(sizeOf(before, 'I').width)
    expect(at(after, 'I')).toEqual(at(before, 'I'))
    // inside O, J moves with I's growth; O grows to hold both; R moves with O's growth
    expectRigidShifts(before, after, ['J'], ['I'])
    expect(sizeOf(after, 'O').height).toBeGreaterThanOrEqual(
      sizeOf(before, 'O').height,
    )
    expectRigidShifts(before, after, ['R'], ['O'])
    const inside = boxesOf(after, ['I', 'J'])
    expect(minimumGap(inside)).toBeGreaterThanOrEqual(24 - 1e-6)
    expect(minimumGap(boxesOf(after, ['O', 'R']))).toBeGreaterThanOrEqual(
      24 - 1e-6,
    )
  })

  it('puts everything back, the outer group’s size too, when the group inside it closes again (S8)', async () => {
    const edges: LayoutEdge[] = [
      { id: 'e1', source: 'I', target: 'J' },
      { id: 'e2', source: 'O', target: 'R' },
    ]
    const closed = [
      group('O'),
      leaf('I', 'O', 160, 40),
      leaf('J', 'O'),
      leaf('R'),
    ]
    const opened = [
      group('O'),
      group('I', 'O'),
      leaf('i1', 'I'),
      leaf('i2', 'I'),
      leaf('i3', 'I'),
      leaf('J', 'O'),
      leaf('R'),
    ]
    const before = await layoutWithElk(elk, inputOf(closed, undefined, edges))
    const open = await layoutWithElk(elk, inputOf(opened, before, edges))
    expect(sizeOf(open, 'O')).not.toEqual(sizeOf(before, 'O'))

    const after = await layoutWithElk(elk, inputOf(closed, open, edges))
    expect(after.positions).toEqual(before.positions)
    expect(after.sizes).toEqual(before.sizes)
  })

  it('moves nothing when a module is added to a collapsed package', async () => {
    const before = await layoutWithElk(
      elk,
      inputFor(codeMapFixture({ open: ['p0', 'p1'] })),
    )
    const graph = codeMapFixture({ open: ['p0', 'p1'], added: ['p4.m10'] })
    const after = await layoutWithElk(elk, inputFor(graph, before))
    expect(after.positions).toEqual(before.positions)
    expect(after.sizes).toEqual(before.sizes)
  })

  it('keeps unchanged nodes in place across a tree update that removes one module', async () => {
    const before = await layoutWithElk(
      elk,
      inputFor(codeMapFixture({ open: ['p0', 'p1'] })),
    )
    const graph = codeMapFixture({
      open: ['p0', 'p1'],
      removed: ['p0.m3', 't2'],
    })
    const after = await layoutWithElk(elk, inputFor(graph, before))
    for (const node of graph.nodes)
      expect(at(after, node.id)).toEqual(at(before, node.id))
    // S9: the group keeps its size
    expect(sizeOf(after, 'p0')).toEqual(sizeOf(before, 'p0'))
  })

  it('places a new node without overlapping a kept one', async () => {
    const before = await layoutWithElk(
      elk,
      inputFor(codeMapFixture({ open: ['p0', 'p1'] })),
    )
    const graph = codeMapFixture({
      open: ['p0', 'p1'],
      added: ['t10', 't11', 'p0.m10'],
    })
    const after = await layoutWithElk(elk, inputFor(graph, before))
    for (const frame of [null, 'p0', 'p1']) {
      const boxes = boxesOf(after, idsUnder(graph.nodes, frame))
      expect(minimumGap(boxes)).toBeGreaterThanOrEqual(24 - 1e-6)
    }
  })
})

describe('answerLayoutRequest', () => {
  it('answers a request with its id and the layout', async () => {
    const input = inputFor(codeMapFixture({ open: ['p0'] }))
    const answer = await answerLayoutRequest(elk, { id: 7, input })
    const expected = await layoutWithElk(elk, input)
    expect(answer).toEqual({ id: 7, result: expected })
  })

  it('answers a layout that fails with its id and the message', async () => {
    const input = inputOf([leaf('a')], undefined, [
      { id: 'e1', source: 'a', target: 'ghost' },
    ])
    expect(await answerLayoutRequest(elk, { id: 8, input })).toEqual({
      id: 8,
      error: 'e1 names a node that is not in the layout: ghost',
    })
  })
})
