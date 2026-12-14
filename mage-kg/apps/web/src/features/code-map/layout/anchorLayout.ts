import {
  type DragContext,
  type DragLevel,
  type DragRecord,
  type DragUndo,
  dragGrowthsToKeep,
  dragLevelsAt,
  openDragRecords,
  recordDragLevel,
  shrinkDragLevel,
  startDragGrowth,
  takeDragBack,
} from './dragGrowth'
import {
  AXES,
  type Axes,
  crowds,
  GAP,
  GROUP_PADDING,
  required,
  tooClose,
} from './geometry'
import { compareIds, indexNodes } from './nodeTree'
import type {
  AncestorGrowth,
  Box,
  Expansion,
  FreshLayout,
  LayoutInput,
  LayoutNode,
  LayoutResult,
  Point,
  Shift,
  Size,
} from './types'

export { GAP, GROUP_PADDING } from './geometry'

/**
 * Moves a box down until it is at least `GAP` from every other. Each step lifts its top strictly,
 * to the foot of a box (plus `GAP`) it was too close to, and there are finitely many boxes, so this
 * ends without an iteration cap.
 */
function slideDown(box: Box, others: readonly Box[]): number {
  let y = box.y
  for (;;) {
    let next = y
    for (const other of others) {
      if (tooClose({ ...box, y }, other))
        next = Math.max(next, other.y + other.height + GAP)
    }
    if (next === y) return y
    y = next
  }
}

function distanceSquared(a: Point, b: Point): number {
  return (a.x - b.x) ** 2 + (a.y - b.y) ** 2
}

/** What one anchoring works on: the inputs, and the layout as it fills in, frame by frame. Its drag
 * growths' part is a `DragContext`. */
type Pass = DragContext & {
  readonly fresh: FreshLayout
  /** The expansions this layout made, whose records can still grow as the groups around them do. */
  readonly opened: Map<string, OpenedExpansion>
  /** The groups a collapse has put back (or, for a folder, shrunk back) in this layout. */
  readonly restored: Set<string>
  /** For a group that may shrink back: the growths to undo, the latest first. */
  readonly shrinking: Map<string, readonly ShrinkStep[]>
  /** For a group that may shrink back: what its steps were worked out from, to work them out again
   * when one of them cannot be taken. */
  readonly walks: Map<string, Walk>
  /** The growths around a collapse that could not be taken back in this layout: they stay. */
  readonly standing: Set<AncestorGrowth>
}

type OpenedExpansion = Omit<Expansion, 'ancestors'> & {
  ancestors: AncestorGrowth[]
}

/** Where a walk over a group's growths stands (`walkShrinking`): the next growth, the size the
 * group has then, and what is still open to taking back. */
type WalkState = {
  index: number
  size: Size
  collapsing: boolean
  open: Axes
}

/**
 * One growth of a group that the level above may take back: a collapse's, whose shifts go back
 * whole, or a drag's, which goes back as far as the content allows. `walk` is where the walk stood
 * before it.
 */
type ShrinkStep = { order: number; to: Size; walk: WalkState } & (
  | { growth: AncestorGrowth }
  | { dragUndo: DragUndo }
)

const boxOf = (pass: Pass, id: string): Box => ({
  ...required(pass.positions, id, 'layout'),
  ...required(pass.sizes, id, 'layout'),
})

const freshAt = (pass: Pass, id: string): Point =>
  required(pass.fresh.positions, id, 'fresh layout')

/** Whether a node is laid out at the size the fresh layout gave it. A group a pin has grown is not,
 * and the fresh places beside it no longer fit it. A leaf the fresh layout gives no size is drawn at
 * its own; a group must have one. */
function asFresh(pass: Pass, id: string): boolean {
  const fresh = pass.tree.isContainer(id)
    ? required(pass.fresh.sizes, id, 'fresh layout')
    : pass.fresh.sizes.get(id)
  const now = required(pass.sizes, id, 'layout')
  return (
    fresh === undefined ||
    (fresh.width === now.width && fresh.height === now.height)
  )
}

/**
 * One thing taken back at this level: the shifts an expansion gave the siblings (and, for a folder
 * that grew around it, its size), or one level of a drag growth.
 */
