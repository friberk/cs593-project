import type { NodeProps } from '@xyflow/react'
import type { CodeMapFlowNode } from '../codeMapFlow'
import { NodeFrame } from './NodeFrame'
import { DIMMED } from './surfaces'

/** A folder or a source root that is closed: a stroke and no fill, as an open one is. */
export function DirectoryNode({ data, selected }: NodeProps<CodeMapFlowNode>) {
  return (
    <NodeFrame
      data={data}
      selected={selected}
      surface={
        data.dimmed
          ? DIMMED.folder
          : 'bg-graph-folder hover:bg-graph-node-hover'
      }
    />
  )
}
