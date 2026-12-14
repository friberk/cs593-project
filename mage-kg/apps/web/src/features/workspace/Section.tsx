import { type ReactNode, useId } from 'react'

/**
 * A section of the tab: a hairline, its label and a count, then its rows. A section whose one
 * row says all there is to say (`Source`) is named for assistive technology but has no heading
 * drawn over it (`heading={false}`).
 */
export function Section({
  label,
  count,
  heading = true,
  children,
}: {
  label: string
  count?: number
  heading?: boolean
  children: ReactNode
}) {
  const id = useId()
  return (
    <section
      {...(heading ? { 'aria-labelledby': id } : { 'aria-label': label })}
      className="flex flex-col gap-1 border-t p-3"
    >
      {heading ? (
        <div className="flex items-baseline justify-between gap-2">
          <h3 id={id} className="text-xs font-medium">
            {label}
          </h3>
          {count === undefined ? null : (
            <span className="font-sans text-xs text-muted-foreground tabular-nums">
              {count}
            </span>
          )}
        </div>
      ) : null}
      {children}
    </section>
  )
}
