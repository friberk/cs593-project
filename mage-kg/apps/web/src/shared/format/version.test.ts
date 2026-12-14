import { describe, expect, it } from 'vitest'
import type { SkipOut, TreeOut } from '@/shared/api/generated/model'
import {
  formatBytes,
  isLargeFolder,
  LARGE_FOLDER_FILES,
  scanErrorShortWord,
  scanErrorWord,
  shortHash,
  sizeSentence,
  skipDetail,
  skipKindWord,
  skipsSentence,
} from './version'

const COMMIT = 'a1b2c3d4e5f60718293a4b5c6d7e8f9012345678'
const ROOT = '3f9a2c1d4e5f60718293a4b5c6d7e8f90123456789abcdef0123456789abcdef'

function tree(overrides: Partial<TreeOut> = {}): TreeOut {
  return {
    id: 'tre_1',
    root_hash: ROOT,
    file_count: 128,
    total_bytes: 2_097_152,
    ...overrides,
  }
}

describe('formatBytes', () => {
  // The number and its unit never part at a line break.
  it.each([
    [0, '0\u00a0B'],
    [512, '512\u00a0B'],
    [1024, '1\u00a0KiB'],
    [1536, '1.5\u00a0KiB'],
    [2_097_152, '2\u00a0MiB'],
    [5_368_709_120, '5\u00a0GiB'],
    [1_099_511_627_776, '1\u00a0TiB'],
  ])('writes %i bytes as %s', (bytes, text) => {
    expect(formatBytes(bytes)).toBe(text)
  })

  it('rounds to one decimal', () => {
    expect(formatBytes(1_234_567)).toBe('1.2\u00a0MiB')
  })
})

describe('sizeSentence', () => {
  it('counts files and bytes', () => {
    expect(sizeSentence(128, 2_097_152)).toBe('128\u00a0files · 2\u00a0MiB')
  })

  it('uses the singular for one file', () => {
    expect(sizeSentence(1, 12)).toBe('1\u00a0file · 12\u00a0B')
  })

  it('groups thousands of files', () => {
    expect(sizeSentence(12_345, 1024)).toBe('12,345\u00a0files · 1\u00a0KiB')
  })

  it('says 0 files for an empty folder', () => {
    expect(sizeSentence(0, 0)).toBe('0\u00a0files · 0\u00a0B')
  })
})

describe('shortHash', () => {
  it('keeps the first seven characters of a commit', () => {
    expect(shortHash('0123456789abcdef0123456789abcdef01234567')).toBe(
      '0123456',
    )
  })

  it('keeps a sha256 commit to seven too', () => {
    expect(
      shortHash(
        '454629c0b34702b680c8378d95991ef418502e76a8aa4fe64a300b2623bcfd40',
      ),
    ).toBe('454629c')
  })
})

describe('isLargeFolder', () => {
  it('is false at 100,000 files', () => {
    expect(isLargeFolder(tree({ file_count: LARGE_FOLDER_FILES }))).toBe(false)
  })

  it('is true above 100,000 files', () => {
    expect(isLargeFolder(tree({ file_count: LARGE_FOLDER_FILES + 1 }))).toBe(
      true,
    )
  })

  it('is false before the first scan', () => {
    expect(isLargeFolder(null)).toBe(false)
  })
})

describe('scanErrorWord', () => {
  it.each([
    ['folder-missing', 'Folder missing'],
    ['folder-unreadable', 'Folder unreadable'],
    ['internal-error', 'Failed'],
  ])('writes %s as %s', (type, word) => {
    expect(scanErrorWord(type)).toBe(word)
  })

  it('shows a type it has no word for as itself', () => {
    expect(scanErrorWord('constructor')).toBe('constructor')
  })
})

describe('scanErrorShortWord', () => {
  it.each([
    ['folder-missing', 'Missing'],
    ['folder-unreadable', 'Unreadable'],
    ['internal-error', 'Failed'],
  ])('writes %s as %s where there is little room', (type, word) => {
    expect(scanErrorShortWord(type)).toBe(word)
  })

  it('shows a type it has no word for as itself', () => {
    expect(scanErrorShortWord('constructor')).toBe('constructor')
  })
})

describe('skipsSentence', () => {
  const skip = (kind: SkipOut['kind'], path = 'p'): SkipOut => ({
    kind,
    path,
    target: null,
  })

  it('counts each kind, in a fixed order, and omits kinds with none', () => {
    expect(
      skipsSentence([
        skip('case-collision'),
        skip('special-file'),
        skip('special-file'),
        skip('submodule'),
      ]),
    ).toBe(
      'Left out of this version: 1\u00a0submodule, 2\u00a0special files, 1\u00a0path that differs only in letter case.',
    )
  })

  it.each([
    ['submodule', '1\u00a0submodule'],
    ['nested-repository', '1\u00a0nested repository'],
    ['special-file', '1\u00a0special file'],
    ['unencodable-name', '1\u00a0path whose name MAGE cannot encode'],
    ['case-collision', '1\u00a0path that differs only in letter case'],
    ['unstable', '1\u00a0file that kept changing'],
    ['unreadable', '1\u00a0unreadable file'],
    ['not-downloaded', '1\u00a0file that is not downloaded'],
  ] as const)('names one %s', (kind, text) => {
    expect(skipsSentence([skip(kind)])).toBe(
      `Left out of this version: ${text}.`,
    )
  })

  it('uses the plural forms by count', () => {
    expect(
      skipsSentence([skip('nested-repository'), skip('nested-repository')]),
    ).toBe('Left out of this version: 2\u00a0nested repositories.')
  })

  it('groups thousands', () => {
    const many = Array.from({ length: 1200 }, () => skip('special-file'))
    expect(skipsSentence(many)).toBe(
      'Left out of this version: 1,200\u00a0special files.',
    )
  })
})

describe('skipKindWord', () => {
  it.each([
    ['submodule', 'submodule'],
    ['nested-repository', 'nested repository'],
    ['special-file', 'special file'],
    ['unencodable-name', 'unencodable name'],
    ['case-collision', 'case collision'],
    ['unstable', 'unstable file'],
    ['unreadable', 'unreadable file'],
    ['not-downloaded', 'not downloaded'],
  ] as const)('names %s as %s', (kind, word) => {
    expect(skipKindWord(kind)).toBe(word)
  })
})

describe('skipDetail', () => {
  it('shows a path as given', () => {
    expect(
      skipDetail({ kind: 'special-file', path: 'run/app.sock', target: null }),
    ).toBe('run/app.sock')
  })

  it('shows the colliding path of a case collision', () => {
    expect(
      skipDetail({
        kind: 'case-collision',
        path: 'Readme.md',
        target: 'README.md',
      }),
    ).toBe('Readme.md (collides with README.md)')
  })

  it('a submodule skip names its target without the word commit', () => {
    expect(
      skipDetail({ kind: 'submodule', path: 'vendor/lib', target: COMMIT }),
    ).toBe('vendor/lib (a1b2c3d)')
  })

  it('keeps a submodule without a target to its path', () => {
    expect(
      skipDetail({ kind: 'submodule', path: 'vendor/lib', target: null }),
    ).toBe('vendor/lib')
  })

  it('keeps the replacement characters of a name that was not valid UTF-8', () => {
    expect(
      skipDetail({
        kind: 'unencodable-name',
        path: 'bad�name',
        target: null,
      }),
    ).toBe('bad�name')
  })
})
