import {
  CheckIcon,
  CopyIcon,
  FlaskConicalIcon,
  IterationCwIcon,
} from 'lucide-react'
import { type ReactNode, useEffect, useMemo, useState } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from '@/components/ui/empty'
import { Skeleton } from '@/components/ui/skeleton'
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from '@/components/ui/tooltip'
import { glyphOf } from '@/features/code-map/nodes/glyphs'
import { kindWord } from '@/features/code-map/nodes/nodeVocabulary'
import { project } from '@/features/code-map/projection/project'
import type {
  CodeMapInput,
  CodeNodeKind,
  Level,
  MapNode,
} from '@/features/code-map/projection/types'
import type { CodeMapData } from '@/features/code-map/useCodeMap'
import { useRepositoryView } from '@/features/code-map/useCodeMapStore'
import type { CodeNodeOut } from '@/shared/api/generated/model'
import type { ModelOut } from '@/shared/api/generated/model/modelOut'
import { isProblem } from '@/shared/api/mutator'
import { formatIndexedAt } from '@/shared/format/time'
import { PANE_EMPTY_CLASS } from '@/shared/layout/paneEmpty'
import { ComponentDetails, PartOf } from './ComponentDetails'
import { cardSelectionOf } from './cardSelection'
import { useComponentFacts } from './componentFacts'
import { DefinitionList } from './DefinitionList'
import { ImportList } from './ImportList'
import {
  contentsLabel,
  countsText,
  definitionCounts,
  qualifiedOf,
} from './nodeText'
import { PackageImportSection } from './PackageImportRows'
import { RunDetails } from './RunDetails'
import { Section } from './Section'
import { SelectLink } from './SelectLink'
import { useNodeDetails } from './useNodeDetails'

const SHOWN_CHILDREN = 50

function CopyPath({ path }: { path: string }) {
  const [copied, setCopied] = useState(false)
  useEffect(() => {
    if (!copied) return
    const timer = setTimeout(() => setCopied(false), 2_000)
    return () => clearTimeout(timer)
  }, [copied])
  return (
    <Tooltip>
      <TooltipTrigger
        render={
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label={copied ? 'Copied' : 'Copy path'}
            onClick={() =>
              void navigator.clipboard.writeText(path).then(
                () => setCopied(true),
                () => {},
              )
            }
          />
        }
      >
        {copied ? <CheckIcon /> : <CopyIcon />}
      </TooltipTrigger>
      <TooltipContent>{copied ? 'Copied' : 'Copy path'}</TooltipContent>
    </Tooltip>
  )
}

/**
 * The cycle mark the canvas itself draws for the node: `inCycle` and `containsCycle` come from the
 * same projection, at the level and with the filters the map is at, so the two always agree. A node
 * the map does not draw (a module at the Packages level, test code that is hidden) has none.
 */
function useCycleMark(
  repositoryId: string,
  input: CodeMapInput,
  level: Level,
  id: string,
): 'in' | 'contains' | null {
  const view = useRepositoryView(repositoryId)
  return useMemo(() => {
    const drawn = project(input, {
      expanded: view.expanded,
      showTests: view.showTests,
      level,
      hiddenKinds: view.hiddenKinds,
    }).nodes.find((node) => node.id === id)
    if (drawn?.inCycle) return 'in'
    return drawn?.containsCycle ? 'contains' : null
  }, [input, level, id, view])
}

/** A module, or a regular package, has a file of its own: it can list what that file defines and
 * show its source. A folder or a namespace package has none. */
function holdsCode(details: CodeNodeOut): boolean {
  return (
    details.kind === 'module' ||
    (details.kind === 'package' && details.file !== null)
  )
}

/** The last part of a path: `shop/__init__.py` is `__init__.py`. */
function baseName(path: string | null): string {
  return path?.split('/').pop() ?? 'its file'
}

