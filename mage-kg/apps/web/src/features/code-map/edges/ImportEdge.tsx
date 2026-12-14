import {
  BaseEdge,
  EdgeLabelRenderer,
  type EdgeProps,
  useInternalNode,
  useStore,
} from '@xyflow/react'
import { Badge } from '@/components/ui/badge'
import { cn } from '@/lib/utils'
import { formatCount } from '@/shared/format/count'
import type { ImportFlowEdge } from '../codeMapFlow'
import { NAMES_FROM_ZOOM } from '../nodes/nodeVocabulary'
import { importPath, labelTransform } from './importPath'

// What an import swinging out to the side keeps between itself and the nodes it passes.
const MARGIN = 24

// The count labels are drawn from the zoom the names are (below it they are specks). A boolean, so
// an edge re-renders when the zoom crosses the threshold and not at every step of it.
const countsAreReadable = (state: { transform: [number, number, number] }) =>
  state.transform[2] >= NAMES_FROM_ZOOM

/**
 * One edge for all the imports from one node to another, drawn as ReUI draws its flow edges: a 1px
 * right-angle path with rounded corners and a small closed arrowhead at the imported end, dashed
 * when every one of them is type-only, and, when it stands for two or more, their count in a small
 * bordered badge at its middle, ReUI's (12px medium Geist in ink, 6px radius, on an opaque Card, so
 * a line never runs through a number). An edge is decoration for the eye (the details card lists
 * what each node imports), so nothing here takes focus or a click.
 *
 * A relation of the structural model, between two components, is the same edge made heavier: 2px,
 * in `--graph-relation`, with an arrowhead twice the size, and its count always shown, a count of 0
 * or 1 included, since the count is the relation's whole claim. Dashed when every import behind it
 * is type-only, as an import's is, and when no import is left (a count of 0), so it does not read
 * as a live dependency. While the spotlight is on a component elsewhere an edge fades
 * (`--graph-dimmed`), its count, which is text, as it was.
 */
export function ImportEdge({
  id,
  source,
  target,
  sourceX,
  sourceY,
  sourcePosition,
  targetX,
  targetY,
  targetPosition,
  markerEnd,
  data,
}: EdgeProps<ImportFlowEdge>) {
  const sourceNode = useInternalNode(source)
  const targetNode = useInternalNode(target)
  const sourceWidth = sourceNode?.measured.width ?? 0
  const targetWidth = targetNode?.measured.width ?? 0
  // React Flow draws an edge between nodes that are inside a group on the nodes' layer, above the
  // group's fill. Counts are drawn on a layer of their own, which that edge would cover, so a count
  // rides on its edge's layer: above its line, and below the nodes drawn after it.
  const layer = Math.max(
    sourceNode?.parentId ? sourceNode.internals.z : 0,
    targetNode?.parentId ? targetNode.internals.z : 0,
  )
  // the two imports between a pair take opposite sides
  const side = source < target ? 1 : -1
  const { path, labelX, labelY } = importPath({
    sourceX,
    sourceY,
    sourcePosition,
    targetX,
    targetY,
    targetPosition,
    // half the wider node, and a margin, so a swing passes outside both
    clearance: Math.max(sourceWidth, targetWidth) / 2 + MARGIN,
    side,
  })
  const countsAreShown = useStore(countsAreReadable)
  const active = data?.active ?? false
  const relation = data?.kind === 'relation'
  const dimmed = data?.dimmed ?? false
  const count = data?.count ?? 1
  // type-only imports are dashed; so is a relation with no import left on the shown tree, which
  // would otherwise read as a live dependency (it matches the dashed, unrealized component)
  const dashed = data?.typeOnly === true || (relation && count === 0)
  return (
    <>
      <BaseEdge
        id={id}
        path={path}
        markerEnd={markerEnd}
        interactionWidth={0}
        strokeDasharray={dashed ? '5 5' : undefined}
        className={cn(
          relation && 'stroke-2',
          active
            ? 'stroke-graph-edge-active'
            : relation
              ? dimmed
                ? 'stroke-graph-relation/(--graph-dimmed)'
                : 'stroke-graph-relation'
              : dimmed && 'stroke-graph-edge/(--graph-dimmed)',
        )}
      />
      {(relation || count > 1) && countsAreShown ? (
        <EdgeLabelRenderer>
          <Badge
            variant="outline"
            className="absolute h-auto rounded-sm bg-card px-1.25 py-0.5 font-sans text-xs font-medium text-foreground tabular-nums dark:bg-card"
            style={{
              // a relation between two outlines is often as short as the gap between them, and two
              // opposing ones have middles a lane apart: its count sits beside its line, on the side
              // of its direction, so neither the line, its head nor the other count is hidden
              transform: relation
                ? labelTransform({ labelX, labelY, side })
                : `translate(-50%, -50%) translate(${labelX}px, ${labelY}px)`,
              zIndex: layer,
            }}
          >
            {formatCount(count)}
          </Badge>
        </EdgeLabelRenderer>
      ) : null}
    </>
  )
}
