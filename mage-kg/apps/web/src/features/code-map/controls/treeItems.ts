/** The id of the node whose item holds `target`, when `target` is the item itself. */
export function itemIdOf(target: EventTarget | null): string | null {
  if (!(target instanceof HTMLElement)) return null
  if (target.getAttribute('role') !== 'treeitem') return null
  return target.closest('.react-flow__node')?.getAttribute('data-id') ?? null
}

/** The item of the node `id` under `root`, when it is drawn. Ids hold `:` and may hold quotes, so
 * they are compared, not put in a selector. */
export function itemOf(root: ParentNode, id: string): HTMLElement | null {
  for (const wrapper of root.querySelectorAll('.react-flow__node')) {
    if (wrapper.getAttribute('data-id') !== id) continue
    if (
      wrapper instanceof HTMLElement &&
      wrapper.getAttribute('role') === 'treeitem'
    ) {
      return wrapper
    }
    return wrapper.querySelector<HTMLElement>('[role="treeitem"]')
  }
  return null
}
