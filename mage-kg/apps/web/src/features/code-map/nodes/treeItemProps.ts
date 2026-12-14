import type { CodeMapNodeData } from '../codeMapFlow'
import { accessibleName } from './nodeVocabulary'

/**
 * What makes a node an item of the canvas's tree: its role, its name, its place among its
 * siblings, whether it is open or selected, and its tab index (roving: one node of the tree is on
 * the tab order, the others are reached by its keys).
 */
export function treeItemProps(data: CodeMapNodeData, selected: boolean) {
  const { node, place, tabbable, apart } = data
  return {
    role: 'treeitem',
    'aria-label': accessibleName(node, apart),
    'aria-level': place.level,
    'aria-setsize': place.setSize,
    'aria-posinset': place.position,
    'aria-selected': selected,
    // an outline of a structural model is always open, and says so
    ...(node.expandable
      ? { 'aria-expanded': node.expanded }
      : node.isGroup
        ? { 'aria-expanded': true }
        : {}),
    tabIndex: tabbable ? 0 : -1,
  } as const
}
