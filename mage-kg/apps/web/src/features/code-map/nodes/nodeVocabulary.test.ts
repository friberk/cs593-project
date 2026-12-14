import { describe, expect, it } from 'vitest'
import { formatCount } from '@/shared/format/count'
import {
  cycleLayout,
  options,
  srcLayout,
  visibleNode,
} from '../projection/fixtures'
import { project } from '../projection/project'
import {
  componentNodeId,
  projectStructural,
  UNMAPPED_NODE_ID,
} from '../projection/structural'
import {
  dddCode,
  dddModel,
  flatCode,
  flatModel,
  structuralOptions,
} from '../projection/structuralFixtures'
import type { MapNodeKind, VisibleGraph } from '../projection/types'
import {
  accessibleName,
  holdings,
  kindWord,
  MAX_NODE_WIDTH,
  MIN_NODE_WIDTH,
  moduleCountOf,
  NOT_REALIZED,
  nodeWidth,
  showsModuleCount,
} from './nodeVocabulary'

// Non-breaking spaces join a count to its noun; an accessible name is compared by its words.
const words = (text: string) => text.replace(/ /g, ' ')

const shop = project(srcLayout, options({ expanded: ['dir:src'] }))
const everything = project(
  srcLayout,
  options({
    expanded: ['dir:src', 'py:pkg:shop', 'dir:tests'],
    showTests: true,
  }),
)

describe('kind words', () => {
  it('name each kind of node the map draws', () => {
    const named = (id: string) => kindWord(visibleNode(everything, id))
    expect(named('dir:src')).toBe('Source root')
    expect(named('dir:scripts')).toBe('Folder')
    expect(named('py:pkg:shop')).toBe('Package')
    expect(named('py:mod:shop.orders')).toBe('Module')
    expect(named('py:mod:conftest')).toBe('Script')
    expect(named('py:ext:json')).toBe('Standard library')
    expect(named('py:ext:httpx')).toBe('Third-party package')
  })

  it('tell a namespace package from a regular one', () => {
    const namespace = { ...visibleNode(shop, 'py:pkg:shop') }
    namespace.languageKind = 'namespace package'
    expect(kindWord(namespace)).toBe('Namespace package')
  })
})

describe('accessible names', () => {
  it('give the name and the kind in lower case', () => {
    expect(accessibleName(visibleNode(everything, 'py:mod:shop.orders'))).toBe(
      'orders, module',
    )
    expect(accessibleName(visibleNode(everything, 'py:ext:json'))).toBe(
      'json, standard library',
    )
  })

  it('count the modules of a package and of a folder', () => {
    expect(
      words(accessibleName(visibleNode(everything, 'py:pkg:shop.models'))),
    ).toBe('models, package, 2 modules')
    expect(words(accessibleName(visibleNode(shop, 'dir:scripts')))).toBe(
      'scripts, folder, 1 module',
    )
  })

  it('say when a node is test code', () => {
    const tests = project(srcLayout, options({ showTests: true }))
    expect(words(accessibleName(visibleNode(tests, 'dir:tests')))).toBe(
      'tests, folder, 3 modules, test code',
    )
  })

  it('say when a node is in an import cycle', () => {
    const loop = project(cycleLayout, options({ expanded: ['py:pkg:loop'] }))
    expect(accessibleName(visibleNode(loop, 'py:mod:loop.a'))).toBe(
      'a, module, in an import cycle',
    )
  })

  it('say when a closed node holds a whole cycle', () => {
    const closed = project(cycleLayout, options())
    expect(words(accessibleName(visibleNode(closed, 'py:pkg:loop')))).toBe(
      'loop, package, 3 modules, contains an import cycle',
    )
  })

  it('say only that a node is in a cycle when it also holds one', () => {
    const node = {
      ...visibleNode(project(cycleLayout, options()), 'py:pkg:loop'),
      inCycle: true,
    }
    expect(words(accessibleName(node))).toBe(
      'loop, package, 3 modules, in an import cycle',
    )
  })
})

// The structural grouping's own nodes: a component, and `Not in the model`.
const ddd = projectStructural(dddCode, dddModel, structuralOptions())
const flat = projectStructural(flatCode, flatModel, structuralOptions())
const modelNode = (graph: VisibleGraph<MapNodeKind>, id: string) => {
  const found = graph.nodes.find((each) => each.id === id)
  if (found === undefined) throw new Error(`${id} is not visible`)
  return found
}
const dddComponent = (id: string) => modelNode(ddd, componentNodeId(id))
const flatComponent = (id: string) => modelNode(flat, componentNodeId(id))

