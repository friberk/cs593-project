import { useEffect, useState } from 'react'
import type { EventStreamStatus } from '@/shared/api/events'
import { useEventStreamStatus } from '@/shared/api/useEventStream'

/** How long the stream must keep reconnecting before the user is told. */
const RECONNECT_GRACE_MS = 1_000

/**
 * What the user is told about the event stream. `offline` and `connected` show at once. The store
 * starts as `reconnecting` (live updates are not arriving before the first connection either), and
 * a dropped connection often comes back within moments, so `reconnecting` is only reported once it
 * has lasted a second. Until then the user keeps what they were last told: nothing, or `offline`.
 */
export function useVisibleStreamStatus(): EventStreamStatus {
  const status = useEventStreamStatus()
  const [told, setTold] = useState<EventStreamStatus>('connected')

  useEffect(() => {
    if (status !== 'reconnecting') {
      setTold(status)
      return
    }
    const timer = setTimeout(() => setTold('reconnecting'), RECONNECT_GRACE_MS)
    return () => clearTimeout(timer)
  }, [status])

  return status === 'reconnecting' ? told : status
}
