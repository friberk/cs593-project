import { QueryClient } from '@tanstack/react-query'

// Tests never retry, so a failing request surfaces on its first attempt.
export function createTestQueryClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } })
}
