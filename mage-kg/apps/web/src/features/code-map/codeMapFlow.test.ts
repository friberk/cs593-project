import { Position } from '@xyflow/react'
import { describe, expect, it } from 'vitest'
import {
  flowOf,
  GROUP_TAB,
  type Laid,
  layoutInputOf,
  withDragging,
} from './codeMapFlow'
import { importPath } from './edges/importPath'
import { createSyncLayout } from './layout/syncLayout'
import { NODE_HEIGHT, nodeWidth } from './nodes/nodeVocabulary'
import {
  codeMap,
  cycleLayout,
  importEdge,
  modNode,
  options,
  pkgNode,
  srcLayout,
} from './projection/fixtures'
import { project } from './projection/project'
import {
  componentNodeId,
  projectStructural,
  UNMAPPED_NODE_ID,
} from './projection/structural'
import {
  dddCode,
  dddModel,
  flatCode,
  flatModel,
  structuralOptions,
} from './projection/structuralFixtures'
import type { StructuralInput } from './projection/structuralTypes'
import type { MapNodeKind, VisibleGraph } from './projection/types'

const graph = project(
  srcLayout,
  options({
    expanded: ['dir:src', 'py:pkg:shop'],
    showTests: true,
  }),
)

async function laidOut() {
  const result = await createSyncLayout().layout({
    ...layoutInputOf(graph),
    previous: new Map(),
  })
  return { graph, result }
}

describe('the layout input', () => {
  it('has a row for every visible node, at the size its name and marks need', () => {
    const { nodes } = layoutInputOf(graph)

    expect(nodes.map((node) => node.id)).toEqual(
      graph.nodes.map((node) => node.id),
    )
    for (const [index, node] of nodes.entries()) {
      expect(node.width).toBe(nodeWidth(graph.nodes[index]))
      expect(node.height).toBe(NODE_HEIGHT)
    }
  })

  it('puts each node in its group and marks the groups', () => {
    const { nodes } = layoutInputOf(graph)
    const byId = new Map(nodes.map((node) => [node.id, node]))

    expect(byId.get('dir:src')).toMatchObject({ parent: null, isGroup: true })
    expect(byId.get('py:pkg:shop')).toMatchObject({
      parent: 'dir:src',
      isGroup: true,
    })
    expect(byId.get('py:mod:shop.orders')).toMatchObject({
      parent: 'py:pkg:shop',
      isGroup: false,
    })
    expect(byId.get('py:ext:json')).toMatchObject({
      parent: null,
      isGroup: false,
    })
  })

  it('marks the outside packages, and only them, for the last layer', () => {
    const { nodes } = layoutInputOf(graph)

    const last = nodes.filter((node) => node.last === true).map((n) => n.id)

    expect(last).toEqual(
      graph.nodes.filter((n) => n.kind === 'external').map((n) => n.id),
    )
    expect(last).toContain('py:ext:json')
    expect(last).not.toContain('py:mod:shop.orders')
  })

  it('has every visible edge', () => {
    const { edges } = layoutInputOf(graph)

    expect(edges).toEqual(
      graph.edges.map(({ id, source, target }) => ({ id, source, target })),
    )
    expect(edges.length).toBeGreaterThan(0)
  })
})

