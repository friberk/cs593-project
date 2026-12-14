import { drawsModel, type Layers } from '@/features/code-map/layers'
import {
  componentNodeId,
  UNMAPPED_NODE_ID,
} from '@/features/code-map/projection/structural'

/**
 * What the details card describes, read from the URL's `node`: a code node, a component of the
 * structural model, or the code no component holds (`Not in the model`). One place reads the id, so
 * the head, the body and the gate on the card all agree on it.
 */
export type CardSelection =
  | { kind: 'code'; id: string }
  | { kind: 'component'; id: string }
  | { kind: 'unmapped' }
  /** The record of a derive run (`RunDetails`): its steps and, once it published, what it did. */
  | { kind: 'run'; runId: string }

const COMPONENT_PREFIX = componentNodeId('')
const RUN_PREFIX = 'model:run:'

/** The `node` that selects a run's record. Like a component's, it starts with `model:`, which no
 * code id does, so it can never be taken for a node of the map. */
export function runNodeId(runId: string): string {
  return `${RUN_PREFIX}${runId}`
}

export function cardSelectionOf(node: string): CardSelection {
  if (node === UNMAPPED_NODE_ID) return { kind: 'unmapped' }
  if (node.startsWith(RUN_PREFIX)) {
    return { kind: 'run', runId: node.slice(RUN_PREFIX.length) }
  }
  if (node.startsWith(COMPONENT_PREFIX)) {
    return { kind: 'component', id: node.slice(COMPONENT_PREFIX.length) }
  }
  return { kind: 'code', id: node }
}

/**
 * Whether the selected node is one the map draws (or a run's record, which the map does not), so
 * that there is something for the card to describe: a code node while Code is on, and a component or `Not in the model` while the model is
 * drawn (its layer on and a model to draw), with Code on or off. A selection the map does not draw
 * opens nothing and clears nothing, so the link keeps its meaning for when it is drawn again.
 */
export function selectionDrawn(
  selection: CardSelection,
  layers: Layers,
  hasModel: boolean,
): boolean {
  // a run's record is no node of the map: it is shown whatever the map shows
  if (selection.kind === 'run') return true
  return selection.kind === 'code' ? layers.code : drawsModel(layers, hasModel)
}
