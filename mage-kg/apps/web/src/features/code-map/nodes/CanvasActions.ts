import { createContext, useContext } from 'react'

/** What a node can ask of the canvas that draws it. */
export type CanvasActions = {
  /** Opens a closed package or folder, or closes an open one. */
  toggle(id: string): void
  /**
   * The element of a node that was just opened or closed is on screen, and the node was waiting for
   * focus. The canvas gives it focus only if the focus was lost with the node's old element, or is
   * still in the canvas: not if the user has moved it elsewhere since.
   */
  takeFocus(element: HTMLElement): void
}

export const CanvasActionsContext = createContext<CanvasActions | null>(null)

export function useCanvasActions(): CanvasActions {
  const actions = useContext(CanvasActionsContext)
  if (actions === null) {
    throw new Error('A code map node must be drawn by the code map canvas')
  }
  return actions
}
