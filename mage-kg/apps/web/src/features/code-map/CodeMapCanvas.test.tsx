import { act, fireEvent, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import {
  type FitViewOptions,
  ReactFlowProvider,
  useStoreApi,
} from '@xyflow/react'
import { type ReactElement, useState } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useLayoutStore } from '@/shared/layout/layoutStore'
import { useTheme } from '@/shared/theme/ThemeProvider'
import { FloatingPanel } from '@/shared/ui/canvas/floating-panel'
import { renderCodeMap } from '@/test/codeMap'
import { setMediaFeatures } from '@/test/matchMedia'
import { VISUALLY_HIDDEN } from '@/test/queries'
import { codeMapFixture, SHOP_HOLDINGS } from '@/test/repositories'
import CodeMapCanvas, { type CodeMapCanvasProps } from './CodeMapCanvas'
import {
  disclosure,
  drawnTree,
  edgeOf,
  failingOn,
  gatedEngine,
  glyphOf,
  names,
  open,
  pathOf,
  placeOf,
  propsFor,
  recordingEngine,
  renderPannable,
  shop,
  tree,
  triangle,
  type Viewport,
  viewportNumbers,
  viewportOf,
  withExtraModule,
} from './canvasTestSupport'
import { DEFAULT_LAYERS } from './layers'
import { createSyncLayout } from './layout/syncLayout'
import type { LayoutEngine } from './layout/types'
import { NAMES_FROM_ZOOM } from './nodes/nodeVocabulary'
import {
  codeMap,
  cycleLayout,
  dddLayout,
  extNode,
  importEdge,
  modNode,
  pkgNode,
} from './projection/fixtures'
import { toCodeMapInput } from './toCodeMapInput'
import { selectLayout, selectPins, useCodeMapStore } from './useCodeMapStore'

