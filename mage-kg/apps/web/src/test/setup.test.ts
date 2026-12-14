import { describe, expect, it, vi } from 'vitest'
import { useCodeMapStore } from '@/features/code-map/useCodeMapStore'
import { useEventStreamStore } from '@/shared/api/useEventStream'

// These run in order: the first leaves state behind, the second proves the shared setup removed it.
describe('test setup', () => {
  it('lets a test write to localStorage', () => {
    localStorage.setItem('mage-layout', '{"state":{}}')
    expect(localStorage.getItem('mage-layout')).not.toBeNull()
  })

  it('starts the next test with empty localStorage', () => {
    expect(localStorage.length).toBe(0)
  })

  it('lets a test set the event stream status', () => {
    useEventStreamStore.setState({ status: 'offline' })
    expect(useEventStreamStore.getState().status).toBe('offline')
  })

  it('starts the next test with the event stream status it has before a connection', () => {
    expect(useEventStreamStore.getState().status).toBe('reconnecting')
  })

  it('lets a test open a package on a code map and save its layout', () => {
    useCodeMapStore.getState().toggle('repo', 'py:pkg:shop')
    useCodeMapStore.getState().saveLayout('repo', 'code', new Map(), {
      sizes: new Map(),
      parents: new Map(),
      expansions: new Map(),
    })
    expect(useCodeMapStore.getState().views.repo?.expanded.size).toBe(1)
    expect(useCodeMapStore.getState().layouts.repo).toBeDefined()
  })

  it('starts the next test with every code map as a first visit', () => {
    expect(useCodeMapStore.getState().views).toEqual({})
    expect(useCodeMapStore.getState().layouts).toEqual({})
  })

  describe('waiting for a condition', () => {
    // a condition that comes true a moment after `ms` (vitest's wait runs on the real clock)
    const afterMs = (ms: number) => {
      let reached = false
      setTimeout(() => {
        reached = true
      }, ms)
      return () => expect(reached).toBe(true)
    }

    it('vi.waitFor waits as long as Testing Library’s waitFor, 5 s, not its own 1 s', async () => {
      await vi.waitFor(afterMs(1_200))
    })

    it('vi.waitFor still fails at a timeout the test gives it', async () => {
      await expect(
        vi.waitFor(afterMs(1_000), { timeout: 200 }),
      ).rejects.toThrow()
    })
  })
})
