import { afterEach, describe, expect, it } from 'vitest'
import { installTauri, uninstallTauri } from '@/test/tauri'
import { pickFolder } from './pickFolder'

describe('pickFolder', () => {
  afterEach(uninstallTauri)

  it('asks the shell for one directory', async () => {
    const shell = installTauri({
      connection: 'missing',
      folderPicker: '/Users/ana/work/api',
    })

    await expect(pickFolder()).resolves.toBe('/Users/ana/work/api')

    expect(shell.pickerRequests).toHaveLength(1)
    expect(shell.pickerRequests[0]).toMatchObject({
      directory: true,
      multiple: false,
    })
  })

  it('returns null when cancelled', async () => {
    installTauri({ connection: 'missing', folderPicker: null })

    await expect(pickFolder()).resolves.toBeNull()
  })
})
