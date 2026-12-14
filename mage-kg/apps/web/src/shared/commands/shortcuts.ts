import type { Shortcut } from './registry'

/**
 * Shortcuts that code under `shared/` needs to name. The sidebar binds this one itself, so the
 * command registry in `app/` and the shell header's hint both read it from here.
 */
export const SIDEBAR_TOGGLE_SHORTCUT: Shortcut = { key: 'b', mod: true }
