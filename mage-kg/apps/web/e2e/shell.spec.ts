import { expect, type Locator, type Page } from '@playwright/test'
import { appMounted } from './app.ts'
import { holdScan } from './hold.ts'
import {
  addFixture,
  LONG_NAME_VARIANT,
  seedName,
  seedRepository,
  test,
} from './seed.ts'
import { shellReady } from './shell.ts'

// The engine is shared by every browser project, so a spec never assumes how many repositories it
// holds. Specs that need one take `repositoryId`: this project's own Ready fixture repository.

test.describe('landing', () => {
  test('invites you to add a repository and opens the dialog for it', async ({
    page,
  }) => {
    await page.goto('/')

    await appMounted(page)
    // The button is drawn once the list has loaded; until then the page shows a skeleton.
    await shellReady(page)
    const add = page
      .getByRole('main')
      .getByRole('button', { name: 'Add repository' })
    await expect(add).toBeEnabled()
    await add.click()
    await expect(
      page.getByRole('dialog', { name: 'Add repository' }),
    ).toBeVisible()
  })

  test('lists the keyboard shortcuts', async ({ page }) => {
    await page.goto('/')

    const shortcuts = page.getByRole('region', { name: 'Keyboard shortcuts' })
    for (const row of ['Open the command palette', 'Toggle the sidebar']) {
      await expect(shortcuts.getByText(row)).toBeVisible()
    }
    // the details card follows the selection and the panes no longer resize: no keys for either
    await expect(shortcuts.getByText('Toggle the inspector')).toHaveCount(0)
    await expect(shortcuts.getByText('Resize the panes')).toHaveCount(0)
  })

  test('shows the sidebar with the repository list and its Add action', async ({
    page,
    repositoryId,
  }, testInfo) => {
    await page.goto('/')
    await shellReady(page)

    const sidebar = page.getByRole('navigation', { name: 'Main' })
    await expect(sidebar.getByText('MAGE')).toBeVisible()
    // The list has loaded once this project's seed repository has its row; the group's label then
    // ends in the count of repositories, with no space between (`Repositories24`).
    await expect(
      sidebar.getByRole('link', {
        name: new RegExp(`^${seedName(testInfo.project.name)}\\b`),
      }),
    ).toBeVisible()
    expect(repositoryId).toMatch(/^repo_/)
    await expect(sidebar.getByText(/^Repositories\d+$/)).toBeVisible()
    await expect(
      sidebar.getByRole('button', { name: 'Add repository' }),
    ).toBeEnabled()
  })
})

test.describe('sidebar', () => {
  test('shows the Search shortcut only while the row is hovered or focused', async ({
    page,
  }) => {
    await page.goto('/')
    await shellReady(page)
    const search = page
      .getByRole('navigation', { name: 'Main' })
      .getByRole('button', { name: 'Search', exact: true })
    const keys = search.locator('[data-slot="kbd-group"]')
    const opacity = () => keys.evaluate((el) => getComputedStyle(el).opacity)

    await expect(search).toHaveAttribute('aria-keyshortcuts', /\+K$/)
    await expect.poll(opacity).toBe('0')

    await search.hover()
    await expect.poll(opacity).toBe('1')

    await page.mouse.move(600, 400)
    await expect.poll(opacity).toBe('0')

    await search.focus()
    await expect(search).toBeFocused()
    await expect.poll(opacity).toBe('1')
  })

  test('keeps the footer in view while the repository list scrolls', async ({
    page,
    repositoryId,
  }) => {
    expect(repositoryId).toMatch(/^repo_/)
    // Short enough that the Search row and the group label alone overflow the list.
    await page.setViewportSize({ width: 1280, height: 200 })
    await page.goto('/')
    await shellReady(page)
    const settings = page.getByRole('button', { name: 'Settings' })
    const toggle = page.getByRole('button', { name: /^Switch to \w+ theme$/ })
    await expect(settings).toBeInViewport()
    await expect(toggle).toBeInViewport()

    const list = page.locator('[data-slot="sidebar-content"]')
    expect(
      await list.evaluate((el) => el.scrollHeight - el.clientHeight),
    ).toBeGreaterThan(0)
    await list.evaluate((el) => {
      el.scrollTop = el.scrollHeight
    })
    await expect(settings).toBeInViewport()
    await expect(toggle).toBeInViewport()
  })

  test('puts the sidebar and shell header hairlines on one line', async ({
    page,
  }) => {
    await page.goto('/')
    await shellReady(page)
    const bottom = async (selector: string) => {
      const box = await page.locator(selector).first().boundingBox()
      expect(box, `${selector} is on the page`).not.toBeNull()
      return (box?.y ?? 0) + (box?.height ?? 0)
    }
    expect(await bottom('[data-slot="sidebar-header"]')).toBe(
      await bottom('header'),
    )
  })
})

