import { describe, expect, it } from 'vitest'
import { DEFAULT_LAYERS } from './layers'
import type { LayoutMemory, Point } from './layout/types'
import type { SavedView } from './persistence/types'
import { decodeView } from './persistence/viewDocument'
import {
  selectLayout,
  selectPins,
  selectView,
  useCodeMapStore,
} from './useCodeMapStore'

const view = (repositoryId: string) =>
  selectView(useCodeMapStore.getState(), repositoryId)
const opened = (repositoryId: string) => [...view(repositoryId).expanded]
const actions = () => useCodeMapStore.getState()

describe('the code map store', () => {
  it('starts with tests hidden and every kind shown', () => {
    expect(view('repo').showTests).toBe(false)
    expect([...view('repo').hiddenKinds]).toEqual([])
  })

  it('starts with every layer shown', () => {
    expect(view('repo').layers).toEqual(DEFAULT_LAYERS)
  })

  it('setLayer changes one layer and keeps the rest', () => {
    actions().setLayer('repo', 'code', false)

    expect(view('repo').layers).toEqual({ ...DEFAULT_LAYERS, code: false })

    actions().setLayer('repo', 'behavioral', false)
    actions().setLayer('repo', 'code', true)

    expect(view('repo').layers).toEqual({
      ...DEFAULT_LAYERS,
      behavioral: false,
    })
  })

  it('layers are per repository', () => {
    actions().setLayer('repo', 'structural', false)

    expect(view('repo').layers.structural).toBe(false)
    expect(view('other').layers).toEqual(DEFAULT_LAYERS)
  })

  it('does not take a layer for the choice of the first view', () => {
    actions().setLayer('repo', 'code', false)
    actions().seed('repo', new Set(['dir:src']))

    expect(opened('repo')).toEqual(['dir:src'])
  })

  it('keeps a reveal that is waiting when a layer is turned on, which a deep link needs', () => {
    // a deep link asked for its node while the code was off: no canvas answered; showing the code
    // brings the canvas, which does
    actions().setLayer('repo', 'code', false)
    actions().requestReveal('repo', 'py:mod:shop.orders')
    const asked = useCodeMapStore.getState().reveal

    actions().setLayer('repo', 'code', true)

    expect(useCodeMapStore.getState().reveal).toBe(asked)
  })

  it('shows test code once the user asks for it, and hides it again', () => {
    actions().setShowTests('repo', true)
    expect(view('repo').showTests).toBe(true)

    actions().setShowTests('repo', false)
    expect(view('repo').showTests).toBe(false)
  })

  it('hides a node kind and shows it again, one repository at a time', () => {
    actions().setKindHidden('repo', 'stdlib', true)
    actions().setKindHidden('repo', 'external', true)
    actions().setKindHidden('repo', 'stdlib', false)

    expect([...view('repo').hiddenKinds]).toEqual(['external'])
    expect([...view('other').hiddenKinds]).toEqual([])
  })

  it('does not take a filter for the choice of the first view', () => {
    // a filter is not opening or closing a package: the first view still applies
    actions().setShowTests('repo', true)
    actions().seed('repo', new Set(['dir:src']))

    expect(opened('repo')).toEqual(['dir:src'])
  })

  it('asks for a node to be brought into view, and forgets the ask once it is answered', () => {
    actions().requestReveal('repo', 'py:mod:shop.orders')
    const asked = useCodeMapStore.getState().reveal
    expect(asked).toMatchObject({
      repositoryId: 'repo',
      id: 'py:mod:shop.orders',
    })

    // another ask for the same node is a new ask: the user may have moved the view since
    actions().requestReveal('repo', 'py:mod:shop.orders')
    expect(useCodeMapStore.getState().reveal).not.toBe(asked)

    // answering an ask that has been replaced leaves the newer one
    actions().clearReveal(asked)
    expect(useCodeMapStore.getState().reveal).not.toBeNull()

    actions().clearReveal(useCodeMapStore.getState().reveal)
    expect(useCodeMapStore.getState().reveal).toBeNull()
  })

  describe('an ask to reveal a node', () => {
    const ask = () => actions().requestReveal('repo', 'py:mod:shop.orders')
    const pending = () => useCodeMapStore.getState().reveal

    it('is dropped by the user opening or closing a package', () => {
      ask()
      actions().toggle('repo', 'py:pkg:shop')
      expect(pending()).toBeNull()
    })

    it('is dropped by the user turning test code on, and by a kind filter', () => {
      ask()
      actions().setShowTests('repo', true)
      expect(pending()).toBeNull()

      ask()
      actions().setKindHidden('repo', 'stdlib', true)
      expect(pending()).toBeNull()
    })

    it('is kept by opening the way to it, which is what the pick does', () => {
      ask()
      actions().expandAncestors('repo', ['dir:src'])
      expect(pending()).not.toBeNull()
    })

    it('is kept by a choice in another repository', () => {
      ask()
      actions().toggle('other', 'py:pkg:shop')
      expect(pending()).not.toBeNull()
    })
  })

  it('has not applied the first view until it is', () => {
    expect(view('repo').seeded).toBe(false)
    expect(opened('repo')).toEqual([])
  })

  it('applies the first view once', () => {
    actions().seed('repo', new Set(['dir:src', 'py:pkg:shop']))
    actions().seed('repo', new Set(['py:pkg:other']))

    expect(view('repo').seeded).toBe(true)
    expect(opened('repo')).toEqual(['dir:src', 'py:pkg:shop'])
  })

  it('keeps what the user opened when a first view arrives late', () => {
    actions().toggle('repo', 'py:pkg:shop')
    actions().seed('repo', new Set(['dir:src']))

    expect(opened('repo')).toEqual(['py:pkg:shop'])
  })

  it('gives both the first view and the ancestors opened before it', () => {
    // a search pick can reveal a node before the canvas has drawn the repository's first view
    actions().expandAncestors('repo', ['py:pkg:shop', 'py:pkg:shop.models'])
    expect(view('repo').seeded).toBe(false)

    actions().seed('repo', new Set(['dir:src', 'py:pkg:shop']))

    expect(view('repo').seeded).toBe(true)
    expect(new Set(opened('repo'))).toEqual(
      new Set(['dir:src', 'py:pkg:shop', 'py:pkg:shop.models']),
    )
  })

  it('toggles a package open and closed', () => {
    actions().seed('repo', new Set())

    actions().toggle('repo', 'py:pkg:shop')
    expect(view('repo').expanded.has('py:pkg:shop')).toBe(true)

    actions().toggle('repo', 'py:pkg:shop')
    expect(view('repo').expanded.has('py:pkg:shop')).toBe(false)
  })

  it("keeps each repository's expanded set apart", () => {
    actions().seed('one', new Set(['dir:src']))
    actions().seed('two', new Set())

    actions().toggle('one', 'py:pkg:shop')
    actions().toggle('two', 'py:pkg:api')

    expect(opened('one')).toEqual(['dir:src', 'py:pkg:shop'])
    expect(opened('two')).toEqual(['py:pkg:api'])
  })

  it('expands the ancestors of a node', () => {
    actions().seed('repo', new Set(['dir:src']))

    actions().expandAncestors('repo', ['py:pkg:shop', 'py:pkg:shop.models'])

    expect(opened('repo')).toEqual([
      'dir:src',
      'py:pkg:shop',
      'py:pkg:shop.models',
    ])
  })

  it('leaves the set as it was when its ancestors are already open', () => {
    actions().seed('repo', new Set(['py:pkg:shop']))
    const before = view('repo')

    actions().expandAncestors('repo', ['py:pkg:shop'])

    expect(view('repo')).toBe(before)
  })

  it('never changes a set a caller already holds', () => {
    actions().seed('repo', new Set(['dir:src']))
    const held = view('repo').expanded

    actions().toggle('repo', 'py:pkg:shop')

    expect([...held]).toEqual(['dir:src'])
  })
  it('asks for a layout reset, and forgets the ask once it is answered', () => {
    expect(useCodeMapStore.getState().resetRequest).toBeNull()

    actions().requestReset('repo')
    const asked = useCodeMapStore.getState().resetRequest
    expect(asked).toMatchObject({ repositoryId: 'repo' })

    // another ask is a new ask, even for the same repository: the first may have been answered
    actions().requestReset('repo')
    expect(useCodeMapStore.getState().resetRequest).not.toBe(asked)

    // answering an ask that has been replaced leaves the newer one
    actions().clearReset(asked)
    expect(useCodeMapStore.getState().resetRequest).not.toBeNull()

    actions().clearReset(useCodeMapStore.getState().resetRequest)
    expect(useCodeMapStore.getState().resetRequest).toBeNull()
  })
})

