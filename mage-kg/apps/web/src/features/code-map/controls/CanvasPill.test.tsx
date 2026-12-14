import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { ReactFlow, ReactFlowProvider } from '@xyflow/react'
import { describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/tooltip'
import { useLayoutStore } from '@/shared/layout/layoutStore'
import { setMediaFeatures } from '@/test/matchMedia'
import { CanvasPill, type CanvasPillProps } from './CanvasPill'

function renderPill(props: Partial<CanvasPillProps> = {}) {
  // d3 cannot animate in jsdom (a pane with no size), and the animation is what reduced motion
  // turns off
  setMediaFeatures({ prefersReducedMotion: true })
  const onFit = vi.fn()
  render(
    <TooltipProvider>
      <ReactFlowProvider>
        <ReactFlow nodes={[]} edges={[]}>
          <CanvasPill onFit={onFit} {...props} />
        </ReactFlow>
      </ReactFlowProvider>
    </TooltipProvider>,
  )
  return { onFit, user: userEvent.setup() }
}

describe('the canvas pill', () => {
  it('is the canvas controls: select, pan, zoom out, the zoom, zoom in and the lock', () => {
    renderPill()

    const pill = screen.getByRole('toolbar', { name: 'Canvas controls' })
    expect(
      within(pill)
        .getAllByRole('button')
        .map((button) => button.getAttribute('aria-label')),
    ).toEqual([
      'Select',
      'Pan',
      'Zoom out',
      'Zoom: 100%',
      'Zoom in',
      'Lock node positions',
    ])
  })

  it('offers Select and Pan, Select by default', () => {
    renderPill()

    const modes = screen.getByRole('group', { name: 'Canvas mode' })
    expect(
      within(modes).getByRole('button', { name: 'Select' }),
    ).toHaveAttribute('aria-pressed', 'true')
    expect(within(modes).getByRole('button', { name: 'Pan' })).toHaveAttribute(
      'aria-pressed',
      'false',
    )
  })

  it('switches to Pan and remembers it', async () => {
    const { user } = renderPill()

    await user.click(screen.getByRole('button', { name: 'Pan' }))

    expect(screen.getByRole('button', { name: 'Pan' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    expect(useLayoutStore.getState().canvasMode).toBe('pan')
    expect(
      JSON.parse(localStorage.getItem('mage-layout') ?? 'null').state
        .canvasMode,
    ).toBe('pan')
  })

  it('comes back in the mode it was left in', () => {
    useLayoutStore.setState({ canvasMode: 'pan' })

    renderPill()

    expect(screen.getByRole('button', { name: 'Pan' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
  })

  it('has a lock that keeps its name, says it is pressed, and is remembered', async () => {
    const { user } = renderPill()

    await user.click(
      screen.getByRole('button', { name: 'Lock node positions' }),
    )

    expect(
      screen.getByRole('button', { name: 'Lock node positions' }),
    ).toHaveAttribute('aria-pressed', 'true')
    expect(useLayoutStore.getState().nodesLocked).toBe(true)
    expect(
      JSON.parse(localStorage.getItem('mage-layout') ?? 'null').state
        .nodesLocked,
    ).toBe(true)
  })

  it('has no view menu: the view options are the header’s', () => {
    renderPill()

    expect(
      screen.queryByRole('button', { name: /View options|More/ }),
    ).toBeNull()
  })

  it('shows the zoom as plain digits, not monospace', () => {
    renderPill()

    const zoom = screen.getByRole('button', { name: 'Zoom: 100%' })
    expect(zoom).toHaveTextContent('100%')
    expect(zoom).not.toHaveClass('font-mono')
    expect(zoom).toHaveClass('tabular-nums')
  })

  it('has no Fit button: fitting is the zoom menu’s', () => {
    renderPill()

    expect(screen.queryByRole('button', { name: /fit/i })).toBeNull()
  })

  it('fits the map from the zoom menu: Zoom to fit, then 50, 100 and 200 percent', async () => {
    const { user, onFit } = renderPill()

    await user.click(screen.getByRole('button', { name: 'Zoom: 100%' }))
    const menu = await screen.findByRole('menu')

    expect(
      within(menu)
        .getAllByRole('menuitem')
        .map((item) => item.textContent),
    ).toEqual([
      expect.stringMatching(/^Zoom to fit/),
      'Zoom to 50%',
      expect.stringMatching(/^Zoom to 100%/),
      'Zoom to 200%',
    ])
    // the pill hands the menu the two keys its canvas handles
    expect(
      within(menu).getByRole('menuitem', { name: 'Zoom to 100%' }),
    ).toHaveAttribute('aria-keyshortcuts')
    await user.click(
      within(menu).getByRole('menuitem', { name: 'Zoom to fit' }),
    )
    expect(onFit).toHaveBeenCalledOnce()
  })
})
