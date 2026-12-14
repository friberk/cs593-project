import { CircleAlertIcon, HistoryIcon } from 'lucide-react'
import { Fragment, type ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import { Separator } from '@/components/ui/separator'
import { Spinner } from '@/components/ui/spinner'
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from '@/components/ui/tooltip'
import type { CodeMapData, CodeMapState } from '@/features/code-map/useCodeMap'
import { drawableMap } from '@/features/code-map/useCodeMap'
import { runErrorDetail } from '@/features/runs/copy'
import { isActive } from '@/features/runs/runState'
import type {
  FidelityOut,
  IndexFailureOut,
  RepositoryOut,
} from '@/shared/api/generated/model'
import type { ModelOut } from '@/shared/api/generated/model/modelOut'
import { SkipsBreakdown } from '@/shared/components/SkipsBreakdown'
import { formatCount } from '@/shared/format/count'
import { formatAgo, formatIndexedAt } from '@/shared/format/time'
import { scanErrorShortWord, scanErrorWord } from '@/shared/format/version'
import { useNow } from '@/shared/hooks/useNow'

// Text that opens a tooltip is a button, so the keyboard reaches it.
const TRIGGER =
  'inline-flex items-center gap-1.5 rounded-sm outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring'

const MAX_CONFLICTS = 8

/** The actions of the repository that the line offers beside what it says (`useRepositoryActions`). */
export type MetaActions = {
  rescan: () => void
  pending: boolean
  /** A derive run is under way: a Rescan would only be refused. */
  deriving: boolean
}

/** A word the user can reach with the keyboard, with what it means in a tooltip. */
function Explained({
  label,
  children,
}: {
  label: ReactNode
  children: ReactNode
}) {
  return (
    <Tooltip>
      <TooltipTrigger render={<button type="button" className={TRIGGER} />}>
        {label}
      </TooltipTrigger>
      <TooltipContent side="bottom" className="max-w-xs">
        {children}
      </TooltipContent>
    </Tooltip>
  )
}

/** `3 skipped`: the count in Geist with tabular figures (a number in the chrome is not code), then its noun. */
function Counted({ n, one, other }: { n: number; one: string; other: string }) {
  return (
    <span>
      <span className="font-sans tabular-nums">{formatCount(n)}</span>{' '}
      {n === 1 ? one : other}
    </span>
  )
}

/** `previous version, indexed 14:02:11`, with the tree behind it: what a map that is not the
 * current one says about itself. The content of a tooltip. */
function PreviousVersion({ map }: { map: CodeMapData }) {
  const when = map.indexedAt
  return (
    <>
      <span className="block">
        previous version
        {when === null ? null : (
          <>
            , indexed{' '}
            <span className="font-sans tabular-nums">
              {formatIndexedAt(when)}
            </span>
          </>
        )}
      </span>
      <span className="block font-mono">{map.treeId.slice(0, 12)}</span>
    </>
  )
}

function IndexFailure({
  failure,
  map,
  actions,
}: {
  failure: IndexFailureOut
  map: CodeMapData
  actions: MetaActions
}) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <Tooltip>
        <TooltipTrigger render={<button type="button" className={TRIGGER} />}>
          <CircleAlertIcon
            aria-hidden="true"
            className="size-3.5 shrink-0 text-destructive"
          />
          {/* The sentence gives way to a short word where the strip is narrow, and never gives up
              its place to assistive technology, which hears it either way. */}
          <span className="sr-only text-foreground @2xl/header:not-sr-only">
            The code map could not be updated
          </span>
          <span
            aria-hidden="true"
            className="text-foreground @2xl/header:hidden"
          >
            Update failed
          </span>
        </TooltipTrigger>
        <TooltipContent side="bottom" className="max-w-xs">
          <span className="block wrap-anywhere">{failure.error.detail}</span>
          <PreviousVersion map={map} />
        </TooltipContent>
      </Tooltip>
      <Tooltip>
        <TooltipTrigger
          render={
            <Button
              variant="outline"
              size="xs"
              disabled={actions.pending || actions.deriving}
              focusableWhenDisabled
              onClick={actions.rescan}
            />
          }
        >
          {actions.pending ? 'Starting…' : 'Rescan'}
        </TooltipTrigger>
        <TooltipContent side="bottom">
          Scan the folder again and retry the index
        </TooltipContent>
      </Tooltip>
    </span>
  )
}

/** The scan's error, with the last good version still on screen: the short word never gives way
 * (at phone width it is the only status there), and the full words follow for assistive technology. */
