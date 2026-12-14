import { useEffect, useRef } from 'react'
import { create } from 'zustand'
import {
  type getCodeMapViewResponseSuccess,
  saveCodeMapView,
  useGetCodeMapView,
} from '@/shared/api/generated/endpoints/repositories/repositories'
import { HttpError, ProblemError } from '@/shared/api/mutator'
import { retryUnlessAnswered } from '@/shared/api/retry'
import { useEventStreamStatus } from '@/shared/api/useEventStream'
import type { Grouping } from '../layers'
import {
  selectLayout,
  selectPins,
  selectView,
  useCodeMapStore,
} from '../useCodeMapStore'
import type { SavedGrouping, SavedView } from './types'
import {
  type CodeMapViewV1,
  type Dropped,
  decodeView,
  encodeView,
  fitDocument,
} from './viewDocument'

/** How long after the last change a repository's view is saved. */
export const SAVE_DELAY_MS = 1_000
/** How long after a failed save it is tried again, if no change has sent it first. */
export const RETRY_DELAY_MS = 5_000
/** The most a save may weigh and still be sent as a `keepalive` request, which the browser lets
 * outlive the page. The browsers' budget is 64 KiB for all such requests in flight, headers
 * included, so the body keeps clear of it. */
export const KEEPALIVE_MAX_BYTES = 60 * 1024

/**
 * A repository's saving, for the session (the page's life): it outlives the map that is mounted
 * and unmounted, so a map that comes back neither reads again nor sends a second save while one is
 * in flight.
 */
type Session = {
  /** `reading` until the saved view has been read (an unanswered read keeps it so); `off` for good
   * once saving must stop. */
  saving: 'reading' | 'on' | 'off'
  /** The store has a change this session has not sent yet. */
  dirty: boolean
  /** A save is in flight: the next waits for it. */
  inFlight: boolean
  debounce: ReturnType<typeof setTimeout> | undefined
  retry: ReturnType<typeof setTimeout> | undefined
  /** The console has been told, once, that the saved view is being waited for. */
  warned: boolean
  /** The console has been told, once each, what layout memory a save has left out to fit. */
  memoryWarned: Set<'structural' | 'all'>
  /** The document the engine holds, as JSON: what was read, then each one saved. */
  stored: string | null
}

const sessions = new Map<string, Session>()

/** The answer to a read that found nothing saved, for a query that returned no data at all. */
const NOTHING_SAVED: getCodeMapViewResponseSuccess = {
  data: undefined,
  status: 204,
  headers: new Headers(),
}

/** The repositories whose saved view this session has read (and hydrated, when there was one):
 * what everything that writes a repository's view waits for. */
const useViewReads = create<{ read: Readonly<Record<string, true>> }>()(() => ({
  read: {},
}))

/** Whether a repository's saved view has been read this session. Until it has, nothing may write
 * the repository's view: `hydrate` would then find it in memory, skip the saved view, and the next
 * save would overwrite it. */
export function useCodeMapViewReady(repositoryId: string): boolean {
  return useViewReads((state) => state.read[repositoryId] === true)
}

/** The same, outside React: the last guard of what writes a repository's view (`revealNode`). */
export function isCodeMapViewRead(repositoryId: string): boolean {
  return useViewReads.getState().read[repositoryId] === true
}

function sessionOf(repositoryId: string): Session {
  let session = sessions.get(repositoryId)
  if (session === undefined) {
    session = {
      saving: 'reading',
      dirty: false,
      inFlight: false,
      debounce: undefined,
      retry: undefined,
      warned: false,
      memoryWarned: new Set(),
      stored: null,
    }
    sessions.set(repositoryId, session)
  }
  return session
}

function savedViewOf(repositoryId: string): SavedView {
  const state = useCodeMapStore.getState()
  // every grouping but the code has something to keep once it has a layout or a pin
  const named = new Set([
    ...Object.keys(state.layouts[repositoryId] ?? {}),
    ...Object.keys(state.pins[repositoryId] ?? {}),
  ] as Grouping[])
  named.delete('code')
  const layouts = new Map<Grouping, SavedGrouping>(
    [...named].map((grouping) => [
      grouping,
      {
        layout: selectLayout(state, repositoryId, grouping) ?? null,
        pins: selectPins(state, repositoryId, grouping),
      },
    ]),
  )
  return {
    view: selectView(state, repositoryId),
    layout: selectLayout(state, repositoryId, 'code') ?? null,
    pins: selectPins(state, repositoryId, 'code'),
    ...(layouts.size === 0 ? {} : { layouts }),
  }
}

/** The document to send for a view, its JSON and what was left out of it to fit; `null` when the
 * engine could not take it. */
