import AxeBuilder from '@axe-core/playwright'
import { expect, type Locator, type Page } from '@playwright/test'

// Waits for the page's finite animations (a dialog fading in, for example) so axe never measures
// colour contrast on a half-transparent element. A cancelled animation rejects `finished`, which
// must not fail the wait. An animation driven by a scroll position (the code block's edge fade) is
// finite and yet never finishes while the page stands still, so only those on the clock are waited
// for. It also parks the pointer in the page's corner, so that a node tooltip still in its delay
// cannot open during the scan, and waits for one that is open or closing to be gone: a tooltip is
// drawn outside every landmark, so a scan that met it would fail the `region` rule for something
// that has nothing to do with the page under test.
export async function settle(page: Page) {
  await page.mouse.move(0, 0)
  await page.evaluate(() =>
    Promise.allSettled(
      document
        .getAnimations()
        .filter(
          (animation) =>
            animation.timeline instanceof DocumentTimeline &&
            animation.effect?.getComputedTiming().iterations !== Infinity,
        )
        .map((animation) => animation.finished),
    ),
  )
  await expect(
    page.locator('[data-slot="tooltip-content"]'),
    'no tooltip is open',
  ).toHaveCount(0)
}

type Findings = { id: string; help: string; targets: string[] }[]

// Base UI brackets a popup with focus guards. WebKit exposes them as unnamed role=button spans
// (a workaround so VoiceOver can move focus across the popup); other engines hide them from the
// accessibility tree. They are the library's plumbing, not controls the app labels.
const FOCUS_GUARD = '[data-base-ui-focus-guard]'

// Base UI 1.9.0 (`utils/FocusGuard`) gives a guard `role="button"` and drops its `aria-hidden` only
// when `platform.screenReader.voiceOver && platform.engine.webkit`, on purpose: VoiceOver's virtual
// cursor must be able to land on a guard to hand focus across the popup. Playwright's WebKit on macOS
// matches that check, so there an open submenu nests in its parent `menu` between two guards that are
// `button`s, and axe's `aria-required-children` fails the parent `menu` for owning them (excluding
// the guards from the scan does not help: the parent's check still counts them). For the length of a
// scan, each of those guards (exactly `[data-base-ui-focus-guard][role="button"]`) gets the form
// every other engine renders: no `role` and `aria-hidden="true"`; each is restored as it was. It is
// the library's behaviour, not the app's, and every other finding stays strict.
const VOICEOVER_GUARD = `${FOCUS_GUARD}[role="button"]`
const GUARDS_KEPT = '__axeFocusGuards'

async function hideVoiceOverGuards(page: Page) {
  await page.evaluate(
    ([selector, kept]) => {
      const guards = [...document.querySelectorAll(selector)].map(
        (element) => ({
          element,
          role: element.getAttribute('role'),
          ariaHidden: element.getAttribute('aria-hidden'),
        }),
      )
      ;(window as unknown as Record<string, unknown>)[kept] = guards
      for (const { element } of guards) {
        element.removeAttribute('role')
        element.setAttribute('aria-hidden', 'true')
      }
    },
    [VOICEOVER_GUARD, GUARDS_KEPT],
  )
}

async function restoreVoiceOverGuards(page: Page) {
  await page.evaluate((kept) => {
    const guards = (window as unknown as Record<string, unknown>)[kept] as
      | { element: Element; role: string | null; ariaHidden: string | null }[]
      | undefined
    for (const { element, role, ariaHidden } of guards ?? []) {
      if (role === null) element.removeAttribute('role')
      else element.setAttribute('role', role)
      if (ariaHidden === null) element.removeAttribute('aria-hidden')
      else element.setAttribute('aria-hidden', ariaHidden)
    }
    delete (window as unknown as Record<string, unknown>)[kept]
  }, GUARDS_KEPT)
}

// A compact view of axe's findings, so a failure names the rule, the help text and the targets.
function compact(
  violations: Awaited<ReturnType<AxeBuilder['analyze']>>['violations'],
): Findings {
  return violations.map(({ id, help, nodes }) => ({
    id,
    help,
    targets: nodes.map((node) => node.target.join(' ')),
  }))
}

// What axe finds on the page. With a popup open (a menu, say), pass it as `popup`; a menu with a
// submenu open is two popups, each in a portal root of its own, so pass both. A popup is
// portaled to `body`, outside every landmark, so the `region` rule ("all content should be in a
// landmark") flags it, but a transient popup is not page content, and its place in the DOM is the
// library's. The scan stays strict everywhere else, in two runs whose findings are merged:
// 1. every rule but `region`, over the whole page, popup included: its ARIA, names and contrast;
// 2. `region` alone, with the popup's portal root left out: the page's own landmarks.
// Menus are not moved into a landmark, and no vendored component is changed to satisfy a rule that
// does not apply to them.
export async function violationsOf(
  page: Page,
  options: { popup?: Locator | Locator[] } = {},
): Promise<Findings> {
  await hideVoiceOverGuards(page)
  try {
    return await scan(page, options)
  } finally {
    await restoreVoiceOverGuards(page)
  }
}

async function scan(
  page: Page,
  options: { popup?: Locator | Locator[] },
): Promise<Findings> {
  const popups = [options.popup ?? []].flat()
  if (popups.length === 0) {
    const { violations } = await new AxeBuilder({ page })
      .exclude(FOCUS_GUARD)
      .analyze()
    return compact(violations)
  }
  // the portal root is the popup's ancestor that is a child of `body`; it is marked for the one scan
  const MARK = 'data-axe-popup-root'
  const markRoot = (element: Element, mark: string) => {
    let root: Element = element
    while (root.parentElement && root.parentElement !== document.body) {
      root = root.parentElement
    }
    // a popup rendered inline would walk up to the app itself, and leaving that out of `region` would
    // leave the whole page out: refuse, since the scan is only for a popup portaled outside it
    if (
      root.id === 'root' ||
      root.matches('main') ||
      root.querySelector('main')
    ) {
      throw new Error(
        'The popup is not portaled out of the app: leaving its root out of the region rule would leave the page out',
      )
    }
    root.setAttribute(mark, '')
  }
  try {
    // inside the `try`, so a popup refused after another was marked still unmarks that one
    for (const popup of popups) await popup.evaluate(markRoot, MARK)
    const everythingButRegion = await new AxeBuilder({ page })
      .exclude(FOCUS_GUARD)
      .disableRules('region')
      .analyze()
    const landmarks = await new AxeBuilder({ page })
      .exclude(FOCUS_GUARD)
      .exclude(`[${MARK}]`)
      .withRules('region')
      .analyze()
    return [
      ...compact(everythingButRegion.violations),
      ...compact(landmarks.violations),
    ]
  } finally {
    for (const popup of popups) {
      await popup.evaluate((element, mark) => {
        let root: Element | null = element
        while (root && !root.hasAttribute(mark)) root = root.parentElement
        root?.removeAttribute(mark)
      }, MARK)
    }
  }
}
