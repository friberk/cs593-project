import { cn } from 'cn'
import {
  CircleAlertIcon,
  CircleSlashIcon,
  ClockIcon,
  FolderIcon,
  ZapOffIcon,
} from 'lucide-react'
import { Spinner } from '@/components/ui/spinner'
import type { RepositoryOut } from '@/shared/api/generated/model'
import { describeStatus, type StatusState } from './describeStatus'

// Colour marks what moves or needs attention. Ready is the resting state of most rows, so it stays
// neutral instead of spending the state colour on nothing, and it says no word.
const TONES: Record<StatusState, string> = {
  queued: 'text-muted-foreground',
  scanning: 'text-warning',
  deriving: 'text-warning',
  ready: 'text-sidebar-foreground/70',
  failed: 'text-destructive',
  cancelled: 'text-muted-foreground',
  interrupted: 'text-warning',
  none: 'text-muted-foreground',
}

/**
 * The glyph of a status. Decorative: a status that has a word (every one but ready, which says
 * nothing) has it written beside the glyph (in the row's accessible name and its tooltip), so colour
 * and shape never carry the meaning alone.
 */
export function StatusGlyph({
  state,
  toned = true,
  className,
}: {
  state: StatusState
  /** False inherits the text colour, for a surface the tones were not measured on. */
  toned?: boolean
  className?: string
}) {
  const classes = cn('size-4 shrink-0', toned && TONES[state], className)
  switch (state) {
    case 'queued':
      return <ClockIcon aria-hidden="true" className={classes} />
    case 'scanning':
    case 'deriving':
      // The spinner announces itself as a live region; a list of them would be a list of
      // announcements, so the row's own name carries the state instead.
      return (
        <Spinner aria-hidden="true" role="presentation" className={classes} />
      )
    case 'failed':
      return <CircleAlertIcon aria-hidden="true" className={classes} />
    case 'cancelled':
      return <CircleSlashIcon aria-hidden="true" className={classes} />
    case 'interrupted':
      return <ZapOffIcon aria-hidden="true" className={classes} />
    case 'ready':
      return <FolderIcon aria-hidden="true" className={classes} />
    case 'none':
      return <FolderIcon aria-hidden="true" className={classes} />
  }
}

/**
 * A repository's status in one line: its glyph and the status line (`Scanning · 412 of 5,310
 * files`). A ready repository has none to say, so it draws nothing.
 */
export function RepositoryStatus({
  repository,
  toned = true,
}: {
  repository: RepositoryOut
  toned?: boolean
}) {
  const status = describeStatus(repository)
  if (status.state === 'ready') return null
  return (
    <span className="inline-flex items-center gap-1.5">
      <StatusGlyph state={status.state} toned={toned} />
      <span>{status.detail}</span>
    </span>
  )
}
