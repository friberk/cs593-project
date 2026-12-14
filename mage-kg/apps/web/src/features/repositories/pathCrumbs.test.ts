import { describe, expect, it } from 'vitest'
import { pathCrumbs } from './pathCrumbs'

describe('pathCrumbs', () => {
  it('starts at the filesystem root and adds one crumb per folder', () => {
    expect(pathCrumbs('/Users/ana/code')).toEqual([
      { name: '/', path: '/' },
      { name: 'Users', path: '/Users' },
      { name: 'ana', path: '/Users/ana' },
      { name: 'code', path: '/Users/ana/code' },
    ])
  })

  it('is only the root at the root', () => {
    expect(pathCrumbs('/')).toEqual([{ name: '/', path: '/' }])
  })

  it('keeps Windows drive roots', () => {
    expect(pathCrumbs('C:\\Users\\ana\\code')).toEqual([
      { name: 'C:\\', path: 'C:\\' },
      { name: 'Users', path: 'C:\\Users' },
      { name: 'ana', path: 'C:\\Users\\ana' },
      { name: 'code', path: 'C:\\Users\\ana\\code' },
    ])
  })

  it('is only the drive at a drive root', () => {
    expect(pathCrumbs('C:\\')).toEqual([{ name: 'C:\\', path: 'C:\\' }])
  })

  it('ignores a trailing separator', () => {
    expect(pathCrumbs('/Users/ana/code/')).toEqual([
      { name: '/', path: '/' },
      { name: 'Users', path: '/Users' },
      { name: 'ana', path: '/Users/ana' },
      { name: 'code', path: '/Users/ana/code' },
    ])
    expect(pathCrumbs('C:\\Users\\')).toEqual([
      { name: 'C:\\', path: 'C:\\' },
      { name: 'Users', path: 'C:\\Users' },
    ])
  })
})
