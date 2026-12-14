import { FlaskConicalIcon } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { glyphOf } from '@/features/code-map/nodes/glyphs'
import type {
  CodeMapInput,
  CodeNodeKind,
  Level,
} from '@/features/code-map/projection/types'
import type { NodeImportOut } from '@/shared/api/generated/model'
import { linesText, qualifiedOf } from './nodeText'
import { SelectLink } from './SelectLink'

const ROW =
  'flex min-h-7 flex-col gap-0.5 rounded-md px-1 py-1 text-xs outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring'

/** The modules or externals on the other end of a module's imports, one row each, by name. */
export function ImportList({
  repositoryId,
  input,
  level,
  imports,
}: {
  repositoryId: string
  input: CodeMapInput
  level: Level
  imports: readonly NodeImportOut[]
}) {
  if (imports.length === 0) {
    return <p className="px-1 text-xs text-muted-foreground">None</p>
  }
  const rows = [...imports].sort((a, b) =>
    qualifiedOf(a.node.id) < qualifiedOf(b.node.id) ? -1 : 1,
  )
  return (
    <ul className="flex flex-col">
      {rows.map(({ node, lines, type_only: typeOnly }) => {
        const name = qualifiedOf(node.id)
        const where = linesText(lines)
        const test = node.roles.includes('test')
        const Glyph = glyphOf({
          kind: node.kind as CodeNodeKind,
          languageKind: node.language_kind,
        })
        return (
          <li key={node.id}>
            <SelectLink
              repositoryId={repositoryId}
              input={input}
              level={level}
              id={node.id}
              label={`${name}, ${where}${typeOnly ? ', type only' : ''}${test ? ', test code' : ''}`}
              className={ROW}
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
              </span>
              {/* the word break the row's text needs to hold its name's words (WCAG 2.5.3); a
                  flex column draws none */}{' '}
              <span className="flex items-center gap-2 pl-6 text-muted-foreground">
                <span className="font-mono tabular-nums">{where}</span>
                {typeOnly ? (
                  <>
                    {' '}
                    <Badge variant="outline">Type only</Badge>
                  </>
                ) : null}
              </span>
            </SelectLink>
          </li>
        )
      })}
    </ul>
  )
}
