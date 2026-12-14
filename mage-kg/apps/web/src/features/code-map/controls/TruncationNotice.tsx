import { TriangleAlertIcon } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { formatCount } from '@/shared/format/count'
import type { Level } from '../projection/types'

/** A notice that floats over the map: the popover surface, which casts the overlay shadow because
 * it lifts off the sheet (DESIGN.md › Elevation, Floating). */
export const NOTICE =
  'flex items-center gap-2 rounded-lg bg-popover py-1.5 pr-1.5 pl-2.5 text-xs text-popover-foreground shadow-md ring-1 ring-foreground/10'

// A number in the chrome is Geist with tabular figures, like the words around it: monospace is for code.
function Count({ n }: { n: number }) {
  return <span className="font-sans tabular-nums">{formatCount(n)}</span>
}

export type TruncationNoticeProps = {
  /** How many nodes the map draws, which with `truncated` is what there would be. */
  shown: number
  /** Nodes cut past the limit (`hidden.truncated`). The notice is not there while this is zero. */
  truncated: number
  level: Level
  /** `Show packages`: the way to see the rest from the Modules level. */
  onShowPackages: () => void
}

/**
 * Says the map is cut at the node limit, the one hiding the user did not choose: what is drawn, of
 * how many, and how to see the rest. What a filter or the level hides is the header menu's to say
 * (its counts and its mark), so nothing else floats over the map. It is not there when the limit
 * cuts nothing.
 */
export function TruncationNotice({
  shown,
  truncated,
  level,
  onShowPackages,
}: TruncationNoticeProps) {
  if (truncated === 0) return null
  return (
    <div role="status" className={NOTICE}>
      <TriangleAlertIcon className="size-3.5 shrink-0 text-warning" />
      <p>
        Showing <Count n={shown} /> of <Count n={shown + truncated} /> nodes.
        Close packages or switch to Packages to see the rest.
      </p>
      {level === 'module' ? (
        <Button variant="ghost" size="sm" onClick={onShowPackages}>
          Show packages
        </Button>
      ) : null}
    </div>
  )
}
