import { useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { create } from 'zustand'
import { applyEvent, refreshRepositoriesAndRuns } from './eventCache'
import { type EventStreamStatus, openEventStream } from './events'

// Whether live updates are arriving is client state, not server state, so it lives here and is
// read by whatever shows it (`useShellAlerts`), not asked of the engine.
interface EventStreamState {
  status: EventStreamStatus
}

// Until the first connection opens, live updates are not arriving.
const initial: EventStreamState = { status: 'reconnecting' }

export const useEventStreamStore = create<EventStreamState>(() => initial)

export function resetEventStreamStatus() {
  useEventStreamStore.setState(initial)
}

/** The stream's status, from anywhere in the app. Read it with this; do not mount the stream. */
export function useEventStreamStatus(): EventStreamStatus {
  return useEventStreamStore((state) => state.status)
}

// How many streams are open. There is meant to be one, in the app shell.
let mounted = 0

/**
 * Opens the engine's event stream for as long as the caller is mounted, folds its events into the
 * query cache, and publishes its status. Mount it once, in the app shell (a second mount logs an
 * error); everything else reads `useEventStreamStatus`.
 *
 * Every connection, the first and each reconnect, asks again for the repositories and runs the
 * page holds, on top of the events. The first connection has no `Last-Event-ID`, so the engine
 * sends it live events only. A reconnect asks for what it missed, but the engine cannot always
 * replay it: a `Last-Event-ID` beyond its log (an engine started on another data folder) also
 * gets live events only. So nothing cached can be trusted to be current until it is asked again.
 */
export function useEventStream(): EventStreamStatus {
  const queryClient = useQueryClient()

  useEffect(() => {
    mounted += 1
    if (mounted > 1) {
      console.error(
        'useEventStream is mounted more than once: mount it once, in the app shell, and read the status with useEventStreamStatus',
      )
    }
    const abort = new AbortController()
    void openEventStream({
      signal: abort.signal,
      onEvent: (event) => {
        // A payload the cache cannot take is a bug to report. Left to throw it would end the
        // connection, and the stream would retry it as a network failure.
        try {
          applyEvent(queryClient, event)
        } catch (error) {
          console.error(
            `Could not fold event ${event.id} into the cache`,
            error,
          )
        }
      },
      onStatus: (status) => {
        useEventStreamStore.setState({ status })
        if (status === 'connected') refreshRepositoriesAndRuns(queryClient)
      },
    })
    return () => {
      mounted -= 1
      abort.abort()
      resetEventStreamStatus()
    }
  }, [queryClient])

  return useEventStreamStatus()
}
