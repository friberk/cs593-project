import type { NodeProps } from '@xyflow/react'
import { GroupNode as LabeledGroupNode } from '@/components/ui/labeled-group-node'
import { TooltipTrigger } from '@/components/ui/tooltip'
import { cn } from '@/lib/utils'
import { type CodeMapFlowNode, GROUP_TAB } from '../codeMapFlow'
import { FOCUS, ImportHandles, NodeFrame } from './NodeFrame'
import { NodeLabel } from './NodeLabel'
import { NODE_TOOLTIP_DELAY, nodeTooltip } from './NodeTooltip'
import { DIMMED } from './surfaces'
import { treeItemProps } from './treeItemProps'
import { useTakeFocus } from './useTakeFocus'

// A component of the structural model, and `Not in the model` beside it (the component lens, ADR
// 0028). One that holds modules is an open outline, always open: the model's border and fill round
// them, and its name on a tab, which is what drags it. One that holds nothing drawn (Code off, or
// no module left by the filters) is a single row, the card in the model's border. What no code
// realizes is drawn dashed: the dash is the border's style, so it is no new colour, and the
// words `Not realized in the code` say it too (`NodeLabel`). `Not in the model` is code, not model:
// it keeps the group's hairline and the package group's fill, so only a component wears the
// model's border.

/** An outline: a group holding the component's parts and its modules. */
function Outline({
  data,
  selected,
}: Pick<NodeProps<CodeMapFlowNode>, 'data' | 'selected'>) {
  const { node, dimmed } = data
  const takeFocus = useTakeFocus(data.takeFocus)
  const model = node.kind === 'component'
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
            FOCUS,
            model &&
              'border-graph-component-border bg-graph-component hover:bg-graph-component',
            model && node.component?.realized === false && 'border-dashed',
            node.inCycle && 'border-graph-cycle',
            // last, so what is faded wins: its fill, its border (over the cycle's ink) and its fill
            // under the pointer (over the full one, which the group's own hover would bring back)
            dimmed && (model ? DIMMED.outline : DIMMED.group),
          )}
          position="top-left"
          labelClassName={cn(
            model && 'bg-graph-component-label',
            dimmed && (model ? DIMMED.outlineTab : DIMMED.groupTab),
          )}
          label={
            <NodeLabel
              node={node}
              open
              dimmed={dimmed}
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

/** A component that holds nothing drawn, or `Not in the model` with its modules folded. */
function Row({
  data,
  selected,
}: Pick<NodeProps<CodeMapFlowNode>, 'data' | 'selected'>) {
  const { node, dimmed } = data
  const model = node.kind === 'component'
  const surface = cn(
    model && 'border-graph-component-border',
    model && node.component?.realized === false && 'border-dashed',
    // the model's border would win over the frame's own cycle ink, so it is said again here
    node.inCycle && 'border-graph-cycle',
    dimmed && (model ? DIMMED.row : DIMMED.node),
  )
  return <NodeFrame data={data} selected={selected} surface={surface} />
}

export function ComponentNode(props: NodeProps<CodeMapFlowNode>) {
  return props.data.node.isGroup ? <Outline {...props} /> : <Row {...props} />
}
