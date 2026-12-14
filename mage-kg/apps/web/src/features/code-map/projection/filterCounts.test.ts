import { describe, expect, it } from 'vitest'
import { filterCounts } from './filterCounts'
import { cycleLayout, dddLayout, options, srcLayout } from './fixtures'
import { project } from './project'
import type { FilterKey } from './types'

describe('filterCounts', () => {
  it("counts every filter's nodes whatever is expanded", () => {
    // the three test modules sit up to two folders deep, inside folders nothing has opened
    expect(filterCounts(srcLayout)).toMatchObject({
      tests: 3,
      kinds: { external: 2, stdlib: 1 },
    })
    expect(filterCounts(dddLayout)).toMatchObject({
      tests: 0,
      kinds: { external: 1, stdlib: 1 },
    })
  })

  it('counts the leaf modules and externals a filter covers, never the containers', () => {
    expect(filterCounts(srcLayout).kinds).toEqual({
      directory: 8,
      package: 4,
      module: 8,
      external: 2,
      stdlib: 1,
    })
  })

  it('matches what each filter hides when every node is open', () => {
    const keys: FilterKey[] = [
      'directory',
      'package',
      'module',
      'external',
      'stdlib',
    ]
    for (const input of [srcLayout, dddLayout, cycleLayout]) {
      const expanded = input.nodes.map((each) => each.id)
      const counts = filterCounts(input)

      expect(project(input, options({ expanded })).hidden.tests).toBe(
        counts.tests,
      )
      for (const key of keys) {
        const { hidden } = project(
          input,
          options({ expanded, showTests: true, hiddenKinds: [key] }),
        )
        expect(hidden.kinds[key]).toBe(counts.kinds[key])
      }
    }
  })
})
