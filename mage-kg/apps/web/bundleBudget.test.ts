import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { build } from 'vite'
import { afterEach, describe, expect, it } from 'vitest'
import {
  type Budget,
  bundleBudget,
  type ChunkInfo,
  checkBudget,
} from './bundleBudget.ts'

const BUDGET: Budget = { entry: 1000, lazy: 800, workers: 2000 }

function chunk(
  fileName: string,
  bytes: number,
  kind: Partial<ChunkInfo> = {},
): ChunkInfo {
  return { fileName, bytes, isEntry: false, isWorker: false, ...kind }
}

describe('checkBudget', () => {
  it('passes a build whose chunks are within budget', () => {
    const report = checkBudget(
      [
        chunk('assets/index.js', 1000, { isEntry: true }),
        chunk('assets/lazy.js', 800),
      ],
      BUDGET,
    )
    expect(report.breaches).toEqual([])
    expect(report.lines).toHaveLength(2)
  })

  it('fails naming the entry chunk when it is over budget', () => {
    const report = checkBudget(
      [chunk('assets/index.js', 1001, { isEntry: true })],
      BUDGET,
    )
    expect(report.breaches).toEqual([
      'assets/index.js is 1001 bytes, over its entry limit of 1000',
    ])
  })

  it('fails naming a lazy chunk over budget', () => {
    const report = checkBudget(
      [
        chunk('assets/index.js', 10, { isEntry: true }),
        chunk('assets/map.js', 801),
      ],
      BUDGET,
    )
    expect(report.breaches).toEqual([
      'assets/map.js is 801 bytes, over its lazy limit of 800',
    ])
  })

  it('counts a chunk once however many entries import it', () => {
    const shared = chunk('assets/shared.js', 900)
    const report = checkBudget([shared, shared, shared], BUDGET)
    expect(report.lines).toHaveLength(1)
    expect(report.breaches).toHaveLength(1)
  })

  it('sees worker chunks', () => {
    const report = checkBudget(
      [chunk('assets/layout.worker.js', 2001, { isWorker: true })],
      BUDGET,
    )
    expect(report.breaches).toEqual([
      'assets/layout.worker.js is 2001 bytes, over its workers limit of 2000',
    ])
  })

  it('holds a worker to its own limit, not the lazy one', () => {
    // the ELK worker cannot be split, so it is exempt from the lazy-chunk limit
    const report = checkBudget(
      [chunk('assets/layout.worker.js', 2000, { isWorker: true })],
      BUDGET,
    )
    expect(report.breaches).toEqual([])
    expect(report.lines).toEqual([
      'assets/layout.worker.js  2000 bytes  (workers limit 2000)',
    ])
  })
})

describe('bundleBudget plugin', () => {
  const folders: string[] = []
  afterEach(() => {
    for (const folder of folders.splice(0))
      rmSync(folder, { recursive: true, force: true })
  })

  // Every file is written; the entries are the ones not in `imported`.
  async function buildFixture(
    budget: Budget,
    outDir?: string,
    files: Record<string, string> = {
      'main.js': 'console.log("hello from the fixture")',
    },
    imported: readonly string[] = [],
  ) {
    const root = mkdtempSync(join(tmpdir(), 'budget-'))
    folders.push(root)
    for (const [name, source] of Object.entries(files))
      writeFileSync(join(root, name), source)
    const lines: string[] = []
    await build({
      root,
      configFile: false,
      logLevel: 'silent',
      plugins: [bundleBudget(budget, (line) => lines.push(line))],
      build: {
        lib: {
          entry: Object.keys(files)
            .filter((name) => !imported.includes(name))
            .map((name) => join(root, name)),
          formats: ['es'],
        },
        ...(outDir ? { outDir } : {}),
      },
    })
    return { root, report: lines.join('\n') }
  }

  it('checks the folder the build wrote, also with --outDir', async () => {
    const first = await buildFixture({
      entry: 100000,
      lazy: 100000,
      workers: 100000,
    })
    expect(first.report).toContain(join(first.root, 'dist'))
    const second = await buildFixture(
      { entry: 100000, lazy: 100000, workers: 100000 },
      'dist-e2e',
    )
    expect(second.report).toContain(join(second.root, 'dist-e2e'))
  })

  it('sees a module worker whatever its file is called', async () => {
    const files = {
      'main.js':
        "new Worker(new URL('./elk.js', import.meta.url), { type: 'module' })",
      'elk.js': 'console.log("a worker with a name of its own")',
    }
    await expect(
      buildFixture(
        { entry: 100000, lazy: 100000, workers: 1 },
        undefined,
        files,
        ['elk.js'],
      ),
    ).rejects.toThrow(/elk-[\w-]+\.js is \d+ bytes/)
  })

  it('lists a module shared by two entries once', async () => {
    const files = {
      'a.js': "import { shared } from './shared.js'; console.log('a', shared)",
      'b.js': "import { shared } from './shared.js'; console.log('b', shared)",
      'shared.js': "export const shared = 'shared by both entries'",
    }
    const { report } = await buildFixture(
      { entry: 100000, lazy: 100000, workers: 100000 },
      undefined,
      files,
      ['shared.js'],
    )
    expect(report.split('\n').filter((l) => /shared/.test(l))).toHaveLength(1)
  })

  it('fails the build when a chunk is over its limit', async () => {
    await expect(
      buildFixture({ entry: 1, lazy: 1, workers: 1 }),
    ).rejects.toThrow(/main\.mjs is \d+ bytes, over its entry limit of 1/)
  })
})