function Header({
  repositoryId,
  level,
  details,
  node,
  input,
  model,
  previous,
}: {
  repositoryId: string
  level: Level
  details: CodeNodeOut
  node: MapNode | undefined
  input: CodeMapInput
  model: ModelOut | null
  previous: ReactNode
}) {
  const mark = useCycleMark(repositoryId, input, level, details.id)
  // The qualified name says where a node sits in the code. A top-level package or a loose script
  // sits nowhere: its qualified name is its name, which the card's head has already said.
  const written =
    details.kind === 'package' || details.kind === 'module'
      ? qualifiedOf(details.id)
      : null
  const qualified = written === details.name ? null : written
  const container = details.kind === 'package' || details.kind === 'directory'
  // the component a module, a package or a folder is part of; none says nothing, test code included
  const facts = useComponentFacts(model, input)
  const partOfId = facts?.idOf(details.id)
  // A folder-shaped node (a package, or a folder that is no package) whose path is one of a
  // component's folder rules realizes that component: a comparison of paths, not membership (a
  // file rule's path never counts).
  const realizer = container
    ? model?.components.find((each) =>
        each.realized_by.some(
          (rule) => rule.kind === 'folder' && rule.path === details.path,
        ),
      )
    : undefined
  const partOf =
    realizer ?? model?.components.find((each) => each.id === partOfId)
  // What a node holds, in the words of the canvas's tooltip for it (`holdings`). A module says what it
  // defines, which is what its section lists. A package or a folder says what the map counts below
  // it: the tooltip has no more to go on, and it is the same payload node. A package's own file is
  // listed in a section that says whose it is (`Defined in __init__.py`).
  const counts =
    details.kind === 'external'
      ? null
      : container
        ? (node?.counts ?? null)
        : { modules: 0, ...definitionCounts(details.definitions) }
  return (
    <header className="flex flex-col gap-1 p-3">
      {qualified === null ? null : (
        <p className="font-mono text-xs text-muted-foreground wrap-anywhere">
          {qualified}
        </p>
      )}
      {details.path === null ? null : (
        <div className="flex items-start justify-between gap-1">
          <p className="font-mono text-xs wrap-anywhere">{details.path}</p>
          <CopyPath path={details.path} />
        </div>
      )}
      {mark !== null || details.roles.includes('test') ? (
        <div className="flex flex-wrap gap-1 pt-1">
          {details.roles.includes('test') ? (
            <Badge variant="outline">
              <FlaskConicalIcon aria-hidden="true" />
              Test code
            </Badge>
          ) : null}
          {mark === null ? null : (
            <Badge variant="outline">
              <IterationCwIcon aria-hidden="true" />
              {mark === 'in'
                ? 'In an import cycle'
                : 'Contains an import cycle'}
            </Badge>
          )}
        </div>
      ) : null}
      {counts === null ? null : (
        <p className="text-xs text-muted-foreground">{countsText(counts)}</p>
      )}
      {details.language_kind === 'namespace package' ? (
        <p className="text-xs text-muted-foreground">
          A namespace package: a folder of modules without an __init__.py.
        </p>
      ) : null}
      {model === null || partOf === undefined ? null : (
        <PartOf
          repositoryId={repositoryId}
          input={input}
          level={level}
          model={model}
          component={partOf}
          realizes={realizer !== undefined}
        />
      )}
      {previous}
    </header>
  )
}

function Loading() {
  return (
    <div aria-busy="true" className="flex flex-col gap-3 p-3">
      <Skeleton className="h-4 w-24" />
      <Skeleton className="h-5 w-40" />
      <Skeleton className="h-4 w-full" />
      <Skeleton className="h-4 w-4/5" />
      <Skeleton className="h-7 w-full" />
      <Skeleton className="h-7 w-full" />
      <Skeleton className="h-7 w-full" />
    </div>
  )
}

