import {
  mkdtempSync,
  readdirSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { build, loadConfigFromFile } from 'vite'
import { afterEach, describe, expect, it } from 'vitest'
import budget from './bundle-budget.json' with { type: 'json' }
import { bundleBudget } from './bundleBudget.ts'

const webRoot = fileURLToPath(new URL('.', import.meta.url))
const layoutFolder = join(webRoot, 'src/features/code-map/layout')

describe('the layout worker build', () => {
  const folders: string[] = []
  afterEach(() => {
    for (const folder of folders.splice(0))
      rmSync(folder, { recursive: true, force: true })
  })

  async function buildEngine(outDir: string) {
    const root = mkdtempSync(join(tmpdir(), 'layout-worker-'))
    folders.push(root)
    writeFileSync(
      join(root, 'main.ts'),
      "import { createWorkerLayout } from '@layout/workerLayout'\nconsole.log(createWorkerLayout())\n",
    )
    const loaded = await loadConfigFromFile(
      { command: 'build', mode: 'production' },
      join(webRoot, 'vite.config.ts'),
    )
    const lines: string[] = []
    await build({
      root,
      configFile: false,
      logLevel: 'silent',
      // the app's own worker settings, and the app's own budget
      worker: loaded?.config.worker ?? {},
      resolve: { alias: { '@layout': layoutFolder } },
      plugins: [bundleBudget(budget, (line) => lines.push(line))],
      build: { rolldownOptions: { input: join(root, 'main.ts') }, outDir },
    })
    return { out: join(root, outDir), report: lines.join('\n') }
  }

  // The Tauri CSP (`default-src 'self'`) refuses a `blob:` worker, so the worker must be a file of
  // the app's own origin, never an inlined `data:` or `blob:` one. `dist-e2e` is the desktop e2e's
  // `--outDir`.
  it.each(['dist', 'dist-e2e'])(
    'emits ELK as a module worker file of its own within its budget (--outDir %s)',
    async (outDir) => {
      const { out, report } = await buildEngine(outDir)
      const assets = readdirSync(join(out, 'assets'))
      const worker = assets.filter((name) =>
        /^layout\.worker-.*\.js$/.test(name),
      )
      expect(worker).toHaveLength(1)
      const line = report.split('\n').find((l) => l.includes(`${worker[0]}`))
      expect(line).toContain(`(workers limit ${budget.workers})`)

      const page = readdirSync(join(out, 'assets'))
        .filter((name) => !worker.includes(name))
        .map((name) => readFileSync(join(out, 'assets', name), 'utf8'))
        .join('\n')
      expect(page).toContain(`${worker[0]}`)
      expect(page).not.toMatch(/blob:|data:video|data:application\/javascript/)
    },
    120_000,
  )

  it('builds workers as ES modules', async () => {
    const loaded = await loadConfigFromFile(
      { command: 'build', mode: 'production' },
      join(webRoot, 'vite.config.ts'),
    )
    expect(loaded?.config.worker?.format).toBe('es')
  })
})
