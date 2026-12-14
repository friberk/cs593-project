import {
  CheckIcon,
  CodeXmlIcon,
  ComponentIcon,
  FileCodeIcon,
  GaugeIcon,
  PackageIcon,
  WorkflowIcon,
} from 'lucide-react'
import { type ReactNode, useId } from 'react'
import {
  DropdownMenuCheckboxItem,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuShortcut,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
} from '@/components/ui/dropdown-menu'
import { formatCount } from '@/shared/format/count'
import {
  holds,
  LAYER_NAMES,
  type LayerCounts,
  type LayerKey,
  type Layers,
} from '../layers'
import type { Level } from '../projection/types'

/** One of the code layer's filters: what it covers, how many, and whether its nodes are shown. */
export type ShowFilter = {
  name: string
  glyph: ReactNode
  count: number
  on: boolean
  set: (on: boolean) => void
}

export type ShowMenuProps = {
  layers: Layers
  counts: LayerCounts
  onLayer: (layer: LayerKey, shown: boolean) => void
  level: Level
  onLevelChange: (level: Level) => void
  /** How many modules the Packages level folds away. */
  folded: number
  filters: readonly ShowFilter[]
  /** Import edges the view does not draw. */
  edgesNotDrawn: number
  /** The saved view has been read: until then nothing here may write the view. */
  viewReady: boolean
}

// A count at the right of a row, in the interface font with tabular figures (a number in the
// chrome is not code), clear of the check the row draws at its edge.
const FIGURES = 'font-sans text-xs tracking-normal tabular-nums'
const COUNT = `mr-4 ${FIGURES}`

// What a layer row says at the right of its name: the count, then the tick that tells whether the
// layer is shown (a submenu's trigger cannot also be a checkbox), then the chevron the trigger
// draws itself. The label takes the width, so the count and the tick stay together.
const ROW = 'flex-1 truncate'
const TICK = 'size-3.5 shrink-0'

// The grouping the structural row names beside the layer (the only one in Phase 5A).
const GROUPING = 'Components'

/** What a layer row shows as its name, before the count. */
const shownName = (row: LayerRow) =>
  row.key === 'structural'
    ? `${LAYER_NAMES[row.key]} · ${GROUPING}`
    : LAYER_NAMES[row.key]

const noun = (count: number, one: string, other: string) =>
  `${formatCount(count)} ${count === 1 ? one : other}`

type LayerRow = {
  key: LayerKey
  glyph: ReactNode
  /** What the count counts, singular and plural. */
  counts: [string, string]
}

const ROWS: readonly LayerRow[] = [
  {
    key: 'code',
    glyph: <CodeXmlIcon />,
    counts: ['module', 'modules'],
  },
  {
    key: 'structural',
    glyph: <ComponentIcon />,
    counts: ['component', 'components'],
  },
  {
    key: 'behavioral',
    glyph: <WorkflowIcon />,
    counts: ['model', 'models'],
  },
  {
    key: 'quantitative',
    glyph: <GaugeIcon />,
    counts: ['model', 'models'],
  },
]

/**
 * The `Show` group of the header's "…" menu (design §22.2): a row for each layer the map can show,
 * with its count, a tick for whether it is shown and a `›` that opens the layer's own submenu on
 * hover, or on → and Enter. The submenu's first item turns the layer on or off; the layer's own
 * options sit under it. A layer with nothing in it (no model yet) is disabled with a zero, so the
 * menu keeps its shape from one repository to the next. The row's name begins with what the row shows and
 * carries the count's noun and the state (`Code, 9 modules, shown`): the tick is for the eye.
 */
export function ShowMenu(props: ShowMenuProps) {
  const { layers, counts, viewReady } = props
  return (
    <DropdownMenuGroup>
      <DropdownMenuLabel>Show</DropdownMenuLabel>
      {ROWS.map((row) => {
        const count = counts[row.key]
        const empty = !holds(counts, row.key)
        const shown = layers[row.key] && !empty
        const total = noun(count, ...row.counts)
        // The name begins with the words the row shows, the count included (WCAG 2.5.3, Label in
        // Name), then says what the count counts and, unless the layer is empty (it shows nothing,
        // whatever its flag), whether it is shown.
        const name = [
          shownName(row),
          total,
          ...(empty ? [] : [shown ? 'shown' : 'not shown']),
        ].join(', ')
        const body = (
          <>
            {row.glyph}
            <span className={ROW}>
              {LAYER_NAMES[row.key]}
              {row.key === 'structural' ? (
                <span className="text-muted-foreground"> · {GROUPING}</span>
              ) : null}
            </span>
            {/* a space between the label and the count, which the row's layout never draws:
                the row's text reads "Code 9", not "Code9" */}{' '}
            <span className={FIGURES} aria-hidden="true">
              {formatCount(count)}
            </span>
            <CheckIcon
              aria-hidden="true"
              className={shown ? TICK : `${TICK} invisible`}
            />
          </>
        )
        // A layer with nothing in it has nothing to open, so it is a plain disabled item: no submenu
        // to promise (no `aria-haspopup`, no chevron). A blank the chevron's size keeps its room, so
        // the counts and ticks of every row stay in one column.
        if (empty) {
          return (
            <DropdownMenuItem key={row.key} aria-label={name} disabled>
              {body}
              <span aria-hidden="true" className="size-3.5 shrink-0" />
            </DropdownMenuItem>
          )
        }
        return (
          <DropdownMenuSub key={row.key}>
            <DropdownMenuSubTrigger
              aria-label={name}
              disabled={!viewReady}
              className="data-disabled:opacity-50"
            >
              {body}
            </DropdownMenuSubTrigger>
            <DropdownMenuSubContent>
              {submenu(row.key, props)}
            </DropdownMenuSubContent>
          </DropdownMenuSub>
        )
      })}
    </DropdownMenuGroup>
  )
}

