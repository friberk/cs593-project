import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

const css = readFileSync(
  fileURLToPath(new URL('./src/index.css', import.meta.url)),
  'utf8',
)

// The graph vocabulary's tokens (apps/web/DESIGN.md, "Graph vocabulary"). Colours are registered for
// Tailwind as `--color-graph-*`; `--graph-dimmed` is an opacity, so it is not.
const COLOUR_TOKENS = [
  'canvas',
  'canvas-dot',
  'node',
  'node-border',
  'node-hover',
  'folder',
  'external',
  'external-hover',
  'stdlib-foreground',
  'test-foreground',
  'group',
  'group-border',
  'group-label',
  'edge',
  'edge-active',
  'cycle',
  'selected',
  'focus',
  // the structural model's: a component's outline, its border and its label, and the relation
  // arrows between components (Phase 5A)
  'component',
  'component-border',
  'component-label',
  'relation',
]

const COMPONENT_TOKENS = [
  'component',
  'component-border',
  'component-label',
  'relation',
].map((name) => `graph-${name}`)

/** The declarations of the first top-level rule with this selector. */
function ruleBody(selector: string): string {
  const start = css.indexOf(`\n${selector} {`)
  if (start === -1) throw new Error(`index.css has no ${selector} rule`)
  const open = css.indexOf('{', start)
  return css.slice(open + 1, css.indexOf('\n}', open))
}

// --- Contrast, from the theme's own values -------------------------------------------------------
// Every neutral here is `oklch(L 0 0)`, so its relative luminance is L cubed (the Zero Chroma Rule
// makes this exact); a colour with an alpha is composited over the canvas in sRGB, as the browser
// does. A value that is not a zero-chroma `oklch()` is not computed: the test says so.

type Theme = 'light' | 'dark'

const declarations = (theme: Theme) =>
  ruleBody(theme === 'light' ? ':root' : '.dark')

/** What `--name` is in a theme, following `var(--other)` through the theme and then `:root`. */
function tokenValue(theme: Theme, name: string): string {
  for (const body of theme === 'light'
    ? [declarations('light')]
    : [declarations('dark'), declarations('light')]) {
    const found = new RegExp(`--${name}:\\s*([^;]+);`).exec(body)
    if (found === null) continue
    const value = (found[1] as string).trim()
    const alias = /^var\(--([a-z0-9-]+)\)$/.exec(value)
    return alias === null ? value : tokenValue(theme, alias[1] as string)
  }
  throw new Error(`--${name} is not declared for the ${theme} theme`)
}

type Colour = { luminance: number; alpha: number }

function colourOf(theme: Theme, name: string): Colour {
  const value = tokenValue(theme, name)
  const parsed = /^oklch\(([\d.]+) 0 0(?: \/ ([\d.]+)%)?\)$/.exec(value)
  if (parsed === null)
    throw new Error(`--${name} is ${value}: not oklch(L 0 0)`)
  const lightness = Number(parsed[1])
  return {
    luminance: lightness ** 3,
    alpha: parsed[2] === undefined ? 1 : Number(parsed[2]) / 100,
  }
}

const encode = (linear: number) =>
  linear <= 0.0031308 ? 12.92 * linear : 1.055 * linear ** (1 / 2.4) - 0.055
const decode = (gamma: number) =>
  gamma <= 0.04045 ? gamma / 12.92 : ((gamma + 0.055) / 1.055) ** 2.4

/** The luminance of a colour laid over a ground, in sRGB. */
function over(colour: Colour, ground: Colour): Colour {
  const mixed =
    colour.alpha * encode(colour.luminance) +
    (1 - colour.alpha) * encode(ground.luminance)
  return { luminance: decode(mixed), alpha: 1 }
}

function contrast(a: Colour, b: Colour): number {
  const [light, dark] = [a.luminance, b.luminance].sort((x, y) => y - x)
  return ((light as number) + 0.05) / ((dark as number) + 0.05)
}

/** A token seen on the canvas: laid over `--graph-canvas`, then each fill laid over the last. */
const onCanvas = (theme: Theme, ...names: string[]): Colour =>
  names.reduce(
    (ground, name) => over(colourOf(theme, name), ground),
    over(colourOf(theme, 'graph-canvas'), { luminance: 1, alpha: 1 }),
  )

