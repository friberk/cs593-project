import { render, screen } from '@testing-library/react'
import { ReactFlowProvider } from '@xyflow/react'
import { act } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { useLayoutStore } from '@/shared/layout/layoutStore'
import { options, srcLayout, visibleNode } from '../projection/fixtures'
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
import type {
  MapNodeKind,
  VisibleGraph,
  VisibleNode,
} from '../projection/types'
import { CanvasActionsContext } from './CanvasActions'
import { NodeLabel } from './NodeLabel'

const graph = project(
  srcLayout,
  options({ expanded: ['dir:src', 'py:pkg:shop'], showTests: true }),
)

function drawn(node: VisibleNode<MapNodeKind>) {
  return render(
    <ReactFlowProvider>
      <CanvasActionsContext value={{ toggle: vi.fn(), takeFocus: vi.fn() }}>
        <NodeLabel node={node} />
      </CanvasActionsContext>
    </ReactFlowProvider>,
  )
}

describe('a node’s label', () => {
  it('holds every mark after the name in one span that never shrinks', () => {
    drawn({
      ...visibleNode(graph, 'py:pkg:shop'),
      inCycle: true,
      roles: ['test'],
      expandable: true,
    })

    const name = screen.getByText('shop')
    const chevron = screen.getByRole('button', { hidden: true })
    const marks = chevron.parentElement as HTMLElement

    // the cycle glyph, the test glyph, the count and the disclosure, together and apart from the name
    expect(marks.tagName).toBe('SPAN')
    expect(marks).toHaveClass('shrink-0', 'gap-1')
    expect(marks).not.toContainElement(name)
    expect(marks.querySelector('[data-count]')).not.toBeNull()
    expect(marks.querySelectorAll('svg')).toHaveLength(3)
    // the name and the marks are the row's own children, side by side
    expect(marks.parentElement).toBe(name.parentElement)
  })

  it('sets the module count in Geist with tabular figures: a count is not code', () => {
    drawn({ ...visibleNode(graph, 'py:pkg:shop'), expandable: true })

    const count = document.querySelector('[data-count]')
    expect(count).not.toBeNull()
    expect(count).toHaveClass('font-sans', 'tabular-nums')
    expect(count).not.toHaveClass('font-mono')
  })

  it('has no span of marks for a node that has none', () => {
    const view = drawn({
      ...visibleNode(graph, 'py:mod:shop.orders'),
      expandable: false,
    })

    const row = view.container.firstElementChild as HTMLElement
    expect(row.querySelectorAll('span.shrink-0.gap-1')).toHaveLength(0)
  })

  describe('of the model’s own nodes', () => {
    const lens = projectStructural(dddCode, dddModel, structuralOptions())
    const flat = projectStructural(flatCode, flatModel, structuralOptions())
    const modelNode = (
      graphOf: VisibleGraph<MapNodeKind>,
      id: string,
    ): VisibleNode<MapNodeKind> => {
      const found = graphOf.nodes.find((each) => each.id === id)
      if (found === undefined) throw new Error(`${id} is not visible`)
      return found
    }

    it('draws a component with its own glyph, its name and the modules it holds', () => {
      const view = drawn(modelNode(lens, componentNodeId('modules.catalog')))

      expect(screen.getByText('catalog')).toHaveClass('text-foreground')
      expect(
        view.container.querySelector('svg.lucide-component'),
      ).not.toBeNull()
      const count = document.querySelector('[data-count]')
      expect(count).toHaveAttribute('data-count', '3')
      expect(count).toHaveClass('font-sans', 'tabular-nums')
    })

    it('counts the one module of a component whose only code is its package file', () => {
      drawn(modelNode(flat, componentNodeId('shop.extras')))

      expect(document.querySelector('[data-count]')).toHaveAttribute(
        'data-count',
        '1',
      )
    })

    it('says Not realized in the code after the name of a component no code realizes, in place of a count', () => {
      drawn(modelNode(flat, componentNodeId('legacy')))

      const words = screen.getByText('Not realized in the code')
      expect(words).toHaveClass('text-muted-foreground', 'shrink-0')
      expect(screen.getByText('legacy')).toHaveClass('text-foreground')
      expect(document.querySelector('[data-count]')).toBeNull()
    })

    it('draws Not in the model with its own glyph and the modules it holds', () => {
      const view = drawn(modelNode(flat, UNMAPPED_NODE_ID))

      expect(screen.getByText('Not in the model')).toBeInTheDocument()
      expect(
        view.container.querySelector('svg.lucide-circle-dashed'),
      ).not.toBeNull()
      expect(document.querySelector('[data-count]')).toHaveAttribute(
        'data-count',
        '6',
      )
    })

    it('has no disclosure: an outline is always open', () => {
      drawn(modelNode(lens, componentNodeId('modules.catalog')))

      expect(screen.queryByRole('button', { hidden: true })).toBeNull()
    })
  })

  describe('the disclosure', () => {
    const open = () => {
      drawn({ ...visibleNode(graph, 'py:pkg:shop'), expandable: true })
      return screen.getByRole('button', { hidden: true })
    }

    it('starts no pan and no drag while the pointer is Select: a press on it is its own', () => {
      expect(open()).toHaveClass('nopan', 'nodrag')
    })

    it('lets a drag that starts on it pan while the pointer is Pan, and still drags no node', () => {
      useLayoutStore.setState({ canvasMode: 'pan' })

      const chevron = open()

      expect(chevron).not.toHaveClass('nopan')
      expect(chevron).toHaveClass('nodrag')
    })

    it('takes its pan back when Select is chosen again', () => {
      useLayoutStore.setState({ canvasMode: 'pan' })
      const chevron = open()

      act(() => useLayoutStore.getState().setCanvasMode('select'))

      expect(chevron).toHaveClass('nopan')
    })
  })
})
