import { useMemo } from 'react'
import {
  getGetModelQueryKey,
  useGetModel,
} from '@/shared/api/generated/endpoints/models/models'
import type { ModelOut } from '@/shared/api/generated/model/modelOut'
import { retryUnlessAnswered } from '@/shared/api/retry'

/** A repository's structural model as the map shows it: none (`null`) while it loads, when the
 * repository has not been derived (the engine answers 204) and while no map is on screen. */
export type ModelState = { model: ModelOut | null; isLoading: boolean }

/**
 * The repository's structural model against the tree the map shows (`GET /model?tree=`): its
 * components say which code each is, as of that tree, so the model is asked for the shown tree and
 * asked again when that changes (the previous tree's model stays until it arrives). A tree never changes, so the answer is kept for good
 * (`staleTime: Infinity`); only a derive publishing a revision does, and `repository.model_changed`
 * invalidates this repository's models (`eventCache.ts`). With no tree there is nothing to ask for.
 */
export function useModel(
  repositoryId: string,
  treeId: string | null,
): ModelState {
  const query = useGetModel(
    repositoryId,
    { tree: treeId ?? '' },
    {
      query: {
        enabled: treeId !== null,
        staleTime: Number.POSITIVE_INFINITY,
        // the map keeps the model it had while the next tree's arrives, as it keeps its own map;
        // another repository's model is never carried over
        placeholderData: (previous, previousQuery) =>
          previousQuery?.queryKey[0] === getGetModelQueryKey(repositoryId)[0]
            ? previous
            : undefined,
        retry: retryUnlessAnswered,
      },
    },
  )
  const answer = query.data
  const answered = answer?.status === 200 ? answer.data : null
  // the placeholder is the previous tree's answer: it is not the shown tree's model, so it is
  // stale, whatever it said of itself
  const model = useMemo(() => {
    // with no map shown the query is off, yet it still serves the placeholder: that is no model
    if (answered === null || treeId === null) return null
    return answered.shown_tree_id === treeId
      ? answered
      : { ...answered, stale: true }
  }, [answered, treeId])
  return {
    model,
    isLoading: treeId !== null && query.isPending,
  }
}
