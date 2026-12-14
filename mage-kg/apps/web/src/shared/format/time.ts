const clock = new Intl.DateTimeFormat(undefined, {
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hourCycle: 'h23',
})

const dated = new Intl.DateTimeFormat('en-US', {
  month: 'short',
  day: 'numeric',
})

function sameDay(a: Date, b: Date): boolean {
  return (
    a.getFullYear() === b.getFullYear() &&
    a.getMonth() === b.getMonth() &&
    a.getDate() === b.getDate()
  )
}

/**
 * When something was indexed, as the code map writes it: `14:02:11` on the same local day, else
 * `Oct 30, 14:02:11`. A time is not code: the caller sets it in Geist with tabular figures.
 */
export function formatIndexedAt(iso: string, now: Date = new Date()): string {
  const when = new Date(iso)
  const time = clock.format(when)
  return sameDay(when, now) ? time : `${dated.format(when)}, ${time}`
}

const MINUTE = 60_000
const HOUR = 60 * MINUTE
const DAY = 24 * HOUR

function counted(n: number, unit: string): string {
  return `${n} ${unit}${n === 1 ? '' : 's'}`
}

/**
 * How long ago something was, as a phrase to put before `ago`: `moments`, `3 minutes`, `1 hour`,
 * `10 days`. Rounded down, and never a time in the future (a clock a little behind the engine's is
 * `moments`, not an error). A time is not code: the caller sets it in Geist.
 */
export function formatAgo(iso: string, now: Date = new Date()): string {
  const elapsed = now.getTime() - new Date(iso).getTime()
  if (elapsed < MINUTE) return 'moments'
  if (elapsed < HOUR) return counted(Math.floor(elapsed / MINUTE), 'minute')
  if (elapsed < DAY) return counted(Math.floor(elapsed / HOUR), 'hour')
  return counted(Math.floor(elapsed / DAY), 'day')
}
