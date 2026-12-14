import { describe, expect, it } from 'vitest'
import { at, group, inputOf, last, leaf, sizeOf } from './layout.fixtures'
import { createSyncLayout } from './syncLayout'

describe('createSyncLayout', () => {
  const nodes = [group('g'), leaf('a', 'g'), leaf('b', 'g'), leaf('c')]

  it('the sync layout is deterministic and honours previous positions', async () => {
    const engine = createSyncLayout()
    const first = await engine.layout(inputOf(nodes))
    expect(await engine.layout(inputOf(nodes))).toEqual(first)

    // a node is added and another removed: what stays is where it was
    const next = await engine.layout(
      inputOf([...nodes.filter((node) => node.id !== 'b'), leaf('d')], first),
    )
    for (const id of ['g', 'a', 'c'])
      expect(at(next, id)).toEqual(at(first, id))
  })

  it('stacks the nodes of a frame top to bottom, a group’s below its label', async () => {
    const result = await createSyncLayout().layout(inputOf(nodes))
    expect(at(result, 'g')).toEqual({ x: 0, y: 0 })
    expect(at(result, 'a')).toEqual({ x: 12, y: 32 })
    expect(at(result, 'b')).toEqual({ x: 12, y: 96 })
    expect(sizeOf(result, 'g')).toEqual({ width: 124, height: 148 })
    // below the group, 24 px clear of it
    expect(at(result, 'c')).toEqual({ x: 0, y: 172 })
  })

  it('stacks every node marked last below the rest, whatever order they came in', async () => {
    const result = await createSyncLayout().layout(
      inputOf([
        last('x'),
        group('g'),
        leaf('a', 'g'),
        leaf('b'),
        last('y'),
        leaf('c', 'g'),
      ]),
    )

    const lowestOfTheRest = Math.max(
      ...['g', 'b'].map((id) => at(result, id).y + sizeOf(result, id).height),
    )
    for (const id of ['x', 'y']) {
      expect(at(result, id).y).toBeGreaterThanOrEqual(lowestOfTheRest)
    }
    // in the order they came in, 24 px clear of each other
    expect(at(result, 'y').y).toBe(at(result, 'x').y + 40 + 24)
  })

  it('does nothing when disposed', () => {
    expect(() => createSyncLayout().dispose()).not.toThrow()
  })
})
