import { describe, expect, it } from 'vitest'
import { srcLayout } from '../projection/fixtures'
import { project } from '../projection/project'
import { componentNodeId, projectStructural } from '../projection/structural'
import {
  dddCode,
  dddModel,
  structuralOptions,
} from '../projection/structuralFixtures'
import { moveOf } from './treeNavigation'

const none = new Set<never>()

/** The corpus's `src` layout with `src`, `shop` and `shop.models` open. */
const nodes = project(srcLayout, {
  expanded: new Set(['dir:src', 'py:pkg:shop', 'py:pkg:shop.models']),
  showTests: false,
  level: 'module',
  hiddenKinds: none,
}).nodes
const ids = nodes.map((node) => node.id)

describe('moving between the nodes of the tree', () => {
  it('has the tree in the order the keys walk it', () => {
    // parents before their children, siblings by kind and then name, outside packages last
    expect(ids).toEqual([
      'dir:scripts',
      'dir:src',
      'py:pkg:shop',
      'py:pkg:shop.models',
      'py:mod:shop.models.customer',
      'py:mod:shop.models.order',
      'py:mod:shop.orders',
      'py:mod:shop.payments',
      'py:ext:httpx',
      'py:ext:json',
      'py:ext:pytest',
    ])
  })

  it('moves to the next visible node on Down', () => {
    expect(moveOf(nodes, 'dir:scripts', 'ArrowDown')).toEqual({
      focus: 'dir:src',
    })
    expect(moveOf(nodes, 'py:mod:shop.payments', 'ArrowDown')).toEqual({
      focus: 'py:ext:httpx',
    })
  })

  it('moves to the previous visible node on Up', () => {
    expect(moveOf(nodes, 'py:ext:httpx', 'ArrowUp')).toEqual({
      focus: 'py:mod:shop.payments',
    })
  })

  it('stops at the ends instead of wrapping', () => {
    expect(moveOf(nodes, 'py:ext:pytest', 'ArrowDown')).toBeNull()
    expect(moveOf(nodes, 'dir:scripts', 'ArrowUp')).toBeNull()
  })

  it('goes to the first and last visible nodes on Home and End', () => {
    expect(moveOf(nodes, 'py:mod:shop.orders', 'Home')).toEqual({
      focus: 'dir:scripts',
    })
    expect(moveOf(nodes, 'py:mod:shop.orders', 'End')).toEqual({
      focus: 'py:ext:pytest',
    })
  })

  describe('Right', () => {
    const closed = project(srcLayout, {
      expanded: new Set(['dir:src']),
      showTests: false,
      level: 'module',
      hiddenKinds: none,
    }).nodes

    it('opens a closed package or folder', () => {
      expect(moveOf(closed, 'py:pkg:shop', 'ArrowRight')).toEqual({
        toggle: 'py:pkg:shop',
      })
    })

    it('goes to the first child of an open one', () => {
      expect(moveOf(nodes, 'py:pkg:shop', 'ArrowRight')).toEqual({
        focus: 'py:pkg:shop.models',
      })
      expect(moveOf(nodes, 'dir:src', 'ArrowRight')).toEqual({
        focus: 'py:pkg:shop',
      })
    })

    it('does nothing on a node that cannot open', () => {
      expect(moveOf(nodes, 'py:mod:shop.orders', 'ArrowRight')).toBeNull()
      expect(moveOf(nodes, 'py:ext:json', 'ArrowRight')).toBeNull()
    })

    it('does nothing on an open node whose children were cut', () => {
      // the node limit leaves the package open and empty: there is no first child to go to
      const cut = project(srcLayout, {
        expanded: new Set(['dir:src', 'py:pkg:shop']),
        showTests: false,
        level: 'module',
        hiddenKinds: none,
        maxNodes: 6,
      }).nodes
      const shop = cut.find((node) => node.id === 'py:pkg:shop')
      expect(shop).toMatchObject({ expanded: true, isGroup: false })
      expect(moveOf(cut, 'py:pkg:shop', 'ArrowRight')).toBeNull()
    })
  })

  describe('Left', () => {
    it('closes an open package or folder', () => {
      expect(moveOf(nodes, 'py:pkg:shop', 'ArrowLeft')).toEqual({
        toggle: 'py:pkg:shop',
      })
    })

    it('goes to the group that holds a node that is not open', () => {
      expect(moveOf(nodes, 'py:mod:shop.orders', 'ArrowLeft')).toEqual({
        focus: 'py:pkg:shop',
      })
      expect(moveOf(nodes, 'py:pkg:shop.models', 'ArrowLeft')).toEqual({
        toggle: 'py:pkg:shop.models',
      })
    })

    it('goes to the parent of a closed package', () => {
      const closed = project(srcLayout, {
        expanded: new Set(['dir:src']),
        showTests: false,
        level: 'module',
        hiddenKinds: none,
      }).nodes
      expect(moveOf(closed, 'py:pkg:shop', 'ArrowLeft')).toEqual({
        focus: 'dir:src',
      })
    })

    it('does nothing at the top', () => {
      expect(moveOf(nodes, 'py:ext:json', 'ArrowLeft')).toBeNull()
      const closedTop = project(srcLayout, {
        expanded: new Set(),
        showTests: false,
        level: 'module',
        hiddenKinds: none,
      }).nodes
      expect(moveOf(closedTop, 'dir:src', 'ArrowLeft')).toBeNull()
    })
  })

  it('does nothing for a node that is not on the map', () => {
    for (const key of [
      'ArrowDown',
      'ArrowUp',
      'ArrowLeft',
      'ArrowRight',
      'Home',
      'End',
    ] as const) {
      expect(moveOf(nodes, 'py:mod:gone', key)).toBeNull()
    }
  })

  it('does nothing on an empty map', () => {
    expect(moveOf([], 'dir:src', 'ArrowDown')).toBeNull()
  })
})

