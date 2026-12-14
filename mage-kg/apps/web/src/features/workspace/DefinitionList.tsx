import { cn } from 'cn'
import {
  BracesIcon,
  ChevronRightIcon,
  FileCodeIcon,
  SquareFunctionIcon,
} from 'lucide-react'
import { useState } from 'react'
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from '@/components/ui/collapsible'
import type {
  CodeNodeOut,
  CodeNodeSummaryOut,
} from '@/shared/api/generated/model'
import { Excerpt } from './Excerpt'
import { spanText, spanWords } from './nodeText'

const INDENT = ['', 'pl-4', 'pl-8', 'pl-12'] as const

function wordOf(definition: CodeNodeSummaryOut): string {
  if (definition.kind === 'class') return 'class'
  return definition.language_kind === 'method' ? 'method' : 'function'
}

function depthOf(
  definition: CodeNodeSummaryOut,
  byId: ReadonlyMap<string, CodeNodeSummaryOut>,
): number {
  let depth = 0
  for (
    let parent =
      definition.parent === null ? undefined : byId.get(definition.parent);
    parent !== undefined && depth < INDENT.length - 1;
    parent = parent.parent === null ? undefined : byId.get(parent.parent)
  ) {
    depth += 1
  }
  return depth
}

type Row = {
  id: string
  label: string
  name: string
  glyph: typeof BracesIcon
  span: string | null
  depth: number
  mono: boolean
}

/**
 * The classes and functions of a module (and of a regular package's `__init__.py`), in source
 * order with methods under their class, each a disclosure that opens its source. `Source` is the
 * whole file.
 */
export function DefinitionList({
  treeId,
  node,
}: {
  treeId: string
  node: CodeNodeOut
}) {
  const byId = new Map(
    node.definitions.map((definition) => [definition.id, definition]),
  )
  const rows: Row[] = [
    ...(node.file === null
      ? []
      : [
          {
            id: node.id,
            label: 'Source',
            name: 'Source',
            glyph: FileCodeIcon,
            span: null,
            depth: 0,
            mono: false,
          },
        ]),
    ...node.definitions.map((definition) => ({
      id: definition.id,
      label: [definition.name, wordOf(definition), spanWords(definition.span)]
        .filter(Boolean)
        .join(', '),
      name: definition.name,
      glyph: definition.kind === 'class' ? BracesIcon : SquareFunctionIcon,
      span: spanText(definition.span),
      depth: depthOf(definition, byId),
      mono: true,
    })),
  ]

  const [open, setOpen] = useState<ReadonlySet<string>>(new Set())

  return (
    <ul className="flex flex-col">
      {rows.map((row) => {
        const Glyph = row.glyph
        return (
          <li key={row.id}>
            <Collapsible
              open={open.has(row.id)}
              onOpenChange={(next) =>
                setOpen((current) => {
                  const after = new Set(current)
                  if (next) after.add(row.id)
                  else after.delete(row.id)
                  return after
                })
              }
            >
              <div className={cn('rounded-md', INDENT[row.depth])}>
                <CollapsibleTrigger
                  aria-label={row.label}
                  className="group/row flex min-h-7 w-full items-center gap-2 rounded-md px-1 py-1 text-left text-xs outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring"
                >
                  <ChevronRightIcon
                    aria-hidden="true"
                    className="size-4 shrink-0 text-muted-foreground group-aria-expanded/row:rotate-90"
                  />
                  <Glyph
                    aria-hidden="true"
                    className="size-4 shrink-0 text-muted-foreground"
                  />
                  <span
                    className={cn(
                      'min-w-0 flex-1 wrap-anywhere',
                      row.mono && 'font-mono',
                    )}
                  >
                    {row.name}
                  </span>
                  {row.span === null ? null : (
                    // Drawn from `data-span`, not written as text: the trigger's name already says
                    // `lines 12 to 48`, and `12–48` beside the name is visible text the name does not
                    // contain (WCAG 2.5.3), as a node's module count is on the canvas.
                    <span
                      aria-hidden
                      data-span={row.span}
                      className="shrink-0 font-mono text-muted-foreground tabular-nums after:content-[attr(data-span)]"
                    />
                  )}
                </CollapsibleTrigger>
                <CollapsibleContent className="px-1">
                  {open.has(row.id) ? (
                    <Excerpt treeId={treeId} id={row.id} />
                  ) : null}
                </CollapsibleContent>
              </div>
            </Collapsible>
          </li>
        )
      })}
    </ul>
  )
}
