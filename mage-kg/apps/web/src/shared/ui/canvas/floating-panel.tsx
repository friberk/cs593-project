// The shape of Bricklane's details aside (github.com/caovc/reui-pro-block, `flow-gantt-flow.tsx`,
// MIT © 2026 caovc): top right, 384 px wide, a 44 px head with title and a close button, one scroll
// body. Measurements only; no code is copied. Rebuilt as a React Flow `Panel` from shadcn parts and
// our tokens. Bricklane's footer (Cancel and Save belong to a form) and its tabs are left out.
import { Panel, type PanelPosition } from '@xyflow/react'
import { cn } from 'cn'
import { XIcon } from 'lucide-react'
import {
  type ComponentProps,
  createContext,
  type KeyboardEvent,
  type ReactNode,
  useContext,
} from 'react'
import { Button } from '@/components/ui/button'
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from '@/components/ui/tooltip'

const CloseContext = createContext<(() => void) | null>(null)

/**
 * A card that floats over the canvas and is closed to get the canvas back. It is a React Flow
 * `Panel`, so the canvas keeps a node out from under it, and it casts the overlay shadow because it
 * floats. Escape pressed inside it closes it; a menu open inside takes the key first (Base UI keeps
 * it from reaching the panel).
 */
export function FloatingPanel({
  open,
  onClose,
  'aria-labelledby': labelledBy,
  position = 'top-right',
  className,
  children,
}: {
  open: boolean
  onClose: () => void
  'aria-labelledby': string
  position?: PanelPosition
  className?: string
  children: ReactNode
}) {
  if (!open) return null

  function closeOnEscape(event: KeyboardEvent) {
    // an input method uses Escape to cancel its composition
    if (event.key === 'Escape' && !event.nativeEvent.isComposing) onClose()
  }

  return (
    <Panel
      position={position}
      // a side card runs the pane's height, so a node is cleared from under it sideways: the canvas
      // reads this (`panelBoxes`), not the panel's size
      data-clears="x"
      className={cn(
        'bottom-0 m-4 flex w-96 max-w-[calc(100%-2rem)]',
        className,
      )}
    >
      <CloseContext.Provider value={onClose}>
        <aside
          aria-labelledby={labelledBy}
          onKeyDown={closeOnEscape}
          className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-xl bg-popover text-popover-foreground shadow-md ring-1 ring-foreground/10"
        >
          {children}
        </aside>
      </CloseContext.Provider>
    </Panel>
  )
}

export function FloatingPanelHeader({
  className,
  ...props
}: ComponentProps<'div'>) {
  return (
    <div
      data-slot="floating-panel-header"
      className={cn(
        'flex h-11 shrink-0 items-center gap-2 border-b pr-2 pl-3',
        className,
      )}
      {...props}
    />
  )
}

/** The panel's name: the heading it is labelled by. Focusable, for code to move focus to. */
export function FloatingPanelTitle({
  className,
  ...props
}: ComponentProps<'h2'>) {
  return (
    <h2
      data-slot="floating-panel-title"
      tabIndex={-1}
      className={cn(
        'min-w-0 truncate text-sm font-medium outline-none',
        className,
      )}
      {...props}
    />
  )
}

/** The close button, at the head's end. It closes the panel it is in. */
export function FloatingPanelClose() {
  const onClose = useContext(CloseContext)
  if (onClose === null) {
    throw new Error('FloatingPanelClose must be used inside a FloatingPanel')
  }
  return (
    <Tooltip>
      <TooltipTrigger
        render={
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label="Close details"
            onClick={onClose}
            // The button's tooltip opens when the keyboard reaches it and takes Escape for itself
            // (Base UI stops the key), so the panel would never hear it: this button closes the
            // panel on Escape itself, and the key goes no further.
            onKeyDown={(event) => {
              if (event.key !== 'Escape' || event.nativeEvent.isComposing)
                return
              event.stopPropagation()
              onClose()
            }}
            className="ml-auto text-muted-foreground"
          />
        }
      >
        <XIcon className="size-3.5" />
      </TooltipTrigger>
      <TooltipContent>Close details</TooltipContent>
    </Tooltip>
  )
}

/** The one scroll container: the head stays put while this scrolls. */
export function FloatingPanelBody({
  className,
  ...props
}: ComponentProps<'div'>) {
  return (
    <div
      data-slot="floating-panel-body"
      className={cn('min-h-0 flex-1 overflow-y-auto', className)}
      {...props}
    />
  )
}
