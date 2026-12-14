// The heading of the page on screen, which something that moves focus to a new page (the dialog
// that has just added a repository) can reach without searching the document for an `h1`.

let current: HTMLElement | null = null

/** A page's `h1` takes this as its `ref`: it is the page heading while it is mounted. */
export function pageHeadingRef(element: HTMLElement | null) {
  if (element === null) return
  current = element
  // A page that is replaced mounts its successor before the old one goes: only its own entry is
  // cleared.
  return () => {
    if (current === element) current = null
  }
}

export function pageHeading(): HTMLElement | null {
  return current
}