describe('the React Flow nodes', () => {
  it('keep a parent before its children, in the projection order', async () => {
    const { nodes } = flowOf(await laidOut(), { selected: null })

    expect(nodes.map((node) => node.id)).toEqual(
      graph.nodes.map((node) => node.id),
    )
    for (const node of nodes) {
      if (node.parentId === undefined) continue
      expect(nodes.findIndex((each) => each.id === node.parentId)).toBeLessThan(
        nodes.indexOf(node),
      )
    }
  })

  it('sit where the layout put them, relative to their group, at the size it gave', async () => {
    const laid = await laidOut()
    const { nodes } = flowOf(laid, { selected: null })

    for (const node of nodes) {
      expect(node.position).toEqual(laid.result.positions.get(node.id))
      expect(node.width).toBe(laid.result.sizes.get(node.id)?.width)
      expect(node.height).toBe(laid.result.sizes.get(node.id)?.height)
      // the size is known, so React Flow need not wait to measure it before it fits the view
      expect(node.measured).toEqual({
        width: node.width,
        height: node.height,
      })
    }
    expect(
      nodes.find((node) => node.id === 'py:mod:shop.orders'),
    ).toMatchObject({ parentId: 'py:pkg:shop' })
  })

  it('never use a node type that React Flow styles itself', async () => {
    // Its stylesheet gives the wrapper of a `default`, `input`, `output` or `group` node a fill, a
    // border and 10px of padding, which showed through every open package in a real browser.
    const { nodes } = flowOf(await laidOut(), { selected: null })

    const reserved = new Set(['default', 'input', 'output', 'group'])
    expect(
      nodes.filter((node) => reserved.has(node.type ?? 'default')),
    ).toEqual([])
  })

  it('use a container node for an open package or folder and the kind otherwise', async () => {
    const { nodes } = flowOf(await laidOut(), { selected: null })
    const typeOf = (id: string) => nodes.find((node) => node.id === id)?.type

    expect(typeOf('dir:src')).toBe('container')
    expect(typeOf('py:pkg:shop')).toBe('container')
    expect(typeOf('py:pkg:shop.models')).toBe('package')
    expect(typeOf('dir:scripts')).toBe('directory')
    expect(typeOf('py:mod:shop.orders')).toBe('module')
    expect(typeOf('py:ext:json')).toBe('external')
  })

  it('carry handles on the middle of their top and bottom edges', async () => {
    const { nodes } = flowOf(await laidOut(), { selected: null })
    const node = nodes.find((each) => each.id === 'py:ext:json')
    const width = node?.width ?? 0
    const height = node?.height ?? 0

    expect(node?.handles).toEqual([
      expect.objectContaining({
        type: 'target',
        position: Position.Top,
        x: width / 2 - 3,
        y: -3,
      }),
      expect.objectContaining({
        type: 'source',
        position: Position.Bottom,
        x: width / 2 - 3,
        y: height - 3,
      }),
      // the pair an import that runs back up uses, on the facing sides
      expect.objectContaining({
        id: 'up-out',
        type: 'source',
        position: Position.Top,
        x: width / 2 - 3,
        y: -3,
      }),
      expect.objectContaining({
        id: 'up-in',
        type: 'target',
        position: Position.Bottom,
        x: width / 2 - 3,
        y: height - 3,
      }),
    ])
  })

  it('know their place among their siblings', async () => {
    const { nodes } = flowOf(await laidOut(), { selected: null })
    const placeOf = (id: string) =>
      nodes.find((node) => node.id === id)?.data.place

    expect(placeOf('dir:src')).toEqual({ level: 1, setSize: 6, position: 2 })
    expect(placeOf('py:pkg:shop')).toEqual({
      level: 2,
      setSize: 1,
      position: 1,
    })
    expect(placeOf('py:mod:shop.payments')).toEqual({
      level: 3,
      setSize: 3,
      position: 3,
    })
  })

  it('mark the selected node', async () => {
    const { nodes } = flowOf(await laidOut(), { selected: 'py:ext:json' })

    expect(
      nodes.filter((node) => node.selected).map((node) => node.id),
    ).toEqual(['py:ext:json'])
  })

  it('move in one 200ms motion when asked to animate, and not at all under reduced motion', async () => {
    // the make-room shift of an expand and a reset: the wrapper's transform is what changes
    const { nodes } = flowOf(await laidOut(), { selected: null, animate: true })

    for (const node of nodes) {
      expect(node.className).toContain('transition-transform')
      expect(node.className).toContain('duration-200')
      expect(node.className).toContain('motion-reduce:transition-none')
    }
  })

  it('move with the view’s ease, which is a token and not a curve written in the class', async () => {
    const { nodes } = flowOf(await laidOut(), { selected: null, animate: true })

    for (const node of nodes) {
      expect(node.className).toContain('ease-view')
      expect(node.className).not.toContain('bezier')
    }
  })

  it('wear a grab hand in Pan mode, closed while pressed, and no cursor of their own otherwise', async () => {
    const pan = flowOf(await laidOut(), { selected: null, pan: true })
    const select = flowOf(await laidOut(), { selected: null })

    for (const node of pan.nodes) {
      expect(node.className).toContain('cursor-grab')
      expect(node.className).toContain('active:cursor-grabbing')
    }
    for (const node of select.nodes) {
      expect(node.className ?? '').not.toContain('cursor-')
    }
  })

  it('keep their motion in Pan mode, beside the grab hand', async () => {
    const { nodes } = flowOf(await laidOut(), {
      selected: null,
      pan: true,
      animate: true,
    })

    for (const node of nodes) {
      expect(node.className).toContain('transition-transform')
      expect(node.className).toContain('cursor-grab')
    }
  })

  it('do not move in a motion unless asked: a first layout and a return are placed, not moved', async () => {
    const { nodes } = flowOf(await laidOut(), { selected: null })

    for (const node of nodes) {
      expect(node.className ?? '').not.toContain('transition')
    }
  })

  it('leave being dragged to the canvas (its mode and its lock), and are never connected or deleted', async () => {
    const { nodes } = flowOf(await laidOut(), { selected: null })

    expect(
      nodes.every(
        (node) =>
          node.draggable === undefined &&
          node.connectable === false &&
          node.deletable === false,
      ),
    ).toBe(true)
  })

  it('drag a group only by its tab, and any other node by itself', async () => {
    const { nodes } = flowOf(await laidOut(), { selected: null })
    const handleOf = (id: string) =>
      nodes.find((node) => node.id === id)?.dragHandle

    expect(handleOf('dir:src')).toBe(`.${GROUP_TAB}`)
    expect(handleOf('py:pkg:shop')).toBe(`.${GROUP_TAB}`)
    expect(handleOf('py:mod:shop.orders')).toBeUndefined()
  })
})

