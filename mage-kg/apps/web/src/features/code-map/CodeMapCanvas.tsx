import {
  Background,
  BackgroundVariant,
  MiniMap,
  type NodeChange,
  Panel,
  ReactFlow,
  type ReactFlowProps,
  useReactFlow,
  useStore,
} from '@xyflow/react'
import { CircleAlertIcon } from 'lucide-react'
import {
  type FocusEvent,
  type ReactNode,
  type RefObject,
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from 'react'
import {
  Empty,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from '@/components/ui/empty'
import { cn } from '@/lib/utils'
import { useLayoutStore } from '@/shared/layout/layoutStore'
import { PANE_EMPTY_CLASS } from '@/shared/layout/paneEmpty'
import { useTheme } from '@/shared/theme/ThemeProvider'
import { CodeMapSkeleton } from './CodeMapSkeleton'
import {
  type CodeMapFlowNode,
  flowOf,
  type ImportFlowEdge,
  withDragging,
} from './codeMapFlow'
import { CanvasPill } from './controls/CanvasPill'
import {
  type Anchor,
  CARD_PAN_MS,
  type FlowApi,
  FlowBridge,
  firstViewFit,
} from './controls/FlowBridge'
import { NOTICE, TruncationNotice } from './controls/TruncationNotice'
import { itemIdOf, itemOf } from './controls/treeItems'
import { useCanvasKeyboard } from './controls/useCanvasKeyboard'
import { useCodeMapCommands } from './controls/useCodeMapCommands'
import { ImportEdge } from './edges/ImportEdge'
import { groupingDrawn, type Layers } from './layers'
import { clampToFrame } from './layout/clampToFrame'
import type { Point } from './layout/types'
import { CanvasActionsContext } from './nodes/CanvasActions'
import { ComponentNode } from './nodes/ComponentNode'
import { DirectoryNode } from './nodes/DirectoryNode'
import { ExternalNode } from './nodes/ExternalNode'
import { GroupNode } from './nodes/GroupNode'
import { ModuleNode } from './nodes/ModuleNode'
import { NodeTooltip } from './nodes/NodeTooltip'
import { PackageNode } from './nodes/PackageNode'
import { initialExpanded } from './projection/project'
import type { StructuralInput } from './projection/structuralTypes'
import type {
  CodeMapInput,
  Level,
  MapNodeKind,
  VisibleNode,
} from './projection/types'
import { type DrawnMap, useCodeMapLayout } from './useCodeMapLayout'
import {
  selectLayout,
  selectView,
  useCodeMapStore,
  useRepositoryView,
} from './useCodeMapStore'
import { useTreeSemantics } from './useTreeSemantics'

export type CodeMapCanvasProps = {
  repositoryId: string
  input: CodeMapInput
  /** The repository's structural model, drawn as component outlines while the structural layer is
   * on; `null` while it has none (the code alone is drawn). */
  structural: StructuralInput | null
  /** Which layers the map shows: the code, the structural model, and the models to come. */
  layers: Layers
  level: Level
  /** The selected node's id; the URL's `node`. */
  selected: string | null
  onSelect: (id: string | null) => void
  /** A newer map is being made while this one stays on screen. */
  updating?: boolean
  /** Asks for the other level: the header menu's `Level`, the truncation notice's `Show packages`,
   * and the palette's `Show packages only` and `Show modules`. */
  onLevelChange?: (level: Level) => void
  /** The most nodes drawn (the projection's limit when left out). */
  maxNodes?: number
  /**
   * The selected node's details, given only while they are open: a floating panel at the right of
   * the canvas (the details card). It is among the canvas's own panels, so a reveal keeps nodes
   * clear of it, the minimap makes way for it, and the view pans, just enough, to keep the
   * selected node out from under it. The canvas never imports the feature that fills it.
   */
  details?: ReactNode
}

// How the canvas behaves (the code map brief, "The canvas"). The layout places the nodes, and a node
// the user drags is pinned where it is dropped; nothing is connected or deleted. A press that moves
// less than 4px is a click (it selects), and dragging never selects: the selection is the URL's.
// Whether a node can be dragged or selected is the pointer's mode and the lock (below): `Select`
// moves a node, `Pan` pans wherever it starts and selects nothing, and the lock keeps the nodes
// where they are. Focus belongs to the tree, whose keys replace React Flow's (its arrow keys would
// move nodes, so there is no keyboard dragging: `Reset layout` is in the palette and the header's
// menu). A wheel pans, a pinch or a modifier-wheel zooms, and a double click is the node's (opening
// a package), never a zoom.
const SETTINGS: ReactFlowProps<CodeMapFlowNode, ImportFlowEdge> = {
  minZoom: 0.1,
  maxZoom: 2,
  nodeDragThreshold: 4,
  nodeClickDistance: 4,
  selectNodesOnDrag: false,
  nodesConnectable: false,
  edgesFocusable: false,
  nodesFocusable: false,
  disableKeyboardA11y: true,
  panOnScroll: true,
  zoomOnScroll: false,
  zoomOnPinch: true,
  zoomOnDoubleClick: false,
  zoomActivationKeyCode: ['Meta', 'Control'],
  selectionOnDrag: false,
  deleteKeyCode: null,
  selectionKeyCode: null,
  multiSelectionKeyCode: null,
  panActivationKeyCode: null,
  // No watermark on the canvas (the user's call, 2026-10-31). In development React Flow logs a
  // warning about hiding it, once; `quietReactFlowAttribution` drops that one line (main.tsx).
  proOptions: { hideAttribution: true },
}

// The minimap is ReUI's (a React Flow `MiniMap` the way its Flow blocks draw it): nodes the muted
// foreground at 35%, a group a lighter wash of it so what is inside stays visible, and the selected
// node in ink. The colour is a class on the node (React Flow's own stylesheet is in a lower layer,
// so a utility wins), never an inline fill.
const minimapNodeClass = (node: CodeMapFlowNode) =>
  node.type === 'container' || node.data.node.isGroup
    ? 'fill-muted-foreground/10'
    : node.selected
      ? 'fill-foreground'
      : 'fill-muted-foreground/35'

// The dot grid's step, which `Snap to grid` snaps a drag to.
const GRID = 16
const SNAP_GRID: [number, number] = [GRID, GRID]

const nodeTypes = {
  container: GroupNode,
  package: PackageNode,
  directory: DirectoryNode,
  module: ModuleNode,
  external: ExternalNode,
  // the structural model's own: a component, open or not, and the code no component holds
  component: ComponentNode,
  unmapped: ComponentNode,
}
const edgeTypes = { import: ImportEdge }

const NO_NODES: CodeMapFlowNode[] = []
const NO_EDGES: ImportFlowEdge[] = []
const NO_VISIBLE: VisibleNode<MapNodeKind>[] = []
// How many animation frames a revealed node is given to be drawn before it is no longer waited for.
const FOCUS_FRAMES = 30

// Exactly the keys the canvas answers (`useCanvasKeyboard`), in the words of the code map brief.
const KEYS_HELP =
  'Tab enters the map and Shift+Tab leaves it. Arrow keys move between nodes, Right opens a package and Left closes it. Home and End go to the first and last node. Enter inspects a node and opens a closed package. Space selects a node. V and H switch the pointer between Select and Pan. Plus and minus zoom, F or Shift 1 fits the map, and Shift 0 zooms to 100%. Escape clears the selection.'

/**
 * Makes React Flow's node layer the tree. Whether it has nodes is asked of React Flow's own store,
 * which is what draws the nodes, so the role comes in the commit that puts the nodes in the layer:
 * never a tree with nothing in it, which is not valid and which a screen reader reads as an empty
 * widget. (Our own idea of "has nodes" is a render ahead of what is drawn.)
 */
function TreeSemantics({
  frame,
  label,
  describedBy,
  busy,
}: {
  frame: RefObject<HTMLElement | null>
  label: string
  describedBy: string
  busy: boolean
}) {
  const populated = useStore((state) => state.nodeLookup.size > 0)
  useTreeSemantics(frame, { label, describedBy, busy, populated })
  return null
}

/**
 * Puts the view where it belongs when a map arrives: fitted to what the repository wrote
 * (`firstViewFit`, never below the zoom at which names are drawn) when it is the repository's first
 * (and when it comes back with no view saved), and back where the user left it when it comes back.
 * A later layout (an expand, a filter, a new map) never moves the view under the user.
 *
 * A fit settles only once React Flow has measured the nodes, a render or more after the map is
 * drawn, and it lands on the view then. `fitting` counts the fits that have not settled, and
 * `onFitted` tells the canvas each time one does: the canvas holds back a reveal (a pan) until none
 * is left, so that a fit never lands after the pan and undoes it.
 */
function ViewportOnLayout({
  drawn,
  fitting,
  onFitted,
}: {
  drawn: DrawnMap | null
  fitting: RefObject<number>
  onFitted: () => void
}) {
  const { fitView, setViewport, getViewport } = useReactFlow()
  const saveViewport = useCodeMapStore((state) => state.saveViewport)
  useEffect(() => {
    if (
      drawn === null ||
      drawn.arrival === 'update' ||
      drawn.arrival === 'reset'
    ) {
      return
    }
    const { repositoryId, grouping } = drawn
    const saved = selectLayout(
      useCodeMapStore.getState(),
      repositoryId,
      grouping,
    )?.viewport
    if (drawn.arrival === 'return' && saved) {
      void setViewport(saved, { duration: 0 })
      return
    }
    // the first view is fitted to what the repository wrote; `Zoom to fit` (the zoom menu, the palette) fits all
    fitting.current += 1
    void fitView({ ...firstViewFit(drawn.graph.nodes), duration: 0 })
      .then(() => saveViewport(repositoryId, grouping, getViewport()))
      .finally(() => {
        fitting.current -= 1
        onFitted()
      })
  }, [
    drawn,
    fitView,
    setViewport,
    getViewport,
    saveViewport,
    fitting,
    onFitted,
  ])
  return null
}

export default function CodeMapCanvas({
  repositoryId,
  input,
  structural,
  layers,
  level,
  selected,
  onSelect,
  updating = false,
  onLevelChange,
  maxNodes,
  details,
}: CodeMapCanvasProps) {
  const { resolvedTheme } = useTheme()
  // the pill's `Select` / `Pan` and lock, and the header menu's `Snap to grid`
  const pan = useLayoutStore((state) => state.canvasMode) === 'pan'
  const locked = useLayoutStore((state) => state.nodesLocked)
  const snapToGrid = useLayoutStore((state) => state.snapToGrid)
  const view = useRepositoryView(repositoryId)
  const seed = useCodeMapStore((state) => state.seed)
  useEffect(() => {
    if (!view.seeded) seed(repositoryId, initialExpanded(input))
  }, [view.seeded, seed, repositoryId, input])

  // Where the view was left in the grouping the map starts in, for a canvas that is mounted again:
  // React Flow takes it at mount.
  const grouping = groupingDrawn(layers, structural !== null)
  const [savedViewport] = useState(
    () =>
      selectLayout(useCodeMapStore.getState(), repositoryId, grouping)
        ?.viewport ?? undefined,
  )
  const saveViewport = useCodeMapStore((state) => state.saveViewport)
  // The fits that have not settled (`ViewportOnLayout`), and a count of those that have, which
  // wakes the reveal below when the last of them does.
  const fitting = useRef(0)
  const [fitted, setFitted] = useState(0)
  const onFitted = useCallback(() => setFitted((count) => count + 1), [])

  // Where a move began, which it belongs to. React Flow reports a move's end from a timer of its
  // own (150 ms with `panOnScroll`), so on a busy machine the report can come after the map has
  // switched to another grouping: it would then save one grouping's view as the other's.
  const movingIn = useRef({ repositoryId, grouping })

  const { drawn, failure, reset, resetting, pending } = useCodeMapLayout({
    repositoryId,
    input,
    level,
    // nothing is laid out until the first view is known, so it is not drawn and then redrawn
    expanded: view.seeded ? view.expanded : null,
    showTests: view.showTests,
    hiddenKinds: view.hiddenKinds,
    structural,
    layers,
    maxNodes,
  })
  const toggle = useCodeMapStore((state) => state.toggle)

  const nodesById = useMemo(
    () => new Map(drawn?.graph.nodes.map((node) => [node.id, node])),
    [drawn],
  )

  // Opening or closing a package draws it as another element, which drops the focus it had. The node
  // that was toggled is offered focus again once it is drawn in its new state, and takes it only if
  // the focus is still where the old element left it (`takeFocusIfLost`). What the toggle asks for is
  // read from the store, which says what it does whatever the drawn map still shows (a map that
  // failed to draw an open still shows the package closed).
  const root = useRef<HTMLDivElement>(null)
  const [toggled, setToggled] = useState<{
    id: string
    expanded: boolean
  } | null>(null)
  const takeFocus =
    toggled !== null && nodesById.get(toggled.id)?.expanded === toggled.expanded
      ? toggled.id
      : null
  const toggleNode = useCallback(
    (id: string) => {
      const open = selectView(
        useCodeMapStore.getState(),
        repositoryId,
      ).expanded.has(id)
      setToggled({ id, expanded: !open })
      toggle(repositoryId, id)
    },
    [toggle, repositoryId],
  )
  // The focus is the old element's to lose: if it is on the page itself (the element went, and took
  // it) or still in the canvas, the new element has it. If the user has moved it to the details card or
  // anything else, it stays there. Either way the node has had its turn.
  // "In the canvas" means in the node layer, the tree: the zoom panel, the minimap and the rest of
  // what sits in React Flow's root are controls a user can have moved to, and keep their focus.
  const inTheTree = useCallback(
    (target: EventTarget | null) =>
      target instanceof Node &&
      root.current?.querySelector('.react-flow__nodes')?.contains(target) ===
        true,
    [],
  )
  const takeFocusIfLost = useCallback(
    (element: HTMLElement) => {
      const active = document.activeElement
      const lostWithTheOldElement = active === null || active === document.body
      if (lostWithTheOldElement || inTheTree(active)) {
        element.focus()
      }
      setToggled(null)
    },
    [inTheTree],
  )
  const actions = useMemo(
    () => ({ toggle: toggleNode, takeFocus: takeFocusIfLost }),
    [toggleNode, takeFocusIfLost],
  )
  // Nothing is waiting for focus once the layout has failed, or once a map is drawn that does not
  // show what the toggle asked for (it was undone, or never drawn). That is settled in the render
  // that brings the failure or the map, not in an effect: an effect runs later, and under load it
  // runs after the user's next toggle, which it would then undo.
  const [seen, setSeen] = useState({ drawn, failure })
  if (seen.drawn !== drawn || seen.failure !== failure) {
    setSeen({ drawn, failure })
    if (failure !== null && failure !== seen.failure) {
      setToggled(null)
    } else if (drawn !== seen.drawn) {
      setToggled((current) =>
        current !== null &&
        nodesById.get(current.id)?.expanded === current.expanded
          ? current
          : null,
      )
    }
  }
  // Nor once the focus has gone to something outside the tree.
  const onBlur = useCallback(
    (event: FocusEvent<HTMLDivElement>) => {
      const next = event.relatedTarget
      if (next instanceof Node && !inTheTree(next)) setToggled(null)
    },
    [inTheTree],
  )
  // The keys of the tree are heard where focus is: on the item. One handler for all of them.
  const flowApi = useRef<FlowApi | null>(null)

  // `Reset layout`: a fresh layout, after which the node the user is working with is where it was on
  // screen. That is the selected node, else the one that last had focus, else the one nearest the
  // centre of the pane. The view pans by its displacement; it never fits or zooms.
  const [focused, setFocused] = useState<string | null>(null)
  const anchor = useRef<Anchor | null>(null)
  const onReset = useCallback(() => {
    if (resetting || drawn === null) return
    anchor.current = flowApi.current?.anchorOf([selected, focused]) ?? null
    reset()
  }, [resetting, drawn, selected, focused, reset])
  useCodeMapCommands({
    enabled: drawn !== null,
    repositoryId,
    level,
    showTests: view.showTests,
    onLevelChange,
    flow: flowApi,
    reset: onReset,
    resetting,
  })
  useEffect(() => {
    if (drawn?.arrival !== 'reset') return
    const kept = anchor.current
    anchor.current = null
    if (kept !== null) flowApi.current?.keepInPlace(kept)
  }, [drawn])

  // `Reset layout` asked for from outside (the header's menu) is answered as a reveal is: by the
  // first map that is on screen. An ask that is already there when the canvas mounts was made while
  // no map was drawn, and is not for the map this canvas is about to draw: it is dropped first.
  const resetRequest = useCodeMapStore((state) => state.resetRequest)
  const clearReset = useCodeMapStore((state) => state.clearReset)
  useEffect(() => {
    clearReset(useCodeMapStore.getState().resetRequest)
  }, [clearReset])
  useEffect(() => {
    if (resetRequest === null || resetRequest.repositoryId !== repositoryId) {
      return
    }
    if (drawn === null) {
      // a layout that failed leaves no map to reset: the ask goes, instead of waiting for a map that
      // may come later and resetting it by surprise
      if (failure !== null) clearReset(resetRequest)
      return
    }
    clearReset(resetRequest)
    onReset()
  }, [resetRequest, repositoryId, drawn, failure, clearReset, onReset])
  const onKeyDown = useCanvasKeyboard({
    nodes: drawn?.graph.nodes ?? NO_VISIBLE,
    root,
    flow: flowApi,
    onSelect,
    toggle: toggleNode,
  })

  // Something outside the canvas (the details card's links, a deep link) asks for a node to be
  // brought into view. The ask waits until the layout has drawn the node, then the view pans to
  // centre it, never zooming, and the node takes focus. A node's element is drawn a render after
  // the map is, so focus is offered over the next few frames.
  const reveal = useCodeMapStore((state) => state.reveal)
  const clearReveal = useCodeMapStore((state) => state.clearReveal)
  const focusFrame = useRef(0)
  useEffect(() => () => cancelAnimationFrame(focusFrame.current), [])
  // One rule: an ask is answered by the first map that is current, drawn from the projection of the
  // inputs as they are now (the view, the filters, the level) with no layout pending. If that map
  // draws the node, the view pans to it and it takes focus; if it does not (a limit cut it, a filter
  // hides it), the ask is dropped, so that a later change which draws it never pans to it or takes
  // focus from where the user has gone. An ask that names a level waits for the page to arrive at it,
  // and is dropped if the page leaves it again before the map lands. A newer ask replaces it, and the
  // user's own opening, closing or filtering drops it (the store).
  // Leaving a repository drops a request for it, so that coming back to it later never pans or takes
  // focus. A canvas that is mounted for a repository (a new instance, keyed by repository, or one
  // the user comes back to) has left whatever else a request is for. One for the repository being
  // gone to is kept: a link makes it just before the canvas shows that repository.
  const shown = useRef<string | null>(null)
  useEffect(() => {
    const left = shown.current
    shown.current = repositoryId
    if (left === repositoryId) return
    const pending = useCodeMapStore.getState().reveal
    if (pending === null) return
    const gone =
      left === null
        ? pending.repositoryId !== repositoryId
        : pending.repositoryId === left
    if (gone) clearReveal(pending)
  }, [repositoryId, clearReveal])
  const arrived = useRef<object | null>(null)
  const arrival = drawn?.arrival
  useEffect(() => {
    if (reveal === null) return
    // a request for another repository waits until that repository's map is on screen and current
    if (reveal.repositoryId !== repositoryId) return
    if (reveal.level !== undefined) {
      if (level === reveal.level) arrived.current = reveal
      else if (arrived.current === reveal) {
        clearReveal(reveal)
        return
      } else return
    }
    if (pending) return
    // the first fit lands on the view when it settles, and would undo a pan made before: the ask
    // waits for it (it is asked again when `fitted` counts the fit that settled)
    if (fitting.current > 0) return
    if (nodesById.has(reveal.id)) {
      // a deep link on load, for a map that came back as the user left it: the view stays, and
      // pans only as far as the node needs; everything else centres the node
      if (reveal.restoring === true && arrival === 'return')
        flowApi.current?.reveal(reveal.id)
      else flowApi.current?.centre(reveal.id)
      let frames = 0
      const offerFocus = () => {
        const element =
          root.current === null ? null : itemOf(root.current, reveal.id)
        if (element !== null) {
          // The view has panned; focus moves only if it is the page's own or already in the node
          // layer (the guard of the toggle's focus restore), so an ask that lands later, after an
          // index, never pulls focus from the details card, a field or a button the user is on.
          const active = document.activeElement
          if (
            active === null ||
            active === document.body ||
            inTheTree(active)
          ) {
            element.focus({ preventScroll: true })
          }
          return
        }
        frames += 1
        if (frames < FOCUS_FRAMES) {
          focusFrame.current = requestAnimationFrame(offerFocus)
        }
      }
      offerFocus()
    }
    clearReveal(reveal)
  }, [
    reveal,
    repositoryId,
    level,
    pending,
    nodesById,
    arrival,
    fitted,
    clearReveal,
    inTheTree,
  ])

  // The tab stop stays on the item that last had focus, so Tab returns to where the user was.
  const onFocus = useCallback((event: FocusEvent<HTMLDivElement>) => {
    const id = itemIdOf(event.target)
    if (id !== null) setFocused(id)
  }, [])

  // A drag moves a node where the pointer has it, in a position of its own until the drop. The drop
  // pins it (clamped into its group), and it stays drawn there until the layout the pin asks for has
  // arrived, so it never springs back in between, even while another node is dragged meanwhile. Only
  // the dragged node's moves are taken: React Flow would also drag the selected node, which is the
  // URL's, not a drag's.
  const [dragging, setDragging] = useState<
    ReadonlyMap<
      string,
      {
        position: Point
        /** The map it was dropped on: it holds until another arrives. */
        dropped?: DrawnMap | null
      }
    >
  >(new Map())
  const moveNode = useCodeMapStore((state) => state.moveNode)
  const held = useMemo(() => {
    const positions = new Map<string, Point>()
    for (const [id, { position, dropped }] of dragging)
      if (dropped === undefined || dropped === drawn)
        positions.set(id, position)
    return positions
  }, [dragging, drawn])
  // a new map has the dropped nodes where their pins are: what was held for an older one goes
  useEffect(() => {
    setDragging((current) => {
      const kept = [...current].filter(
        ([, { dropped }]) => dropped === undefined || dropped === drawn,
      )
      return kept.length === current.size ? current : new Map(kept)
    })
  }, [drawn])
  const hold = useCallback(
    (id: string, entry: { position: Point; dropped?: DrawnMap | null }) =>
      setDragging((current) => new Map(current).set(id, entry)),
    [],
  )
  const onNodeDragStart = useCallback(
    (_: unknown, node: CodeMapFlowNode) =>
      hold(node.id, { position: node.position }),
    [hold],
  )
  const onNodesChange = useCallback(
    (changes: NodeChange<CodeMapFlowNode>[]) => {
      for (const change of changes) {
        if (change.type !== 'position' || change.position === undefined)
          continue
        const { id, position } = change
        setDragging((current) => {
          const entry = current.get(id)
          if (entry === undefined || entry.dropped !== undefined) return current
          return new Map(current).set(id, { position })
        })
      }
    },
    [],
  )
  const onNodeDragStop = useCallback(
    (_: unknown, node: CodeMapFlowNode) => {
      const parent = node.parentId ?? null
      const at = clampToFrame(parent, node.position)
      if (at === null) {
        setDragging((current) => {
          const next = new Map(current)
          next.delete(node.id)
          return next
        })
        return
      }
      hold(node.id, { position: at, dropped: drawn })
      moveNode(repositoryId, drawn?.grouping ?? grouping, node.id, parent, at)
    },
    [drawn, grouping, hold, moveNode, repositoryId],
  )

  const flow = useMemo(
    () =>
      drawn === null
        ? { nodes: NO_NODES, edges: NO_EDGES }
        : flowOf(drawn, {
            selected,
            focused,
            takeFocus,
            animate: drawn.arrival === 'update' || drawn.arrival === 'reset',
            pan,
          }),
    [drawn, selected, focused, takeFocus, pan],
  )
  const flowNodes = useMemo(
    () => withDragging(flow.nodes, held),
    [flow.nodes, held],
  )

  // The card is open while the details are given. When it opens, or the selection moves while it is
  // open, the selected node is brought out from under it: the view pans the least that clears it.
  // This runs on the selection and on the card, never on the map, so a later layout moves nothing.
  const detailsOpen = details !== undefined && details !== null
  useEffect(() => {
    if (detailsOpen && selected !== null)
      flowApi.current?.reveal(selected, CARD_PAN_MS)
  }, [detailsOpen, selected])

  const frame = useRef<HTMLDivElement>(null)
  const helpId = useId()
  // the minimap makes way for the details card, which floats over the same corner
  const minimapOpen =
    useLayoutStore((state) => state.minimapOpen) && !detailsOpen
  // What floats over the top of the map: a layout that failed after the map was on screen (the last
  // map stays whole and usable, so the user can close what caused it; what the worker said is for
  // the logs, not for this line), and the node limit's cut. Both are panels, so a reveal keeps
  // nodes clear of them.
  const layoutFailed = failure !== null && drawn !== null
  const truncated = drawn?.graph.hidden.truncated ?? 0

  return (
    <CanvasActionsContext value={actions}>
      <div ref={root} className="@container relative size-full">
        <ReactFlow
          ref={frame}
          nodes={flowNodes}
          edges={flow.edges}
          nodeTypes={nodeTypes}
          edgeTypes={edgeTypes}
          colorMode={resolvedTheme}
          {...SETTINGS}
          // Pan drags nothing and selects nothing, so a drag that starts on a node pans (a node
          // that cannot be dragged does not stop the pan); the lock keeps Select's nodes in place
          nodesDraggable={!pan && !locked}
          elementsSelectable={!pan}
          snapToGrid={snapToGrid}
          snapGrid={SNAP_GRID}
          // in the capture phase, so that a node's tooltip, which stops Escape for itself, does not
          // keep the key from the tree
          onKeyDownCapture={onKeyDown}
          onFocus={onFocus}
          onBlur={onBlur}
          defaultViewport={savedViewport}
          // where the view is left belongs to the grouping it was moved in
          onMoveStart={() => {
            movingIn.current = {
              repositoryId,
              grouping: drawn?.grouping ?? grouping,
            }
          }}
          onMoveEnd={(_, viewport) =>
            saveViewport(
              movingIn.current.repositoryId,
              movingIn.current.grouping,
              viewport,
            )
          }
          onNodeClick={(_, node) => {
            if (!pan) onSelect(node.id)
          }}
          onNodeDragStart={onNodeDragStart}
          onNodesChange={onNodesChange}
          onNodeDragStop={onNodeDragStop}
          onPaneClick={() => {
            if (!pan) onSelect(null)
          }}
          onNodeDoubleClick={(_, node) => {
            if (node.data.node.expandable) toggleNode(node.id)
          }}
        >
          <Background variant={BackgroundVariant.Dots} gap={GRID} size={1} />
          <TreeSemantics
            frame={frame}
            label="Code map"
            describedBy={helpId}
            busy={updating}
          />
          <ViewportOnLayout
            drawn={drawn}
            fitting={fitting}
            onFitted={onFitted}
          />
          <FlowBridge api={flowApi} />
          {details}
          {layoutFailed || truncated > 0 ? (
            <Panel
              position="top-center"
              className="mt-4 flex flex-col items-center gap-2"
            >
              {layoutFailed ? (
                <div role="alert" className={NOTICE}>
                  <CircleAlertIcon className="size-3.5 shrink-0 text-destructive" />
                  <p className="pr-1">
                    The code map could not be redrawn. The last map is still
                    shown.
                  </p>
                </div>
              ) : null}
              <TruncationNotice
                shown={drawn?.graph.nodes.length ?? 0}
                truncated={truncated}
                level={level}
                onShowPackages={() => onLevelChange?.('package')}
              />
            </Panel>
          ) : null}
          {drawn === null ? null : (
            <CanvasPill onFit={() => flowApi.current?.fit()} />
          )}
          {minimapOpen ? (
            <MiniMap
              position="bottom-right"
              ariaLabel="Code map overview"
              pannable
              zoomable
              // ReUI's box: 200 x 150 (React Flow draws its overview in a 4:3 box, so any other is
              // letterboxed), flat on the card (no ring, radius or shadow) and in React Flow's own 15px
              // corner margin; the mask is the muted token at 70%. A size is a class. Under 48rem
              // of canvas it is hidden: the pill takes the corner's width.
              className="h-37.5 w-50 bg-card @max-[48rem]:hidden [&_.react-flow__minimap-mask]:fill-muted/70 [&>svg]:size-full"
              nodeClassName={minimapNodeClass}
              nodeBorderRadius={5}
            />
          ) : null}
        </ReactFlow>
        <NodeTooltip />
        <p id={helpId} className="sr-only">
          {KEYS_HELP}
        </p>
        {failure !== null && drawn === null ? (
          <Empty
            className={cn('absolute inset-0 bg-graph-canvas', PANE_EMPTY_CLASS)}
          >
            <EmptyHeader>
              <EmptyMedia variant="icon">
                <CircleAlertIcon className="text-destructive" />
              </EmptyMedia>
              <EmptyTitle>The code map could not be drawn</EmptyTitle>
              <EmptyDescription>{failure.message}</EmptyDescription>
            </EmptyHeader>
          </Empty>
        ) : null}
        {drawn === null && failure === null ? (
          <div className="absolute top-0 left-0">
            <CodeMapSkeleton />
          </div>
        ) : null}
      </div>
    </CanvasActionsContext>
  )
}
