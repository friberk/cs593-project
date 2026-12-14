import { describe, expect, it } from 'vitest'
import { DEFAULT_LAYERS, type Layers } from '../layers'
import { anchorLayout } from '../layout/anchorLayout'
import {
  freshOf,
  group,
  inputOf,
  leaf,
  pinsOf,
  previousOf,
  sizeOf,
} from '../layout/layout.fixtures'
import type { LayoutMemory } from '../layout/types'
import type { SavedGrouping, SavedView } from './types'
import {
  type CodeMapViewV1,
  decodeView,
  encodeView,
  fitDocument,
  VIEW_DOCUMENT_MARGIN_BYTES,
  VIEW_DOCUMENT_MAX_BYTES,
} from './viewDocument'

/** What the engine stores and serves back: the document as JSON text, read again. */
const throughTheEngine = (document: CodeMapViewV1): unknown =>
  JSON.parse(JSON.stringify(document))

const bytesOf = (document: unknown) =>
  new TextEncoder().encode(JSON.stringify(document)).byteLength

const memory: LayoutMemory = {
  sizes: new Map([
    ['py:pkg:shop', { width: 264.5, height: 160 }],
    ['py:mod:shop.a', { width: 176, height: 40 }],
  ]),
  parents: new Map([
    ['py:pkg:shop', 'dir:src'],
    ['py:mod:shop.a', 'py:pkg:shop'],
    ['dir:src', null],
  ]),
  expansions: new Map([
    [
      'py:pkg:shop',
      {
        order: 1,
        shifts: new Map([
          ['py:mod:x', { before: { x: 0, y: 64 }, after: { x: 0, y: 140.25 } }],
        ]),
        ancestors: [
          {
            group: 'dir:src',
            before: { width: 264, height: 84 },
            after: { width: 264, height: 160 },
            shifts: new Map([
              [
                'dir:tests',
                { before: { x: 0, y: 100 }, after: { x: 0, y: 176 } },
              ],
            ]),
          },
        ],
      },
    ],
  ]),
}

const saved: SavedView = {
  view: {
    expanded: new Set(['py:pkg:shop', 'dir:src']),
    seeded: true,
    showTests: true,
    hiddenKinds: new Set(['stdlib', 'external']),
    layers: DEFAULT_LAYERS,
  },
  layout: {
    positions: new Map([
      ['py:mod:shop.a', { x: 12, y: 32 }],
      // never rounded: the collapse rule compares positions with ===
      ['dir:src', { x: 0.1 + 0.2, y: 1 / 3 }],
    ]),
    memory,
    viewport: { x: -40, y: 12, zoom: 0.85 },
  },
  pins: new Map([
    ['py:mod:shop.a', { parent: 'py:pkg:shop', position: { x: 300, y: 32 } }],
    ['dir:docs', { parent: null, position: { x: -5.5, y: 900 } }],
  ]),
}