test.describe('workspace', () => {
  test('shows the code map across the work area, with no column beside it', async ({
    page,
    repositoryId,
  }, testInfo) => {
    await page.goto(`/repos/${repositoryId}`)

    await expect(
      page.getByRole('heading', {
        level: 1,
        name: seedName(testInfo.project.name),
      }),
    ).toBeAttached()
    await expect(page.getByRole('region', { name: 'Code map' })).toBeVisible()
    // models are layers on this one canvas (Phase 5A), never a pane of their own
    await expect(page.getByRole('region', { name: 'Model' })).toHaveCount(0)
    // the selected node's details float over the map: nothing is reserved for them until then
    await expect(page.getByRole('complementary')).toHaveCount(0)
    await expect(page.getByRole('separator', { name: /resize/i })).toHaveCount(
      0,
    )
    // a Ready repository can be derived: the button is live (it is unavailable only while the
    // repository is being scanned, not yet indexed, or being derived)
    await expect(
      page.getByRole('button', { name: 'Derive models' }),
    ).toBeEnabled()
  })

  test('has no inspector toggle in the header', async ({
    page,
    repositoryId,
  }) => {
    await page.goto(`/repos/${repositoryId}`)
    await expect(page.getByRole('region', { name: 'Code map' })).toBeVisible()

    await expect(
      page.getByRole('button', { name: 'Toggle inspector' }),
    ).toHaveCount(0)
  })
})

test.describe('workspace at 390px', () => {
  test.use({ viewport: { width: 390, height: 800 } })

  test('keeps Derive models visible while a long repository name truncates', async ({
    page,
    request,
  }, testInfo) => {
    const project = testInfo.project.name
    const repositoryId = await seedRepository(
      request,
      project,
      LONG_NAME_VARIANT,
    )
    const name = seedName(project, LONG_NAME_VARIANT)
    await page.goto(`/repos/${repositoryId}`)
    const crumbs = page.getByRole('navigation', { name: 'breadcrumb' })
    const repository = crumbs.getByText(name)
    const derive = page.getByRole('button', { name: 'Derive models' })

    await expect(repository).toBeVisible()
    await expect(derive).toBeVisible()
    const [repositoryBox, deriveBox] = await Promise.all([
      repository.boundingBox(),
      derive.boundingBox(),
    ])
    expect(repositoryBox).not.toBeNull()
    expect(deriveBox).not.toBeNull()
    // Side by side: the truncated name ends before Derive models begins.
    expect(
      (repositoryBox?.x ?? 0) + (repositoryBox?.width ?? 0),
    ).toBeLessThanOrEqual(deriveBox?.x ?? 0)
    // Nothing pushed past the viewport.
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBe(true)
    // The repository name gives way first.
    expect(
      await repository.evaluate((el) => el.scrollWidth > el.clientWidth),
    ).toBe(true)
  })
})