describe('the busy state of a layout reset', () => {
  const busy = (repositoryId: string) =>
    useCodeMapStore.getState().resetting.has(repositoryId)

  it('is idle until a layout begins a reset, and is that repository’s alone', () => {
    expect(busy('repo')).toBe(false)
    actions().requestReset('repo')
    expect(busy('repo')).toBe(false)

    actions().setResetting('repo', true)

    expect(busy('repo')).toBe(true)
    expect(busy('other')).toBe(false)
  })

  it('holds while the canvas answers the ask, since the layout has yet to land', () => {
    actions().requestReset('repo')
    actions().setResetting('repo', true)

    actions().clearReset(useCodeMapStore.getState().resetRequest)

    expect(busy('repo')).toBe(true)
  })

  it('ends when a layout lands or fails, and leaves another repository’s alone', () => {
    actions().setResetting('repo', true)
    actions().setResetting('other', true)

    actions().setResetting('repo', false)

    expect(busy('repo')).toBe(false)
    expect(busy('other')).toBe(true)
  })

  it('is the same set when nothing changed, so nothing that reads it redraws', () => {
    actions().setResetting('repo', true)
    const held = useCodeMapStore.getState().resetting

    actions().setResetting('repo', true)
    actions().setResetting('other', false)

    expect(useCodeMapStore.getState().resetting).toBe(held)
  })
})

