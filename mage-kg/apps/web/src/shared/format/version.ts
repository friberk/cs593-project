import type { SkipOut, TreeOut } from '@/shared/api/generated/model'
import { pluralize } from './count'

// How a scan's facts are written: sizes, scan errors and what a scan left out. No version label is
// shown anywhere (ADR 0022).

const UNITS = ['B', 'KiB', 'MiB', 'GiB', 'TiB'] as const

/** Above this many files a scan of the folder is slow, and the UI says so. */
export const LARGE_FOLDER_FILES = 100_000

export const LARGE_FOLDER_NOTICE = `This folder has more than ${LARGE_FOLDER_FILES.toLocaleString('en-US')} files, so scans of it are slow.`

/** The first 7 characters of a hash, which is how a skipped submodule's target is named. */
export function shortHash(hash: string): string {
  return hash.slice(0, 7)
}

/** Binary units, one decimal at most: `1.2 MiB`, its number and unit joined by a non-breaking space. */
export function formatBytes(bytes: number): string {
  let value = bytes
  let unit = 0
  while (value >= 1024 && unit < UNITS.length - 1) {
    value /= 1024
    unit += 1
  }
  const rounded = Math.round(value * 10) / 10
  return `${rounded}\u00a0${UNITS[unit]}`
}

/** What a version holds: `128 files · 2 MiB`. */
export function sizeSentence(fileCount: number, totalBytes: number): string {
  return `${pluralize(fileCount, 'file', 'files')} · ${formatBytes(totalBytes)}`
}

export function isLargeFolder(tree: TreeOut | null): boolean {
  return tree !== null && tree.file_count > LARGE_FOLDER_FILES
}

// A Map, so a type named `constructor` is not mistaken for a built-in property.
const SCAN_ERROR_WORDS = new Map([
  ['folder-missing', 'Folder missing'],
  ['folder-unreadable', 'Folder unreadable'],
  ['internal-error', 'Failed'],
])

/** The status word of a scan error; a type this build does not know shows as itself. */
export function scanErrorWord(type: string): string {
  return SCAN_ERROR_WORDS.get(type) ?? type
}

// The same words where there is little room (a sidebar row, the header crumb).
const SCAN_ERROR_SHORT_WORDS = new Map([
  ['folder-missing', 'Missing'],
  ['folder-unreadable', 'Unreadable'],
  ['internal-error', 'Failed'],
])

/** The short status word of a scan error; a type this build does not know shows as itself. */
export function scanErrorShortWord(type: string): string {
  return SCAN_ERROR_SHORT_WORDS.get(type) ?? type
}

type Kind = SkipOut['kind']

// One and other, per kind, in the order the sentence lists them.
const FORMS: Record<Kind, { one: string; other: string }> = {
  submodule: { one: 'submodule', other: 'submodules' },
  'nested-repository': {
    one: 'nested repository',
    other: 'nested repositories',
  },
  'special-file': { one: 'special file', other: 'special files' },
  'unencodable-name': {
    one: 'path whose name MAGE cannot encode',
    other: 'paths whose names MAGE cannot encode',
  },
  'case-collision': {
    one: 'path that differs only in letter case',
    other: 'paths that differ only in letter case',
  },
  unstable: {
    one: 'file that kept changing',
    other: 'files that kept changing',
  },
  unreadable: { one: 'unreadable file', other: 'unreadable files' },
  'not-downloaded': {
    one: 'file that is not downloaded',
    other: 'files that are not downloaded',
  },
}

// What names each kind beside a path: shorter than the sentence's forms, which say "paths whose names
// MAGE cannot encode".
const KIND_WORDS: Record<Kind, string> = {
  submodule: 'submodule',
  'nested-repository': 'nested repository',
  'special-file': 'special file',
  'unencodable-name': 'unencodable name',
  'case-collision': 'case collision',
  unstable: 'unstable file',
  unreadable: 'unreadable file',
  'not-downloaded': 'not downloaded',
}

/** The kind of a skipped path as a short phrase: `special file`. */
export function skipKindWord(kind: Kind): string {
  return KIND_WORDS[kind]
}

/** What a version left out and why, by kind: `Left out of this version: 2 special files.` */
export function skipsSentence(skipped: readonly SkipOut[]): string {
  const parts = (Object.keys(FORMS) as Kind[]).flatMap((kind) => {
    const count = skipped.filter((entry) => entry.kind === kind).length
    return count === 0
      ? []
      : [pluralize(count, FORMS[kind].one, FORMS[kind].other)]
  })
  return `Left out of this version: ${parts.join(', ')}.`
}

/**
 * One skipped path as given by the engine, with what it needs said: the path a case collision
 * collided with, or a submodule's target. A name is never normalised.
 */
export function skipDetail(entry: SkipOut): string {
  if (entry.target === null) return entry.path
  if (entry.kind === 'case-collision') {
    return `${entry.path} (collides with ${entry.target})`
  }
  if (entry.kind === 'submodule') {
    return `${entry.path} (${shortHash(entry.target)})`
  }
  return entry.path
}
