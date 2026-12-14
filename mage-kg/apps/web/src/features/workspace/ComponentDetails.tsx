import {
  ArrowLeftIcon,
  ArrowRightIcon,
  ChevronRightIcon,
  ComponentIcon,
  FlaskConicalIcon,
} from 'lucide-react'
import { useState } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from '@/components/ui/collapsible'
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyTitle,
} from '@/components/ui/empty'
import { glyphOf } from '@/features/code-map/nodes/glyphs'
import {
  kindWord,
  NOT_REALIZED,
} from '@/features/code-map/nodes/nodeVocabulary'
import { compareCodePoints } from '@/features/code-map/projection/project'
import {
  componentNodeId,
  NOT_IN_THE_MODEL,
} from '@/features/code-map/projection/structural'
import type {
  CodeMapInput,
  CodeNodeKind,
  Level,
} from '@/features/code-map/projection/types'
import type { ComponentOut } from '@/shared/api/generated/model/componentOut'
import type { ModelOut } from '@/shared/api/generated/model/modelOut'
import type { RelationOut } from '@/shared/api/generated/model/relationOut'
import { pluralize } from '@/shared/format/count'
import { PANE_EMPTY_CLASS } from '@/shared/layout/paneEmpty'
import type { CardSelection } from './cardSelection'
import { type ComponentFacts, useComponentFacts } from './componentFacts'
import type { HeadTitle } from './NodeHead'
import { linesText, qualifiedOf } from './nodeText'
import { Section } from './Section'
import { SelectLink } from './SelectLink'

const ROW =
  'flex min-h-7 items-center gap-2 rounded-md px-1 py-1 text-xs outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring'

/** `derived` as `Derived`, `code-only` as `Code-only`: the engine's words, set as a label. */
function labelWord(word: string): string {
  return word.charAt(0).toUpperCase() + word.slice(1)
}

/** What the card calls a component: its label, or its id where another component has the same
 * label (`py-multi-root`'s two `shared`), so no two rows read alike. */
function nameOf(model: ModelOut, component: ComponentOut): string {
  const shared = model.components.some(
    (each) => each.id !== component.id && each.label === component.label,
  )
  return shared ? component.id : component.label
}

/** `1 import`, `3 imports`, with a plain space: the row's name is its words. */
function importsText(count: number): string {
  if (count === 0) return 'no imports'
  return `${count} ${count === 1 ? 'import' : 'imports'}`
}

type Selection = Extract<CardSelection, { kind: 'component' | 'unmapped' }>

/**
 * What the card's head says of a selection of the model: the component's glyph, its name as the
 * container's heading and `Component` as its kind. `Not in the model` is its own name and kind, so
 * it has no badge beside it. It says `Details` when the model does not hold the selection.
 */
export function ModelHead({
  model,
  selection,
  titleId,
  Title,
}: {
  model: ModelOut | null
  selection: Selection
  titleId?: string
  Title: HeadTitle
}) {
  if (selection.kind === 'unmapped' && model !== null) {
    const Glyph = glyphOf({ kind: 'unmapped', languageKind: '' })
    return (
      <>
        <Glyph
          aria-hidden="true"
          className="size-4 shrink-0 text-muted-foreground"
        />
        <Title id={titleId} title={NOT_IN_THE_MODEL}>
          {NOT_IN_THE_MODEL}
        </Title>
      </>
    )
  }
  const component =
    model === null || selection.kind === 'unmapped'
      ? undefined
      : model.components.find((each) => each.id === selection.id)
  if (model === null || component === undefined) {
    return <Title id={titleId}>Details</Title>
  }
  // the map's own name for it; the `Part of` row under it tells two of one label apart
  const name = component.label
  return (
    <>
      <ComponentIcon
        aria-hidden="true"
        className="size-4 shrink-0 text-muted-foreground"
      />
      <Title id={titleId} title={name}>
        {name}
      </Title>
      <Badge variant="secondary">
        {kindWord({ kind: 'component', languageKind: '' })}
      </Badge>
    </>
  )
}

export type ComponentDetailsProps = {
  repositoryId: string
  /** The map the model is read against: the one the canvas draws. */
  input: CodeMapInput
  level: Level
  /** The model the selection is in; none, and a selection of the model's cannot be described. */
  model: ModelOut | null
  selection: Selection
  onSelect: (id: string | null) => void
}