describe('the node being dragged', () => {
  it('is drawn where the pointer has it, and without the motion', async () => {
    const { nodes } = flowOf(await laidOut(), {
      selected: null,
      animate: true,
    })
    const dragged = withDragging(
      nodes,
      new Map([['py:mod:shop.orders', { x: 300.5, y: -20 }]]),
    ).find((node) => node.id === 'py:mod:shop.orders')

    expect(dragged?.position).toEqual({ x: 300.5, y: -20 })
    expect(dragged?.className ?? '').not.toContain('transition')
  })

  it('leaves every other node as it was, the same node, so only the dragged one is drawn again', async () => {
    const { nodes } = flowOf(await laidOut(), {
      selected: null,
      animate: true,
    })
    const moved = withDragging(
      nodes,
      new Map([['py:mod:shop.orders', { x: 300.5, y: -20 }]]),
    )

    for (const [index, node] of moved.entries())
      if (node.id !== 'py:mod:shop.orders') expect(node).toBe(nodes[index])
    expect(withDragging(nodes, new Map())).toBe(nodes)
  })
})

describe('the node that takes focus', () => {
  it('is the one asked for, and no other', async () => {
    const { nodes } = flowOf(await laidOut(), {
      selected: null,
      takeFocus: 'py:pkg:shop',
    })

    expect(
      nodes.filter((node) => node.data.takeFocus).map((node) => node.id),
    ).toEqual(['py:pkg:shop'])
  })

  it('is none unless one is asked for', async () => {
    const { nodes } = flowOf(await laidOut(), { selected: 'py:pkg:shop' })

    expect(nodes.some((node) => node.data.takeFocus)).toBe(false)
  })
})

describe('the tab stop', () => {
  it('is the first node when nothing is selected or focused', async () => {
    const { nodes } = flowOf(await laidOut(), { selected: null })

    expect(
      nodes.filter((node) => node.data.tabbable).map((node) => node.id),
    ).toEqual([nodes[0]?.id])
  })

  it('is the selected node when nothing was focused', async () => {
    const { nodes } = flowOf(await laidOut(), { selected: 'py:ext:json' })

    expect(
      nodes.filter((node) => node.data.tabbable).map((node) => node.id),
    ).toEqual(['py:ext:json'])
  })

  it('is the node that last had focus, if it is still there', async () => {
    const laid = await laidOut()
    const focused = flowOf(laid, {
      selected: 'py:ext:json',
      focused: 'py:mod:shop.orders',
    })
    const gone = flowOf(laid, { selected: 'py:ext:json', focused: 'py:gone' })

    expect(
      focused.nodes.filter((node) => node.data.tabbable).map((n) => n.id),
    ).toEqual(['py:mod:shop.orders'])
    expect(
      gone.nodes.filter((node) => node.data.tabbable).map((n) => n.id),
    ).toEqual(['py:ext:json'])
  })
})