describe('the saved layout of a repository', () => {
  const memory: LayoutMemory = {
    sizes: new Map(),
    parents: new Map(),
    expansions: new Map(),
  }
  const positions = (x: number): Map<string, Point> =>
    new Map([['py:mod:a', { x, y: 0 }]])
  const saved = (repositoryId: string) =>
    selectLayout(useCodeMapStore.getState(), repositoryId, 'code')

  it('is nothing until a layout has been saved', () => {
    expect(saved('repo')).toBeUndefined()
  })

  it('keeps the positions and the memory of the last layout', () => {
    actions().saveLayout('repo', 'code', positions(10), memory)
    actions().saveLayout('repo', 'code', positions(20), memory)

    expect(saved('repo')?.positions).toEqual(positions(20))
    expect(saved('repo')?.memory).toBe(memory)
    expect(saved('repo')?.viewport).toBeNull()
  })

  it('keeps the viewport across a new layout', () => {
    actions().saveLayout('repo', 'code', positions(10), memory)
    actions().saveViewport('repo', 'code', { x: 5, y: 6, zoom: 0.5 })

    actions().saveLayout('repo', 'code', positions(20), memory)

    expect(saved('repo')?.viewport).toEqual({ x: 5, y: 6, zoom: 0.5 })
  })

  it('changes nothing when the viewport saved is the one it already has', () => {
    actions().saveLayout('repo', 'code', positions(10), memory)
    actions().saveViewport('repo', 'code', { x: 5, y: 6, zoom: 0.5 })
    const before = useCodeMapStore.getState().layouts

    // a move's end can be reported twice (React Flow does so from a timer): the view is as it was
    actions().saveViewport('repo', 'code', { x: 5, y: 6, zoom: 0.5 })

    expect(useCodeMapStore.getState().layouts).toBe(before)
    expect(saved('repo')).toBe(before.repo?.code)
  })

  it('keeps a viewport only for a repository that has a layout', () => {
    actions().saveViewport('repo', 'code', { x: 5, y: 6, zoom: 0.5 })

    expect(saved('repo')).toBeUndefined()
  })

  it("keeps each repository's layout and viewport apart", () => {
    actions().saveLayout('one', 'code', positions(1), memory)
    actions().saveLayout('two', 'code', positions(2), memory)
    actions().saveViewport('one', 'code', { x: 1, y: 1, zoom: 1 })

    expect(saved('one')?.viewport).toEqual({ x: 1, y: 1, zoom: 1 })
    expect(saved('two')?.viewport).toBeNull()
    expect(saved('two')?.positions).toEqual(positions(2))
  })
})

