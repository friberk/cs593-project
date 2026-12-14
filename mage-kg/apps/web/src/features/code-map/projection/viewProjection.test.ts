import { describe, expect, it } from 'vitest'
import { DEFAULT_LAYERS } from '../layers'
import type { RepositoryView } from '../persistence/types'
import { srcLayout } from './fixtures'
import { initialExpanded } from './project'
import { expandedFor, projectionOptions, seedExpanded } from './viewProjection'

const view = (change: Partial<RepositoryView> = {}): RepositoryView => ({
  expanded: new Set(),
  seeded: false,
  showTests: false,
  hiddenKinds: new Set(),
  layers: DEFAULT_LAYERS,
  ...change,
})

describe('seedExpanded', () => {
  it('opens the first view on top of what the user had already opened', () => {
    expect(
      seedExpanded(
        new Set(['dir:src', 'py:pkg:shop']),
        new Set(['py:pkg:api']),
      ),
    ).toEqual(new Set(['dir:src', 'py:pkg:shop', 'py:pkg:api']))
  })

  it('keeps what was opened, whatever the first view says', () => {
    expect(seedExpanded(new Set(), new Set(['py:pkg:api']))).toEqual(
      new Set(['py:pkg:api']),
    )
  })
})

describe('expandedFor', () => {
  it('is what the user left open, once the first view has been applied', () => {
    const open = new Set(['py:pkg:api'])

    expect(expandedFor(view({ seeded: true, expanded: open }), srcLayout)).toBe(
      open,
    )
  })

  it('is what the first view will open, on top of what is open, before it is applied', () => {
    expect(
      expandedFor(view({ expanded: new Set(['py:pkg:api']) }), srcLayout),
    ).toEqual(seedExpanded(initialExpanded(srcLayout), new Set(['py:pkg:api'])))
  })
})

describe('projectionOptions', () => {
  it('names the view and the level the projection takes', () => {
    const hidden = new Set(['stdlib' as const])
    const expanded = new Set(['dir:src'])

    expect(
      projectionOptions(
        { expanded, showTests: true, hiddenKinds: hidden },
        'package',
      ),
    ).toEqual({
      expanded,
      showTests: true,
      level: 'package',
      hiddenKinds: hidden,
    })
  })

  it('carries the node limit only when there is one', () => {
    const base = { expanded: new Set<string>(), showTests: false }
    const hiddenKinds = new Set<'stdlib'>()

    expect(
      projectionOptions({ ...base, hiddenKinds }, 'module'),
    ).not.toHaveProperty('maxNodes')
    expect(
      projectionOptions({ ...base, hiddenKinds }, 'module', 6),
    ).toHaveProperty('maxNodes', 6)
  })
})
