import {
  BoxesIcon,
  CheckIcon,
  CircleAlertIcon,
  CircleDashedIcon,
  CircleSlashIcon,
  MinusIcon,
  ZapOffIcon,
} from 'lucide-react'
import type { ReactNode } from 'react'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyTitle,
} from '@/components/ui/empty'
import { Skeleton } from '@/components/ui/skeleton'
import { Spinner } from '@/components/ui/spinner'
import { runErrorDetail, stepLabel } from '@/features/runs/copy'
import { useListRuns } from '@/shared/api/generated/endpoints/runs/runs'
import type { DeriveRunOut } from '@/shared/api/generated/model/deriveRunOut'
import type { ModelOut } from '@/shared/api/generated/model/modelOut'
import type { RunOut } from '@/shared/api/generated/model/runOut'
import type { RunStepOut } from '@/shared/api/generated/model/runStepOut'
import { formatIndexedAt } from '@/shared/format/time'
import { PANE_EMPTY_CLASS } from '@/shared/layout/paneEmpty'
import type { HeadTitle } from './NodeHead'
import { Section } from './Section'

/** What the engine records of a run that is not under way, as the card says it. */
const RUN_WORDS: Record<RunOut['status'], string> = {
  queued: 'Queued',
  running: 'Running',
  succeeded: 'Succeeded',
  failed: 'Failed',
  cancelled: 'Cancelled',
  interrupted: 'Interrupted',
}

const STEP_WORDS: Record<RunStepOut['status'], string> = {
  pending: 'Waiting',
  running: 'Running',
  succeeded: 'Done',
  failed: 'Failed',
  cancelled: 'Cancelled',
  interrupted: 'Interrupted',
  skipped: 'Skipped',
}

const OUTCOME_WORDS: Record<DeriveRunOut['outcome'], string> = {
  published: 'Published',
  unchanged: 'Unchanged',
}

/** The run `runId` of a repository, from its runs list: the one the event stream keeps patched, so
 * a run under way moves from step to step in the card as it does in the header. `undefined` while
 * the list loads and when the run has left it. */
function useRun(repositoryId: string, runId: string) {
  const query = useListRuns({ repository_id: repositoryId })
  return {
    run: query.data?.data.find((candidate) => candidate.id === runId),
    isLoading: query.isPending,
  }
}

/** A step's glyph. It is decorative: the state is written beside it, so colour and shape never
 * carry the meaning alone. Hue only for state (amber while it runs, red when it failed). */
function StepGlyph({ status }: { status: RunStepOut['status'] }) {
  const quiet = 'size-3.5 shrink-0 text-muted-foreground'
  switch (status) {
    case 'running':
      return (
        <Spinner
          aria-hidden="true"
          role="presentation"
          className="size-3.5 shrink-0 text-warning motion-reduce:animate-none"
        />
      )
    case 'succeeded':
      return <CheckIcon aria-hidden="true" className="size-3.5 shrink-0" />
    case 'failed':
      return (
        <CircleAlertIcon
          aria-hidden="true"
          className="size-3.5 shrink-0 text-destructive"
        />
      )
    case 'cancelled':
      return <CircleSlashIcon aria-hidden="true" className={quiet} />
    case 'interrupted':
      return (
        <ZapOffIcon
          aria-hidden="true"
          className="size-3.5 shrink-0 text-warning"
        />
      )
    case 'skipped':
      return <MinusIcon aria-hidden="true" className={quiet} />
    case 'pending':
      return <CircleDashedIcon aria-hidden="true" className={quiet} />
  }
}

function StepRow({ step, said }: { step: RunStepOut; said: string | null }) {
  const waiting = step.status === 'pending' || step.status === 'skipped'
  // what the run's alert already says is not said again under the step
  const own = step.error === null ? null : runErrorDetail(step.error)
  const detail = own === said ? null : own
  return (
    <li className="flex flex-col gap-0.5 py-0.5">
      <div className="flex items-center gap-2 text-xs">
        <StepGlyph status={step.status} />
        <span className={waiting ? 'text-muted-foreground' : undefined}>
          {stepLabel(step.name)}
        </span>
        <span
          className={
            step.status === 'failed'
              ? 'ml-auto text-destructive'
              : 'ml-auto text-muted-foreground'
          }
        >
          {STEP_WORDS[step.status]}
        </span>
      </div>
      {detail === null ? null : (
        <p className="pl-5.5 text-xs text-destructive wrap-anywhere">
          {detail}
        </p>
      )}
    </li>
  )
}

function Steps({ run }: { run: RunOut }) {
  const said = failureOf(run)
  return (
    <Section label="Steps" count={run.steps.length}>
      <ol aria-label="Steps" className="flex flex-col">
        {run.steps.map((step) => (
          <StepRow key={step.name} step={step} said={said} />
        ))}
      </ol>
    </Section>
  )
}

/** One term and its value, in the card's two-column list. Every value is a word or a count, so it is
 * Geist with tabular figures: the list shows no id. */
function Row({ term, children }: { term: string; children: ReactNode }) {
  return (
    <>
      <dt className="text-muted-foreground">{term}</dt>
      <dd className="tabular-nums">{children}</dd>
    </>
  )
}