describe('the pins of a repository', () => {
  const memory: LayoutMemory = {
    sizes: new Map(),
    parents: new Map(),
    expansions: new Map(),
  }
  const laidOut = new Map<string, Point>([
    ['py:mod:shop.a', { x: 12, y: 32 }],
    ['py:mod:shop.b', { x: 136, y: 32 }],
  ])
  const pins = (repositoryId: string) =>
    selectPins(useCodeMapStore.getState(), repositoryId, 'code')
  const saved = (repositoryId: string) =>
    selectLayout(useCodeMapStore.getState(), repositoryId, 'code')

  it('has none until a node is dragged', () => {
    expect([...pins('repo')]).toEqual([])
  })

  it('moveNode pins the node and moves its saved position', () => {
    actions().saveLayout('repo', 'code', laidOut, memory)

    actions().moveNode('repo', 'code', 'py:mod:shop.a', 'py:pkg:shop', {
      x: 300,
      y: 40,
    })

    expect(pins('repo').get('py:mod:shop.a')).toEqual({
      parent: 'py:pkg:shop',
      position: { x: 300, y: 40 },
    })
    expect(saved('repo')?.positions.get('py:mod:shop.a')).toEqual({
      x: 300,
      y: 40,
    })
    // the rest of the layout is as it was, and the map the layout handed in is not changed
    expect(saved('repo')?.positions.get('py:mod:shop.b')).toEqual({
      x: 136,
      y: 32,
    })
    expect(saved('repo')?.memory).toBe(memory)
    expect(laidOut.get('py:mod:shop.a')).toEqual({ x: 12, y: 32 })
  })

  it('ignores a drop that is not a finite point', () => {
    actions().saveLayout('repo', 'code', laidOut, memory)
    const before = useCodeMapStore.getState()

    actions().moveNode('repo', 'code', 'py:mod:shop.a', null, {
      x: Number.NaN,
      y: 1,
    })
    actions().moveNode('repo', 'code', 'py:mod:shop.a', null, {
      x: 1,
      y: Number.POSITIVE_INFINITY,
    })

    expect(useCodeMapStore.getState()).toBe(before)
  })

  it('keeps the pins when saveLayout replaces the positions', () => {
    actions().saveLayout('repo', 'code', laidOut, memory)
    actions().moveNode('repo', 'code', 'py:mod:shop.a', 'py:pkg:shop', {
      x: 300,
      y: 40,
    })

    actions().saveLayout('repo', 'code', new Map(), memory)

    expect(pins('repo').get('py:mod:shop.a')).toEqual({
      parent: 'py:pkg:shop',
      position: { x: 300, y: 40 },
    })
  })

  it('clearPins forgets every pin of the repository only', () => {
    actions().moveNode('one', 'code', 'py:mod:a', null, { x: 1, y: 1 })
    actions().moveNode('one', 'code', 'py:mod:b', null, { x: 2, y: 2 })
    actions().moveNode('two', 'code', 'py:mod:a', null, { x: 3, y: 3 })

    actions().clearPins('one', 'code')

    expect([...pins('one')]).toEqual([])
    expect([...pins('two').keys()]).toEqual(['py:mod:a'])
  })

  it('drops the pins and open groups of ids the new map no longer has', () => {
    actions().seed('repo', new Set(['dir:src', 'py:pkg:shop', 'py:pkg:gone']))
    actions().moveNode('repo', 'code', 'py:mod:shop.a', 'py:pkg:shop', {
      x: 300,
      y: 40,
    })
    actions().moveNode('repo', 'code', 'py:mod:gone.b', 'py:pkg:gone', {
      x: 12,
      y: 32,
    })
    actions().moveNode('other', 'code', 'py:mod:gone.b', null, { x: 0, y: 0 })

    actions().prune(
      'repo',
      new Set(['dir:src', 'py:pkg:shop', 'py:mod:shop.a']),
    )

    expect(opened('repo')).toEqual(['dir:src', 'py:pkg:shop'])
    expect([...pins('repo').keys()]).toEqual(['py:mod:shop.a'])
    // another repository's map is not this one's
    expect([...pins('other').keys()]).toEqual(['py:mod:gone.b'])
  })

  it('leaves the store as it was when the new map still has every id', () => {
    actions().seed('repo', new Set(['py:pkg:shop']))
    actions().moveNode('repo', 'code', 'py:mod:shop.a', 'py:pkg:shop', {
      x: 300,
      y: 40,
    })
    const before = useCodeMapStore.getState()

    actions().prune('repo', new Set(['py:pkg:shop', 'py:mod:shop.a']))
    actions().prune('never-drawn', new Set())

    expect(useCodeMapStore.getState()).toBe(before)
  })
})

