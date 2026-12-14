import { execFileSync } from 'node:child_process'
import { writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { test as setup } from '@playwright/test'
import { type BuiltFixture, fixturesDir } from './engine.ts'
import { LONG_NAME_VARIANT } from './seed.ts'

// Builds the fixture folders the suite adds, with the same builder the Python integration tests use
// (SHAs pinned, no network, the user's git config ignored). Each browser project gets its own copy
// for every purpose, so the three never collide on the one engine, and an edit in one
// never wakes another's watcher (see `seed.ts` and `repositories.spec.ts`):
//   small-<project>          the row menu's Rescan, the refusal of a repeat and the removal
//   small-sub-<project>      a repository whose `src` subfolder is added
//   small-held-<project>     a repository whose first scan a spec holds open (`held-`, see `hold.ts`)
//   small-held-look-<light|dark>-<project>  a repository whose first scan the unavailable-button look holds open
//   small-seed-<project>     the specs that only need a repository to look at
//   py-none-seed-<project>   a scanned folder with no Python, for the code map's own empty state
//   py-ddd-<project>         the corpus's layered, namespace-package repository, read-only
//   py-ddd-a11y-<project>    the same, for the accessibility scans (every visit saves the view)
//   py-ddd-drag-<project>    the same, whose nodes the drag journey moves
//   py-ddd-shrink-<project>  the same, whose groups the shrink-back journey grows and shrinks
//   py-ddd-models-<project>  the same, which the models journeys derive and browse
//   py-ddd-models-a11y-<project>  the same, which the models accessibility scans draw (derived by the API)
//   py-cycle-<project>       a repository with a runtime cycle and a type-only import, read-only
//   py-cycle-a11y-<project>  the same, for the accessibility scans
//   py-src-<project>         a `src` layout with test code and partial files, read-only
//   py-src-edit-<project>    the same, which the code map's edit journey edits
//   small-<long name>-<project>   a folder with a very long name
//   plain-<project>          the same files without git
const PROJECTS = ['chromium', 'firefox', 'webkit']

const repoRoot = fileURLToPath(new URL('../../..', import.meta.url))

// Runs the builder for `name`, once per copy, and returns what it built.
function build(
  dir: string,
  name: string,
  copies: string[],
): Record<string, BuiltFixture> {
  const built = execFileSync(
    'uv',
    [
      'run',
      'python',
      '-m',
      'mage_infra.testing.fixture_repos',
      dir,
      name,
      ...copies.flatMap((copy) => ['--copy', copy]),
    ],
    { cwd: repoRoot, encoding: 'utf8' },
  )
  return JSON.parse(built)
}

setup('build the fixture repositories', () => {
  const dir = fixturesDir()
  const corpus = {
    ...build(
      dir,
      'small',
      PROJECTS.flatMap((project) => [
        project,
        `sub-${project}`,
        `held-${project}`,
        `held-look-light-${project}`,
        `held-look-dark-${project}`,
        `seed-${project}`,
        `${LONG_NAME_VARIANT}-${project}`,
      ]),
    ),
    ...build(dir, 'plain', PROJECTS),
    ...build(
      dir,
      'py-none',
      PROJECTS.map((project) => `seed-${project}`),
    ),
    ...build(
      dir,
      'py-ddd',
      PROJECTS.flatMap((project) => [
        project,
        `a11y-${project}`,
        `drag-${project}`,
        `shrink-${project}`,
        `models-${project}`,
        `models-a11y-${project}`,
      ]),
    ),
    ...build(
      dir,
      'py-cycle',
      PROJECTS.flatMap((project) => [project, `a11y-${project}`]),
    ),
    ...build(
      dir,
      'py-src',
      PROJECTS.flatMap((project) => [project, `edit-${project}`]),
    ),
  }
  writeFileSync(join(dir, 'corpus.json'), JSON.stringify(corpus))
})
