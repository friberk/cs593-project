import { QueryClientProvider } from '@tanstack/react-query'
import {
  act,
  render,
  renderHook,
  screen,
  waitFor,
  within,
} from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { HttpResponse, http } from 'msw'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { SidebarProvider } from '@/components/ui/sidebar'
import { TooltipProvider } from '@/components/ui/tooltip'
import {
  isCodeMapViewRead,
  useCodeMapViewPersistence,
} from '@/features/code-map/persistence/useCodeMapViewPersistence'
import { srcLayout } from '@/features/code-map/projection/fixtures'
import { project } from '@/features/code-map/projection/project'
import { projectStructural } from '@/features/code-map/projection/structural'
import { dddCode } from '@/features/code-map/projection/structuralFixtures'
import { toStructuralInput } from '@/features/code-map/projection/structuralTypes'
import type { Level } from '@/features/code-map/projection/types'
import type { CodeMapData, CodeMapState } from '@/features/code-map/useCodeMap'
import { useCodeMapStore } from '@/features/code-map/useCodeMapStore'
import { useModel } from '@/features/code-map/useModel'
import { useRepositoryActionFailures } from '@/features/repositories/repositoryActions'
import type { RepositoryOut } from '@/shared/api/generated/model'
import type { ModelOut } from '@/shared/api/generated/model/modelOut'
import { useLayoutStore } from '@/shared/layout/layoutStore'
import { setMediaFeatures } from '@/test/matchMedia'
import { pyDddModel, staleModel } from '@/test/models'
import { server } from '@/test/msw/server'
import { VISUALLY_HIDDEN } from '@/test/queries'
import { createTestQueryClient } from '@/test/queryClient'
import {
  at,
  fidelityFixture,
  indexedRepositoryFixture,
  indexFailureFixture,
  observationFixture,
  readyIndexFixture,
  repositoryFixture,
  runFixture,
  TREE_ID,
  treeFixture,
  unscannedRepositoryFixture,
} from '@/test/repositories'
import { runNodeId } from './cardSelection'
import { WorkspaceHeader } from './WorkspaceHeader'

const REPOSITORY = repositoryFixture({
  id: 'repo_01jbz4w7d8k2q9m5x3t6v1n0rd',
  name: 'python-ddd',
  path: '/Users/ana/code/python-ddd',
  tree: treeFixture({ file_count: 128, total_bytes: 2_097_152 }),
})

/** A map of eight modules, indexed at a time the repository said. */
const MAP: CodeMapData = {
  input: srcLayout,
  treeId: TREE_ID,
  indexedAt: at(20),
  counts: {
    directories: 1,
    packages: 2,
    modules: 8,
    classes: 3,
    functions: 9,
    test_modules: 3,
  },
  fidelity: [fidelityFixture()],
}
const READY: CodeMapState = { kind: 'ready', map: MAP }
const UPDATING: CodeMapState = { kind: 'updating', map: MAP }
const FAILED: CodeMapState = {
  kind: 'failed',
  failure: indexFailureFixture(),
  map: MAP,
}

const withFidelity = (fidelity: CodeMapData['fidelity']): CodeMapState => ({
  kind: 'ready',
  map: { ...MAP, fidelity },
})

const MISSING = { type: 'folder-missing', detail: 'It is gone.' } as const

/** A count and its noun are one unit the line never breaks: an accessible name may join them with a
 * space or a no-break one. */
const named = (text: string) => new RegExp(`^${text.replace(/ /g, '\\s')}$`)

function renderHeader({
  repository = REPOSITORY,
  codeMap = READY,
  level = 'module',
  onLevelChange = () => {},
  model = null,
  onSelect = () => {},
}: {
  repository?: RepositoryOut
  codeMap?: CodeMapState
  level?: Level
  onLevelChange?: (level: Level) => void
  model?: ModelOut | null
  onSelect?: (id: string | null) => void
} = {}) {
  const user = userEvent.setup()
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <TooltipProvider>
        <SidebarProvider>
          <WorkspaceHeader
            repository={repository}
            codeMap={codeMap}
            level={level}
            onLevelChange={onLevelChange}
            model={model}
            structural={model === null ? null : toStructuralInput(model)}
            onSelect={onSelect}
          />
        </SidebarProvider>
      </TooltipProvider>
    </QueryClientProvider>,
  )
  return { user }
}

/** The repository's saved view is read, as the code map's mount reads it (the engine has none
 * saved): the menu's view-writing items wait for this. The read stays mounted until the test ends. */
async function readTheSavedView() {
  renderHook(() => useCodeMapViewPersistence(REPOSITORY.id), {
    wrapper: ({ children }) => (
      <QueryClientProvider client={createTestQueryClient()}>
        {children}
      </QueryClientProvider>
    ),
  })
  await waitFor(() => expect(isCodeMapViewRead(REPOSITORY.id)).toBe(true))
}

const header = () => within(screen.getByRole('banner'))

function crumbs() {
  return within(screen.getByRole('navigation', { name: 'breadcrumb' }))
}

function tooltipLine(text: string) {
  return screen.findByText(text, { ignore: VISUALLY_HIDDEN })
}

/** A repository whose index has failed for its current tree, beside the map that came before. */
const failedRepository = (overrides: Partial<RepositoryOut> = {}) =>
  repositoryFixture({
    ...REPOSITORY,
    index: {
      ready: readyIndexFixture(),
      last_failure: indexFailureFixture({ tree_id: REPOSITORY.tree?.id }),
    },
    ...overrides,
  })

/** The Code layer's submenu, opened as the keyboard does (→ on its row). Level and the filters
 * live in it; a pointer that jumped from the row into it would have left the row. */
async function openCodeSubmenu(user: ReturnType<typeof userEvent.setup>) {
  screen.getByRole('menuitem', { name: /^Code,/ }).focus()
  await user.keyboard('{ArrowRight}')
  return within(
    await waitFor(() => {
      const menus = screen.getAllByRole('menu')
      expect(menus).toHaveLength(2)
      return menus[1] as HTMLElement
    }),
  )
}

