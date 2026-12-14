// Base UI renders every dialog, sheet, alert dialog and popover as role="dialog" or "alertdialog",
// and sets no aria-modal. What marks a popup modal is that it makes the page behind it inert
// (aria-hidden plus data-base-ui-inert); a popover only tags the page with data-base-ui-inert.
// Reading the DOM means a new modal needs no registration here.
//
// A popup that is closing stays mounted while its exit animation plays, marked data-closed and
// data-ending-style. It no longer counts: Mod+K must not be dead for the length of an animation.
const OPEN = ':not([data-closed], [data-ending-style])'
const DIALOG = `:is([role="dialog"], [role="alertdialog"])${OPEN}`
const DECLARED_MODAL = `:is([role="alertdialog"], [role="dialog"][aria-modal="true"])${OPEN}`
const PAGE_MADE_INERT = '[data-base-ui-inert][aria-hidden="true"]'

/**
 * Whether a modal popup (a dialog, sheet or alert dialog) is open under `root`.
 *
 * The two halves of the second check are not tied to one popup: the inert page belongs to
 * whichever modal made it, and nothing in the DOM names that modal. That is acceptable today
 * because the inert marking only exists while a modal is open or exiting, and an exiting one is
 * skipped above, so the two can disagree only for a popover opened during an exit animation.
 */
export function hasOpenModal(root: ParentNode = document): boolean {
  if (root.querySelector(DECLARED_MODAL)) return true
  return (
    root.querySelector(DIALOG) !== null &&
    root.querySelector(PAGE_MADE_INERT) !== null
  )
}
