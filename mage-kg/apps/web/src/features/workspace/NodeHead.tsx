import type { ComponentType, ReactNode } from 'react'
import { Badge } from '@/components/ui/badge'
import type { CodeMapData } from '@/features/code-map/useCodeMap'
import type { ModelOut } from '@/shared/api/generated/model/modelOut'
import { ModelHead } from './ComponentDetails'
import { cardSelectionOf } from './cardSelection'
import { kindOf } from './nodeKind'
import { RunHead } from './RunDetails'
import { useNodeDetails } from './useNodeDetails'

/** The heading that names the container (the card's, the sheet's), given so one head serves both. */
export type HeadTitle = ComponentType<{
  id?: string
  title?: string
  className?: string
  children?: ReactNode
}>

/**
 * What the details container's head says about the selected node: its kind's glyph, its name as
 * the container's heading and its kind as a badge. It says `Details` until the node has loaded
 * (and when it cannot be shown), so the container is always named.
 */
export function NodeHead({
  repositoryId,
  map,
  model,
  selected,
  titleId,
  Title,
}: {
  repositoryId: string
  map: CodeMapData
  /** The structural model, for a selection that is one of its own. */
  model: ModelOut | null
  selected: string
  /** The id the heading carries, for the container to be labelled by it. */
  titleId?: string
  Title: HeadTitle
}) {
  const selection = cardSelectionOf(selected)
  if (selection.kind === 'code') {
    return (
      <CodeHead map={map} selected={selected} titleId={titleId} Title={Title} />
    )
  }
  if (selection.kind === 'run') {
    return (
      <RunHead
        repositoryId={repositoryId}
        runId={selection.runId}
        titleId={titleId}
        Title={Title}
      />
    )
  }
  return (
    <ModelHead
      model={model}
      selection={selection}
      titleId={titleId}
      Title={Title}
    />
  )
}

function CodeHead({
  map,
  selected,
  titleId,
  Title,
}: {
  map: CodeMapData
  selected: string
  titleId?: string
  Title: HeadTitle
}) {
  const details = useNodeDetails(map, selected).query.data?.data
  if (details === undefined) return <Title id={titleId}>Details</Title>
  const { Glyph, word } = kindOf(details)
  return (
    <>
      <Glyph
        aria-hidden="true"
        className="size-4 shrink-0 text-muted-foreground"
      />
      <Title id={titleId} title={details.name}>
        {details.name}
      </Title>
      <Badge variant="secondary">{word}</Badge>
    </>
  )
}
