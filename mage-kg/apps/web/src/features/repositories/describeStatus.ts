import { runErrorDetail } from '@/features/runs/copy'
import { isActive } from '@/features/runs/runState'
import type { RepositoryOut, RunOut } from '@/shared/api/generated/model'
import { formatCount } from '@/shared/format/count'
import { scanErrorShortWord, scanErrorWord } from '@/shared/format/version'

export type StatusState =
  | 'queued'
  | 'scanning'
  | 'deriving'
  | 'ready'
  | 'failed'
  | 'cancelled'
  | 'interrupted'
  | 'none'

export interface RepositoryStatusInfo {
  state: StatusState
  /** The status word (Copy constraints): always part of the accessible name. Empty when ready. */
  word: string
  /** The visible trailing text: the state's value (a count) or its word. Empty when ready. */
  value: string
  /** The status line of the tooltip: `Scanning · 412 of 5,310 files`. Empty when ready. */
  detail: string
  /** The status as a screen reader hears it: `Scanning, 412 of 5,310 files`. Empty when ready. */
  phrase: string
  /** Why a scan failed, in the engine's words: what the user can act on. Null when nothing failed
   * or the engine gave nothing beyond the word. */
  reason: string | null
}

const WORDS = {
  queued: 'Queued',
  scanning: 'Scanning',
  deriving: 'Deriving',
  cancelled: 'Cancelled',
  interrupted: 'Interrupted',
  none: 'Not scanned yet',
} as const

const LAST_GOOD = 'showing the last good version'

const COMPACT_ABOVE = 9999

const compact = new Intl.NumberFormat('en-US', { notation: 'compact' })

function progress(run: RunOut) {
  const step = run.steps.find((candidate) => candidate.status === 'running')
  if (!step || step.total === null) return undefined
  return { done: step.done ?? 0, total: step.total }
}

function scanning(run: RunOut): RepositoryStatusInfo {
  const word = WORDS.scanning
  const counts = progress(run)
  if (!counts) {
    return {
      state: 'scanning',
      word,
      value: word,
      detail: word,
      phrase: word,
      reason: null,
    }
  }
  const short = (n: number) =>
    Math.max(counts.done, counts.total) > COMPACT_ABOVE
      ? compact.format(n)
      : formatCount(n)
  const spoken = `${formatCount(counts.done)} of ${formatCount(counts.total)} files`
  return {
    state: 'scanning',
    word,
    value: `${short(counts.done)}/${short(counts.total)}`,
    detail: `${word} · ${spoken}`,
    phrase: `${word}, ${spoken}`,
    reason: null,
  }
}

/**
 * What a repository's row says. A scan speaks while it is active; a derive speaks only while it is
 * active (`Deriving`), and never after it: the row is about the folder and its scans, and a derive
 * that failed or was stopped says nothing about the folder, so only a scan's run counts below. After it, the latest observation
 * speaks first: a folder that could not be read keeps showing the last good map and says so, even
 * over an older cancelled or interrupted run, because it is the latest knowledge of the folder.
 * Then a cancelled or interrupted run speaks, and otherwise the folder is ready, which the watcher
 * keeps current without a run. A ready folder says nothing (its words are empty): the row shows
 * its name only. No state names a branch, a commit or a version.
 */
export function describeStatus(
  repository: Pick<RepositoryOut, 'tree' | 'observation' | 'last_run'>,
): RepositoryStatusInfo {
  const { tree, observation, last_run: latest } = repository

  if (latest?.kind === 'derive' && isActive(latest)) {
    const word = WORDS.deriving
    return {
      state: 'deriving',
      word,
      value: word,
      detail: word,
      phrase: word,
      reason: null,
    }
  }
  const run = latest?.kind === 'scan' ? latest : null

  if (run?.status === 'running') return scanning(run)
  if (run?.status === 'queued') {
    const word = WORDS.queued
    return {
      state: 'queued',
      word,
      value: word,
      detail: word,
      phrase: word,
      reason: null,
    }
  }
  // The observation is the folder as last read; a failed run with none of its own shows its error.
  const error =
    observation === null
      ? run?.status === 'failed'
        ? (run.error ?? { type: 'internal-error', detail: null })
        : null
      : observation.error
  if (error) {
    const word = scanErrorWord(error.type)
    // The row has little room for the visible value; the accessible name and the tooltip carry the
    // full word.
    const value = scanErrorShortWord(error.type)
    return {
      state: 'failed',
      word,
      value,
      detail: tree ? `${word} · ${LAST_GOOD}` : word,
      phrase: tree ? `${word}, ${LAST_GOOD}` : word,
      reason: runErrorDetail(error),
    }
  }

  if (run?.status === 'cancelled' || run?.status === 'interrupted') {
    const state = run.status
    const word = WORDS[state]
    return {
      state,
      word,
      value: word,
      detail: word,
      phrase: word,
      reason: null,
    }
  }

  if (tree) {
    // Ready is the resting state of most rows, and a row says what is not usual: it says nothing.
    return {
      state: 'ready',
      word: '',
      value: '',
      detail: '',
      phrase: '',
      reason: null,
    }
  }
  const word = WORDS.none
  return {
    state: 'none',
    word,
    value: 'Not scanned',
    detail: word,
    phrase: word,
    reason: null,
  }
}
