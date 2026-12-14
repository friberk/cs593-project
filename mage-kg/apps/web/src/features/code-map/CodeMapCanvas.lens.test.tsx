import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { useLayoutStore } from '@/shared/layout/layoutStore'
import { renderCodeMap } from '@/test/codeMap'
import { VISUALLY_HIDDEN } from '@/test/queries'
import CodeMapCanvas from './CodeMapCanvas'
import {
  dragBy,
  drawnTree,
  edgeOf,
  gatedEngine,
  holdFlowTimers,
  lensProps,
  names,
  pathOf,
  propsFor,
  renderPannable,
  viewportNumbers,
  words,
} from './canvasTestSupport'
import { DEFAULT_LAYERS } from './layers'
import { cycleLayout } from './projection/fixtures'
import { componentNodeId } from './projection/structural'
import {
  dddCode,
  dddModel,
  dependsOn,
  flatCode,
  flatModel,
} from './projection/structuralFixtures'
import type { StructuralInput } from './projection/structuralTypes'
import { selectLayout, selectPins, useCodeMapStore } from './useCodeMapStore'

// The component lens (Phase 5A, ADR 0028): a structural model drawn on the code map's canvas, as
// outlines that hold the modules their rules map, and heavy arrows for the relations between them.
// The cases are the corpus's: `py-ddd`'s eight components, and `py-flat`'s, one of which is
// unrealized and with six modules no component lists.

const STRUCTURAL = 'structural:components'
const store = () => useCodeMapStore.getState()
const component = componentNodeId

/** The surface and border a node wears when the spotlight is on something else: `--graph-dimmed`
 * (a percentage) on the colours, never on the text. */
const DIMMED = {
  node: [
    'bg-graph-node/(--graph-dimmed)',
    'border-graph-node-border/(--graph-dimmed)',
  ],
  component: [
    'bg-graph-component/(--graph-dimmed)',
    'border-graph-component-border/(--graph-dimmed)',
  ],
  external: ['bg-graph-external/(--graph-dimmed)'],
} as const

/** The one tree item with this name, its count joined to its noun by a non-breaking space as the
 * canvas writes it; the name here is written with plain spaces. */
function treeItem(root: HTMLElement, name: string | RegExp): HTMLElement {
  const found = within(root)
    .getAllByRole('treeitem')
    .filter((item) => {
      const label = words(item.getAttribute('aria-label'))
      return typeof name === 'string' ? label === name : name.test(label)
    })
  if (found.length !== 1) {
    throw new Error(`${found.length} tree items are named ${String(name)}`)
  }
  return found[0] as HTMLElement
}