describe('WorkspaceHeader', () => {
  describe('the breadcrumb', () => {
    it('is Repositories and the name, and nothing else', () => {
      renderHeader()

      expect(crumbs().getByText('python-ddd')).toBeVisible()
      expect(crumbs().queryByRole('button')).toBeNull()
      // Repositories / python-ddd, and no third item.
      expect(crumbs().getAllByRole('listitem', { hidden: true })).toHaveLength(
        2,
      )
    })

    it('gives the Repositories step up where the strip is narrow, whatever the window is', () => {
      // the sidebar takes room from the strip, so the strip's width is the container's, not the
      // window's
      renderHeader()

      expect(crumbs().getByText('Repositories')).toHaveClass(
        'hidden',
        '@2xl/header:inline-flex',
      )
    })

    it('keeps room for a few letters of the name, which the meta line may not take', () => {
      renderHeader()

      expect(
        screen.getByRole('navigation', { name: 'breadcrumb' }),
      ).toHaveClass('min-w-20')
    })

    it('keeps the long name whole in its title, where it truncates first', () => {
      const long = 'r'.repeat(120)
      renderHeader({ repository: { ...REPOSITORY, name: long } })

      expect(crumbs().getByText(long)).toHaveAttribute('title', long)
    })

    it('keeps the page heading, which names the page for assistive technology', () => {
      renderHeader()

      expect(
        screen.getByRole('heading', { level: 1, name: 'python-ddd' }),
      ).toBeInTheDocument()
    })
  })

  describe('the meta line', () => {
    it('shows the module count in the meta line', () => {
      renderHeader()

      expect(header().getByText(/modules/)).toHaveTextContent('8 modules')
    })

    it('counts one module in the singular', () => {
      renderHeader({
        codeMap: {
          kind: 'ready',
          map: { ...MAP, counts: { ...MAP.counts, modules: 1 } },
        },
      })

      expect(header().getByText(/module/)).toHaveTextContent('1 module')
      expect(header().queryByText(/modules/)).toBeNull()
    })

    it('writes the count in the interface font with tabular figures, not in mono', () => {
      renderHeader()

      expect(header().getByText('8')).toHaveClass('font-sans', 'tabular-nums')
      expect(header().getByText('8')).not.toHaveClass('font-mono')
    })

    it.each<[string, CodeMapState]>([
      ['loading', { kind: 'loading' }],
      ['indexing', { kind: 'indexing' }],
      ['not scanned', { kind: 'missing', reason: { kind: 'never-scanned' } }],
      ['without Python', { kind: 'empty', map: MAP }],
    ])('says nothing of a map while it is %s', (_name, codeMap) => {
      renderHeader({
        repository: unscannedRepositoryFixture({
          id: REPOSITORY.id,
          name: 'python-ddd',
        }),
        codeMap,
      })

      expect(header().queryByText(/modules?$/)).toBeNull()
      expect(header().queryByText(/Updating/)).toBeNull()
      expect(header().queryByText(/Not scanned/)).toBeNull()
    })

    it('says Updating while the index is behind the tree', () => {
      renderHeader({ codeMap: UPDATING })

      expect(header().getByText('Updating…')).toBeVisible()
      // and the map is still counted: it stays on screen while the new one is made
      expect(header().getByText(/modules/)).toHaveTextContent('8 modules')
    })

    it('names the version the map shows while it updates, in a tooltip', async () => {
      const { user } = renderHeader({ codeMap: UPDATING })

      await user.hover(header().getByRole('button', { name: /Updating/ }))

      const line = await screen.findByText(/^previous version, indexed/, {
        ignore: VISUALLY_HIDDEN,
      })
      expect(line).toBeVisible()
      // the time it was indexed, which the repository said, and the tree behind it
      expect(line).toHaveTextContent(/indexed .+\d\d:\d\d:\d\d/)
      expect(screen.getByText(TREE_ID.slice(0, 12))).toBeVisible()
    })

    it('does not say Updating once the map is current', () => {
      renderHeader()

      expect(header().queryByText(/Updating/)).toBeNull()
    })

    it('is no live region: an update is quiet', () => {
      renderHeader({ codeMap: UPDATING })

      // the one status in the strip (a reset’s, below) has nothing to say of an update
      for (const live of header().queryAllByRole('status')) {
        expect(live).toBeEmptyDOMElement()
      }
      expect(header().queryByRole('alert')).toBeNull()
    })

    describe('while the layout is reset', () => {
      const resetting = (...ids: string[]) =>
        act(() => useCodeMapStore.setState({ resetting: new Set(ids) }))
      /** What the line shows: the words, not the status that repeats them for assistive technology. */
      const line = () =>
        header().getByText('Resetting layout…', {
          ignore: VISUALLY_HIDDEN,
        })

      it('says Resetting layout… beside the count, with the map still counted', () => {
        renderHeader()
        expect(
          header().queryByText('Resetting layout…', {
            ignore: VISUALLY_HIDDEN,
          }),
        ).toBeNull()

        resetting(REPOSITORY.id)

        expect(line()).toBeVisible()
        expect(header().getByText(/modules/)).toHaveTextContent('8 modules')
      })

      it('goes when the layout lands or fails', () => {
        renderHeader()
        resetting(REPOSITORY.id)
        expect(line()).toBeVisible()

        resetting()

        expect(
          header().queryByText('Resetting layout…', {
            ignore: VISUALLY_HIDDEN,
          }),
        ).toBeNull()
      })

      it('is for this repository only', () => {
        renderHeader()

        resetting('repo_another')

        expect(
          header().queryByText('Resetting layout…', {
            ignore: VISUALLY_HIDDEN,
          }),
        ).toBeNull()
      })

      it('says it in words, and its spinner stops turning under reduced motion', () => {
        setMediaFeatures({ prefersReducedMotion: true })
        renderHeader()

        resetting(REPOSITORY.id)

        expect(line()).toBeVisible()
        expect(line().querySelector('[data-slot="spinner"]')).toHaveClass(
          'motion-reduce:animate-none',
        )
      })

      it('is announced politely once, by a status that was there before it', () => {
        renderHeader()
        const status = header().getByRole('status')
        expect(status).toBeEmptyDOMElement()

        resetting(REPOSITORY.id)

        expect(header().getByRole('status')).toBe(status)
        expect(status).toHaveTextContent('Resetting layout…')
        expect(status).toHaveAttribute('aria-live', 'polite')
        // the words on the line are for the eye: they would be read twice
        expect(line().closest('[aria-hidden="true"]')).not.toBeNull()

        resetting()
        expect(status).toBeEmptyDOMElement()
      })

      it('is quiet for assistive technology until it is asked for', () => {
        renderHeader()

        expect(header().getByRole('status')).toBeEmptyDOMElement()
      })
    })

    describe('a failed index', () => {
      it('offers no Rescan to choose while models are being derived', () => {
        renderHeader({
          repository: failedRepository({
            last_run: runFixture({ kind: 'derive', status: 'running' }),
          }),
          codeMap: FAILED,
        })

        const rescan = header().getByRole('button', { name: 'Rescan' })
        expect(rescan).toHaveAttribute('aria-disabled', 'true')
        // it says what it is: Rescan, not that one is starting
        expect(rescan).toHaveTextContent('Rescan')
      })

      it('offers Rescan beside a failed index', async () => {
        const asked: string[] = []
        server.use(
          http.post('*/api/repositories/:repositoryId/scan', ({ params }) => {
            asked.push(String(params.repositoryId))
            return HttpResponse.json(runFixture(), { status: 202 })
          }),
        )
        const { user } = renderHeader({
          repository: failedRepository(),
          codeMap: FAILED,
        })

        expect(
          header().getByRole('button', {
            name: 'The code map could not be updated',
          }),
        ).toBeVisible()
        await user.click(header().getByRole('button', { name: 'Rescan' }))

        await waitFor(() => expect(asked).toEqual([REPOSITORY.id]))
      })

      it('says Starting… while the rescan is being asked for', async () => {
        server.use(
          http.post('*/api/repositories/:repositoryId/scan', async () => {
            await new Promise(() => {})
          }),
        )
        const { user } = renderHeader({
          repository: failedRepository(),
          codeMap: FAILED,
        })

        await user.click(header().getByRole('button', { name: 'Rescan' }))

        expect(
          await header().findByRole('button', { name: 'Starting…' }),
        ).toBeVisible()
      })

      it('gives the engine’s detail and the previous version, in a tooltip', async () => {
        const { user } = renderHeader({
          repository: failedRepository(),
          codeMap: FAILED,
        })

        await user.hover(
          header().getByRole('button', {
            name: 'The code map could not be updated',
          }),
        )

        const detail = await tooltipLine(
          'The index worker stopped with exit status 1.',
        )
        expect(detail).toBeVisible()
        // a long path in it breaks anywhere, so it never widens the tooltip
        expect(detail).toHaveClass('wrap-anywhere')
        expect(
          await screen.findByText(/^previous version, indexed/, {
            ignore: VISUALLY_HIDDEN,
          }),
        ).toBeVisible()
      })

      it('explains what Rescan does, in a tooltip', async () => {
        const { user } = renderHeader({
          repository: failedRepository(),
          codeMap: FAILED,
        })

        await user.hover(header().getByRole('button', { name: 'Rescan' }))

        expect(
          await tooltipLine('Scan the folder again and retry the index'),
        ).toBeVisible()
      })

      it('says a short word where the strip is narrow, and the sentence to assistive technology either way', () => {
        renderHeader({ repository: failedRepository(), codeMap: FAILED })

        const trigger = header().getByRole('button', {
          name: 'The code map could not be updated',
        })
        expect(within(trigger).getByText('Update failed')).toHaveAttribute(
          'aria-hidden',
          'true',
        )
        expect(
          within(trigger).getByText('The code map could not be updated'),
        ).toHaveClass('sr-only', '@2xl/header:not-sr-only')
      })

      it('does not call a failed index updating', () => {
        renderHeader({ repository: failedRepository(), codeMap: FAILED })

        expect(header().queryByText('Updating…')).toBeNull()
      })

      it('has no failure to state when there was no map before it: the canvas says it', () => {
        renderHeader({
          repository: failedRepository(),
          codeMap: {
            kind: 'failed',
            failure: indexFailureFixture(),
            map: null,
          },
        })

        expect(
          header().queryByRole('button', {
            name: 'The code map could not be updated',
          }),
        ).toBeNull()
        expect(header().queryByRole('button', { name: 'Rescan' })).toBeNull()
      })
    })

    describe('what the index could not parse', () => {
      it('states parse failures only when there are some', () => {
        renderHeader({
          codeMap: withFidelity([fidelityFixture({ partial_files: 3 })]),
        })

        expect(
          header().getByRole('button', {
            name: named('3 files could not be fully parsed'),
          }),
        ).toBeVisible()
      })

      it('says one file in the singular', () => {
        renderHeader({
          codeMap: withFidelity([fidelityFixture({ partial_files: 1 })]),
        })

        expect(
          header().getByRole('button', {
            name: named('1 file could not be fully parsed'),
          }),
        ).toBeVisible()
      })

      it('says nothing when every file was parsed', () => {
        renderHeader()

        expect(header().queryByText(/could not be fully parsed/)).toBeNull()
      })

      it('adds up the languages', () => {
        renderHeader({
          codeMap: withFidelity([
            fidelityFixture({ partial_files: 2 }),
            fidelityFixture({ language: 'typescript', partial_files: 3 }),
          ]),
        })

        expect(
          header().getByRole('button', {
            name: named('5 files could not be fully parsed'),
          }),
        ).toBeVisible()
      })

      it('explains what a parse failure costs, in a tooltip', async () => {
        const { user } = renderHeader({
          codeMap: withFidelity([fidelityFixture({ partial_files: 3 })]),
        })

        await user.hover(
          header().getByRole('button', {
            name: named('3 files could not be fully parsed'),
          }),
        )

        expect(
          await tooltipLine(
            'Their classes and functions may be incomplete. The rest of the map is unaffected.',
          ),
        ).toBeVisible()
      })

      it('counts the names found in several source roots, and lists them', async () => {
        const { user } = renderHeader({
          codeMap: withFidelity([
            fidelityFixture({
              conflicts: [{ name: 'shop', roots: ['src', 'lib'] }],
            }),
          ]),
        })

        await user.hover(
          header().getByRole('button', {
            name: named('1 name in several source roots'),
          }),
        )

        expect(await tooltipLine('shop: src, lib')).toBeVisible()
      })

      it('says nothing of them while no map has been drawn', () => {
        renderHeader({ codeMap: { kind: 'loading' } })

        expect(header().queryByText(/parsed|source roots/)).toBeNull()
      })
    })

    describe('the scan error', () => {
      it('shows the scan error, with the notes folded beside it', () => {
        renderHeader({
          repository: {
            ...REPOSITORY,
            updates: 'limited',
            observation: observationFixture({
              error: MISSING,
              skipped: [
                { kind: 'special-file', path: 'a.sock', target: null },
                { kind: 'special-file', path: 'b.sock', target: null },
              ],
            }),
          },
        })

        expect(
          header().getByRole('button', {
            name: 'folder missing, showing the last good version',
          }),
        ).toBeVisible()
        expect(header().getByText('Missing')).toBeVisible()
        expect(
          header().getByRole('button', { name: named('2 notes') }),
        ).toBeVisible()
      })

      it.each([
        ['folder-missing', 'Missing'],
        ['folder-unreadable', 'Unreadable'],
        ['internal-error', 'Failed'],
      ] as const)(
        'writes the short word for %s in destructive text',
        (type, word) => {
          renderHeader({
            repository: {
              ...REPOSITORY,
              observation: observationFixture({
                error: { type, detail: 'Why.' },
              }),
            },
          })

          const shown = header().getByText(word)
          expect(shown).toBeVisible()
          expect(shown).toHaveClass('text-destructive')
          expect(shown).toHaveClass('shrink-0')
        },
      )

      it('says the folder status when the first scan failed, without a last good version', () => {
        renderHeader({
          repository: unscannedRepositoryFixture({
            id: REPOSITORY.id,
            name: 'python-ddd',
            observation: observationFixture({
              tree_id: null,
              error: MISSING,
            }),
          }),
          codeMap: {
            kind: 'missing',
            reason: { kind: 'scan-failed', detail: null },
          },
        })

        expect(
          header().getByRole('button', { name: 'folder missing' }),
        ).toBeVisible()
      })

      it('writes no status word while the folder reads fine', () => {
        renderHeader()

        for (const word of ['Missing', 'Unreadable', 'Failed']) {
          expect(header().queryByText(word)).toBeNull()
        }
      })

      it('explains the error in a tooltip', async () => {
        const { user } = renderHeader({
          repository: {
            ...REPOSITORY,
            observation: observationFixture({ error: MISSING }),
          },
        })

        await user.hover(
          header().getByRole('button', { name: /folder missing/ }),
        )

        expect(
          await tooltipLine('Folder missing · showing the last good version'),
        ).toBeVisible()
      })
    })

    describe('the reason a scan failed', () => {
      it('gives the reason in the error tooltip, as the engine wrote it', async () => {
        const { user } = renderHeader({
          repository: {
            ...REPOSITORY,
            observation: observationFixture({
              error: {
                type: 'internal-error',
                detail: 'The index worker crashed: out of memory.',
              },
            }),
          },
        })

        await user.hover(header().getByRole('button', { name: /failed/ }))

        expect(
          await tooltipLine('The index worker crashed: out of memory.'),
        ).toBeVisible()
      })
    })

    describe('what the scan left out', () => {
      it('counts what the scan left out, and lists it on focus', async () => {
        renderHeader({
          repository: {
            ...REPOSITORY,
            observation: observationFixture({
              skipped: [
                { kind: 'special-file', path: 'a.sock', target: null },
                { kind: 'special-file', path: 'b.sock', target: null },
                { kind: 'case-collision', path: 'Readme', target: 'README' },
              ],
            }),
          },
        })

        act(() =>
          header()
            .getByRole('button', { name: named('3 skipped') })
            .focus(),
        )

        expect(
          await tooltipLine(
            'Left out of this version: 2 special files, 1 path that differs only in letter case.',
          ),
        ).toBeVisible()
        expect(
          screen.getByText('Readme (collides with README)', {
            ignore: VISUALLY_HIDDEN,
          }),
        ).toBeVisible()
      })

      it('names the kind of each skipped path beside it', async () => {
        renderHeader({
          repository: {
            ...REPOSITORY,
            observation: observationFixture({
              skipped: [
                { kind: 'special-file', path: 'a.sock', target: null },
                { kind: 'nested-repository', path: 'vendored', target: null },
                { kind: 'submodule', path: 'lib', target: 'a1b2c3d4e5f6' },
              ],
            }),
          },
        })

        act(() =>
          header()
            .getByRole('button', { name: named('3 skipped') })
            .focus(),
        )

        const rowOf = async (path: string) =>
          (await screen.findByText(path, { ignore: VISUALLY_HIDDEN })).closest(
            'li',
          ) as HTMLElement
        expect(await rowOf('a.sock')).toHaveTextContent('special file a.sock')
        expect(await rowOf('vendored')).toHaveTextContent(
          'nested repository vendored',
        )
        expect(await rowOf('lib (a1b2c3d)')).toHaveTextContent(
          'submodule lib (a1b2c3d)',
        )
      })

      it('shows no skipped count when nothing was skipped', () => {
        renderHeader()

        expect(header().queryByText(/skipped/)).toBeNull()
      })
    })

    describe('live updates', () => {
      it('says so when they are limited', () => {
        renderHeader({ repository: { ...REPOSITORY, updates: 'limited' } })

        expect(header().getByText('Live updates limited')).toBeVisible()
      })

      it('shows no limited-updates note while updates are live', () => {
        renderHeader()

        expect(header().queryByText(/live updates limited/i)).toBeNull()
      })
    })

    describe('when there is more to say than fits', () => {
      const SKIPPED = [
        { kind: 'special-file', path: 'a.sock', target: null },
      ] as const

      it('folds the notes into one trigger, whenever the index failed', () => {
        renderHeader({
          repository: failedRepository({
            updates: 'limited',
            observation: observationFixture({ skipped: [...SKIPPED] }),
          }),
          codeMap: FAILED,
        })

        expect(
          header().getByRole('button', { name: named('2 notes') }),
        ).toBeVisible()
        // the notes themselves are not drawn beside it
        expect(
          header().queryByRole('button', { name: named('1 skipped') }),
        ).toBeNull()
        expect(header().queryByText('Live updates limited')).toBeNull()
      })

      it('folds them whenever the scan failed too', () => {
        renderHeader({
          repository: {
            ...REPOSITORY,
            updates: 'limited',
            observation: observationFixture({
              error: MISSING,
              skipped: [...SKIPPED],
            }),
          },
        })

        expect(
          header().getByRole('button', { name: named('2 notes') }),
        ).toBeVisible()
      })

      it('lists each note on its own line in the fold’s tooltip', async () => {
        const { user } = renderHeader({
          repository: {
            ...REPOSITORY,
            updates: 'limited',
            observation: observationFixture({
              error: MISSING,
              skipped: [...SKIPPED],
            }),
          },
        })

        await user.hover(
          header().getByRole('button', { name: named('2 notes') }),
        )

        const skipped = await screen.findByText(/skipped/, {
          ignore: VISUALLY_HIDDEN,
        })
        expect(skipped.closest('li')).toHaveTextContent('1 skipped')
        expect(await tooltipLine('Live updates limited')).toBeVisible()
      })

      it('draws the notes beside the line and the fold, one shown by the width of the header', () => {
        // nothing failed: both forms are in the page, and the header's width (a container query,
        // which jsdom does not run) says which is drawn
        renderHeader({
          repository: {
            ...REPOSITORY,
            updates: 'limited',
            observation: observationFixture({ skipped: [...SKIPPED] }),
          },
        })

        const skipped = header().getByRole('button', {
          name: named('1 skipped'),
        })
        const fold = header().getByRole('button', { name: named('2 notes') })

        expect(skipped.closest('[class*="@5xl/header"]')).toHaveClass('hidden')
        expect(fold.closest('[class*="@5xl/header"]')).toHaveClass(
          '@5xl/header:hidden',
        )
      })

      it('does not fold a single note into a count of one', () => {
        renderHeader({
          repository: {
            ...REPOSITORY,
            observation: observationFixture({ skipped: [...SKIPPED] }),
          },
        })

        expect(
          header().getByRole('button', { name: named('1 skipped') }),
        ).toBeVisible()
        expect(header().queryByRole('button', { name: /notes?$/ })).toBeNull()
      })
    })
  })

  describe('the model in the meta line', () => {
    const line = () =>
      header()
        .getByText(/modules/)
        .closest('p') as HTMLElement
    const ago = (minutes: number): ModelOut => ({
      ...pyDddModel,
      derived_at: new Date(Date.now() - minutes * 60_000).toISOString(),
    })

    it('names Components when the structural layer is shown', () => {
      renderHeader({ model: pyDddModel })

      expect(line()).toHaveTextContent(/8 modules\s*·\s*Components/)
    })

    it('does not name Components without a model', () => {
      renderHeader()

      expect(header().queryByText('Components')).toBeNull()
    })

    it('does not name Components while the structural layer is off', () => {
      useCodeMapStore.getState().setLayer(REPOSITORY.id, 'structural', false)
      renderHeader({ model: pyDddModel })

      expect(header().queryByText('Components')).toBeNull()
      // the model is still derived: that is said whatever is shown
      expect(header().getByText(/^derived /)).toBeVisible()
    })

    it('says derived <time> ago, and opens the run record in the card', async () => {
      const onSelect = vi.fn()
      const { user } = renderHeader({ model: ago(3), onSelect })

      const derived = header().getByRole('button', {
        name: 'derived 3 minutes ago',
      })
      await user.click(derived)

      expect(onSelect).toHaveBeenCalledWith(runNodeId('run-1'))
    })

    it('writes the time in the interface font with tabular figures', () => {
      renderHeader({ model: ago(3) })

      expect(header().getByText('3 minutes')).toHaveClass(
        'font-sans',
        'tabular-nums',
      )
    })

    it('adds on a previous version when the model is stale', () => {
      renderHeader({ model: { ...staleModel, derived_at: ago(3).derived_at } })

      expect(
        header().getByRole('button', {
          name: 'derived 3 minutes ago, on a previous version',
        }),
      ).toBeVisible()
    })

    it('leads the line with the stale disclosure, so a narrow strip cuts counts and never currency', () => {
      renderHeader({ model: { ...staleModel, derived_at: ago(3).derived_at } })

      const text = line().textContent?.replace(/\s+/g, ' ').trim()
      expect(text).toMatch(
        /^derived 3 minutes ago, on a previous version\s*·\s*8 modules\s*·\s*Components/,
      )
    })

    it('leads a stale disclosure with a muted history glyph, so a strip too narrow for the words keeps the sign', () => {
      renderHeader({ model: { ...staleModel, derived_at: ago(3).derived_at } })

      const button = header().getByRole('button', {
        name: 'derived 3 minutes ago, on a previous version',
      })
      const glyph = button.querySelector('svg.lucide-history')
      expect(glyph).not.toBeNull()
      expect(glyph).toHaveAttribute('aria-hidden', 'true')
      expect(glyph).toHaveClass('text-muted-foreground', 'size-3.5')
      // it comes before the words
      expect(button.firstElementChild).toBe(glyph)
    })

    it('reads on a previous version, with the history glyph, while the next tree’s model loads', async () => {
      let release: () => void = () => {}
      const gate = new Promise<void>((resolve) => {
        release = resolve
      })
      const derived = ago(3)
      server.use(
        http.get(
          '*/api/repositories/:repositoryId/model',
          async ({ request }) => {
            const tree = new URL(request.url).searchParams.get('tree')
            if (tree === 'tre_2') await gate
            return HttpResponse.json({
              ...derived,
              shown_tree_id: tree,
              stale: false,
            })
          },
        ),
      )
      function Header({ tree }: { tree: string }) {
        const { model } = useModel(REPOSITORY.id, tree)
        return (
          <WorkspaceHeader
            repository={REPOSITORY}
            codeMap={READY}
            level="module"
            onLevelChange={() => {}}
            model={model}
            structural={model === null ? null : toStructuralInput(model)}
            onSelect={() => {}}
          />
        )
      }
      const tree = (id: string) => (
        <QueryClientProvider client={queryClient}>
          <TooltipProvider>
            <SidebarProvider>
              <Header tree={id} />
            </SidebarProvider>
          </TooltipProvider>
        </QueryClientProvider>
      )
      const queryClient = createTestQueryClient()
      const { rerender } = render(tree('tre_1'))
      await header().findByRole('button', { name: 'derived 3 minutes ago' })

      rerender(tree('tre_2'))

      // the previous tree's model is still drawn, and the line says so
      const button = header().getByRole('button', {
        name: 'derived 3 minutes ago, on a previous version',
      })
      expect(button.querySelector('svg.lucide-history')).not.toBeNull()
      release()
      await header().findByRole('button', { name: 'derived 3 minutes ago' })
    })

    it('draws no history glyph for a model derived from the code on screen', () => {
      renderHeader({ model: ago(3) })

      const button = header().getByRole('button', {
        name: 'derived 3 minutes ago',
      })
      expect(button.querySelector('svg')).toBeNull()
    })

    it('keeps a current derive after the counts', () => {
      renderHeader({ model: ago(3) })

      const text = line().textContent?.replace(/\s+/g, ' ').trim()
      expect(text).toMatch(
        /^8 modules\s*·\s*Components\s*·\s*derived 3 minutes ago$/,
      )
    })

    it('says nothing of a derive before its record lands (no run on the model)', () => {
      renderHeader({ model: { ...pyDddModel, run: null } })

      expect(header().queryByText(/^derived /)).toBeNull()
      expect(header().queryByRole('button', { name: /^derived/ })).toBeNull()
      // the structural layer still has its model
      expect(line()).toHaveTextContent('Components')
    })

    it('says nothing of a derive when there is no model', () => {
      renderHeader()

      expect(header().queryByRole('button', { name: /^derived/ })).toBeNull()
    })

    describe('a derive that failed', () => {
      const failedDerive = (finishedAt: string) =>
        indexedRepositoryFixture({
          id: REPOSITORY.id,
          last_run: runFixture({
            id: 'run_failed',
            kind: 'derive',
            status: 'failed',
            finished_at: finishedAt,
            error: {
              type: 'tree-superseded',
              detail:
                'The code changed while the models were derived. Derive again.',
            },
          }),
        })
      const derivedAt = (iso: string): ModelOut => ({
        ...pyDddModel,
        derived_at: iso,
      })

      it('says Derive failed when there is no model, and opens the run’s record', async () => {
        const onSelect = vi.fn()
        const { user } = renderHeader({
          repository: failedDerive('2026-11-03T10:00:00Z'),
          onSelect,
        })

        await user.click(
          header().getByRole('button', { name: 'Derive failed' }),
        )

        expect(onSelect).toHaveBeenCalledWith(runNodeId('run_failed'))
      })

      it('says it in place of derived <time> ago when it finished after the model was derived', () => {
        renderHeader({
          repository: failedDerive('2026-11-03T10:00:00Z'),
          model: derivedAt('2026-11-03T09:00:00Z'),
        })

        expect(
          header().getByRole('button', { name: 'Derive failed' }),
        ).toBeVisible()
        expect(header().queryByText(/^derived /)).toBeNull()
      })

      it('leads the line, so a narrow strip that cuts it from its end keeps the failure', () => {
        renderHeader({
          repository: failedDerive('2026-11-03T10:00:00Z'),
          model: derivedAt('2026-11-03T09:00:00Z'),
        })

        const line = header()
          .getByText(/modules/)
          .closest('p') as HTMLElement
        expect(line.textContent?.trim().startsWith('Derive failed')).toBe(true)
      })

      it('says nothing of it when the model on screen was derived after it', () => {
        renderHeader({
          repository: failedDerive('2026-11-03T10:00:00Z'),
          model: derivedAt('2026-11-03T11:00:00Z'),
        })

        expect(header().queryByText('Derive failed')).toBeNull()
        expect(header().getByText(/^derived /)).toBeVisible()
      })

      it('is never said by colour alone: a glyph and the words', () => {
        renderHeader({ repository: failedDerive('2026-11-03T10:00:00Z') })

        const button = header().getByRole('button', { name: 'Derive failed' })
        expect(button.querySelector('svg')).toHaveClass('lucide-circle-alert')
        expect(button).toHaveTextContent('Derive failed')
      })

      it('is not said of a scan that failed', () => {
        renderHeader({
          repository: indexedRepositoryFixture({
            id: REPOSITORY.id,
            last_run: runFixture({ status: 'failed' }),
          }),
        })

        expect(header().queryByText('Derive failed')).toBeNull()
      })

      it('is not said of a derive that was cancelled', () => {
        renderHeader({
          repository: indexedRepositoryFixture({
            id: REPOSITORY.id,
            last_run: runFixture({ kind: 'derive', status: 'cancelled' }),
          }),
        })

        expect(header().queryByText('Derive failed')).toBeNull()
      })
    })

    it('says Deriving… while a derive runs, and opens its steps in the card', async () => {
      const onSelect = vi.fn()
      const { user } = renderHeader({
        repository: indexedRepositoryFixture({
          id: REPOSITORY.id,
          last_run: runFixture({
            id: 'run_derive',
            kind: 'derive',
            status: 'running',
          }),
        }),
        onSelect,
      })

      await user.click(header().getByRole('button', { name: /^Deriving/ }))

      expect(onSelect).toHaveBeenCalledWith(runNodeId('run_derive'))
    })

    it('says Deriving… beside the model it replaces', () => {
      renderHeader({
        model: ago(3),
        repository: indexedRepositoryFixture({
          id: REPOSITORY.id,
          last_run: runFixture({ kind: 'derive', status: 'queued' }),
        }),
      })

      expect(header().getByText('Deriving…')).toBeVisible()
      expect(header().getByText(/^derived /)).toBeVisible()
    })

    it('does not say Deriving… for a scan', () => {
      renderHeader({
        repository: indexedRepositoryFixture({
          id: REPOSITORY.id,
          last_run: runFixture({ status: 'running' }),
        }),
      })

      expect(header().queryByText(/Deriving/)).toBeNull()
    })
  })

  describe('the model in the "…" menu', () => {
    beforeEach(readTheSavedView)

    it('marks the button when the structural layer is off although a model holds components', () => {
      // the corpus's test modules are hidden until shown, which would mark the button too
      useCodeMapStore.getState().setShowTests(REPOSITORY.id, true)
      useCodeMapStore.getState().setLayer(REPOSITORY.id, 'structural', false)
      renderHeader({ model: pyDddModel })

      expect(
        header().getByRole('button', {
          name: 'More for python-ddd, Structural model is off',
        }),
      ).toBeVisible()
    })

    it('does not mark the button for a structural layer that is off with no model to hold', () => {
      useCodeMapStore.getState().setShowTests(REPOSITORY.id, true)
      useCodeMapStore.getState().setLayer(REPOSITORY.id, 'structural', false)
      renderHeader()

      expect(
        header().getByRole('button', { name: 'More for python-ddd' }),
      ).toBeVisible()
    })

    it('offers no Rescan to choose while models are being derived', async () => {
      const { user } = renderHeader({
        repository: indexedRepositoryFixture({
          id: REPOSITORY.id,
          name: 'python-ddd',
          last_run: runFixture({ kind: 'derive', status: 'running' }),
        }),
      })

      await user.click(
        header().getByRole('button', { name: /^More for python-ddd/ }),
      )

      expect(
        await screen.findByRole('menuitem', { name: 'Rescan' }),
      ).toHaveAttribute('aria-disabled', 'true')
      expect(screen.queryByRole('menuitem', { name: 'Stop scan' })).toBeNull()
    })

    it('counts the model’s components in the Show menu', async () => {
      const { user } = renderHeader({ model: pyDddModel })

      await user.click(
        header().getByRole('button', { name: /^More for python-ddd/ }),
      )

      expect(
        await screen.findByRole('menuitem', {
          name: 'Structural model · Components, 8 components, shown',
        }),
      ).toBeVisible()
    })

    // The header's counts say what the canvas draws, so with the structural grouping on screen they
    // are the structural projection's (`projectStructural(…).hidden`), Code on or off.
    describe('what the view leaves out', () => {
      const dddMap: CodeMapState = {
        kind: 'ready',
        map: { ...MAP, input: dddCode },
      }
      const folded = (code: boolean) =>
        projectStructural(dddCode, toStructuralInput(pyDddModel), {
          expanded: new Set(
            dddCode.nodes
              .filter((node) => node.kind === 'package')
              .map((node) => node.id),
          ),
          showTests: false,
          level: 'package',
          hiddenKinds: new Set(),
          code,
          structural: true,
        }).hidden.level

      it('folds the modules the Packages level folds into outlines, with Code on', async () => {
        expect(folded(true)).toBeGreaterThan(0)
        const { user } = renderHeader({
          codeMap: dddMap,
          level: 'package',
          model: pyDddModel,
        })
        await user.click(
          header().getByRole('button', { name: /^More for python-ddd/ }),
        )
        await screen.findByRole('menu')

        const code = await openCodeSubmenu(user)

        expect(code.getByText(`${folded(true)} folded`)).toBeVisible()
      })

      // With Code off the components are the only nodes, and the code's filters hide nothing of
      // them: the structural projection counts no import edge as not drawn, where the code
      // projection, with the third-party packages filtered out, counts the imports of them.
      const notDrawn = (kind: 'structural' | 'code') => {
        const options = {
          expanded: new Set(
            dddCode.nodes
              .filter((node) => node.kind === 'package')
              .map((node) => node.id),
          ),
          showTests: false,
          level: 'module' as const,
          hiddenKinds: new Set(['external' as const]),
        }
        return kind === 'code'
          ? project(dddCode, options).hidden.edges
          : projectStructural(dddCode, toStructuralInput(pyDddModel), {
              ...options,
              code: false,
              structural: true,
            }).hidden.edges
      }

      it('counts no edge as not drawn with Code off: the components are the nodes', async () => {
        // the two projections differ here, so the note below can only come from the model
        expect(notDrawn('structural')).toBe(0)
        expect(notDrawn('code')).toBeGreaterThan(0)
        useCodeMapStore.getState().setLayer(REPOSITORY.id, 'code', false)
        useCodeMapStore
          .getState()
          .setKindHidden(REPOSITORY.id, 'external', true)
        const { user } = renderHeader({ codeMap: dddMap, model: pyDddModel })
        await user.click(
          header().getByRole('button', { name: /^More for python-ddd/ }),
        )
        await screen.findByRole('menu')

        const code = await openCodeSubmenu(user)

        expect(code.queryByText(/not drawn/)).toBeNull()
      })

      it('counts the code’s own edges as not drawn with Code off and no model', async () => {
        useCodeMapStore.getState().setLayer(REPOSITORY.id, 'code', false)
        useCodeMapStore
          .getState()
          .setKindHidden(REPOSITORY.id, 'external', true)
        const { user } = renderHeader({ codeMap: dddMap })
        await user.click(
          header().getByRole('button', { name: /^More for python-ddd/ }),
        )
        await screen.findByRole('menu')

        const code = await openCodeSubmenu(user)

        const note = code.getByText(/import edges? not drawn/)
        expect(note).toBeVisible()
        expect(note).toHaveTextContent(String(notDrawn('code')))
      })

      it('is the code’s own count without a model', async () => {
        const { user } = renderHeader({ codeMap: dddMap, level: 'package' })
        await user.click(
          header().getByRole('button', { name: /^More for python-ddd/ }),
        )
        await screen.findByRole('menu')

        const code = await openCodeSubmenu(user)

        expect(code.queryByText(/folded/)).toBeNull()
      })
    })
  })

  describe('Search', () => {
    it('is not offered: the code map has no search for now', () => {
      renderHeader()

      expect(screen.queryByRole('button', { name: /^Search/ })).toBeNull()
    })

    it('takes no slash for it', async () => {
      const { user } = renderHeader()
      header().getByRole('button', { name: 'Toggle sidebar' }).focus()

      await user.keyboard('/')

      expect(screen.queryByRole('dialog')).toBeNull()
      expect(screen.queryByRole('combobox')).toBeNull()
    })
  })

  describe('the More menu before the saved view is read', () => {
    // Anything that writes the repository's view before its saved view has been read makes
    // `hydrate` skip the saved one, which the next save then overwrites (frontend.md).
    const onLevelChange = vi.fn()
    const openMenu = async () => {
      onLevelChange.mockClear()
      const { user } = renderHeader({ onLevelChange })
      await user.click(
        header().getByRole('button', { name: /^More for python-ddd/ }),
      )
      return { user, menu: within(await screen.findByRole('menu')) }
    }

    // the level and the filters are in the Code layer's submenu, which a disabled row never opens
    it.each([
      ['menuitem', /^Code,/],
      ['menuitem', 'Reset layout'],
    ] as const)(
      'cannot choose %s %s, which would write the view',
      async (role, name) => {
        const { user, menu } = await openMenu()

        const item = menu.getByRole(role, { name })
        await user.click(item)
        item.focus()
        await user.keyboard('{ArrowRight}')

        expect(item).toHaveAttribute('aria-disabled', 'true')
        expect(screen.getAllByRole('menu')).toHaveLength(1)
        expect(useCodeMapStore.getState().views[REPOSITORY.id]).toBeUndefined()
        expect(useCodeMapStore.getState().resetRequest).toBeNull()
        expect(onLevelChange).not.toHaveBeenCalled()
      },
    )

    it('keeps the app-wide preferences, which are not the view, on offer', async () => {
      const { menu } = await openMenu()

      expect(
        menu.getByRole('menuitemcheckbox', { name: 'Snap to grid' }),
      ).not.toHaveAttribute('aria-disabled', 'true')
      expect(
        menu.getByRole('menuitemcheckbox', { name: 'Minimap' }),
      ).not.toHaveAttribute('aria-disabled', 'true')
    })

    it('offers them once the saved view lands, with the menu open', async () => {
      const { menu } = await openMenu()
      expect(menu.getByRole('menuitem', { name: /^Code,/ })).toHaveAttribute(
        'aria-disabled',
        'true',
      )

      await readTheSavedView()

      await waitFor(() =>
        expect(
          menu.getByRole('menuitem', { name: /^Code,/ }),
        ).not.toHaveAttribute('aria-disabled', 'true'),
      )
      expect(
        menu.getByRole('menuitem', { name: 'Reset layout' }),
      ).not.toHaveAttribute('aria-disabled', 'true')
    })
  })

  describe('Derive models', () => {
    const INDEXED = indexedRepositoryFixture({
      id: REPOSITORY.id,
      name: 'python-ddd',
    })
    const derive = () => header().getByRole('button', { name: 'Derive models' })

    it('is an outline button', () => {
      renderHeader({ repository: INDEXED })

      expect(derive()).toHaveClass('border-border')
    })

    it('starts a derive run', async () => {
      const asked: string[] = []
      server.use(
        http.post('*/api/repositories/:repositoryId/derive', ({ params }) => {
          asked.push(String(params.repositoryId))
          return HttpResponse.json(runFixture({ kind: 'derive' }), {
            status: 202,
          })
        }),
      )
      const { user } = renderHeader({ repository: INDEXED })
      expect(derive()).not.toHaveAttribute('aria-disabled')

      await user.click(derive())

      await waitFor(() => expect(asked).toEqual([REPOSITORY.id]))
    })

    it.each<[string, RepositoryOut, string]>([
      [
        'before indexing',
        repositoryFixture({ id: REPOSITORY.id, name: 'python-ddd' }),
        'Available once this repository is indexed',
      ],
      [
        'during a scan',
        indexedRepositoryFixture({
          id: REPOSITORY.id,
          name: 'python-ddd',
          last_run: runFixture({ status: 'running' }),
        }),
        'Available once the scan finishes',
      ],
      [
        'during the first scan, before there is an index',
        unscannedRepositoryFixture({
          id: REPOSITORY.id,
          name: 'python-ddd',
          last_run: runFixture({ status: 'queued' }),
        }),
        'Available once the scan finishes',
      ],
      [
        'while deriving',
        indexedRepositoryFixture({
          id: REPOSITORY.id,
          name: 'python-ddd',
          last_run: runFixture({ kind: 'derive', status: 'running' }),
        }),
        'Models are being derived',
      ],
    ])('is unavailable %s, and says why', (_name, repository, reason) => {
      renderHeader({ repository })

      expect(derive()).toHaveAttribute('aria-disabled', 'true')
      expect(derive()).toHaveAccessibleDescription(reason)
    })

    it('is available again once a scan or a derive has finished', () => {
      renderHeader({
        repository: indexedRepositoryFixture({
          id: REPOSITORY.id,
          last_run: runFixture({ kind: 'derive', status: 'succeeded' }),
        }),
      })

      expect(derive()).not.toHaveAttribute('aria-disabled')
    })
  })

  describe('the More menu', () => {
    // its view-writing items wait for the saved view (see `before the saved view is read`, below)
    beforeEach(readTheSavedView)
    // the corpus's test modules are hidden until asked for, so the button is marked unless a test
    // shows them: `more()` finds it either way
    const more = () =>
      header().getByRole('button', { name: /^More for python-ddd/ })
    const showEverything = () =>
      useCodeMapStore.getState().setShowTests(REPOSITORY.id, true)

    it('is an outline button', () => {
      renderHeader()

      expect(more()).toHaveClass('border-border')
    })

    it('has a Canvas group with Snap to grid, Reset layout, the layers and the minimap', async () => {
      const { user } = renderHeader()

      await user.click(more())

      const menu = await screen.findByRole('menu')
      const canvas = within(menu).getByRole('group', { name: 'Canvas' })
      expect(
        within(canvas).getByRole('menuitemcheckbox', { name: 'Snap to grid' }),
      ).toBeVisible()
      expect(
        within(canvas).getByRole('menuitem', { name: 'Reset layout' }),
      ).toBeVisible()
      // the map's eight modules, and no model yet
      expect(
        within(canvas).getByRole('menuitem', {
          name: 'Code, 8 modules, shown',
        }),
      ).toBeVisible()
      expect(
        within(canvas).getByRole('menuitem', {
          name: 'Structural model · Components, 0 components',
        }),
      ).toBeVisible()
      expect(
        within(canvas).getByRole('menuitemcheckbox', { name: 'Minimap' }),
      ).toBeVisible()
    })

    it('keeps the level and the filters with counts under Code ›', async () => {
      const { user } = renderHeader()
      await user.click(more())
      await screen.findByRole('menu')

      const code = await openCodeSubmenu(user)

      expect(
        code.getByRole('menuitemradio', { name: 'Modules' }),
      ).toHaveAttribute('aria-checked', 'true')
      expect(
        code.getByRole('menuitemradio', { name: /^Packages/ }),
      ).toBeVisible()
      // the repository's three test modules, two third-party packages and one standard-library one
      expect(
        code.getByRole('menuitemcheckbox', { name: /^Test code/ }),
      ).toHaveTextContent('3')
      expect(
        code.getByRole('menuitemcheckbox', { name: /^Third-party packages/ }),
      ).toHaveTextContent('2')
      expect(
        code.getByRole('menuitemcheckbox', { name: /^Standard library/ }),
      ).toHaveTextContent('1')
    })

    it('has a second group, labelled with the repository, with Rescan and Copy path', async () => {
      const { user } = renderHeader()

      await user.click(more())

      const menu = await screen.findByRole('menu')
      const group = within(menu).getByRole('group', { name: 'python-ddd' })
      expect(
        within(group)
          .getAllByRole('menuitem')
          .map((item) => item.textContent),
      ).toEqual(['Rescan', 'Copy path'])
    })

    it('keeps the two groups apart with a separator', async () => {
      const { user } = renderHeader()

      await user.click(more())

      const menu = await screen.findByRole('menu')
      const last = within(menu).getAllByRole('separator').at(-1)
      expect(last?.nextElementSibling).toBe(
        within(menu).getByRole('group', { name: 'python-ddd' }),
      )
    })

    it('draws the Canvas group, with the layers at zero, while no map is on screen', async () => {
      const { user } = renderHeader({ codeMap: { kind: 'indexing' } })

      await user.click(more())

      const menu = await screen.findByRole('menu')
      expect(
        within(menu).getByRole('menuitem', { name: 'Code, 0 modules' }),
      ).toHaveAttribute('aria-disabled', 'true')
      expect(
        within(menu).getByRole('group', { name: 'python-ddd' }),
      ).toBeVisible()
    })

    describe('the mark', () => {
      it('marks the more button when filters hide something', () => {
        renderHeader()

        expect(
          header().getByRole('button', {
            name: 'More for python-ddd, filters on',
          }),
        ).toBeVisible()
      })

      it('does not mark it when nothing is filtered out', () => {
        showEverything()
        renderHeader()

        expect(
          header().getByRole('button', { name: 'More for python-ddd' }),
        ).toBeVisible()
      })

      it('the … button carries its dot while Code is off', () => {
        showEverything()
        useCodeMapStore.getState().setLayer(REPOSITORY.id, 'code', false)
        renderHeader()

        const button = header().getByRole('button', {
          name: 'More for python-ddd, Code is off',
        })
        expect(
          button.querySelector('[aria-hidden="true"]:not(svg)'),
        ).not.toBeNull()
      })

      it('no dot for a layer with nothing in it', () => {
        showEverything()
        // no model exists yet, so these layers hide nothing by being off
        for (const layer of [
          'structural',
          'behavioral',
          'quantitative',
        ] as const)
          useCodeMapStore.getState().setLayer(REPOSITORY.id, layer, false)
        renderHeader()

        expect(
          header().getByRole('button', { name: 'More for python-ddd' }),
        ).toBeVisible()
      })

      it('says filters on only while the code is shown', () => {
        // the test modules are hidden: with the code off the filters hide nothing more
        useCodeMapStore.getState().setLayer(REPOSITORY.id, 'code', false)
        renderHeader()

        expect(
          header().getByRole('button', {
            name: 'More for python-ddd, Code is off',
          }),
        ).toBeVisible()
      })

      it('does not mark it for the level alone', () => {
        showEverything()
        renderHeader({ level: 'package' })

        expect(
          header().getByRole('button', { name: 'More for python-ddd' }),
        ).toBeVisible()
      })

      it('draws a dot for the eye, and leaves the name to carry it for everyone else', () => {
        renderHeader()

        expect(
          more().querySelector('[aria-hidden="true"]:not(svg)'),
        ).not.toBeNull()
      })

      it('goes when the menu lets everything in', async () => {
        const { user } = renderHeader()
        await user.click(more())
        await screen.findByRole('menu')

        await user.click(
          (await openCodeSubmenu(user)).getByRole('menuitemcheckbox', {
            name: /^Test code/,
          }),
        )

        expect(
          header().getByRole('button', { name: 'More for python-ddd' }),
        ).toBeVisible()
      })
    })

    it('chooses the level from the menu', async () => {
      const onLevelChange = vi.fn()
      const { user } = renderHeader({ onLevelChange })
      await user.click(more())
      await screen.findByRole('menu')

      await user.click(
        (await openCodeSubmenu(user)).getByRole('menuitemradio', {
          name: /^Packages/,
        }),
      )

      expect(onLevelChange).toHaveBeenCalledExactlyOnceWith('package')
    })

    it('hides the minimap, and remembers it', async () => {
      const { user } = renderHeader()
      await user.click(more())

      await user.click(
        within(await screen.findByRole('menu')).getByRole('menuitemcheckbox', {
          name: 'Minimap',
        }),
      )

      expect(useLayoutStore.getState().minimapOpen).toBe(false)
    })

    it('offers Stop scan, and not Rescan, while a scan is under way', async () => {
      const { user } = renderHeader({
        repository: {
          ...REPOSITORY,
          last_run: runFixture({ id: 'run_live', status: 'running' }),
        },
      })

      await user.click(more())

      const menu = await screen.findByRole('menu')
      expect(
        within(menu).getByRole('menuitem', { name: 'Stop scan' }),
      ).toBeVisible()
      expect(
        within(menu).queryByRole('menuitem', { name: 'Rescan' }),
      ).toBeNull()
    })

    it('rescans the repository', async () => {
      const asked: string[] = []
      server.use(
        http.post('*/api/repositories/:repositoryId/scan', ({ params }) => {
          asked.push(String(params.repositoryId))
          return HttpResponse.json(runFixture(), { status: 202 })
        }),
      )
      const { user } = renderHeader()

      await user.click(more())
      await user.click(
        within(await screen.findByRole('menu')).getByRole('menuitem', {
          name: 'Rescan',
        }),
      )

      await waitFor(() => expect(asked).toEqual([REPOSITORY.id]))
    })

    it('stops the scan', async () => {
      const stopped: string[] = []
      server.use(
        http.post('*/api/runs/:runId/cancel', ({ params }) => {
          stopped.push(String(params.runId))
          return HttpResponse.json(runFixture({ status: 'cancelled' }))
        }),
      )
      const { user } = renderHeader({
        repository: {
          ...REPOSITORY,
          last_run: runFixture({ id: 'run_live', status: 'running' }),
        },
      })

      await user.click(more())
      await user.click(
        within(await screen.findByRole('menu')).getByRole('menuitem', {
          name: 'Stop scan',
        }),
      )

      await waitFor(() => expect(stopped).toEqual(['run_live']))
    })

    it('asks the canvas to reset the layout', async () => {
      const { user } = renderHeader()

      await user.click(more())
      await user.click(
        within(await screen.findByRole('menu')).getByRole('menuitem', {
          name: 'Reset layout',
        }),
      )

      expect(useCodeMapStore.getState().resetRequest).toEqual({
        repositoryId: REPOSITORY.id,
      })
    })

    it('says Resetting layout… and cannot reset again while a reset runs', async () => {
      const { user } = renderHeader()
      act(() =>
        useCodeMapStore.setState({ resetting: new Set([REPOSITORY.id]) }),
      )

      await user.click(more())
      const busy = within(await screen.findByRole('menu')).getByRole(
        'menuitem',
        { name: 'Resetting layout…' },
      )
      await user.click(busy)

      expect(busy).toHaveAttribute('aria-disabled', 'true')
      expect(useCodeMapStore.getState().resetRequest).toBeNull()
    })

    it('cannot reset a layout that is not there yet', async () => {
      const { user } = renderHeader({ codeMap: { kind: 'indexing' } })

      await user.click(more())
      const reset = within(await screen.findByRole('menu')).getByRole(
        'menuitem',
        { name: 'Reset layout' },
      )
      await user.click(reset)

      expect(reset).toHaveAttribute('aria-disabled', 'true')
      expect(useCodeMapStore.getState().resetRequest).toBeNull()
    })

    it('says so in the shell’s alerts when the clipboard refuses the path', async () => {
      const { user } = renderHeader()
      vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValueOnce(
        new DOMException('denied', 'NotAllowedError'),
      )

      await user.click(more())
      await user.click(
        within(await screen.findByRole('menu')).getByRole('menuitem', {
          name: 'Copy path',
        }),
      )

      await waitFor(() =>
        expect(useRepositoryActionFailures.getState().failures).toEqual([
          expect.objectContaining({
            repositoryId: REPOSITORY.id,
            action: 'copy',
            title: 'Could not copy the path of python-ddd',
            detail: 'The clipboard did not accept it. Try again in a moment.',
          }),
        ]),
      )
    })

    it('says nothing of the clipboard when the path was copied', async () => {
      const { user } = renderHeader()

      await user.click(more())
      await user.click(
        within(await screen.findByRole('menu')).getByRole('menuitem', {
          name: 'Copy path',
        }),
      )

      await expect(navigator.clipboard.readText()).resolves.toBe(
        '/Users/ana/code/python-ddd',
      )
      expect(useRepositoryActionFailures.getState().failures).toEqual([])
    })

    it('copies the folder path', async () => {
      const { user } = renderHeader()

      await user.click(more())
      await user.click(
        within(await screen.findByRole('menu')).getByRole('menuitem', {
          name: 'Copy path',
        }),
      )

      await expect(navigator.clipboard.readText()).resolves.toBe(
        '/Users/ana/code/python-ddd',
      )
      expect(screen.queryByRole('menu')).toBeNull()
    })
  })
})
