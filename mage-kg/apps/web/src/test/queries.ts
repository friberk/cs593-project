/**
 * An `ignore` selector for *ByText queries that skips screen-reader-only copy (plus Testing
 * Library's defaults), so a query finds the visible text, such as an open tooltip, and not the
 * sr-only description that repeats it.
 */
export const VISUALLY_HIDDEN = '.sr-only, script, style'
