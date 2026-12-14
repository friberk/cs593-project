import { AlertDialog } from '@base-ui/react/alert-dialog'
import { Popover } from '@base-ui/react/popover'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { type ReactNode, useState } from 'react'
import { describe, expect, it } from 'vitest'
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog'
import { Sheet, SheetContent, SheetTitle } from '@/components/ui/sheet'
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from '@/components/ui/tooltip'
import { VISUALLY_HIDDEN } from '@/test/queries'
import { hasOpenModal } from './modals'

// Each popup is rendered with the real component and closed by the user, as the app does it.
function Closable({
  children,
}: {
  children: (props: {
    open: boolean
    onOpenChange: (open: boolean) => void
  }) => ReactNode
}) {
  const [open, setOpen] = useState(true)
  return (
    <>
      <button type="button" onClick={() => setOpen(false)}>
        Close it
      </button>
      {children({ open, onOpenChange: setOpen })}
    </>
  )
}

describe('hasOpenModal', () => {
  it('is false on a page without popups', () => {
    render(<main />)
    expect(hasOpenModal()).toBe(false)
  })

  it('finds an open dialog', async () => {
    render(
      <Closable>
        {(props) => (
          <Dialog {...props}>
            <DialogContent>
              <DialogTitle>Settings</DialogTitle>
            </DialogContent>
          </Dialog>
        )}
      </Closable>,
    )
    await screen.findByRole('dialog', { name: 'Settings' })
    expect(hasOpenModal()).toBe(true)
  })

  it('finds an open sheet', async () => {
    render(
      <Closable>
        {(props) => (
          <Sheet {...props}>
            <SheetContent>
              <SheetTitle>Inspector</SheetTitle>
            </SheetContent>
          </Sheet>
        )}
      </Closable>,
    )
    await screen.findByRole('dialog', { name: 'Inspector' })
    expect(hasOpenModal()).toBe(true)
  })

  it('finds an open alert dialog', async () => {
    render(
      <Closable>
        {(props) => (
          <AlertDialog.Root {...props}>
            <AlertDialog.Portal>
              <AlertDialog.Popup>
                <AlertDialog.Title>Remove repository</AlertDialog.Title>
              </AlertDialog.Popup>
            </AlertDialog.Portal>
          </AlertDialog.Root>
        )}
      </Closable>,
    )
    await screen.findByRole('alertdialog', { name: 'Remove repository' })
    expect(hasOpenModal()).toBe(true)
  })

  it('ignores a dialog that has closed', async () => {
    const user = userEvent.setup()
    render(
      <Closable>
        {(props) => (
          <Dialog {...props}>
            <DialogContent>
              <DialogTitle>Settings</DialogTitle>
            </DialogContent>
          </Dialog>
        )}
      </Closable>,
    )
    await screen.findByRole('dialog', { name: 'Settings' })

    await user.click(
      screen.getByRole('button', { name: 'Close it', hidden: true }),
    )

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(hasOpenModal()).toBe(false)
  })

  it('ignores a modal that is animating out', async () => {
    render(
      <Closable>
        {(props) => (
          <Dialog {...props}>
            <DialogContent>
              <DialogTitle>Settings</DialogTitle>
            </DialogContent>
          </Dialog>
        )}
      </Closable>,
    )
    const dialog = await screen.findByRole('dialog', { name: 'Settings' })
    expect(hasOpenModal()).toBe(true)

    // jsdom runs no transitions, so a popup never lingers after closing. Base UI keeps it mounted
    // with these attributes while its exit animation plays; the page is still inert then.
    dialog.removeAttribute('data-open')
    dialog.setAttribute('data-closed', '')
    dialog.setAttribute('data-ending-style', '')

    expect(hasOpenModal()).toBe(false)
  })

  it('ignores an open tooltip', async () => {
    const user = userEvent.setup()
    render(
      <Tooltip>
        <TooltipTrigger>Hover me</TooltipTrigger>
        <TooltipContent>What it does</TooltipContent>
      </Tooltip>,
    )

    await user.hover(screen.getByRole('button', { name: 'Hover me' }))
    await screen.findByText('What it does', { ignore: VISUALLY_HIDDEN })

    expect(hasOpenModal()).toBe(false)
  })

  it('ignores a non-modal popover', async () => {
    render(
      <Closable>
        {(props) => (
          <Popover.Root {...props}>
            <Popover.Trigger>Filters</Popover.Trigger>
            <Popover.Portal>
              <Popover.Positioner>
                <Popover.Popup>
                  <Popover.Title>Filter by type</Popover.Title>
                </Popover.Popup>
              </Popover.Positioner>
            </Popover.Portal>
          </Popover.Root>
        )}
      </Closable>,
    )
    await screen.findByRole('dialog', { name: 'Filter by type' })
    expect(hasOpenModal()).toBe(false)
  })

  it('looks only inside the root it is given', async () => {
    const { container } = render(<main />)
    render(
      <Closable>
        {(props) => (
          <Dialog {...props}>
            <DialogContent>
              <DialogTitle>Settings</DialogTitle>
            </DialogContent>
          </Dialog>
        )}
      </Closable>,
    )
    await screen.findByRole('dialog', { name: 'Settings' })

    expect(hasOpenModal(document)).toBe(true)
    expect(hasOpenModal(container)).toBe(false)
  })
})
