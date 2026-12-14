import { describe, expect, it } from 'vitest'

const RING_WITH_ALPHA = /ring-(ring|sidebar-ring|destructive)\/\d/

const components = import.meta.glob(['../**/*.tsx', '!../**/*.test.tsx'], {
  query: '?raw',
  import: 'default',
  eager: true,
}) as Record<string, string>

// A focus ring has to reach 3:1 against what it sits on (WCAG 1.4.11). Any alpha on the ring colour
// pulls it back toward the surface, so a component that arrives from the shadcn registry with
// `ring-ring/50` must be normalised before it ships.
describe('focus ring colours', () => {
  it('carry no alpha modifier in any component', () => {
    expect(Object.keys(components).length).toBeGreaterThan(20)

    const offenders = Object.entries(components).flatMap(([file, source]) =>
      source
        .split('\n')
        .flatMap((line, index) =>
          RING_WITH_ALPHA.test(line) ? [`${file}:${index + 1}`] : [],
        ),
    )

    expect(offenders).toEqual([])
  })
})
