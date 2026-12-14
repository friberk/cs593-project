import {
  type QueryClient,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import { useEffect } from 'react'
import { getEngine, subscribeEngine } from './engine'

const ENGINE_KEY = ['engine'] as const

// One shell subscription per query client, however many components use the connection: each
// event would otherwise drop the cache and re-query once per component.
const watchers = new Map<QueryClient, { users: number; stop: () => void }>()

function watchEngine(queryClient: QueryClient): () => void {
  const existing = watchers.get(queryClient)
  if (existing) {
    existing.users += 1
  } else {
    const stop = subscribeEngine(() => {
      // Once the new connection is known, forget what the old engine answered: its data and its
      // errors say nothing about the new one. Active queries then refetch from the new engine.
      void queryClient.invalidateQueries({ queryKey: ENGINE_KEY }).then(() =>
        queryClient.resetQueries({
          predicate: (query) => query.queryKey[0] !== ENGINE_KEY[0],
        }),
      )
    })
    watchers.set(queryClient, { users: 1, stop })
  }
  return () => {
    const watcher = watchers.get(queryClient)
    if (!watcher) return
    watcher.users -= 1
    if (watcher.users === 0) {
      watcher.stop()
      watchers.delete(queryClient)
    }
  }
}

/**
 * Where the engine is, kept current: the shell announces every state change, and each one makes
 * the answer stale.
 */
export function useEngineConnection() {
  const queryClient = useQueryClient()

  useEffect(() => watchEngine(queryClient), [queryClient])

  return useQuery({
    queryKey: ENGINE_KEY,
    queryFn: getEngine,
    // Only the shell's events change the answer; getEngine itself never rejects.
    staleTime: Number.POSITIVE_INFINITY,
  })
}
