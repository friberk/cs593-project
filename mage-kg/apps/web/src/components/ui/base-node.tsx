import type { ComponentProps } from 'react'

import { cn } from '@/lib/utils'

// Vendored from React Flow UI (https://ui.reactflow.dev/base-node), normalised to the graph tokens
// (DESIGN.md, "Graph vocabulary"): its own `tabIndex={0}` is gone (the canvas sets a roving tab
// index), hover is one surface step instead of a ring, and selection is a 2px ring with no shadow.
export function BaseNode({ className, ...props }: ComponentProps<'div'>) {
  return (
    <div
      className={cn(
        'relative rounded-md border border-graph-node-border bg-graph-node text-foreground',
        'hover:bg-graph-node-hover',
        // React Flow displays node elements inside of a `NodeWrapper`
        // component, which compiles down to a div with the class
        // `react-flow__node`. When a node is selected, the class `selected` is
        // added to the `react-flow__node` element. This allows us to style the
        // node when it is selected.
        'in-[.selected]:ring-2 in-[.selected]:ring-graph-selected',
        className,
      )}
      {...props}
    />
  )
}

/**
 * A container for a consistent header layout intended to be used inside the
 * `<BaseNode />` component.
 */
export function BaseNodeHeader({
  className,
  ...props
}: ComponentProps<'header'>) {
  return (
    <header
      {...props}
      className={cn(
        'mx-0 my-0 -mb-1 flex flex-row items-center justify-between gap-2 px-3 py-2',
        // Remove or modify these classes if you modify the padding in the
        // `<BaseNode />` component.
        className,
      )}
    />
  )
}

/**
 * The title text for the node. To maintain a native application feel, the title
 * text is not selectable.
 */
export function BaseNodeHeaderTitle({
  className,
  ...props
}: ComponentProps<'h3'>) {
  return (
    <h3
      data-slot="base-node-title"
      className={cn('flex-1 select-none font-semibold', className)}
      {...props}
    />
  )
}

export function BaseNodeContent({
  className,
  ...props
}: ComponentProps<'div'>) {
  return (
    <div
      data-slot="base-node-content"
      className={cn('flex flex-col gap-y-2 p-3', className)}
      {...props}
    />
  )
}

export function BaseNodeFooter({ className, ...props }: ComponentProps<'div'>) {
  return (
    <div
      data-slot="base-node-footer"
      className={cn(
        'flex flex-col items-center gap-y-2 border-t px-3 pb-3 pt-2',
        className,
      )}
      {...props}
    />
  )
}
