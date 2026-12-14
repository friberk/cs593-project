import { AXES, type Axes, crowds, GROUP_PADDING, required } from './geometry'
import type { NodeTree } from './nodeTree'
import type {
  DragGrowth,
  LayoutMemory,
  LayoutNode,
  Point,
  Shift,
  Size,
} from './types'

// Drag growths (D1 to D7 in `.claude/rules/frontend.md`): what a dragged node did to the groups
// around it, put on record as it happens and given back as the content allows. `anchorLayout`
// drives them; this module holds the record and the taking back.

/** One level of a drag growth, as a layout works on it. */
export type DragLevel = {
  group: string
  before: Size
  after: Size
  shifts: Map<string, Shift>
}

/** A drag growth as a layout works on it: its levels, innermost first, changed in place. */
export type DragRecord = { order: number; growths: DragLevel[] }

/** Taking back one level of a drag growth, along the axes it shrinks on. */
export type DragUndo = { drag: DragRecord; level: DragLevel; axes: Axes }

/** What the drag growths of one layout are worked on with: the part of the anchoring's own state
 * they read and change. */
export type DragContext = {
  readonly tree: NodeTree
  readonly memory: LayoutMemory | undefined
  /** The groups that were open: every parent in the last layout. */
  readonly openBefore: ReadonlySet<string>
  /** Where each pinned node goes. */
  readonly pinned: ReadonlyMap<string, Point>
  /** The pinned nodes back in a frame they were not in (P2). */
  readonly returning: ReadonlySet<string>
  readonly positions: Map<string, Point>
  readonly sizes: Map<string, Size>
  /** The drag growths on record, as this layout takes them back: copies of the memory's. */
  readonly recordedDrags: readonly DragRecord[]
  /** The drag growths this layout made, by the group a pin grew. */
  readonly madeDrags: Map<string, DragRecord>
  /** The next order stamp, shared with the expansions. */
  nextOrder: number
}

/** The siblings one take-back works among: those kept in the frame, and the size each is checked
 * at. */
export type DragFrame = {
  readonly kept: readonly LayoutNode[]
  readonly keptIds: ReadonlySet<string>
  readonly sizeOf: (id: string) => Size
}

/** The memory's drag growths as copies a layout can change: the caller keeps the memory it gave. */
export function openDragRecords(
  memory: LayoutMemory | undefined,
): DragRecord[] {
  return (memory?.dragGrowths ?? []).map((drag) => ({
    order: drag.order,
    growths: drag.growths.map((level) => ({
      group: level.group,
      before: level.before,
      after: level.after,
      shifts: new Map(level.shifts),
    })),
  }))
}

/** The levels on record at one group, with the record each belongs to. */
export function dragLevelsAt(
  context: DragContext,
  group: string,
): { drag: DragRecord; level: DragLevel }[] {
  return context.recordedDrags.flatMap((drag) =>
    drag.growths
      .filter((level) => level.group === group)
      .map((level) => ({ drag, level })),
  )
}

/**
 * D1: a group that was open and grew in this update to hold a child pinned beyond its old edge has
 * grown by a drag. The growth is put on record, and `recordDragLevel` fills it in, level by level, as
 * the group and those around it grow. A pinned child drawn at another size than it last had here
 * (it opened, or a drag inside it grew it) is not a drag of this group: that growth is its own. A
 * pinned child back in this frame (P2) grew by nothing.
 */
export function startDragGrowth(
  context: DragContext,
  frame: string,
  children: readonly LayoutNode[],
): void {
  const was = context.memory?.sizes.get(frame)
  if (!context.openBefore.has(frame) || was === undefined) return
  const size = required(context.sizes, frame, 'layout')
  const beyond = children.some((child) => {
    if (!context.pinned.has(child.id)) return false
    const box = {
      ...required(context.positions, child.id, 'layout'),
      ...required(context.sizes, child.id, 'layout'),
    }
    const last = context.returning.has(child.id)
      ? undefined
      : context.memory?.sizes.get(child.id)
    if (last && (last.width !== box.width || last.height !== box.height))
      return false
    return (
      (size.width > was.width &&
        box.x + box.width + GROUP_PADDING.right > was.width) ||
      (size.height > was.height &&
        box.y + box.height + GROUP_PADDING.bottom > was.height)
    )
  })
  if (beyond)
    context.madeDrags.set(frame, { order: context.nextOrder++, growths: [] })
}

/**
 * A group that was open grew in this update, from `was` to `now`, moving its siblings by `shifts`:
 * when a pin grew it, or a group inside it, the latest drag growth made in this update gets this
 * level, so its taking back gives the growth back.
 */