describe('words for the model’s own nodes', () => {
  it('name a component and Not in the model', () => {
    expect(kindWord(dddComponent('api'))).toBe('Component')
    expect(kindWord(modelNode(flat, UNMAPPED_NODE_ID))).toBe('Not in the model')
  })

  it('say what a component holds, with its name first', () => {
    expect(words(accessibleName(dddComponent('modules.catalog.domain')))).toBe(
      'Component domain, 1 module',
    )
    expect(words(accessibleName(dddComponent('api')))).toBe(
      'Component api, 3 modules',
    )
  })

  it('say 1 module, never 0, for a component whose only code is its __init__.py', () => {
    expect(dddComponent('api').counts.modules).toBe(3)
    // shop.extras and shop.models hold no module of their own: only their package file
    expect(flatComponent('shop.extras').counts.modules).toBe(0)
    expect(words(accessibleName(flatComponent('shop.extras')))).toBe(
      'Component extras, 1 module',
    )
    expect(words(accessibleName(flatComponent('shop.models')))).toBe(
      'Component models, 1 module',
    )
  })

  it('say that an unrealized component is not realized in the code, instead of what it holds', () => {
    expect(accessibleName(flatComponent('legacy'))).toBe(
      'Component legacy, not realized in the code',
    )
  })

  it('add the component a label is part of when the label is shared', () => {
    const application = dddComponent('modules.catalog.application')

    expect(words(accessibleName(application))).toBe(
      'Component application, 1 module',
    )
    expect(words(accessibleName(application, 'catalog'))).toBe(
      'Component application, 1 module, in catalog',
    )
  })

  it('say a cycle before the component it is part of, which is always last', () => {
    const catalog = dddComponent('modules.catalog')

    expect(words(accessibleName(catalog))).toBe(
      'Component catalog, 3 modules, in an import cycle',
    )
    expect(words(accessibleName(catalog, 'shared'))).toBe(
      'Component catalog, 3 modules, in an import cycle, in shared',
    )
  })

  it('say what Not in the model holds', () => {
    expect(words(accessibleName(modelNode(flat, UNMAPPED_NODE_ID)))).toBe(
      'Not in the model, 6 modules',
    )
  })
})

describe('the module count a node shows', () => {
  it('is the modules a package, a folder, a component and Not in the model hold', () => {
    expect(moduleCountOf(visibleNode(everything, 'py:pkg:shop.models'))).toBe(2)
    expect(moduleCountOf(visibleNode(shop, 'dir:scripts'))).toBe(1)
    expect(moduleCountOf(dddComponent('modules.catalog'))).toBe(3)
    expect(moduleCountOf(modelNode(flat, UNMAPPED_NODE_ID))).toBe(6)
  })

  it('is 1 for a realized component that holds its package file alone', () => {
    expect(moduleCountOf(flatComponent('shop.extras'))).toBe(1)
  })

  it('is none for a module, an outside package and a component no code realizes', () => {
    expect(moduleCountOf(visibleNode(everything, 'py:mod:shop.orders'))).toBe(
      null,
    )
    expect(moduleCountOf(visibleNode(everything, 'py:ext:json'))).toBe(null)
    expect(moduleCountOf(flatComponent('legacy'))).toBe(null)
  })

  it('is shown for exactly the nodes that have one', () => {
    expect(showsModuleCount(dddComponent('api'))).toBe(true)
    expect(showsModuleCount(flatComponent('legacy'))).toBe(false)
    expect(
      showsModuleCount(visibleNode(everything, 'py:mod:shop.orders')),
    ).toBe(false)
  })
})

describe('holdings', () => {
  it('names what a node holds, in the order of modules, classes and functions', () => {
    expect(holdings({ modules: 12, classes: 48, functions: 210 })).toEqual([
      { n: 12, noun: 'modules' },
      { n: 48, noun: 'classes' },
      { n: 210, noun: 'functions' },
    ])
  })

  it('writes a one as a singular and leaves zeros out', () => {
    expect(holdings({ modules: 1, classes: 0, functions: 1 })).toEqual([
      { n: 1, noun: 'module' },
      { n: 1, noun: 'function' },
    ])
  })

  it('holds nothing for a node that holds nothing', () => {
    expect(holdings({ modules: 0, classes: 0, functions: 0 })).toEqual([])
  })
})