function ScanError({
  type,
  detail,
  lastGood,
}: {
  type: string
  detail: string | null
  lastGood: boolean
}) {
  const line = lastGood
    ? `${scanErrorWord(type)} · showing the last good version`
    : scanErrorWord(type)
  return (
    <Explained
      label={
        <>
          <span
            aria-hidden="true"
            className="inline-flex shrink-0 items-center gap-1 text-destructive"
          >
            <CircleAlertIcon className="size-3.5" />
            {scanErrorShortWord(type)}
          </span>
          <span className="sr-only">
            {`${scanErrorWord(type).toLowerCase()}${lastGood ? ', showing the last good version' : ''}`}
          </span>
        </>
      }
    >
      <span className="block">{line}</span>
      {detail === null ? null : (
        <span className="block wrap-anywhere">{detail}</span>
      )}
    </Explained>
  )
}

function Updating({ map }: { map: CodeMapData }) {
  return (
    <Explained
      label={
        <>
          <span aria-hidden="true" className="inline-flex">
            <Spinner className="size-3.5 text-warning motion-reduce:animate-none" />
          </span>
          Updating…
        </>
      }
    >
      <PreviousVersion map={map} />
    </Explained>
  )
}

/** `Resetting layout…`: the user's own `Reset layout`, under way. Graphite, not amber: the map is
 * not out of date, it is being laid out again. The words are for the eye (the status beside the
 * line says them to assistive technology), so a screen reader does not hear them twice. */
function ResettingLayout() {
  return (
    <span aria-hidden="true" className="inline-flex items-center gap-1.5">
      <Spinner className="size-3.5 motion-reduce:animate-none" />
      Resetting layout…
    </span>
  )
}

/** A word in the line that opens a derive run in the details card: a button, so the keyboard
 * reaches it, with what it opens in a tooltip. */
function RunLink({
  label,
  hint,
  onOpen,
  children,
}: {
  label?: string
  hint: string
  onOpen: () => void
  children: ReactNode
}) {
  return (
    <Tooltip>
      <TooltipTrigger
        render={
          <button
            type="button"
            aria-label={label}
            className={TRIGGER}
            onClick={onOpen}
          />
        }
      >
        {children}
      </TooltipTrigger>
      <TooltipContent side="bottom">{hint}</TooltipContent>
    </Tooltip>
  )
}

/** `Deriving…`: a derive run is under way. It opens the run's steps in the card. Amber, as
 * `Updating…` is: in progress. */
function Deriving({ onOpen }: { onOpen: () => void }) {
  return (
    <RunLink hint="Show the steps of this run" onOpen={onOpen}>
      <span aria-hidden="true" className="inline-flex">
        <Spinner className="size-3.5 text-warning motion-reduce:animate-none" />
      </span>
      Deriving…
    </RunLink>
  )
}

/** `Derive failed`: the latest derive run failed, and the model on screen (if any) is older than
 * the failure. The glyph and the words say it together; it opens the run's record, where the engine's
 * own words say why. */
function DeriveFailed({ onOpen }: { onOpen: () => void }) {
  return (
    <RunLink hint="Show why this run failed" onOpen={onOpen}>
      <CircleAlertIcon
        aria-hidden="true"
        className="size-3.5 shrink-0 text-destructive"
      />
      <span className="text-foreground">Derive failed</span>
    </RunLink>
  )
}

/** `derived 3 minutes ago`, and `, on a previous version` when the model was derived from older
 * code than the map shows. It opens the run's record in the card. The time ages with the clock. */
function Derived({
  derivedAt,
  stale,
  onOpen,
}: {
  derivedAt: string
  stale: boolean
  onOpen: () => void
}) {
  const ago = formatAgo(derivedAt, useNow(30_000))
  const tail = stale ? ', on a previous version' : ''
  return (
    <RunLink
      label={`derived ${ago} ago${tail}`}
      hint="Show the record of this run"
      onOpen={onOpen}
    >
      {/* a stale disclosure leads with a muted glyph, as `Derive failed` does, so a strip too
          narrow for its words still keeps the sign (the name says the rest) */}
      {stale ? (
        <HistoryIcon
          aria-hidden="true"
          className="size-3.5 shrink-0 text-muted-foreground"
        />
      ) : null}
      {/* one child, so the trigger's gap does not come between the words */}
      <span>
        derived <span className="font-sans tabular-nums">{ago}</span> ago{tail}
      </span>
    </RunLink>
  )
}

