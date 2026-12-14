import { useStore } from '@xyflow/react'
import {
  ChevronDownIcon,
  ChevronRightIcon,
  FlaskConicalIcon,
  IterationCwIcon,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { formatCount } from '@/shared/format/count'
import { useLayoutStore } from '@/shared/layout/layoutStore'
import type { MapNodeKind, VisibleNode } from '../projection/types'
import { useCanvasActions } from './CanvasActions'
import { glyphOf } from './glyphs'
import {
  isTest,
  moduleCountOf,
  NAMES_FROM_ZOOM,
  NOT_REALIZED,
} from './nodeVocabulary'
import { DIMMED } from './surfaces'

// Below `NAMES_FROM_ZOOM` a module's or an outside package's name is not drawn: the node is its
// surface and its stroke. A package's or a group's name stays, and a name's accessible form never
// changes. The edge counts hide at the same zoom (`ImportEdge`).

// A boolean, so a node re-renders when the zoom crosses the threshold and not at every step of it.
const namesAreReadable = (state: { transform: [number, number, number] }) =>
  state.transform[2] >= NAMES_FROM_ZOOM

/**
 * The disclosure control: a pointer's way to open or close; the keys of the tree do the same. A
 * press on it does not pan the canvas under it (`nopan`), except while the pointer is Pan,
 * which pans wherever a drag starts: a click still opens or closes, and a drag pans.
 */
function Disclosure({ node }: { node: VisibleNode<MapNodeKind> }) {
  const { toggle } = useCanvasActions()
  const pan = useLayoutStore((state) => state.canvasMode === 'pan')
  const Chevron = node.expanded ? ChevronDownIcon : ChevronRightIcon
  return (
    <Button
      variant="ghost"
      size="icon-sm"
      tabIndex={-1}
      aria-hidden
      // `nopan`, `nodrag`: pressing a button must not pan the canvas under it, nor drag its node
      className={cn('nodrag pointer-events-auto -mr-1.5', !pan && 'nopan')}
      // a press must not give the button focus: Enter on it would toggle again, and the keys of the
      // tree belong to the node, which takes focus when it has been drawn again
      onMouseDown={(event) => event.preventDefault()}
      onClick={(event) => {
        // opening is not selecting
        event.stopPropagation()
        toggle(node.id)
      }}
      onDoubleClick={(event) => event.stopPropagation()}
    >
      <Chevron className="size-4" />
    </Button>
  )
}

/** The name's tone: a standard-library name is Graphite until hovered, test code is Graphite. */
function nameTone(node: VisibleNode<MapNodeKind>): string {
  if (node.kind === 'external' && node.languageKind === 'stdlib') {
    return 'text-graph-stdlib-foreground group-hover/node:text-foreground'
  }
  return isTest(node) ? 'text-graph-test-foreground' : 'text-foreground'
}

/**
 * The inside of a node: its kind's glyph, its name, then the marks after it in a fixed order (the
 * cycle glyph, the test glyph, the module count, the disclosure). A node is a row of the shell
 * lifted onto the canvas.
 */
export function NodeLabel({
  node,
  open = false,
  dimmed = false,
  className,
}: {
  node: VisibleNode<MapNodeKind>
  /** Drawn as the tab of an open group. */
  open?: boolean
  /** The spotlight is on a component elsewhere: the type glyph fades. The name and the marks keep
   * their colour. */
  dimmed?: boolean
  className?: string
}) {
  const Glyph = glyphOf(node, open)
  const readable = useStore(namesAreReadable)
  const bare = !readable && (node.kind === 'module' || node.kind === 'external')
  const modules = moduleCountOf(node)
  // a component no code realizes says so, in words: its dashed border is not the only mark
  const unrealized = node.component?.realized === false
  const hasMarks =
    node.inCycle ||
    node.containsCycle ||
    isTest(node) ||
    modules !== null ||
    unrealized ||
    node.expandable
  return (
    <div
      className={cn(
        'flex h-full min-w-0 flex-1 items-center gap-2 px-2',
        bare && 'invisible',
        className,
      )}
    >
      <Glyph className={cn('size-4 shrink-0', dimmed && DIMMED.glyph)} />
      <span
        className={cn(
          'min-w-0 flex-1 truncate text-left font-medium text-xs',
          nameTone(node),
        )}
      >
        {node.name}
      </span>
      {hasMarks ? (
        // One span, so the layout's width for the marks (`nodeWidth`) is the DOM's: 4px between
        // them, and 8px between them and the name, the row's own gap.
        <span className="flex shrink-0 items-center gap-1">
          {unrealized ? (
            <span className="shrink-0 text-muted-foreground text-xs">
              {NOT_REALIZED}
            </span>
          ) : null}
          {node.inCycle || node.containsCycle ? (
            <IterationCwIcon
              className={cn(
                'size-4 shrink-0',
                node.inCycle ? 'text-graph-cycle' : 'text-muted-foreground',
              )}
            />
          ) : null}
          {isTest(node) ? (
            <FlaskConicalIcon className="size-4 shrink-0 text-graph-test-foreground" />
          ) : null}
          {modules !== null ? (
            // Drawn from `data-count`, not written as text: the node's name already says `12
            // modules`, and a bare number beside the name is visible text the name does not
            // contain (WCAG 2.5.3).
            <span
              aria-hidden
              data-count={formatCount(modules)}
              className="shrink-0 font-sans text-muted-foreground text-xs tabular-nums after:content-[attr(data-count)]"
            />
          ) : null}
          {node.expandable ? <Disclosure node={node} /> : null}
        </span>
      ) : null}
    </div>
  )
}