/**
 * A component of the structural model, or the code no component holds (`Not in the model`), as a
 * short record in the details card: its purpose, how it corresponds to the code and where its intent
 * comes from, what realizes it, its parts and its relations with the imports behind them. The
 * head (`ModelHead`) names it. It describes the model against the map the canvas draws.
 */
export function ComponentDetails({
  repositoryId,
  input,
  level,
  model,
  selection,
  onSelect,
}: ComponentDetailsProps) {
  const facts = useComponentFacts(model, input)
  if (selection.kind === 'unmapped' && model !== null) {
    return (
      <UnmappedDetails
        repositoryId={repositoryId}
        input={input}
        level={level}
        modules={model.unmapped}
      />
    )
  }
  const component =
    model === null || selection.kind === 'unmapped'
      ? undefined
      : model.components.find((each) => each.id === selection.id)
  if (model === null || facts === null || component === undefined) {
    return (
      <Empty className={PANE_EMPTY_CLASS}>
        <EmptyHeader>
          <EmptyTitle>Not in this model</EmptyTitle>
          <EmptyDescription>
            <span className="font-mono wrap-anywhere">
              {selection.kind === 'component' ? selection.id : NOT_IN_THE_MODEL}
            </span>{' '}
            is not in the model the map shows.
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
    <ComponentBody
      repositoryId={repositoryId}
      input={input}
      level={level}
      model={model}
      facts={facts}
      component={component}
    />
  )
}

function ComponentBody({
  repositoryId,
  input,
  level,
  model,
  facts,
  component,
}: {
  repositoryId: string
  input: CodeMapInput
  level: Level
  model: ModelOut
  facts: ComponentFacts
  component: ComponentOut
}) {
  const files = facts.fileCount(component.id)
  const parent = model.components.find((each) => each.id === component.parent)
  const parts = model.components
    .filter((each) => each.parent === component.id)
    .sort(
      (a, b) =>
        compareCodePoints(a.label, b.label) || compareCodePoints(a.id, b.id),
    )
  // the rows a relation can be drawn as: a relation to a component the model does not hold cannot be
  // named, so it has none, and is not counted either
  const outgoing = byEnd(
    model,
    model.relations.filter((relation) => relation.source === component.id),
    'target',
  )
  const incoming = byEnd(
    model,
    model.relations.filter((relation) => relation.target === component.id),
    'source',
  )
  return (
    <div>
      <header className="flex flex-col gap-2 p-3">
        {component.description === null ? (
          <p className="text-xs text-muted-foreground">No purpose yet</p>
        ) : (
          <p className="text-xs">{component.description}</p>
        )}
        {files === null ? (
          // a state, not a note: it reads apart from `No purpose yet` beside it
          <p className="text-xs font-medium">{NOT_REALIZED}</p>
        ) : (
          <p className="text-xs text-muted-foreground">
            Realized by {pluralize(files, 'file', 'files')} ·{' '}
            <RulesText rules={component.realized_by} />
          </p>
        )}
        {parent === undefined ? null : (
          <PartOf
            repositoryId={repositoryId}
            input={input}
            level={level}
            model={model}
            component={parent}
          />
        )}
        <dl className="grid grid-cols-[auto_1fr] items-center gap-x-3 gap-y-1 text-xs">
          {component.correspondence === null ? null : (
            <>
              <dt className="text-muted-foreground">Correspondence</dt>
              <dd>
                <Badge variant="outline">
                  {labelWord(component.correspondence)}
                </Badge>
              </dd>
            </>
          )}
          {component.intent_source === null ? null : (
            <>
              <dt className="text-muted-foreground">Intent</dt>
              <dd>
                <Badge variant="outline">
                  {labelWord(component.intent_source)}
                </Badge>
              </dd>
            </>
          )}
        </dl>
      </header>
      {component.modules.length === 0 ? null : (
        <ModulesSection
          repositoryId={repositoryId}
          input={input}
          level={level}
          modules={component.modules}
        />
      )}
      {parts.length === 0 ? null : (
        <Section label="Parts" count={parts.length}>
          <ul className="flex flex-col">
            {parts.map((part) => {
              // the card counts files, as its header does: the part's own and its parts'
              const count = facts.fileCount(part.id)
              // siblings of one component: the label tells them apart, as it does on the map
              const name = part.label
              return (
                <li key={part.id}>
                  <SelectLink
                    repositoryId={repositoryId}
                    input={input}
                    level={level}
                    id={componentNodeId(part.id)}
                    label={
                      count === null
                        ? `${name}, component, ${NOT_REALIZED.toLowerCase()}`
                        : `${name}, ${count} ${count === 1 ? 'file' : 'files'}, component`
                    }
                    className={ROW}
                  >
                    <ComponentIcon
                      aria-hidden="true"
                      className="size-4 shrink-0 text-muted-foreground"
                    />
                    <span className="min-w-0 flex-1 wrap-anywhere">{name}</span>
                    {/* the word break between the name and its count, which the row's text needs
                        to hold the words of its name in order (WCAG 2.5.3); a flex row draws none */}{' '}
                    {count === null ? (
                      <span className="shrink-0 text-muted-foreground">
                        {NOT_REALIZED}
                      </span>
                    ) : (
                      <span className="shrink-0 font-sans text-muted-foreground tabular-nums">
                        {count}
                      </span>
                    )}
                  </SelectLink>
                </li>
              )
            })}
          </ul>
        </Section>
      )}
      {outgoing.length + incoming.length === 0 ? null : (
        <Section label="Relations" count={outgoing.length + incoming.length}>
          <ul className="flex flex-col">
            {[
              ...outgoing.map((relation) => (
                <RelationRow
                  key={relation.id}
                  relation={relation}
                  direction="out"
                  end={nameOf(model, relation.end)}
                />
              )),
              ...incoming.map((relation) => (
                <RelationRow
                  key={relation.id}
                  relation={relation}
                  direction="in"
                  end={nameOf(model, relation.end)}
                />
              )),
            ]}
          </ul>
        </Section>
      )}
    </div>
  )
}

/** What realizes a component: the path of its one rule in mono, or how many rules it has. */
function RulesText({ rules }: { rules: ComponentOut['realized_by'] }) {
  const [only] = rules
  if (rules.length === 1 && only !== undefined) {
    return <span className="font-mono wrap-anywhere">{only.path}</span>
  }
  return <>{rules.length} rules</>
}

/** The row that selects the component a node belongs to: `Part of <component>` for a component, a
 * module, or a package or folder under one of another's folder rules; `Realizes <component>` for
 * a folder that is one of the component's own rules, the mirror of the component's `Realized by`. */
export function PartOf({
  repositoryId,
  input,
  level,
  model,
  component,
  realizes = false,
}: {
  repositoryId: string
  input: CodeMapInput
  level: Level
  model: ModelOut
  component: ComponentOut
  realizes?: boolean
}) {
  const words = `${realizes ? 'Realizes' : 'Part of'} ${nameOf(model, component)}`
  return (
    <SelectLink
      repositoryId={repositoryId}
      input={input}
      level={level}
      id={componentNodeId(component.id)}
      label={words}
      className={ROW}
    >
      <ComponentIcon
        aria-hidden="true"
        className="size-4 shrink-0 text-muted-foreground"
      />
      <span className="min-w-0 flex-1 wrap-anywhere">{words}</span>
    </SelectLink>
  )
}

/** Relations with the component at their far end, by that component's name. A relation to a
 * component the model does not hold is left out: it cannot be named. */
function byEnd(
  model: ModelOut,
  relations: RelationOut[],
  far: 'source' | 'target',
) {
  const rows: (RelationOut & { end: ComponentOut })[] = []
  for (const relation of relations) {
    const end = model.components.find((each) => each.id === relation[far])
    if (end !== undefined) rows.push({ ...relation, end })
  }
  return rows.sort(
    (a, b) =>
      compareCodePoints(nameOf(model, a.end), nameOf(model, b.end)) ||
      compareCodePoints(a.id, b.id),
  )
}

/** The glyph and the words of a relation's direction: the glyph is for the eye, the words for
 * assistive technology, which hears them after the visible text. */
const DIRECTION = {
  out: { Glyph: ArrowRightIcon, words: 'outgoing' },
  in: { Glyph: ArrowLeftIcon, words: 'incoming' },
} as const

/** One relation as the card says it: a direction glyph, then the component and its count
 * (`ordering · 1 import`). The row's name begins with that visible text (WCAG 2.5.3), then the
 * direction nobody sees: `ordering · 1 import, outgoing` or `api · 1 import, incoming`. It opens to the import sites behind it, each as
 * `source → target · line N`. A relation with no import left has none to open. */
function RelationRow({
  relation,
  direction,
  end,
}: {
  relation: RelationOut
  direction: keyof typeof DIRECTION
  end: string
}) {
  const [open, setOpen] = useState(false)
  const { Glyph, words } = DIRECTION[direction]
  const text = (
    <>
      <Glyph
        aria-hidden="true"
        className="size-3.5 shrink-0 text-muted-foreground"
      />
      <span className="min-w-0 flex-1 wrap-anywhere">
        {end} · {importsText(relation.import_count)}
        <span className="sr-only">, {words}</span>
      </span>
    </>
  )
  if (relation.sites.length === 0) {
    return (
      <li className="flex items-center gap-1 px-1 py-1 pl-6 text-xs">{text}</li>
    )
  }
  return (
    <li>
      <Collapsible open={open} onOpenChange={setOpen}>
        <CollapsibleTrigger className="flex min-h-7 w-full items-center gap-1 rounded-md px-1 py-1 text-left text-xs outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring">
          <ChevronRightIcon
            aria-hidden="true"
            className={`size-4 shrink-0 text-muted-foreground ${open ? 'rotate-90' : ''}`}
          />
          {text}
        </CollapsibleTrigger>
        <CollapsibleContent>
          <ul className="flex flex-col gap-1 py-1 pr-1 pl-7 text-xs">
            {relation.sites.map((site) => (
              <li
                key={`${site.source}\u0000${site.target}`}
                className="flex flex-col items-start gap-0.5"
              >
                <span className="font-mono wrap-anywhere">
                  {qualifiedOf(site.source)} → {qualifiedOf(site.target)} ·{' '}
                  {linesText(site.lines)}
                </span>
                {site.type_only ? (
                  <Badge variant="outline">Type only</Badge>
                ) : null}
              </li>
            ))}
          </ul>
        </CollapsibleContent>
      </Collapsible>
    </li>
  )
}

/** A module row: its glyph, its qualified name, and a flask for test code. It selects the module. */
function ModulesSection({
  repositoryId,
  input,
  level,
  modules,
}: {
  repositoryId: string
  input: CodeMapInput
  level: Level
  modules: readonly string[]
}) {
  const byId = new Map(input.nodes.map((node) => [node.id, node]))
  const rows = [...modules].sort((a, b) =>
    compareCodePoints(qualifiedOf(a), qualifiedOf(b)),
  )
  return (
    <Section label="Modules" count={rows.length}>
      <ul className="flex flex-col">
        {rows.map((id) => {
          const node = byId.get(id)
          const name = qualifiedOf(id)
          const test = node?.roles.includes('test') ?? false
          const Glyph = glyphOf({
            kind: (node?.kind ?? 'module') as CodeNodeKind,
            languageKind: node?.languageKind ?? '',
          })
          return (
            <li key={id}>
              <SelectLink
                repositoryId={repositoryId}
                input={input}
                level={level}
                id={id}
                label={test ? `${name}, test code` : name}
                className={ROW}
              >
                <Glyph
                  aria-hidden="true"
                  className="size-4 shrink-0 text-muted-foreground"
                />
                <span className="min-w-0 flex-1 font-mono wrap-anywhere">
                  {name}
                </span>
                {test ? (
                  <FlaskConicalIcon
                    aria-hidden="true"
                    className="size-4 shrink-0 text-muted-foreground"
                  />
                ) : null}
              </SelectLink>
            </li>
          )
        })}
      </ul>
    </Section>
  )
}

/** `Not in the model`: the code no component's rule maps, with the number of modules and each one
 * as a row that selects it. */
function UnmappedDetails({
  repositoryId,
  input,
  level,
  modules,
}: {
  repositoryId: string
  input: CodeMapInput
  level: Level
  modules: readonly string[]
}) {
  return (
    <div>
      <header className="flex flex-col gap-1 p-3">
        <p className="text-xs text-muted-foreground">
          {pluralize(modules.length, 'module', 'modules')}
        </p>
      </header>
      {modules.length === 0 ? null : (
        <ModulesSection
          repositoryId={repositoryId}
          input={input}
          level={level}
          modules={modules}
        />
      )}
    </div>
  )
}