describe('the code map view document', () => {
  it('encodes sets as sorted arrays and maps as objects in id order', () => {
    expect(JSON.stringify(encodeView(saved))).toBe(
      JSON.stringify({
        version: 1,
        expanded: ['dir:src', 'py:pkg:shop'],
        showTests: true,
        hiddenKinds: ['external', 'stdlib'],
        positions: {
          'dir:src': [0.1 + 0.2, 1 / 3],
          'py:mod:shop.a': [12, 32],
        },
        memory: {
          sizes: {
            'py:mod:shop.a': [176, 40],
            'py:pkg:shop': [264.5, 160],
          },
          parents: {
            'dir:src': null,
            'py:mod:shop.a': 'py:pkg:shop',
            'py:pkg:shop': 'dir:src',
          },
          expansions: {
            'py:pkg:shop': {
              order: 1,
              shifts: {
                'py:mod:x': [
                  [0, 64],
                  [0, 140.25],
                ],
              },
              ancestors: [
                {
                  group: 'dir:src',
                  before: [264, 84],
                  after: [264, 160],
                  shifts: {
                    'dir:tests': [
                      [0, 100],
                      [0, 176],
                    ],
                  },
                },
              ],
            },
          },
        },
        pins: {
          'dir:docs': { parent: null, at: [-5.5, 900] },
          'py:mod:shop.a': { parent: 'py:pkg:shop', at: [300, 32] },
        },
        viewport: { x: -40, y: 12, zoom: 0.85 },
      }),
    )
  })

  it('writes the version first, as the engine stores it', () => {
    expect(Object.keys(encodeView(saved))[0]).toBe('version')
  })

  it('round-trips a view, a layout with memory, pins and a viewport exactly', () => {
    expect(decodeView(throughTheEngine(encodeView(saved)))).toEqual(saved)
  })

  it('round-trips a layout that has not been given a viewport, and no pins', () => {
    const fitted: SavedView = {
      ...saved,
      layout: { ...saved.layout, positions: new Map(), viewport: null },
      pins: new Map(),
    } as SavedView
    expect(decodeView(throughTheEngine(encodeView(fitted)))).toEqual(fitted)
  })

  it('decodes the empty view from a document with only a version', () => {
    expect(decodeView({ version: 1 })).toEqual({
      view: {
        expanded: new Set(),
        seeded: false,
        showTests: false,
        hiddenKinds: new Set(),
        layers: DEFAULT_LAYERS,
      },
      layout: null,
      pins: new Map(),
    })
  })

  it('writes no open groups for a view whose first view has not been applied, so it still is', () => {
    const unseeded: SavedView = {
      view: {
        expanded: new Set(),
        seeded: false,
        showTests: false,
        hiddenKinds: new Set(),
        layers: DEFAULT_LAYERS,
      },
      layout: null,
      pins: new Map(),
    }
    const document = encodeView(unseeded)
    expect(document).not.toHaveProperty('expanded')
    expect(decodeView(throughTheEngine(document))?.view.seeded).toBe(false)
  })

  it('encodes and decodes layers', () => {
    const layers: Layers = {
      code: false,
      structural: true,
      structuralModel: 'components',
      behavioral: false,
      quantitative: true,
    }
    const document = encodeView({
      ...saved,
      view: { ...saved.view, layers },
    })

    expect(document.layers).toEqual(layers)
    expect(decodeView(throughTheEngine(document))?.view.layers).toEqual(layers)
  })

  it('writes no layers while every layer is on, so a document from before them is the same document', () => {
    expect(encodeView(saved)).not.toHaveProperty('layers')
  })

  it('a document without layers decodes to the defaults', () => {
    expect(decodeView({ version: 1 })?.view.layers).toEqual(DEFAULT_LAYERS)
    expect(
      decodeView(throughTheEngine(encodeView(saved)))?.view.layers,
    ).toEqual(DEFAULT_LAYERS)
  })

  it.each([
    ['a layer that is not a boolean', { ...DEFAULT_LAYERS, code: 'yes' }],
    [
      'a structural model that is not Components',
      {
        ...DEFAULT_LAYERS,
        structuralModel: 'modules',
      },
    ],
    ['an array', [true, true]],
    ['null', null],
  ])(
    'a layers value of the wrong shape is nothing saved (%s)',
    (_what, layers) => {
      expect(decodeView({ version: 1, layers })).toBeNull()
    },
  )

  it('round-trips drag growths', () => {
    const dragged: SavedView = {
      ...saved,
      layout: {
        ...(saved.layout as NonNullable<SavedView['layout']>),
        memory: {
          ...memory,
          dragGrowths: [
            {
              order: 2,
              growths: [
                {
                  group: 'py:pkg:shop',
                  before: { width: 264.5, height: 160 },
                  after: { width: 412.75, height: 160 },
                  shifts: new Map([
                    [
                      'py:mod:x',
                      {
                        before: { x: 300, y: 32 },
                        after: { x: 448.25, y: 32 },
                      },
                    ],
                  ]),
                },
                {
                  group: 'dir:src',
                  before: { width: 300, height: 200 },
                  after: { width: 0.1 + 0.2 + 448, height: 200 },
                  shifts: new Map(),
                },
              ],
            },
          ],
        },
      },
    }
    const document = encodeView(dragged)
    expect(JSON.stringify(document.memory?.dragGrowths)).toBe(
      JSON.stringify([
        {
          order: 2,
          growths: [
            {
              group: 'py:pkg:shop',
              before: [264.5, 160],
              after: [412.75, 160],
              shifts: {
                'py:mod:x': [
                  [300, 32],
                  [448.25, 32],
                ],
              },
            },
            {
              group: 'dir:src',
              before: [300, 200],
              after: [0.1 + 0.2 + 448, 200],
              shifts: {},
            },
          ],
        },
      ]),
    )
    expect(decodeView(throughTheEngine(document))).toEqual(dragged)
  })

  it('decodes a document without drag growths as before', () => {
    const document = encodeView(saved)
    expect(document.memory).not.toHaveProperty('dragGrowths')
    const decoded = decodeView(throughTheEngine(document))
    expect(decoded?.layout?.memory).not.toHaveProperty('dragGrowths')
    expect(decoded).toEqual(saved)
  })

  it('keeps a drag growth across a save, so the group still shrinks back after a reload (D7)', () => {
    // G holds c; R lies right of G. c is dropped past G's edge, and the view is saved and read back
    const nodes = [group('G'), leaf('c', 'G'), leaf('R')]
    const start = previousOf(
      nodes,
      { G: [0, 0], c: [12, 32], R: [148, 0] },
      { G: [124, 84] },
    )
    const out = anchorLayout(
      inputOf(
        nodes,
        {
          ...start,
          positions: new Map(start.positions).set('c', { x: 400, y: 32 }),
        },
        [],
        pinsOf({ c: ['G', 400, 32] }),
      ),
      freshOf({}),
    )
    expect(sizeOf(out, 'G')).toEqual({ width: 512, height: 84 })
    const reloaded = decodeView(
      throughTheEngine(
        encodeView({
          ...saved,
          layout: {
            positions: out.positions,
            memory: out.memory,
            viewport: null,
          },
          pins: pinsOf({ c: ['G', 400, 32] }),
        }),
      ),
    )
    const layout = reloaded?.layout as NonNullable<SavedView['layout']>
    const back = anchorLayout(
      {
        nodes,
        edges: [],
        previous: new Map(layout.positions).set('c', { x: 12, y: 32 }),
        ...(layout.memory === undefined ? {} : { memory: layout.memory }),
        pins: pinsOf({ c: ['G', 12, 32] }),
      },
      freshOf({}),
    )
    expect(sizeOf(back, 'G')).toEqual({ width: 124, height: 84 })
    expect(back.positions.get('R')).toEqual({ x: 148, y: 0 })
  })

  it('decodes a layout without its memory, which a document over the limit has dropped', () => {
    const { memory: _dropped, ...withoutMemory } = encodeView(saved)
    const decoded = decodeView(throughTheEngine(withoutMemory))
    expect(decoded?.layout?.positions).toEqual(saved.layout?.positions)
    expect(decoded?.layout).not.toHaveProperty('memory')
  })

  it('decodes a document of another version as nothing saved', () => {
    expect(decodeView({ ...encodeView(saved), version: 2 })).toBeNull()
  })

  it.each([
    ['null', null],
    ['an array', [1]],
    ['a string', '{"version": 1}'],
    ['an object without a version', { expanded: [] }],
    ['a version that is not a number', { version: '1' }],
  ])('decodes %s as nothing saved', (_what, document) => {
    expect(decodeView(document)).toBeNull()
  })

  it('decodes a document with a malformed point as nothing saved', () => {
    // the engine stores NaN and Infinity as null
    expect(
      decodeView({ version: 1, positions: { 'py:mod:a': [12, null] } }),
    ).toBeNull()
    expect(
      decodeView({ version: 1, positions: { 'py:mod:a': [12] } }),
    ).toBeNull()
    expect(
      decodeView({
        version: 1,
        pins: { 'py:mod:a': { parent: null, at: [12, 32, 0] } },
      }),
    ).toBeNull()
  })

  it.each([
    ['open groups that are not ids', { expanded: [1] }],
    ['a test-code switch that is not a boolean', { showTests: 'yes' }],
    ['a kind no filter has', { hiddenKinds: ['class'] }],
    ['positions that are a list', { positions: [[0, 0]] }],
    [
      'a size with three numbers',
      {
        positions: {},
        memory: { sizes: { a: [1, 2, 3] }, parents: {}, expansions: {} },
      },
    ],
    [
      'a memory without parents',
      { positions: {}, memory: { sizes: {}, expansions: {} } },
    ],
    [
      'a parent that is a number',
      {
        positions: {},
        memory: { sizes: {}, parents: { a: 1 }, expansions: {} },
      },
    ],
    [
      'an expansion without an order',
      {
        positions: {},
        memory: {
          sizes: {},
          parents: {},
          expansions: { g: { shifts: {}, ancestors: [] } },
        },
      },
    ],
    [
      'a shift with one point',
      {
        positions: {},
        memory: {
          sizes: {},
          parents: {},
          expansions: {
            g: { order: 1, shifts: { a: [[0, 0]] }, ancestors: [] },
          },
        },
      },
    ],
    [
      'an ancestor without a group',
      {
        positions: {},
        memory: {
          sizes: {},
          parents: {},
          expansions: {
            g: {
              order: 1,
              shifts: {},
              ancestors: [{ before: [1, 1], after: [2, 2], shifts: {} }],
            },
          },
        },
      },
    ],
    [
      'drag growths that are not a list',
      {
        positions: {},
        memory: { sizes: {}, parents: {}, expansions: {}, dragGrowths: {} },
      },
    ],
    [
      'a drag growth without an order',
      {
        positions: {},
        memory: {
          sizes: {},
          parents: {},
          expansions: {},
          dragGrowths: [{ growths: [] }],
        },
      },
    ],
    [
      'a drag growth whose growths are not a list',
      {
        positions: {},
        memory: {
          sizes: {},
          parents: {},
          expansions: {},
          dragGrowths: [{ order: 1, growths: {} }],
        },
      },
    ],
    [
      'a drag growth with a size of one number',
      {
        positions: {},
        memory: {
          sizes: {},
          parents: {},
          expansions: {},
          dragGrowths: [
            {
              order: 1,
              growths: [{ group: 'g', before: [1], after: [2, 2], shifts: {} }],
            },
          ],
        },
      },
    ],
    ['a pin without a parent', { pins: { a: { at: [0, 0] } } }],
    ['a viewport without a zoom', { positions: {}, viewport: { x: 0, y: 0 } }],
    [
      'a viewport zoomed to nothing',
      { positions: {}, viewport: { x: 0, y: 0, zoom: 0 } },
    ],
  ])('decodes a document with %s as nothing saved', (_what, fields) => {
    expect(decodeView({ version: 1, ...fields })).toBeNull()
  })
})