describe('the React Flow edges', () => {
  it('are the visible edges, hidden from assistive technology', async () => {
    const { edges } = flowOf(await laidOut(), { selected: null })

    expect(edges.map((edge) => edge.id)).toEqual(
      graph.edges.map((edge) => edge.id),
    )
    expect(edges.every((edge) => edge.type === 'import')).toBe(true)
    expect(edges.every((edge) => edge.domAttributes?.['aria-hidden'])).toBe(
      true,
    )
  })

  it('carry their count and whether they are type-only', async () => {
    const { edges } = flowOf(await laidOut(), { selected: null })
    const typeOnly = graph.edges.find((edge) => edge.typeOnly)
    const counted = graph.edges.find((edge) => edge.count > 1)

    expect(edges.find((edge) => edge.id === typeOnly?.id)?.data).toMatchObject({
      typeOnly: true,
    })
    expect(edges.find((edge) => edge.id === counted?.id)?.data).toMatchObject({
      count: counted?.count,
    })
  })

  it('end in a small closed arrowhead, in ink on the selected node’s edges', async () => {
    const { edges } = flowOf(await laidOut(), { selected: 'py:ext:json' })

    for (const edge of edges) {
      expect(edge.markerEnd).toMatchObject({
        type: 'arrowclosed',
        // React Flow's marker is drawn in a 20-unit box that is scaled by the stroke width: ReUI's
        // 12 units on a 1px stroke is an arrow about 3px long and 4.8px wide
        width: 12,
        height: 12,
      })
    }
    const ink = edges.filter((edge) => edge.data?.active)
    expect(ink.length).toBeGreaterThan(0)
    for (const edge of ink) {
      expect(edge.markerEnd).toMatchObject({
        color: 'var(--graph-edge-active)',
      })
    }
  })

  it('are active when they touch the selected node', async () => {
    const { edges } = flowOf(await laidOut(), { selected: 'py:ext:json' })
    const active = edges.filter((edge) => edge.data?.active)

    expect(active.length).toBeGreaterThan(0)
    expect(
      active.every(
        (edge) =>
          edge.source === 'py:ext:json' || edge.target === 'py:ext:json',
      ),
    ).toBe(true)
    expect(
      edges
        .filter((edge) => !edge.data?.active)
        .every(
          (edge) =>
            edge.source !== 'py:ext:json' && edge.target !== 'py:ext:json',
        ),
    ).toBe(true)
  })

  it('put the active ones last, so they paint over the others', async () => {
    // equal layers paint in document order, so the last edges are on top
    const { edges } = flowOf(await laidOut(), { selected: 'py:ext:json' })

    const firstActive = edges.findIndex((edge) => edge.data?.active)
    expect(firstActive).toBeGreaterThan(-1)
    expect(edges.slice(firstActive).every((edge) => edge.data?.active)).toBe(
      true,
    )
  })

  it('keep the projection order among the others', async () => {
    const { edges } = flowOf(await laidOut(), { selected: 'py:ext:json' })

    const idle = edges.filter((edge) => !edge.data?.active).map((e) => e.id)
    expect(idle).toEqual(
      graph.edges.map((e) => e.id).filter((id) => idle.includes(id)),
    )
  })

  it('set no z-index of their own', async () => {
    const { edges } = flowOf(await laidOut(), { selected: 'py:ext:json' })

    expect(edges.every((edge) => edge.zIndex === undefined)).toBe(true)
  })
})

