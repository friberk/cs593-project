import { create } from 'zustand'

/**
 * A Rescan, Stop scan, Derive models or Copy path the user asked for from a menu or the palette that did not
 * work. Their surface closes when they choose, so the failure is kept here for the shell's alerts
 * to show until it is dismissed.
 */
export type ActionFailure = {
  id: number
  repositoryId: string
  action: 'rescan' | 'stop' | 'copy' | 'derive'
  title: string
  detail: string
}

type State = {
  failures: ActionFailure[]
  /** Keeps one failure of an action per repository: a new one replaces the one before it. */
  report: (failure: Omit<ActionFailure, 'id'>) => void
  dismiss: (id: number) => void
  /** Drops the failures of every repository not in `repositoryIds` (a removed one). */
  keepOnly: (repositoryIds: ReadonlySet<string>) => void
}

let nextId = 0

export const useRepositoryActionFailures = create<State>((set) => ({
  failures: [],
  report: (failure) =>
    set((state) => ({
      failures: [
        ...state.failures.filter(
          (kept) =>
            kept.repositoryId !== failure.repositoryId ||
            kept.action !== failure.action,
        ),
        { ...failure, id: nextId++ },
      ],
    })),
  dismiss: (id) =>
    set((state) => ({
      failures: state.failures.filter((failure) => failure.id !== id),
    })),
  keepOnly: (repositoryIds) =>
    set((state) => {
      const kept = state.failures.filter((failure) =>
        repositoryIds.has(failure.repositoryId),
      )
      return kept.length === state.failures.length ? state : { failures: kept }
    }),
}))
