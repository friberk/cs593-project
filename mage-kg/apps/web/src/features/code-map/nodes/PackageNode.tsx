import type { NodeProps } from '@xyflow/react'
import type { CodeMapFlowNode } from '../codeMapFlow'
import { NodeFrame } from './NodeFrame'
import { DIMMED } from './surfaces'

/** A package that is closed (an open one is a group). */
export function PackageNode({ data, selected }: NodeProps<CodeMapFlowNode>) {
  return (
    <NodeFrame
      data={data}
      selected={selected}
      surface={data.dimmed ? DIMMED.node : undefined}
    />
  )
}
