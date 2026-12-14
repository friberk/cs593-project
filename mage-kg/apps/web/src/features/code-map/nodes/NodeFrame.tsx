import { Handle, type NodeProps, Position } from '@xyflow/react'
import { BaseNode } from '@/components/ui/base-node'
import { TooltipTrigger } from '@/components/ui/tooltip'
import { cn } from '@/lib/utils'
import {
  type CodeMapFlowNode,
  type HandlesMet,
  UP_IN,
  UP_OUT,
} from '../codeMapFlow'
import { NodeLabel } from './NodeLabel'
import { NODE_TOOLTIP_DELAY, nodeTooltip } from './NodeTooltip'
import { treeItemProps } from './treeItemProps'
import { useTakeFocus } from './useTakeFocus'

// The focus outline is drawn offset, outside the stroke: the ring is the selection's, and a node
// can be both (DESIGN.md, Graph vocabulary).
export const FOCUS =
  'group/node focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-graph-focus'

// React Flow draws an edge between handles. These sit on the middle of the node's top and bottom
// edges, and nothing connects to them: the user never draws an edge. An import that runs down
// leaves the bottom and enters the top; one that runs back up uses the second pair, which is on the
// facing sides (`codeMapFlow` says which). Where an import running down meets the node its handle
// is drawn as a small dot, as in ReUI's flow blocks: `primary` with a 1px `card` ring, which leaves a
// hairline gap where an arrow meets its dot. There is one style, selected or not.
// The second pair is never drawn: an import running back up lies in a lane 6px off the middle, so
// it ends in its arrow alone, and a dot on the middle would not meet it.
const dot = (met: boolean) =>
  cn(
    'pointer-events-none size-1.5 rounded-full border border-card bg-primary',
    !met && 'opacity-0',
  )

export function ImportHandles({ met }: { met: HandlesMet }) {
  return (
    <>
      <Handle
        type="target"
        position={Position.Top}
        isConnectable={false}
        className={dot(met.in)}
        tabIndex={-1}
        aria-hidden
      />
      <Handle
        type="source"
        position={Position.Bottom}
        isConnectable={false}
        className={dot(met.out)}
        tabIndex={-1}
        aria-hidden
      />
      <Handle
        id={UP_OUT}
        type="source"
        position={Position.Top}
        isConnectable={false}
        className={dot(false)}
        tabIndex={-1}
        aria-hidden
      />
      <Handle
        id={UP_IN}
        type="target"
        position={Position.Bottom}
        isConnectable={false}
        className={dot(false)}
        tabIndex={-1}
        aria-hidden
      />
    </>
  )
}

/**
 * One 32px row: what every node but an open group is drawn with. The surface says whose code it is
 * (our own is outlined, an outside package is filled), the stroke turns ink when the node is in an
 * import cycle, and the row is an item of the canvas's tree and the trigger of its tooltip.
 */
export function NodeFrame({
  data,
  selected,
  surface,
}: Pick<NodeProps<CodeMapFlowNode>, 'data' | 'selected'> & {
  surface?: string
}) {
  const takeFocus = useTakeFocus(data.takeFocus)
  return (
    <TooltipTrigger
      ref={takeFocus}
      handle={nodeTooltip}
      payload={data.node}
      delay={NODE_TOOLTIP_DELAY}
      render={
        <BaseNode
          {...treeItemProps(data, selected)}
          className={cn(
            FOCUS,
            'h-full w-full',
            data.node.inCycle && 'border-graph-cycle',
            // last, so what is faded (a `DIMMED` string) wins over the cycle's ink
            surface,
          )}
        />
      }
    >
      <ImportHandles met={data.met} />
      <NodeLabel node={data.node} dimmed={data.dimmed} />
    </TooltipTrigger>
  )
}