describe('the code map view document: groupings', () => {
  // What the structural grouping remembers beside the code's: positions of outlines and the
  // modules inside them, a memory, a pin on an outline, and where its view was left.
  const structural: SavedGrouping = {
    layout: {
      positions: new Map([
        ['model:component:modules.catalog', { x: 10, y: 20.5 }],
        ['py:mod:shop.a', { x: 12, y: 32 }],
      ]),
      memory: {
        sizes: new Map([
          ['model:component:modules.catalog', { width: 300, height: 200.25 }],
        ]),
        parents: new Map([
          ['py:mod:shop.a', 'model:component:modules.catalog'],
          ['model:component:modules.catalog', null],
        ]),
        expansions: new Map(),
      },
      viewport: { x: 5, y: -6, zoom: 0.5 },
    },
    pins: new Map([
      ['model:component:api', { parent: null, position: { x: 7.5, y: 9 } }],
    ]),
  }
  const both: SavedView = {
    ...saved,
    layouts: new Map([['structural:components', structural]]),
  }

  it('encodes and decodes layouts per grouping', () => {
    const document = encodeView(both)

    // the code grouping keeps the top-level keys, as every document before groupings had them
    expect(document.positions).toEqual(encodeView(saved).positions)
    expect(document.pins).toEqual(encodeView(saved).pins)
    expect(Object.keys(document.layouts ?? {})).toEqual([
      'structural:components',
    ])
    expect(document.layouts?.['structural:components']).toEqual({
      positions: {
        'model:component:modules.catalog': [10, 20.5],
        'py:mod:shop.a': [12, 32],
      },
      memory: {
        sizes: { 'model:component:modules.catalog': [300, 200.25] },
        parents: {
          'model:component:modules.catalog': null,
          'py:mod:shop.a': 'model:component:modules.catalog',
        },
        expansions: {},
      },
      pins: { 'model:component:api': { parent: null, at: [7.5, 9] } },
      viewport: { x: 5, y: -6, zoom: 0.5 },
    })
    expect(decodeView(throughTheEngine(document))).toEqual(both)
  })

  it('writes no layouts while no other grouping has anything, so a document from before them is the same document', () => {
    expect(encodeView(saved)).not.toHaveProperty('layouts')
    const empty = encodeView({
      ...saved,
      layouts: new Map([
        ['structural:components', { layout: null, pins: new Map() }],
      ]),
    })
    expect(empty).not.toHaveProperty('layouts')
  })

  it('a document without layouts keeps the code grouping’s positions', () => {
    const before = {
      version: 1,
      positions: { 'py:mod:shop.a': [12, 32] },
      pins: { 'py:mod:shop.a': { parent: null, at: [300, 32] } },
      viewport: { x: 1, y: 2, zoom: 1 },
    }

    const decoded = decodeView(before)

    expect(decoded?.layout?.positions).toEqual(
      new Map([['py:mod:shop.a', { x: 12, y: 32 }]]),
    )
    expect(decoded?.pins.get('py:mod:shop.a')?.position).toEqual({
      x: 300,
      y: 32,
    })
    expect(decoded?.layout?.viewport).toEqual({ x: 1, y: 2, zoom: 1 })
    expect(decoded?.layouts).toBeUndefined()
  })

  it('keeps a grouping that has pins and no layout', () => {
    const pinned: SavedView = {
      ...saved,
      layouts: new Map([
        ['structural:components', { layout: null, pins: structural.pins }],
      ]),
    }
    expect(decodeView(throughTheEngine(encodeView(pinned)))).toEqual(pinned)
  })

  it.each([
    ['a grouping that is not an object', { 'structural:components': 1 }],
    ['the code grouping, which has the top-level keys', { code: {} }],
    ['a grouping no model names', { structural: {} }],
    [
      'positions that are a list',
      { 'structural:components': { positions: [] } },
    ],
    [
      'a pin without a parent',
      { 'structural:components': { pins: { a: { at: [0, 0] } } } },
    ],
    [
      'a viewport zoomed to nothing',
      {
        'structural:components': {
          positions: {},
          viewport: { x: 0, y: 0, zoom: 0 },
        },
      },
    ],
    ['a list', []],
  ])('decodes layouts with %s as nothing saved', (_what, layouts) => {
    expect(decodeView({ version: 1, layouts })).toBeNull()
  })

  describe('fitting a document that is over the limit, in stages', () => {
    // a layout memory of about `bytes` (one key of that length)
    const memoryOf = (bytes: number) => ({
      sizes: {},
      parents: { ['m'.repeat(bytes)]: null },
      expansions: {},
    })
    const documentOf = (code: number, structural: number): CodeMapViewV1 => ({
      version: 1,
      ...(code === 0 ? {} : { memory: memoryOf(code) }),
      layouts: {
        'structural:components': {
          positions: {},
          ...(structural === 0 ? {} : { memory: memoryOf(structural) }),
        },
      },
    })

    it('keeps a document that fits as it is, and says nothing was dropped', () => {
      const document = documentOf(100, 100)

      expect(fitDocument(document)).toEqual({ document, dropped: 'nothing' })
      expect(fitDocument(document)?.document).toBe(document)
    })

    it('drops the components’ map’s memory first, and keeps the code’s when that is enough', () => {
      const fitted = fitDocument(documentOf(400_000, 800_000))

      expect(fitted?.dropped).toBe('structural')
      expect(fitted?.document).toEqual({
        version: 1,
        memory: memoryOf(400_000),
        layouts: { 'structural:components': { positions: {} } },
      })
    })

    it('then drops the code’s too, when it is over the limit on its own', () => {
      const fitted = fitDocument(documentOf(1_100_000, 100))

      expect(fitted?.dropped).toBe('all')
      expect(fitted?.document).toEqual({
        version: 1,
        layouts: { 'structural:components': { positions: {} } },
      })
    })

    it('goes straight to dropping all of it when there is no components’ map memory to drop first', () => {
      const fitted = fitDocument(documentOf(1_100_000, 0))

      expect(fitted?.dropped).toBe('all')
      expect(fitted?.document).not.toHaveProperty('memory')
    })

    it('drops all of it from a document of the code alone, as before groupings', () => {
      const document: CodeMapViewV1 = {
        version: 1,
        memory: memoryOf(1_100_000),
      }

      expect(fitDocument(document)).toEqual({
        document: { version: 1 },
        dropped: 'all',
      })
    })

    it('gives up on a document that is over the limit without any memory', () => {
      expect(
        fitDocument({
          version: 1,
          expanded: ['x'.repeat(VIEW_DOCUMENT_MAX_BYTES)],
          memory: memoryOf(100),
        }),
      ).toBeNull()
    })
  })

  // Review Focus 9: mage-toolkit's own map is about 1,200 nodes. A document that holds both
  // groupings must still fit the engine's limit with the layout memory kept, or the next layout
  // anchors by positions alone.
  it('a view with both groupings of a mage-toolkit-sized map stays under 1 MiB', () => {
    const NODES = 1_200
    // 80-character ids: a scheme, a number and a long dotted name
    const idOf = (prefix: string, index: number) =>
      `${prefix}${`${index}`.padStart(4, '0')}.${'x'.repeat(80 - prefix.length - 5)}`
    // What a map that has been worked in remembers: the code's packages open and close (an
    // expansion shifts the siblings it pushed, and grows the groups round it), and a dragged node
    // that lies past its group's edge grows the group (a drag growth); outlines are always open, so
    // the components' map has no expansion to remember, only drag growths.
    const groupingOf = (
      prefix: string,
      parent: string,
      { opens }: { opens: boolean },
    ): SavedGrouping => {
      const ids = Array.from({ length: NODES }, (_, index) =>
        idOf(prefix, index),
      )
      const at = (index: number) => ({
        x: index * 137.123456789 + 0.1,
        y: (index % 40) * 48.987654321 + 0.3,
      })
      // what a group's growth moved: five siblings, each from one place to another
      const shifts = (from: number) =>
        new Map(
          [1, 2, 3, 4, 5].map(
            (step) =>
              [
                ids[from + step],
                { before: at(from + step), after: at(from + step + 7) },
              ] as const,
          ),
        )
      // a group that grew: its size before and after, and the siblings it pushed
      const growth = (index: number) => ({
        group: ids[index],
        before: { width: 176.5, height: 84.25 },
        after: { width: 412.75, height: 160.5 },
        shifts: shifts(index + 10),
      })
      return {
        layout: {
          positions: new Map(ids.map((id, index) => [id, at(index)])),
          memory: {
            sizes: new Map(
              ids.map((id) => [id, { width: 176.5, height: 32 }] as const),
            ),
            parents: new Map(ids.map((id) => [id, parent] as const)),
            // a hundred packages open: each pushed five siblings and grew two groups round it
            expansions: new Map(
              opens
                ? ids.slice(0, 100).map((id, index) => [
                    id,
                    {
                      order: index,
                      shifts: shifts(index + 100),
                      ancestors: [growth(index + 200), growth(index + 300)],
                    },
                  ])
                : [],
            ),
            // twenty drags past a group's edge, each growing two groups
            dragGrowths: Array.from({ length: 20 }, (_, index) => ({
              order: 100 + index,
              growths: [growth(index + 400), growth(index + 500)],
            })),
          },
          viewport: { x: -40.5, y: 12.25, zoom: 0.85 },
        },
        // a hundred and fifty dragged nodes
        pins: new Map(
          ids
            .filter((_, index) => index % 8 === 0)
            .map((id, index) => [id, { parent, position: at(index) }] as const),
        ),
      }
    }
    const code = groupingOf('py:mod:', idOf('py:pkg:', 0), { opens: true })
    const view: SavedView = {
      view: saved.view,
      layout: code.layout,
      pins: code.pins,
      layouts: new Map([
        [
          'structural:components',
          groupingOf('model:component:', idOf('model:component:', 0), {
            opens: false,
          }),
        ],
      ]),
    }

    const document = encodeView(view)
    const fitted = fitDocument(document)

    // both groupings are in the document, with their memory, and the document is a big one
    expect(Object.keys(document.layouts ?? {})).toEqual([
      'structural:components',
    ])
    expect(document.memory).toBeDefined()
    expect(document.layouts?.['structural:components']?.memory).toBeDefined()
    // with the memory of a map that has been worked in, both groupings together are over the
    // engine's limit (1,320,856 bytes), so the components' map's memory is left out first (it is
    // cheap to lose: its outlines are always open) and what is saved keeps the code's own
    expect(bytesOf(document)).toBeGreaterThan(VIEW_DOCUMENT_MAX_BYTES)
    expect(fitted?.dropped).toBe('structural')
    expect(fitted?.document.memory).toBeDefined()
    expect(
      fitted?.document.layouts?.['structural:components'],
    ).not.toHaveProperty('memory')
    expect(
      fitted?.document.layouts?.['structural:components']?.positions,
    ).toBeDefined()
    // what is saved is under the engine's limit, less the margin (971,605 bytes), and is a big one
    const kept = bytesOf(fitted?.document)
    expect(kept).toBeLessThan(
      VIEW_DOCUMENT_MAX_BYTES - VIEW_DOCUMENT_MARGIN_BYTES,
    )
    expect(kept).toBeGreaterThan(VIEW_DOCUMENT_MAX_BYTES / 2)
  })
})

