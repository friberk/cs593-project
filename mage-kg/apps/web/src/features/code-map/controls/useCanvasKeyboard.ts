import { type KeyboardEvent, type RefObject, useCallback, useMemo } from 'react'
import { useLayoutStore } from '@/shared/layout/layoutStore'
import { modeOfKey, zoomActionOf } from '@/shared/ui/canvas/canvasModes'
import type { MapNodeKind, VisibleNode } from '../projection/types'
import type { FlowApi } from './FlowBridge'
import { itemIdOf, itemOf } from './treeItems'
import { moveOf, type TreeKey } from './treeNavigation'

const TREE_KEYS: ReadonlySet<string> = new Set<TreeKey>([
  'ArrowDown',
  'ArrowUp',
  'ArrowLeft',
  'ArrowRight',
  'Home',
  'End',
])

/**
 * The keys of the code map's tree (the code map brief, "Keyboard model and roles"), as one handler
 * for the canvas's root. Every key, the character keys included, is heard only while focus is on a
 * node of the tree: in a field, a menu, the details card or on a control, none is a shortcut (WCAG
 * 2.1.4). A key with Ctrl, Meta or Alt is the browser's.
 *
 * - arrows, Home, End: move between the visible nodes, and open or close (`treeNavigation`);
 * - Enter: select and inspect, and open what is closed (never close what is open);
 * - Space: select, and nothing else;
 * - `V`: the Select pointer, `H`: the Pan pointer (the pill's modes);
 * - `+` or `=`, `-`: zoom, whichever key types them; `F` or Shift 1: fit the map (the menu's
 *   `Zoom to fit`); Shift 0: zoom to 100%. Where Shift 1 or Shift 0 types `+` or `=` (Swiss, German,
 *   Nordic and Turkish Q layouts), it zooms in, and the zoom menu and the palette fit and zoom to 100%;
 * - Escape: clear the selection.
 */
export function useCanvasKeyboard({
  nodes,
  root,
  flow,
  onSelect,
  toggle,
}: {
  /** The visible nodes in tree order. */
  nodes: readonly VisibleNode<MapNodeKind>[]
  root: RefObject<HTMLElement | null>
  flow: RefObject<FlowApi | null>
  onSelect: (id: string | null) => void
  toggle: (id: string) => void
}) {
  const nodesById = useMemo(
    () => new Map(nodes.map((node) => [node.id, node])),
    [nodes],
  )

  const focusNode = useCallback(
    (id: string) => {
      if (root.current === null) return
      const element = itemOf(root.current, id)
      if (element === null) return
      // the view follows the focus by the panel-aware pan, not by the browser's scroll
      element.focus({ preventScroll: true })
      flow.current?.reveal(id)
    },
    [root, flow],
  )

  return useCallback(
    (event: KeyboardEvent<HTMLElement>) => {
      const id = itemIdOf(event.target)
      const node = id === null ? undefined : nodesById.get(id)
      if (node === undefined) return
      if (event.ctrlKey || event.metaKey || event.altKey) return
      const { key } = event
      const mode = modeOfKey(key)
      const zoom = zoomActionOf(event)

      if (TREE_KEYS.has(key)) {
        event.preventDefault()
        const move = moveOf(nodes, node.id, key as TreeKey)
        if (move === null) return
        if ('focus' in move) focusNode(move.focus)
        else toggle(move.toggle)
      } else if (key === 'Enter') {
        event.preventDefault()
        onSelect(node.id)
        // Enter opens what is closed and never closes what is open: only Left does
        if (node.expandable && !node.expanded) toggle(node.id)
      } else if (key === ' ') {
        event.preventDefault()
        onSelect(node.id)
      } else if (zoom !== undefined) {
        // found by `code` (Shift 1 types `!` on a US layout), unless the key types `+`, `=` or `-`
        // (Shift 1 and Shift 0 do on Swiss, German and Nordic layouts): that is a step zoom, below
        event.preventDefault()
        if (zoom === 'fit') flow.current?.fit()
        else flow.current?.zoomTo(1)
      } else if (mode !== undefined) {
        event.preventDefault()
        useLayoutStore.getState().setCanvasMode(mode)
      } else if (key === '+' || key === '=') {
        event.preventDefault()
        flow.current?.zoomIn()
      } else if (key === '-') {
        event.preventDefault()
        flow.current?.zoomOut()
      } else if (key === 'f' || key === 'F') {
        event.preventDefault()
        flow.current?.fit()
      } else if (key === 'Escape') {
        onSelect(null)
      }
    },
    [nodes, nodesById, focusNode, toggle, onSelect, flow],
  )
}
