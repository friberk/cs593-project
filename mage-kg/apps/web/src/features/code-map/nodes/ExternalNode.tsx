import type { NodeProps } from '@xyflow/react'
import type { CodeMapFlowNode } from '../codeMapFlow'
import { NodeFrame } from './NodeFrame'
import { DIMMED } from './surfaces'

/** The standard library or a third-party package: filled and unstroked, where our own code is
 * outlined. It shows who imports it, not what it holds. */
export function ExternalNode({ data, selected }: NodeProps<CodeMapFlowNode>) {
  return (
    <NodeFrame
      data={data}
      selected={selected}
      surface={
        data.dimmed
          ? DIMMED.external
          : 'border-transparent bg-graph-external hover:bg-graph-external-hover'
      }
    />
  )
}
