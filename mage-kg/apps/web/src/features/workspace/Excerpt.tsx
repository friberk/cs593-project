import { FileClockIcon } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  CodeBlock,
  CodeBlockActions,
  CodeBlockContent,
  CodeBlockCopyButton,
} from '@/components/ui/code-block'
import { Item, ItemContent, ItemMedia } from '@/components/ui/item'
import { Skeleton } from '@/components/ui/skeleton'
import { useGetCodeExcerpt } from '@/shared/api/generated/endpoints/trees/trees'
import { isProblem } from '@/shared/api/mutator'
import { retryUnlessAnswered } from '@/shared/api/retry'

const NOTES = {
  lines: 'Showing the first 2,000 lines',
  bytes: 'Showing the first 256 KiB',
} as const

/** What an excerpt says when the file is not the one the map describes: a note, never an alert. */
function ChangedNote() {
  return (
    <Item size="sm" variant="outline" className="my-1">
      <ItemMedia variant="icon">
        <FileClockIcon />
      </ItemMedia>
      <ItemContent>
        <p className="text-xs">
          This file changed since this version. The map is about to update.
        </p>
      </ItemContent>
    </Item>
  )
}

/**
 * A node's source, read from the tree the map shows (never from the working folder, so it is the
 * code the map describes). Monochrome mono text with line numbers from the first line shown, in its
 * own scroll. The engine says when it cut the text and why, and when the file changed since this
 * version; neither is guessed from the text, and neither is an error.
 */
export function Excerpt({ treeId, id }: { treeId: string; id: string }) {
  const query = useGetCodeExcerpt(
    treeId,
    { id },
    {
      query: {
        staleTime: Number.POSITIVE_INFINITY,
        retry: retryUnlessAnswered,
      },
    },
  )
  const excerpt = query.data?.data

  if (excerpt === undefined) {
    // A version replaced by a newer one has lost its index: the file is no longer what the map
    // describes, the same as a file that changed, and the map is about to update. Not an error.
    if (isProblem(query.error, 'tree-not-indexed')) return <ChangedNote />
    if (query.isError) {
      return (
        <p className="flex items-center gap-2 py-1 text-xs text-muted-foreground">
          Could not load the source
          <Button variant="link" size="sm" onClick={() => void query.refetch()}>
            Try again
          </Button>
        </p>
      )
    }
    return (
      <div aria-busy="true" className="flex flex-col gap-1.5 py-1">
        <Skeleton className="h-4 w-full" />
        <Skeleton className="h-4 w-4/5" />
        <Skeleton className="h-4 w-3/5" />
      </div>
    )
  }

  if (excerpt.changed || excerpt.text === null) return <ChangedNote />

  const note =
    excerpt.truncated_reason === null ? null : NOTES[excerpt.truncated_reason]
  return (
    <div className="flex flex-col gap-1.5 py-1">
      {note === null ? null : (
        <p className="text-xs text-muted-foreground">{note}</p>
      )}
      <CodeBlock
        size="sm"
        className="rounded-lg border-0 bg-muted dark:bg-muted"
      >
        <CodeBlockActions>
          <CodeBlockCopyButton value={excerpt.text} label="Copy code" />
        </CodeBlockActions>
        <CodeBlockContent
          lineNumbers
          startLine={excerpt.start_line}
          // a focusable scroller is a named region, so a screen reader says what it holds
          role="region"
          aria-label={`Source of ${excerpt.path}`}
          className="max-h-80"
        >
          {excerpt.text}
        </CodeBlockContent>
      </CodeBlock>
    </div>
  )
}