for (const colorScheme of ['light', 'dark'] as const) {
  test.describe(`unavailable primary action in ${colorScheme} mode`, () => {
    test.use({ colorScheme })

    // Reads the button's own resolved colours. The outline variant's surface is resolved through a
    // probe element that wears the variant's own dark tint (`dark:bg-input/30`, transparent in light
    // mode), laid over `--background`, so the comparison is between computed colours, whatever syntax
    // the tokens use. A surface with some alpha is composited over the page before it is compared or
    // measured: that is the colour the eye sees.
    async function paint(button: Locator) {
      return button.evaluate((el) => {
        const canvas = document.createElement('canvas')
        canvas.width = 1
        canvas.height = 1
        const context = canvas.getContext('2d', { willReadFrequently: true })
        if (context === null) throw new Error('no 2d canvas')
        const rgba = (css: string) => {
          context.clearRect(0, 0, 1, 1)
          // An unparseable colour leaves the previous fill in place, which would make a check pass on stale
          // data; start from a sentinel and fail if it survives.
          context.fillStyle = '#010203'
          context.fillStyle = css
          if (context.fillStyle === '#010203') {
            throw new Error(`Unparseable colour: ${css}`)
          }
          context.fillRect(0, 0, 1, 1)
          return Array.from(context.getImageData(0, 0, 1, 1).data)
        }
        const over = (top: number[], below: number[]) => {
          const alpha = (top[3] ?? 255) / 255
          return [0, 1, 2].map((channel) =>
            Math.round(
              (top[channel] ?? 0) * alpha + (below[channel] ?? 0) * (1 - alpha),
            ),
          )
        }
        const luminance = ([r, g, b]: number[]) => {
          const [lr, lg, lb] = [r, g, b].map((channel) => {
            const c = (channel ?? 0) / 255
            return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
          })
          return 0.2126 * (lr ?? 0) + 0.7152 * (lg ?? 0) + 0.0722 * (lb ?? 0)
        }
        const style = getComputedStyle(el)
        const page = document.createElement('div')
        page.style.backgroundColor = 'var(--background)'
        const variant = document.createElement('div')
        variant.className = 'dark:bg-input/30'
        document.body.append(page, variant)
        const ground = rgba(getComputedStyle(page).backgroundColor)
        const expected = over(
          rgba(getComputedStyle(variant).backgroundColor),
          ground,
        )
        page.remove()
        variant.remove()
        const surface = over(rgba(style.backgroundColor), ground)
        const text = rgba(style.color)
        const [hi, lo] = [luminance(surface), luminance(text)].sort(
          (x, y) => y - x,
        )
        return {
          surface,
          expected,
          // an outline button has a hairline: a width and a colour that is not transparent
          border: {
            width: style.borderTopWidth,
            alpha: rgba(style.borderTopColor)[3] ?? 0,
          },
          opacity: style.opacity,
          contrast: ((hi ?? 0) + 0.05) / ((lo ?? 0) + 0.05),
        }
      })
    }

    async function expectReadableOutline(button: Locator) {
      await expect(button).toHaveAttribute('aria-disabled', 'true')
      for (const hovered of [false, true]) {
        if (hovered) await button.hover()
        const { surface, expected, border, opacity, contrast } =
          await paint(button)
        // the outline variant's surface, idle and hovered (a disabled one takes no hover tint), to
        // within the rounding of a channel
        const drift = Math.max(
          ...surface.map((channel, index) =>
            Math.abs(channel - (expected[index] ?? 0)),
          ),
        )
        expect(
          drift,
          `the surface ${surface} is the outline variant's ${expected}`,
        ).toBeLessThanOrEqual(2)
        expect(border.width).toBe('1px')
        expect(border.alpha, 'the hairline is drawn').toBeGreaterThan(0)
        expect(opacity).toBe('1')
        expect(contrast).toBeGreaterThanOrEqual(4.5)
      }
    }

    test('Derive models reads as a quiet outline button, not a faded primary, while it is unavailable', async ({
      page,
      request,
    }, testInfo) => {
      // The unavailable state, reached honestly: a repository whose first scan is held open at
      // its List files step (the `git` shim, `hold.ts`) is being scanned, so the button says
      // `Available once the scan finishes`. The hold is made before the folder is added, and each
      // theme has a copy of its own: a repository whose scan was released is Ready for good.
      const name = seedName(testInfo.project.name, `held-look-${colorScheme}`)
      const hold = holdScan(name)
      try {
        const id = await addFixture(request, name)
        await page.goto(`/repos/${id}`)
        const derive = page.getByRole('button', { name: 'Derive models' })
        await expect(derive).toBeVisible()

        await expectReadableOutline(derive)
      } finally {
        hold.release()
      }
    })
  })
}

