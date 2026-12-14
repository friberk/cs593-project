import { useCallback, useEffect, useRef, useState } from 'react'
import { useListRepositories } from '@/shared/api/generated/endpoints/repositories/repositories'
import type { RepositoryOut, RunOut } from '@/shared/api/generated/model'
import { useLiveUpdatesAlertShown } from '@/shared/api/liveUpdatesAlert'
import { useEventStreamStatus } from '@/shared/api/useEventStream'
import { useVisibleStreamStatus } from '@/shared/api/useVisibleStreamStatus'
import { scanErrorWord } from '@/shared/format/version'
import { stepActivity } from './copy'
import { isActive, isActiveStatus } from './runState'

// What the screen-reader user hears about runs, in one visually hidden polite region that the shell
// mounts once. It announces transitions only: a run queued, each step starting, each run finishing,
// an automatic update that failed, and the stream resuming (its stopping is the shell alert's to
// say). A successful automatic update is never announced: the version changes in place, and a user
// who edits files all day would hear it all day. Progress ticks arrive several times a second and
// are not announced at all.

type Seen = { status: RunOut['status']; step: string | undefined }

function runningStep(run: RunOut): string | undefined {
  return run.steps.find((step) => step.status === 'running')?.name
}

function finished(repository: RepositoryOut, run: RunOut): string {
  const { name } = repository
  if (run.status === 'succeeded') {
    // a derive run's news is the models, not the run
    return run.kind === 'derive'
      ? `${name}: models derived`
      : `${name}: ${run.kind} succeeded`
  }
  return `${name}: ${run.kind} ${run.status}`
}

// What changed in a repository's last run since the page last saw it.
function transition(
  repository: RepositoryOut,
  run: RunOut,
  before: Seen | undefined,
): string | undefined {
  if (!isActive(run)) {
    // Finished: news if the page saw it active, or never saw it (it ran between two answers).
    const seenFinished = before !== undefined && !isActiveStatus(before.status)
    return seenFinished ? undefined : finished(repository, run)
  }
  const step = runningStep(run)
  if (before === undefined && run.status === 'queued') {
    return `${repository.name}: ${run.kind} queued`
  }
  if (step !== undefined && step !== before?.step) {
    return `${repository.name}: ${stepActivity(step)}`
  }
  return undefined
}

type Announcement = { id: number; text: string }

// The last few, so two that arrive together are both read.
const KEPT = 5

function useAnnouncements(): Announcement[] {
  const [announcements, setAnnouncements] = useState<Announcement[]>([])
  const next = useRef(0)
  const say = useCallback((texts: string[]) => {
    if (texts.length === 0) return
    setAnnouncements((current) =>
      [
        ...current,
        ...texts.map((text) => ({ id: next.current++, text })),
      ].slice(-KEPT),
    )
  }, [])

  const { data } = useListRepositories()
  const seen = useRef<Map<string, Seen> | null>(null)
  // The observation each repository showed last, by repository: a different one is an update.
  const observed = useRef<Map<string, string | null>>(new Map())
  // The index failure each repository showed last, by attempt: a different one is news.
  const failedIndex = useRef<Map<string, string | null>>(new Map())
  useEffect(() => {
    if (data === undefined) return
    const now = new Map<string, Seen>()
    const texts: string[] = []
    for (const repository of data.data) {
      const run = repository.last_run
      const observation = repository.observation
      // The first answer is what was there when the page loaded: it is not news.
      const loaded = seen.current !== null
      const text =
        run === null || !loaded
          ? undefined
          : transition(repository, run, seen.current?.get(run.id))
      if (run !== null) {
        now.set(run.id, { status: run.status, step: runningStep(run) })
      }
      if (text !== undefined) texts.push(text)

      const known = observed.current.has(repository.id)
      const changed =
        observed.current.get(repository.id) !== (observation?.id ?? null)
      observed.current.set(repository.id, observation?.id ?? null)
      // Only a failed automatic update is news. A run speaks for itself: its own announcement
      // covers the error it leaves on the observation, and it is still going while it is active.
      if (loaded && known && changed && observation?.error) {
        const covered = run !== null && (isActive(run) || text !== undefined)
        if (!covered) {
          texts.push(
            `${repository.name}: update failed, ${scanErrorWord(observation.error.type)}`,
          )
        }
      }
      // An index that failed for the version the repository is on. A ready index is never news: the
      // map updates in place, as an automatic update does.
      const failure = repository.index.last_failure
      const failedNow =
        failure !== null && failure.tree_id === repository.tree?.id
          ? failure.attempt_id
          : null
      const knownIndex = failedIndex.current.has(repository.id)
      const changedIndex = failedIndex.current.get(repository.id) !== failedNow
      failedIndex.current.set(repository.id, failedNow)
      // With no map ever made there is nothing to be left out of date, and the scan whose index it
      // was announces its own failure: a second line would be the same news twice.
      if (
        loaded &&
        knownIndex &&
        changedIndex &&
        failedNow !== null &&
        repository.index.ready !== null
      ) {
        texts.push(`${repository.name}: code map could not be updated`)
      }
    }
    seen.current = now
    say(texts)
  }, [data, say])

  // The shell's alert says that live updates stopped (`Reconnecting…` is a status, `Live updates
  // stopped` an alert), so saying it here too would be heard twice, and "stopped" would be the wrong
  // word for a reconnect. Only the news the alert cannot give is said here: that they are back, and
  // only to a user who was told they were lost: a stream that was open once and then lost, whose
  // alert was drawn (an engine alert hides it, and the first connection of a page load follows a
  // `reconnecting` that was never a loss).
  const stream = useVisibleStreamStatus()
  const opened = useEventStreamStatus() === 'connected'
  const alertShown = useLiveUpdatesAlertShown()
  const everOpened = useRef(false)
  const toldLost = useRef(false)
  useEffect(() => {
    if (opened) everOpened.current = true
  }, [opened])
  useEffect(() => {
    if (alertShown && everOpened.current) toldLost.current = true
  }, [alertShown])
  useEffect(() => {
    if (stream !== 'connected' || !toldLost.current) return
    toldLost.current = false
    say(['Live updates resumed'])
  }, [stream, say])

  return announcements
}

export function RunAnnouncements() {
  const announcements = useAnnouncements()
  return (
    <div
      role="status"
      aria-live="polite"
      aria-relevant="additions text"
      aria-label="Run updates"
      className="sr-only"
    >
      {announcements.map(({ id, text }) => (
        <p key={id}>{text}</p>
      ))}
    </div>
  )
}
