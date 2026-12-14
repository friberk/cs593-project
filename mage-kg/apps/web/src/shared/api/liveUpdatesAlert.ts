import { create } from 'zustand'

// Whether the shell is drawing its live-updates alert (`Reconnecting…` or `Live updates stopped`)
// right now. It is client state the shell publishes and the run announcements read: an engine
// alert hides the live-updates one, and only one that was drawn has been seen by the user.
export const useLiveUpdatesAlertStore = create<{ shown: boolean }>(() => ({
  shown: false,
}))

export function setLiveUpdatesAlertShown(shown: boolean) {
  useLiveUpdatesAlertStore.setState({ shown })
}

/** True while the shell draws its live-updates alert. */
export function useLiveUpdatesAlertShown(): boolean {
  return useLiveUpdatesAlertStore((state) => state.shown)
}
