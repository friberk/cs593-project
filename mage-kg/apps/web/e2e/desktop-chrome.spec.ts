import { expect, type Page, test } from '@playwright/test'
import { TRAFFIC_LIGHT_KEEP_OUT } from '../src/shared/platform/desktop.ts'
import { appMounted } from './app.ts'
import { AUTHORIZATION } from './engine.ts'
import { seedRepository } from './seed.ts'

// The desktop shell floats the macOS traffic lights over the top-left of the page. No control may
// sit under them. The page cannot tell it is in a window without Tauri, so these tests mark the
// document the way `markDesktop` does and look at the real layout in each engine.

// The sidebar slides and the sheet fades in; reduced motion makes layout settle at once.
test.use({ reducedMotion: 'reduce' })

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    const mark = () => document.documentElement.setAttribute('data-desktop', '')
    if (document.documentElement) {
      mark()
      return
    }
    new MutationObserver((_records, observer) => {
      if (!document.documentElement) return
      mark()
      observer.disconnect()
    }).observe(document, { childList: true })
  })
})

async function openLanding(page: Page, size = { width: 1440, height: 900 }) {
  await page.setViewportSize(size)
  await page.goto('/')
  await appMounted(page)
  await expect(page.locator('html')).toHaveAttribute('data-desktop', '')
}

async function expectRail(page: Page) {
  await expect(page.locator('[data-slot="sidebar"]')).toHaveAttribute(
    'data-state',
    'collapsed',
  )
}

interface Control {
  name: string
  x: number
  right: number
  y: number
  bottom: number
}

// Every visible button, link and role=button, with its box.
async function visibleControls(page: Page): Promise<Control[]> {
  return await page
    .locator('button, a, [role=button]')
    .evaluateAll((elements) =>
      elements.flatMap((element) => {
        const box = element.getBoundingClientRect()
        const style = getComputedStyle(element)
        // A dialog's focus guards are 1 px clipped tab stops, not controls anyone can see.
        const shown =
          !element.hasAttribute('data-base-ui-focus-guard') &&
          box.width > 0 &&
          box.height > 0 &&
          style.visibility === 'visible' &&
          style.display !== 'none'
        return shown
          ? [
              {
                name:
                  element.getAttribute('aria-label') ??
                  element.textContent?.trim() ??
                  element.tagName,
                x: box.x,
                y: box.y,
                right: box.right,
                bottom: box.bottom,
              },
            ]
          : []
      }),
    )
}

// Resolves once no control has moved for a run of frames: the sidebar's width transition and the
// sheet's slide-in both outlive the interaction that starts them, and `getAnimations()` cannot see
// every one of them. Only the chrome is watched (the header, the sidebar and a sheet or dialog), and
// in it not what the repositories change: the engine is shared, so other journeys add, scan and
// remove repositories all the time. That is their rows (a link and a menu button each) and the Add
// button, which the group's count of them nudges by a fraction of a pixel. The page behind, which
// moves as its content does, is not the chrome under test either.
async function waitForLayoutToSettle(page: Page) {
  await page.evaluate(
    () =>
      new Promise<void>((resolve) => {
        const FRAMES = 20
        let previous = ''
        let steady = 0
        const check = () => {
          const current = [
            ...document.querySelectorAll(
              'header :is(button, a), [data-slot="sidebar-container"] :is(button, a), [role="dialog"] :is(button, a)',
            ),
          ]
            .filter(
              (element) =>
                !element.matches(
                  'a[href^="/repos/"], [aria-label^="More for "], [aria-label="Add repository"]',
                ),
            )
            .map((element) => JSON.stringify(element.getBoundingClientRect()))
            .join()
          steady = current === previous ? steady + 1 : 0
          previous = current
          if (steady >= FRAMES) resolve()
          else requestAnimationFrame(check)
        }
        check()
      }),
  )
}

// The visible controls that overlap the traffic lights' keep-out corner, once the layout is still.
async function controlsUnderTheLights(page: Page) {
  const { width, height } = TRAFFIC_LIGHT_KEEP_OUT
  await waitForLayoutToSettle(page)
  const controls = await visibleControls(page)
  expect(controls.length).toBeGreaterThan(0)
  return controls
    .filter((c) => c.x < width && c.right > 0 && c.y < height && c.bottom > 0)
    .map((c) => `${c.name} at ${Math.round(c.x)},${Math.round(c.y)}`)
}

