import { render, screen } from '@testing-library/react'
import { Component, type ReactNode, useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import {
  ContextualCommandsProvider,
  useContextualCommands,
  useRegisteredCommands,
} from './contextual'
import type { Command } from './registry'

const command = (id: string, extra: Partial<Command> = {}): Command => ({
  id,
  title: `Command ${id}`,
  group: 'View',
  isAvailable: () => true,
  run: () => {},
  ...extra,
})

const BASE = [command('base.one')]

/** What the palette would list. */
function Listed() {
  const commands = useRegisteredCommands()
  return (
    <ul aria-label="Registered">
      {commands.map((each) => (
        <li key={each.id}>{each.id}</li>
      ))}
    </ul>
  )
}

function Feature({ commands }: { commands: Command[] }) {
  useContextualCommands(commands)
  return null
}

const listed = () =>
  screen.queryAllByRole('listitem').map((item) => item.textContent)

describe('contextual commands', () => {
  it('lists nothing until a feature registers', () => {
    render(
      <ContextualCommandsProvider base={BASE}>
        <Listed />
      </ContextualCommandsProvider>,
    )

    expect(listed()).toEqual([])
  })

  it('registers a mounted feature’s commands and removes them when it unmounts', () => {
    const mine = [command('map.fit'), command('map.search')]
    const view = render(
      <ContextualCommandsProvider base={BASE}>
        <Listed />
        <Feature commands={mine} />
      </ContextualCommandsProvider>,
    )
    expect(listed()).toEqual(['map.fit', 'map.search'])

    view.rerender(
      <ContextualCommandsProvider base={BASE}>
        <Listed />
      </ContextualCommandsProvider>,
    )

    expect(listed()).toEqual([])
  })

  it('replaces a feature’s commands when it registers others (a label that changes)', () => {
    function Toggling() {
      const [on, setOn] = useState(false)
      useContextualCommands([
        command('map.tests', {
          title: on ? 'Hide test code' : 'Show test code',
        }),
      ])
      return (
        <button type="button" onClick={() => setOn(!on)}>
          flip
        </button>
      )
    }
    function Titles() {
      return (
        <ul aria-label="Titles">
          {useRegisteredCommands().map((each) => (
            <li key={each.id}>{each.title}</li>
          ))}
        </ul>
      )
    }
    render(
      <ContextualCommandsProvider base={BASE}>
        <Titles />
        <Toggling />
      </ContextualCommandsProvider>,
    )
    expect(listed()).toEqual(['Show test code'])

    screen.getByRole('button', { name: 'flip' }).click()

    return screen
      .findByText('Hide test code')
      .then(() => expect(listed()).toEqual(['Hide test code']))
  })

  it('keeps two features’ commands apart', () => {
    const view = render(
      <ContextualCommandsProvider base={BASE}>
        <Listed />
        <Feature commands={[command('a')]} />
        <Feature commands={[command('b')]} />
      </ContextualCommandsProvider>,
    )
    expect(listed()).toEqual(['a', 'b'])

    view.rerender(
      <ContextualCommandsProvider base={BASE}>
        <Listed />
        <Feature commands={[command('b')]} />
      </ContextualCommandsProvider>,
    )

    expect(listed()).toEqual(['b'])
  })

  it('does nothing without a provider (a feature on its own)', () => {
    render(<Feature commands={[command('a')]} />)
    expect(listed()).toEqual([])
  })

  it('refuses an id the app already uses', () => {
    // React reports the error it rethrows
    vi.spyOn(console, 'error').mockImplementation(() => {})
    expect(() =>
      render(
        <ContextualCommandsProvider base={BASE}>
          <Feature commands={[command('base.one')]} />
        </ContextualCommandsProvider>,
      ),
    ).toThrow(/"base\.one" is already in use/)
    vi.restoreAllMocks()
  })

  it('refuses a global shortcut the app already binds', () => {
    vi.spyOn(console, 'error').mockImplementation(() => {})
    const bound = [command('base.k', { shortcut: { key: 'k', mod: true } })]
    expect(() =>
      render(
        <ContextualCommandsProvider base={bound}>
          <Feature
            commands={[command('map.k', { shortcut: { key: 'k', mod: true } })]}
          />
        </ContextualCommandsProvider>,
      ),
    ).toThrow(/"map\.k".*"base\.k"/)
    vi.restoreAllMocks()
  })

  it('refuses an id that another feature has registered', () => {
    vi.spyOn(console, 'error').mockImplementation(() => {})
    expect(() =>
      render(
        <ContextualCommandsProvider base={BASE}>
          <Feature commands={[command('a')]} />
          <Feature commands={[command('a')]} />
        </ContextualCommandsProvider>,
      ),
    ).toThrow(/"a" is already in use/)
    vi.restoreAllMocks()
  })

  it('surfaces a clash at the feature that registered, and leaves the page standing', () => {
    vi.spyOn(console, 'error').mockImplementation(() => {})
    class Boundary extends Component<
      { children: ReactNode },
      { error: Error | null }
    > {
      override state = { error: null as Error | null }
      static getDerivedStateFromError(error: Error) {
        return { error }
      }
      override render() {
        return this.state.error === null ? (
          this.props.children
        ) : (
          <p role="alert">the feature failed: {this.state.error.message}</p>
        )
      }
    }
    render(
      <ContextualCommandsProvider base={BASE}>
        <Listed />
        <Feature commands={[command('fine')]} />
        <Boundary>
          <Feature commands={[command('base.one')]} />
        </Boundary>
      </ContextualCommandsProvider>,
    )

    expect(screen.getByRole('alert')).toHaveTextContent(
      'the feature failed: The command id "base.one" is already in use',
    )
    // what registered properly, and the page that lists it, are still there
    expect(screen.getByRole('list', { name: 'Registered' })).toBeVisible()
    expect(listed()).toEqual(['fine'])
    vi.restoreAllMocks()
  })
})