type Undo = { node: LayoutNode; order: number } & (
  | {
      /** Each node it moves: from where it should be now (`after`) to where it goes (`before`). */
      shifts: ReadonlyMap<string, Shift>
      /** For a folder that grew around the expansion: the size it goes back to. */
      shrinkTo?: Size
      /** For a folder: the step of its walk this is (`walkShrinking`). */
      step?: ShrinkStep
    }
  | {
      dragUndo: DragUndo
      /** The size the level goes back to: the group's new size, or its natural size when the group
       * closes (and is drawn as a leaf). */
      to: Size
      /** The group shrinks to `to` (it is still open). */
      resize: boolean
      step?: ShrinkStep
    }
)

/** What taking back one step of a group's walk does at the level above. */
function undoOf(node: LayoutNode, step: ShrinkStep): Undo {
  const common = { node, order: step.order, step }
  return 'growth' in step
    ? { ...common, shifts: step.growth.shifts, shrinkTo: step.to }
    : { ...common, dragUndo: step.dragUndo, to: step.to, resize: true }
}

/**
 * Collapse: a group that closes takes back the shift its expansion gave its siblings, if
 * (a) every node it shifted is still where the expansion left it, and none of them is pinned, and
 * (b) the siblings are then at least `GAP` apart. Otherwise the closed node keeps its place (the
 * room it leaves stays empty) and nothing else moves. The expansion that came last is undone first.
 *
 * A drag growth's level goes back whatever the siblings did (R1): a group still open takes the size
 * its content needs (`armShrinking`), and one that closes is drawn as the leaf it now is. Only the
 * siblings its growth pushed come back on a condition (`takeDragBack`). Returns the groups undone.
 */
function undoExpansions(
  pass: Pass,
  kept: readonly LayoutNode[],
): ReadonlySet<string> {
  const { tree, memory, openBefore, positions, sizes } = pass
  const undos: Undo[] = []
  for (const node of kept) {
    const closes = openBefore.has(node.id) && !tree.isContainer(node.id)
    const expansion = memory?.expansions.get(node.id)
    if (expansion && closes)
      undos.push({ node, order: expansion.order, shifts: expansion.shifts })
    // what a drag inside a group that closes did to its siblings goes back with it, whole
    for (const { drag, level } of closes ? dragLevelsAt(pass, node.id) : [])
      undos.push({
        node,
        order: drag.order,
        dragUndo: { drag, level, axes: { width: true, height: true } },
        to: level.before,
        resize: false,
      })
    for (const step of pass.shrinking.get(node.id) ?? [])
      undos.push(undoOf(node, step))
  }
  const latestFirst = (a: Undo, b: Undo) => b.order - a.order
  undos.sort(latestFirst)

  const keptIds = new Set(kept.map((node) => node.id))
  const closingIds = new Set(
    kept
      .filter((node) => openBefore.has(node.id) && !tree.isContainer(node.id))
      .map((node) => node.id),
  )
  const sizeOnceClosed = (id: string): Size =>
    closingIds.has(id) || pass.shrinking.has(id)
      ? required(sizes, id, 'layout')
      : (memory?.sizes.get(id) ?? required(sizes, id, 'layout'))
  const frame = { kept, keptIds, sizeOf: sizeOnceClosed }

  const canUndo = (node: LayoutNode, shifts: ReadonlyMap<string, Shift>) => {
    // a collapse never moves a pin: the level keeps its footprint, as when a sibling has moved
    if ([...shifts.keys()].some((id) => pass.pinned.has(id))) return false
    const stillWhereLeft = [...shifts].every(([id, shift]) => {
      const now = positions.get(id)
      return (
        keptIds.has(id) &&
        now !== undefined &&
        now.x === shift.after.x &&
        now.y === shift.after.y
      )
    })
    if (!stillWhereLeft) return false
    const moves = new Map(
      [...shifts].map(([id, shift]): [string, Point] => [id, shift.before]),
    )
    return !crowds(
      positions,
      moves,
      sizeOnceClosed,
      [node.id, ...shifts.keys()],
      kept,
    )
  }

  const undone = new Set<string>()
  for (let index = 0; index < undos.length; index += 1) {
    const undo = undos[index] as Undo
    const { node } = undo
    if ('dragUndo' in undo) {
      // the group fits its content, whatever its siblings did
      if (undo.resize) sizes.set(node.id, undo.to)
      takeDragBack(pass, frame, undo.dragUndo, undo.to)
      continue
    }
    const { shifts, shrinkTo, step } = undo
    const grown = sizes.get(node.id)
    if (shrinkTo !== undefined) sizes.set(node.id, shrinkTo)
    if (!canUndo(node, shifts)) {
      if (step === undefined || !('growth' in step)) continue
      // a folder that cannot give a growth back keeps the size it has, and its walk goes on from
      // this step with that growth staying: what is left to take back replaces the rest of its steps
      pass.standing.add(step.growth)
      if (grown) sizes.set(node.id, grown)
      const walk = required(pass.walks, node.id, 'shrinking')
      const rest = walkShrinking(pass, walk, step.walk).map((next) =>
        undoOf(node, next),
      )
      const others = undos
        .slice(index + 1)
        .filter((other) => other.node.id !== node.id || !other.step)
      undos.splice(
        index + 1,
        Infinity,
        ...[...others, ...rest].sort(latestFirst),
      )
      continue
    }
    for (const [id, shift] of shifts) positions.set(id, shift.before)
    if (shrinkTo === undefined) undone.add(node.id)
    pass.restored.add(node.id)
  }
  return undone
}

