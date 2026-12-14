import { useCallback } from 'react'
import { useCanvasActions } from './CanvasActions'

/**
 * A ref for a node's element that offers the element focus when it is the node that was just
 * opened or closed. That draws it as another element (a package becomes a group, and back), which
 * would drop the focus it had; the canvas flags the node, and whether the new element may take
 * focus is the canvas's to say (see `CanvasActions.takeFocus`).
 */
export function useTakeFocus(takeFocus: boolean) {
  const actions = useCanvasActions()
  return useCallback(
    (element: HTMLElement | null) => {
      if (element !== null && takeFocus) actions.takeFocus(element)
    },
    [takeFocus, actions],
  )
}
