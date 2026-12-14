import { type RefObject, useLayoutEffect } from 'react'

const TREE_ATTRIBUTES = ['role', 'aria-label', 'aria-describedby', 'aria-busy']

/**
 * Makes React Flow's node layer the tree of the canvas. React Flow draws its nodes as siblings in
 * one layer (`.react-flow__nodes`), which has no role and takes no props, so the role goes on the
 * element itself: that layer is then the one thing between the tree's items and the rest of the
 * page, and nothing sits between the layer and its items. It is a tree only while it has items (a
 * tree without any is not valid). The layer that holds the edges' count labels is decoration, like
 * the edges, and is hidden.
 */
export function useTreeSemantics(
  frame: RefObject<HTMLElement | null>,
  {
    label,
    describedBy,
    busy,
    populated,
  }: { label: string; describedBy: string; busy: boolean; populated: boolean },
) {
  useLayoutEffect(() => {
    const tree = frame.current?.querySelector('.react-flow__nodes')
    if (!tree) return
    if (!populated) {
      for (const name of TREE_ATTRIBUTES) tree.removeAttribute(name)
      return
    }
    tree.setAttribute('role', 'tree')
    tree.setAttribute('aria-label', label)
    tree.setAttribute('aria-describedby', describedBy)
    tree.setAttribute('aria-busy', String(busy))
    frame.current
      ?.querySelector('.react-flow__edgelabel-renderer')
      ?.setAttribute('aria-hidden', 'true')
  }, [frame, label, describedBy, busy, populated])
}