function submenu(layer: LayerKey, props: ShowMenuProps): ReactNode {
  switch (layer) {
    case 'code':
      return <CodeSubmenu {...props} />
    case 'structural':
      return <StructuralSubmenu {...props} />
    case 'behavioral':
      return <ModelsSubmenu layer="behavioral" name="behavioral" {...props} />
    case 'quantitative':
      return (
        <ModelsSubmenu layer="quantitative" name="quantitative" {...props} />
      )
  }
}

/** The item that turns a layer on or off: first in its submenu. */
function ShowLayer({
  layer,
  label,
  layers,
  onLayer,
  viewReady,
}: Pick<ShowMenuProps, 'layers' | 'onLayer' | 'viewReady'> & {
  layer: LayerKey
  label: string
}) {
  return (
    <DropdownMenuCheckboxItem
      checked={layers[layer]}
      onCheckedChange={(shown) => onLayer(layer, shown)}
      // a choice about what is drawn: the menu stays for the next one
      closeOnClick={false}
      disabled={!viewReady}
    >
      {label}
    </DropdownMenuCheckboxItem>
  )
}

function CodeSubmenu(props: ShowMenuProps) {
  const { level, onLevelChange, folded, filters, edgesNotDrawn, viewReady } =
    props
  const edgesNote = useId()
  return (
    <>
      <ShowLayer layer="code" label="Show code" {...props} />
      <DropdownMenuSeparator />
      <DropdownMenuGroup>
        <DropdownMenuLabel>Level</DropdownMenuLabel>
        <DropdownMenuRadioGroup
          value={level}
          // choosing the level that is on keeps it: the menu always has one
          onValueChange={(next) => {
            if (next !== level) onLevelChange(next as Level)
          }}
        >
          <DropdownMenuRadioItem value="module" disabled={!viewReady}>
            <FileCodeIcon />
            Modules
          </DropdownMenuRadioItem>
          <DropdownMenuRadioItem value="package" disabled={!viewReady}>
            <PackageIcon />
            Packages
            {level === 'package' && folded > 0 ? (
              <DropdownMenuShortcut className={COUNT}>
                {formatCount(folded)} folded
              </DropdownMenuShortcut>
            ) : null}
          </DropdownMenuRadioItem>
        </DropdownMenuRadioGroup>
      </DropdownMenuGroup>
      <DropdownMenuSeparator />
      {/* The note about the edges is the group's description, which a screen reader hears as focus
          enters the group: text in a menu that is no item is out of reach of the arrow keys. */}
      <DropdownMenuGroup
        aria-describedby={edgesNotDrawn > 0 ? edgesNote : undefined}
      >
        <DropdownMenuLabel>Filters</DropdownMenuLabel>
        {filters.map((filter) => (
          <DropdownMenuCheckboxItem
            key={filter.name}
            checked={filter.on}
            onCheckedChange={filter.set}
            // choosing one filter leaves the menu open, so the next is one click away
            closeOnClick={false}
            // the menu keeps its shape from one repository to the next: a filter that covers
            // nothing stays, with a zero
            disabled={filter.count === 0 || !viewReady}
          >
            {filter.glyph}
            {filter.name}
            <DropdownMenuShortcut className={COUNT}>
              {formatCount(filter.count)}
            </DropdownMenuShortcut>
          </DropdownMenuCheckboxItem>
        ))}
        {edgesNotDrawn > 0 ? (
          <p
            id={edgesNote}
            className="px-2 py-1.5 text-xs text-muted-foreground"
          >
            <span className="font-sans tabular-nums">
              {formatCount(edgesNotDrawn)}
            </span>{' '}
            {edgesNotDrawn === 1 ? 'import edge' : 'import edges'} not drawn
          </p>
        ) : null}
      </DropdownMenuGroup>
    </>
  )
}

function StructuralSubmenu(props: ShowMenuProps) {
  return (
    <>
      <ShowLayer layer="structural" label="Show structural model" {...props} />
      <DropdownMenuSeparator />
      <DropdownMenuGroup>
        <DropdownMenuLabel>Grouped by</DropdownMenuLabel>
        {/* one at a time: a module sits in only one grouping. Only Components exists in Phase 5. */}
        <DropdownMenuRadioGroup value={props.layers.structuralModel}>
          <DropdownMenuRadioItem value="components" disabled={!props.viewReady}>
            Components
          </DropdownMenuRadioItem>
        </DropdownMenuRadioGroup>
      </DropdownMenuGroup>
    </>
  )
}

/** Behavioral and quantitative models: the layer's switch. A tick for each model comes with the
 * models themselves; the layer is disabled with a zero until there is one. */
function ModelsSubmenu({
  layer,
  name,
  ...props
}: ShowMenuProps & { layer: 'behavioral' | 'quantitative'; name: string }) {
  return <ShowLayer layer={layer} label={`Show ${name} models`} {...props} />
}
