import type { QueryClient } from '@tanstack/react-query'
import { waitFor } from '@testing-library/react'
import { expect } from 'vitest'
import { useEventStreamStore } from '@/shared/api/useEventStream'

/**
 * Waits until the page has stopped changing by itself. Every `renderApp` page opens
 * `/api/events`, and the stream asks again for the repositories and runs on connect, so what a
 * test sees first may be replaced by that second answer. Wait for it, then act.
 */
export async function settled(queryClient: QueryClient) {
  await waitFor(() =>
    expect(useEventStreamStore.getState().status).toBe('connected'),
  )
  await waitFor(() => expect(queryClient.isFetching()).toBe(0))
}