for (const colorScheme of ['light', 'dark'] as const) {
  test.describe(`modal scrim in ${colorScheme} mode`, () => {
    test.use({ colorScheme })

    // The dialog and the sheet each draw a backdrop. They must be the same plain half-black wash,
    // with no blur, so a modal looks the same whichever way it was opened.
    async function scrimOf(
      page: Page,
      slot: 'dialog-overlay' | 'sheet-overlay',
    ) {
      const overlay = page.locator(`[data-slot="${slot}"]`)
      await expect(overlay).toBeVisible()
      return overlay.evaluate((el) => {
        const style = getComputedStyle(el)
        // Browsers serialise the colour in different spaces (oklab, color(srgb), rgba), so read the
        // sRGB pixel it paints instead of comparing strings.
        const canvas = document.createElement('canvas')
        canvas.width = 1
        canvas.height = 1
        const context = canvas.getContext('2d', { willReadFrequently: true })
        if (context === null) throw new Error('no 2d canvas')
        // An unparseable colour leaves the previous fill in place, which would make a check pass on stale
        // data; start from a sentinel and fail if it survives.
        context.fillStyle = '#010203'
        context.fillStyle = style.backgroundColor
        if (context.fillStyle === '#010203') {
          throw new Error(`Unparseable colour: ${style.backgroundColor}`)
        }
        context.fillRect(0, 0, 1, 1)
        const [red, green, blue, alpha] = context.getImageData(0, 0, 1, 1).data
        return {
          backgroundColor: `rgba(${red}, ${green}, ${blue}, ${Math.round((alpha / 255) * 100) / 100})`,
          backdropFilter: style.backdropFilter,
        }
      })
    }

    test('the command palette backdrop is a plain 50% black', async ({
      page,
    }) => {
      await page.goto('/')
      await appMounted(page)
      await page.keyboard.press('ControlOrMeta+k')
      await expect(
        page.getByRole('dialog', { name: 'Command palette' }),
      ).toBeVisible()

      expect(await scrimOf(page, 'dialog-overlay')).toEqual({
        backgroundColor: 'rgba(0, 0, 0, 0.5)',
        backdropFilter: 'none',
      })
    })

    test('the sidebar sheet backdrop at 390px is the same plain 50% black', async ({
      page,
    }) => {
      await page.setViewportSize({ width: 390, height: 800 })
      await page.goto('/')
      await page.getByRole('button', { name: 'Toggle sidebar' }).click()
      await expect(page.getByRole('dialog')).toBeVisible()

      expect(await scrimOf(page, 'sheet-overlay')).toEqual({
        backgroundColor: 'rgba(0, 0, 0, 0.5)',
        backdropFilter: 'none',
      })
    })
  })
}

