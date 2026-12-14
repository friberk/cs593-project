import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { ReactFlow, ReactFlowProvider } from '@xyflow/react'
import { useId } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { TooltipProvider } from '@/components/ui/tooltip'
import {
  FloatingPanel,
  FloatingPanelBody,
  FloatingPanelClose,
  FloatingPanelHeader,
  FloatingPanelTitle,
} from './floating-panel'

function Card({
  open = true,
  onClose = vi.fn(),
  children,
}: {
  open?: boolean
  onClose?: () => void
  children?: React.ReactNode
}) {
  const titleId = useId()
  return (
    <FloatingPanel open={open} onClose={onClose} aria-labelledby={titleId}>
      <FloatingPanelHeader>
        <FloatingPanelTitle id={titleId}>modules</FloatingPanelTitle>
        <FloatingPanelClose />
      </FloatingPanelHeader>
      <FloatingPanelBody>
        {children ?? <button type="button">Copy path</button>}
      </FloatingPanelBody>
    </FloatingPanel>
  )
}

function renderCard(props: Parameters<typeof Card>[0] = {}) {
  const onClose = props.onClose ?? vi.fn()
  const view = render(
    <TooltipProvider>
      <ReactFlowProvider>
        <ReactFlow nodes={[]} edges={[]}>
          <Card {...props} onClose={onClose} />
        </ReactFlow>
      </ReactFlowProvider>
    </TooltipProvider>,
  )
  return { ...view, onClose, user: userEvent.setup() }
}

describe('FloatingPanel', () => {
  it('renders nothing while closed', () => {
    renderCard({ open: false })

    expect(screen.queryByRole('complementary')).not.toBeInTheDocument()
    expect(screen.queryByRole('heading')).not.toBeInTheDocument()
  })

  it('is a landmark named by its title', () => {
    renderCard()

    const card = screen.getByRole('complementary', { name: 'modules' })
    expect(within(card).getByRole('heading', { level: 2 })).toHaveTextContent(
      'modules',
    )
  })

  it('is a React Flow panel, so the canvas treats it as an obstacle', () => {
    renderCard()

    expect(
      screen.getByRole('complementary').closest('.react-flow__panel'),
    ).not.toBeNull()
  })

  it('closes from the close button', async () => {
    const { onClose, user } = renderCard()

    await user.click(screen.getByRole('button', { name: 'Close details' }))

    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('names the close button in its tooltip', async () => {
    const { user } = renderCard()

    await user.hover(screen.getByRole('button', { name: 'Close details' }))

    // the button's name is an attribute, so the only text is the tooltip's
    expect(await screen.findByText('Close details')).toBeVisible()
  })

  it('closes on Escape from inside', async () => {
    const { onClose, user } = renderCard()
    screen.getByRole('button', { name: 'Copy path' }).focus()

    await user.keyboard('{Escape}')

    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('says it is cleared sideways, so the canvas moves a node left from under it', () => {
    renderCard()

    // a card runs the pane's height: no move up or down could clear it
    expect(
      screen.getByRole('complementary').closest('.react-flow__panel'),
    ).toHaveAttribute('data-clears', 'x')
  })

  it('closes on Escape from the close button, whose tooltip is open on keyboard focus', async () => {
    const { onClose, user } = renderCard()
    // Tab from outside reaches the close button as the keyboard does, which opens its tooltip
    await user.tab()
    expect(screen.getByRole('button', { name: 'Close details' })).toHaveFocus()
    await screen.findByText('Close details', {
      selector: '[data-slot="tooltip-content"]',
    })

    await user.keyboard('{Escape}')

    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('stays open for other keys', async () => {
    const { onClose, user } = renderCard()
    screen.getByRole('button', { name: 'Copy path' }).focus()

    await user.keyboard('{Enter}a{Tab}')

    expect(onClose).not.toHaveBeenCalled()
  })

  it('ignores Escape while an input method is composing', () => {
    const { onClose } = renderCard()

    // an IME uses Escape to cancel its composition, not to close the card
    fireEvent.keyDown(screen.getByRole('button', { name: 'Copy path' }), {
      key: 'Escape',
      isComposing: true,
    })

    expect(onClose).not.toHaveBeenCalled()
  })

  it('ignores Escape pressed outside it', async () => {
    const { onClose, user } = renderCard()
    document.body.focus()

    await user.keyboard('{Escape}')

    expect(onClose).not.toHaveBeenCalled()
  })

  it('lets Escape close a menu inside it first', async () => {
    const { onClose, user } = renderCard({
      children: (
        <DropdownMenu>
          <DropdownMenuTrigger render={<Button>More</Button>} />
          <DropdownMenuContent>
            <DropdownMenuItem>Copy path</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      ),
    })
    await user.click(screen.getByRole('button', { name: 'More' }))
    await screen.findByRole('menu')

    await user.keyboard('{Escape}')

    expect(screen.queryByRole('menu')).not.toBeInTheDocument()
    expect(onClose).not.toHaveBeenCalled()
  })

  it('scrolls only its body', () => {
    renderCard()
    const card = screen.getByRole('complementary')
    const body = screen.getByRole('button', { name: 'Copy path' })
      .parentElement as HTMLElement

    // jsdom applies no stylesheet, so the contract is the utilities
    expect(body).toHaveClass('overflow-y-auto')
    expect(card).not.toHaveClass('overflow-y-auto')
    expect(card).toHaveClass('overflow-hidden')
    expect(
      within(card).getByRole('heading').closest('[class*="overflow-y-auto"]'),
    ).toBeNull()
  })

  it('refuses a close button outside a panel, saying so', () => {
    // React logs the error it rethrows
    vi.spyOn(console, 'error').mockImplementation(() => {})

    expect(() =>
      render(
        <TooltipProvider>
          <FloatingPanelClose />
        </TooltipProvider>,
      ),
    ).toThrow('FloatingPanelClose must be used inside a FloatingPanel')
  })
})
