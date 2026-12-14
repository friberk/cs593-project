import { act, fireEvent, screen, within } from '@testing-library/react'
import { ReactFlowProvider, useStoreApi } from '@xyflow/react'
import { type ReactElement, StrictMode, useEffect } from 'react'
import { describe, expect, it, vi } from 'vitest'
import {
  ContextualCommandsProvider,
  useRegisteredCommands,
} from '@/shared/commands/contextual'
import { type CommandContext, searchScore } from '@/shared/commands/registry'
import { useLayoutStore } from '@/shared/layout/layoutStore'
import { renderCodeMap } from '@/test/codeMap'
import { setMediaFeatures } from '@/test/matchMedia'
import CodeMapCanvas, { type CodeMapCanvasProps } from '../CodeMapCanvas'
import { CodeMapPane } from '../CodeMapPane'
import { DEFAULT_LAYERS } from '../layers'
import { createSyncLayout } from '../layout/syncLayout'
import type { LayoutEngine, LayoutInput } from '../layout/types'
import { codeMap, pkgNode, srcLayout } from '../projection/fixtures'
import { selectLayout, selectView, useCodeMapStore } from '../useCodeMapStore'

// What the canvas offers the palette while a map is on screen, and what each command does. The
// palette itself is the app's (`app/commands`); here a list of buttons stands in for it.

const ctx = {} as CommandContext

function Palette() {
  const commands = useRegisteredCommands()
  return (
    <ul aria-label="Commands">
      {commands.map((command) => (
        <li key={command.id}>
          <button
            type="button"
            disabled={command.isEnabled?.(ctx) === false}
            onClick={() => command.run(ctx)}
          >
            {command.title}
          </button>
          {command.shortcut === undefined ? null : (
            <kbd>{command.shortcut.key}</kbd>
          )}
        </li>
      ))}
    </ul>
  )
}

function props(
  overrides: Partial<CodeMapCanvasProps> = {},
): CodeMapCanvasProps {
  return {
    repositoryId: 'repo',
    input: srcLayout,
    level: 'module',
    selected: null,
    onSelect: vi.fn(),
    onLevelChange: vi.fn(),
    structural: null,
    layers: DEFAULT_LAYERS,
    ...overrides,
  }
}

function withPalette(canvas: ReactElement | null) {
  return (
    <ContextualCommandsProvider base={[]}>
      <Palette />
      {canvas}
    </ContextualCommandsProvider>
  )
}

const titles = () =>
  within(screen.getByRole('list', { name: 'Commands' }))
    .queryAllByRole('button')
    .map((button) => button.textContent)
/** A command of the palette's list: the pill has buttons of the same names, which are not these. */
const command = (title: string) =>
  within(screen.getByRole('list', { name: 'Commands' })).getByRole('button', {
    name: title,
  })
const run = (title: string) => fireEvent.click(command(title))

function open() {
  useCodeMapStore.getState().seed('repo', new Set(['dir:src']))
}