describe('node width', () => {
  const widthOf = (id: string, graph = everything) =>
    nodeWidth(visibleNode(graph, id))

  it('is at least the minimum for a short name', () => {
    expect(widthOf('py:ext:json')).toBe(MIN_NODE_WIDTH)
  })

  it('grows with the name', () => {
    const module = visibleNode(everything, 'py:mod:shop.orders')
    const shorter = nodeWidth({ ...module, name: 'a'.repeat(14) })
    const longer = nodeWidth({ ...module, name: 'a'.repeat(20) })
    expect(shorter).toBeGreaterThan(MIN_NODE_WIDTH)
    expect(longer).toBeGreaterThan(shorter)
  })

  it('grows with the marks after the name', () => {
    const module = {
      ...visibleNode(everything, 'py:mod:shop.orders'),
      name: 'a'.repeat(14),
    }
    const plain = nodeWidth(module)
    expect(nodeWidth({ ...module, inCycle: true })).toBeGreaterThan(plain)
    expect(nodeWidth({ ...module, roles: ['test'] })).toBeGreaterThan(plain)
    const package_ = {
      ...visibleNode(everything, 'py:pkg:shop'),
      name: 'a'.repeat(14),
    }
    expect(nodeWidth({ ...package_, expandable: true })).toBeGreaterThan(
      nodeWidth({ ...package_, expandable: false }),
    )
  })

  describe('as the row is drawn', () => {
    // 8px of padding each side, a 16px glyph and its 8px gap, then 7.5px a character of the name
    const module = {
      ...visibleNode(everything, 'py:mod:shop.orders'),
      name: 'a'.repeat(20),
    }
    const package_ = {
      ...visibleNode(everything, 'py:pkg:shop'),
      name: 'a'.repeat(14),
      expandable: false,
    }

    it('is the row’s chrome and the name', () => {
      expect(nodeWidth(module)).toBe(40 + 20 * 7.5)
    })

    it('leaves 8px between the name and its marks, and 20px for each mark', () => {
      const name = 40 + 20 * 7.5
      expect(nodeWidth({ ...module, inCycle: true })).toBe(name + 8 + 20)
      expect(nodeWidth({ ...module, roles: ['test'] })).toBe(name + 8 + 20)
      expect(nodeWidth({ ...module, inCycle: true, roles: ['test'] })).toBe(
        name + 8 + 20 + 20,
      )
    })

    it('counts a package’s modules at 7.2px a character with 4px of gap, and its chevron at 28px', () => {
      const name = 40 + 14 * 7.5
      const modules = formatCount(package_.counts.modules).length
      const count = modules * 7.2 + 4
      expect(nodeWidth(package_)).toBe(Math.ceil(name + 8 + count))
      expect(nodeWidth({ ...package_, expandable: true })).toBe(
        Math.ceil(name + 8 + count + 28),
      )
    })
  })

  describe('of a component no code realizes', () => {
    // its row says so in words after the name (6.3px a character of Geist 12px), and those never
    // cost the name its room: the name stops at the maximum, the words come after it
    const legacy = {
      ...flatComponent('legacy'),
      name: 'a'.repeat(20),
      inCycle: false,
    }
    const words_ = NOT_REALIZED.length * 6.3

    it('holds the words after the name, 8px apart', () => {
      expect(nodeWidth(legacy)).toBe(Math.ceil(40 + 20 * 7.5 + 8 + words_))
    })

    it('keeps the words clear of the name when it is long', () => {
      const long = { ...legacy, name: 'n'.repeat(120) }
      expect(nodeWidth(long)).toBe(Math.ceil(MAX_NODE_WIDTH + 8 + words_))
    })

    it('is wider than the same component that is realized', () => {
      expect(nodeWidth(legacy)).toBeGreaterThan(
        nodeWidth({ ...legacy, component: { realized: true, parts: 0 } }),
      )
    })
  })

  it('counts a component’s modules like a package’s', () => {
    const catalog = dddComponent('modules.catalog')
    const without = nodeWidth({
      ...catalog,
      name: 'a'.repeat(14),
      inCycle: false,
    })
    expect(without).toBe(
      Math.ceil(40 + 14 * 7.5 + 8 + formatCount(3).length * 7.2 + 4),
    )
  })

  it('stops at the maximum for a long name', () => {
    const node = {
      ...visibleNode(everything, 'py:mod:shop.orders'),
      name: 'n'.repeat(120),
    }
    expect(nodeWidth(node)).toBe(MAX_NODE_WIDTH)
  })

  it('is a whole number of pixels', () => {
    const widths = everything.nodes.map(nodeWidth)
    expect(widths.every(Number.isInteger)).toBe(true)
  })
})
