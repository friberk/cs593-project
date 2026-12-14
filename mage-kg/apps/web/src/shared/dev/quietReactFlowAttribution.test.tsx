import { render } from '@testing-library/react'
import { ReactFlow } from '@xyflow/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  isReactFlowAttributionWarning,
  quietReactFlowAttribution,
} from './quietReactFlowAttribution'

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllEnvs()
  vi.restoreAllMocks()
})

describe('quietReactFlowAttribution', () => {
  it('recognises the warning React Flow really logs when its attribution is hidden', async () => {
    // React Flow warns only in development, once, a second after it mounts.
    vi.stubEnv('NODE_ENV', 'development')
    vi.useFakeTimers()
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    // React Flow stays quiet about a pane it cannot see, and jsdom lays nothing out.
    vi.spyOn(Element.prototype, 'getBoundingClientRect').mockReturnValue(
      new DOMRect(0, 0, 800, 600),
    )

    render(
      <ReactFlow
        nodes={[]}
        edges={[]}
        proOptions={{ hideAttribution: true }}
      />,
    )
    await vi.advanceTimersByTimeAsync(1_000)

    // React Flow says other things too (jsdom has no size); only the attribution's is ours to drop.
    const logged = warn.mock.calls.filter((args) =>
      String(args[0]).includes('hiding the attribution'),
    )
    expect(logged).toHaveLength(1)
    expect(isReactFlowAttributionWarning(logged[0] ?? [])).toBe(true)
  })

  it('drops that warning and passes every other warning through', () => {
    const received: unknown[][] = []
    const target = { warn: (...args: unknown[]) => void received.push(args) }
    quietReactFlowAttribution(target)

    target.warn(
      'React Flow: It seems like you are hiding the attribution. Please only do this when you are subscribed to React Flow Pro: https://reactflow.dev/remove-attr\n%cYou can ignore this warning if you are subscribed.',
      'font-style: italic;',
    )
    target.warn('React Flow: Another warning.')
    target.warn('A warning of our own', { detail: 1 })
    target.warn(new Error('not a string'))

    expect(received.map((args) => args[0])).toEqual([
      'React Flow: Another warning.',
      'A warning of our own',
      new Error('not a string'),
    ])
  })

  it('keeps the receiver of the warning it passes on', () => {
    const calls: unknown[] = []
    const target = {
      warn(this: unknown) {
        calls.push(this)
      },
    }
    quietReactFlowAttribution(target)

    target.warn()

    expect(calls).toEqual([target])
  })
})