describe('the handles of an import that runs back up', () => {
  /** A layout written out by hand: `id: [x, y]` relative to the parent, every node 112 by 32. */
  function placed(
    map: VisibleGraph,
    at: Record<string, [number, number]>,
  ): Laid {
    const sizes = new Map(
      map.nodes.map((node) => [node.id, { width: 112, height: 32 }]),
    )
    return {
      graph: map,
      result: {
        positions: new Map(
          Object.entries(at).map(([id, [x, y]]) => [id, { x, y }]),
        ),
        sizes,
        memory: { sizes, parents: new Map(), expansions: new Map() },
      },
    }
  }
  const edgeOf = (
    edges: ReturnType<typeof flowOf>['edges'],
    from: string,
    to: string,
  ) => edges.find((edge) => edge.id === JSON.stringify([from, to]))

  it('leave the top of the importer and enter the bottom of what it imports', () => {
    const loop = project(cycleLayout, options({ expanded: ['py:pkg:loop'] }))
    const { edges } = flowOf(
      placed(loop, {
        'py:pkg:loop': [0, 0],
        'py:mod:loop.a': [12, 40],
        'py:mod:loop.b': [12, 120],
        'py:mod:loop.c': [12, 200],
        'py:ext:os': [0, 400],
        'py:ext:requests': [140, 400],
      }),
      { selected: null },
    )

    // b imports a, which lies wholly above it
    expect(edgeOf(edges, 'py:mod:loop.b', 'py:mod:loop.a')).toMatchObject({
      sourceHandle: 'up-out',
      targetHandle: 'up-in',
    })
    // a imports b, and b imports c: both run down, on the default handles
    for (const [from, to] of [
      ['py:mod:loop.a', 'py:mod:loop.b'],
      ['py:mod:loop.b', 'py:mod:loop.c'],
      ['py:mod:loop.a', 'py:ext:os'],
    ] as const) {
      const down = edgeOf(edges, from, to)
      expect(down?.sourceHandle ?? null).toBeNull()
      expect(down?.targetHandle ?? null).toBeNull()
    }
  })

  describe('the dots', () => {
    // b imports a (up) and c imports b (up): the up lanes sit 6px off the middle of a node, so
    // they end in their arrow alone and only the down handles are ever drawn as dots
    const loop = project(cycleLayout, options({ expanded: ['py:pkg:loop'] }))
    const at = placed(loop, {
      'py:pkg:loop': [0, 0],
      'py:mod:loop.a': [12, 40],
      'py:mod:loop.b': [12, 120],
      'py:mod:loop.c': [12, 200],
      'py:ext:os': [0, 400],
      'py:ext:requests': [140, 400],
    })
    const metOf = (selected: string | null) => {
      const { nodes } = flowOf(at, { selected })
      return (id: string) => nodes.find((node) => node.id === id)?.data.met
    }

    it('are only where a down import meets a node, and nowhere else', () => {
      const met = metOf(null)

      // a imports b and os (down): it leaves by its bottom; b's way back up to a draws nothing
      expect(met('py:mod:loop.a')).toEqual({ in: false, out: true })
      // b is imported by a from above and imports c
      expect(met('py:mod:loop.b')).toEqual({ in: true, out: true })
      // an outside package is only imported
      expect(met('py:ext:os')).toEqual({ in: true, out: false })
      // the package group has no import of its own
      expect(met('py:pkg:loop')).toEqual({ in: false, out: false })
    })

    it('sit where a down import ends: centred on its line, which stops at the dot’s outer rim', () => {
      const { nodes } = flowOf(at, { selected: null })
      // React Flow ends an edge on the middle of the outer side of a handle's box
      const handle = (id: string, type: 'source' | 'target') => {
        const node = nodes.find((each) => each.id === id)
        const box = node?.handles?.find(
          (each) => each.type === type && each.id === undefined,
        )
        if (node === undefined || box === undefined) throw new Error(id)
        return {
          node,
          box: {
            x: box.x,
            y: box.y,
            width: box.width ?? 0,
            height: box.height ?? 0,
          },
        }
      }
      const from = handle('py:mod:loop.a', 'source')
      const to = handle('py:mod:loop.b', 'target')
      const ends = {
        sourceX: from.node.position.x + from.box.x + from.box.width / 2,
        sourceY: from.node.position.y + from.box.y + from.box.height,
        targetX: to.node.position.x + to.box.x + to.box.width / 2,
        targetY: to.node.position.y + to.box.y,
      }

      const { path } = importPath({
        ...ends,
        sourcePosition: Position.Bottom,
        targetPosition: Position.Top,
        clearance: 80,
        side: 1,
      })

      const numbers = (path.match(/-?\d+(?:\.\d+)?/g) ?? []).map(Number)
      expect(numbers.slice(0, 2)).toEqual([ends.sourceX, ends.sourceY])
      expect(numbers.slice(-2)).toEqual([ends.targetX, ends.targetY])
      // the dot is the handle's box: its middle is on the line, and the line stops on its rim
      const centre = (h: typeof from) => ({
        x: h.node.position.x + h.box.x + h.box.width / 2,
        y: h.node.position.y + h.box.y + h.box.height / 2,
      })
      expect(centre(from).x).toBe(ends.sourceX)
      expect(centre(from).y).toBe(ends.sourceY - 3)
      expect(centre(to).x).toBe(ends.targetX)
      expect(centre(to).y).toBe(ends.targetY + 3)
      // and that is the node's own edge: the dot's middle is on the node's bottom and top
      expect(centre(from).y).toBe(
        from.node.position.y + (from.node.height ?? 0),
      )
      expect(centre(to).y).toBe(to.node.position.y)
    })

    it('are the same whichever node is selected: there is one style, so selecting changes none', () => {
      const ids = [
        'py:pkg:loop',
        'py:mod:loop.a',
        'py:mod:loop.b',
        'py:mod:loop.c',
        'py:ext:os',
        'py:ext:requests',
      ]
      const plain = metOf(null)
      const selected = metOf('py:mod:loop.a')

      for (const id of ids) expect(selected(id), id).toEqual(plain(id))
    })
  })

  it('read a node’s place from the top of the map, through the groups it is in', () => {
    // `x` is inside `p`, which is far down: a position taken from `x` alone (32) would put it above `z`
    const nested = project(
      codeMap(
        [
          modNode('py:mod:z'),
          pkgNode('py:pkg:p'),
          modNode('py:mod:p.x', 'py:pkg:p'),
        ],
        [
          importEdge('py:mod:z', 'py:mod:p.x'),
          importEdge('py:mod:p.x', 'py:mod:z'),
        ],
      ),
      options({ expanded: ['py:pkg:p'] }),
    )
    const { edges } = flowOf(
      placed(nested, {
        'py:mod:z': [0, 100],
        'py:pkg:p': [0, 300],
        'py:mod:p.x': [12, 32],
      }),
      { selected: null },
    )

    expect(
      edgeOf(edges, 'py:mod:z', 'py:mod:p.x')?.sourceHandle ?? null,
    ).toBeNull()
    expect(edgeOf(edges, 'py:mod:p.x', 'py:mod:z')).toMatchObject({
      sourceHandle: 'up-out',
      targetHandle: 'up-in',
    })
  })

  it('keep the default handles when the two nodes are level, however they face', () => {
    const loop = project(cycleLayout, options({ expanded: ['py:pkg:loop'] }))
    const { edges } = flowOf(
      placed(loop, {
        'py:pkg:loop': [0, 0],
        'py:mod:loop.a': [12, 40],
        // a's bottom is 72, and b's top is 72: b is not wholly below a
        'py:mod:loop.b': [140, 72],
        'py:mod:loop.c': [12, 200],
        'py:ext:os': [0, 400],
        'py:ext:requests': [140, 400],
      }),
      { selected: null },
    )

    expect(
      edgeOf(edges, 'py:mod:loop.b', 'py:mod:loop.a')?.sourceHandle ?? null,
    ).toBeNull()
  })
})

