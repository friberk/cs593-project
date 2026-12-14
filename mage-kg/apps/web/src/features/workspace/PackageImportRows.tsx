import { ChevronRightIcon, FlaskConicalIcon } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Badge } from '@/components/ui/badge'
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from '@/components/ui/collapsible'
import { glyphOf } from '@/features/code-map/nodes/glyphs'
import { standsOf } from '@/features/code-map/projection/project'
import type {
  CodeMapInput,
  CodeNodeKind,
  Level,
} from '@/features/code-map/projection/types'
import { useRepositoryView } from '@/features/code-map/useCodeMapStore'
import { useGetCodeNode } from '@/shared/api/generated/endpoints/trees/trees'
import { retryUnlessAnswered } from '@/shared/api/retry'
import { formatCount, pluralize } from '@/shared/format/count'
import { linesText, qualifiedOf } from './nodeText'
import { type PackageImport, packageImports } from './packageImports'
import { Section } from './Section'
import { SelectLink } from './SelectLink'

/** `trees, runs and 2 more`: the first modules by name, then how many are left. */
function viaText(names: readonly string[]): string {
  if (names.length <= 2) return names.join(' and ')
  return `${names.slice(0, 2).join(', ')} and ${formatCount(names.length - 2)} more`
}

/** The lines of one module's imports with the ends a row merged, asked for when the row opens. */
function ModuleLines({
  treeId,
  inner,
  name,
  fars,
  direction,
}: {
  treeId: string
  inner: string
  name: string
  fars: ReadonlySet<string>
  direction: 'out' | 'in'
}) {
  const query = useGetCodeNode(
    treeId,
    { id: inner },
    {
      query: {
        staleTime: Number.POSITIVE_INFINITY,
        retry: retryUnlessAnswered,
      },
    },
  )
  const node = query.data?.data
  const lines = node
    ? [
        ...new Set(
          (direction === 'out' ? node.imports_out : node.imports_in)
            .filter((entry) => fars.has(entry.node.id))
            .flatMap((entry) => entry.lines),
        ),
      ].sort((a, b) => a - b)
    : []
  return (
    <li className="flex items-baseline justify-between gap-2">
      <span className="min-w-0 font-mono wrap-anywhere">{name}</span>
      <span className="shrink-0 font-mono text-muted-foreground tabular-nums">
        {node === undefined
          ? '…'
          : lines.length === 0
            ? ''
            : linesText(lines, { full: true })}
      </span>
    </li>
  )
}

function Row({
  repositoryId,
  treeId,
  input,
  level,
  row,
  direction,
}: {
  repositoryId: string
  treeId: string
  input: CodeMapInput
  level: Level
  row: PackageImport
  direction: 'out' | 'in'
}) {
  const [open, setOpen] = useState(false)
  const byId = new Map(input.nodes.map((node) => [node.id, node]))
  const outer = byId.get(row.outer)
  const Glyph = glyphOf({
    kind: (outer?.kind ?? 'module') as CodeNodeKind,
    languageKind: outer?.languageKind ?? '',
  })
  const names = row.via.map((id) => byId.get(id)?.name ?? qualifiedOf(id))
  const via = viaText(names)
  const count = pluralize(row.count, 'import', 'imports')
  const name = qualifiedOf(row.outer)
  const fars = new Set(row.pairs.map((pair) => pair.far))
  // what the glyph says, in words too, as a module's own lists say it (a hidden end is test code
  // the map does not draw, and a row that lists it must still say what it is)
  const test = outer?.roles.includes('test') ?? false

  return (
    <li>
      <Collapsible open={open} onOpenChange={setOpen}>
        <div className="flex items-start gap-1">
          <CollapsibleTrigger
            aria-label={`Lines of the imports of ${name}`}
            className="mt-1 flex size-5 shrink-0 items-center justify-center rounded-sm outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring"
          >
            <ChevronRightIcon
              aria-hidden="true"
              className={`size-4 text-muted-foreground ${open ? 'rotate-90' : ''}`}
            />
          </CollapsibleTrigger>
          <SelectLink
            repositoryId={repositoryId}
            input={input}
            level={level}
            id={row.outer}
            label={`${name}, ${count.replace(' ', ' ')} via ${via}${row.typeOnly ? ', type only' : ''}${test ? ', test code' : ''}`}
            className="flex min-w-0 flex-1 flex-col gap-0.5 rounded-md px-1 py-1 text-xs outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring"
          >
            <span className="flex items-center gap-2">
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
              {/* the row's text must hold its name's words in order (WCAG 2.5.3), so the count
                  is written with its noun, as the name has it; a flex row draws no gap for the
                  word breaks between the spans */}{' '}
              <span className="shrink-0 font-sans text-muted-foreground tabular-nums">
                {count}
              </span>
            </span>{' '}
            <span className="flex items-center gap-2 pl-6 text-muted-foreground">
              <span>
                via <span className="font-mono">{via}</span>
              </span>
              {row.typeOnly ? (
                <>
                  {' '}
                  <Badge variant="outline">Type only</Badge>
                </>
              ) : null}
            </span>
          </SelectLink>
        </div>
        <CollapsibleContent>
          {open ? (
            <ul className="flex flex-col gap-1 py-1 pr-1 pl-7 text-xs">
              {row.via.map((inner, index) => (
                <ModuleLines
                  key={inner}
                  treeId={treeId}
                  inner={inner}
                  name={names[index] ?? inner}
                  fars={fars}
                  direction={direction}
                />
              ))}
            </ul>
          ) : null}
        </CollapsibleContent>
      </Collapsible>
    </li>
  )
}

/** The rows of a package's imports in a direction, from every edge of the map and the view's own
 * idea of what is drawn. */
function usePackageImports(
  repositoryId: string,
  input: CodeMapInput,
  level: Level,
  packageId: string,
  direction: 'out' | 'in',
): PackageImport[] {
  const view = useRepositoryView(repositoryId)
  return useMemo(() => {
    const stands = standsOf(input, {
      expanded: view.expanded,
      showTests: view.showTests,
      level,
      hiddenKinds: view.hiddenKinds,
    })
    return packageImports(input, packageId, direction, stands)
  }, [input, packageId, direction, level, view])
}

/**
 * A package's imports (or who imports it), with its modules, built from every edge of the map so
 * that nothing is omitted. A row selects the outside end; its chevron lists the lines per module.
 */
export function PackageImportSection({
  label,
  repositoryId,
  treeId,
  input,
  level,
  packageId,
  direction,
}: {
  label: string
  repositoryId: string
  treeId: string
  input: CodeMapInput
  level: Level
  packageId: string
  direction: 'out' | 'in'
}) {
  const rows = usePackageImports(
    repositoryId,
    input,
    level,
    packageId,
    direction,
  )
  return (
    <Section label={label} count={rows.length}>
      {rows.length === 0 ? (
        <p className="px-1 text-xs text-muted-foreground">None</p>
      ) : (
        <ul className="flex flex-col">
          {rows.map((row) => (
            <Row
              key={row.outer}
              repositoryId={repositoryId}
              treeId={treeId}
              input={input}
              level={level}
              row={row}
              direction={direction}
            />
          ))}
        </ul>
      )}
    </Section>
  )
}
