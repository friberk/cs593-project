import { describe, expect, it } from 'vitest'
import { DEFAULT_LAYERS } from '@/features/code-map/layers'
import {
  componentNodeId,
  UNMAPPED_NODE_ID,
} from '@/features/code-map/projection/structural'
import { cardSelectionOf, runNodeId, selectionDrawn } from './cardSelection'

describe('the card’s selection', () => {
  it('reads a code node’s id as a code selection', () => {
    expect(cardSelectionOf('py:mod:shop.cart')).toEqual({
      kind: 'code',
      id: 'py:mod:shop.cart',
    })
    expect(cardSelectionOf('dir:src')).toEqual({ kind: 'code', id: 'dir:src' })
  })

  it('reads a component’s node id as the component, by its own id', () => {
    expect(cardSelectionOf(componentNodeId('modules.catalog'))).toEqual({
      kind: 'component',
      id: 'modules.catalog',
    })
  })

  it('keeps a component id that holds colons whole', () => {
    expect(cardSelectionOf(componentNodeId('a:b:c'))).toEqual({
      kind: 'component',
      id: 'a:b:c',
    })
  })

  it('reads Not in the model as its own selection', () => {
    expect(cardSelectionOf(UNMAPPED_NODE_ID)).toEqual({ kind: 'unmapped' })
  })

  it('reads a run’s node id as the run record, by its own id', () => {
    expect(cardSelectionOf(runNodeId('run_01jb'))).toEqual({
      kind: 'run',
      runId: 'run_01jb',
    })
    expect(cardSelectionOf('model:run:run_01jb')).toEqual({
      kind: 'run',
      runId: 'run_01jb',
    })
  })

  it('gives a run an id no code node and no component can have', () => {
    expect(runNodeId('x').startsWith('model:')).toBe(true)
    expect(cardSelectionOf(runNodeId('component:x'))).toEqual({
      kind: 'run',
      runId: 'component:x',
    })
  })
})

describe('whether the card has a node on the map to describe', () => {
  const code = { kind: 'code', id: 'py:mod:a' } as const
  const component = { kind: 'component', id: 'a' } as const
  const unmapped = { kind: 'unmapped' } as const
  const layers = (given: Partial<typeof DEFAULT_LAYERS>) => ({
    ...DEFAULT_LAYERS,
    ...given,
  })

  it('describes a code node while Code is on, whatever the model', () => {
    expect(selectionDrawn(code, layers({}), false)).toBe(true)
    expect(selectionDrawn(code, layers({}), true)).toBe(true)
    expect(selectionDrawn(code, layers({ structural: false }), true)).toBe(true)
  })

  it('does not describe a code node while Code is off', () => {
    expect(selectionDrawn(code, layers({ code: false }), true)).toBe(false)
  })

  it('describes a component, and Not in the model, while the model is drawn, Code on or off', () => {
    for (const selection of [component, unmapped]) {
      expect(selectionDrawn(selection, layers({}), true)).toBe(true)
      expect(selectionDrawn(selection, layers({ code: false }), true)).toBe(
        true,
      )
    }
  })

  it('describes a run whatever is shown: it is no node of the map', () => {
    const run = { kind: 'run', runId: 'run_1' } as const
    expect(selectionDrawn(run, layers({}), false)).toBe(true)
    expect(selectionDrawn(run, layers({ code: false }), false)).toBe(true)
    expect(
      selectionDrawn(run, layers({ code: false, structural: false }), true),
    ).toBe(true)
  })

  it('does not describe a component while the structural layer is off, or with no model', () => {
    for (const selection of [component, unmapped]) {
      expect(
        selectionDrawn(selection, layers({ structural: false }), true),
      ).toBe(false)
      expect(selectionDrawn(selection, layers({}), false)).toBe(false)
    }
  })
})