export type NodeDetailsProps = {
  repositoryId: string
  /** The map the node is in: the one the canvas draws. */
  map: CodeMapData
  /** The map is the previous version's, while a new one is made or after an index that failed. */
  behind: boolean
  /** The structural model: a module's `Part of` row, and a selection that is one of its own. None
   * while the workspace reads no model. */
  model: ModelOut | null
  /** The URL's `node`: the card and the sheet exist while one is set. */
  selected: string
  level: Level
  onSelect: (id: string | null) => void
}

/**
 * The selected node as a short record (what it holds, what it touches) with its code a click
 * away: the body of the details card, and of the sheet below 768 px. The container names the node
 * (`NodeHead`) and scrolls. It describes the tree the map shows, which is the previous version
 * while the map updates.
 */
export function NodeDetails(props: NodeDetailsProps) {
  const selection = cardSelectionOf(props.selected)
  if (selection.kind === 'code') return <CodeNodeDetails {...props} />
  if (selection.kind === 'run') {
    return (
      <RunDetails
        repositoryId={props.repositoryId}
        runId={selection.runId}
        model={props.model}
        onSelect={props.onSelect}
      />
    )
  }
  return (
    <ComponentDetails
      repositoryId={props.repositoryId}
      input={props.map.input}
      level={props.level}
      model={props.model}
      selection={selection}
      onSelect={props.onSelect}
    />
  )
}

