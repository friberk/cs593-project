import type { CodeMapData } from '@/features/code-map/useCodeMap'
import { useGetCodeNode } from '@/shared/api/generated/endpoints/trees/trees'
import { retryUnlessAnswered } from '@/shared/api/retry'

/**
 * The selected node's record from the engine, for the card's head and its body to read: they call
 * this with the same arguments, so they share one request. A tree's nodes are immutable.
 */
export function useNodeDetails(map: CodeMapData, selected: string) {
  const query = useGetCodeNode(
    map.treeId,
    { id: selected },
    {
      query: {
        staleTime: Number.POSITIVE_INFINITY,
        retry: retryUnlessAnswered,
      },
    },
  )
  return { query }
}