function documentOf(saved: SavedView): {
  document: CodeMapViewV1
  json: string
  dropped: Dropped
} | null {
  const fitted = fitDocument(encodeView(saved))
  return fitted === null
    ? null
    : {
        document: fitted.document,
        json: JSON.stringify(fitted.document),
        dropped: fitted.dropped,
      }
}

/** Says, once per kind in a session, that a save leaves layout memory out, so nothing degrades
 * silently: the next layout of the map then anchors by positions alone. */
function warnOfDroppedMemory(
  session: Session,
  repositoryId: string,
  dropped: Dropped,
): void {
  if (dropped === 'nothing' || session.memoryWarned.has(dropped)) return
  session.memoryWarned.add(dropped)
  console.warn(
    dropped === 'structural'
      ? `The code map view of repository ${repositoryId} is too large to keep with the layout memory of its components' map. That memory is left out, and the components' map is next laid out from its positions alone.`
      : `The code map view of repository ${repositoryId} is too large to keep with its layout memory. The memory is left out, and the map is next laid out from its positions alone.`,
  )
}

function clearTimers(session: Session): void {
  clearTimeout(session.debounce)
  clearTimeout(session.retry)
  session.debounce = undefined
  session.retry = undefined
}

/** Stops saving the repository for the rest of the session, and says so once in the console. */
function stop(
  session: Session,
  repositoryId: string,
  why: string,
  error?: unknown,
): void {
  clearTimers(session)
  session.saving = 'off'
  session.dirty = false
  console.error(
    `The code map view of repository ${repositoryId} ${why}. It is no longer saved this session.`,
    ...(error === undefined ? [] : [error]),
  )
}

/**
 * The engine has answered the read: on a saved view this client can read, the store is hydrated
 * from it; on nothing saved (204), or a document it cannot read (which the next save overwrites),
 * the map starts as a first visit. A problem answer (`error`) shows the map as a first visit that
 * is never saved over: the engine may hold a view this session has not seen. An engine that did
 * not answer at all is not a settled read: the caller keeps the skeleton and reads again.
 */
function settle(
  repositoryId: string,
  answer: getCodeMapViewResponseSuccess | { error: ProblemError },
): void {
  const session = sessionOf(repositoryId)
  if (session.saving !== 'reading') return
  if ('error' in answer) {
    stop(
      session,
      repositoryId,
      'could not be read: the engine refused the read',
      answer.error,
    )
  } else {
    if (answer.status === 200) {
      const saved = decodeView(answer.data)
      if (saved !== null) {
        useCodeMapStore.getState().hydrate(repositoryId, saved)
        session.stored = documentOf(saved)?.json ?? null
      }
    }
    session.saving = 'on'
  }
  useViewReads.setState((state) => ({
    read: { ...state.read, [repositoryId]: true },
  }))
}

function failed(repositoryId: string, session: Session, error: unknown): void {
  const status =
    error instanceof ProblemError || error instanceof HttpError
      ? error.status
      : null
  // the repository is gone: there is nothing to save it to
  if (status === 404) {
    stop(
      session,
      repositoryId,
      'cannot be saved: the engine no longer has it',
      error,
    )
    return
  }
  if (status === 413 || status === 422) {
    stop(
      session,
      repositoryId,
      status === 413
        ? 'is too large for the engine to keep'
        : 'was refused by the engine',
      error,
    )
    return
  }
  // a network failure or a server error: kept, and sent with the next change or in a while
  session.dirty = true
  session.retry = setTimeout(() => {
    session.retry = undefined
    send(repositoryId)
  }, RETRY_DELAY_MS)
}

/** Sends the repository's view as the store has it now, unless one is in flight: the latest is
 * sent once that one settles. A document the engine already holds is not sent again. */
function send(repositoryId: string): void {
  const session = sessions.get(repositoryId)
  if (session?.saving !== 'on' || session.inFlight) return
  clearTimers(session)
  session.dirty = false
  const next = documentOf(savedViewOf(repositoryId))
  if (next === null) {
    stop(
      session,
      repositoryId,
      'is too large for the engine to keep, even without its layout memory',
    )
    return
  }
  warnOfDroppedMemory(session, repositoryId, next.dropped)
  if (next.json === session.stored) return
  session.inFlight = true
  // a reload or a closed window must not abort the save of what the user just did
  const keepalive =
    new TextEncoder().encode(next.json).length <= KEEPALIVE_MAX_BYTES
  saveCodeMapView(
    repositoryId,
    next.document,
    keepalive ? { keepalive: true } : undefined,
  ).then(
    () => {
      if (sessions.get(repositoryId) !== session) return
      session.inFlight = false
      session.stored = next.json
      if (session.dirty) send(repositoryId)
    },
    (error: unknown) => {
      if (sessions.get(repositoryId) !== session) return
      session.inFlight = false
      failed(repositoryId, session, error)
    },
  )
}

