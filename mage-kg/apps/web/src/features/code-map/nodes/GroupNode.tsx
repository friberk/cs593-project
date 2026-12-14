import type { NodeProps } from '@xyflow/react'
import { GroupNode as LabeledGroupNode } from '@/components/ui/labeled-group-node'
import { TooltipTrigger } from '@/components/ui/tooltip'
import { cn } from '@/lib/utils'
import { type CodeMapFlowNode, GROUP_TAB } from '../codeMapFlow'
import { ImportHandles } from './NodeFrame'
import { NodeLabel } from './NodeLabel'
import { NODE_TOOLTIP_DELAY, nodeTooltip } from './NodeTooltip'
import { treeItemProps } from './treeItemProps'
import { useTakeFocus } from './useTakeFocus'

/**
 * An open package or folder: a hairline group holding its children, with its name on a tab at the
 * top left. The tab is what drags the group (`GROUP_TAB`, the node's drag handle); its body is room
 * for its children. React Flow's node props are read here and never passed on, so none reaches the
 * DOM; an open folder has no fill, only its stroke, like its closed node.
 */
export function GroupNode({ data, selected }: NodeProps<CodeMapFlowNode>) {
  const { node } = data
  const takeFocus = useTakeFocus(data.takeFocus)
  return (
    <TooltipTrigger
      ref={takeFocus}
      handle={nodeTooltip}
      payload={node}
      delay={NODE_TOOLTIP_DELAY}
      render={
        <LabeledGroupNode
          {...treeItemProps(data, selected)}
          className={cn(
            'group/node focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-graph-focus',
            node.kind === 'directory' &&
              'bg-graph-folder hover:bg-graph-folder',
            node.inCycle && 'border-graph-cycle',
          )}
          position="top-left"
          label={
            <NodeLabel
              node={node}
              open
              className={cn(GROUP_TAB, 'cursor-grab active:cursor-grabbing')}
            />
          }
        />
      }
    >
      <ImportHandles met={data.met} />
    </TooltipTrigger>
  )
}