/**
 * Growth: every sibling that lay entirely right of (below) a node's old box moves by how much the
 * node grew in width (height), measured from where the siblings stood before this update; a
 * sibling right of several grown nodes moves by the sum. A group that has just opened is on record
 * with the shifts it caused, for its collapse.
 */
function growSiblings(
  pass: Pass,
  kept: readonly LayoutNode[],
  undone: ReadonlySet<string>,
): void {
  const { tree, memory, openBefore, positions, sizes, opened: opening } = pass
  const standing = new Map(
    kept.map((node) => [node.id, required(positions, node.id, 'layout')]),
  )
  for (const grower of kept) {
    const now = required(sizes, grower.id, 'layout')
    // a pinned node that is back in this frame had no size here before, so it did not grow
    const was =
      undone.has(grower.id) || pass.returning.has(grower.id)
        ? now
        : (memory?.sizes.get(grower.id) ?? now)
    const grewBy = {
      width: Math.max(0, now.width - was.width),
      height: Math.max(0, now.height - was.height),
    }
    if (grewBy.width === 0 && grewBy.height === 0) continue

    const shifts = new Map<string, Shift>()
    const from = required(standing, grower.id, 'layout')
    for (const other of kept) {
      // a pinned node stays where the user put it; the growth may come to lie over it
      if (pass.pinned.has(other.id)) continue
      const stood = required(standing, other.id, 'layout')
      const dx = stood.x >= from.x + was.width ? grewBy.width : 0
      const dy = stood.y >= from.y + was.height ? grewBy.height : 0
      if (dx === 0 && dy === 0) continue
      const before = required(positions, other.id, 'layout')
      const after = { x: before.x + dx, y: before.y + dy }
      positions.set(other.id, after)
      shifts.set(other.id, { before, after })
    }

    const opens =
      memory !== undefined &&
      tree.isContainer(grower.id) &&
      !openBefore.has(grower.id)
    if (opens)
      opening.set(grower.id, {
        order: pass.nextOrder++,
        shifts,
        ancestors: [],
      })
    // The expansions opened inside this group in this update grew it: their collapse gives it back.
    for (const [opened, expansion] of opening) {
      if (opened !== grower.id && tree.isWithin(opened, grower.id))
        expansion.ancestors.push({
          group: grower.id,
          before: was,
          after: now,
          shifts,
        })
    }
    // A pin that grew this group, or a group inside it, in this update grew it: the latest such
    // drag growth gives it back when the content no longer needs it.
    if (!opens && tree.isContainer(grower.id) && openBefore.has(grower.id))
      recordDragLevel(pass, grower.id, was, now, shifts)
  }
}

