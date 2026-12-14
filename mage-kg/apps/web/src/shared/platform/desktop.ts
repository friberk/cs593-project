import { isTauri } from '@tauri-apps/api/core'

// MAGE draws its own title bar inside the desktop window (the macOS traffic lights float over the
// shell). Everything here is inert in a browser.

/**
 * The corner of the window the macOS traffic lights own, in CSS px. The lights sit at x 15-77 and
 * y 16-32 (the shell places them at 16, 26); this adds breathing room past the zoom button and
 * spans the 48 px header strip. No control may sit inside it. The `desktop:` paddings in
 * `AppSidebar` and `ShellHeader` clear it in whole spacing steps, and `e2e/desktop-chrome.spec.ts`
 * fails if one stops doing so.
 */
export const TRAFFIC_LIGHT_KEEP_OUT = { width: 88, height: 48 } as const

export function isDesktop(): boolean {
  return isTauri()
}

/** Tags the root so `desktop:` utilities apply. Call before the first render. */
export function markDesktop(root: HTMLElement): void {
  if (isDesktop()) root.setAttribute('data-desktop', '')
}

/**
 * Props that make an element drag the window. `deep` extends the region to its descendants, and
 * buttons inside it stay clickable. Spread them on the header strips only.
 */
export function dragRegion(): { 'data-tauri-drag-region'?: 'deep' } {
  return isDesktop() ? { 'data-tauri-drag-region': 'deep' } : {}
}