test.describe('desktop title bar', () => {
  // The engine is shared by every browser project, so the repository list changes under any test
  // that waits for the layout to stand still: it is the chrome that must settle, not the list. This
  // one makes the page's own list change, one answer for each frame, and leaves the engine alone.
  test('settles while the repository list keeps changing', async ({
    page,
    request,
  }, testInfo) => {
    await seedRepository(request, testInfo.project.name)
    // the list as the engine has it, asked for once: every answer after is the page's own
    const answer = await request.get('/api/repositories', {
      headers: AUTHORIZATION,
    })
    const known: { id: string; name: string }[] = await answer.json()
    let served = 0
    await page.route('**/api/repositories', async (route) => {
      if (route.request().method() !== 'GET') return route.fallback()
      served += 1
      const extra =
        served % 2 === 0
          ? []
          : [
              {
                ...known[0],
                id: `repo_churn_${served}`,
                name: `churn-${served}`,
              },
            ]
      await route.fulfill({ json: [...known, ...extra] }).catch(() => {})
    })
    await openLanding(page)
    let changing = true
    const churn = (async () => {
      while (changing) {
        // a refocus asks for the list again, and the next answer is not the last one
        await page.evaluate(
          () =>
            new Promise<void>((resolve) =>
              requestAnimationFrame(() => {
                window.dispatchEvent(new Event('visibilitychange'))
                resolve()
              }),
            ),
        )
      }
    })()

    try {
      await waitForLayoutToSettle(page)
      expect(served, 'the list was answered over and over').toBeGreaterThan(3)
    } finally {
      changing = false
      await churn
      await page.unrouteAll({ behavior: 'ignoreErrors' })
    }
  })

  test('keeps controls clear of the traffic lights with the sidebar open', async ({
    page,
  }) => {
    await openLanding(page)

    expect(await controlsUnderTheLights(page)).toEqual([])
  })

  test('keeps controls clear of the traffic lights when the sidebar is the icon rail', async ({
    page,
  }) => {
    await openLanding(page)
    await page.keyboard.press('ControlOrMeta+b')
    await expectRail(page)

    expect(await controlsUnderTheLights(page)).toEqual([])
  })

  test('keeps the sidebar header inside the icon rail', async ({ page }) => {
    await openLanding(page)
    await page.keyboard.press('ControlOrMeta+b')
    await expectRail(page)
    await waitForLayoutToSettle(page)

    const rail = await page
      .locator('[data-slot="sidebar-container"]')
      .boundingBox()
    const header = await page
      .locator('[data-slot="sidebar-header"]')
      .boundingBox()
    expect(rail).not.toBeNull()
    expect(header).not.toBeNull()
    // The header's left inset for the lights must not widen it past the rail it sits in.
    expect((header?.x ?? 0) + (header?.width ?? 0)).toBeLessThanOrEqual(
      (rail?.x ?? 0) + (rail?.width ?? 0),
    )
  })

  test('keeps controls clear of the traffic lights when the sidebar is a sheet', async ({
    page,
  }) => {
    await openLanding(page, { width: 700, height: 900 })

    expect(await controlsUnderTheLights(page)).toEqual([])
  })

  test('opens the sidebar sheet below the traffic lights as well', async ({
    page,
  }) => {
    await openLanding(page, { width: 700, height: 900 })
    await page.getByRole('button', { name: 'Toggle sidebar' }).click()
    await expect(page.getByRole('link', { name: 'MAGE' })).toBeVisible()

    expect(await controlsUnderTheLights(page)).toEqual([])
  })

  for (const colorScheme of ['light', 'dark'] as const) {
    test.describe(`in the ${colorScheme} theme`, () => {
      test.use({ colorScheme })

      test('lets the header strip run unbroken under the lights over the icon rail', async ({
        page,
      }) => {
        await openLanding(page)
        await page.keyboard.press('ControlOrMeta+b')
        await expectRail(page)
        await waitForLayoutToSettle(page)

        // The rail's right hairline and its grey surface must stop at the strip's bottom edge: the
        // topmost thing on the rail's edge (and under the lights) is the strip itself, painted in
        // the same surface as the shell header.
        const { onEdge, underLights, shellBackground } = await page.evaluate(
          ({ stripHeight }) => {
            const rail = document
              .querySelector('[data-slot="sidebar-container"]')
              ?.getBoundingClientRect()
            const shell = document.querySelector('header')
            if (!rail || !shell) throw new Error('shell not rendered')
            const paintedBehind = (element: Element | null): string => {
              for (let el = element; el; el = el.parentElement) {
                const { backgroundColor } = getComputedStyle(el)
                if (backgroundColor !== 'rgba(0, 0, 0, 0)')
                  return backgroundColor
              }
              return 'rgba(0, 0, 0, 0)'
            }
            const strips = ['[data-slot="sidebar-header"]', 'header']
            const stripAt = (x: number, y: number) =>
              strips.find((selector) =>
                document.elementFromPoint(x, y)?.closest(selector),
              ) ?? document.elementFromPoint(x, y)?.tagName
            const edgeX = rail.right - 0.5
            const onEdge: Array<string | undefined> = []
            for (let y = 0.5; y < stripHeight; y += 4) {
              onEdge.push(stripAt(edgeX, y))
            }
            const under = document.elementFromPoint(40, 24)
            return {
              onEdge,
              underLights: under
                ? getComputedStyle(
                    under.closest('[data-slot="sidebar-header"]') ?? under,
                  ).backgroundColor
                : null,
              // The shell header is transparent: its surface is whatever the page paints behind it.
              shellBackground: paintedBehind(shell),
            }
          },
          { stripHeight: TRAFFIC_LIGHT_KEEP_OUT.height },
        )

        expect(new Set(onEdge)).toEqual(
          new Set(['[data-slot="sidebar-header"]']),
        )
        expect(underLights).not.toBeNull()
        expect(underLights).toBe(shellBackground)
      })

      test('puts the sidebar header and shell header hairlines on one line', async ({
        page,
      }) => {
        for (const rail of [false, true]) {
          await openLanding(page)
          if (rail) {
            await page.keyboard.press('ControlOrMeta+b')
            await expectRail(page)
          }
          await waitForLayoutToSettle(page)

          const sidebarHeader = await page
            .locator('[data-slot="sidebar-header"]')
            .boundingBox()
          const shellHeader = await page.locator('header').boundingBox()
          expect(sidebarHeader).not.toBeNull()
          expect(shellHeader).not.toBeNull()
          expect((sidebarHeader?.y ?? 0) + (sidebarHeader?.height ?? 0)).toBe(
            (shellHeader?.y ?? 0) + (shellHeader?.height ?? 0),
          )
        }
      })
    })
  }

  // Enough of the Tauri shell for the page to ask it about the engine, which is in `state`.
  async function pretendTheEngine(
    page: Page,
    state: 'starting' | 'failed',
    reason: string | null = null,
  ) {
    await page.addInitScript(
      ({ state, reason }) => {
        Object.assign(globalThis, {
          isTauri: true,
          __TAURI_INTERNALS__: {
            transformCallback: () => 1,
            invoke: (command: string) =>
              command === 'engine_connection'
                ? Promise.resolve({ state, url: null, token: null, reason })
                : Promise.reject(`Command ${command} not found`),
          },
        })
      },
      { state, reason },
    )
  }

  // The alert's glyph and title, and the strip they sit under, as boxes.
  async function alertBoxes(page: Page) {
    const region = page.getByRole('region', { name: 'Alerts' })
    await expect(region).toContainText('Starting engine…')
    await waitForLayoutToSettle(page)
    const box = async (locator: ReturnType<Page['locator']>) => {
      const found = await locator.boundingBox()
      expect(found).not.toBeNull()
      return found as NonNullable<typeof found>
    }
    return {
      header: await box(page.locator('header')),
      region: await box(region),
      glyph: await box(region.locator('svg').first()),
      title: await box(region.getByText('Starting engine…')),
    }
  }

  function overlapsTheLights(box: {
    x: number
    y: number
    width: number
    height: number
  }) {
    const { width, height } = TRAFFIC_LIGHT_KEEP_OUT
    return (
      box.x < width &&
      box.x + box.width > 0 &&
      box.y < height &&
      box.y + box.height > 0
    )
  }

  test('keeps an engine alert out from under the traffic lights with the sidebar open and as the icon rail', async ({
    page,
  }) => {
    await pretendTheEngine(page, 'starting')
    await openLanding(page)
    for (const rail of [false, true]) {
      if (rail) {
        await page.keyboard.press('ControlOrMeta+b')
        await expectRail(page)
      }
      const { header, region, glyph, title } = await alertBoxes(page)

      // the strip keeps the title bar, and the alert is drawn under it
      expect(header.y).toBe(0)
      expect(region.y).toBeGreaterThanOrEqual(header.y + header.height)
      expect(overlapsTheLights(glyph), 'the alert glyph').toBe(false)
      expect(overlapsTheLights(title), 'the alert title').toBe(false)
    }
  })

  test('keeps an engine alert out from under the traffic lights when the sidebar is a sheet', async ({
    page,
  }) => {
    await pretendTheEngine(page, 'starting')
    await openLanding(page, { width: 390, height: 800 })

    const { header, region, glyph, title } = await alertBoxes(page)

    expect(header.y).toBe(0)
    expect(region.y).toBeGreaterThanOrEqual(header.y + header.height)
    expect(overlapsTheLights(glyph), 'the alert glyph').toBe(false)
    expect(overlapsTheLights(title), 'the alert title').toBe(false)
  })

  test('wraps a long console-log path inside the engine alert', async ({
    page,
  }) => {
    // No spaces, as on Linux and Windows: only an anywhere-break can wrap this.
    const reason =
      'The engine exited with code 2 (a usage error, or uv failing before the engine started). ' +
      'See /home/ada-lovelace/.local/share/mage/profiles/default/logs/engine-console.log'
    await pretendTheEngine(page, 'failed', reason)
    // Phone width, where an unbroken path of this length cannot fit on a line.
    await page.setViewportSize({ width: 390, height: 800 })
    await page.goto('/')

    const alert = page
      .getByRole('region', { name: 'Alerts' })
      .getByRole('alert')
    await expect(alert).toContainText('Engine not running')
    await expect(alert).toContainText(reason)

    const { right, overflow } = await alert.evaluate((element) => ({
      right: element.getBoundingClientRect().right,
      overflow: element.scrollWidth - element.clientWidth,
    }))
    expect(right).toBeLessThanOrEqual(390)
    expect(overflow).toBeLessThanOrEqual(0)
  })
})