describe('the code map’s palette commands', () => {
  it('are offered while a map is on screen, and exactly these', async () => {
    open()
    renderCodeMap(withPalette(<CodeMapCanvas {...props()} />))

    await vi.waitFor(() =>
      expect(titles()).toEqual([
        'Show packages only',
        'Show test code',
        'Zoom to fit',
        'Zoom to 100%',
        'Switch to Pan',
        'Lock node positions',
        'Turn snap to grid off',
        'Reset the code map layout',
      ]),
    )
  })

  it('offer no search: it is gone for now', async () => {
    open()
    renderCodeMap(withPalette(<CodeMapCanvas {...props()} />))
    await screen.findByRole('button', { name: 'Zoom to fit' })

    expect(titles().join('\n')).not.toMatch(/search/i)
  })

  it('offer only the other pointer mode, with its key: Pan (H) in Select', async () => {
    open()
    renderCodeMap(withPalette(<CodeMapCanvas {...props()} />))

    const pan = await screen.findByRole('button', { name: 'Switch to Pan' })

    expect(pan.parentElement).toHaveTextContent('h')
    expect(titles()).not.toContain('Switch to Select')
  })

  it('offer only the other pointer mode, with its key: Select (V) in Pan', async () => {
    useLayoutStore.setState({ canvasMode: 'pan' })
    open()
    renderCodeMap(withPalette(<CodeMapCanvas {...props()} />))

    const select = await screen.findByRole('button', {
      name: 'Switch to Select',
    })

    expect(select.parentElement).toHaveTextContent('v')
    expect(titles()).not.toContain('Switch to Pan')
  })

  it('are not offered before a map is drawn', async () => {
    open()
    const real = createSyncLayout()
    let release = () => {}
    const engine: LayoutEngine = {
      layout: (input) =>
        new Promise((resolve) => {
          release = () => resolve(real.layout(input))
        }),
      dispose: () => {},
    }
    renderCodeMap(withPalette(<CodeMapCanvas {...props()} />), { engine })
    await screen.findByRole('status', { name: 'Loading the code map' })

    expect(titles()).toEqual([])

    act(() => release())
    await vi.waitFor(() => expect(titles()).toHaveLength(8))
  })

  it('go when the map goes', async () => {
    open()
    const view = renderCodeMap(withPalette(<CodeMapCanvas {...props()} />))
    await vi.waitFor(() => expect(titles()).toHaveLength(8))

    view.rerender(withPalette(null))

    expect(titles()).toEqual([])
  })

  it('are not offered by a canvas with no provider above it', async () => {
    open()
    renderCodeMap(<CodeMapCanvas {...props()} />)

    expect(await screen.findByRole('tree')).toBeVisible()
  })

  it('offer Show modules instead at the Packages level', async () => {
    open()
    renderCodeMap(
      withPalette(<CodeMapCanvas {...props({ level: 'package' })} />),
    )

    expect(
      await screen.findByRole('button', { name: 'Show modules' }),
    ).toBeVisible()
    expect(
      screen.queryByRole('button', { name: 'Show packages only' }),
    ).not.toBeInTheDocument()
  })

  it('switch the pointer to Pan and back to Select (V and H do the same)', async () => {
    open()
    renderCodeMap(withPalette(<CodeMapCanvas {...props()} />))
    await screen.findByRole('button', { name: 'Switch to Pan' })

    run('Switch to Pan')
    expect(useLayoutStore.getState().canvasMode).toBe('pan')

    // the command has become the way back
    await screen.findByRole('button', { name: 'Switch to Select' })
    run('Switch to Select')
    expect(useLayoutStore.getState().canvasMode).toBe('select')
  })

  it('lock and unlock the node positions, and say which they will do', async () => {
    open()
    renderCodeMap(withPalette(<CodeMapCanvas {...props()} />))
    await vi.waitFor(() => expect(titles()).toContain('Lock node positions'))

    run('Lock node positions')

    expect(useLayoutStore.getState().nodesLocked).toBe(true)
    await vi.waitFor(() => expect(titles()).toContain('Unlock node positions'))
    run('Unlock node positions')
    expect(useLayoutStore.getState().nodesLocked).toBe(false)
  })

  it('turn snap to grid off and on, and say which they will do', async () => {
    open()
    renderCodeMap(withPalette(<CodeMapCanvas {...props()} />))
    await screen.findByRole('button', { name: 'Turn snap to grid off' })

    run('Turn snap to grid off')

    expect(useLayoutStore.getState().snapToGrid).toBe(false)
    await screen.findByRole('button', { name: 'Turn snap to grid on' })
    run('Turn snap to grid on')
    expect(useLayoutStore.getState().snapToGrid).toBe(true)
  })

  it('are found by the old name of Reset layout: a search for tidy finds it', async () => {
    open()
    let registered: ReturnType<typeof useRegisteredCommands> = []
    function Probe() {
      registered = useRegisteredCommands()
      return null
    }
    renderCodeMap(
      <ContextualCommandsProvider base={[]}>
        <Probe />
        <CodeMapCanvas {...props()} />
      </ContextualCommandsProvider>,
    )
    await vi.waitFor(() => expect(registered.length).toBeGreaterThan(0))

    // the palette's own filter, as the dialog hands it each command
    const found = registered
      .filter(
        (candidate) =>
          searchScore(candidate.title, 'tidy', candidate.keywords) > 0,
      )
      .map((candidate) => candidate.title)

    expect(found).toEqual(['Reset the code map layout'])
  })

  it('ask for the other level', async () => {
    open()
    const canvas = props()
    renderCodeMap(withPalette(<CodeMapCanvas {...canvas} />))
    await screen.findByRole('button', { name: 'Show packages only' })

    run('Show packages only')

    expect(canvas.onLevelChange).toHaveBeenCalledWith('package')
  })

  it('ask for modules at the Packages level', async () => {
    open()
    const canvas = props({ level: 'package' })
    renderCodeMap(withPalette(<CodeMapCanvas {...canvas} />))
    await screen.findByRole('button', { name: 'Show modules' })

    run('Show modules')

    expect(canvas.onLevelChange).toHaveBeenCalledWith('module')
  })

  it('show and hide test code, and say which they will do', async () => {
    open()
    renderCodeMap(withPalette(<CodeMapCanvas {...props()} />))
    await screen.findByRole('button', { name: 'Show test code' })

    run('Show test code')

    expect(selectView(useCodeMapStore.getState(), 'repo').showTests).toBe(true)
    await screen.findByRole('button', { name: 'Hide test code' })
    expect(
      screen.queryByRole('button', { name: 'Show test code' }),
    ).not.toBeInTheDocument()

    run('Hide test code')

    expect(selectView(useCodeMapStore.getState(), 'repo').showTests).toBe(false)
    await screen.findByRole('button', { name: 'Show test code' })
  })

  it('fit the map to the pane', async () => {
    setMediaFeatures({ prefersReducedMotion: true })
    open()
    let fits = 0
    function Probe() {
      const store = useStoreApi()
      useEffect(
        () =>
          store.subscribe((state, before) => {
            if (state.fitViewQueued && !before.fitViewQueued) fits += 1
          }),
        [store],
      )
      return null
    }
    renderCodeMap(
      <ReactFlowProvider>
        {withPalette(<CodeMapCanvas {...props()} />)}
        <Probe />
      </ReactFlowProvider>,
    )
    await screen.findByRole('button', { name: 'Zoom to fit' })
    await vi.waitFor(() =>
      expect(
        selectLayout(useCodeMapStore.getState(), 'repo', 'code')?.viewport,
      ).toBeTruthy(),
    )
    const before = fits

    run('Zoom to fit')

    await vi.waitFor(() => expect(fits).toBe(before + 1))
  })

  it('list Zoom to fit and Zoom to 100% with their keys, 1 and 0 (with Shift: the real palette draws that)', async () => {
    open()
    renderCodeMap(withPalette(<CodeMapCanvas {...props()} />))

    const fit = await screen.findByRole('button', { name: 'Zoom to fit' })
    const actual = await screen.findByRole('button', { name: 'Zoom to 100%' })

    expect(fit.parentElement).toHaveTextContent('1')
    expect(actual.parentElement).toHaveTextContent('0')
  })

  it('zoom to 100%', async () => {
    setMediaFeatures({ prefersReducedMotion: true })
    open()
    let zoom = () => 0
    function Probe() {
      const store = useStoreApi()
      zoom = () => store.getState().transform[2]
      return null
    }
    renderCodeMap(
      <ReactFlowProvider>
        {withPalette(<CodeMapCanvas {...props()} />)}
        <Probe />
      </ReactFlowProvider>,
    )
    await screen.findByRole('button', { name: 'Zoom to 100%' })
    await vi.waitFor(() =>
      expect(
        selectLayout(useCodeMapStore.getState(), 'repo', 'code')?.viewport,
      ).toBeTruthy(),
    )
    expect(zoom()).not.toBeCloseTo(1, 2)

    run('Zoom to 100%')

    await vi.waitFor(() => expect(zoom()).toBeCloseTo(1, 2))
  })

  it('reset the layout, once, and not again while it runs', async () => {
    open()
    const real = createSyncLayout()
    const calls: LayoutInput[] = []
    let release = () => {}
    const engine: LayoutEngine = {
      layout: (input) => {
        calls.push(input)
        if (calls.length < 2) return real.layout(input)
        return new Promise((resolve) => {
          release = () => resolve(real.layout(input))
        })
      },
      dispose: () => {},
    }
    renderCodeMap(withPalette(<CodeMapCanvas {...props()} />), { engine })
    await screen.findByRole('button', { name: 'Reset the code map layout' })

    run('Reset the code map layout')

    await vi.waitFor(() => expect(calls).toHaveLength(2))
    expect((calls[1] as LayoutInput).previous.size).toBe(0)
    // while it runs the command is there, but cannot be run
    await vi.waitFor(() =>
      expect(
        screen.getByRole('button', { name: 'Reset the code map layout' }),
      ).toBeDisabled(),
    )
    act(() => release())
    await vi.waitFor(() =>
      expect(
        screen.getByRole('button', { name: 'Reset the code map layout' }),
      ).toBeEnabled(),
    )
  })

  it('give Resetting layout… as the reason the reset cannot be run while it runs', async () => {
    open()
    const real = createSyncLayout()
    let calls = 0
    let release = () => {}
    const engine: LayoutEngine = {
      layout: (input) => {
        calls += 1
        if (calls < 2) return real.layout(input)
        return new Promise((resolve) => {
          release = () => resolve(real.layout(input))
        })
      },
      dispose: () => {},
    }
    let registered: ReturnType<typeof useRegisteredCommands> = []
    function Probe() {
      registered = useRegisteredCommands()
      return null
    }
    const reset = () =>
      registered.find((candidate) => candidate.id === 'code-map.reset')
    renderCodeMap(
      <ContextualCommandsProvider base={[]}>
        <Probe />
        <CodeMapCanvas {...props()} />
      </ContextualCommandsProvider>,
      { engine },
    )
    await vi.waitFor(() => expect(reset()).toBeDefined())

    act(() => reset()?.run(ctx))

    await vi.waitFor(() => expect(reset()?.isEnabled?.(ctx)).toBe(false))
    expect(reset()?.disabledReason).toBe('Resetting layout…')
    act(() => release())
  })

  it('settle when the page that lists them draws the canvas anew each time they change', async () => {
    // a parent that reads the commands and builds its callbacks inline re-renders on every
    // registration: that must not register again, and again
    open()
    const reported = vi.spyOn(console, 'error').mockImplementation(() => {})
    const onLevelChange = vi.fn()
    let renders = 0
    function Page() {
      renders += 1
      const commands = useRegisteredCommands()
      return (
        <>
          <p>{commands.length} commands</p>
          <CodeMapCanvas
            {...props({
              onLevelChange: (level) => onLevelChange(level),
            })}
          />
        </>
      )
    }
    renderCodeMap(
      <StrictMode>
        <ContextualCommandsProvider base={[]}>
          <Page />
        </ContextualCommandsProvider>
      </StrictMode>,
    )

    expect(await screen.findByText('8 commands')).toBeVisible()
    // The page is settled when flushing what is pending (effects, then whatever they schedule)
    // draws it no more. A registration that loops draws it on every flush, so the flushes are
    // bounded and the count is read after them.
    let before = renders
    let settled = false
    for (let flush = 0; flush < 20; flush += 1) {
      await act(async () => {})
      if (renders === before) {
        settled = true
        break
      }
      before = renders
    }
    expect(settled, 'a flush that drew the page no more').toBe(true)
    expect(reported).not.toHaveBeenCalled()
    reported.mockRestore()
  })
})

