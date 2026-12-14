import { cn } from 'cn'
import {
  type ComponentProps,
  type ReactElement,
  type ReactNode,
  useId,
} from 'react'
import { Button } from '@/components/ui/button'
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from '@/components/ui/tooltip'

type UnavailableActionProps = Omit<
  ComponentProps<typeof Button>,
  'disabled' | 'focusableWhenDisabled' | 'variant'
> & {
  /** Only the variants whose disabled hover surface is handled below. */
  variant?: 'default' | 'secondary' | 'outline' | 'ghost'
  /** Why the action cannot be used yet; shown on hover and keyboard focus. */
  reason: string
  side?: ComponentProps<typeof TooltipContent>['side']
  children: ReactNode
}

// A visible but disabled action that stays focusable, so its reason is reachable by keyboard.
// A disabled primary would be a faded black slab, so it drops to the quiet secondary surface with
// muted text instead of fading; the ghost variant keeps its transparent resting and hover surface,
// and the outline variant its hairline and resting surface.
export function UnavailableAction({
  reason,
  side = 'bottom',
  children,
  className,
  variant,
  ...buttonProps
}: UnavailableActionProps): ReactElement {
  const reasonId = useId()

  return (
    <>
      <Tooltip>
        <TooltipTrigger
          render={
            <Button
              {...buttonProps}
              variant={
                variant === undefined || variant === 'default'
                  ? 'secondary'
                  : variant
              }
              disabled
              focusableWhenDisabled
              aria-describedby={reasonId}
              // Focusable-when-disabled leaves out the native `disabled`, so style the ARIA state.
              className={cn(
                'aria-disabled:cursor-not-allowed aria-disabled:text-muted-foreground',
                variant === 'ghost'
                  ? // The ghost variant's own dark:hover:bg-muted/50 has the same specificity, so the dark
                    // override has to be named explicitly.
                    'aria-disabled:hover:bg-transparent dark:aria-disabled:hover:bg-transparent'
                  : variant === 'outline'
                    ? // The outline variant rests on transparent (dark: input/30) and darkens on hover.
                      'aria-disabled:hover:bg-transparent dark:aria-disabled:hover:bg-input/30'
                    : 'aria-disabled:hover:bg-secondary',
                className,
              )}
            />
          }
        >
          {children}
        </TooltipTrigger>
        <TooltipContent side={side}>{reason}</TooltipContent>
      </Tooltip>
      {/* The tooltip shows the reason on hover and focus; this ties it to the button for
          assistive tech, which does not read tooltips. */}
      <span id={reasonId} className="sr-only">
        {reason}
      </span>
    </>
  )
}
