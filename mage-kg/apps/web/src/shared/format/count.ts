// Counts as the UI's English copy writes them. The grouping is fixed rather than the reader's
// locale: a count sits inside an English sentence, and "5.310 files" in one reads as 5.31.

const counts = new Intl.NumberFormat('en-US')
const plurals = new Intl.PluralRules('en-US')

/** An exact count, grouped in thousands: `5,310`. */
export function formatCount(n: number): string {
  return counts.format(n)
}

/**
 * A count with its noun, the plural form chosen by `Intl.PluralRules`: `1 run`, `3 runs`. The count
 * and the noun are joined by a non-breaking space, so a line never breaks between them.
 */
export function pluralize(count: number, one: string, other: string): string {
  return `${formatCount(count)} ${plurals.select(count) === 'one' ? one : other}`
}