describe('the layer commands', () => {
  // The pane registers them, not the canvas: with the code off there is no canvas, and `Show code`
  // must still be in the palette.
  const layerTitles = () =>
    titles().filter(
      (title) =>
        /code$|model$|models$/.test(title ?? '') &&
        !/test code/.test(title ?? ''),
    )

  it('the palette offers Hide code and Show code', async () => {
    open()
    renderCodeMap(withPalette(<CodeMapPane canvas={props()} />))

    await screen.findByRole('button', { name: 'Hide code' })
    expect(titles()).not.toContain('Show code')

    run('Hide code')

    expect(selectView(useCodeMapStore.getState(), 'repo').layers.code).toBe(
      false,
    )
    // the canvas is gone with the code, and the command to bring it back is not
    expect(command('Show code')).toBeEnabled()
    expect(titles()).not.toContain('Hide code')

    run('Show code')

    expect(selectView(useCodeMapStore.getState(), 'repo').layers.code).toBe(
      true,
    )
    await screen.findByRole('button', { name: 'Hide code' })
  })

  it('keeps Hide code on offer for a map of packages alone', async () => {
    // no module to count, but the map is drawn: the code is not empty
    useCodeMapStore.getState().seed('repo', new Set(['dir:src']))
    renderCodeMap(
      withPalette(
        <CodeMapPane
          canvas={props({ input: codeMap([pkgNode('py:pkg:p')], []) })}
        />,
      ),
    )

    expect(
      await screen.findByRole('button', { name: 'Hide code' }),
    ).toBeEnabled()
  })

  it('offers a command for each layer', async () => {
    open()
    renderCodeMap(withPalette(<CodeMapPane canvas={props()} />))
    await screen.findByRole('button', { name: 'Hide code' })

    expect(layerTitles()).toEqual([
      'Hide code',
      'Show structural model',
      'Show behavioral models',
      'Show quantitative models',
    ])
  })

  it('commands for an empty layer are disabled', async () => {
    open()
    renderCodeMap(withPalette(<CodeMapPane canvas={props()} />))
    await screen.findByRole('button', { name: 'Hide code' })

    for (const title of [
      'Show structural model',
      'Show behavioral models',
      'Show quantitative models',
    ]) {
      expect(command(title)).toBeDisabled()
    }
  })

  it('are not offered while no map is on screen', () => {
    renderCodeMap(withPalette(<CodeMapPane />))

    expect(layerTitles()).toEqual([])
  })
})