describe('hydrating a repository from its saved view', () => {
  const memory: LayoutMemory = {
    sizes: new Map(),
    parents: new Map(),
    expansions: new Map(),
  }
  const savedView: SavedView = {
    view: {
      expanded: new Set(['py:pkg:shop']),
      seeded: true,
      showTests: true,
      hiddenKinds: new Set(['stdlib']),
      layers: DEFAULT_LAYERS,
    },
    layout: {
      positions: new Map([['py:pkg:shop', { x: 40, y: 50 }]]),
      memory,
      viewport: { x: -10, y: 20, zoom: 0.75 },
    },
    pins: new Map([
      ['py:pkg:shop', { parent: null, position: { x: 40, y: 50 } }],
    ]),
  }
  const state = () => useCodeMapStore.getState()

  it('hydrates a repository only when nothing of it is in memory', () => {
    actions().hydrate('repo', savedView)
    expect(view('repo')).toEqual(savedView.view)
    expect(selectLayout(state(), 'repo', 'code')).toEqual(savedView.layout)
    expect(selectPins(state(), 'repo', 'code')).toEqual(savedView.pins)

    // a repository the user has opened something in, or whose map has been drawn, keeps its own
    actions().toggle('viewed', 'dir:src')
    actions().saveLayout('drawn', 'code', new Map(), memory)
    const before = state()
    actions().hydrate('viewed', savedView)
    actions().hydrate('drawn', savedView)
    actions().hydrate('repo', { ...savedView, pins: new Map() })
    expect(state()).toBe(before)
  })

  it('hydrates a view whose first view was applied as seeded, so the first view opens nothing more', () => {
    actions().hydrate('repo', savedView)

    actions().seed('repo', new Set(['dir:src']))

    expect(opened('repo')).toEqual(['py:pkg:shop'])
  })

  it('leaves the first view to come for a saved view with no open groups on record', () => {
    const empty = decodeView({ version: 1 }) as SavedView
    actions().hydrate('repo', empty)
    expect(selectLayout(state(), 'repo', 'code')).toBeUndefined()

    actions().seed('repo', new Set(['dir:src']))

    expect(opened('repo')).toEqual(['dir:src'])
  })
})

