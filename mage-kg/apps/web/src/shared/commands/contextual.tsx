import {
  createContext,
  type ReactNode,
  useContext,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from 'react'
import { type Command, commandClash } from './registry'

// Commands that exist only while something is on screen (the code map's `Zoom to fit`). The app's
// own commands are a static list; a feature registers its own here when it mounts, and they go when
// it unmounts. A feature never imports the app layer, so this sits beside the registry, which both
// layers use.

type Entries = ReadonlyMap<string, readonly Command[]>

type Actions = {
  register(owner: string, commands: readonly Command[]): void
  unregister(owner: string): void
}

// Two contexts: the actions never change, so a feature that registers is not re-rendered by the
// registry it just changed, and registering does not register again.
const ActionsContext = createContext<Actions | null>(null)
const ListContext = createContext<readonly Command[]>([])

/**
 * Holds the registered commands. `base` is the app's own list: a registered command may not reuse
 * one of its ids or a global shortcut it binds, nor one another feature registered (a programmer
 * error, so it throws, as a duplicate key does).
 */
export function ContextualCommandsProvider({
  base,
  children,
}: {
  base: readonly Command[]
  children: ReactNode
}) {
  const [entries, setEntries] = useState<Entries>(new Map())
  const baseRef = useRef(base)
  baseRef.current = base

  // The registry is checked and kept in a ref, so a clash is found at once and thrown to the
  // feature that registered (from its effect), not from inside a state update of this provider,
  // which would take the whole page down with it.
  const kept = useRef<Entries>(new Map())
  const actions = useMemo<Actions>(
    () => ({
      register: (owner, commands) => {
        const others = [...kept.current]
          .filter(([key]) => key !== owner)
          .flatMap(([, listed]) => listed)
        const clash = commandClash([...baseRef.current, ...others], commands)
        if (clash !== null) throw new Error(clash)
        kept.current = new Map(kept.current).set(owner, commands)
        setEntries(kept.current)
      },
      unregister: (owner) => {
        if (!kept.current.has(owner)) return
        const next = new Map(kept.current)
        next.delete(owner)
        kept.current = next
        setEntries(next)
      },
    }),
    [],
  )
  const commands = useMemo(() => [...entries.values()].flat(), [entries])

  return (
    <ActionsContext value={actions}>
      <ListContext value={commands}>{children}</ListContext>
    </ActionsContext>
  )
}

/**
 * Registers `commands` while the caller is mounted; they are replaced whenever the array changes
 * (memoise it) and removed on unmount. Without a provider it does nothing, so a feature can be
 * rendered on its own.
 */
export function useContextualCommands(commands: readonly Command[]): void {
  const actions = useContext(ActionsContext)
  const owner = useId()
  useEffect(() => {
    actions?.register(owner, commands)
  }, [actions, owner, commands])
  useEffect(() => () => actions?.unregister(owner), [actions, owner])
}

/** The commands features have registered, for the palette and the shortcuts. */
export function useRegisteredCommands(): readonly Command[] {
  return useContext(ListContext)
}
