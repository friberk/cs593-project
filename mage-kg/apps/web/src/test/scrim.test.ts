import { describe, expect, it } from 'vitest'

const SCRIM = 'bg-black/50'

const components = import.meta.glob(['../**/*.tsx', '!../**/*.test.tsx'], {
  query: '?raw',
  import: 'default',
  eager: true,
}) as Record<string, string>

const lines = Object.entries(components).flatMap(([file, source]) =>
  source
    .split('\n')
    .map((text, index) => ({ at: `${file}:${index + 1}`, text })),
)

// The One Scrim Rule (DESIGN.md): every modal overlay dims the app the same way. A component from
// the shadcn registry arrives with its own dimming (`bg-black/80` plus a backdrop blur), so each
// one has to be normalised before it ships.
describe('the one scrim', () => {
  it('blurs nothing behind a modal overlay', () => {
    expect(Object.keys(components).length).toBeGreaterThan(20)

    const offenders = lines.filter(({ text }) => /backdrop-blur/.test(text))

    expect(offenders.map(({ at }) => at)).toEqual([])
  })

  it('dims every overlay with the same black', () => {
    const overlays = lines.filter(({ text }) => /\bbg-black\//.test(text))

    expect(overlays.length).toBeGreaterThanOrEqual(3)
    expect(
      overlays.filter(({ text }) => !text.includes(SCRIM)).map(({ at }) => at),
    ).toEqual([])
  })
})
