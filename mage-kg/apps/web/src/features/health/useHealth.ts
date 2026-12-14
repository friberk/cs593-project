import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { getGetHealthQueryKey } from '@/shared/api/generated/endpoints/health/health'
import { useEngineConnection } from '@/shared/api/useEngineConnection'
import { useEventStreamStatus } from '@/shared/api/useEventStream'
import { getHealthReport } from './healthReport'

const STEADY_INTERVAL_MS = 10_000
// While live updates are not arriving, the last answer may be stale: look again quickly.
const LOST_INTERVAL_MS = 2_000

/**
 * The engine's health report. It is polled every 10 s while live updates arrive. Once the stream
 * has been connected and then leaves `connected`, the answer on screen can no longer be trusted:
 * the report is asked for again at once, then every 2 s, and a failed request is not retried, so
 * "API unreachable" replaces a stale "operational" within one request. It is asked again when the
 * stream returns. (Before the first connection nothing has been lost, so nothing changes.)
 */
export function useHealth() {
  const { data: engine } = useEngineConnection()
  const queryClient = useQueryClient()
  const connected = useEventStreamStatus() === 'connected'

  const [everConnected, setEverConnected] = useState(connected)
  if (connected && !everConnected) setEverConnected(true)
  const lost = everConnected && !connected

  const query = useQuery({
    queryKey: getGetHealthQueryKey(),
    queryFn: ({ signal }) => getHealthReport(signal),
    refetchInterval: lost ? LOST_INTERVAL_MS : STEADY_INTERVAL_MS,
    // The app retries a failed query; a stale "operational" must not wait for those retries.
    ...(lost ? { retry: false } : {}),
    // The desktop shell may still be starting the engine, or have lost it. A browser page's
    // connection resolves to running at once.
    enabled: engine?.state === 'running',
  })

  // After useQuery, so that its effect has already given the observer the options of this render.
  const wasLost = useRef(false)
  useEffect(() => {
    if (lost === wasLost.current) return
    wasLost.current = lost
    void queryClient.invalidateQueries({ queryKey: getGetHealthQueryKey() })
  }, [lost, queryClient])

  return query
}
