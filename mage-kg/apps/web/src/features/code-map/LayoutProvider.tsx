import {
  createContext,
  type ReactNode,
  useContext,
  useEffect,
  useMemo,
  useRef,
} from 'react'
import type { LayoutEngine } from './layout/types'
import { createWorkerLayout } from './layout/workerLayout'

const LayoutContext = createContext<LayoutEngine | null>(null)

/**
 * Gives the code map its layout engine. In the app that is ELK in a module worker, which starts
 * with the first layout and stops with the provider. A test hands it `createSyncLayout()` instead,
 * because jsdom has no workers; an engine given this way is the caller's to dispose. A provider with
 * no engine of its own defers to one above it, so a test can wrap the pane that mounts this.
 */
export function LayoutProvider({
  engine,
  children,
}: {
  engine?: LayoutEngine
  children: ReactNode
}) {
  const inherited = useContext(LayoutContext)
  const owned = useRef<LayoutEngine | null>(null)
  // A disposed worker engine cannot be reused, and React strict mode unmounts and remounts a
  // provider once: so the engine this component owns is made when a layout is asked for, and made
  // again after a dispose.
  const proxy = useMemo<LayoutEngine>(
    () => ({
      layout: (input) => {
        owned.current ??= createWorkerLayout()
        return owned.current.layout(input)
      },
      dispose: () => {
        owned.current?.dispose()
        owned.current = null
      },
    }),
    [],
  )
  useEffect(() => () => proxy.dispose(), [proxy])

  return (
    <LayoutContext value={engine ?? inherited ?? proxy}>
      {children}
    </LayoutContext>
  )
}

export function useLayoutEngine(): LayoutEngine {
  const engine = useContext(LayoutContext)
  if (engine === null) {
    throw new Error('useLayoutEngine must be used inside a LayoutProvider')
  }
  return engine
}