// The structural grouping (Phase 5A): `py-ddd` regrouped by its model's components.
describe('the structural grouping in React Flow', () => {
  const lens = projectStructural(dddCode, dddModel, structuralOptions())
  const component = componentNodeId

  async function lensLaid(graphOf: VisibleGraph<MapNodeKind> = lens) {
    const result = await createSyncLayout().layout({
      ...layoutInputOf(graphOf),
      previous: new Map(),
    })
    return { graph: graphOf, result }
  }
  const byId = <T extends { id: string }>(items: readonly T[], id: string) =>
    items.find((item) => item.id === id)
  const must = <T>(found: T | undefined): T => {
    if (found === undefined) throw new Error('not found')
    return found
  }
  const edgeId = (source: string, target: string) =>
    JSON.stringify([source, target])

  describe('the layout input', () => {
    it('holds an outline as a group of its parts and modules, at the width its name needs', () => {
      const { nodes } = layoutInputOf(lens)

      expect(byId(nodes, component('modules.catalog'))).toMatchObject({
        parent: null,
        isGroup: true,
        width: nodeWidth(must(byId(lens.nodes, component('modules.catalog')))),
      })
      expect(byId(nodes, component('modules.catalog.domain'))).toMatchObject({
        parent: component('modules.catalog'),
        isGroup: true,
      })
      expect(
        byId(nodes, 'py:mod:modules.catalog.domain.product'),
      ).toMatchObject({
        parent: component('modules.catalog.domain'),
        isGroup: false,
      })
    })

    it('puts the outside packages in the last layer, and nothing of the model there', () => {
      const { nodes } = layoutInputOf(lens)

      expect(
        nodes.filter((node) => node.last === true).map((node) => node.id),
      ).toEqual(['py:ext:dataclasses', 'py:ext:fastapi'])
    })

    it('is a leaf for a component that holds nothing drawn', () => {
      const alone = projectStructural(
        dddCode,
        dddModel,
        structuralOptions({ code: false }),
      )
      const { nodes } = layoutInputOf(alone)

      expect(nodes.every((node) => !node.isGroup)).toBe(true)
      expect(byId(nodes, component('modules.catalog'))).toMatchObject({
        parent: null,
        height: NODE_HEIGHT,
      })
    })
  })

  describe('the nodes', () => {
    it('are component nodes for an outline, open or not, and the code’s kinds otherwise', async () => {
      const { nodes } = flowOf(await lensLaid(), { selected: null })
      const typeOf = (id: string) => byId(nodes, id)?.type

      expect(typeOf(component('modules.catalog'))).toBe('component')
      expect(typeOf('py:mod:modules.catalog.domain.product')).toBe('module')
      expect(typeOf('py:ext:fastapi')).toBe('external')
      const alone = projectStructural(
        dddCode,
        dddModel,
        structuralOptions({ code: false }),
      )
      expect(
        byId(
          flowOf(await lensLaid(alone), { selected: null }).nodes,
          component('api'),
        )?.type,
      ).toBe('component')
      const flatGraph = projectStructural(
        flatCode,
        flatModel,
        structuralOptions(),
      )
      const flat = flowOf(await lensLaid(flatGraph), { selected: null }).nodes
      expect(byId(flat, UNMAPPED_NODE_ID)?.type).toBe('unmapped')
    })

    it('drag an open outline by its tab only, as a group', async () => {
      const { nodes } = flowOf(await lensLaid(), { selected: null })

      expect(byId(nodes, component('modules.catalog'))).toMatchObject({
        style: { pointerEvents: 'none' },
        dragHandle: `.${GROUP_TAB}`,
      })
      expect(byId(nodes, 'py:mod:api.main')?.dragHandle).toBeUndefined()
    })

    it('nest in their outline', async () => {
      const { nodes } = flowOf(await lensLaid(), { selected: null })

      expect(byId(nodes, component('modules.catalog.domain'))?.parentId).toBe(
        component('modules.catalog'),
      )
      expect(
        byId(nodes, 'py:mod:modules.catalog.domain.product')?.parentId,
      ).toBe(component('modules.catalog.domain'))
    })

    it('say which component two of one label are part of, and nothing of one that is alone', async () => {
      const { nodes } = flowOf(await lensLaid(), { selected: null })
      const apart = (id: string) => byId(nodes, id)?.data.apart

      expect(apart(component('modules.catalog.application'))).toBe('catalog')
      expect(apart(component('modules.ordering.application'))).toBe('ordering')
      expect(apart(component('modules.catalog.domain'))).toBeNull()
      expect(apart('py:mod:api.main')).toBeNull()
    })

    it('say the folder of two top-level components of one label', async () => {
      const twins: StructuralInput = {
        ...dddModel,
        components: dddModel.components.map((each) =>
          each.id === 'api' ? { ...each, label: 'seedwork' } : each,
        ),
      }
      const graphOf = projectStructural(dddCode, twins, structuralOptions())
      const { nodes } = flowOf(await lensLaid(graphOf), { selected: null })

      expect(byId(nodes, component('api'))?.data.apart).toBe('src/api')
      expect(byId(nodes, component('seedwork'))?.data.apart).toBe(
        'src/seedwork',
      )
    })

    it('say the folder, not the label, of two components whose parents share a label too', async () => {
      // catalog and ordering are both `core` now, so `application` in `core` is two components
      const cores: StructuralInput = {
        ...dddModel,
        components: dddModel.components.map((each) =>
          each.id === 'modules.catalog' || each.id === 'modules.ordering'
            ? { ...each, label: 'core' }
            : each,
        ),
      }
      const graphOf = projectStructural(dddCode, cores, structuralOptions())
      const { nodes } = flowOf(await lensLaid(graphOf), { selected: null })
      const apart = (id: string) => byId(nodes, id)?.data.apart

      expect(apart(component('modules.catalog.application'))).toBe(
        'src/modules/catalog/application',
      )
      expect(apart(component('modules.ordering.application'))).toBe(
        'src/modules/ordering/application',
      )
      // the two `core` themselves are told apart by their folders, as top-level ones are
      expect(apart(component('modules.catalog'))).toBe('src/modules/catalog')
      expect(apart(component('modules.ordering'))).toBe('src/modules/ordering')
      // a label that is its own, in a parent that is not, needs nothing
      expect(apart(component('modules.catalog.domain'))).toBeNull()
    })

    it('are dimmed, but for the selected component’s code and what it is part of', async () => {
      const { nodes } = flowOf(await lensLaid(), {
        selected: component('modules.catalog'),
      })
      const dimmed = nodes
        .filter((node) => node.data.dimmed)
        .map((node) => node.id)

      expect(dimmed.sort()).toEqual(
        [
          component('api'),
          'py:mod:api.__main__',
          'py:mod:api.main',
          'py:mod:api.routes',
          component('modules.ordering'),
          component('modules.ordering.application'),
          'py:mod:modules.ordering.application.place',
          component('seedwork'),
          'py:mod:seedwork.entity',
          'py:ext:dataclasses',
          'py:ext:fastapi',
        ].sort(),
      )
    })

    it('keep the outlines round a selected part lit, with its own modules', async () => {
      const { nodes } = flowOf(await lensLaid(), {
        selected: component('modules.catalog.domain'),
      })
      const lit = (id: string) => byId(nodes, id)?.data.dimmed === false

      expect(lit(component('modules.catalog'))).toBe(true)
      expect(lit(component('modules.catalog.domain'))).toBe(true)
      expect(lit('py:mod:modules.catalog.domain.product')).toBe(true)
      expect(lit(component('modules.catalog.application'))).toBe(false)
      expect(lit('py:mod:modules.catalog.application.list_products')).toBe(
        false,
      )
    })

    it('are dimmed by nothing while nothing, a module or an outside package is selected', async () => {
      for (const selected of [null, 'py:mod:api.main', 'py:ext:fastapi']) {
        const { nodes } = flowOf(await lensLaid(), { selected })
        expect(nodes.filter((node) => node.data.dimmed)).toEqual([])
      }
    })

    it('are dimmed by nothing in the code grouping, whatever is selected', async () => {
      const { nodes } = flowOf(await laidOut(), {
        selected: component('modules.catalog'),
      })

      expect(nodes.filter((node) => node.data.dimmed)).toEqual([])
    })
  })

  describe('the edges', () => {
    it('say whether they stand for imports or for a relation of the model', async () => {
      const { edges } = flowOf(await lensLaid(), { selected: null })

      expect(
        byId(edges, edgeId(component('api'), component('modules.catalog')))
          ?.data,
      ).toMatchObject({ kind: 'relation' })
      expect(
        byId(edges, edgeId('py:mod:api.main', 'py:mod:api.routes'))?.data,
      ).toMatchObject({ kind: 'import' })
    })

    it('end a relation in the relation’s colour, ink when it touches the selection', async () => {
      const arrowOf = (edges: ReturnType<typeof flowOf>['edges']) =>
        byId(edges, edgeId(component('api'), component('modules.catalog')))
          ?.markerEnd

      expect(
        arrowOf(flowOf(await lensLaid(), { selected: null }).edges),
      ).toMatchObject({ color: 'var(--graph-relation)' })
      expect(
        arrowOf(flowOf(await lensLaid(), { selected: component('api') }).edges),
      ).toMatchObject({ color: 'var(--graph-edge-active)' })
    })

    it('are dimmed when neither end is the selected component’s code', async () => {
      const { edges } = flowOf(await lensLaid(), {
        selected: component('api'),
      })
      const dimmed = edges
        .filter((edge) => edge.data?.dimmed)
        .map((edge) => edge.id)

      expect(dimmed).toContain(
        edgeId(component('modules.catalog'), component('modules.ordering')),
      )
      // api's own relation, and the import from its module to an outside package, are lit
      expect(dimmed).not.toContain(
        edgeId(component('api'), component('modules.catalog')),
      )
      expect(dimmed).not.toContain(edgeId('py:mod:api.main', 'py:ext:fastapi'))
    })

    it('fade an arrow’s head with its line', async () => {
      const { edges } = flowOf(await lensLaid(), {
        selected: component('api'),
      })
      const faded = byId(
        edges,
        edgeId(component('modules.catalog'), component('modules.ordering')),
      )

      expect(faded?.markerEnd).toMatchObject({
        color:
          'color-mix(in oklab, var(--graph-relation) var(--graph-dimmed), transparent)',
      })
    })

    it('dim nothing while no component is selected', async () => {
      const { edges } = flowOf(await lensLaid(), { selected: null })

      expect(edges.filter((edge) => edge.data?.dimmed)).toEqual([])
    })
  })
})
