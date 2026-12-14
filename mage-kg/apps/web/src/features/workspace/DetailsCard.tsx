import { useId } from 'react'
import { itemOf } from '@/features/code-map/controls/treeItems'
import type { Level } from '@/features/code-map/projection/types'
import type { CodeMapData } from '@/features/code-map/useCodeMap'
import type { ModelOut } from '@/shared/api/generated/model/modelOut'
import {
  FloatingPanel,
  FloatingPanelBody,
  FloatingPanelClose,
  FloatingPanelHeader,
  FloatingPanelTitle,
} from '@/shared/ui/canvas/floating-panel'
import { NodeDetails } from './NodeDetails'
import { NodeHead } from './NodeHead'

/**
 * Where focus goes when the details of `selected` close: the node's item on the map, which the card
 * or the sheet had been opened from. A node that is not drawn (a filter hides it, or a package
 * around it is closed) has no item: focus then goes to the map's one tab stop, never to the page.
 */
export function focusAfterClosing(selected: string): HTMLElement | null {
  return (
    itemOf(document, selected) ??
    document.querySelector<HTMLElement>(
      '[role="tree"] [role="treeitem"][tabindex="0"]',
    )
  )
}

/**
 * Closes the details of `selected`: clears the selection (the URL's `node`) and gives focus back to
 * where `focusAfterClosing` says.
 */
export function closeDetails(
  selected: string,
  onSelect: (id: string | null) => void,
) {
  const item = focusAfterClosing(selected)
  onSelect(null)
  item?.focus({ preventScroll: true })
}

export type DetailsCardProps = {
  repositoryId: string
  /** The map the canvas draws, which the selected node is in. */
  map: CodeMapData
  /** The map is the previous version's (a new one is being made, or the index failed). */
  behind: boolean
  /** The structural model the selection may be of: none until the workspace reads one. */
  model: ModelOut | null
  /** The URL's `node`: the card is open while one is set. */
  selected: string
  level: Level
  onSelect: (id: string | null) => void
}

/**
 * The selected node, described in a card that floats over the right of the map (the canvas's
 * `details` slot): a head with the node's name, its kind and a close button, then one scroll of
 * sections. It is open while a node is selected. The ✕ and Escape close it and return focus to the
 * node; a click on the empty map clears the selection too (the canvas's).
 */
export function DetailsCard({
  repositoryId,
  map,
  behind,
  model,
  selected,
  level,
  onSelect,
}: DetailsCardProps) {
  const titleId = useId()
  return (
    <FloatingPanel
      open
      onClose={() => closeDetails(selected, onSelect)}
      aria-labelledby={titleId}
    >
      <FloatingPanelHeader>
        <NodeHead
          repositoryId={repositoryId}
          map={map}
          model={model}
          selected={selected}
          titleId={titleId}
          Title={FloatingPanelTitle}
        />
        <FloatingPanelClose />
      </FloatingPanelHeader>
      <FloatingPanelBody>
        <NodeDetails
          repositoryId={repositoryId}
          map={map}
          behind={behind}
          model={model}
          selected={selected}
          level={level}
          onSelect={onSelect}
        />
      </FloatingPanelBody>
    </FloatingPanel>
  )
}