describe('the groupings of a repository', () => {
  const memory: LayoutMemory = {
    sizes: new Map(),
    parents: new Map(),
    expansions: new Map(),
  }
  const STRUCTURAL = 'structural:components'
  const state = () => useCodeMapStore.getState()
  const at = (x: number): Map<string, Point> =>
    new Map([['py:mod:shop.a', { x, y: 0 }]])

  it('positions and pins are remembered per grouping', () => {
    actions().saveLayout('repo', 'code', at(10), memory)
    actions().saveLayout('repo', STRUCTURAL, at(500), memory)
    actions().moveNode('repo', STRUCTURAL, 'py:mod:shop.a', null, {
      x: 700,
      y: 80,
    })

    // the structural drop moved the structural layout and pinned there only
    expect(selectLayout(state(), 'repo', STRUCTURAL)?.positions).toEqual(
      new Map([['py:mod:shop.a', { x: 700, y: 80 }]]),
    )
    expect([...selectPins(state(), 'repo', STRUCTURAL).keys()]).toEqual([
      'py:mod:shop.a',
    ])
    expect(selectLayout(state(), 'repo', 'code')?.positions).toEqual(at(10))
    expect([...selectPins(state(), 'repo', 'code')]).toEqual([])

    // and the code drop likewise
    actions().moveNode('repo', 'code', 'py:mod:shop.a', null, { x: 11, y: 1 })
    expect(selectPins(state(), 'repo', 'code').get('py:mod:shop.a')).toEqual({
      parent: null,
      position: { x: 11, y: 1 },
    })
    expect(
      selectPins(state(), 'repo', STRUCTURAL).get('py:mod:shop.a')?.position,
    ).toEqual({ x: 700, y: 80 })
  })

  it('a new layout of one grouping leaves the other’s alone', () => {
    actions().saveLayout('repo', 'code', at(10), memory)
    const other = {
      ...memory,
      sizes: new Map([['x', { width: 1, height: 1 }]]),
    }
    actions().saveLayout('repo', STRUCTURAL, at(20), other)
    const code = selectLayout(state(), 'repo', 'code')

    actions().saveLayout('repo', STRUCTURAL, at(30), memory)

    expect(selectLayout(state(), 'repo', 'code')).toBe(code)
    expect(selectLayout(state(), 'repo', STRUCTURAL)?.memory).toBe(memory)
  })

  it('keeps a viewport for each grouping that has a layout', () => {
    actions().saveLayout('repo', 'code', at(10), memory)
    actions().saveViewport('repo', 'code', { x: 1, y: 2, zoom: 1 })
    actions().saveViewport('repo', STRUCTURAL, { x: 9, y: 9, zoom: 2 })

    // a grouping that has never been laid out has nothing to come back to
    expect(selectLayout(state(), 'repo', STRUCTURAL)).toBeUndefined()

    actions().saveLayout('repo', STRUCTURAL, at(20), memory)
    actions().saveViewport('repo', STRUCTURAL, { x: 3, y: 4, zoom: 0.5 })

    expect(selectLayout(state(), 'repo', 'code')?.viewport).toEqual({
      x: 1,
      y: 2,
      zoom: 1,
    })
    expect(selectLayout(state(), 'repo', STRUCTURAL)?.viewport).toEqual({
      x: 3,
      y: 4,
      zoom: 0.5,
    })
  })

  it('clearPins forgets the pins of one grouping only', () => {
    actions().moveNode('repo', 'code', 'py:mod:a', null, { x: 1, y: 1 })
    actions().moveNode('repo', STRUCTURAL, 'py:mod:a', null, { x: 2, y: 2 })

    actions().clearPins('repo', STRUCTURAL)

    expect([...selectPins(state(), 'repo', STRUCTURAL)]).toEqual([])
    expect([...selectPins(state(), 'repo', 'code').keys()]).toEqual([
      'py:mod:a',
    ])
  })

  it('prune keeps a pin on an outline, which the code map has no node for, and drops one on a module that is gone', () => {
    actions().moveNode('repo', STRUCTURAL, 'model:component:api', null, {
      x: 1,
      y: 1,
    })
    actions().moveNode('repo', STRUCTURAL, 'model:unmapped', null, {
      x: 2,
      y: 2,
    })
    actions().moveNode('repo', STRUCTURAL, 'py:mod:gone', null, { x: 3, y: 3 })
    actions().moveNode('repo', STRUCTURAL, 'py:mod:kept', null, { x: 4, y: 4 })
    actions().moveNode('repo', 'code', 'py:mod:gone', null, { x: 5, y: 5 })

    actions().prune('repo', new Set(['py:mod:kept']))

    expect([...selectPins(state(), 'repo', STRUCTURAL).keys()].sort()).toEqual([
      'model:component:api',
      'model:unmapped',
      'py:mod:kept',
    ])
    expect([...selectPins(state(), 'repo', 'code')]).toEqual([])
  })

  describe('hydrating', () => {
    const savedView: SavedView = {
      view: {
        expanded: new Set(),
        seeded: true,
        showTests: false,
        hiddenKinds: new Set(),
        layers: DEFAULT_LAYERS,
      },
      layout: { positions: at(10), memory, viewport: null },
      pins: new Map([
        ['py:mod:shop.a', { parent: null, position: { x: 1, y: 2 } }],
      ]),
      layouts: new Map([
        [
          STRUCTURAL,
          {
            layout: {
              positions: at(500),
              memory,
              viewport: { x: 7, y: 8, zoom: 0.5 },
            },
            pins: new Map([
              [
                'model:component:api',
                { parent: null, position: { x: 3, y: 4 } },
              ],
            ]),
          },
        ],
      ]),
    }

    it('puts each grouping’s layout and pins where they were saved', () => {
      actions().hydrate('repo', savedView)

      expect(selectLayout(state(), 'repo', 'code')).toEqual(savedView.layout)
      expect([...selectPins(state(), 'repo', 'code').keys()]).toEqual([
        'py:mod:shop.a',
      ])
      expect(selectLayout(state(), 'repo', STRUCTURAL)?.positions).toEqual(
        at(500),
      )
      expect(selectLayout(state(), 'repo', STRUCTURAL)?.viewport).toEqual({
        x: 7,
        y: 8,
        zoom: 0.5,
      })
      expect([...selectPins(state(), 'repo', STRUCTURAL).keys()]).toEqual([
        'model:component:api',
      ])
    })

    it('a saved view without layouts keeps its positions as the code grouping’s and has no structural layout', () => {
      const before = decodeView({
        version: 1,
        positions: { 'py:mod:shop.a': [12, 32] },
      }) as SavedView

      actions().hydrate('repo', before)

      expect(selectLayout(state(), 'repo', 'code')?.positions).toEqual(
        new Map([['py:mod:shop.a', { x: 12, y: 32 }]]),
      )
      expect(selectLayout(state(), 'repo', STRUCTURAL)).toBeUndefined()
      expect([...selectPins(state(), 'repo', STRUCTURAL)]).toEqual([])
    })
  })
})
