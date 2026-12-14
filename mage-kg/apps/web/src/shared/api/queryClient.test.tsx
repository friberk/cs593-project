import { describe, expect, it } from 'vitest'
import { createTestQueryClient } from '@/test/queryClient'
import { createQueryClient } from './queryClient'

describe('createQueryClient', () => {
  it('retries a failed query twice by default', () => {
    expect(createQueryClient().getDefaultOptions().queries?.retry).toBe(2)
  })

  it('keeps the app retry count when an override only sets other query options', () => {
    const queries = createQueryClient({
      queries: { retryDelay: 0 },
    }).getDefaultOptions().queries
    expect(queries?.retry).toBe(2)
    expect(queries?.retryDelay).toBe(0)
  })
})

describe('createTestQueryClient', () => {
  it('never retries a failed query', () => {
    expect(createTestQueryClient().getDefaultOptions().queries?.retry).toBe(
      false,
    )
  })
})
