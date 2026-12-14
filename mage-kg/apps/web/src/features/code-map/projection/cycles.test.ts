import { describe, expect, it } from 'vitest'
import { nodesOnCycles } from './cycles'

const edge = (source: string, target: string) => ({ source, target })

describe('nodesOnCycles', () => {
  it('finds the nodes of every cycle of two or more', () => {
    const found = nodesOnCycles([
      edge('a', 'b'),
      edge('b', 'a'),
      edge('b', 'c'),
      edge('c', 'd'),
      edge('d', 'e'),
      edge('e', 'c'),
      edge('e', 'f'),
      edge('g', 'a'),
    ])

    expect([...found].sort()).toEqual(['a', 'b', 'c', 'd', 'e'])
  })

  it('finds no cycle in an acyclic graph', () => {
    const found = nodesOnCycles([
      edge('a', 'b'),
      edge('a', 'c'),
      edge('b', 'd'),
      edge('c', 'd'),
    ])

    expect(found.size).toBe(0)
  })

  it('leaves out a node whose only cycle is a self-loop', () => {
    const found = nodesOnCycles([edge('a', 'a'), edge('a', 'b')])

    expect(found.size).toBe(0)
  })

  // A recursive search overflows Node's stack at about 9,000 frames.
  it('finds a cycle through 30,000 nodes without overflowing the stack', () => {
    const size = 30_000
    const ring = Array.from({ length: size }, (_, index) =>
      edge(`n${index}`, `n${(index + 1) % size}`),
    )

    expect(nodesOnCycles(ring).size).toBe(size)
  })
})
