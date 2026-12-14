import { execFileSync } from 'node:child_process'
import { mkdtempSync, realpathSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { $, browser, expect } from '@wdio/globals'
import { repoRoot } from '../helpers.ts'

// The code map in the real Tauri window. The window is served from the app's own origin under the
// shell's CSP (`default-src 'self'`, no `blob:`), which is where the layout's worker has to start, so
// a map that is drawn here proves the worker runs under the CSP, and a `securitypolicyviolation`
// event on the page (what a blocked worker or script raises) says it did not need a way around it.
// The repository is a `py-ddd` copy added through the engine's API, on the e2e profile's data
// folder, and removed again at the end so the folder is left as it was found.

type Engine = { url: string; token: string }

describe('code map', () => {
  let folder: string | undefined
  let repositoryId: string | undefined

  after(async () => {
    if (repositoryId !== undefined) {
      await browser.tauri.execute(async ({ core }, id: string) => {
        const engine = (await core.invoke('engine_connection')) as Engine
        await fetch(`${engine.url}/api/repositories/${id}`, {
          method: 'DELETE',
          headers: { Authorization: `Bearer ${engine.token}` },
        })
      }, repositoryId)
    }
    if (folder !== undefined) rmSync(folder, { recursive: true, force: true })
  })

  it('the map renders in the Tauri window with the layout worker under the CSP', async () => {
    // a throwaway copy of the corpus's py-ddd, built the way the web suite builds its own
    const dir = realpathSync(
      mkdtempSync(path.join(tmpdir(), 'mage-e2e-desktop-')),
    )
    folder = dir
    execFileSync(
      'uv',
      [
        'run',
        'python',
        '-m',
        'mage_infra.testing.fixture_repos',
        dir,
        'py-ddd',
        '--copy',
        'desktop',
      ],
      { cwd: repoRoot, stdio: 'ignore' },
    )

    // every violation of the page's CSP from here on is kept for the end
    await browser.execute(() => {
      const kept: string[] = []
      ;(window as unknown as { cspViolations: string[] }).cspViolations = kept
      document.addEventListener('securitypolicyviolation', (event) => {
        kept.push(`${event.violatedDirective} ${event.blockedURI}`)
      })
    })

    const added = (await browser.tauri.execute(
      async ({ core }, repository: string) => {
        const engine = (await core.invoke('engine_connection')) as Engine
        const response = await fetch(`${engine.url}/api/repositories`, {
          method: 'POST',
          headers: {
            Authorization: `Bearer ${engine.token}`,
            'Content-Type': 'application/json',
          },
          body: JSON.stringify({ path: repository }),
        })
        return { status: response.status, body: await response.text() }
      },
      path.join(dir, 'py-ddd-desktop'),
    )) as { status: number; body: string }
    if (added.status !== 201) {
      throw new Error(
        `adding the repository answered ${added.status}: ${added.body}`,
      )
    }
    repositoryId = (JSON.parse(added.body) as { repository: { id: string } })
      .repository.id

    // straight to its workspace, through the app's router (a reload would drop the listener above,
    // and the worker starts as soon as the map arrives)
    await browser.execute((to: string) => {
      window.history.pushState({}, '', to)
      window.dispatchEvent(new PopStateEvent('popstate'))
    }, `/repos/${repositoryId}`)

    // a scan, then an index in the worker, then the layout: the first of each is cold
    // (matched by its first word: WebdriverIO does not take a comma inside an attribute value)
    const packageNode = $('[role="treeitem"][aria-label^="api"]')
    await packageNode.waitForExist({ timeout: 90_000 })
    // (a count and its noun are joined by a non-breaking space, which a name compares as a space)
    const label = await packageNode.getAttribute('aria-label')
    expect(label?.replace(/\s/g, ' ')).toBe('api, package, 3 modules')
    // on screen: a box with an area, inside the window (WebDriver's own notion of "displayed" does
    // not hold for a node of a canvas that is positioned by a transform)
    const box = await browser.execute(
      (element: HTMLElement) => {
        const { x, y, width, height } = element.getBoundingClientRect()
        return {
          width,
          height,
          inside:
            x >= 0 &&
            y >= 0 &&
            x + width <= window.innerWidth &&
            y + height <= window.innerHeight,
        }
      },
      await packageNode,
    )
    expect(box.width).toBeGreaterThan(0)
    expect(box.height).toBeGreaterThan(0)
    expect(box.inside).toBe(true)

    const violations = await browser.execute(
      () => (window as unknown as { cspViolations: string[] }).cspViolations,
    )
    expect(violations).toEqual([])
  })
})