/** What the index missed, summed over the languages it indexed. */
function summarise(fidelity: readonly FidelityOut[]) {
  return {
    partial: fidelity.reduce((sum, entry) => sum + entry.partial_files, 0),
    conflicts: fidelity.flatMap((entry) => entry.conflicts),
  }
}

/** One of the quiet notes after the count: what it says in the line, and in the fold's tooltip. */
type Note = { key: string; node: ReactNode; line: ReactNode }

function notesOf(repository: RepositoryOut, map: CodeMapData | undefined) {
  const notes: Note[] = []
  const { partial, conflicts } = summarise(map?.fidelity ?? [])
  if (partial > 0) {
    const label = (
      <Counted
        n={partial}
        one="file could not be fully parsed"
        other="files could not be fully parsed"
      />
    )
    notes.push({
      key: 'partial',
      line: label,
      node: (
        <Explained label={label}>
          Their classes and functions may be incomplete. The rest of the map is
          unaffected.
        </Explained>
      ),
    })
  }
  if (conflicts.length > 0) {
    const label = (
      <Counted
        n={conflicts.length}
        one="name in several source roots"
        other="names in several source roots"
      />
    )
    notes.push({
      key: 'conflicts',
      line: label,
      node: (
        <Explained label={label}>
          <ul className="flex flex-col gap-0.5">
            {conflicts.slice(0, MAX_CONFLICTS).map((conflict) => (
              <li key={conflict.name} className="font-mono">
                {conflict.name}: {conflict.roots.join(', ')}
              </li>
            ))}
            {conflicts.length > MAX_CONFLICTS ? (
              <li>and {conflicts.length - MAX_CONFLICTS} more</li>
            ) : null}
          </ul>
        </Explained>
      ),
    })
  }
  const skipped = repository.observation?.skipped ?? []
  if (skipped.length > 0) {
    const label = <Counted n={skipped.length} one="skipped" other="skipped" />
    notes.push({
      key: 'skipped',
      line: label,
      node: (
        <Explained label={label}>
          <SkipsBreakdown skipped={skipped} />
        </Explained>
      ),
    })
  }
  if (repository.updates === 'limited') {
    // no tooltip: it would only say the same words again
    notes.push({
      key: 'limited',
      line: 'Live updates limited',
      node: <span>Live updates limited</span>,
    })
  }
  return notes
}

function Dot() {
  return (
    <span aria-hidden="true" className="mx-1.5">
      ·
    </span>
  )
}

/** The notes in a line, with a dot between them (and before the first, after something). */
function NotesInLine({ notes, lead }: { notes: Note[]; lead: boolean }) {
  return notes.map((note, index) => (
    <Fragment key={note.key}>
      {index === 0 && !lead ? null : <Dot />}
      {note.node}
    </Fragment>
  ))
}

/** `3 notes`: the notes folded into one word, each on its own line in its tooltip. */
function FoldedNotes({ notes }: { notes: Note[] }) {
  return (
    <Explained label={`${notes.length} notes`}>
      <ul className="flex flex-col gap-0.5">
        {notes.map((note) => (
          <li key={note.key}>{note.line}</li>
        ))}
      </ul>
    </Explained>
  )
}

/**
 * The imprint of the code map, in the header: one quiet line that changes its words while the map
 * does (the edition line's promise, PRODUCT.md principle 5). In order, each only when it applies:
 * an index that failed (with Rescan), a scan error, `Updating…`, `Resetting layout…`, a derive that
 * failed or a model derived from older code (`derived … ago, on a previous version`), the number of
 * modules, `Components`, `Deriving…`, `derived … ago`, then the notes (what the index could not
 * parse, source-root conflicts, what the scan skipped, limited live updates). The line is no live region: an automatic update is quiet. A
 * `Reset layout` the user asked for is the exception, said once by a visually hidden polite status
 * beside the line.
 *
 * The notes fold into `<n> notes` whenever the failure or the scan error shows, and where the
 * header is under 64rem wide (a container query on the header, `@container/header`), where both
 * forms are in the page and the width draws one of them.
 */
