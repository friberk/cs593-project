import type { SkipOut } from '@/shared/api/generated/model'
import {
  skipDetail,
  skipKindWord,
  skipsSentence,
} from '@/shared/format/version'

// The skips listed under the sentence; the rest are counted.
const SKIPS_LISTED = 8

/**
 * What a version left out: the sentence by kind, then each path as the engine stored it (a name
 * is never normalised) with its kind, and how many more there are. The content of a tooltip.
 */
export function SkipsBreakdown({ skipped }: { skipped: readonly SkipOut[] }) {
  return (
    <div className="flex flex-col gap-0.5">
      <p>{skipsSentence(skipped)}</p>
      <ul className="font-mono break-all text-background/70">
        {skipped.slice(0, SKIPS_LISTED).map((entry) => (
          <li key={`${entry.kind}:${entry.path}`} className="flex gap-2">
            {/* The kind first, in the tooltip's own text, so the paths below it read as a list. */}
            <span className="shrink-0 font-sans text-background">
              {skipKindWord(entry.kind)}
            </span>{' '}
            <span>{skipDetail(entry)}</span>
          </li>
        ))}
      </ul>
      {skipped.length > SKIPS_LISTED ? (
        <p className="text-background/70">
          {`and ${skipped.length - SKIPS_LISTED} more`}
        </p>
      ) : null}
    </div>
  )
}