// The outlines of a structural model are always open: a key never closes one, and Right goes in.
describe('moving through the outlines of a structural model', () => {
  const outlines = projectStructural(
    dddCode,
    dddModel,
    structuralOptions(),
  ).nodes
  const catalog = componentNodeId('modules.catalog')
  const application = componentNodeId('modules.catalog.application')

  it('goes in to the first part of an outline on Right, and to a part’s first module', () => {
    expect(moveOf(outlines, catalog, 'ArrowRight')).toEqual({
      focus: application,
    })
    expect(moveOf(outlines, application, 'ArrowRight')).toEqual({
      focus: 'py:mod:modules.catalog.application.list_products',
    })
  })

  it('goes in to the first module of an outline that holds modules alone', () => {
    expect(moveOf(outlines, componentNodeId('api'), 'ArrowRight')).toEqual({
      focus: 'py:mod:api.__main__',
    })
  })

  it('does nothing on Right on a module, and never opens or closes an outline', () => {
    expect(moveOf(outlines, 'py:mod:api.main', 'ArrowRight')).toBeNull()
    for (const key of ['ArrowRight', 'ArrowLeft'] as const) {
      expect(moveOf(outlines, catalog, key) ?? {}).not.toHaveProperty('toggle')
    }
  })

  it('goes out to the outline that holds a part or a module on Left, and stops at the top', () => {
    expect(moveOf(outlines, application, 'ArrowLeft')).toEqual({
      focus: catalog,
    })
    expect(
      moveOf(
        outlines,
        'py:mod:modules.catalog.application.list_products',
        'ArrowLeft',
      ),
    ).toEqual({ focus: application })
    expect(moveOf(outlines, catalog, 'ArrowLeft')).toBeNull()
  })

  it('does nothing on Right on a component that holds nothing drawn', () => {
    const alone = projectStructural(
      dddCode,
      dddModel,
      structuralOptions({ code: false }),
    ).nodes
    expect(moveOf(alone, componentNodeId('api'), 'ArrowRight')).toBeNull()
  })
})