export function recordDragLevel(
  context: DragContext,
  grower: string,
  was: Size,
  now: Size,
  shifts: ReadonlyMap<string, Shift>,
): void {
  let drag: DragRecord | undefined
  for (const [grown, made] of context.madeDrags)
    if (
      context.tree.isWithin(grown, grower) &&
      (drag === undefined || made.order > drag.order)
    )
      drag = made
  drag?.growths.push({
    group: grower,
    before: {
      width: Math.min(was.width, now.width),
      height: Math.min(was.height, now.height),
    },
    after: now,
    shifts: new Map(shifts),
  })
}

/**
 * One drag level's step in a group's walk (`walkShrinking`): along each axis it grew on and that is
 * still `open`, back to what the content needs but never below its size before the drag (D2, D3),
 * while the group is still the size the level left it there. A level that does not go all the way
 * back closes that axis to the levels before it. Returns the size it takes the group to and the
 * axes it shrinks along, or nothing.
 */
export function shrinkDragLevel(
  level: DragLevel,
  size: Size,
  content: Size,
  open: Axes,
): { to: Size; axes: Axes } | null {
  const to = { ...size }
  const axes: Axes = { width: false, height: false }
  for (const axis of AXES) {
    if (level.after[axis] <= level.before[axis] || !open[axis]) continue
    if (size[axis] !== level.after[axis]) {
      open[axis] = false
      continue
    }
    const fits = Math.max(level.before[axis], content[axis])
    if (fits < size[axis]) {
      to[axis] = fits
      axes[axis] = true
    }
    if (fits > level.before[axis]) open[axis] = false
  }
  return axes.width || axes.height ? { to, axes } : null
}

/**
 * Takes one level of a drag growth back to `to` (D2, R1), axis by axis. The siblings its growth
 * pushed along an axis come back by as much as the level shrinks there, exactly to where they
 * were once it is back to its natural size, so a round trip ends where it started (`===`). They
 * come back as one rigid set: those still where the growth left them along that axis and not
 * pinned (P4), and only if no unpinned sibling is then closer than `GAP` (they may lie over a pin,
 * as the growth could, P3). What does not come back stays where it is, a gap and never an
 * overlap, and is no longer the growth's to take back, for good.
 */
export function takeDragBack(
  context: DragContext,
  frame: DragFrame,
  { level, axes }: DragUndo,
  to: Size,
): void {
  const { positions, pinned } = context
  for (const axis of AXES) {
    if (!axes[axis]) continue
    const along = axis === 'width' ? 'x' : 'y'
    const by = level.after[axis] - to[axis]
    const home = to[axis] === level.before[axis]
    const coming = new Map<string, Point>()
    const staying: string[] = []
    for (const [id, shift] of level.shifts) {
      if (shift.after[along] === shift.before[along]) continue
      const now = positions.get(id)
      if (
        !frame.keptIds.has(id) ||
        now === undefined ||
        pinned.has(id) ||
        now[along] !== shift.after[along]
      ) {
        staying.push(id)
        continue
      }
      const back = home ? shift.before[along] : shift.after[along] - by
      coming.set(id, along === 'x' ? { ...now, x: back } : { ...now, y: back })
    }
    const obstacles = frame.kept.filter(
      (other) => !pinned.has(other.id) && !coming.has(other.id),
    )
    if (crowds(positions, coming, frame.sizeOf, [...coming.keys()], obstacles))
      staying.push(...coming.keys())
    else
      for (const [id, point] of coming) {
        positions.set(id, point)
        // along this axis only: the other is another level's to keep
        const shift = required(level.shifts, id, 'drag growth')
        level.shifts.set(id, {
          before: shift.before,
          after: { ...shift.after, [along]: point[along] },
        })
      }
    for (const id of staying) {
      const { before, after } = required(level.shifts, id, 'drag growth')
      level.shifts.set(id, {
        before: { ...before, [along]: after[along] },
        after,
      })
    }
    level.after = { ...level.after, [axis]: to[axis] }
  }
}

/** The drag growths memory keeps after this layout, by `order`: each level whose group stays open
 * (`isOpen`) and has growth left to give. */
export function dragGrowthsToKeep(
  context: DragContext,
  isOpen: (group: string) => boolean,
): DragGrowth[] {
  const kept: DragGrowth[] = []
  for (const drag of [
    ...context.recordedDrags,
    ...context.madeDrags.values(),
  ]) {
    const growths = drag.growths.filter(
      ({ group, before, after }) =>
        isOpen(group) &&
        (after.width > before.width || after.height > before.height),
    )
    if (growths.length > 0) kept.push({ order: drag.order, growths })
  }
  return kept.sort((a, b) => a.order - b.order)
}
