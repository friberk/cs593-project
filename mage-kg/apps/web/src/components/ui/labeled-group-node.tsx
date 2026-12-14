import { Panel, type PanelPosition } from '@xyflow/react'
import type { ComponentProps, ReactNode } from 'react'

import { BaseNode } from '@/components/ui/base-node'
import { cn } from '@/lib/utils'

// Vendored from React Flow UI (https://ui.reactflow.dev/labeled-group-node), normalised to the graph
// tokens (DESIGN.md, "Graph vocabulary"):
// - the fill is `bg-graph-group` (the upstream `bg-white bg-opacity-50` is light-only, and
//   `bg-opacity-*` does nothing in Tailwind 4), with a 10px radius and no hover state;
// - the tab sits on `bg-graph-group-label`, and holds whatever the caller draws in it, so it has no
//   padding of its own;
// - it takes `div` props (and merges `className`) instead of `NodeProps`, so React Flow's node
//   props can never reach the DOM: the canvas's `GroupNode` passes the label and nothing else;
// - it takes a `labelClassName`, merged into the tab's classes, so a group whose tab is not on the
//   group label's surface (a component's, Phase 5A) says so without a second tab component;
// - it renders its `children` after the tab (the canvas draws the invisible handles there), and the
//   tab alone takes the pointer: the group's body is not a target, so a click on its empty room
//   pans or deselects (the canvas sets `pointer-events: none` on the group's node).

/* GROUP NODE Label ------------------------------------------------------- */

export type GroupNodeLabelProps = ComponentProps<'div'>

export function GroupNodeLabel({
  children,
  className,
  ...props
}: GroupNodeLabelProps) {
  return (
    <div className="h-full w-full" {...props}>
      <div
        className={cn(
          'w-fit max-w-full bg-graph-group-label text-foreground text-xs',
          className,
        )}
      >
        {children}
      </div>
    </div>
  )
}

export type GroupNodeProps = ComponentProps<'div'> & {
  label?: ReactNode
  position?: PanelPosition
  /** Merged into the tab's classes, for a tab on another surface than the group label's. */
  labelClassName?: string
}

/* GROUP NODE -------------------------------------------------------------- */

export function GroupNode({
  label,
  position,
  labelClassName,
  className,
  children,
  ...props
}: GroupNodeProps) {
  const getLabelClassName = (position?: PanelPosition) => {
    switch (position) {
      case 'top-left':
        return 'rounded-br-sm'
      case 'top-center':
        return 'rounded-b-sm'
      case 'top-right':
        return 'rounded-bl-sm'
      case 'bottom-left':
        return 'rounded-tr-sm'
      case 'bottom-right':
        return 'rounded-tl-sm'
      case 'bottom-center':
        return 'rounded-t-sm'
      default:
        return 'rounded-br-sm'
    }
  }

  return (
    <BaseNode
      className={cn(
        'h-full overflow-hidden rounded-lg border-graph-group-border bg-graph-group hover:bg-graph-group',
        className,
      )}
      {...props}
    >
      <Panel
        className="pointer-events-auto m-0 cursor-pointer p-0"
        position={position}
      >
        {label && (
          <GroupNodeLabel
            className={cn(getLabelClassName(position), labelClassName)}
          >
            {label}
          </GroupNodeLabel>
        )}
      </Panel>
      {children}
    </BaseNode>
  )
}