/**
 * Puts each new node at its offset from its nearest persisting neighbour in the fresh layout (ties
 * by id in code units), then slides it down until it is `GAP` from every box already placed. New
 * nodes go in id order. With nothing persisting in the frame, the fresh layout stands as it is, as
 * long as every node is at its fresh size; else each takes its fresh place, slid clear of the ones
 * before (a package grown by a pin inside it pushes its new siblings down).
 *
 * A pinned node is a box to clear, never a neighbour to keep an offset from: it is where the user
 * put it, which says nothing about where its neighbours belong. With only pinned nodes in the
 * frame, each new node takes its fresh place, slid clear of them.
 */
function placeAdded(
  pass: Pass,
  frame: string | null,
  kept: readonly LayoutNode[],
  added: readonly LayoutNode[],
): void {
  const { positions, sizes } = pass
  if (kept.length === 0 && added.every((node) => asFresh(pass, node.id))) {
    for (const node of added) positions.set(node.id, freshAt(pass, node.id))
    return
  }
  const anchors = kept.filter((node) => !pass.pinned.has(node.id))
  const placed = kept.map((node) => boxOf(pass, node.id))
  for (const node of added) {
    const wanted = freshAt(pass, node.id)
    let { x, y } = wanted
    const [first, ...others] = anchors
    if (first !== undefined) {
      let neighbour = first
      for (const candidate of others) {
        if (
          distanceSquared(freshAt(pass, candidate.id), wanted) <
          distanceSquared(freshAt(pass, neighbour.id), wanted)
        )
          neighbour = candidate
      }
      const anchor = required(positions, neighbour.id, 'layout')
      const beside = freshAt(pass, neighbour.id)
      x = anchor.x + wanted.x - beside.x
      y = anchor.y + wanted.y - beside.y
    }
    if (frame !== null) {
      x = Math.max(x, GROUP_PADDING.left)
      y = Math.max(y, GROUP_PADDING.top)
    }
    const size = required(sizes, node.id, 'layout')
    y = slideDown({ x, y, ...size }, placed)
    positions.set(node.id, { x, y })
    placed.push({ x, y, ...size })
  }
}

/** What a group's children need: their extent, plus the padding. */
function contentSize(pass: Pass, children: readonly LayoutNode[]): Size {
  let right = 0
  let bottom = 0
  for (const child of children) {
    const box = boxOf(pass, child.id)
    right = Math.max(right, box.x + box.width)
    bottom = Math.max(bottom, box.y + box.height)
  }
  return {
    width: right + GROUP_PADDING.right,
    height: bottom + GROUP_PADDING.bottom,
  }
}

/**
 * A group that was not open before takes its fresh size, and so does one built from nothing, unless
 * a child is not at its fresh size (a pin deeper down grew it): then it also holds its children. A
 * group that was open is never shrunk here, even if all its children were replaced: it stays as it
 * was, or grows to hold its children and their padding (a child pinned beyond its edge included).
 * Only the level above shrinks it, when a collapse inside it or a drag growth it holds is taken back
 * (`armShrinking`).
 */
function sizeGroup(
  pass: Pass,
  frame: string,
  children: readonly LayoutNode[],
  keepsAChild: boolean,
): Size {
  const was = pass.memory?.sizes.get(frame)
  const wasOpen = pass.openBefore.has(frame) && was !== undefined
  if (!keepsAChild && !wasOpen) {
    const fresh = required(pass.fresh.sizes, frame, 'fresh layout')
    if (children.every((child) => asFresh(pass, child.id))) return fresh
    const content = contentSize(pass, children)
    return {
      width: Math.max(fresh.width, content.width),
      height: Math.max(fresh.height, content.height),
    }
  }
  const content = contentSize(pass, children)
  return {
    width: Math.max(was?.width ?? 0, content.width),
    height: Math.max(was?.height ?? 0, content.height),
  }
}

/** A growth of one group that the walk in `walkShrinking` may take back. */
type Grown =
  | {
      order: number
      growth: AncestorGrowth
      /** A collapse inside the group has put back what this growth was for. */
      armed: boolean
      /** Its expansion stays on record after this layout (its group is still open). */
      lasts: boolean
    }
  | { order: number; drag: DragRecord; level: DragLevel }

/** What a group's shrinking is worked out from: its growths, the latest first, its content, and
 * the size it has before any of them is taken back. */