/** The kinds of model a derive run makes, as the card names them; a kind it has no word for is
 * shown by its own word, capitalised. */
const MODEL_WORDS: Record<string, string> = { structure: 'Structure' }
const modelWord = (concern: string) =>
  MODEL_WORDS[concern] ?? concern.charAt(0).toUpperCase() + concern.slice(1)

/** What the derive run recorded (`DeriveRunOut`), in the product's words: whether the code it read is
 * the code the map shows, what it derived, with which rules and checker, and that no AI took part.
 * Whether it is the shown tree's is the model's `stale`: the card says `This version` or
 * `A previous version`. */
function RunRecord({
  record,
  run,
  stale,
}: {
  record: DeriveRunOut
  run?: RunOut
  stale: boolean
}) {
  return (
    <Section label="Record">
      <dl className="grid grid-cols-[auto_1fr] items-baseline gap-x-3 gap-y-1 text-xs">
        <Row term="Version">
          {stale ? 'A previous version' : 'This version'}
        </Row>
        <Row term="Model">{modelWord(record.concern)}</Row>
        <Row term="Depth">
          {record.level} {record.level === 1 ? 'level' : 'levels'}
        </Row>
        <Row term="Rules">version {record.ruleset_version}</Row>
        <Row term="Checker">version {record.clerk_version}</Row>
        <Row term="Outcome">{OUTCOME_WORDS[record.outcome]}</Row>
        {run?.finished_at == null ? null : (
          <Row term="Finished">{formatIndexedAt(run.finished_at)}</Row>
        )}
      </dl>
      <p className="pt-1 text-xs text-muted-foreground">
        {record.llm ? 'AI used' : 'No AI used'}
      </p>
    </Section>
  )
}

/** The words of a failed run's error, when it has any to say. */
function failureOf(run: RunOut): string | null {
  if (run.status !== 'failed' || run.error === null) return null
  return runErrorDetail(run.error)
}

function RunError({ run }: { run: RunOut }) {
  const detail = failureOf(run)
  if (detail === null) return null
  return (
    <div className="p-3">
      <Alert variant="destructive">
        <CircleAlertIcon aria-hidden="true" />
        <AlertDescription className="wrap-anywhere">{detail}</AlertDescription>
      </Alert>
    </div>
  )
}

function Loading() {
  return (
    <div aria-busy="true" className="flex flex-col gap-3 p-3">
      <Skeleton className="h-4 w-24" />
      <Skeleton className="h-4 w-full" />
      <Skeleton className="h-4 w-4/5" />
      <Skeleton className="h-4 w-3/5" />
    </div>
  )
}

/**
 * What the head of the card says of a derive run: the glyph, `Derive models` as the container's
 * heading and its state as a badge (red with a glyph when it failed). It names the run before the
 * list has it.
 */
export function RunHead({
  repositoryId,
  runId,
  titleId,
  Title,
}: {
  repositoryId: string
  runId: string
  titleId?: string
  Title: HeadTitle
}) {
  const { run } = useRun(repositoryId, runId)
  return (
    <>
      <BoxesIcon
        aria-hidden="true"
        className="size-4 shrink-0 text-muted-foreground"
      />
      <Title id={titleId} title="Derive models">
        Derive models
      </Title>
      {run === undefined ? null : (
        <Badge variant={run.status === 'failed' ? 'destructive' : 'secondary'}>
          {run.status === 'failed' ? (
            <CircleAlertIcon aria-hidden="true" />
          ) : null}
          {RUN_WORDS[run.status]}
        </Badge>
      )}
    </>
  )
}

export type RunDetailsProps = {
  repositoryId: string
  /** The run the URL's `node` names. */
  runId: string
  /** The model, whose `run` is the record of the run that published its revision. */
  model: ModelOut | null
  onSelect: (id: string | null) => void
}

/**
 * A derive run as a short record in the details card: an error first when it failed, its steps
 * with their states (they move as the run does), then, once it has published, what it recorded and
 * that no AI was used. The record is the model's: only the run that made the revision on screen has
 * one here.
 */
export function RunDetails({
  repositoryId,
  runId,
  model,
  onSelect,
}: RunDetailsProps) {
  const { run, isLoading } = useRun(repositoryId, runId)
  const record = model?.run?.run_id === runId ? model.run : null
  if (run === undefined && record === null) {
    if (isLoading) return <Loading />
    return (
      <Empty className={PANE_EMPTY_CLASS}>
        <EmptyHeader>
          <EmptyTitle>Run not found</EmptyTitle>
          <EmptyDescription>
            This run is no longer in the engine's list.
          </EmptyDescription>
        </EmptyHeader>
        <EmptyContent>
          <Button variant="outline" size="sm" onClick={() => onSelect(null)}>
            Clear selection
          </Button>
        </EmptyContent>
      </Empty>
    )
  }
  return (
    <div>
      {run === undefined ? null : <RunError run={run} />}
      {run === undefined ? null : <Steps run={run} />}
      {record === null || model === null ? null : (
        <RunRecord record={record} run={run} stale={model.stale} />
      )}
    </div>
  )
}
