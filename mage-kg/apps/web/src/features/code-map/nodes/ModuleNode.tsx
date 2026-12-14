import type { NodeProps } from '@xyflow/react'
import type { CodeMapFlowNode } from '../codeMapFlow'
import { NodeFrame } from './NodeFrame'
import { DIMMED } from './surfaces'

/** A module or a loose script. */
export function ModuleNode({ data, selected }: NodeProps<CodeMapFlowNode>) {
  return (
    <NodeFrame
      data={data}
      selected={selected}
      surface={data.dimmed ? DIMMED.node : undefined}
    />
  )
}