type Walk = { grown: readonly Grown[]; content: Size; size: Size }

/**
 * A group may shrink back. The growths it has had are walked from the latest, and each one the
 * group can give back is queued for the level above, which takes it back together with the shifts
 * it gave the group's siblings:
 * - a folder grown by an expansion, once a collapse inside it has put its content back: whole, and
 *   only if the folder is still exactly the size that growth left it, and its size before still
 *   holds its children;
 * - a group grown by a drag (a pin beyond its edge, or a drag growth inside it): along each axis it
 *   grew on, to what its content needs, but never below its size before the drag (D2, D3), and only
 *   if the group is still the size the drag left it on that axis (`shrinkDragLevel`). A drag growth
 *   taken back in part keeps the ones before it on that axis. The level above always takes these
 *   (R1); only the siblings the growth pushed come back on a condition.
 */
function armShrinking(
  pass: Pass,
  frame: string,
  children: readonly LayoutNode[],
  lasts: (expansion: string) => boolean,
): void {
  const grown: Grown[] = []
  for (const [opened, expansion] of pass.memory?.expansions ?? []) {
    expansion.ancestors.forEach((growth, k) => {
      const inner =
        k === 0 ? opened : (expansion.ancestors[k - 1] as AncestorGrowth).group
      if (growth.group === frame)
        grown.push({
          order: expansion.order,
          growth,
          armed: pass.restored.has(inner),
          lasts: lasts(opened),
        })
    })
  }
  for (const { drag, level } of dragLevelsAt(pass, frame))
    grown.push({ order: drag.order, drag, level })
  if (grown.length === 0) return
  grown.sort((a, b) => b.order - a.order)
  const walk: Walk = {
    grown,
    content: contentSize(pass, children),
    size: required(pass.sizes, frame, 'layout'),
  }
  pass.walks.set(frame, walk)
  const steps = walkShrinking(pass, walk, {
    index: 0,
    size: walk.size,
    // a collapse's growths go back in a row, the first that cannot stopping the rest
    collapsing: true,
    // a drag growth goes back along an axis only while every later growth has gone back on it
    open: { width: true, height: true },
  })
  if (steps.length > 0) pass.shrinking.set(frame, steps)
}

/**
 * The steps a group's growths can be taken back by, the latest first. A growth that stays keeps the
 * ones before it: an expansion still open keeps every one, and one that ends with this layout keeps
 * those on the axes it grew on (all the next layout will see of it); a drag growth that stays keeps
 * those on the axes it grew on. Each step carries where the walk stood before it, so that the level
 * above, when it cannot take a folder's step, walks on from there with that growth staying
 * (`standing`).
 */
function walkShrinking(
  pass: Pass,
  { grown, content }: Walk,
  from: WalkState,
): ShrinkStep[] {
  let { size, collapsing } = from
  const open: Axes = { ...from.open }
  const steps: ShrinkStep[] = []
  for (let index = from.index; index < grown.length; index += 1) {
    const step = grown[index] as Grown
    const resume = { walk: { index, size, collapsing, open: { ...open } } }
    if ('growth' in step) {
      const { before, after } = step.growth
      const exact = size.width === after.width && size.height === after.height
      const holdsContent =
        before.width >= content.width && before.height >= content.height
      const takes =
        step.armed &&
        collapsing &&
        exact &&
        holdsContent &&
        !pass.standing.has(step.growth)
      if (takes) {
        steps.push({
          order: step.order,
          to: before,
          growth: step.growth,
          ...resume,
        })
        size = before
        continue
      }
      if (step.armed) collapsing = false
      for (const axis of AXES)
        if (step.lasts || after[axis] > before[axis]) open[axis] = false
      continue
    }
    const { drag, level } = step
    const shrinks = shrinkDragLevel(level, size, content, open)
    if (shrinks === null) continue
    steps.push({
      order: drag.order,
      to: shrinks.to,
      dragUndo: { drag, level, axes: shrinks.axes },
      ...resume,
    })
    size = shrinks.to
  }
  return steps
}