describe('the component lens', () => {
  it('renders each component as a labelled outline', async () => {
    renderCodeMap(<CodeMapCanvas {...lensProps()} />)
    const root = await drawnTree()

    expect(names(root)).toEqual([
      'Component api, 3 modules',
      '__main__, module',
      'main, module',
      'routes, module',
      'Component catalog, 3 modules, in an import cycle',
      'Component application, 1 module, in catalog',
      'list_products, module',
      'Component domain, 1 module',
      'product, module',
      'Component infrastructure, 1 module',
      'repo, module',
      'Component ordering, 1 module, in an import cycle',
      'Component application, 1 module, in ordering',
      'place, module',
      'Component seedwork, 1 module',
      'entity, module',
      'dataclasses, standard library',
      'fastapi, third-party package',
    ])
    // an outline is open: it holds its parts and its modules
    expect(treeItem(root, /^Component catalog, 3 modules/)).toHaveAttribute(
      'aria-expanded',
      'true',
    )
    expect(treeItem(root, 'main, module')).not.toHaveAttribute('aria-expanded')
  })

  it('draws an outline in the model’s border and fill, with its name on a tab of the model’s label surface', async () => {
    renderCodeMap(<CodeMapCanvas {...lensProps()} />)
    const root = await drawnTree()

    const api = treeItem(root, /^Component api,/)

    expect(api).toHaveClass(
      'border-graph-component-border',
      'bg-graph-component',
    )
    const tab = within(api)
      .getByText('api')
      .closest('[class*="bg-graph-component-label"]')
    expect(tab).not.toBeNull()
    // an outline in an import cycle takes the cycle's ink for its border, as a package does
    expect(treeItem(root, /^Component catalog,/)).toHaveClass(
      'border-graph-cycle',
    )
    // and a module in it is the code's own card
    expect(treeItem(root, 'product, module')).toHaveClass(
      'border-graph-node-border',
      'bg-graph-node',
    )
  })

  it('tells two components of one label apart by the one they sit in', async () => {
    renderCodeMap(<CodeMapCanvas {...lensProps()} />)
    const root = await drawnTree()

    const inCatalog = treeItem(root, /^Component application, .*in catalog$/)
    const inOrdering = treeItem(root, /^Component application, .*in ordering$/)

    expect(inCatalog).not.toBe(inOrdering)
    // a label that is its own in the model needs no telling apart
    expect(treeItem(root, /^Component domain, 1 module$/)).toBeInTheDocument()
  })

  it('numbers the outlines and what they hold as levels of the tree', async () => {
    renderCodeMap(<CodeMapCanvas {...lensProps()} />)
    const root = await drawnTree()

    expect(treeItem(root, /^Component catalog/)).toHaveAttribute(
      'aria-level',
      '1',
    )
    expect(treeItem(root, /^Component domain/)).toHaveAttribute(
      'aria-level',
      '2',
    )
    expect(treeItem(root, 'product, module')).toHaveAttribute('aria-level', '3')
  })

  it('an unrealized component is a dashed outline saying Not realized in the code', async () => {
    renderCodeMap(
      <CodeMapCanvas
        {...propsFor({ input: flatCode, structural: flatModel })}
      />,
    )
    const root = await drawnTree()

    const legacy = treeItem(root, 'Component legacy, not realized in the code')

    expect(legacy).toHaveClass('border-dashed')
    expect(within(legacy).getByText('Not realized in the code')).toBeVisible()
    // a realized component is not dashed, whether it is an outline or a row; the dash is the
    // component's own fact, not its size
    expect(treeItem(root, /^Component shop,/)).not.toHaveClass('border-dashed')
    expect(treeItem(root, 'Component extras, 1 module')).not.toHaveClass(
      'border-dashed',
    )
  })

  it('an unrealized outline that holds a realized part is dashed too', async () => {
    const model: StructuralInput = {
      components: [
        {
          id: 'legacy',
          label: 'legacy',
          parent: null,
          realizedBy: [{ kind: 'folder', path: 'legacy' }],
          files: 0,
          modules: [],
          folders: [],
          realized: false,
        },
        {
          id: 'legacy.cart',
          label: 'cart',
          parent: 'legacy',
          realizedBy: [{ kind: 'folder', path: 'shop' }],
          files: 1,
          modules: ['py:mod:shop.cart'],
          folders: [],
          realized: true,
        },
      ],
      relations: [],
    }
    renderCodeMap(
      <CodeMapCanvas {...propsFor({ input: flatCode, structural: model })} />,
    )
    const root = await drawnTree()

    const legacy = treeItem(root, /^Component legacy, not realized/)

    expect(legacy).toHaveAttribute('aria-expanded', 'true')
    expect(legacy).toHaveClass('border-dashed')
    expect(within(legacy).getByText('Not realized in the code')).toBeVisible()
    expect(treeItem(root, /^Component cart,/)).not.toHaveClass('border-dashed')
  })

  it('Not in the model holds the unmapped modules', async () => {
    renderCodeMap(
      <CodeMapCanvas
        {...propsFor({ input: flatCode, structural: flatModel })}
      />,
    )
    const root = await drawnTree()

    const heading = treeItem(root, 'Not in the model, 6 modules')
    expect(heading).toHaveAttribute('aria-expanded', 'true')
    expect(heading).toHaveAttribute('aria-level', '1')
    // the modules no component lists, in name order, one level in; the test module is hidden
    const all = names(root)
    const at = all.indexOf('Not in the model, 6 modules')
    expect(all.slice(at + 1, at + 6)).toEqual([
      'conf, module',
      'fix, script',
      'ref, module',
      'run, script',
      'setup, module',
    ])
    for (const module of ['conf, module', 'setup, module']) {
      expect(treeItem(root, module)).toHaveAttribute('aria-level', '2')
    }
  })

  it('says a component whose only code is its __init__.py holds 1 module, never 0', async () => {
    renderCodeMap(
      <CodeMapCanvas
        {...propsFor({ input: flatCode, structural: flatModel })}
      />,
    )
    const root = await drawnTree()

    expect(treeItem(root, 'Component extras, 1 module')).toBeInTheDocument()
    expect(treeItem(root, 'Component models, 1 module')).toBeInTheDocument()
    expect(
      within(root).queryByRole('treeitem', { name: /0\smodules/ }),
    ).toBeNull()
  })

  describe('relations', () => {
    const heavy = { importCount: 3 }
    const model: StructuralInput = {
      ...dddModel,
      relations: [
        dependsOn('api', 'modules.catalog', heavy),
        dependsOn('modules.catalog', 'seedwork', {
          importCount: 2,
          typeOnly: true,
        }),
      ],
    }

    it('relations draw as heavy arrows with their counts', async () => {
      renderCodeMap(<CodeMapCanvas {...lensProps({ structural: model })} />)
      await drawnTree()

      const arrow = pathOf(
        edgeOf(component('api'), component('modules.catalog')),
      )

      expect(arrow).toHaveClass('stroke-graph-relation', 'stroke-2')
      expect(arrow).not.toHaveAttribute('stroke-dasharray')
      expect(screen.getByText('3')).toBeInTheDocument()
      // an import between two modules is the thin line it was
      const importEdge = pathOf(edgeOf('py:mod:api.main', 'py:mod:api.routes'))
      expect(importEdge).not.toHaveClass('stroke-graph-relation')
      expect(importEdge).not.toHaveClass('stroke-2')
    })

    it('a type-only relation is dashed, at the relation’s weight', async () => {
      renderCodeMap(<CodeMapCanvas {...lensProps({ structural: model })} />)
      await drawnTree()

      const arrow = pathOf(
        edgeOf(component('modules.catalog'), component('seedwork')),
      )

      expect(arrow).toHaveAttribute('stroke-dasharray', '5 5')
      expect(arrow).toHaveClass('stroke-graph-relation', 'stroke-2')
      expect(screen.getByText('2')).toBeInTheDocument()
    })

    it('keeps the count of a relation as short as the gap between two outlines beside its line, which its badge would hide', async () => {
      const short: StructuralInput = {
        ...dddModel,
        relations: [
          dependsOn('modules.catalog.application', 'modules.catalog.domain', {
            importCount: 7,
          }),
        ],
      }
      renderCodeMap(<CodeMapCanvas {...lensProps({ structural: short })} />)
      await drawnTree()

      const badge = screen.getByText('7')

      // the badge is beside its line (anchored at its own edge, a little clear of it), not on it
      expect(badge.style.transform).toMatch(/^translate\((0|-100%), -50%\)/)
    })

    it('puts the counts of two relations between the same pair on opposite sides, so neither badge hides the other', async () => {
      const pair: StructuralInput = {
        ...dddModel,
        relations: [
          dependsOn('modules.catalog', 'modules.ordering', { importCount: 3 }),
          dependsOn('modules.ordering', 'modules.catalog', { importCount: 5 }),
        ],
      }
      renderCodeMap(
        <CodeMapCanvas
          {...lensProps({
            structural: pair,
            layers: { ...DEFAULT_LAYERS, code: false },
          })}
        />,
      )
      await drawnTree()

      const [first, second] = [
        screen.getByText('3').style.transform,
        screen.getByText('5').style.transform,
      ]

      expect(
        [first, second].filter((at) => at.startsWith('translate(0,')),
      ).toHaveLength(1)
      expect(
        [first, second].filter((at) => at.startsWith('translate(-100%,')),
      ).toHaveLength(1)
    })

    it('draws the relation of an unrealized component with its count of 0', async () => {
      renderCodeMap(
        <CodeMapCanvas
          {...propsFor({ input: flatCode, structural: flatModel })}
        />,
      )
      await drawnTree()

      const arrow = pathOf(edgeOf(component('shop'), component('legacy')))

      expect(arrow).toHaveClass('stroke-graph-relation')
      expect(screen.getByText('0')).toBeInTheDocument()
    })

    it('draws a relation with no import left dashed, at the relation’s weight and colour', async () => {
      renderCodeMap(
        <CodeMapCanvas
          {...propsFor({ input: flatCode, structural: flatModel })}
        />,
      )
      await drawnTree()

      const arrow = pathOf(edgeOf(component('shop'), component('legacy')))

      expect(arrow).toHaveAttribute('stroke-dasharray', '5 5')
      expect(arrow).toHaveClass('stroke-graph-relation', 'stroke-2')
    })
  })

  describe('selecting a component', () => {
    it('dims everything but its code, never the text', async () => {
      renderCodeMap(
        <CodeMapCanvas
          {...lensProps({ selected: component('modules.catalog') })}
        />,
      )
      const root = await drawnTree()

      // what is not its code loses its surface and its border
      for (const [name, label] of [
        ['main, module', 'main'],
        ['entity, module', 'entity'],
        ['place, module', 'place'],
      ] as const) {
        const frame = treeItem(root, name)
        expect(frame).toHaveClass(...DIMMED.node)
        // and the text keeps the colour it has, unmoved
        const text = within(frame).getByText(label)
        expect(text).toHaveClass('text-foreground')
        expect(text.className).not.toMatch(/dimmed/)
      }
      const api = treeItem(root, /^Component api,/)
      expect(api).toHaveClass(...DIMMED.component)
      expect(within(api).getByText('api')).toHaveClass('text-foreground')
      // its tab fades with it, and the name on it does not
      expect(
        within(api)
          .getByText('api')
          .closest('[class*="bg-graph-component-label"]'),
      ).toHaveClass('bg-graph-component-label/(--graph-dimmed)')
      expect(treeItem(root, 'fastapi, third-party package')).toHaveClass(
        ...DIMMED.external,
      )

      // its code is lit: itself, its parts and their modules, and the outlines round it
      for (const name of [
        /^Component catalog,/,
        /^Component application, .*in catalog$/,
        'list_products, module',
        'product, module',
        'repo, module',
      ]) {
        const frame = treeItem(root, name)
        for (const dimmed of [...DIMMED.node, ...DIMMED.component]) {
          expect(frame).not.toHaveClass(dimmed)
        }
      }
    })

    it('fades the type glyph of what it dims, an icon and not text, and leaves its own code’s glyphs whole', async () => {
      renderCodeMap(
        <CodeMapCanvas
          {...lensProps({ selected: component('modules.catalog') })}
        />,
      )
      const root = await drawnTree()
      const glyph = (name: string | RegExp, kind: string) =>
        treeItem(root, name).querySelector(`svg.lucide-${kind}`)

      // a module, an outside package and a component outside the spotlight
      expect(glyph('main, module', 'file-code')).toHaveClass(
        'opacity-(--graph-dimmed)',
      )
      expect(glyph('fastapi, third-party package', 'blocks')).toHaveClass(
        'opacity-(--graph-dimmed)',
      )
      expect(glyph(/^Component api,/, 'component')).toHaveClass(
        'opacity-(--graph-dimmed)',
      )
      // what is lit keeps its glyph
      expect(glyph('product, module', 'file-code')).not.toHaveClass(
        'opacity-(--graph-dimmed)',
      )
      expect(glyph(/^Component catalog,/, 'component')).not.toHaveClass(
        'opacity-(--graph-dimmed)',
      )
      // and the words stay as they are: nothing between the name and its item fades, so the fade is
      // on the icon and not on a wrapper that would take the name with it
      const frame = treeItem(root, 'main, module')
      for (
        let up: HTMLElement | null = within(frame).getByText('main');
        up !== null && up !== frame;
        up = up.parentElement
      ) {
        expect(up.className).not.toMatch(/opacity-|dimmed/)
      }
    })

    it('keeps a faded outline faded under the pointer: its hover is the faded fill, not the full one', async () => {
      renderCodeMap(
        <CodeMapCanvas
          {...lensProps({ selected: component('modules.catalog') })}
        />,
      )
      const root = await drawnTree()

      const faded = treeItem(root, /^Component api,/)
      expect(faded).toHaveClass('hover:bg-graph-component/(--graph-dimmed)')
      expect(faded).not.toHaveClass('hover:bg-graph-component')
      // a lit outline keeps the fill under the pointer, as it does with nothing selected
      expect(treeItem(root, /^Component catalog,/)).toHaveClass(
        'hover:bg-graph-component',
      )
    })

    it('keeps Not in the model faded under the pointer, as an outline is', async () => {
      const flatProps = { input: flatCode, structural: flatModel }
      renderCodeMap(
        <CodeMapCanvas
          {...propsFor({ ...flatProps, selected: component('shop') })}
        />,
      )
      const faded = treeItem(
        await drawnTree(),
        /^Not in the model, .*modules?$/,
      )

      expect(faded).toHaveClass('hover:bg-graph-group/(--graph-dimmed)')
      expect(faded).not.toHaveClass('hover:bg-graph-group')
    })

    it('leaves Not in the model its own fill under the pointer while it is lit', async () => {
      renderCodeMap(
        <CodeMapCanvas
          {...propsFor({ input: flatCode, structural: flatModel })}
        />,
      )

      expect(
        treeItem(await drawnTree(), /^Not in the model, .*modules?$/),
      ).toHaveClass('hover:bg-graph-group')
    })

    it('fades the border of a module in an import cycle with the rest, instead of keeping the cycle’s ink', async () => {
      // `loop.a` and `loop.b` import each other inside one component; `other` is selected
      const model: StructuralInput = {
        components: [
          {
            id: 'loop',
            label: 'loop',
            parent: null,
            realizedBy: [{ kind: 'folder', path: 'loop' }],
            files: 3,
            modules: ['py:mod:loop.a', 'py:mod:loop.b', 'py:mod:loop.c'],
            folders: [],
            realized: true,
          },
          {
            id: 'other',
            label: 'other',
            parent: null,
            realizedBy: [{ kind: 'folder', path: 'other' }],
            files: 0,
            modules: [],
            folders: [],
            realized: false,
          },
        ],
        relations: [],
      }
      const props = { input: cycleLayout, structural: model }
      const { unmount } = renderCodeMap(
        <CodeMapCanvas
          {...propsFor({ ...props, selected: component('other') })}
        />,
      )
      const faded = treeItem(
        await drawnTree(),
        /^a, module, in an import cycle/,
      )

      expect(faded).toHaveClass(...DIMMED.node)
      expect(faded).not.toHaveClass('border-graph-cycle')

      // selected, the same module wears the cycle's ink
      unmount()
      renderCodeMap(
        <CodeMapCanvas
          {...propsFor({ ...props, selected: component('loop') })}
        />,
      )
      expect(
        treeItem(await drawnTree(), /^a, module, in an import cycle/),
      ).toHaveClass('border-graph-cycle')
    })

    it('fades the border of a component in an import cycle with the rest, instead of keeping the cycle’s ink', async () => {
      // `ordering` and `catalog` are in a cycle, and `api` is selected: ordering is not its code
      renderCodeMap(
        <CodeMapCanvas {...lensProps({ selected: component('api') })} />,
      )
      const root = await drawnTree()
      const outline = treeItem(
        root,
        /^Component ordering, .*in an import cycle/,
      )
      expect(outline).toHaveClass(...DIMMED.component)
      expect(outline).not.toHaveClass('border-graph-cycle')
      // the cycle's glyph, which is no border, stays, and so does the name's colour
      expect(outline.querySelector('svg.lucide-iteration-cw')).not.toBeNull()
      expect(within(outline).getByText('ordering')).toHaveClass(
        'text-foreground',
      )
    })

    it('does the same for a component that is a single row', async () => {
      renderCodeMap(
        <CodeMapCanvas
          {...lensProps({
            selected: component('modules.catalog'),
            layers: { ...DEFAULT_LAYERS, code: false },
          })}
        />,
      )
      const root = await drawnTree()

      const row = treeItem(root, /^Component ordering, .*in an import cycle/)

      expect(row).toHaveClass(
        'bg-graph-node/(--graph-dimmed)',
        'border-graph-component-border/(--graph-dimmed)',
      )
      expect(row).not.toHaveClass('border-graph-cycle')
      // the selected one, lit, wears the cycle's ink, as it does with nothing selected
      expect(
        treeItem(root, /^Component catalog, .*in an import cycle/),
      ).toHaveClass('border-graph-cycle')
    })

    it('dims nothing when nothing is selected, or a module is', async () => {
      renderCodeMap(
        <CodeMapCanvas {...lensProps({ selected: 'py:mod:api.main' })} />,
      )
      const root = await drawnTree()

      for (const item of within(root).getAllByRole('treeitem')) {
        expect(item.className).not.toMatch(/dimmed/)
      }
    })

    it('dims the relations that do not touch its code, and keeps the counts', async () => {
      const counted: StructuralInput = {
        ...dddModel,
        relations: dddModel.relations.map((relation) => ({
          ...relation,
          importCount: 4,
        })),
      }
      renderCodeMap(
        <CodeMapCanvas
          {...lensProps({ structural: counted, selected: component('api') })}
        />,
      )
      await drawnTree()

      // api's own arrow is the selection's; one between two others fades
      expect(
        pathOf(edgeOf(component('api'), component('modules.catalog'))),
      ).toHaveClass('stroke-graph-edge-active')
      const other = pathOf(
        edgeOf(component('modules.catalog'), component('seedwork')),
      )
      expect(other).toHaveClass('stroke-graph-relation/(--graph-dimmed)')
      expect(other?.getAttribute('class')).not.toMatch(
        /\bstroke-graph-relation\b(?!\/)/,
      )
      // an import edge fades the same way: one between code that is not api's, and not one of api's
      expect(
        pathOf(
          edgeOf('py:mod:modules.catalog.domain.product', 'py:ext:dataclasses'),
        ),
      ).toHaveClass('stroke-graph-edge/(--graph-dimmed)')
      const lit = pathOf(edgeOf('py:mod:api.main', 'py:ext:fastapi'))
      expect(lit?.getAttribute('class')).not.toMatch(/dimmed/)
      // the counts are text: they keep their colour
      for (const count of screen.getAllByText('4')) {
        expect(count).toHaveClass('text-foreground')
        expect(count.className).not.toMatch(/dimmed/)
      }
    })
  })

  it('draws an outline in the minimap as a group, a lighter wash than the nodes it holds', async () => {
    renderCodeMap(<CodeMapCanvas {...lensProps()} />)
    await drawnTree()

    const minimap = [...document.querySelectorAll('.react-flow__minimap-node')]
    const withClass = (name: string) =>
      minimap.filter((node) => node.classList.contains(name)).length

    // py-ddd's eight outlines hold code; its eight modules and two outside packages are the rest
    expect(withClass('fill-muted-foreground/10')).toBe(8)
    expect(withClass('fill-muted-foreground/35')).toBe(10)
  })

  describe('the tooltip', () => {
    // The popup is found by its text, as the shell's tooltips are: the sr-only copy repeats it.
    const tipFor = async (text: string) =>
      (await screen.findByText(text, { ignore: VISUALLY_HIDDEN }))
        .parentElement as HTMLElement

    it('says a component’s kind, the folder of its package in mono, and what it holds', async () => {
      const user = userEvent.setup()
      renderCodeMap(<CodeMapCanvas {...lensProps()} />)
      await drawnTree()

      // the first node is the tab stop: the api outline
      await user.tab()

      const tip = await tipFor('Component')
      expect(within(tip).getByText('src/api')).toHaveClass('font-mono')
      expect(tip).toHaveTextContent(/3\smodules/)
      expect(tip).toHaveTextContent(/2\sfunctions/)
      expect(tip).not.toHaveTextContent('Not realized in the code')
    })

    it('says a component no code realizes is not realized', async () => {
      const user = userEvent.setup()
      renderCodeMap(
        <CodeMapCanvas
          {...propsFor({ input: flatCode, structural: flatModel })}
        />,
      )
      const root = await drawnTree()
      // a row, not an outline: the pointer meets it whole
      await user.hover(
        treeItem(root, 'Component legacy, not realized in the code'),
      )

      expect(await tipFor('Component')).toHaveTextContent(
        'Not realized in the code',
      )
    })

    it('says a component that holds only its package file holds that one module', async () => {
      const user = userEvent.setup()
      renderCodeMap(
        <CodeMapCanvas
          {...propsFor({ input: flatCode, structural: flatModel })}
        />,
      )
      const root = await drawnTree()

      await user.hover(treeItem(root, 'Component extras, 1 module'))

      const tip = await tipFor('Component')
      expect(tip).toHaveTextContent(/1\smodule/)
      expect(tip).toHaveTextContent(/1\sfunction/)
    })
  })

  it('with Code off each component is one node with its module count', async () => {
    renderCodeMap(
      <CodeMapCanvas
        {...lensProps({ layers: { ...DEFAULT_LAYERS, code: false } })}
      />,
    )
    const root = await drawnTree()

    expect(names(root)).toEqual([
      'Component api, 3 modules',
      'Component catalog, 3 modules, in an import cycle',
      'Component ordering, 1 module, in an import cycle',
      'Component seedwork, 1 module',
    ])
    const catalog = treeItem(root, /^Component catalog/)
    // one node: it holds nothing drawn, and shows how many modules it holds
    expect(catalog).not.toHaveAttribute('aria-expanded')
    expect(catalog.querySelector('[data-count="3"]')).not.toBeNull()
    // the arrows between them are what is left of the code's imports
    expect(
      pathOf(edgeOf(component('api'), component('modules.catalog'))),
    ).toHaveClass('stroke-graph-relation')
  })

  it('draws the code alone while the structural layer is off', async () => {
    renderCodeMap(
      <CodeMapCanvas
        {...lensProps({ layers: { ...DEFAULT_LAYERS, structural: false } })}
      />,
    )
    const root = await drawnTree()

    expect(names(root)).toContain('src, source root, 8 modules')
    expect(
      within(root).queryByRole('treeitem', { name: /^Component/ }),
    ).toBeNull()
  })

  it('draws the code alone while there is no model to draw', async () => {
    renderCodeMap(<CodeMapCanvas {...lensProps({ structural: null })} />)
    const root = await drawnTree()

    expect(names(root)).toContain('src, source root, 8 modules')
    expect(
      within(root).queryByRole('treeitem', { name: /^Component/ }),
    ).toBeNull()
  })

  it('arrow keys move through outlines and their modules', async () => {
    const user = userEvent.setup()
    renderCodeMap(<CodeMapCanvas {...lensProps()} />)
    const root = await drawnTree()
    treeItem(root, /^Component api,/).focus()

    // Down walks the tree in order, outline then what it holds
    await user.keyboard('{ArrowDown}')
    expect(treeItem(root, '__main__, module')).toHaveFocus()
    await user.keyboard('{ArrowDown}{ArrowDown}{ArrowDown}')
    expect(treeItem(root, /^Component catalog,/)).toHaveFocus()

    // Right on an outline (which is always open) goes in, to its first part
    await user.keyboard('{ArrowRight}')
    expect(
      treeItem(root, /^Component application, .*in catalog$/),
    ).toHaveFocus()
    await user.keyboard('{ArrowRight}')
    expect(treeItem(root, 'list_products, module')).toHaveFocus()
    // and does nothing on a module
    await user.keyboard('{ArrowRight}')
    expect(treeItem(root, 'list_products, module')).toHaveFocus()

    // Left goes out, to the outline that holds it, and from an outline to the one around it
    await user.keyboard('{ArrowLeft}')
    expect(
      treeItem(root, /^Component application, .*in catalog$/),
    ).toHaveFocus()
    await user.keyboard('{ArrowLeft}')
    expect(treeItem(root, /^Component catalog,/)).toHaveFocus()
    // an outline is never closed by a key: Left from a top-level outline stays
    await user.keyboard('{ArrowLeft}')
    expect(treeItem(root, /^Component catalog,/)).toHaveFocus()

    await user.keyboard('{End}')
    expect(treeItem(root, 'fastapi, third-party package')).toHaveFocus()
    await user.keyboard('{Home}')
    expect(treeItem(root, /^Component api,/)).toHaveFocus()
  })

  it('selecting an outline with Enter selects it, and does not open or close anything', async () => {
    const onSelect = vi.fn()
    const user = userEvent.setup()
    renderCodeMap(<CodeMapCanvas {...lensProps({ onSelect })} />)
    const root = await drawnTree()
    treeItem(root, /^Component catalog,/).focus()

    await user.keyboard('{Enter}')

    expect(onSelect).toHaveBeenCalledWith(component('modules.catalog'))
    expect(treeItem(root, /^Component catalog,/)).toHaveAttribute(
      'aria-expanded',
      'true',
    )
  })

  describe('dragging', () => {
    // a drop lands where the pointer let go
    const atFullSize = async (view: ReturnType<typeof renderPannable>) => {
      await vi.waitFor(() =>
        expect(
          selectLayout(store(), 'repo', STRUCTURAL)?.viewport,
        ).toBeTruthy(),
      )
      await view.pan({ x: 0, y: 0, zoom: 1 })
      await vi.waitFor(() =>
        expect(viewportNumbers(view.container)).toEqual([0, 0, 1]),
      )
    }

    it('dragging in the structural grouping leaves the code grouping’s positions alone', async () => {
      useLayoutStore.setState({ snapToGrid: false })
      const codeOnly = {
        ...DEFAULT_LAYERS,
        structural: false,
      }
      const view = renderPannable(
        <CodeMapCanvas
          {...propsFor({
            input: dddCode,
            structural: dddModel,
            layers: codeOnly,
          })}
        />,
      )
      await drawnTree()
      await vi.waitFor(() =>
        expect(selectLayout(store(), 'repo', 'code')?.viewport).toBeTruthy(),
      )
      const code = selectLayout(store(), 'repo', 'code')

      // the components' map, its own layout; the dropped node is pinned there
      view.rerender(<CodeMapCanvas {...lensProps()} />)
      await screen.findByRole('treeitem', { name: /^Component api,/ })
      await atFullSize(view)
      dragBy(await screen.findByRole('treeitem', { name: 'main, module' }), {
        x: 120,
        y: 40,
      })

      expect(
        selectPins(store(), 'repo', STRUCTURAL).get('py:mod:api.main'),
      ).toMatchObject({ parent: component('api') })
      expect([...selectPins(store(), 'repo', 'code')]).toEqual([])
      expect(selectLayout(store(), 'repo', 'code')).toBe(code)

      // back to the code, and its map is as it was left
      view.rerender(
        <CodeMapCanvas
          {...propsFor({
            input: dddCode,
            structural: dddModel,
            layers: codeOnly,
          })}
        />,
      )
      await screen.findByRole('treeitem', { name: /^src, source root/ })
      expect(selectLayout(store(), 'repo', 'code')?.positions).toEqual(
        code?.positions,
      )
    })
  })

  describe('the view of each grouping', () => {
    const codeOnly = { ...DEFAULT_LAYERS, structural: false }
    const codeMap = () => (
      <CodeMapCanvas
        {...propsFor({
          input: dddCode,
          structural: dddModel,
          layers: codeOnly,
        })}
      />
    )
    const viewportOf = (grouping: 'code' | typeof STRUCTURAL) =>
      selectLayout(store(), 'repo', grouping)?.viewport

    it('belongs to the grouping on screen: a pan in one leaves the other’s, and going back restores it', async () => {
      const view = renderPannable(codeMap())
      await drawnTree()
      await vi.waitFor(() => expect(viewportOf('code')).toBeTruthy())
      await view.pan({ x: 30, y: 40, zoom: 0.8 })
      await vi.waitFor(() =>
        expect(viewportOf('code')).toEqual({ x: 30, y: 40, zoom: 0.8 }),
      )

      // the components' map is fitted on its first visit, then moved to a view of its own
      view.rerender(<CodeMapCanvas {...lensProps()} />)
      await screen.findByRole('treeitem', { name: /^Component api,/ })
      await vi.waitFor(() => expect(viewportOf(STRUCTURAL)).toBeTruthy())
      await view.pan({ x: 0, y: 0, zoom: 1 })
      await vi.waitFor(() =>
        expect(viewportOf(STRUCTURAL)).toEqual({ x: 0, y: 0, zoom: 1 }),
      )
      // that pan was the components' map's: the code's view is as it was left
      expect(viewportOf('code')).toEqual({ x: 30, y: 40, zoom: 0.8 })

      // back to the code: its view comes back, rather than staying where the other left it
      view.rerender(codeMap())
      await screen.findByRole('treeitem', { name: /^src, source root/ })
      await vi.waitFor(() =>
        expect(viewportNumbers(view.container)).toEqual([30, 40, 0.8]),
      )
      // and the components' map, when it returns, has its own again
      view.rerender(<CodeMapCanvas {...lensProps()} />)
      await screen.findByRole('treeitem', { name: /^Component api,/ })
      await vi.waitFor(() =>
        expect(viewportNumbers(view.container)).toEqual([0, 0, 1]),
      )
    })

    it('keeps a move that ends late with the grouping it was made in', async () => {
      // React Flow reports where a move ended from a timer; held here, it runs only after the
      // components' map is on screen, as it does on a busy machine
      const timers = holdFlowTimers()
      try {
        const view = renderPannable(codeMap())
        await drawnTree()
        await vi.waitFor(() => expect(viewportOf('code')).toBeTruthy())
        const fitted = viewportOf('code')
        await vi.waitFor(() => expect(timers.held()).toBeGreaterThan(0))

        view.rerender(<CodeMapCanvas {...lensProps()} />)
        await screen.findByRole('treeitem', { name: /^Component api,/ })
        await timers.release()

        // the components' map has no view yet, or its own: never the code's
        expect(viewportOf(STRUCTURAL) ?? null).not.toEqual(fitted)
        // and the end belongs to the code
        expect(viewportOf('code')).toEqual(fitted)
      } finally {
        timers.restore()
      }
    })

    it('keeps a move that ends late with the repository it was made in', async () => {
      // repository B already has a map of this grouping on the engine, so a report that went to it
      // would be saved over its own layout; its layout is held, so it is not yet on screen when
      // the report runs
      store().saveLayout('other', 'code', new Map(), {
        sizes: new Map(),
        parents: new Map(),
        expansions: new Map(),
      })
      const viewportIn = (repositoryId: string) =>
        selectLayout(store(), repositoryId, 'code')?.viewport
      const gate = gatedEngine()
      const timers = holdFlowTimers()
      try {
        const view = renderPannable(codeMap(), { engine: gate.engine })
        await drawnTree()
        await vi.waitFor(() => expect(viewportOf('code')).toBeTruthy())
        const moved = { x: 30, y: 40, zoom: 0.8 }
        await view.pan(moved)
        await vi.waitFor(() => expect(timers.held()).toBeGreaterThan(0))

        view.rerender(
          <CodeMapCanvas
            {...propsFor({
              repositoryId: 'other',
              input: dddCode,
              structural: dddModel,
              layers: codeOnly,
            })}
          />,
        )
        await timers.release()

        expect(viewportIn('other') ?? null).not.toEqual(moved)
        expect(viewportIn('repo')).toEqual(moved)
        await gate.release()
      } finally {
        timers.restore()
      }
    })
  })
})
