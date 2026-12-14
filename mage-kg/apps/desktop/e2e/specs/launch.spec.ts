import { $, browser, expect } from '@wdio/globals'

// The shell says nothing while all is well, so ready is: the sidebar's Repositories group has
// loaded its list (a row, or its own "No repositories yet"; a list that failed also stops being
// busy, so busy alone proves nothing), and no alert is showing.
const repositories = () =>
  $('nav[aria-label="Main"] [role="group"][aria-label="Repositories"]')
const alerts = () => $('section[aria-label="Alerts"]')

const COLD_START = 120_000

describe('launch', () => {
  it('the window opens on the MAGE shell', async () => {
    await expect(browser).toHaveTitle('MAGE')
    // main.tsx tags the root only inside the Tauri window, never in a browser.
    await expect($('html')).toHaveAttribute('data-desktop')
    await expect(repositories()).toBeDisplayed()
  })

  it('the repositories load and the shell shows no alert', async () => {
    // A cold start resolves uv and boots the engine before the list can load.
    await expect(repositories()).toHaveAttribute('aria-busy', 'false', {
      wait: COLD_START,
    })
    await browser.waitUntil(
      async () => {
        const group = repositories()
        const rows = await group.$$('a')
        return (
          (await rows.length) > 0 ||
          (await group.getText()).includes('No repositories yet')
        )
      },
      {
        timeout: COLD_START,
        timeoutMsg:
          'the Repositories group never showed a row or its empty line',
      },
    )
    await expect(repositories()).not.toHaveText(
      expect.stringContaining('Could not load repositories'),
    )
    await expect(alerts()).not.toBeExisting()
  })
})