describe('the size of a view document', () => {
  // A view whose open groups take `bytes` of padding (one byte each), with a memory of `memoryBytes`.
  function documentOf(bytes: number, memoryBytes = 0): CodeMapViewV1 {
    return {
      version: 1,
      expanded: ['x'.repeat(bytes)],
      ...(memoryBytes === 0
        ? {}
        : {
            memory: {
              sizes: {},
              parents: { ['m'.repeat(memoryBytes)]: null },
              expansions: {},
            },
          }),
    }
  }

  // the engine measures its own encoding, whose numbers can take a byte more than ours (1e-07)
  const budget = VIEW_DOCUMENT_MAX_BYTES - VIEW_DOCUMENT_MARGIN_BYTES

  it('keeps a document within the engine’s limit, less its margin, as it is', () => {
    const base = bytesOf(documentOf(0))
    const document = documentOf(budget - base)
    expect(bytesOf(document)).toBe(budget)
    expect(fitDocument(document)?.document).toBe(document)
  })

  it('keeps a margin under the engine’s limit, so the engine’s encoding still fits it', () => {
    expect(VIEW_DOCUMENT_MARGIN_BYTES).toBe(1_024)
    const base = bytesOf(documentOf(0))
    expect(fitDocument(documentOf(budget - base + 1))).toBeNull()
  })

  it('drops the layout memory from a document over the engine’s limit', () => {
    const document = documentOf(1_000, VIEW_DOCUMENT_MAX_BYTES)
    const fitted = fitDocument(document)?.document
    expect(fitted).toEqual({ version: 1, expanded: ['x'.repeat(1_000)] })
    expect(Object.keys(fitted ?? {})[0]).toBe('version')
  })

  it('gives up on a document that is over the limit without memory', () => {
    const base = bytesOf(documentOf(0))
    expect(
      fitDocument(documentOf(VIEW_DOCUMENT_MAX_BYTES - base + 1, 10)),
    ).toBeNull()
  })

  it('measures the limit in UTF-8 bytes, not characters', () => {
    // 'é' is two bytes: this document has fewer characters than the limit, and more bytes
    const document: CodeMapViewV1 = {
      version: 1,
      expanded: ['é'.repeat(VIEW_DOCUMENT_MAX_BYTES / 2)],
    }
    expect(JSON.stringify(document).length).toBeLessThan(
      VIEW_DOCUMENT_MAX_BYTES,
    )
    expect(fitDocument(document)).toBeNull()
  })
})
