import { resolve } from 'node:path'
import type { Plugin } from 'vite'

/**
 * Limits in minified bytes: the entry chunk, every worker (the ELK layout worker is 1.4 MB and
 * cannot be split, so workers have a line of their own), and every other chunk.
 */
export interface Budget {
  entry: number
  lazy: number
  workers: number
}

export interface ChunkInfo {
  fileName: string
  bytes: number
  isEntry: boolean
  isWorker: boolean
}

export interface BudgetReport {
  /** One line per chunk, in the order given. */
  lines: string[]
  /** One message per chunk over its limit. */
  breaches: string[]
}

/** Checks each chunk against its limit; a chunk listed more than once counts once. */
export function checkBudget(
  chunks: readonly ChunkInfo[],
  budget: Budget,
): BudgetReport {
  const seen = new Set<string>()
  const lines: string[] = []
  const breaches: string[] = []
  for (const chunk of chunks) {
    if (seen.has(chunk.fileName)) continue
    seen.add(chunk.fileName)
    const kind = chunk.isEntry ? 'entry' : chunk.isWorker ? 'workers' : 'lazy'
    const limit = budget[kind]
    lines.push(
      `${chunk.fileName}  ${chunk.bytes} bytes  (${kind} limit ${limit})`,
    )
    if (chunk.bytes > limit)
      breaches.push(
        `${chunk.fileName} is ${chunk.bytes} bytes, over its ${kind} limit of ${limit}`,
      )
  }
  return { lines, breaches }
}

/**
 * Fails the build when a chunk is over budget, whatever `outDir` the build wrote to. The sizes come
 * from the output bundle itself.
 */
export function bundleBudget(
  budget: Budget,
  report: (line: string) => void = (line) => console.log(line),
): Plugin {
  return {
    name: 'mage:bundle-budget',
    apply: 'build',
    writeBundle(options, bundle) {
      const chunks: ChunkInfo[] = []
      for (const [fileName, output] of Object.entries(bundle)) {
        if (output.type === 'chunk') {
          chunks.push({
            fileName,
            bytes: Buffer.byteLength(output.code),
            isEntry: output.isEntry,
            isWorker: false,
          })
        } else if (/\.m?js$/.test(fileName)) {
          chunks.push({
            fileName,
            bytes: Buffer.byteLength(output.source),
            isEntry: false,
            isWorker: true,
          })
        }
      }
      const result = checkBudget(chunks, budget)
      report(`bundle budget for ${resolve(options.dir ?? '.')}`)
      for (const line of result.lines) report(`  ${line}`)
      if (result.breaches.length > 0)
        this.error(`bundle budget exceeded:\n${result.breaches.join('\n')}`)
    },
  }
}