describe('the component tokens', () => {
  it('the component tokens exist in light and dark and the label meets 4.5:1 on its surface', () => {
    for (const theme of ['light', 'dark'] as const) {
      for (const name of COMPONENT_TOKENS) {
        expect(
          declarations(theme),
          `--${name} is declared for the ${theme} theme`,
        ).toContain(`--${name}:`)
      }
      // the label's surface is opaque (the tab of an outline, whatever is behind it), so the name
      // in ink and the Graphite of the count and of Not realized in the code read on it
      const surface = colourOf(theme, 'graph-component-label')
      expect(surface.alpha).toBe(1)
      expect(
        contrast(colourOf(theme, 'foreground'), surface),
        `ink on the ${theme} label`,
      ).toBeGreaterThanOrEqual(4.5)
      expect(
        contrast(colourOf(theme, 'muted-foreground'), surface),
        `Graphite on the ${theme} label`,
      ).toBeGreaterThanOrEqual(4.5)
    }
  })

  it('draw an outline and an arrow that stand out from what is behind them', () => {
    for (const theme of ['light', 'dark'] as const) {
      const canvas = onCanvas(theme)
      const filled = onCanvas(theme, 'graph-component')
      // a boundary and an arrow are non-text marks: 3:1 on the canvas and on the outline's fill
      for (const name of ['graph-component-border', 'graph-relation']) {
        const mark = colourOf(theme, name)
        expect(
          contrast(mark, canvas),
          `${name} on the ${theme} canvas`,
        ).toBeGreaterThanOrEqual(3)
        expect(
          contrast(mark, filled),
          `${name} on the ${theme} fill`,
        ).toBeGreaterThanOrEqual(3)
      }
      // and a relation is the heavier line: stronger than an import's
      expect(
        contrast(colourOf(theme, 'graph-relation'), canvas),
      ).toBeGreaterThan(contrast(colourOf(theme, 'graph-edge'), canvas))
    }
  })

  it('keep a node’s text legible when its surface and border are dimmed to --graph-dimmed', () => {
    // dimming mixes a surface toward the canvas: the text on it never has less than the text on
    // the canvas itself
    for (const theme of ['light', 'dark'] as const) {
      const canvas = onCanvas(theme)
      for (const text of ['foreground', 'muted-foreground']) {
        expect(
          contrast(colourOf(theme, text), canvas),
          `${text} on the ${theme} canvas`,
        ).toBeGreaterThanOrEqual(4.5)
      }
    }
  })

  it('give --graph-dimmed as a percentage, which the colours are mixed with', () => {
    // `color-mix(… var(--graph-dimmed), transparent)` takes a percentage, not a number
    expect(declarations('light')).toMatch(/--graph-dimmed:\s*\d+%;/)
    expect(declarations('dark')).toMatch(/--graph-dimmed:\s*\d+%;/)
  })
})

describe('graph tokens', () => {
  it('are declared for the light theme', () => {
    const light = ruleBody(':root')
    const missing = COLOUR_TOKENS.filter(
      (name) => !light.includes(`--graph-${name}:`),
    )
    expect(missing).toEqual([])
    expect(light).toContain('--graph-dimmed:')
  })

  it('are declared for the dark theme', () => {
    const dark = ruleBody('.dark')
    const missing = COLOUR_TOKENS.filter(
      (name) => !dark.includes(`--graph-${name}:`),
    )
    expect(missing).toEqual([])
    expect(dark).toContain('--graph-dimmed:')
  })

  it('are registered as Tailwind colours', () => {
    const registered = css.slice(
      css.indexOf('@theme inline'),
      css.indexOf('\n}', css.indexOf('@theme inline')),
    )
    const missing = COLOUR_TOKENS.filter(
      (name) =>
        !registered.includes(`--color-graph-${name}: var(--graph-${name});`),
    )
    expect(missing).toEqual([])
  })

  it('hold no hex colour', () => {
    const graphLines = css
      .split('\n')
      .filter((line) => /--(graph|xy)-/.test(line))
    expect(graphLines.length).toBeGreaterThan(COLOUR_TOKENS.length)
    expect(graphLines.filter((line) => /#[0-9a-f]{3,8}\b/i.test(line))).toEqual(
      [],
    )
  })

  it('point React Flow at the tokens, whatever its colour mode', () => {
    const light = ruleBody(':root')
    expect(light).toContain('--xy-edge-stroke: var(--graph-edge);')
    expect(light).toContain('--xy-background-color: var(--graph-canvas);')
    expect(light).toContain(
      '--xy-background-pattern-color: var(--graph-canvas-dot);',
    )
  })

  it('hold no minimap token: the minimap is ReUI’s, drawn from card, muted and muted-foreground', () => {
    expect(css).not.toMatch(/graph-minimap|xy-minimap/)
  })

  it('import the React Flow stylesheet once', () => {
    expect(css.match(/@xyflow\/react\/dist\/style\.css/g)).toHaveLength(1)
  })
})

// The code map's nodes move with the ease the view's own pans use (d3's cubic in-out). The class
// that says so, `ease-view`, resolves only if the theme defines it, and defining it once keeps the
// curve out of every class that wants it.
describe('the view’s ease', () => {
  it('is a theme token holding the curve the view’s pans use', () => {
    expect(css).toMatch(
      /--ease-view:\s*cubic-bezier\(\s*0\.645,\s*0\.045,\s*0\.355,\s*1\s*\)/,
    )
  })
})