/**
 * Places the nodes of a fresh layout so that what was already on screen stays where it was.
 * Pure: the fresh layout comes in as an input, so it is tested with no ELK and no worker.
 *
 * It works one frame at a time (a group's children, then the top level), deepest first, so that a
 * group is sized before it is placed among its siblings. Within a frame, in order: collapses, then
 * growth, then new nodes. A node persists when its id and its parent are those it had before.
 *
 * A pinned node (its pin names the parent it has now) is drawn at its pin, whatever else changed:
 * it is kept even when the last layout did not have it, no growth or collapse moves it, and new
 * nodes are slid clear of it. Its group grows to hold it, which moves the group's other siblings
 * as any growth does. That drag growth is on record (`dragGrowth.ts`): a later layout whose content
 * needs less room shrinks the group to fit (never below its natural size), and the siblings it
 * pushed come back if nothing moved since; a sibling that has stays where it is.
 */
export function anchorLayout(
  input: LayoutInput,
  fresh: FreshLayout,
): LayoutResult {
  const tree = indexNodes(input.nodes)
  const memory = input.memory
  const persists = (node: LayoutNode): boolean =>
    input.previous.has(node.id) &&
    (memory === undefined || memory.parents.get(node.id) === node.parent)

  const openBefore = new Set<string>()
  for (const parent of memory?.parents.values() ?? [])
    if (parent !== null) openBefore.add(parent)
  const pinned = new Map<string, Point>()
  const returning = new Set<string>()
  for (const node of input.nodes) {
    const pin = input.pins?.get(node.id)
    if (pin === undefined || pin.parent !== node.parent) continue
    pinned.set(node.id, pin.position)
    if (!persists(node)) returning.add(node.id)
  }
  const recordedDrags = openDragRecords(memory)
  const pass: Pass = {
    tree,
    memory,
    fresh,
    openBefore,
    pinned,
    returning,
    positions: new Map(),
    sizes: new Map(),
    opened: new Map(),
    restored: new Set(),
    shrinking: new Map(),
    walks: new Map(),
    standing: new Set(),
    recordedDrags,
    madeDrags: new Map(),
    nextOrder:
      1 +
      Math.max(
        0,
        ...[...(memory?.expansions.values() ?? [])].map((e) => e.order),
        ...recordedDrags.map((drag) => drag.order),
      ),
  }

  // A group stays open after this layout when it persists and still holds a node.
  const isOpen = (id: string) => {
    const node = tree.node(id)
    return node !== undefined && persists(node) && tree.isContainer(id)
  }

  for (const frame of tree.framesBottomUp()) {
    const children = tree.children(frame)
    for (const node of children) {
      if (!tree.isContainer(node.id))
        pass.sizes.set(node.id, { width: node.width, height: node.height })
    }
    const byId = (a: LayoutNode, b: LayoutNode) => compareIds(a.id, b.id)
    // a pinned node is kept even when the last layout did not have it: it comes back at its pin
    const isKept = (node: LayoutNode) => persists(node) || pinned.has(node.id)
    const kept = children.filter(isKept).sort(byId)
    const added = children.filter((node) => !isKept(node)).sort(byId)
    for (const node of kept)
      pass.positions.set(
        node.id,
        pinned.get(node.id) ??
          required(input.previous, node.id, 'previous layout'),
      )

    growSiblings(pass, kept, undoExpansions(pass, kept))
    placeAdded(pass, frame, kept, added)
    if (frame !== null) {
      pass.sizes.set(frame, sizeGroup(pass, frame, children, kept.length > 0))
      armShrinking(pass, frame, children, isOpen)
      startDragGrowth(pass, frame, children)
    }
  }

  // An expansion stays on record for as long as its group stays open.
  const expansions = new Map<string, Expansion>(pass.opened)
  for (const [id, expansion] of memory?.expansions ?? [])
    if (isOpen(id) && !expansions.has(id)) expansions.set(id, expansion)
  const dragGrowths = dragGrowthsToKeep(pass, isOpen)

  return {
    positions: pass.positions,
    sizes: pass.sizes,
    memory: {
      sizes: new Map(pass.sizes),
      parents: new Map(input.nodes.map((node) => [node.id, node.parent])),
      expansions,
      ...(dragGrowths.length === 0 ? {} : { dragGrowths }),
    },
  }
}
