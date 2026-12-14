import { Tooltip as TooltipPrimitive } from '@base-ui/react/tooltip'
import { Tooltip, TooltipContent } from '@/components/ui/tooltip'
import { formatCount } from '@/shared/format/count'
import type { MapNodeKind, VisibleNode } from '../projection/types'
import {
  holdings,
  isTest,
  kindWord,
  moduleCountOf,
  NOT_REALIZED,
} from './nodeVocabulary'

/**
 * One tooltip for the whole canvas, shared by every node: a node is its trigger (hover and keyboard
 * focus), and the node under the pointer or the focus is its payload. A tooltip per node would be
 * up to 1,500 of them.
 */
export const nodeTooltip =
  TooltipPrimitive.createHandle<VisibleNode<MapNodeKind>>()

// Arrowing through the tree must not flash a tooltip per node; the shell's own tooltips have no
// delay, since they sit on controls the pointer rests on.
export const NODE_TOOLTIP_DELAY = 400

/** What a node holds, zeros left out: `12 modules · 48 classes · 210 functions`. */
function Holds({ node }: { node: VisibleNode<MapNodeKind> }) {
  // a component whose only code is its package file holds that one module, as its name says
  const modules = moduleCountOf(node) ?? node.counts.modules
  const parts = holdings({ ...node.counts, modules })
  if (parts.length === 0) return null
  return (
    <p>
      {parts.map(({ n, noun }, index) => (
        <span key={noun}>
          {index === 0 ? null : ' · '}
          <span>
            <span className="font-sans tabular-nums">{formatCount(n)}</span>{' '}
            {noun}
          </span>
        </span>
      ))}
    </p>
  )
}

/** The tooltip itself: rendered once, beside whichever node is its trigger. It never holds an
 * action. */
export function NodeTooltip() {
  return (
    <Tooltip handle={nodeTooltip}>
      {({ payload }) =>
        payload === undefined ? null : (
          <TooltipContent
            side="right"
            className="max-w-xs flex-col items-start gap-1"
          >
            <p className="font-medium">{kindWord(payload)}</p>
            <p className="break-all font-mono">
              {payload.path ?? payload.name}
            </p>
            <Holds node={payload} />
            {payload.component?.realized === false ? (
              <p>{NOT_REALIZED}</p>
            ) : null}
            {payload.inCycle ? <p>In an import cycle</p> : null}
            {!payload.inCycle && payload.containsCycle ? (
              <p>Contains an import cycle</p>
            ) : null}
            {isTest(payload) ? <p>Test code</p> : null}
          </TooltipContent>
        )
      }
    </Tooltip>
  )
}
