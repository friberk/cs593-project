import type { MapNodeKind, VisibleNode } from '../projection/types'

/** The keys that move around the tree (WAI-ARIA tree view). */
export type TreeKey =
  | 'ArrowDown'
  | 'ArrowUp'
  | 'ArrowLeft'
  | 'ArrowRight'
  | 'Home'
  | 'End'

/** What a key does: focus another node, open or close one, or nothing. */
export type Move = { focus: string } | { toggle: string } | null

type Place = Pick<
  VisibleNode<MapNodeKind>,
  'id' | 'group' | 'expandable' | 'expanded'
>

/**
 * What `key` does when the node `id` has focus. `nodes` are the visible nodes in tree order (each
 * parent before its children, siblings in order), which is the order the projection draws them in
 * and the order the keys walk. The ends do not wrap.
 */
export function moveOf(
  nodes: readonly Place[],
  id: string,
  key: TreeKey,
): Move {
  const index = nodes.findIndex((node) => node.id === id)
  const here = nodes[index]
  if (here === undefined) return null
  const focus = (node: Place | undefined): Move =>
    node === undefined ? null : { focus: node.id }
  switch (key) {
    case 'ArrowDown':
      return focus(nodes[index + 1])
    case 'ArrowUp':
      return focus(nodes[index - 1])
    case 'Home':
      return focus(nodes[0])
    case 'End':
      return focus(nodes[nodes.length - 1])
    case 'ArrowRight': {
      if (here.expandable && !here.expanded) return { toggle: id }
      // an open node is followed by its first child, when any is drawn. An outline of a structural
      // model is always open (it is not `expandable`), and a leaf has no child to be followed by.
      const next = nodes[index + 1]
      return next?.group === id ? focus(next) : null
    }
    case 'ArrowLeft': {
      if (here.expandable && here.expanded) return { toggle: id }
      return focus(nodes.find((node) => node.id === here.group))
    }
  }
}
