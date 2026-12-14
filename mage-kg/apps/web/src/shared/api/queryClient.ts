import { type DefaultOptions, QueryClient } from '@tanstack/react-query'

// The app retries a failed query twice, with TanStack's default exponential retryDelay.
const appQueries: NonNullable<DefaultOptions['queries']> = { retry: 2 }

export function createQueryClient(overrides?: DefaultOptions) {
  return new QueryClient({
    defaultOptions: {
      ...overrides,
      queries: { ...appQueries, ...overrides?.queries },
    },
  })
}