export function MetaLine({
  repository,
  codeMap,
  actions,
  resetting,
  model,
  showsModel,
  onOpenRun,
}: {
  repository: RepositoryOut
  codeMap: CodeMapState
  actions: MetaActions
  /** The canvas is laying the map out again (`Reset layout`). */
  resetting: boolean
  /** The structural model the map is read against, if it has one. */
  model: ModelOut | null
  /** The structural layer is drawn with that model: the line names it (`Components`). */
  showsModel: boolean
  /** Opens a derive run (its steps while it runs, its record after) in the details card. */
  onOpenRun: (runId: string) => void
}) {
  const map = drawableMap(codeMap)
  const failure =
    codeMap.kind === 'failed' && codeMap.map !== null ? codeMap.failure : null
  const error = repository.observation?.error ?? null

  const pieces: { key: string; node: ReactNode }[] = []
  if (failure !== null && map !== undefined) {
    pieces.push({
      key: 'failure',
      node: <IndexFailure failure={failure} map={map} actions={actions} />,
    })
  }
  if (error !== null) {
    pieces.push({
      key: 'error',
      node: (
        <ScanError
          type={error.type}
          detail={runErrorDetail(error)}
          lastGood={repository.tree !== null}
        />
      ),
    })
  }
  if (codeMap.kind === 'updating') {
    pieces.push({ key: 'updating', node: <Updating map={codeMap.map} /> })
  }
  if (resetting) {
    pieces.push({ key: 'resetting', node: <ResettingLayout /> })
  }
  const run = repository.last_run
  // a derive that failed after the model on screen was derived (or with none) is said in place of
  // `derived <time> ago`: the model is no longer the latest word on the repository
  const failed =
    run !== null &&
    run.kind === 'derive' &&
    run.status === 'failed' &&
    (model === null ||
      run.finished_at === null ||
      Date.parse(run.finished_at) > Date.parse(model.derived_at))
  // the record of the run that made the model; none before it lands, and none to speak of while a
  // newer derive's failure is said in its place
  const record = failed ? null : (model?.run ?? null)
  const derived =
    model !== null && record !== null
      ? {
          key: 'derived',
          node: (
            <Derived
              derivedAt={model.derived_at}
              stale={model.stale}
              onOpen={() => onOpenRun(record.run_id)}
            />
          ),
        }
      : null
  // A strip too narrow for the line cuts it from its end, so what must stay leads: a derive that
  // failed, and a model derived from older code than the map shows (the cut takes counts, never
  // currency).
  if (failed) {
    pieces.push({
      key: 'derive-failed',
      node: <DeriveFailed onOpen={() => onOpenRun(run.id)} />,
    })
  }
  if (derived !== null && model?.stale === true) pieces.push(derived)
  if (map !== undefined) {
    pieces.push({
      key: 'modules',
      node: <Counted n={map.counts.modules} one="module" other="modules" />,
    })
  }
  if (showsModel) pieces.push({ key: 'components', node: 'Components' })
  if (run !== null && run.kind === 'derive' && isActive(run)) {
    pieces.push({
      key: 'deriving',
      node: <Deriving onOpen={() => onOpenRun(run.id)} />,
    })
  }
  if (derived !== null && model?.stale !== true) pieces.push(derived)

  const notes = notesOf(repository, map)
  const lead = pieces.length > 0
  const foldAlways = failure !== null || error !== null

  // The status is there before it has anything to say, so assistive technology hears the reset when
  // it begins, once. The line itself is no live region: an automatic update is quiet.
  const status = (
    <span role="status" aria-live="polite" className="sr-only">
      {resetting ? 'Resetting layout…' : ''}
    </span>
  )
  if (pieces.length === 0 && notes.length === 0) return status

  return (
    <>
      {status}
      <Separator
        orientation="vertical"
        className="mx-2 data-vertical:h-4 data-vertical:self-auto"
      />
      {/* One line that gives way from its end, with an ellipsis, so the notes go first and the count
          and the status last. The 2px of padding keep a focus ring from being clipped. */}
      <p className="min-w-0 shrink truncate p-0.5 text-xs text-muted-foreground [&>*]:align-middle">
        {pieces.map((piece, index) => (
          <Fragment key={piece.key}>
            {index === 0 ? null : <Dot />}
            {piece.node}
          </Fragment>
        ))}
        {notes.length === 0 ? null : notes.length === 1 ? (
          <NotesInLine notes={notes} lead={lead} />
        ) : foldAlways ? (
          <>
            {lead ? <Dot /> : null}
            <FoldedNotes notes={notes} />
          </>
        ) : (
          <>
            <span className="hidden items-center @5xl/header:inline-flex">
              <NotesInLine notes={notes} lead={lead} />
            </span>
            <span className="inline-flex items-center @5xl/header:hidden">
              {lead ? <Dot /> : null}
              <FoldedNotes notes={notes} />
            </span>
          </>
        )}
      </p>
    </>
  )
}
