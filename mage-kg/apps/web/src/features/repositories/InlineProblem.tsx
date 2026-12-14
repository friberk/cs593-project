import { CircleAlertIcon } from 'lucide-react'
import type { ReactNode } from 'react'
import {
  Item,
  ItemActions,
  ItemContent,
  ItemDescription,
  ItemMedia,
  ItemTitle,
} from '@/components/ui/item'
import type { Problem } from '@/shared/api/generated/model'
import { HttpError, ProblemError } from '@/shared/api/mutator'

/** Why a request did not work, in the words the user sees. */
export type Failure =
  | { kind: 'problem'; problem: Problem }
  // The engine answered, but not with a problem document.
  | { kind: 'refused'; status: number }
  // No answer at all: the network failed.
  | { kind: 'unanswered' }

export function failureOf(error: unknown): Failure {
  if (error instanceof ProblemError) {
    return { kind: 'problem', problem: error.problem }
  }
  if (error instanceof HttpError)
    return { kind: 'refused', status: error.status }
  return { kind: 'unanswered' }
}

/** The slug of a problem's `type` (`urn:magetk:problem:<slug>`), or undefined for anything else. */
export function slugOf(failure: Failure | null): string | undefined {
  if (failure?.kind !== 'problem') return undefined
  return failure.problem.type.split(':').at(-1)
}

export function failureText(failure: Failure): {
  title: string
  detail: string
} {
  switch (failure.kind) {
    case 'problem':
      return { title: failure.problem.title, detail: failure.problem.detail }
    case 'refused':
      return {
        title: 'The engine could not do that',
        detail: `It answered with status ${failure.status}. Try again in a moment.`,
      }
    case 'unanswered':
      return {
        title: 'The engine did not answer',
        detail: 'Try again in a moment.',
      }
  }
}

/**
 * The slot an engine problem lands in, inside the dialog that asked: the problem's own title, its
 * detail beneath, and whatever the caller can offer to do about it.
 */
export function InlineProblem({
  failure,
  id,
  actions,
  children,
}: {
  failure: Failure
  /** For `aria-describedby` on whatever the problem explains. */
  id?: string
  actions?: ReactNode
  /** More lines under the detail. */
  children?: ReactNode
}) {
  const { title, detail } = failureText(failure)
  return (
    <Item id={id} variant="outline" size="sm" role="alert">
      <ItemMedia variant="icon">
        <CircleAlertIcon aria-hidden="true" className="text-destructive" />
      </ItemMedia>
      <ItemContent>
        <ItemTitle>{title}</ItemTitle>
        {/* All of it, wrapping anywhere: the detail often is a path, and it is the point. */}
        <ItemDescription className="line-clamp-none wrap-anywhere">
          {detail}
        </ItemDescription>
        {children}
      </ItemContent>
      {actions ? (
        // Below `sm` the actions take their own line under the detail, in its column, so a long
        // path keeps the full width instead of a sliver beside a button.
        <ItemActions className="max-sm:basis-full max-sm:pl-6.5">
          {actions}
        </ItemActions>
      ) : null}
    </Item>
  )
}