function CodeNodeDetails({
  repositoryId,
  map,
  behind,
  model,
  selected,
  level,
  onSelect,
}: NodeDetailsProps) {
  const { query } = useNodeDetails(map, selected)

  const details = query.data?.data
  if (details === undefined) {
    if (isProblem(query.error, 'node-not-found')) {
      return (
        <Empty className={PANE_EMPTY_CLASS}>
          <EmptyHeader>
            <EmptyTitle>Not in this version</EmptyTitle>
            <EmptyDescription>
              <span className="font-mono wrap-anywhere">{selected}</span> is not
              in the version the map shows.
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
    if (query.isError && !isProblem(query.error, 'tree-not-indexed')) {
      return (
        <Empty className={PANE_EMPTY_CLASS}>
          <EmptyHeader>
            <EmptyMedia variant="icon" />
            <EmptyTitle>Could not load details</EmptyTitle>
          </EmptyHeader>
          <EmptyContent>
            <Button
              variant="link"
              size="sm"
              onClick={() => void query.refetch()}
            >
              Try again
            </Button>
          </EmptyContent>
        </Empty>
      )
    }
    return <Loading />
  }

  const { input } = map
  const mapNode = input.nodes.find((node) => node.id === details.id)
  const previous = behind ? (
    <p className="text-xs text-muted-foreground">
      From the previous version
      {map.indexedAt === null ? null : (
        <>
          , indexed{' '}
          <span className="font-sans tabular-nums">
            {formatIndexedAt(map.indexedAt)}
          </span>
        </>
      )}
    </p>
  ) : null
  const container = details.kind === 'package' || details.kind === 'directory'
  const defined = definitionCounts(details.definitions)
  const imports = details.kind === 'module' || details.kind === 'external'

  return (
    <div>
      <Header
        repositoryId={repositoryId}
        level={level}
        details={details}
        node={mapNode}
        input={input}
        model={model}
        previous={previous}
      />
      {details.kind === 'external' ? (
        <p className="px-3 pb-3 text-xs text-muted-foreground">
          Outside this repository. MAGE records who imports it, not what it
          contains.
        </p>
      ) : null}
      {container ? (
        <ChildList
          repositoryId={repositoryId}
          input={input}
          level={level}
          details={details}
        />
      ) : null}
      {holdsCode(details) ? (
        // A file that defines nothing has only its source to open, which needs no heading over it
        // (it would say what its one row says). A package's file is named, since the header counts
        // everything below the package.
        defined.classes + defined.functions === 0 ? (
          <Section label="Source" heading={false}>
            <DefinitionList treeId={map.treeId} node={details} />
          </Section>
        ) : (
          <Section
            label={
              details.kind === 'package'
                ? `Defined in ${baseName(details.file)}`
                : 'Classes and functions'
            }
            count={defined.classes + defined.functions}
          >
            <DefinitionList treeId={map.treeId} node={details} />
          </Section>
        )
      ) : null}
      {details.kind === 'package' ? (
        <>
          <PackageImportSection
            label="Imports, with its modules"
            repositoryId={repositoryId}
            treeId={map.treeId}
            input={input}
            level={level}
            packageId={details.id}
            direction="out"
          />
          <PackageImportSection
            label="Imported by, with its modules"
            repositoryId={repositoryId}
            treeId={map.treeId}
            input={input}
            level={level}
            packageId={details.id}
            direction="in"
          />
        </>
      ) : null}
      {imports && details.kind === 'module' ? (
        <Section label="Imports" count={details.imports_out.length}>
          <ImportList
            repositoryId={repositoryId}
            input={input}
            level={level}
            imports={details.imports_out}
          />
        </Section>
      ) : null}
      {imports ? (
        <Section label="Imported by" count={details.imports_in.length}>
          <ImportList
            repositoryId={repositoryId}
            input={input}
            level={level}
            imports={details.imports_in}
          />
        </Section>
      ) : null}
    </div>
  )
}

function ChildList({
  repositoryId,
  input,
  level,
  details,
}: {
  repositoryId: string
  input: CodeMapInput
  level: Level
  details: CodeNodeOut
}) {
  const [all, setAll] = useState(false)
  const children = all
    ? details.children
    : details.children.slice(0, SHOWN_CHILDREN)
  const rest = details.children.length - children.length
  const byId = new Map(input.nodes.map((node) => [node.id, node]))
  return (
    <Section label="Contents" count={details.children.length}>
      {details.children.length === 0 ? (
        <p className="px-1 text-xs text-muted-foreground">None</p>
      ) : (
        <ul className="flex flex-col">
          {children.map((child) => {
            const shape = {
              kind: child.kind as CodeNodeKind,
              languageKind: child.language_kind,
            }
            const Glyph = glyphOf(shape)
            const word = kindWord(shape)
            const modules = byId.get(child.id)?.counts.modules
            const container =
              child.kind === 'package' || child.kind === 'directory'
            const test = child.roles.includes('test')
            return (
              <li key={child.id}>
                <SelectLink
                  repositoryId={repositoryId}
                  input={input}
                  level={level}
                  id={child.id}
                  label={contentsLabel({
                    name: child.name,
                    kind: word.toLowerCase(),
                    modules:
                      container && modules !== undefined ? modules : null,
                    test,
                  })}
                  className="flex min-h-7 items-center gap-2 rounded-md px-1 py-1 text-xs outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring"
                >
                  <Glyph
                    aria-hidden="true"
                    className="size-4 shrink-0 text-muted-foreground"
                  />
                  <span className="min-w-0 flex-1 wrap-anywhere">
                    {child.name}
                  </span>
                  {/* the word break between the name and its count, which the row's text needs to
                      hold the words of its name in order (WCAG 2.5.3); a flex row draws none */}{' '}
                  {test ? (
                    <FlaskConicalIcon
                      aria-hidden="true"
                      className="size-4 shrink-0 text-muted-foreground"
                    />
                  ) : null}
                  {container && modules !== undefined ? (
                    <span className="shrink-0 font-sans text-muted-foreground tabular-nums">
                      {modules}
                    </span>
                  ) : null}
                </SelectLink>
              </li>
            )
          })}
        </ul>
      )}
      {rest > 0 ? (
        <Button
          variant="link"
          size="sm"
          className="self-start"
          onClick={() => setAll(true)}
        >
          Show {rest} more
        </Button>
      ) : null}
    </Section>
  )
}
