import { rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { fixturesDir } from './engine.ts'

/**
 * Holds the first scan of the fixture folder `folder` open at its `List files` step, until
 * `release()`. The folder name must contain `held-`: the `git` shim on the engine's PATH
 * (`support/git`) then waits, before it lists any file, for the gate file to go. The scan run is
 * running its first step, with nothing yet counted, for as long as the gate stands.
 *
 * Create the hold before the folder is added, and release it in a `finally`.
 */
export function holdScan(folder: string): { release: () => void } {
  const gate = join(fixturesDir(), `${folder}.gate`)
  writeFileSync(gate, '')
  return { release: () => rmSync(gate, { force: true }) }
}
