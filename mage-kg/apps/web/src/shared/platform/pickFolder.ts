import { open } from '@tauri-apps/plugin-dialog'

/**
 * Opens the operating system's folder panel (desktop only) and resolves with the chosen folder,
 * or `null` when the user cancels.
 */
export function pickFolder(): Promise<string | null> {
  return open({ directory: true, multiple: false })
}