describe('the code map canvas', () => {
  it('is not a tree until there is something in it', async () => {
    open()
    renderCodeMap(<CodeMapCanvas {...propsFor()} />)

    expect(screen.queryByRole('tree')).not.toBeInTheDocument()

    expect(
      within(await drawnTree()).getAllByRole('treeitem').length,
    ).toBeGreaterThan(0)
  })

  it('is never a tree with nothing in it', async () => {
    // a tree with no item is not valid, and a screen reader that meets one reads an empty widget:
    // the role comes in the render that draws the nodes, not the one before it
    open()
    const view = renderCodeMap(<CodeMapCanvas {...propsFor()} />)
    const layer = view.container.querySelector<HTMLElement>(
      '.react-flow__nodes',
    ) as HTMLElement
    const seenEmpty: string[] = []
    const watch = new MutationObserver(() => {
      const isTree = layer.getAttribute('role') === 'tree'
      if (isTree && layer.querySelector('[role="treeitem"]') === null) {
        seenEmpty.push('a tree with no item')
      }
    })
    watch.observe(layer, { attributes: true, childList: true, subtree: true })

    await drawnTree()
    watch.disconnect()

    expect(seenEmpty).toEqual([])
  })

  it('shows top-level packages, modules and folders as nodes with their kind and name', async () => {
    open()
    renderCodeMap(<CodeMapCanvas {...propsFor()} />)

    expect(names(await drawnTree())).toEqual([
      'scripts, folder, 1 module',
      'src, source root, 4 modules',
      'httpx, third-party package',
      'json, standard library',
      'pytest, third-party package',
    ])
  })

  it('is a tree with a single tab stop', async () => {
    open('dir:src', 'py:pkg:shop')
    renderCodeMap(<CodeMapCanvas {...propsFor()} />)
    const root = await drawnTree()

    const items = within(root).getAllByRole('treeitem')

    // every element of the tree that Tab can reach, whatever its role
    const stops = [...root.querySelectorAll<HTMLElement>('[tabindex]')].filter(
      (element) => element.tabIndex >= 0,
    )
    expect(stops).toEqual([items[0]])
    expect(items.slice(1).every((item) => item.tabIndex === -1)).toBe(true)
  })

  it('numbers the tree for assistive technology', async () => {
    open('dir:src', 'py:pkg:shop')
    renderCodeMap(<CodeMapCanvas {...propsFor()} />)
    await drawnTree()

    const payments = screen.getByRole('treeitem', { name: 'payments, module' })
    const shop = screen.getByRole('treeitem', { name: /^shop, package/ })
    const src = screen.getByRole('treeitem', { name: /^src, source root/ })

    expect(src).toHaveAttribute('aria-level', '1')
    expect(src).toHaveAttribute('aria-expanded', 'true')
    expect(shop).toHaveAttribute('aria-level', '2')
    expect(shop).toHaveAttribute('aria-setsize', '1')
    expect(shop).toHaveAttribute('aria-posinset', '1')
    expect(payments).toHaveAttribute('aria-level', '3')
    expect(payments).toHaveAttribute('aria-setsize', '3')
    expect(payments).toHaveAttribute('aria-posinset', '3')
    expect(payments).not.toHaveAttribute('aria-expanded')
  })

  it('tells the tree exactly the keys that work', async () => {
    open()
    renderCodeMap(<CodeMapCanvas {...propsFor()} />)

    expect(await tree()).toHaveAccessibleDescription(
      'Tab enters the map and Shift+Tab leaves it. Arrow keys move between nodes, Right opens a package and Left closes it. Home and End go to the first and last node. Enter inspects a node and opens a closed package. Space selects a node. V and H switch the pointer between Select and Pan. Plus and minus zoom, F or Shift 1 fits the map, and Shift 0 zooms to 100%. Escape clears the selection.',
    )
  })

  it('puts no role between the tree and its items', async () => {
    open('dir:src', 'py:pkg:shop')
    renderCodeMap(<CodeMapCanvas {...propsFor()} />)
    const root = await drawnTree()

    for (const item of within(root).getAllByRole('treeitem')) {
      for (
        let up = item.parentElement;
        up !== null && up !== root;
        up = up.parentElement
      ) {
        expect(up, up.className).not.toHaveAttribute('role')
        expect(up, up.className).not.toHaveAttribute('aria-roledescription')
      }
    }
  })
  describe('opening and closing a package', () => {
    it('opens a package in place as a group holding its children, by click', async () => {
      open('dir:src')
      const onSelect = vi.fn()
      renderCodeMap(<CodeMapCanvas {...propsFor({ onSelect })} />)
      const closed = await shop()
      expect(closed).toHaveAttribute('aria-expanded', 'false')
      expect(
        screen.queryByRole('treeitem', { name: 'orders, module' }),
      ).toBeNull()
      const before = placeOf('py:pkg:shop')

      fireEvent.click(disclosure(closed))

      const child = await screen.findByRole('treeitem', {
        name: 'orders, module',
      })
      expect(child).toHaveAttribute('aria-level', '3')
      expect(await shop()).toHaveAttribute('aria-expanded', 'true')
      expect(placeOf('py:pkg:shop')).toBe(before)
      expect(onSelect).not.toHaveBeenCalled()
    })

    it('opens a package by Enter, and inspects it', async () => {
      open('dir:src')
      const user = userEvent.setup()
      const onSelect = vi.fn()
      renderCodeMap(<CodeMapCanvas {...propsFor({ onSelect })} />)
      const closed = await shop()

      closed.focus()
      await user.keyboard('{Enter}')

      expect(
        await screen.findByRole('treeitem', { name: 'orders, module' }),
      ).toBeVisible()
      expect(onSelect).toHaveBeenCalledWith('py:pkg:shop')
    })

    it('never closes an open package by Enter', async () => {
      open('dir:src', 'py:pkg:shop')
      const user = userEvent.setup()
      const onSelect = vi.fn()
      renderCodeMap(<CodeMapCanvas {...propsFor({ onSelect })} />)
      const opened = await shop()

      opened.focus()
      await user.keyboard('{Enter}')

      expect(onSelect).toHaveBeenCalledWith('py:pkg:shop')
      expect(await shop()).toHaveAttribute('aria-expanded', 'true')
      expect(
        screen.getByRole('treeitem', { name: 'orders, module' }),
      ).toBeVisible()
    })

    it('opens a package by a double click', async () => {
      open('dir:src')
      renderCodeMap(<CodeMapCanvas {...propsFor()} />)

      fireEvent.doubleClick(await shop())

      expect(
        await screen.findByRole('treeitem', { name: 'orders, module' }),
      ).toBeVisible()
    })

    it('closes an open package', async () => {
      open('dir:src', 'py:pkg:shop')
      renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      const opened = await shop()
      expect(
        screen.getByRole('treeitem', { name: 'orders, module' }),
      ).toBeVisible()

      fireEvent.click(disclosure(opened))

      await vi.waitFor(() =>
        expect(
          screen.queryByRole('treeitem', { name: 'orders, module' }),
        ).toBeNull(),
      )
      expect(await shop()).toHaveAttribute('aria-expanded', 'false')
    })

    it('opens a package on one repository and leaves the others as they were', async () => {
      open('dir:src')
      useCodeMapStore.getState().seed('other', new Set(['dir:src']))
      renderCodeMap(<CodeMapCanvas {...propsFor()} />)

      fireEvent.click(disclosure(await shop()))
      await screen.findByRole('treeitem', { name: 'orders, module' })

      expect(
        useCodeMapStore.getState().views.other?.expanded?.has('py:pkg:shop'),
      ).toBe(false)
    })
  })

  describe('the level', () => {
    it('shows modules only at the module level', async () => {
      open('dir:src', 'py:pkg:shop')
      const view = renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      expect(
        await screen.findByRole('treeitem', { name: 'orders, module' }),
      ).toBeVisible()

      view.rerender(<CodeMapCanvas {...propsFor({ level: 'package' })} />)

      await vi.waitFor(() =>
        expect(
          screen.queryByRole('treeitem', { name: 'orders, module' }),
        ).toBeNull(),
      )
      expect(
        screen.getByRole('treeitem', { name: /^models, package/ }),
      ).toBeVisible()
    })
  })
  describe('the settings', () => {
    // React Flow keeps its settings in a store; a provider above the canvas lets a test read it.
    function settingsOf() {
      let read:
        | (() => ReturnType<ReturnType<typeof useStoreApi>['getState']>)
        | undefined
      function Probe() {
        const store = useStoreApi()
        read = () => store.getState()
        return null
      }
      open()
      renderCodeMap(
        <ReactFlowProvider>
          <CodeMapCanvas {...propsFor()} />
          <Probe />
        </ReactFlowProvider>,
      )
      return () => {
        if (read === undefined) throw new Error('the probe did not render')
        return read()
      }
    }

    it('lets nodes be dragged, past a few pixels, but never connected', async () => {
      const settings = settingsOf()
      await drawnTree()

      expect(settings()).toMatchObject({
        nodesDraggable: true,
        // a press that wanders a pixel or three is still a click, and selects
        nodeDragThreshold: 4,
        // the selection is the URL's: a drag never selects
        selectNodesOnDrag: false,
        nodesConnectable: false,
        elementsSelectable: true,
      })
    })

    it('leaves focus to the tree, not to React Flow', async () => {
      const settings = settingsOf()
      await drawnTree()

      expect(settings()).toMatchObject({
        nodesFocusable: false,
        edgesFocusable: false,
      })
    })

    it('zooms between a tenth and double', async () => {
      const settings = settingsOf()
      await drawnTree()

      expect(settings()).toMatchObject({ minZoom: 0.1, maxZoom: 2 })
    })
  })

  describe('what a node says about itself', () => {
    it('marks in-cycle nodes with a glyph and a ring, never only a colour', async () => {
      open('py:pkg:loop')
      renderCodeMap(<CodeMapCanvas {...propsFor({ input: cycleLayout })} />)

      const a = await screen.findByRole('treeitem', {
        name: 'a, module, in an import cycle',
      })
      const c = screen.getByRole('treeitem', { name: 'c, module' })

      expect(glyphOf(a, 'iteration-cw')).not.toBeNull()
      expect(a).toHaveClass('border-graph-cycle')
      expect(glyphOf(c, 'iteration-cw')).toBeNull()
      expect(c).not.toHaveClass('border-graph-cycle')
    })

    it('marks a closed package that holds a whole cycle with the glyph alone', async () => {
      open()
      renderCodeMap(<CodeMapCanvas {...propsFor({ input: cycleLayout })} />)

      const loop = await screen.findByRole('treeitem', {
        name: /^loop, package.*contains an import cycle$/,
      })

      expect(glyphOf(loop, 'iteration-cw')).not.toBeNull()
      expect(loop).not.toHaveClass('border-graph-cycle')
    })

    it('marks test code with a flask', async () => {
      const expanded = new Set(['dir:tests', 'dir:tests/unit'])
      useCodeMapStore.setState({
        views: {
          repo: {
            expanded,
            seeded: true,
            showTests: true,
            hiddenKinds: new Set(),
            layers: DEFAULT_LAYERS,
          },
        },
      })
      renderCodeMap(<CodeMapCanvas {...propsFor()} />)

      const script = await screen.findByRole('treeitem', {
        name: 'test_orders, script, test code',
      })

      expect(glyphOf(script, 'flask-conical')).not.toBeNull()
    })

    // The count is drawn from a data attribute, not written as text: the node's name already says
    // `4 modules`, and a bare `4` beside the name is visible text that the name does not contain
    // (WCAG 2.5.3, which axe's label-content-name-mismatch checks). So it has no DOM text, and
    // assistive technology never meets it.
    const countOf = (item: HTMLElement) => item.querySelector('[data-count]')

    it('counts the modules in a package or a folder', async () => {
      open()
      renderCodeMap(<CodeMapCanvas {...propsFor()} />)

      const src = await screen.findByRole('treeitem', {
        name: /^src, source root/,
      })
      const scripts = screen.getByRole('treeitem', { name: /^scripts, folder/ })

      expect(countOf(src)).toHaveAttribute('data-count', '4')
      expect(countOf(scripts)).toHaveAttribute('data-count', '1')
    })

    it('draws the count with no text of its own', async () => {
      open()
      renderCodeMap(<CodeMapCanvas {...propsFor()} />)

      const src = await screen.findByRole('treeitem', {
        name: /^src, source root/,
      })

      expect(countOf(src)).toHaveAttribute('aria-hidden', 'true')
      expect(countOf(src)).toBeEmptyDOMElement()
      expect(countOf(src)).toHaveClass('after:content-[attr(data-count)]')
      // the text of the row is its name and nothing else
      expect(src).toHaveTextContent(/^src$/)
    })

    it('draws each kind with its own glyph', async () => {
      const expanded = new Set(['dir:src', 'py:pkg:shop', 'dir:scripts'])
      useCodeMapStore.setState({
        views: {
          repo: {
            expanded,
            seeded: true,
            showTests: false,
            hiddenKinds: new Set(),
            layers: DEFAULT_LAYERS,
          },
        },
      })
      renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      await drawnTree()

      const glyphs: [string, string][] = [
        ['src, source root', 'folder-root'],
        ['scripts, folder', 'folder-open'],
        ['shop, package', 'package-open'],
        ['models, package', 'package'],
        ['orders, module', 'file-code'],
        ['release, script', 'file-terminal'],
        ['json, standard library', 'library'],
        ['httpx, third-party package', 'blocks'],
      ]
      for (const [name, glyph] of glyphs) {
        const item = screen.getByRole('treeitem', {
          name: new RegExp(`^${name}`),
        })
        expect(glyphOf(item, glyph), name).not.toBeNull()
      }
    })

    it('has nothing to open on a module or an outside package', async () => {
      open()
      renderCodeMap(<CodeMapCanvas {...propsFor()} />)

      const json = await screen.findByRole('treeitem', { name: /^json,/ })

      expect(within(json).queryByRole('button', { hidden: true })).toBeNull()
    })

    it('has two pairs of handles on the middle of the top and bottom of every node: one for an import down, one for an import back up', async () => {
      open('dir:src')
      const view = renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      const items = within(await drawnTree()).getAllByRole('treeitem')

      const handles = (kind: 'target' | 'source', id?: string) =>
        view.container.querySelectorAll(
          `.react-flow__handle.${kind}${id === undefined ? ':not([data-handleid])' : `[data-handleid="${id}"]`}`,
        )

      expect(handles('target')).toHaveLength(items.length)
      expect(handles('source')).toHaveLength(items.length)
      // the pair of an import back up: it leaves the top of its importer, enters the bottom
      expect(handles('source', 'up-out')).toHaveLength(items.length)
      expect(handles('target', 'up-in')).toHaveLength(items.length)
      for (const handle of handles('source', 'up-out')) {
        expect(handle).toHaveClass('react-flow__handle-top')
      }
      for (const handle of handles('target', 'up-in')) {
        expect(handle).toHaveClass('react-flow__handle-bottom')
      }
      // nothing connects to them, and they are no part of the tree
      for (const handle of view.container.querySelectorAll(
        '.react-flow__handle',
      )) {
        expect(handle).toHaveAttribute('aria-hidden', 'true')
        expect(handle).toHaveClass('pointer-events-none')
        expect(handle).toHaveAttribute('tabindex', '-1')
      }
    })

    describe('the dots', () => {
      // a imports b (down), b imports c (down), c imports a (back up)
      const handleOf = (
        item: HTMLElement,
        kind: 'target' | 'source',
        id?: string,
      ) =>
        item.querySelector(
          `.react-flow__handle.${kind}${id === undefined ? ':not([data-handleid])' : `[data-handleid="${id}"]`}`,
        )

      it('are small dots where an import running down meets a node, and none where nothing does', async () => {
        open('py:pkg:p')
        renderCodeMap(<CodeMapCanvas {...propsFor({ input: triangle })} />)
        const a = await screen.findByRole('treeitem', { name: 'a, module' })

        // a leaves by its bottom, to b
        expect(handleOf(a, 'source')).toHaveClass(
          'size-1.5',
          'rounded-full',
          'border',
          'border-card',
          'bg-primary',
        )
        expect(handleOf(a, 'source')).not.toHaveClass('opacity-0')
        // nothing running down enters a's top
        expect(handleOf(a, 'target')).toHaveClass('opacity-0')
      })

      it('are not drawn for an import running back up: it lies in a lane beside the middle, and ends in its arrow', async () => {
        open('py:pkg:p')
        renderCodeMap(<CodeMapCanvas {...propsFor({ input: triangle })} />)
        const a = await screen.findByRole('treeitem', { name: 'a, module' })
        const c = await screen.findByRole('treeitem', { name: 'c, module' })

        // c imports a, which is above it: c's top and a's bottom are the lane's two ends
        expect(handleOf(c, 'source', 'up-out')).toHaveClass('opacity-0')
        expect(handleOf(a, 'target', 'up-in')).toHaveClass('opacity-0')
      })

      it('are drawn the same on the selected node’s edges: one style, as in ReUI', async () => {
        open('py:pkg:p')
        renderCodeMap(
          <CodeMapCanvas
            {...propsFor({ input: triangle, selected: 'py:mod:p.a' })}
          />,
        )
        const a = await screen.findByRole('treeitem', { name: 'a, module' })
        const b = await screen.findByRole('treeitem', { name: 'b, module' })
        const c = await screen.findByRole('treeitem', { name: 'c, module' })

        // a imports b, and b imports c (which does not touch a): all four are the same dot
        for (const dot of [
          handleOf(a, 'source'),
          handleOf(b, 'target'),
          handleOf(b, 'source'),
          handleOf(c, 'target'),
        ]) {
          expect(dot).toHaveClass('border-card', 'bg-primary')
          expect(dot).not.toHaveClass('opacity-0')
          expect(dot?.className).not.toMatch(/graph-edge/)
        }
      })
    })
  })

  describe('the tooltip', () => {
    // The popup is found by its text, as the shell's tooltips are: the sr-only copy repeats it.
    const tipFor = async (path: string) =>
      (await screen.findByText(path, { ignore: VISUALLY_HIDDEN }))
        .parentElement as HTMLElement

    it('says more of a node on hover: its kind, its path, its counts', async () => {
      open('dir:src')
      const user = userEvent.setup()
      renderCodeMap(<CodeMapCanvas {...propsFor()} />)

      await user.hover(await shop())

      const tip = await tipFor('src/shop')
      expect(tip).toHaveTextContent('Package')
      expect(tip).toHaveTextContent(/4\smodules/)
    })

    it('sets its counts in Geist with tabular figures, and its path in mono: a count is not code', async () => {
      open('dir:src')
      const user = userEvent.setup()
      renderCodeMap(<CodeMapCanvas {...propsFor()} />)

      await user.hover(await shop())

      const tip = await tipFor('src/shop')
      const count = within(tip).getByText('4')
      expect(count).toHaveClass('font-sans', 'tabular-nums')
      expect(count).not.toHaveClass('font-mono')
      expect(within(tip).getByText('src/shop')).toHaveClass('font-mono')
    })

    it('says what a package holds in the words of the details card’s header for it', async () => {
      // the same payload node as the details card's tests: 2 modules, 1 class and 3 functions below it
      open()
      const user = userEvent.setup()
      renderCodeMap(
        <CodeMapCanvas
          {...propsFor({ input: toCodeMapInput(codeMapFixture()) })}
        />,
      )

      await user.hover(
        await screen.findByRole('treeitem', { name: /^shop, package/ }),
      )

      expect(await tipFor('Package')).toHaveTextContent(SHOP_HOLDINGS)
    })

    it('says when a node is in an import cycle', async () => {
      const user = userEvent.setup()
      open('py:pkg:loop')
      renderCodeMap(<CodeMapCanvas {...propsFor({ input: cycleLayout })} />)

      await user.hover(
        await screen.findByRole('treeitem', {
          name: 'a, module, in an import cycle',
        }),
      )

      const tip = await tipFor('loop/a.py')
      expect(tip).toHaveTextContent('Module')
      expect(tip).toHaveTextContent('In an import cycle')
    })

    it('shows the same on keyboard focus', async () => {
      open('dir:src')
      const user = userEvent.setup()
      renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      await shop()

      await user.tab()

      // the first node is the tab stop: the scripts folder
      const tip = await tipFor('Folder')
      expect(tip).toHaveTextContent('scripts')
    })

    it('shows one at a time', async () => {
      open('dir:src')
      const user = userEvent.setup()
      renderCodeMap(<CodeMapCanvas {...propsFor()} />)

      await user.hover(await shop())
      await tipFor('src/shop')
      await user.hover(await screen.findByRole('treeitem', { name: /^json,/ }))

      await vi.waitFor(() =>
        expect(
          screen.queryByText('src/shop', { ignore: VISUALLY_HIDDEN }),
        ).toBeNull(),
      )
      expect(
        await screen.findByText('Standard library', {
          ignore: VISUALLY_HIDDEN,
        }),
      ).toBeInTheDocument()
    })
  })

  describe('the edges', () => {
    it('draws an import edge with its count and marks type-only edges', async () => {
      open('py:pkg:p')
      const view = renderCodeMap(
        <CodeMapCanvas {...propsFor({ input: triangle })} />,
      )
      await screen.findByRole('treeitem', { name: 'c, module' })
      const labels = view.container.querySelector<HTMLElement>(
        '.react-flow__edgelabel-renderer',
      )

      // three imports from a to b: their count sits on the edge
      expect(pathOf(edgeOf('py:mod:p.a', 'py:mod:p.b'))).not.toBeNull()
      expect(labels).toHaveTextContent(/^3$/)
      // one import has no count, so the other two edges have no label
      expect(labels?.children).toHaveLength(1)
      // type-only imports are dashed
      expect(pathOf(edgeOf('py:mod:p.b', 'py:mod:p.c'))).toHaveAttribute(
        'stroke-dasharray',
        '5 5',
      )
      expect(pathOf(edgeOf('py:mod:p.a', 'py:mod:p.b'))).not.toHaveAttribute(
        'stroke-dasharray',
      )
      expect(pathOf(edgeOf('py:mod:p.c', 'py:mod:p.a'))).not.toHaveAttribute(
        'stroke-dasharray',
      )
    })

    it('runs an import back up the page between the facing handles, straight, in a lane beside the middle of the nodes', async () => {
      open('py:pkg:p')
      renderCodeMap(<CodeMapCanvas {...propsFor({ input: triangle })} />)
      await screen.findByRole('treeitem', { name: 'c, module' })
      const columnsOf = (source: string, target: string) => {
        const numbers = (
          pathOf(edgeOf(source, target))?.getAttribute('d') ?? ''
        )
          .match(/-?\d+(?:\.\d+)?/g)
          ?.map(Number)
        // the x of every point of the path: the even numbers
        return new Set(numbers?.filter((_, index) => index % 2 === 0))
      }

      // a imports b: straight down the page, on one column
      expect(columnsOf('py:mod:p.a', 'py:mod:p.b').size).toBe(1)
      // c imports a, which is above it: up from c's top to a's bottom, on one lane of its own
      expect(columnsOf('py:mod:p.c', 'py:mod:p.a').size).toBe(1)
      expect(
        screen
          .getByRole('treeitem', { name: 'c, module' })
          .querySelector('.react-flow__handle-top[data-handleid="up-out"]'),
      ).not.toBeNull()
    })

    it('draws an import as a right-angle path with rounded corners, with an arrowhead at the imported end', async () => {
      open('dir:src')
      renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      await drawnTree()
      const paths = Array.from(
        document.querySelectorAll<SVGPathElement>('path.react-flow__edge-path'),
      )

      expect(paths.length).toBeGreaterThan(0)
      for (const path of paths) {
        // M and L are straight runs, Q a corner: never a cubic bezier
        expect(path.getAttribute('d')).not.toMatch(/C/)
        expect(path).toHaveAttribute('marker-end')
      }
    })

    it('shows the merged count as ReUI’s badge on the path: bordered, rounded, medium weight, in ink on Card', async () => {
      open('py:pkg:p')
      renderCodeMap(<CodeMapCanvas {...propsFor({ input: triangle })} />)
      await screen.findByRole('treeitem', { name: 'c, module' })

      // three imports from a to b
      const pill = screen.getByText('3', { ignore: VISUALLY_HIDDEN })

      expect(pill).toHaveClass(
        'border',
        'bg-card',
        // ReUI's badge is 6px, which is this theme's `rounded-sm` (its `rounded-md` is 8px)
        'rounded-sm',
        'px-1.25',
        'py-0.5',
        'text-xs',
        'font-medium',
        'font-sans',
        'tabular-nums',
        'text-foreground',
      )
      expect(pill).not.toHaveClass('font-mono', 'text-muted-foreground')
      expect(pill.closest('.react-flow__edgelabel-renderer')).not.toBeNull()
    })

    it('keeps the count in ink when the edge is the selected node’s', async () => {
      open('py:pkg:p')
      renderCodeMap(
        <CodeMapCanvas
          {...propsFor({ input: triangle, selected: 'py:mod:p.a' })}
        />,
      )
      await screen.findByRole('treeitem', { name: 'c, module' })

      const pill = screen.getByText('3', { ignore: VISUALLY_HIDDEN })

      expect(pill).toHaveClass('text-foreground')
      expect(pill).not.toHaveClass('text-muted-foreground')
    })

    it('draws a count on the same layer as its edge, so the line never covers it', async () => {
      // React Flow lifts an edge between nodes in a group to the nodes' layer, which is above the
      // layer counts are drawn on unless they are lifted with it
      open('py:pkg:p')
      renderCodeMap(<CodeMapCanvas {...propsFor({ input: triangle })} />)
      await screen.findByRole('treeitem', { name: 'c, module' })
      const layerOf = (element: Element | null | undefined) =>
        Number(
          element?.closest<HTMLElement>('[style*="z-index"]')?.style.zIndex,
        )
      const edgeLayer = layerOf(
        edgeOf('py:mod:p.a', 'py:mod:p.b').closest('svg'),
      )
      // three imports from a to b
      const count = screen.getByText('3')

      expect(edgeLayer).toBeGreaterThan(0)
      expect(Number(count.style.zIndex)).toBe(edgeLayer)
    })

    it('hides the edges and their counts from assistive technology', async () => {
      open('py:pkg:p')
      const view = renderCodeMap(
        <CodeMapCanvas {...propsFor({ input: triangle })} />,
      )
      await screen.findByRole('treeitem', { name: 'c, module' })

      expect(edgeOf('py:mod:p.a', 'py:mod:p.b')).toHaveAttribute(
        'aria-hidden',
        'true',
      )
      expect(
        view.container.querySelector('.react-flow__edgelabel-renderer'),
      ).toHaveAttribute('aria-hidden', 'true')
    })

    it('draws the edges of the selected node in ink', async () => {
      open('py:pkg:p')
      renderCodeMap(
        <CodeMapCanvas
          {...propsFor({ input: triangle, selected: 'py:mod:p.b' })}
        />,
      )
      await screen.findByRole('treeitem', { name: 'c, module' })

      const ink = 'stroke-graph-edge-active'
      expect(pathOf(edgeOf('py:mod:p.a', 'py:mod:p.b'))).toHaveClass(ink)
      expect(pathOf(edgeOf('py:mod:p.b', 'py:mod:p.c'))).toHaveClass(ink)
      expect(pathOf(edgeOf('py:mod:p.c', 'py:mod:p.a'))).not.toHaveClass(ink)
    })
  })

  describe('selecting', () => {
    it('selects a node and reports it', async () => {
      open('dir:src')
      const onSelect = vi.fn()
      renderCodeMap(<CodeMapCanvas {...propsFor({ onSelect })} />)

      fireEvent.click(await shop())

      expect(onSelect).toHaveBeenCalledWith('py:pkg:shop')
    })

    it('shows the selected node as selected', async () => {
      open('dir:src')
      renderCodeMap(
        <CodeMapCanvas {...propsFor({ selected: 'py:pkg:shop' })} />,
      )

      expect(await shop()).toHaveAttribute('aria-selected', 'true')
      expect(screen.getByRole('treeitem', { name: /^src, / })).toHaveAttribute(
        'aria-selected',
        'false',
      )
    })

    it('clears the selection on a click on empty canvas', async () => {
      open('dir:src')
      const onSelect = vi.fn()
      const view = renderCodeMap(
        <CodeMapCanvas {...propsFor({ onSelect, selected: 'py:pkg:shop' })} />,
      )
      await shop()

      fireEvent.click(
        view.container.querySelector('.react-flow__pane') as Element,
      )

      expect(onSelect).toHaveBeenCalledWith(null)
    })

    it('selects with Space and opens nothing', async () => {
      open('dir:src')
      const user = userEvent.setup()
      const onSelect = vi.fn()
      renderCodeMap(<CodeMapCanvas {...propsFor({ onSelect })} />)
      const closed = await shop()

      closed.focus()
      await user.keyboard(' ')

      expect(onSelect).toHaveBeenCalledWith('py:pkg:shop')
      expect(await shop()).toHaveAttribute('aria-expanded', 'false')
    })

    it('puts the tab stop on the selected node', async () => {
      open('dir:src')
      renderCodeMap(
        <CodeMapCanvas {...propsFor({ selected: 'py:pkg:shop' })} />,
      )

      expect((await shop()).tabIndex).toBe(0)
      expect(screen.getByRole('treeitem', { name: /^src, / }).tabIndex).toBe(-1)
    })

    it('moves the tab stop to the node that has focus', async () => {
      open('dir:src')
      renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      // with nothing selected or focused, the first node is the tab stop
      const first = await screen.findByRole('treeitem', { name: /^scripts, / })
      expect(first.tabIndex).toBe(0)

      const closed = await shop()
      closed.focus()

      await vi.waitFor(() => expect(closed.tabIndex).toBe(0))
      expect(first.tabIndex).toBe(-1)
    })
  })

  describe('zoom', () => {
    // React Flow keeps the zoom in its store; a provider above the canvas lets a test set it.
    function renderZoomable(ui: ReactElement) {
      let setZoom: (zoom: number) => void = () => {}
      function Probe() {
        const store = useStoreApi()
        setZoom = (zoom) => store.setState({ transform: [0, 0, zoom] })
        return null
      }
      const view = renderCodeMap(
        <ReactFlowProvider>
          {ui}
          <Probe />
        </ReactFlowProvider>,
      )
      return { view, zoomTo: (zoom: number) => act(() => setZoom(zoom)) }
    }

    it('draws modules and outside packages as bare shapes when far out, and keeps package names', async () => {
      open('dir:src', 'py:pkg:shop')
      const { zoomTo } = renderZoomable(<CodeMapCanvas {...propsFor()} />)
      const module = await screen.findByRole('treeitem', {
        name: 'orders, module',
      })
      const outside = screen.getByRole('treeitem', { name: /^json,/ })
      const group = await shop()
      const hidden = (item: HTMLElement) => item.querySelector('.invisible')

      expect(hidden(module)).toBeNull()

      zoomTo(0.2)

      await vi.waitFor(() => expect(hidden(module)).not.toBeNull())
      expect(hidden(outside)).not.toBeNull()
      expect(hidden(group)).toBeNull()
      // the accessible name does not change with the zoom
      expect(module).toHaveAccessibleName('orders, module')
    })

    it('draws a name from half size up, so none is drawn at about 6px', async () => {
      // at 12px a name drawn at 49% is under 6px, which no one reads
      open('dir:src', 'py:pkg:shop')
      const { zoomTo } = renderZoomable(<CodeMapCanvas {...propsFor()} />)
      const module = await screen.findByRole('treeitem', {
        name: 'orders, module',
      })
      const outside = screen.getByRole('treeitem', { name: /^json,/ })
      const hidden = (item: HTMLElement) => item.querySelector('.invisible')

      zoomTo(0.49)
      await vi.waitFor(() => expect(hidden(module)).not.toBeNull())
      expect(hidden(outside)).not.toBeNull()

      zoomTo(0.5)
      await vi.waitFor(() => expect(hidden(module)).toBeNull())
      expect(hidden(outside)).toBeNull()
    })

    it('hides the edge counts when far out', async () => {
      open('py:pkg:p')
      const { view, zoomTo } = renderZoomable(
        <CodeMapCanvas {...propsFor({ input: triangle })} />,
      )
      await screen.findByRole('treeitem', { name: 'c, module' })
      const labels = view.container.querySelector(
        '.react-flow__edgelabel-renderer',
      )
      expect(labels).toHaveTextContent('3')

      zoomTo(0.4)

      await vi.waitFor(() => expect(labels).toBeEmptyDOMElement())
    })
  })

  describe('the map as a whole', () => {
    it("opens the repository's first view once", async () => {
      // no `open()`: the canvas applies the first view, which opens the folders down to the packages
      const view = renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      expect(
        await screen.findByRole('treeitem', { name: 'orders, module' }),
      ).toBeVisible()

      // the user closes the package, and the map is drawn again: it stays as they left it
      fireEvent.click(disclosure(await shop()))
      await vi.waitFor(() =>
        expect(
          screen.queryByRole('treeitem', { name: 'orders, module' }),
        ).toBeNull(),
      )
      view.unmount()
      renderCodeMap(<CodeMapCanvas {...propsFor()} />)

      expect(await shop()).toHaveAttribute('aria-expanded', 'false')
    })

    it('fits the view only on the first layout', async () => {
      open('dir:src')
      const view = renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      const before = viewportOf(view.container)
      await shop()

      // the first layout fits the map to the pane
      await vi.waitFor(() =>
        expect(viewportOf(view.container)).not.toBe(before),
      )
      const fitted = viewportOf(view.container)

      // opening a package does not move the view
      fireEvent.click(disclosure(await shop()))
      await screen.findByRole('treeitem', { name: 'orders, module' })
      expect(viewportOf(view.container)).toBe(fitted)

      // nor does a new map
      view.rerender(<CodeMapCanvas {...propsFor({ input: withExtraModule })} />)
      await screen.findByRole('treeitem', { name: 'extra, module' })
      expect(viewportOf(view.container)).toBe(fitted)
    })

    it('keeps the previous positions when the input changes', async () => {
      open('dir:src', 'py:pkg:shop')
      const engine = recordingEngine()
      const view = renderCodeMap(<CodeMapCanvas {...propsFor()} />, { engine })
      await screen.findByRole('treeitem', { name: 'orders, module' })
      expect(engine.calls).toHaveLength(1)
      expect(engine.calls[0]?.previous.size).toBe(0)
      const [first] = engine.results

      view.rerender(<CodeMapCanvas {...propsFor({ input: withExtraModule })} />)
      await screen.findByRole('treeitem', { name: 'extra, module' })

      // the layout is given where every node was, and what it remembered of how they got there
      expect(engine.calls).toHaveLength(2)
      expect(engine.calls[1]?.previous).toEqual(first?.positions)
      expect(engine.calls[1]?.memory).toBe(first?.memory)
    })

    it('starts from nothing for another repository', async () => {
      open('dir:src')
      useCodeMapStore.getState().seed('other', new Set(['dir:src']))
      const engine = recordingEngine()
      const view = renderCodeMap(<CodeMapCanvas {...propsFor()} />, { engine })
      await shop()

      view.rerender(<CodeMapCanvas {...propsFor({ repositoryId: 'other' })} />)
      await vi.waitFor(() => expect(engine.calls).toHaveLength(2))

      expect(engine.calls[1]?.previous.size).toBe(0)
      expect(engine.calls[1]?.memory).toBeUndefined()
    })

    it('follows the light and dark themes', async () => {
      open('dir:src')
      function ChooseDark() {
        const { setTheme } = useTheme()
        return (
          <button type="button" onClick={() => setTheme('dark')}>
            Dark
          </button>
        )
      }
      const view = renderCodeMap(
        <>
          <ChooseDark />
          <CodeMapCanvas {...propsFor()} />
        </>,
        { theme: 'light' },
      )
      await shop()
      const flow = () => view.container.querySelector('.react-flow')
      expect(flow()).toHaveClass('light')

      fireEvent.click(screen.getByRole('button', { name: 'Dark' }))

      await vi.waitFor(() => expect(flow()).toHaveClass('dark'))
    })

    it('draws a dotted ground, a reference for panning', async () => {
      open('dir:src')
      const view = renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      await shop()

      const ground = view.container.querySelector(
        '.react-flow__background-pattern',
      )

      expect(ground).toHaveClass('dots')
    })

    it('draws no React Flow attribution', async () => {
      open('dir:src')
      const view = renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      await shop()

      expect(
        view.container.querySelector('.react-flow__attribution'),
      ).toBeNull()
      expect(
        screen.queryByRole('link', { name: 'React Flow attribution' }),
      ).toBeNull()
    })

    it('says it is busy while a newer map is made', async () => {
      open('dir:src')
      const view = renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      expect(await tree()).toHaveAttribute('aria-busy', 'false')

      view.rerender(<CodeMapCanvas {...propsFor({ updating: true })} />)

      await vi.waitFor(async () =>
        expect(await tree()).toHaveAttribute('aria-busy', 'true'),
      )
      // the map stays on screen and usable while it updates
      expect(await shop()).toBeVisible()
    })

    it('shows a skeleton until the first layout', async () => {
      open('dir:src')
      renderCodeMap(<CodeMapCanvas {...propsFor()} />)

      expect(
        screen.getByRole('status', { name: 'Loading the code map' }),
      ).toBeInTheDocument()

      await shop()
      expect(
        screen.queryByRole('status', { name: 'Loading the code map' }),
      ).toBeNull()
    })

    it('says so when the layout fails', async () => {
      open('dir:src')
      const engine: LayoutEngine = {
        layout: () => Promise.reject(new Error('the worker could not start')),
        dispose: () => {},
      }
      renderCodeMap(<CodeMapCanvas {...propsFor()} />, { engine })

      expect(
        await screen.findByText('The code map could not be drawn'),
      ).toBeInTheDocument()
      expect(screen.getByText('the worker could not start')).toBeInTheDocument()
      expect(
        screen.queryByRole('status', { name: 'Loading the code map' }),
      ).toBeNull()
    })

    it('says nothing when the layout engine is shut down', async () => {
      open('dir:src')
      const engine: LayoutEngine = {
        layout: () =>
          Promise.reject(
            new DOMException('The layout engine was disposed.', 'AbortError'),
          ),
        dispose: () => {},
      }
      renderCodeMap(<CodeMapCanvas {...propsFor()} />, { engine })

      await vi.waitFor(() =>
        expect(
          screen.getByRole('status', { name: 'Loading the code map' }),
        ).toBeInTheDocument(),
      )
      expect(screen.queryByText('The code map could not be drawn')).toBeNull()
    })
  })

  describe('the first view', () => {
    const idsOf = (options: FitViewOptions | undefined) =>
      options?.nodes?.map((node) => node.id) ?? null
    /** One package of three modules and sixty outside packages, which the modules import. */
    const withManyOutside = (() => {
      const outside = Array.from({ length: 60 }, (_, index) =>
        extNode(`lib${index}`, index % 3 === 0 ? 'stdlib' : 'third-party'),
      )
      return codeMap(
        [
          pkgNode('py:pkg:p'),
          modNode('py:mod:p.a', 'py:pkg:p'),
          modNode('py:mod:p.b', 'py:pkg:p'),
          modNode('py:mod:p.c', 'py:pkg:p'),
          ...outside,
        ],
        outside.map((each, index) =>
          importEdge(
            ['py:mod:p.a', 'py:mod:p.b', 'py:mod:p.c'][index % 3] as string,
            each.id,
          ),
        ),
      )
    })()

    it('is fitted to what the repository wrote, with the outside packages left out of the fit', async () => {
      open('py:pkg:p')
      const view = renderPannable(
        <CodeMapCanvas {...propsFor({ input: withManyOutside })} />,
      )
      await screen.findByRole('treeitem', { name: 'c, module' })
      await vi.waitFor(() => expect(view.fits()).toBe(1))

      const ids = idsOf(view.fitOptions()[0])

      expect(ids).toEqual([
        'py:pkg:p',
        'py:mod:p.a',
        'py:mod:p.b',
        'py:mod:p.c',
      ])
      expect(ids?.some((id) => id.startsWith('py:ext:'))).toBe(false)
      // they are still drawn, in their layer at the foot: only the fit leaves them out
      expect(
        screen.getAllByRole('treeitem', { name: /^lib\d+, / }),
      ).toHaveLength(60)
    })

    it('never goes below the zoom at which names are drawn', async () => {
      open('py:pkg:p')
      const view = renderPannable(
        <CodeMapCanvas {...propsFor({ input: withManyOutside })} />,
      )
      await screen.findByRole('treeitem', { name: 'c, module' })
      await vi.waitFor(() => expect(view.fits()).toBe(1))

      expect(view.fitOptions()[0]?.minZoom).toBe(NAMES_FROM_ZOOM)
    })

    it('is fitted the same way for a repository shaped like the corpus’s src layout', async () => {
      open('dir:src', 'py:pkg:shop', 'dir:scripts')
      const view = renderPannable(<CodeMapCanvas {...propsFor()} />)
      await screen.findByRole('treeitem', { name: 'orders, module' })
      await vi.waitFor(() => expect(view.fits()).toBe(1))

      const options = view.fitOptions()[0]

      expect(options?.minZoom).toBe(NAMES_FROM_ZOOM)
      expect(idsOf(options)).toContain('py:mod:shop.orders')
      expect(idsOf(options)).not.toContain('py:ext:json')
    })

    it('is what Zoom to fit is not: it fits everything, outside packages too', async () => {
      setMediaFeatures({ prefersReducedMotion: true })
      const user = userEvent.setup()
      open('py:pkg:p')
      const view = renderPannable(
        <CodeMapCanvas {...propsFor({ input: withManyOutside })} />,
      )
      await screen.findByRole('treeitem', { name: 'c, module' })
      await vi.waitFor(() => expect(view.fits()).toBe(1))

      await user.click(screen.getByRole('button', { name: /^Zoom: \d+%$/ }))
      await user.click(
        await screen.findByRole('menuitem', { name: /^Zoom to fit/ }),
      )

      await vi.waitFor(() => expect(view.fits()).toBe(2))
      const asked = view.fitOptions()[1]
      expect(asked?.nodes).toBeUndefined()
      expect(asked?.minZoom).toBeUndefined()
    })

    it('is not fitted again for a map that comes back, which keeps the view the user left', async () => {
      open('py:pkg:p')
      const first = renderPannable(
        <CodeMapCanvas {...propsFor({ input: withManyOutside })} />,
      )
      await screen.findByRole('treeitem', { name: 'c, module' })
      await vi.waitFor(() => expect(first.fits()).toBe(1))
      // the user pans once the first fit has landed (it saves the view when it settles); a pan
      // made while it is still being measured would be undone by it
      await vi.waitFor(() =>
        expect(
          selectLayout(useCodeMapStore.getState(), 'repo', 'code')?.viewport,
        ).toBeTruthy(),
      )
      await first.pan({ x: 50, y: 60, zoom: 0.5 })
      await vi.waitFor(() =>
        expect(
          selectLayout(useCodeMapStore.getState(), 'repo', 'code')?.viewport,
        ).toEqual({ x: 50, y: 60, zoom: 0.5 }),
      )
      first.unmount()

      const second = renderPannable(
        <CodeMapCanvas {...propsFor({ input: withManyOutside })} />,
      )
      await screen.findByRole('treeitem', { name: 'c, module' })

      await vi.waitFor(() =>
        expect(viewportNumbers(second.container)).toEqual([50, 60, 0.5]),
      )
      expect(second.fits()).toBe(0)
    })
  })

  describe('coming back to a map', () => {
    const panned = { x: 50, y: 60, zoom: 0.5 }
    const savedViewport = (repositoryId = 'repo') =>
      selectLayout(useCodeMapStore.getState(), repositoryId, 'code')?.viewport

    it('keeps the positions and the view across a remount', async () => {
      // a hidden pane, or a change of layout, unmounts the canvas and mounts it again
      open('dir:src', 'py:pkg:shop')
      const engine = recordingEngine()
      const first = renderPannable(<CodeMapCanvas {...propsFor()} />, {
        engine,
      })
      await screen.findByRole('treeitem', { name: 'orders, module' })
      await vi.waitFor(() =>
        expect(viewportNumbers(first.container)).not.toEqual([0, 0, 1]),
      )
      expect(first.fits()).toBe(1)
      await first.pan(panned)
      await vi.waitFor(() => expect(savedViewport()).toEqual(panned))
      first.unmount()

      const second = renderPannable(<CodeMapCanvas {...propsFor()} />, {
        engine,
      })
      await screen.findByRole('treeitem', { name: 'orders, module' })

      // the layout is given where everything was, and what it remembered of how it got there
      expect(engine.calls).toHaveLength(2)
      expect(engine.calls[1]?.previous).toEqual(engine.results[0]?.positions)
      expect(engine.calls[1]?.memory).toBe(engine.results[0]?.memory)
      // the view is where the user left it, and was not fitted again
      await vi.waitFor(() =>
        expect(viewportNumbers(second.container)).toEqual([50, 60, 0.5]),
      )
      expect(second.fits()).toBe(0)
    })

    describe('a deep link asked for on load', () => {
      /** A canvas left at `panned`, then mounted again as a reload would, with the ask made. */
      async function reload(restoring: boolean, left: Viewport = panned) {
        setMediaFeatures({ prefersReducedMotion: true })
        open('dir:src', 'py:pkg:shop')
        const first = renderPannable(<CodeMapCanvas {...propsFor()} />)
        await screen.findByRole('treeitem', { name: 'orders, module' })
        await vi.waitFor(() =>
          expect(viewportNumbers(first.container)).not.toEqual([0, 0, 1]),
        )
        await first.pan(left)
        await vi.waitFor(() => expect(savedViewport()).toEqual(left))
        first.unmount()

        useCodeMapStore
          .getState()
          .requestReveal('repo', 'py:mod:shop.orders', { restoring })
        const second = renderPannable(<CodeMapCanvas {...propsFor()} />)
        await screen.findByRole('treeitem', { name: 'orders, module' })
        await vi.waitFor(() =>
          expect(useCodeMapStore.getState().reveal).toBeNull(),
        )
        return second
      }

      it('returns to the saved view, not to a centring of the node', async () => {
        const second = await reload(true)

        await vi.waitFor(() =>
          expect(viewportNumbers(second.container)).toEqual([50, 60, 0.5]),
        )
      })

      it('pans the least that brings an off-screen node into view, which is not a centring', async () => {
        const away = { x: -5000, y: -5000, zoom: 0.5 }
        const restored = await reload(true, away)
        await vi.waitFor(() =>
          expect(viewportNumbers(restored.container)).not.toEqual([
            -5000, -5000, 0.5,
          ]),
        )
        const leastPan = viewportNumbers(restored.container)
        restored.unmount()

        const centred = await reload(false, away)
        await vi.waitFor(() =>
          expect(viewportNumbers(centred.container)).not.toEqual([
            -5000, -5000, 0.5,
          ]),
        )

        // both bring the node into view; only the search's pick puts it in the middle
        expect(leastPan).not.toEqual(viewportNumbers(centred.container))
      })

      it('is centred when it is a pick of the search, which asks for a centring', async () => {
        const second = await reload(false)

        await vi.waitFor(() =>
          expect(viewportNumbers(second.container)).not.toEqual([50, 60, 0.5]),
        )
      })
    })

    it("keeps a repository's positions and view when it comes back", async () => {
      open('dir:src', 'py:pkg:shop')
      useCodeMapStore.getState().seed('other', new Set(['dir:src']))
      const engine = recordingEngine()
      const flow = renderPannable(<CodeMapCanvas {...propsFor()} />, {
        engine,
      })
      await screen.findByRole('treeitem', { name: 'orders, module' })
      await vi.waitFor(() =>
        expect(viewportNumbers(flow.container)).not.toEqual([0, 0, 1]),
      )
      await flow.pan(panned)
      await vi.waitFor(() => expect(savedViewport()).toEqual(panned))

      // another repository starts from nothing, and is fitted once
      flow.rerender(<CodeMapCanvas {...propsFor({ repositoryId: 'other' })} />)
      await vi.waitFor(() => expect(engine.calls).toHaveLength(2))
      expect(engine.calls[1]?.previous.size).toBe(0)
      expect(engine.calls[1]?.memory).toBeUndefined()
      // a fit settles once React Flow has measured the nodes: bounded, and not tied to 1 s
      await vi.waitFor(() => expect(flow.fits()).toBe(2), { timeout: 5_000 })

      // and the first one comes back as it was left
      flow.rerender(<CodeMapCanvas {...propsFor()} />)
      await vi.waitFor(() => expect(engine.calls).toHaveLength(3))
      expect(engine.calls[2]?.previous).toEqual(engine.results[0]?.positions)
      expect(engine.calls[2]?.memory).toBe(engine.results[0]?.memory)
      await screen.findByRole('treeitem', { name: 'orders, module' })
      await vi.waitFor(() =>
        expect(viewportNumbers(flow.container)).toEqual([50, 60, 0.5]),
      )
      expect(flow.fits()).toBe(2)
    })

    it('opens the first view on top of what was opened before it', async () => {
      // a search pick can reveal a node before the repository's first view has been drawn
      useCodeMapStore.getState().expandAncestors('repo', ['py:pkg:modules'])
      renderCodeMap(<CodeMapCanvas {...propsFor({ input: dddLayout })} />)

      expect(
        await screen.findByRole('treeitem', { name: /^modules, package/ }),
      ).toHaveAttribute('aria-expanded', 'true')
      expect(
        screen.getByRole('treeitem', { name: /^src, source root/ }),
      ).toHaveAttribute('aria-expanded', 'true')
    })
  })

  describe('focus on a node that opens', () => {
    it('does not take focus when its disclosure is pressed', async () => {
      open('dir:src')
      const user = userEvent.setup()
      const onSelect = vi.fn()
      renderCodeMap(<CodeMapCanvas {...propsFor({ onSelect })} />)
      const button = disclosure(await shop())

      // a press that is not cancelled gives the button focus
      expect(fireEvent.mouseDown(button)).toBe(false)
      fireEvent.click(button)

      // the package opens, and focus is on it, not on a button
      const opened = await screen.findByRole('treeitem', {
        name: /^shop, package/,
        expanded: true,
      })
      await vi.waitFor(() => expect(opened).toHaveFocus())
      // so Enter inspects it and does not close it
      await user.keyboard('{Enter}')
      expect(onSelect).toHaveBeenCalledWith('py:pkg:shop')
      expect(
        screen.getByRole('treeitem', { name: /^shop, package/ }),
      ).toHaveAttribute('aria-expanded', 'true')
    })

    it('keeps focus on a package that Enter opens', async () => {
      // a package and the group it becomes are different elements
      open('dir:src')
      const user = userEvent.setup()
      renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      const closed = await shop()
      closed.focus()

      await user.keyboard('{Enter}')

      const opened = await screen.findByRole('treeitem', {
        name: /^shop, package/,
        expanded: true,
      })
      await vi.waitFor(() => expect(opened).toHaveFocus())
    })

    it('keeps focus on a package that closes', async () => {
      open('dir:src', 'py:pkg:shop')
      renderCodeMap(<CodeMapCanvas {...propsFor()} />)

      fireEvent.click(disclosure(await shop()))

      const closed = await screen.findByRole('treeitem', {
        name: /^shop, package/,
        expanded: false,
      })
      await vi.waitFor(() => expect(closed).toHaveFocus())
    })

    // A node takes focus back only when the focus was lost with its old element. These put a button
    // beside the canvas, as the search box is.
    const withButtonBeside = () => (
      <>
        <button type="button">Elsewhere</button>
        <CodeMapCanvas {...propsFor()} />
      </>
    )
    const elsewhere = () => screen.getByRole('button', { name: 'Elsewhere' })

    it('does not take focus back after the user moved it elsewhere', async () => {
      open('dir:src')
      const user = userEvent.setup()
      const { engine, release } = gatedEngine()
      renderCodeMap(withButtonBeside(), { engine })
      const closed = await shop()
      closed.focus()
      await user.keyboard('{Enter}')

      // the layout is still running when the user moves on
      elsewhere().focus()
      release()

      const opened = await screen.findByRole('treeitem', {
        name: /^shop, package/,
        expanded: true,
      })
      expect(opened).not.toHaveFocus()
      expect(elsewhere()).toHaveFocus()
    })

    it("does not take focus back from the canvas's own controls", async () => {
      // the zoom panel and the minimap sit inside React Flow's root: only the node layer is the
      // tree's, so a press on a control while a layout runs keeps the focus it took
      open('dir:src')
      const user = userEvent.setup()
      const { engine, release } = gatedEngine()
      renderCodeMap(<CodeMapCanvas {...propsFor()} />, { engine })
      const closed = await shop()
      closed.focus()
      await user.keyboard('{Enter}')

      screen.getByRole('button', { name: 'Zoom in' }).focus()
      release()

      const opened = await screen.findByRole('treeitem', {
        name: /^shop, package/,
        expanded: true,
      })
      expect(opened).not.toHaveFocus()
      expect(screen.getByRole('button', { name: 'Zoom in' })).toHaveFocus()
    })

    it('does not take focus back once it has left the canvas, even if it rests on the page', async () => {
      // focus on the page itself is also what is left when the old element goes: only leaving
      // the canvas tells the two apart
      open('dir:src')
      const user = userEvent.setup()
      const { engine, release } = gatedEngine()
      renderCodeMap(withButtonBeside(), { engine })
      const closed = await shop()
      closed.focus()
      await user.keyboard('{Enter}')

      elsewhere().focus()
      elsewhere().blur()
      release()

      await screen.findByRole('treeitem', {
        name: /^shop, package/,
        expanded: true,
      })
      expect(document.body).toHaveFocus()
    })

    it('leaves focus where it is when a pointer opens a package from outside the canvas', async () => {
      // the press on a disclosure is cancelled, so it moves no focus and no blur says it is elsewhere
      open('dir:src')
      renderCodeMap(withButtonBeside())
      const closed = await shop()
      elsewhere().focus()

      fireEvent.click(disclosure(closed))

      await screen.findByRole('treeitem', {
        name: /^shop, package/,
        expanded: true,
      })
      expect(elsewhere()).toHaveFocus()
    })

    it('takes no focus later after a failed open is undone', async () => {
      open('dir:src')
      renderCodeMap(withButtonBeside(), { engine: failingOn(2) })
      // opening fails: the package is open in the store and drawn closed
      fireEvent.click(disclosure(await shop()))
      await screen.findByRole('alert')
      // pressing it again closes it, and the map is drawn
      fireEvent.click(disclosure(await shop()))
      await vi.waitFor(() => expect(screen.queryByRole('alert')).toBeNull())

      // later the package is opened by something else (a search, the URL), while focus is elsewhere
      elsewhere().focus()
      act(() =>
        useCodeMapStore.getState().expandAncestors('repo', ['py:pkg:shop']),
      )

      await screen.findByRole('treeitem', {
        name: /^shop, package/,
        expanded: true,
      })
      expect(elsewhere()).toHaveFocus()
    })

    it('takes no focus for an open that failed, when something else draws it', async () => {
      open('dir:src')
      renderCodeMap(withButtonBeside(), { engine: failingOn(2) })
      // opening `shop` fails: it is open in the store, and drawn closed
      fireEvent.click(disclosure(await shop()))
      await screen.findByRole('alert')

      // revealing something inside it draws the map again, with `shop` open
      act(() =>
        useCodeMapStore
          .getState()
          .expandAncestors('repo', ['py:pkg:shop.models']),
      )

      await screen.findByRole('treeitem', {
        name: /^shop, package/,
        expanded: true,
      })
      expect(document.body).toHaveFocus()
    })

    it('forgets a toggle that the map never showed', async () => {
      open('dir:src')
      const engine = recordingEngine()
      renderCodeMap(withButtonBeside(), { engine })
      const closed = await shop()
      // opened and closed again before the layout lands: the map never shows it open
      act(() => {
        fireEvent.click(disclosure(closed))
        useCodeMapStore.getState().toggle('repo', 'py:pkg:shop')
      })
      await vi.waitFor(() => expect(engine.results).toHaveLength(2))
      await act(async () => {})

      // when something else opens it later, nothing takes focus
      act(() =>
        useCodeMapStore.getState().expandAncestors('repo', ['py:pkg:shop']),
      )

      await screen.findByRole('treeitem', {
        name: /^shop, package/,
        expanded: true,
      })
      expect(document.body).toHaveFocus()
    })
  })

  describe('a layout that fails', () => {
    it('leaves the last map under a one-line error, in plain words, when an expand fails', async () => {
      open('dir:src')
      renderCodeMap(<CodeMapCanvas {...propsFor()} />, {
        engine: failingOn(2),
      })
      fireEvent.click(disclosure(await shop()))

      const alert = await screen.findByRole('alert')

      // what the worker said is for the logs, not for the person looking at the map
      expect(alert).toHaveTextContent(
        'The code map could not be redrawn. The last map is still shown.',
      )
      expect(alert).not.toHaveTextContent('the worker died')
      // the map is still there, whole and usable
      expect(await tree()).toBeVisible()
      expect(
        screen.getByRole('treeitem', { name: /^shop, package/ }),
      ).toBeVisible()
      expect(screen.queryByText('The code map could not be drawn')).toBeNull()
    })

    it('logs what the worker said, which the strip leaves out', async () => {
      const logged = vi.spyOn(console, 'error').mockImplementation(() => {})
      open('dir:src')
      renderCodeMap(<CodeMapCanvas {...propsFor()} />, {
        engine: failingOn(2),
      })
      fireEvent.click(disclosure(await shop()))
      await screen.findByRole('alert')

      expect(logged).toHaveBeenCalledWith(
        'The code map could not be laid out',
        expect.objectContaining({ message: 'the worker died' }),
      )
    })

    it('floats over the canvas as a panel at the top, not as a strip above it', async () => {
      // a strip above the canvas pushes the map down; the failure is a panel of the canvas, so
      // the reveals and the fit keep nodes clear of it
      open('dir:src')
      renderCodeMap(
        <section aria-label="Code map">
          <CodeMapCanvas {...propsFor()} />
        </section>,
        { engine: failingOn(2) },
      )
      fireEvent.click(disclosure(await shop()))

      const region = screen.getByRole('region', { name: 'Code map' })
      const alert = await within(region).findByRole('alert')

      const panel = alert.closest('.react-flow__panel')
      expect(panel).toHaveClass('top', 'center')
    })

    it('sits above the truncation notice when both show', async () => {
      open('dir:src')
      renderCodeMap(<CodeMapCanvas {...propsFor({ maxNodes: 4 })} />, {
        engine: failingOn(2),
      })
      // the limit cuts the first map; the next layout, which a filter asks for, fails
      await drawnTree()
      act(() => useCodeMapStore.getState().setShowTests('repo', true))
      const alert = await screen.findByRole('alert')
      const notice = await screen.findByRole('status')

      expect(
        alert.compareDocumentPosition(notice) &
          Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy()
      expect(alert.closest('.react-flow__panel')).toBe(
        notice.closest('.react-flow__panel'),
      )
    })

    it('lets the user close what caused it, and the error goes', async () => {
      open('dir:src')
      renderCodeMap(<CodeMapCanvas {...propsFor()} />, {
        engine: failingOn(2),
      })
      fireEvent.click(disclosure(await shop()))
      await screen.findByRole('alert')

      // the package is open in the store but drawn closed: pressing it again closes it
      fireEvent.click(disclosure(await shop()))

      await vi.waitFor(() => expect(screen.queryByRole('alert')).toBeNull())
      expect(await shop()).toBeVisible()
      // the toggle was a close, whatever the map showed: the package it was pressed on has focus
      await vi.waitFor(async () => expect(await shop()).toHaveFocus())
    })

    it("does not show one repository's failure on another", async () => {
      open('dir:src')
      useCodeMapStore.getState().seed('other', new Set(['dir:src']))
      const real = createSyncLayout()
      let calls = 0
      let release: (() => void) | undefined
      const engine: LayoutEngine = {
        layout: (input) => {
          calls += 1
          if (calls === 1) return Promise.reject(new Error('the worker died'))
          // the second repository's layout is still running
          return new Promise((resolve) => {
            release = () => resolve(real.layout(input))
          })
        },
        dispose: () => {},
      }
      const view = renderCodeMap(<CodeMapCanvas {...propsFor()} />, { engine })
      expect(
        await screen.findByText('The code map could not be drawn'),
      ).toBeInTheDocument()

      view.rerender(<CodeMapCanvas {...propsFor({ repositoryId: 'other' })} />)

      await vi.waitFor(() => expect(release).toBeDefined())
      expect(screen.queryByText('The code map could not be drawn')).toBeNull()
      expect(screen.queryByText('the worker died')).toBeNull()
      act(() => release?.())
      expect(await shop()).toBeVisible()
    })
  })

  describe('the motion of nodes that move', () => {
    const wrapperOf = (id: string) => screen.getByTestId(`rf__node-${id}`)

    it('is not there on a first layout, which places the nodes', async () => {
      open('dir:src')
      renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      await drawnTree()

      expect(wrapperOf('dir:scripts').className).not.toContain('transition')
    })

    it('is there once the map is laid out again (an expand makes room)', async () => {
      open('dir:src')
      renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      fireEvent.click(disclosure(await shop()))
      await screen.findByRole('treeitem', { name: 'orders, module' })

      expect(wrapperOf('dir:scripts').className).toContain(
        'transition-transform',
      )
    })

    it('is not there when a canvas comes back to a repository it drew before', async () => {
      open('dir:src')
      const first = renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      fireEvent.click(disclosure(await shop()))
      await screen.findByRole('treeitem', { name: 'orders, module' })
      first.unmount()

      renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      await drawnTree()

      expect(wrapperOf('dir:scripts').className).not.toContain('transition')
    })
  })

  describe('the canvas pill and the minimap', () => {
    const zoomOf = (container: HTMLElement) => viewportNumbers(container)?.[2]
    // the first view is fitted once the map is drawn, and a zoom made before that is undone by it
    const fitted = () =>
      vi.waitFor(() =>
        expect(
          selectLayout(useCodeMapStore.getState(), 'repo', 'code')?.viewport,
        ).toBeTruthy(),
      )
    const pill = () => screen.getByRole('toolbar', { name: 'Canvas controls' })

    it('shows the canvas controls and a minimap, and no slider', async () => {
      open('dir:src')
      renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      await drawnTree()

      expect(
        within(pill())
          .getAllByRole('button')
          .map((button) => button.getAttribute('aria-label')),
      ).toEqual([
        'Select',
        'Pan',
        'Zoom out',
        expect.stringMatching(/^Zoom: \d+%$/),
        'Zoom in',
        'Lock node positions',
      ])
      expect(screen.queryByRole('slider')).toBeNull()
      expect(
        screen.getByRole('img', { name: 'Code map overview' }),
      ).toBeInTheDocument()
    })

    it('is a panel at the bottom left of the canvas, so reveals keep nodes clear of it', async () => {
      open('dir:src')
      renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      await drawnTree()

      expect(pill().closest('.react-flow__panel')).toHaveClass('bottom', 'left')
    })

    it('comes after the tree in the tab order, as one tab stop, and the minimap is no stop', async () => {
      open('dir:src')
      const user = userEvent.setup()
      renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      await drawnTree()

      await user.tab()
      expect(document.activeElement).toHaveAttribute('role', 'treeitem')
      await user.tab()
      expect(pill()).toContainElement(document.activeElement as HTMLElement)
      // the arrow keys move inside the pill; Tab leaves it
      await user.keyboard('{ArrowRight}')
      expect(pill()).toContainElement(document.activeElement as HTMLElement)
      await user.tab()
      expect(pill()).not.toContainElement(document.activeElement as HTMLElement)
      expect(
        document
          .querySelector('.react-flow__minimap')
          ?.contains(document.activeElement),
      ).toBe(false)
    })

    it('zooms in and out with its buttons, and goes back to 100% from the zoom menu', async () => {
      // d3 cannot animate in jsdom (a pane with no size), and the animation is what reduced
      // motion turns off
      setMediaFeatures({ prefersReducedMotion: true })
      const user = userEvent.setup()
      open('dir:src')
      const view = renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      await drawnTree()
      await fitted()
      const before = zoomOf(view.container) as number

      await user.click(screen.getByRole('button', { name: 'Zoom in' }))
      await vi.waitFor(() =>
        expect(zoomOf(view.container)).toBeGreaterThan(before),
      )

      await user.click(screen.getByRole('button', { name: 'Zoom out' }))
      await vi.waitFor(() => expect(zoomOf(view.container)).toBeCloseTo(before))

      await user.click(screen.getByRole('button', { name: /^Zoom: \d+%$/ }))
      await user.click(
        await screen.findByRole('menuitem', { name: /^Zoom to 100%/ }),
      )
      await vi.waitFor(() => expect(zoomOf(view.container)).toBe(1))
    })

    it('shows the zoom it has, as a percentage', async () => {
      setMediaFeatures({ prefersReducedMotion: true })
      const user = userEvent.setup()
      open('dir:src')
      const view = renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      await drawnTree()
      await fitted()

      await user.click(screen.getByRole('button', { name: /^Zoom: \d+%$/ }))
      await user.click(
        await screen.findByRole('menuitem', { name: 'Zoom to 200%' }),
      )

      await vi.waitFor(() => expect(zoomOf(view.container)).toBe(2))
      expect(
        screen.getByRole('button', { name: 'Zoom: 200%' }),
      ).toHaveTextContent('200%')
    })

    it('fits the map to the pane when asked, and not before', async () => {
      setMediaFeatures({ prefersReducedMotion: true })
      const user = userEvent.setup()
      open('dir:src')
      const view = renderPannable(<CodeMapCanvas {...propsFor()} />)
      await drawnTree()
      await fitted()
      expect(view.fits()).toBe(1)

      await user.click(screen.getByRole('button', { name: /^Zoom: \d+%$/ }))
      await user.click(
        await screen.findByRole('menuitem', { name: /^Zoom to fit/ }),
      )

      await vi.waitFor(() => expect(view.fits()).toBe(2), { timeout: 5_000 })
    })

    it('leaves room under a fitted map for the pill, and not for a slider', async () => {
      setMediaFeatures({ prefersReducedMotion: true })
      const user = userEvent.setup()
      open('dir:src')
      const view = renderPannable(<CodeMapCanvas {...propsFor()} />)
      await drawnTree()
      await fitted()

      await user.click(screen.getByRole('button', { name: /^Zoom: \d+%$/ }))
      await user.click(
        await screen.findByRole('menuitem', { name: /^Zoom to fit/ }),
      )

      await vi.waitFor(() => expect(view.fits()).toBe(2), { timeout: 5_000 })
      // the pill is 36px tall and 15px in from the edge: 72px clears it
      expect(view.fitOptions()[1]?.padding).toMatchObject({ bottom: '72px' })
    })

    describe('the minimap', () => {
      const overview = () =>
        screen.queryByRole('img', { name: 'Code map overview' })

      it('is ReUI’s: 200 x 150, flat, on the card, with the corner’s own 15px margin', async () => {
        open('dir:src')
        renderCodeMap(<CodeMapCanvas {...propsFor()} />)
        await drawnTree()

        const minimap = overview()?.closest('.react-flow__minimap')

        // 200 x 150, the 4:3 React Flow draws its overview in (any other box is letterboxed): a
        // size is a class, never an inline style. React Flow's panel margin (15px) is left alone.
        expect(minimap).toHaveClass('h-37.5', 'w-50')
        expect((minimap as HTMLElement).style.width).toBe('')
        expect((minimap as HTMLElement).style.height).toBe('')
        expect(minimap).not.toHaveClass('m-4')
        // flat: the card's own surface, and no ring, border, radius or shadow
        expect(minimap).toHaveClass('bg-card')
        for (const raised of [
          'ring-1',
          'border',
          'rounded-lg',
          'overflow-hidden',
          'shadow-md',
        ])
          expect(minimap).not.toHaveClass(raised)
      })

      it('shades what the view leaves out with the muted token at 70%', async () => {
        open('dir:src')
        renderCodeMap(<CodeMapCanvas {...propsFor()} />)
        await drawnTree()

        expect(overview()?.closest('.react-flow__minimap')).toHaveClass(
          '[&_.react-flow__minimap-mask]:fill-muted/70',
        )
      })

      it('is hidden when the canvas is narrower than 48rem, by a container query on the canvas', async () => {
        open('dir:src')
        renderCodeMap(<CodeMapCanvas {...propsFor()} />)
        await drawnTree()

        const minimap = overview()?.closest('.react-flow__minimap')

        expect(minimap).toHaveClass('@max-[48rem]:hidden')
        // the pill is wider than half a phone, so the old narrow size (and the room it left above
        // the pill) is gone with it
        expect(minimap).not.toHaveClass('@max-[30rem]:mb-16')
        expect(minimap).not.toHaveClass('@max-[30rem]:h-22.5')
      })

      it('draws its nodes muted at 35%, rounded to 5, and no stroke', async () => {
        open('dir:src')
        renderCodeMap(<CodeMapCanvas {...propsFor()} />)
        await drawnTree()

        const nodes = [
          ...document.querySelectorAll('.react-flow__minimap-node'),
        ]

        expect(nodes.length).toBeGreaterThan(0)
        for (const node of nodes) {
          expect(node).toHaveAttribute('rx', '5')
          // a colour is a class on the node, not an inline fill
          expect(node.getAttribute('style') ?? '').not.toContain('fill')
          // no stroke is set on the node, nor by a variable on the minimap, so React Flow's own
          // default (transparent) stands
          expect(node.getAttribute('style') ?? '').not.toContain('stroke')
        }
        expect(
          document
            .querySelector<HTMLElement>('.react-flow__minimap')
            ?.getAttribute('style') ?? '',
        ).not.toContain('node-stroke')
        expect(
          nodes.filter((node) =>
            node.classList.contains('fill-muted-foreground/35'),
          ).length,
        ).toBeGreaterThan(0)
      })

      it('is hidden while the header menu’s Minimap is off, and drawn again when it is on', async () => {
        open('dir:src')
        renderCodeMap(<CodeMapCanvas {...propsFor()} />)
        await drawnTree()
        expect(overview()).toBeInTheDocument()

        act(() => useLayoutStore.getState().setMinimapOpen(false))
        expect(overview()).toBeNull()

        act(() => useLayoutStore.getState().setMinimapOpen(true))
        expect(overview()).toBeInTheDocument()
      })

      it('is hidden for every repository when the choice is the app’s, not the repository’s', async () => {
        useLayoutStore.setState({ minimapOpen: false })
        useCodeMapStore.getState().seed('other', new Set(['dir:src']))
        renderCodeMap(
          <CodeMapCanvas {...propsFor({ repositoryId: 'other' })} />,
        )
        await drawnTree()

        expect(overview()).toBeNull()
      })

      it('has no menu of its own: the pill holds no view options', async () => {
        open('dir:src')
        renderCodeMap(<CodeMapCanvas {...propsFor()} />)
        await drawnTree()

        expect(
          screen.queryByRole('button', { name: /View options/ }),
        ).toBeNull()
      })
    })
  })

  describe('bringing a node into view when something outside asks', () => {
    const transformOf = (container: HTMLElement) => viewportOf(container) ?? ''

    it('opens the way, pans to the node and gives it focus', async () => {
      setMediaFeatures({ prefersReducedMotion: true })
      open('dir:src')
      const view = renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      await drawnTree()
      await vi.waitFor(() =>
        expect(
          selectLayout(useCodeMapStore.getState(), 'repo', 'code')?.viewport,
        ).toBeTruthy(),
      )
      const before = transformOf(view.container)
      expect(
        screen.queryByRole('treeitem', { name: 'orders, module' }),
      ).toBeNull()

      // what a search pick does: open the ancestors, then ask
      act(() => {
        useCodeMapStore.getState().expandAncestors('repo', ['py:pkg:shop'])
        useCodeMapStore.getState().requestReveal('repo', 'py:mod:shop.orders')
      })

      const orders = await screen.findByRole('treeitem', {
        name: 'orders, module',
      })
      await vi.waitFor(() => expect(orders).toHaveFocus())
      expect(transformOf(view.container)).not.toBe(before)
      // the ask is answered once
      expect(useCodeMapStore.getState().reveal).toBeNull()
    })

    it('pans to the node but leaves the focus where the user has it, outside the node layer', async () => {
      setMediaFeatures({ prefersReducedMotion: true })
      open('dir:src')
      const view = renderCodeMap(
        <>
          <button type="button">Elsewhere</button>
          <CodeMapCanvas {...propsFor()} />
        </>,
      )
      await drawnTree()
      await vi.waitFor(() =>
        expect(
          selectLayout(useCodeMapStore.getState(), 'repo', 'code')?.viewport,
        ).toBeTruthy(),
      )
      const before = transformOf(view.container)
      const elsewhere = screen.getByRole('button', { name: 'Elsewhere' })
      elsewhere.focus()

      act(() => {
        useCodeMapStore.getState().expandAncestors('repo', ['py:pkg:shop'])
        useCodeMapStore.getState().requestReveal('repo', 'py:mod:shop.orders')
      })

      const orders = await screen.findByRole('treeitem', {
        name: 'orders, module',
      })
      await vi.waitFor(() =>
        expect(useCodeMapStore.getState().reveal).toBeNull(),
      )
      await vi.waitFor(() =>
        expect(transformOf(view.container)).not.toBe(before),
      )
      // a few frames, which is as long as the canvas offers focus
      for (let frame = 0; frame < 3; frame += 1) {
        await new Promise((resolve) =>
          requestAnimationFrame(() => resolve(null)),
        )
      }
      expect(elsewhere).toHaveFocus()
      expect(orders).not.toHaveFocus()
    })

    it('takes the focus from the page itself, which holds it when nothing else does', async () => {
      setMediaFeatures({ prefersReducedMotion: true })
      open('dir:src')
      renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      await drawnTree()
      await vi.waitFor(() =>
        expect(
          selectLayout(useCodeMapStore.getState(), 'repo', 'code')?.viewport,
        ).toBeTruthy(),
      )
      ;(document.activeElement as HTMLElement | null)?.blur()
      expect(document.body).toHaveFocus()

      act(() => {
        useCodeMapStore.getState().expandAncestors('repo', ['py:pkg:shop'])
        useCodeMapStore.getState().requestReveal('repo', 'py:mod:shop.orders')
      })

      const orders = await screen.findByRole('treeitem', {
        name: 'orders, module',
      })
      await vi.waitFor(() => expect(orders).toHaveFocus())
    })

    it('drops an ask the next layout does not draw, so a later change never answers it', async () => {
      setMediaFeatures({ prefersReducedMotion: true })
      open('dir:src')
      // a limit that cuts the hit: the pick opens its way, but the map cannot draw it
      const view = renderCodeMap(
        <CodeMapCanvas {...propsFor({ maxNodes: 6 })} />,
      )
      await drawnTree()
      await vi.waitFor(() =>
        expect(
          selectLayout(useCodeMapStore.getState(), 'repo', 'code')?.viewport,
        ).toBeTruthy(),
      )
      expect(
        screen.queryByRole('treeitem', { name: 'orders, module' }),
      ).toBeNull()

      act(() => {
        useCodeMapStore
          .getState()
          .expandAncestors('repo', ['dir:src', 'py:pkg:shop'])
        useCodeMapStore.getState().requestReveal('repo', 'py:mod:shop.orders')
      })

      // the first layout after the pick answers the ask, drawn or not
      await vi.waitFor(() =>
        expect(useCodeMapStore.getState().reveal).toBeNull(),
      )
      const viewport = viewportOf(view.container)
      const focus = document.activeElement

      // a later change draws the node: it must not pan to it or take the focus
      view.rerender(<CodeMapCanvas {...propsFor()} />)
      const orders = await screen.findByRole('treeitem', {
        name: 'orders, module',
      })
      await new Promise((resolve) => requestAnimationFrame(() => resolve(null)))
      await new Promise((resolve) => requestAnimationFrame(() => resolve(null)))

      expect(orders).not.toHaveFocus()
      expect(document.activeElement).toBe(focus)
      expect(viewportOf(view.container)).toBe(viewport)
    })

    it('answers an ask that changes nothing at once, so a later change never answers it', async () => {
      setMediaFeatures({ prefersReducedMotion: true })
      // the node's way is open already, and the limit cuts it: no layout will follow the ask
      open('dir:src', 'py:pkg:shop')
      const page = (maxNodes?: number) => (
        <CodeMapCanvas
          {...propsFor(maxNodes === undefined ? {} : { maxNodes })}
        />
      )
      const view = renderCodeMap(page(6))
      await drawnTree()
      await vi.waitFor(() =>
        expect(
          selectLayout(useCodeMapStore.getState(), 'repo', 'code')?.viewport,
        ).toBeTruthy(),
      )
      expect(
        screen.queryByRole('treeitem', { name: 'orders, module' }),
      ).toBeNull()

      act(() =>
        useCodeMapStore.getState().requestReveal('repo', 'py:mod:shop.orders'),
      )

      // nothing was opened, so no layout follows: the ask is answered against the map on screen
      await vi.waitFor(() =>
        expect(useCodeMapStore.getState().reveal).toBeNull(),
      )
      const viewport = viewportOf(view.container)
      const focus = document.activeElement

      view.rerender(page())
      const orders = await screen.findByRole('treeitem', {
        name: 'orders, module',
      })
      await new Promise((resolve) => requestAnimationFrame(() => resolve(null)))
      await new Promise((resolve) => requestAnimationFrame(() => resolve(null)))

      expect(orders).not.toHaveFocus()
      expect(document.activeElement).toBe(focus)
      expect(viewportOf(view.container)).toBe(viewport)
    })

    it('reveals a node that is drawn when nothing is pending', async () => {
      setMediaFeatures({ prefersReducedMotion: true })
      open('dir:src', 'py:pkg:shop')
      renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      const orders = await screen.findByRole('treeitem', {
        name: 'orders, module',
      })
      await vi.waitFor(() =>
        expect(
          selectLayout(useCodeMapStore.getState(), 'repo', 'code')?.viewport,
        ).toBeTruthy(),
      )

      act(() => {
        useCodeMapStore.getState().requestReveal('repo', 'py:mod:shop.orders')
      })

      await vi.waitFor(() => expect(orders).toHaveFocus())
      expect(useCodeMapStore.getState().reveal).toBeNull()
    })

    /** The engine whose `nth` layout is held until `release()`; the others answer at once. */
    function holdingEngine(nth: number) {
      const real = createSyncLayout()
      let calls = 0
      let release = () => {}
      const engine: LayoutEngine = {
        layout: async (input) => {
          calls += 1
          const result = await real.layout(input)
          if (calls !== nth) return result
          return new Promise((resolve) => {
            release = () => resolve(result)
          })
        },
        dispose: () => {},
      }
      return {
        engine,
        calls: () => calls,
        release: () => act(async () => release()),
      }
    }
    const settled = () =>
      Promise.all([
        new Promise((resolve) => requestAnimationFrame(() => resolve(null))),
        new Promise((resolve) => requestAnimationFrame(() => resolve(null))),
      ])

    it('is answered by the map the layout still running draws, not by the one on screen', async () => {
      setMediaFeatures({ prefersReducedMotion: true })
      const held = holdingEngine(2)
      open('dir:src')
      renderCodeMap(<CodeMapCanvas {...propsFor()} />, { engine: held.engine })
      await screen.findAllByRole('treeitem')
      // the user opens shop, and its layout is slow
      act(() => useCodeMapStore.getState().toggle('repo', 'py:pkg:shop'))
      await vi.waitFor(() => expect(held.calls()).toBe(2))

      // then picks orders, whose way is open in the store already
      act(() => {
        useCodeMapStore.getState().requestReveal('repo', 'py:mod:shop.orders')
      })
      // the map on screen has no orders: that is not the answer
      expect(useCodeMapStore.getState().reveal).not.toBeNull()
      await held.release()

      const orders = await screen.findByRole('treeitem', {
        name: 'orders, module',
      })
      await vi.waitFor(() => expect(orders).toHaveFocus())
      expect(useCodeMapStore.getState().reveal).toBeNull()
    })

    it('answers a pick made after a failed layout with the layout that follows it', async () => {
      setMediaFeatures({ prefersReducedMotion: true })
      const real = createSyncLayout()
      let calls = 0
      let release = () => {}
      const engine: LayoutEngine = {
        layout: async (input) => {
          calls += 1
          if (calls === 2) throw new Error('the worker died')
          const result = await real.layout(input)
          if (calls < 3) return result
          return new Promise((resolve) => {
            release = () => resolve(result)
          })
        },
        dispose: () => {},
      }
      open('dir:src')
      renderCodeMap(<CodeMapCanvas {...propsFor()} />, { engine })
      await screen.findAllByRole('treeitem')
      // an expand fails: the map stays, under the error
      act(() => useCodeMapStore.getState().toggle('repo', 'dir:scripts'))
      expect(await screen.findByRole('alert')).toHaveTextContent(
        'could not be redrawn',
      )

      // then a pick opens shop and asks for orders, and that layout takes a while
      act(() => {
        useCodeMapStore.getState().expandAncestors('repo', ['py:pkg:shop'])
        useCodeMapStore.getState().requestReveal('repo', 'py:mod:shop.orders')
      })
      await vi.waitFor(() => expect(calls).toBe(3))
      // the failure was for the inputs before the pick: this ask is still waiting
      expect(useCodeMapStore.getState().reveal).not.toBeNull()
      await act(async () => release())

      const orders = await screen.findByRole('treeitem', {
        name: 'orders, module',
      })
      await vi.waitFor(() => expect(orders).toHaveFocus())
    })

    it('is answered by the in-flight layout when asked for while one is slow', async () => {
      setMediaFeatures({ prefersReducedMotion: true })
      const held = holdingEngine(2)
      open('dir:src')
      renderCodeMap(<CodeMapCanvas {...propsFor()} />, {
        engine: held.engine,
      })
      await screen.findAllByRole('treeitem')
      // the user opens shop, and its layout is slow
      act(() => useCodeMapStore.getState().toggle('repo', 'py:pkg:shop'))
      await vi.waitFor(() => expect(held.calls()).toBe(2))

      // then asks for orders: its way is open already, but the map on screen lacks it
      act(() =>
        useCodeMapStore.getState().requestReveal('repo', 'py:mod:shop.orders'),
      )
      expect(useCodeMapStore.getState().reveal).not.toBeNull()
      await held.release()

      const orders = await screen.findByRole('treeitem', {
        name: 'orders, module',
      })
      await vi.waitFor(() => expect(orders).toHaveFocus())
    })

    it('is cleared by a toggle of the user’s, so what the toggle draws is not revealed', async () => {
      setMediaFeatures({ prefersReducedMotion: true })
      const held = holdingEngine(2)
      open('dir:src')
      renderCodeMap(<CodeMapCanvas {...propsFor()} />, { engine: held.engine })
      await screen.findAllByRole('treeitem')
      act(() => {
        useCodeMapStore
          .getState()
          .expandAncestors('repo', ['dir:src', 'py:pkg:shop'])
        useCodeMapStore.getState().requestReveal('repo', 'py:mod:shop.orders')
      })
      await vi.waitFor(() => expect(held.calls()).toBe(2))
      const focus = document.activeElement

      // the user opens another package while the pick's layout is slow
      act(() => useCodeMapStore.getState().toggle('repo', 'py:pkg:shop.models'))
      expect(useCodeMapStore.getState().reveal).toBeNull()
      await held.release()

      const orders = await screen.findByRole('treeitem', {
        name: 'orders, module',
      })
      await settled()
      expect(orders).not.toHaveFocus()
      expect(document.activeElement).toBe(focus)
    })

    it('is cleared when the user goes back to the level they left, before it lands', async () => {
      setMediaFeatures({ prefersReducedMotion: true })
      const held = holdingEngine(2)
      open('dir:src')
      let setLevel: (level: 'module' | 'package') => void = () => {}
      function Page() {
        const [level, set] = useState<'module' | 'package'>('package')
        setLevel = set
        return <CodeMapCanvas {...propsFor({ level })} />
      }
      const view = renderCodeMap(<Page />, { engine: held.engine })
      await drawnTree()
      await vi.waitFor(() =>
        expect(
          selectLayout(useCodeMapStore.getState(), 'repo', 'code')?.viewport,
        ).toBeTruthy(),
      )

      // a pick at the Packages level: the Modules level arrives, and its layout is slow
      act(() => {
        useCodeMapStore
          .getState()
          .expandAncestors('repo', ['dir:src', 'py:pkg:shop'])
        useCodeMapStore
          .getState()
          .requestReveal('repo', 'py:mod:shop.orders', { level: 'module' })
        setLevel('module')
      })
      await vi.waitFor(() => expect(held.calls()).toBe(2))
      // the user changes their mind before it lands
      act(() => setLevel('package'))
      await vi.waitFor(() =>
        expect(useCodeMapStore.getState().reveal).toBeNull(),
      )
      await vi.waitFor(() => expect(held.calls()).toBe(3))
      await held.release()
      await settled()
      const viewport = viewportOf(view.container)
      const focus = document.activeElement

      // a later switch of their own to Modules draws orders, and moves neither focus nor view
      act(() => setLevel('module'))
      const orders = await screen.findByRole('treeitem', {
        name: 'orders, module',
      })
      await settled()

      expect(orders).not.toHaveFocus()
      expect(document.activeElement).toBe(focus)
      expect(viewportOf(view.container)).toBe(viewport)
    })

    it('waits for the level a pick asked for, however late the level arrives', async () => {
      setMediaFeatures({ prefersReducedMotion: true })
      open('dir:src')
      // the page owns the level (the URL's, in the app), and changes it a tick after the pick
      let setLevel: (level: 'module' | 'package') => void = () => {}
      function Page() {
        const [level, set] = useState<'module' | 'package'>('package')
        setLevel = set
        return <CodeMapCanvas {...propsFor({ level })} />
      }
      renderCodeMap(<Page />)
      await drawnTree()
      await vi.waitFor(() =>
        expect(
          selectLayout(useCodeMapStore.getState(), 'repo', 'code')?.viewport,
        ).toBeTruthy(),
      )
      expect(
        screen.queryByRole('treeitem', { name: 'orders, module' }),
      ).toBeNull()

      // what a pick at the Packages level does: open the way, ask for the Modules level, ask
      act(() => {
        useCodeMapStore
          .getState()
          .expandAncestors('repo', ['dir:src', 'py:pkg:shop'])
        setTimeout(() => act(() => setLevel('module')), 0)
        useCodeMapStore
          .getState()
          .requestReveal('repo', 'py:mod:shop.orders', { level: 'module' })
      })

      const orders = await screen.findByRole('treeitem', {
        name: 'orders, module',
      })
      await vi.waitFor(() => expect(orders).toHaveFocus())
      expect(useCodeMapStore.getState().reveal).toBeNull()
    })

    for (const when of ['a tick before', 'in the same batch as']) {
      it(`answers a request for another repository made ${when} the canvas goes to it`, async () => {
        setMediaFeatures({ prefersReducedMotion: true })
        open('dir:src')
        useCodeMapStore
          .getState()
          .seed('other', new Set(['dir:src', 'py:pkg:shop']))
        const view = renderCodeMap(<CodeMapCanvas {...propsFor()} />)
        await screen.findAllByRole('treeitem')
        const ask = () =>
          useCodeMapStore
            .getState()
            .requestReveal('other', 'py:mod:shop.orders')
        const toOther = () =>
          view.rerender(
            <CodeMapCanvas {...propsFor({ repositoryId: 'other' })} />,
          )

        // a link to B: the request is made, then the route commits B
        if (when === 'a tick before') {
          act(() => ask())
          act(() => toOther())
        } else {
          act(() => {
            ask()
            toOther()
          })
        }

        const orders = await screen.findByRole('treeitem', {
          name: 'orders, module',
        })
        await vi.waitFor(() => expect(orders).toHaveFocus())
        expect(useCodeMapStore.getState().reveal).toBeNull()
      })
    }

    it('drops a pending ask for A when a new canvas is mounted for B, so coming back to A never answers it', async () => {
      setMediaFeatures({ prefersReducedMotion: true })
      open('dir:src', 'py:pkg:shop')
      useCodeMapStore.getState().seed('other', new Set(['dir:src']))
      // on A at the Packages level, a pick asks for orders at the Modules level: it waits
      const a = renderCodeMap(
        <CodeMapCanvas {...propsFor({ level: 'package' })} />,
      )
      await screen.findAllByRole('treeitem')
      act(() =>
        useCodeMapStore
          .getState()
          .requestReveal('repo', 'py:mod:shop.orders', { level: 'module' }),
      )
      // the page goes to B and mounts a new canvas there (keyed by repository)
      a.unmount()
      const b = renderCodeMap(
        <CodeMapCanvas {...propsFor({ repositoryId: 'other' })} />,
      )
      await screen.findAllByRole('treeitem')
      await vi.waitFor(() =>
        expect(useCodeMapStore.getState().reveal).toBeNull(),
      )
      b.unmount()

      // later the user comes back to A, at the Modules level
      renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      const orders = await screen.findByRole('treeitem', {
        name: 'orders, module',
      })
      await settled()
      expect(orders).not.toHaveFocus()
    })

    it('answers a request for B made before a new canvas mounts on B', async () => {
      setMediaFeatures({ prefersReducedMotion: true })
      useCodeMapStore
        .getState()
        .seed('other', new Set(['dir:src', 'py:pkg:shop']))
      // a deep link into B: the request first, then the canvas
      act(() =>
        useCodeMapStore.getState().requestReveal('other', 'py:mod:shop.orders'),
      )
      renderCodeMap(<CodeMapCanvas {...propsFor({ repositoryId: 'other' })} />)

      const orders = await screen.findByRole('treeitem', {
        name: 'orders, module',
      })
      await vi.waitFor(() => expect(orders).toHaveFocus())
      expect(useCodeMapStore.getState().reveal).toBeNull()
    })

    it('drops a pending ask when the canvas goes to another repository, so coming back never answers it', async () => {
      setMediaFeatures({ prefersReducedMotion: true })
      const held = holdingEngine(2)
      open('dir:src')
      useCodeMapStore.getState().seed('other', new Set(['dir:src']))
      const view = renderCodeMap(<CodeMapCanvas {...propsFor()} />, {
        engine: held.engine,
      })
      await screen.findAllByRole('treeitem')
      // a pick in A, whose layout is slow
      act(() => {
        useCodeMapStore.getState().expandAncestors('repo', ['py:pkg:shop'])
        useCodeMapStore.getState().requestReveal('repo', 'py:mod:shop.orders')
      })
      await vi.waitFor(() => expect(held.calls()).toBe(2))

      // the user goes to B, and back to A
      view.rerender(<CodeMapCanvas {...propsFor({ repositoryId: 'other' })} />)
      await vi.waitFor(() =>
        expect(useCodeMapStore.getState().reveal).toBeNull(),
      )
      await held.release()
      view.rerender(<CodeMapCanvas {...propsFor()} />)

      const orders = await screen.findByRole('treeitem', {
        name: 'orders, module',
      })
      await settled()
      expect(orders).not.toHaveFocus()
    })

    describe('on a map that has not had its first fit yet (a link that names a node)', () => {
      // a link: the ask is made before the canvas shows the repository, and the way is open already
      const askBeforeTheMap = () => {
        open('dir:src', 'py:pkg:shop')
        useCodeMapStore.getState().requestReveal('repo', 'py:mod:shop.orders')
      }

      it('is not answered until the first fit has settled, so that the fit never undoes the pan', async () => {
        setMediaFeatures({ prefersReducedMotion: true })
        askBeforeTheMap()
        const view = renderPannable(<CodeMapCanvas {...propsFor()} />, {
          holdFits: true,
        })
        const orders = await screen.findByRole('treeitem', {
          name: 'orders, module',
        })
        // the fit is on the view, but its promise has not settled: the ask waits
        await vi.waitFor(() => expect(view.heldFits()).toBe(1))
        await act(async () => {})
        expect(useCodeMapStore.getState().reveal).not.toBeNull()
        expect(orders).not.toHaveFocus()
        const fitted = viewportOf(view.container)

        await view.releaseFits()

        await vi.waitFor(() => expect(orders).toHaveFocus())
        expect(useCodeMapStore.getState().reveal).toBeNull()
        // the pan came after the fit
        expect(viewportOf(view.container)).not.toBe(fitted)
      })

      it('is answered at once on a map whose first fit settled', async () => {
        setMediaFeatures({ prefersReducedMotion: true })
        open('dir:src', 'py:pkg:shop')
        renderCodeMap(<CodeMapCanvas {...propsFor()} />)
        await drawnTree()
        await vi.waitFor(() =>
          expect(
            selectLayout(useCodeMapStore.getState(), 'repo', 'code')?.viewport,
          ).toBeTruthy(),
        )

        act(() => {
          useCodeMapStore.getState().requestReveal('repo', 'py:mod:shop.orders')
        })

        const orders = await screen.findByRole('treeitem', {
          name: 'orders, module',
        })
        await vi.waitFor(() => expect(orders).toHaveFocus())
        expect(useCodeMapStore.getState().reveal).toBeNull()
      })
    })
  })

  describe('what the map leaves out', () => {
    it('lists nothing above the map: no banner, and no Filters button', async () => {
      open('dir:src')
      renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      await drawnTree()

      // three test modules are hidden, and what hides them is the header menu's to say
      expect(screen.queryByText(/not\sshown/i)).toBeNull()
      expect(screen.queryByRole('button', { name: 'Filters' })).toBeNull()
    })

    it('leaves the filters and their marks to the header’s menu: the canvas draws none', async () => {
      open('dir:src')
      renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      await drawnTree()

      expect(
        screen.queryByRole('button', { name: /filters on|View options/ }),
      ).toBeNull()
      expect(screen.queryByRole('menuitemcheckbox')).toBeNull()
    })

    it('floats a notice when the node limit cuts the map', async () => {
      open('dir:src', 'py:pkg:shop')
      // a 1,500 node map is more than a test needs: the fixture's own tree, with a smaller limit
      renderCodeMap(<CodeMapCanvas {...propsFor({ maxNodes: 4 })} />)
      await drawnTree()

      const notice = await screen.findByRole('status')
      expect(notice).toHaveTextContent(/^Showing 4 of \d+ nodes\./)
      expect(notice.closest('.react-flow__panel')).toHaveClass('top', 'center')
    })

    it('floats no notice while the limit cuts nothing', async () => {
      open('dir:src')
      renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      await drawnTree()

      expect(screen.queryByRole('status')).toBeNull()
    })

    it('switches to the Packages level from the notice', async () => {
      const user = userEvent.setup()
      open('dir:src', 'py:pkg:shop')
      const onLevelChange = vi.fn()
      renderCodeMap(
        <CodeMapCanvas {...propsFor({ maxNodes: 4, onLevelChange })} />,
      )
      await drawnTree()

      await user.click(
        await screen.findByRole('button', { name: 'Show packages' }),
      )

      expect(onLevelChange).toHaveBeenCalledExactlyOnceWith('package')
    })
  })

  describe('dragging a node', () => {
    // a drop lands where the pointer let go, unless a test turns Snap to grid on
    beforeEach(() => {
      useLayoutStore.setState({ snapToGrid: false })
    })
    const store = () => useCodeMapStore.getState()
    /** Where React Flow draws a node on the map, as `[x, y]`: its place through every group. */
    const drawnAt = (id: string) =>
      (placeOf(id).match(/-?\d+(?:\.\d+)?/g) ?? []).map(Number)
    // React Flow's drag (d3-drag) follows the pointer on the press's window, `event.view`. This jsdom
    // takes no window as a MouseEvent's `view`, so the events are made without one and given it.
    const START = { clientX: 200, clientY: 200 }
    function mouse(type: string, by: { x: number; y: number }) {
      const event = new MouseEvent(type, {
        bubbles: true,
        cancelable: true,
        button: 0,
        clientX: START.clientX + by.x,
        clientY: START.clientY + by.y,
      })
      Object.defineProperty(event, 'view', { value: window })
      return event
    }
    // a node follows the pointer from where it passed the 4px threshold: the first move is past it
    const STARTED = { x: 5, y: 0 }
    const past = (by: { x: number; y: number }) => ({
      x: STARTED.x + by.x,
      y: STARTED.y + by.y,
    })
    /** A press on `target`, a move past the threshold, then `by` screen px further; no release. */
    function press(target: Element, by: { x: number; y: number }) {
      fireEvent(target, mouse('mousedown', { x: 0, y: 0 }))
      fireEvent(window, mouse('mousemove', STARTED))
      fireEvent(window, mouse('mousemove', past(by)))
    }
    const release = (by: { x: number; y: number }) =>
      fireEvent(window, mouse('mouseup', past(by)))
    /** A press that wanders `by` and is let go: a click's own small movement. */
    function wiggle(target: Element, by: { x: number; y: number }) {
      fireEvent(target, mouse('mousedown', { x: 0, y: 0 }))
      fireEvent(window, mouse('mousemove', by))
      fireEvent(window, mouse('mouseup', by))
    }
    function dragBy(target: Element, by: { x: number; y: number }) {
      press(target, by)
      release(by)
    }
    /** The map at 100%, so a screen pixel is a pixel of the map. The first view's fit settles a
     * render or more after the map is drawn, and would land over the pan: it is waited for. */
    async function drawnAtFullSize(engine?: LayoutEngine) {
      open('dir:src', 'py:pkg:shop')
      const view = renderPannable(
        <CodeMapCanvas {...propsFor()} />,
        engine ? { engine } : {},
      )
      await drawnTree()
      await vi.waitFor(() =>
        expect(selectLayout(store(), 'repo', 'code')?.viewport).toBeTruthy(),
      )
      await view.pan({ x: 0, y: 0, zoom: 1 })
      await vi.waitFor(() =>
        expect(viewportNumbers(view.container)).toEqual([0, 0, 1]),
      )
      return view
    }
    const orders = () =>
      screen.findByRole('treeitem', { name: 'orders, module' })

    it('lets a node be dragged and pins it where it is dropped', async () => {
      await drawnAtFullSize()
      const before = selectLayout(store(), 'repo', 'code')?.positions.get(
        'py:mod:shop.orders',
      )
      const [x0 = 0, y0 = 0] = drawnAt('py:mod:shop.orders')

      dragBy(await orders(), { x: 120, y: 40 })

      const at = { x: (before?.x ?? 0) + 120, y: (before?.y ?? 0) + 40 }
      expect(
        selectPins(store(), 'repo', 'code').get('py:mod:shop.orders'),
      ).toEqual({
        parent: 'py:pkg:shop',
        position: at,
      })
      await vi.waitFor(() =>
        expect(drawnAt('py:mod:shop.orders')).toEqual([x0 + 120, y0 + 40]),
      )
      expect(
        selectLayout(store(), 'repo', 'code')?.positions.get(
          'py:mod:shop.orders',
        ),
      ).toEqual(at)
    })

    it('lays the map out again with the pin when a node is dropped', async () => {
      const engine = recordingEngine()
      await drawnAtFullSize(engine)
      const calls = engine.calls.length

      dragBy(await orders(), { x: 120, y: 40 })

      await vi.waitFor(() => expect(engine.calls.length).toBe(calls + 1))
      const input = engine.calls.at(-1)
      expect(input?.pins?.get('py:mod:shop.orders')?.parent).toBe('py:pkg:shop')
      expect(input?.previous.get('py:mod:shop.orders')).toEqual(
        input?.pins?.get('py:mod:shop.orders')?.position,
      )
    })

    it('keeps a dropped node where it was dropped while its layout is on the way, though another is dragged meanwhile', async () => {
      // a layout that is held until it is let go: the real worker's, on a big map
      const real = createSyncLayout()
      let holding = false
      const held: (() => void)[] = []
      const engine: LayoutEngine = {
        layout: (input) =>
          holding
            ? new Promise((resolve) => {
                held.push(() => resolve(real.layout(input)))
              })
            : real.layout(input),
        dispose: () => {},
      }
      await drawnAtFullSize(engine)
      const [x = 0, y = 0] = drawnAt('py:mod:shop.orders')
      holding = true

      dragBy(await orders(), { x: 120, y: 40 })
      expect(drawnAt('py:mod:shop.orders')).toEqual([x + 120, y + 40])
      dragBy(
        await screen.findByRole('treeitem', { name: 'payments, module' }),
        { x: 60, y: 0 },
      )

      // the first drop's layout has not come: the module stays where it was left
      expect(drawnAt('py:mod:shop.orders')).toEqual([x + 120, y + 40])
      holding = false
      await act(async () => {
        for (const letGo of held.splice(0)) letGo()
      })
      await vi.waitFor(() =>
        expect(drawnAt('py:mod:shop.orders')).toEqual([x + 120, y + 40]),
      )
    })

    it('drags a group only by its tab', async () => {
      await drawnAtFullSize()
      const group = await shop()

      // its body is room for its children: a press there does not drag it
      dragBy(group, { x: 80, y: 30 })
      expect(selectPins(store(), 'repo', 'code').has('py:pkg:shop')).toBe(false)

      dragBy(within(group).getByText('shop'), { x: 80, y: 30 })
      expect(
        selectPins(store(), 'repo', 'code').get('py:pkg:shop')?.parent,
      ).toBe('dir:src')
    })

    it('never drags a package by its disclosure', async () => {
      await drawnAtFullSize()

      dragBy(disclosure(await shop()), { x: 80, y: 30 })

      expect(selectPins(store(), 'repo', 'code').size).toBe(0)
    })

    it('a click on a node still selects it, though the pointer wanders a little', async () => {
      const onSelect = vi.fn()
      open('dir:src', 'py:pkg:shop')
      renderCodeMap(<CodeMapCanvas {...propsFor({ onSelect })} />)
      await drawnTree()
      const item = await orders()

      wiggle(item, { x: 2, y: 2 })
      fireEvent(item, mouse('click', { x: 2, y: 2 }))

      expect(onSelect).toHaveBeenLastCalledWith('py:mod:shop.orders')
      expect(selectPins(store(), 'repo', 'code').size).toBe(0)
    })

    it('a dragged node has no motion class while it moves', async () => {
      await drawnAtFullSize()
      // a layout of the map on screen moves its nodes in the motion
      fireEvent.click(disclosure(await shop()))
      fireEvent.click(disclosure(await shop()))
      await vi.waitFor(() =>
        expect(screen.getByTestId('rf__node-dir:src')).toHaveClass(
          'transition-transform',
        ),
      )
      const node = screen.getByTestId('rf__node-dir:scripts')

      press(within(node).getByRole('treeitem'), { x: 60, y: 20 })

      expect(node).not.toHaveClass('transition-transform')
      expect(screen.getByTestId('rf__node-dir:src')).toHaveClass(
        'transition-transform',
      )
      release({ x: 60, y: 20 })
    })
  })

  describe('the details slot', () => {
    const overview = () =>
      screen.queryByRole('img', { name: 'Code map overview' })
    const details = (
      <FloatingPanel open onClose={() => {}} aria-labelledby="details-title">
        <h2 id="details-title">Details of a node</h2>
      </FloatingPanel>
    )
    const card = () => screen.getByRole('complementary')

    it('draws what it is given as a panel at the right of the canvas, so reveals keep nodes clear of it', async () => {
      open('dir:src')
      renderCodeMap(<CodeMapCanvas {...propsFor({ details })} />)
      await drawnTree()

      expect(card().closest('.react-flow__panel')).toHaveClass('top', 'right')
    })

    it('comes between the tree and the pill in the tab order', async () => {
      open('dir:src')
      renderCodeMap(
        <CodeMapCanvas
          {...propsFor({
            details: (
              <FloatingPanel
                open
                onClose={() => {}}
                aria-labelledby="details-title"
              >
                <h2 id="details-title">Details of a node</h2>
                <button type="button">In the card</button>
              </FloatingPanel>
            ),
          })}
        />,
      )
      await drawnTree()
      const user = userEvent.setup()

      await user.tab()
      expect(document.activeElement).toHaveAttribute('role', 'treeitem')
      await user.tab()
      expect(screen.getByRole('button', { name: 'In the card' })).toHaveFocus()
      await user.tab()
      expect(
        screen.getByRole('toolbar', { name: 'Canvas controls' }),
      ).toContainElement(document.activeElement as HTMLElement)
    })

    it('hides the minimap while it is open, and brings it back when it closes', async () => {
      open('dir:src')
      const view = renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      await drawnTree()
      expect(overview()).toBeInTheDocument()

      view.rerender(<CodeMapCanvas {...propsFor({ details })} />)
      expect(overview()).toBeNull()

      view.rerender(<CodeMapCanvas {...propsFor()} />)
      expect(overview()).toBeInTheDocument()
    })

    it('keeps the minimap hidden through the header menu’s choice, whether or not the card is open', async () => {
      open('dir:src')
      const view = renderCodeMap(<CodeMapCanvas {...propsFor()} />)
      await drawnTree()
      act(() => useLayoutStore.getState().setMinimapOpen(false))
      expect(overview()).toBeNull()

      view.rerender(<CodeMapCanvas {...propsFor({ details })} />)
      view.rerender(<CodeMapCanvas {...propsFor()} />)
      expect(overview()).toBeNull()
    })

    describe('the view', () => {
      const orders = 'py:mod:shop.orders'
      // The browser project runs in jsdom, which lays nothing out: the pane is 500 x 500 by what
      // React Flow is told, and every panel has no size, so none is in a node's way. A test that
      // needs the card in the way gives it the box it has in a browser (below).
      const CARD_LEFT = 200
      const ROOM = 12 // the margin a node keeps from the card
      const transformOf = (container: HTMLElement) => viewportOf(container)

      /** Where a node's right edge is on screen, which only a probe inside React Flow can say. */
      function edgeProbe() {
        const probe = { edge: () => Number.NaN }
        function Edge() {
          const store = useStoreApi()
          probe.edge = () => {
            const { nodeLookup, transform } = store.getState()
            const node = nodeLookup.get(orders)
            const x = node?.internals.positionAbsolute.x ?? Number.NaN
            return (
              (x + (node?.measured.width ?? 0)) * transform[2] + transform[0]
            )
          }
          return null
        }
        return { probe, Edge }
      }

      // a canvas drawn, with its first view fitted: a later pan is then the card's or the ask's
      async function drawn(
        initial: Partial<CodeMapCanvasProps>,
        { motion = false, ui }: { motion?: boolean; ui?: ReactElement } = {},
      ) {
        setMediaFeatures({ prefersReducedMotion: !motion })
        open('dir:src', 'py:pkg:shop')
        const view = renderPannable(
          ui ?? <CodeMapCanvas {...propsFor(initial)} />,
        )
        await drawnTree()
        await vi.waitFor(() =>
          expect(
            selectLayout(useCodeMapStore.getState(), 'repo', 'code')?.viewport,
          ).toBeTruthy(),
        )
        return view
      }
      /** Waits until the view has stopped moving: two reads, a poll apart, that agree. */
      async function stopped(container: HTMLElement) {
        let last: string | undefined
        await vi.waitFor(() => {
          const now = transformOf(container)
          const same = now === last
          last = now
          expect(same).toBe(true)
        })
      }

      const measure = Element.prototype.getBoundingClientRect
      let card = new DOMRect(CARD_LEFT, 16, 300, 468)
      beforeEach(() => {
        card = new DOMRect(CARD_LEFT, 16, 300, 468)
        vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(
          function (this: Element) {
            return this.matches('.react-flow__panel') &&
              this.querySelector('aside') !== null
              ? card
              : measure.call(this)
          },
        )
      })
      afterEach(() => {
        vi.restoreAllMocks()
      })

      it('pans to keep a node clear of the card when the selection moves to it', async () => {
        const view = await drawn({ details })
        const before = transformOf(view.container)

        view.rerender(
          <CodeMapCanvas {...propsFor({ details, selected: orders })} />,
        )

        await vi.waitFor(() =>
          expect(transformOf(view.container)).not.toBe(before),
        )
      })

      it('pans when the card opens on a node that is already selected', async () => {
        const view = await drawn({ selected: orders })
        const before = transformOf(view.container)

        view.rerender(
          <CodeMapCanvas {...propsFor({ details, selected: orders })} />,
        )

        await vi.waitFor(() =>
          expect(transformOf(view.container)).not.toBe(before),
        )
      })

      it('centres a node that something outside asks for clear of the card, in one move', async () => {
        const { probe, Edge } = edgeProbe()
        setMediaFeatures({ prefersReducedMotion: true })
        open('dir:src', 'py:pkg:shop')
        renderCodeMap(
          <ReactFlowProvider>
            <CodeMapCanvas {...propsFor({ details })} />
            <Edge />
          </ReactFlowProvider>,
        )
        await drawnTree()
        await vi.waitFor(() =>
          expect(
            selectLayout(useCodeMapStore.getState(), 'repo', 'code')?.viewport,
          ).toBeTruthy(),
        )

        act(() => useCodeMapStore.getState().requestReveal('repo', orders))

        await vi.waitFor(() =>
          expect(useCodeMapStore.getState().reveal).toBeNull(),
        )
        // its right edge is left of the card by the margin, not under it
        await vi.waitFor(() =>
          expect(probe.edge()).toBeLessThanOrEqual(CARD_LEFT - ROOM + 0.5),
        )
      })

      it('keeps the centring when the selection lands in the same task as the ask, with motion on', async () => {
        // a search pick or a link in the card asks for a centre AND changes the selection: the
        // selection's reveal must not cut across the centring by moving from the old view
        const { probe, Edge } = edgeProbe()
        // d3 animates a move by the size of the pane, and jsdom says every box is 0 x 0: give it
        // the 500 x 500 React Flow assumes, so that the move is animated and can be cut across
        vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(
          500,
        )
        vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(
          500,
        )
        // a narrow card at the right: the node, centred, is clear of it
        card = new DOMRect(400, 16, 100, 468)
        const wrap = (props: Partial<CodeMapCanvasProps>) => (
          <>
            <CodeMapCanvas {...propsFor({ details, ...props })} />
            <Edge />
          </>
        )
        const view = await drawn({}, { motion: true, ui: wrap({}) })
        // the node is out at the right, under the card, where it was left
        const [tx = 0, ty = 0, zoom = 1] = viewportNumbers(view.container) ?? []
        await view.pan({ x: tx + 150, y: ty, zoom })
        await stopped(view.container)

        act(() => {
          useCodeMapStore.getState().requestReveal('repo', orders)
          view.rerender(wrap({ selected: orders }))
        })

        await vi.waitFor(() =>
          expect(useCodeMapStore.getState().reveal).toBeNull(),
        )
        // centred: the node's middle is the pane's (250). The view must also stay there: the
        // selection's reveal, were it to cut across, ends it at the card's edge instead
        const centred = () => {
          const [, , z = 1] = viewportNumbers(view.container) ?? []
          expect(probe.edge()).toBeCloseTo(250 + (112 * z) / 2, 0)
        }
        await vi.waitFor(centred)
        await stopped(view.container)
        centred()
      })

      it('does not pan for a selection when no card is open', async () => {
        const view = await drawn({})
        // the node is out of view, so a reveal would pan to it: only the card's guard stops one
        await view.pan({ x: -5000, y: -5000, zoom: 1 })
        const panned = transformOf(view.container)

        view.rerender(<CodeMapCanvas {...propsFor({ selected: orders })} />)
        await screen.findByRole('treeitem', { name: 'orders, module' })

        expect(transformOf(view.container)).toBe(panned)
      })

      it('does not pan again when the map is redrawn behind an open card', async () => {
        const view = await drawn({ details, selected: orders })
        await vi.waitFor(() =>
          expect(useCodeMapStore.getState().reveal).toBeNull(),
        )
        await stopped(view.container)
        // the user moves the map so that the node is under the card: only a pan of the card's own
        // would undo that
        const [tx = 0, ty = 0, zoom = 1] = viewportNumbers(view.container) ?? []
        await view.pan({ x: tx + 120, y: ty, zoom })
        const moved = transformOf(view.container)

        view.rerender(
          <CodeMapCanvas
            {...propsFor({
              details,
              selected: orders,
              input: withExtraModule,
            })}
          />,
        )
        await screen.findByRole('treeitem', { name: 'extra, module' })
        await stopped(view.container)

        expect(transformOf(view.container)).toBe(moved)
      })
    })
  })
})