test.describe('keyboard-only navigation', () => {
  type Stop = {
    role: string
    name: string
    focusVisible: boolean
    indicator: boolean
    // The weakest contrast among the focus indicator's colours (the ring or outline that appears on
    // focus) against the nearest opaque ancestor background; null when there is no indicator.
    contrast: number | null
  }

  // Records how every focusable element looks at rest, with transitions off so that a style read
  // straight after focus is the end state, not the first frame of a fade.
  async function recordRestingStyles(page: Page) {
    await page.addStyleTag({
      content: '*, *::before, *::after { transition: none !important; }',
    })
    await page.evaluate(() => {
      const resting = new WeakMap<Element, Record<string, string>>()
      for (const el of document.querySelectorAll(
        'a[href], button, input, select, textarea, [tabindex]',
      )) {
        const style = getComputedStyle(el)
        resting.set(el, {
          outlineStyle: style.outlineStyle,
          outlineWidth: style.outlineWidth,
          outlineColor: style.outlineColor,
          boxShadow: style.boxShadow,
        })
      }
      ;(window as unknown as { resting: typeof resting }).resting = resting
    })
  }

  // Tabs from the page start until focus leaves the page again: back to the body, or, in Firefox,
  // which has no browser UI to hand focus to here, a Tab that leaves focus where it was. Each stop says
  // whether the browser treats the focus as keyboard focus and whether the element then looks
  // different from how it looked at rest: a new outline, or a changed box-shadow. Comparing with
  // the resting style matters because some elements (the Search row, once an outline button) always carry a
  // box-shadow, which proves nothing about focus.
  //
  // Two engines need help, and only they get it:
  // - Firefox (`focusMayStay`): the walk also ends when a Tab leaves focus where it was.
  // - WebKit: observed in Playwright's WebKit and not understood, the first Tab from a fresh page
  //   lands past the first two stops (the MAGE link, which WebKit does not Tab to by default, and
  //   Search). The walk starts on Search instead. To be checked in the real WKWebView.
  async function tabThroughPage(
    page: Page,
    browserName: string,
  ): Promise<Stop[]> {
    const startAt =
      browserName === 'webkit'
        ? page.getByRole('button', { name: 'Search', exact: true })
        : undefined
    const focusMayStay = browserName === 'firefox'
    const visited: Stop[] = []
    // Only a guard against a walk that never ends. The sidebar holds a row (a link and a menu button)
    // for every repository the three projects have added to the shared engine, so no count of stops
    // can be assumed.
    const limit = 200
    if (startAt) await startAt.focus()
    for (let step = 0; step < limit; step += 1) {
      const pressTab = !startAt || step > 0
      await page.evaluate(() => {
        ;(window as unknown as { before: Element | null }).before =
          document.activeElement
      })
      if (pressTab) await page.keyboard.press('Tab')
      const stop = await page.evaluate((stayEnds) => {
        const el = document.activeElement as HTMLElement
        const { before } = window as unknown as { before: Element | null }
        if (el === document.body || (stayEnds && el === before)) return null
        const resting = (
          window as unknown as {
            resting: WeakMap<Element, Record<string, string>>
          }
        ).resting.get(el)
        const style = getComputedStyle(el)
        const outlineShown =
          style.outlineStyle !== 'none' && style.outlineWidth !== '0px'
        const outlineChanged =
          resting === undefined ||
          style.outlineStyle !== resting.outlineStyle ||
          style.outlineWidth !== resting.outlineWidth ||
          style.outlineColor !== resting.outlineColor
        const shadowChanged =
          style.boxShadow !== 'none' &&
          (resting === undefined || style.boxShadow !== resting.boxShadow)
        // WCAG 1.4.11: a focus indicator needs 3:1 against what it is drawn on. Colours are resolved
        // through a canvas so any CSS colour syntax (oklch included) becomes sRGB.
        const canvas = document.createElement('canvas')
        canvas.width = 1
        canvas.height = 1
        const context = canvas.getContext('2d', { willReadFrequently: true })
        const rgba = (css: string): [number, number, number, number] => {
          context?.clearRect(0, 0, 1, 1)
          if (context === null) throw new Error('no 2d canvas')
          // An unparseable colour leaves the previous fill in place, which would make a check pass on stale
          // data; start from a sentinel and fail if it survives.
          context.fillStyle = '#010203'
          context.fillStyle = css
          if (context.fillStyle === '#010203') {
            throw new Error(`Unparseable colour: ${css}`)
          }
          context.fillRect(0, 0, 1, 1)
          const data = context.getImageData(0, 0, 1, 1).data
          return [data[0], data[1], data[2], data[3] / 255]
        }
        const luminance = ([r, g, b]: number[]) => {
          const [lr, lg, lb] = [r, g, b].map((channel) => {
            const c = channel / 255
            return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
          })
          return 0.2126 * lr + 0.7152 * lg + 0.0722 * lb
        }
        const ratio = (a: number[], b: number[]) => {
          const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x)
          return (hi + 0.05) / (lo + 0.05)
        }
        let ground: number[] | null = null
        for (
          let node = el.parentElement;
          node !== null && ground === null;
          node = node.parentElement
        ) {
          const color = rgba(getComputedStyle(node).backgroundColor)
          if (color[3] === 1) ground = color
        }
        // A box-shadow ring is a shadow with spread and no blur that was not there at rest (the
        // outline buttons always carry a 1px border-like shadow). Split on top-level commas.
        const splitShadows = (list: string) => {
          const parts: string[] = []
          let depth = 0
          let current = ''
          for (const char of list === 'none' ? '' : list) {
            if (char === '(') depth += 1
            if (char === ')') depth -= 1
            if (char === ',' && depth === 0) {
              parts.push(current.trim())
              current = ''
            } else current += char
          }
          if (current !== '') parts.push(current.trim())
          return parts
        }
        const restingShadows = splitShadows(resting?.boxShadow ?? 'none')
        const ringColours: string[] = []
        const shadows = splitShadows(style.boxShadow).filter(
          (shadow) => !restingShadows.includes(shadow),
        )
        for (const shadow of shadows) {
          const color = shadow.match(
            /(?:oklch|rgba?|color|lab|oklab)\([^)]*\)|#[0-9a-f]+/i,
          )
          const lengths = shadow
            .replace(color?.[0] ?? '', '')
            .match(/-?[\d.]+px/g)
          if (color === null || lengths === null) continue
          const [, , blur, spread] = lengths.map((length) => parseFloat(length))
          if (blur === 0 && spread > 0) ringColours.push(color[0])
        }
        if (outlineShown && outlineChanged) ringColours.push(style.outlineColor)
        const surface: number[] | null = ground
        const ratios = ringColours.map((css) => {
          const [r, g, b, alpha] = rgba(css)
          if (surface === null) return 0
          const over = [r, g, b].map(
            (c, i) => c * alpha + surface[i] * (1 - alpha),
          )
          return ratio(over, surface)
        })
        const text = (el.getAttribute('aria-label') ?? el.textContent ?? '')
          .trim()
          .replace(/\s+/g, ' ')
          .slice(0, 60)
        return {
          role: el.getAttribute('role') ?? el.tagName.toLowerCase(),
          name: text,
          focusVisible: el.matches(':focus-visible'),
          indicator: (outlineShown && outlineChanged) || shadowChanged,
          contrast: ratios.length === 0 ? null : Math.min(...ratios),
        }
      }, pressTab && focusMayStay)
      if (stop === null) return visited
      visited.push(stop)
    }
    throw new Error(`Focus never left the page after ${limit} Tab presses`)
  }

  test('reaches the sidebar, header actions and the map’s pill, each with a visible focus indicator', async ({
    page,
    browserName,
    repositoryId,
  }) => {
    await page.goto(`/repos/${repositoryId}`)
    // the header's "…" and the canvas's pill are there once the map is drawn
    await expect(page.getByRole('tree', { name: 'Code map' })).toBeVisible()
    // A drawn map does not mean a drawn sidebar: the repository list is a query of its own, shown
    // as skeleton rows (no Tab stops) until it answers, and under the busy shared engine it can
    // answer after the map. A walk before then covers a page still loading, and the resting styles
    // miss the rows that come later.
    await shellReady(page)

    await recordRestingStyles(page)
    const stops = await tabThroughPage(page, browserName)

    const reached = (role: string, name: string) =>
      stops.some((stop) => stop.role === role && stop.name.includes(name))
    // Sidebar
    // WebKit does not Tab to links by default (Safari holds Option for that), so the MAGE link is
    // not a stop there.
    if (browserName !== 'webkit') expect(reached('a', 'MAGE')).toBe(true)
    expect(reached('button', 'Search')).toBe(true)
    expect(reached('button', 'Settings')).toBe(true)
    expect(reached('button', 'Switch to')).toBe(true)
    // Header actions
    expect(reached('button', 'Toggle sidebar')).toBe(true)
    // the code map has no search for now
    expect(reached('button', 'Search the code map')).toBe(false)
    expect(reached('button', 'Derive models')).toBe(true)
    expect(reached('button', 'More for')).toBe(true)
    // The details card has no toggle; it is reached from the map when a node is selected (the code
    // map spec's Tab order)
    expect(reached('button', 'Toggle inspector')).toBe(false)
    // The map's pill is one stop, its first button (the others are reached by the arrow keys)
    expect(reached('button', 'Select')).toBe(true)

    const withoutIndicator = stops.filter(
      (stop) => !stop.focusVisible || !stop.indicator,
    )
    expect(withoutIndicator).toEqual([])
  })

  for (const colorScheme of ['light', 'dark'] as const) {
    test.describe(`in ${colorScheme} mode`, () => {
      test.use({ colorScheme })

      test('every Tab stop draws a focus indicator with at least 3:1 contrast against what it sits on', async ({
        page,
        browserName,
        repositoryId,
      }) => {
        await page.goto(`/repos/${repositoryId}`)
        await expect(page.getByRole('tree', { name: 'Code map' })).toBeVisible()
        // the sidebar's list too, as above
        await shellReady(page)

        await recordRestingStyles(page)
        const stops = await tabThroughPage(page, browserName)

        expect(
          stops.length,
          `the walk's stops: ${stops.map((stop) => `${stop.role} "${stop.name}"`).join(', ')}`,
        ).toBeGreaterThan(8)
        const weak = stops
          .filter((stop) => stop.contrast === null || stop.contrast < 3)
          .map((stop) => ({
            role: stop.role,
            name: stop.name,
            contrast: stop.contrast?.toFixed(2) ?? null,
          }))
        expect(weak).toEqual([])
      })
    })
  }
})