/** The store changed: the view is sent a while after the last change, or at once. */
function changed(repositoryId: string, now: boolean): void {
  const session = sessions.get(repositoryId)
  if (session?.saving !== 'on') return
  session.dirty = true
  if (now) {
    send(repositoryId)
    return
  }
  clearTimeout(session.debounce)
  session.debounce = setTimeout(() => {
    session.debounce = undefined
    send(repositoryId)
  }, SAVE_DELAY_MS)
}

/** Sends what is waiting to be sent, at once. */
function flush(repositoryId: string): void {
  if (sessions.get(repositoryId)?.dirty) send(repositoryId)
}

/**
 * Keeps a repository's code map view in the engine (ADR 0025). Zustand is the working copy and the
 * engine its backing store, so the saved view is read once a session (it is not server state, and
 * TanStack Query keeps no second copy of it) and the store hydrated from it, before `ready`: until
 * then the caller draws no map, so its first layout starts from the saved one.
 *
 * From then on every change to the repository's view, layout, viewport or pins is saved: a second
 * after the last change; at once for a change to the pins (a drop), when the page is hidden and when it is left
 * (`pagehide`); and
 * whatever is left when the map is put away. One save is in flight per repository; a failure is kept
 * and tried again; a repository the engine no longer has, or a view it cannot keep, stops saving for
 * the session.
 */
export function useCodeMapViewPersistence(repositoryId: string): {
  ready: boolean
} {
  const read = useCodeMapViewReady(repositoryId)
  const query = useGetCodeMapView(repositoryId, {
    query: {
      enabled: !read,
      // a problem is the engine's answer; asking again only holds the map back
      retry: retryUnlessAnswered,
      staleTime: Number.POSITIVE_INFINITY,
      gcTime: 0,
      refetchOnWindowFocus: false,
      refetchOnReconnect: false,
    },
  })
  const { isPending, isError, error, data, errorUpdatedAt, refetch } = query
  // An engine that did not answer (down, restarting, unreachable) says nothing about the saved
  // view: the map stays the skeleton and the view is read again, so a later drag is not lost.
  const unanswered = isError && !(error instanceof ProblemError)
  useEffect(() => {
    if (read || isPending) return
    if (!isError) settle(repositoryId, data ?? NOTHING_SAVED)
    else if (error instanceof ProblemError) settle(repositoryId, { error })
  }, [repositoryId, read, isPending, isError, error, data])

  useEffect(() => {
    if (read || !unanswered) return
    const session = sessionOf(repositoryId)
    if (session.warned) return
    session.warned = true
    console.warn(
      `The engine has not answered for the saved code map view of repository ${repositoryId}. The map waits, and the view is read again when the engine is back.`,
    )
  }, [repositoryId, read, unanswered])

  // Read again a while after each failed read, and at once when live updates come back (the engine
  // is reachable again).
  useEffect(() => {
    if (read || !unanswered) return
    const timer = setTimeout(() => void refetch(), RETRY_DELAY_MS)
    return () => clearTimeout(timer)
  }, [read, unanswered, errorUpdatedAt, refetch])
  const streamStatus = useEventStreamStatus()
  const waiting = useRef(false)
  useEffect(() => {
    waiting.current = !read && unanswered
  }, [read, unanswered])
  useEffect(() => {
    if (streamStatus === 'connected' && waiting.current) void refetch()
  }, [streamStatus, refetch])

  // Listening from the mount, not from `ready`: the map's own first changes (the canvas applies the
  // first view in an effect, which runs before this component's) come in the commit that draws it.
  // Until the read has settled, `changed` and `flush` ignore the repository, so hydrating it is not
  // taken for a change.
  useEffect(() => {
    const unsubscribe = useCodeMapStore.subscribe((state, before) => {
      if (state.pins[repositoryId] !== before.pins[repositoryId])
        changed(repositoryId, true)
      else if (
        state.views[repositoryId] !== before.views[repositoryId] ||
        state.layouts[repositoryId] !== before.layouts[repositoryId]
      )
        changed(repositoryId, false)
    })
    const onVisibility = () => {
      if (document.visibilityState === 'hidden') flush(repositoryId)
    }
    const onLeave = () => flush(repositoryId)
    document.addEventListener('visibilitychange', onVisibility)
    // the page is going away (a reload, a closed window): a hidden tab does not always say so first
    window.addEventListener('pagehide', onLeave)
    return () => {
      unsubscribe()
      document.removeEventListener('visibilitychange', onVisibility)
      window.removeEventListener('pagehide', onLeave)
      flush(repositoryId)
    }
  }, [repositoryId])

  return { ready: read }
}

/** Forgets every repository's session, and what it had waiting (test support). */
export function resetCodeMapViewPersistence(): void {
  for (const session of sessions.values()) clearTimers(session)
  sessions.clear()
  useViewReads.setState({ read: {} })
}
