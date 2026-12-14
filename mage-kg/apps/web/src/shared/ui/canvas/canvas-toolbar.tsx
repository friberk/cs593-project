// Ported from Bricklane's `flow-canvas-toolbar.tsx` (github.com/caovc/reui-pro-block, MIT © 2026
// caovc). Changes: Radix to Base UI (`asChild` to `render`, `onSelect` to `onClick`), the stylesheet
// to Tailwind utilities and our tokens, Bricklane's undo/redo controls dropped, the toolbar made a
// Base UI `Toolbar` (one tab stop, arrow-key roving), every button given a name and a tooltip with
// its shortcut, and the select/pan modes, the lock and the zoom menu added.
import { Toolbar as ToolbarPrimitive } from '@base-ui/react/toolbar'
import {
  Panel,
  type PanelPosition,
  useReactFlow,
  useStore,
} from '@xyflow/react'
import { cn } from 'cn'
import {
  HandIcon,
  LockKeyholeIcon,
  LockKeyholeOpenIcon,
  MinusIcon,
  MousePointer2Icon,
  PlusIcon,
} from 'lucide-react'
import type { ReactElement, ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuShortcut,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { Separator } from '@/components/ui/separator'
import { Spinner } from '@/components/ui/spinner'
import { Toggle } from '@/components/ui/toggle'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from '@/components/ui/tooltip'
import {
  ariaKeyShortcut,
  detectPlatform,
  type Shortcut,
  shortcutText,
} from '@/shared/commands/registry'
import { ShortcutKeys } from '@/shared/commands/ShortcutKeys'
import { useMediaQuery } from '@/shared/hooks/useMediaQuery'
import type { CanvasMode } from '@/shared/layout/layoutStore'
import { MODE_SHORTCUTS } from './canvasModes'

// The pill at the corner of the canvas: a React Flow `Panel` (so the canvas treats it as an
// obstacle) holding a `Card` that is a Base UI `Toolbar`. It sits on the sheet, so it casts no
// shadow. Its menus open above it. It keeps React Flow's own 15px panel margin, as the minimap does,
// so their bottom edges line up.

const ZOOM_MS = 200

export function CanvasToolbar({
  'aria-label': label,
  position = 'bottom-left',
  className,
  children,
}: {
  'aria-label': string
  position?: PanelPosition
  className?: string
  children: ReactNode
}) {
  return (
    <Panel position={position}>
      <ToolbarPrimitive.Root
        aria-label={label}
        render={
          <Card
            size="sm"
            className={cn('flex-row items-center gap-0.5 p-1', className)}
          />
        }
      >
        {children}
      </ToolbarPrimitive.Root>
    </Panel>
  )
}

export function CanvasToolbarGroup({ children }: { children: ReactNode }) {
  return (
    <ToolbarPrimitive.Group className="flex items-center gap-0.5">
      {children}
    </ToolbarPrimitive.Group>
  )
}

export function CanvasToolbarSeparator() {
  return (
    <ToolbarPrimitive.Separator
      render={<Separator orientation="vertical" />}
      className="mx-0.5 h-4 data-vertical:self-center"
    />
  )
}

/** A tooltip over its trigger, carrying the same name and, when it has one, the shortcut. */
function Hint({
  label,
  shortcut,
  render,
}: {
  label: string
  shortcut?: Shortcut
  render: ReactElement
}) {
  return (
    <Tooltip>
      <TooltipTrigger render={render} />
      <TooltipContent side="top">
        {label}
        {shortcut === undefined ? null : <ShortcutKeys shortcut={shortcut} />}
      </TooltipContent>
    </Tooltip>
  )
}

/** A menu item's key, as ReUI's zoom menu draws it: plain muted text at the item's end (`⇧1`), not
 * keycaps, which are for tooltips. The registered shortcut is the source, so it cannot drift. The
 * text is hidden from the item's name (`aria-keyshortcuts` on the item tells the key), as the
 * palette and the pill's buttons do. */
function MenuShortcut({ shortcut }: { shortcut: Shortcut | undefined }) {
  if (shortcut === undefined) return null
  return (
    <DropdownMenuShortcut aria-hidden="true">
      {shortcutText(shortcut, detectPlatform())}
    </DropdownMenuShortcut>
  )
}

function shortcutAttribute(shortcut: Shortcut | undefined) {
  return shortcut === undefined
    ? undefined
    : ariaKeyShortcut(shortcut, detectPlatform())
}

export function CanvasToolbarButton({
  label,
  shortcut,
  onClick,
  disabled,
  busy,
  children,
}: {
  label: string
  shortcut?: Shortcut
  onClick: () => void
  disabled?: boolean
  /** Something this button started is still running: it shows a spinner and ignores clicks. */
  busy?: boolean
  children: ReactNode
}) {
  return (
    <Hint
      label={label}
      shortcut={shortcut}
      render={
        <ToolbarPrimitive.Button
          aria-label={label}
          aria-keyshortcuts={shortcutAttribute(shortcut)}
          disabled={disabled}
          focusableWhenDisabled
          onClick={busy ? undefined : onClick}
          aria-busy={busy ? true : undefined}
          aria-disabled={busy ? true : undefined}
          render={<Button variant="ghost" size="icon" />}
        >
          {busy ? <Spinner aria-hidden="true" role="presentation" /> : children}
        </ToolbarPrimitive.Button>
      }
    />
  )
}

/** The zoom in the viewport, as a percentage. */
function useZoomPercent() {
  return Math.round(100 * useStore((state) => state.transform[2]))
}

const DEFAULT_PRESETS = [0.5, 1, 2] as const

export function ZoomControls({
  onFit,
  presets = DEFAULT_PRESETS,
  fitShortcut,
  actualShortcut,
}: {
  onFit: () => void
  /** The zooms the menu offers, as ratios. */
  presets?: readonly number[]
  /** The key the host handles for `Zoom to fit`; with none, the item shows no key. */
  fitShortcut?: Shortcut
  /** The key the host handles for `Zoom to 100%`; with none, the item shows no key. */
  actualShortcut?: Shortcut
}) {
  const flow = useReactFlow()
  const reduced = useMediaQuery('(prefers-reduced-motion: reduce)')
  const duration = reduced ? 0 : ZOOM_MS
  const percent = useZoomPercent()
  return (
    <>
      <CanvasToolbarButton
        label="Zoom out"
        shortcut={{ key: '-' }}
        onClick={() => flow.zoomOut({ duration })}
      >
        <MinusIcon />
      </CanvasToolbarButton>
      <DropdownMenu>
        <Hint
          label={`Zoom: ${percent}%`}
          render={
            <DropdownMenuTrigger
              render={
                <ToolbarPrimitive.Button
                  aria-label={`Zoom: ${percent}%`}
                  render={
                    <Button
                      variant="ghost"
                      className="w-12 font-sans tabular-nums"
                    />
                  }
                />
              }
            >
              {percent}%
            </DropdownMenuTrigger>
          }
        />
        <DropdownMenuContent side="top" align="start" className="w-48">
          <DropdownMenuItem
            onClick={onFit}
            aria-keyshortcuts={shortcutAttribute(fitShortcut)}
          >
            Zoom to fit
            <MenuShortcut shortcut={fitShortcut} />
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          {presets.map((preset) => (
            <DropdownMenuItem
              key={preset}
              className="font-sans tabular-nums"
              aria-keyshortcuts={shortcutAttribute(
                preset === 1 ? actualShortcut : undefined,
              )}
              onClick={() => flow.zoomTo(preset, { duration })}
            >
              Zoom to {Math.round(100 * preset)}%
              {preset === 1 ? <MenuShortcut shortcut={actualShortcut} /> : null}
            </DropdownMenuItem>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>
      <CanvasToolbarButton
        label="Zoom in"
        shortcut={{ key: '+' }}
        onClick={() => flow.zoomIn({ duration })}
      >
        <PlusIcon />
      </CanvasToolbarButton>
    </>
  )
}

// The pill's toggles are the size of their neighbours (28px, 14px glyphs). One that is on is told by
// its glyph as well as its tint, which is faint in the dark: ink against Graphite.
const TOGGLE =
  "size-7 min-w-0 px-0 text-muted-foreground aria-pressed:text-foreground [&_svg:not([class*='size-'])]:size-3.5"

const MODES: readonly {
  mode: CanvasMode
  label: string
  shortcut: Shortcut
  icon: ReactNode
}[] = [
  {
    mode: 'select',
    label: 'Select',
    shortcut: MODE_SHORTCUTS.select,
    icon: <MousePointer2Icon />,
  },
  {
    mode: 'pan',
    label: 'Pan',
    shortcut: MODE_SHORTCUTS.pan,
    icon: <HandIcon />,
  },
]

/**
 * What a drag on the canvas does: `Select` moves a node, `Pan` pans wherever it starts. One mode
 * is always on, so choosing the one that is on keeps it.
 */
export function CanvasModeToggle({
  value,
  onValueChange,
}: {
  value: CanvasMode
  onValueChange: (mode: CanvasMode) => void
}) {
  return (
    <ToggleGroup
      aria-label="Canvas mode"
      spacing={0.5}
      value={[value]}
      onValueChange={([next]) => {
        const chosen = MODES.find((candidate) => candidate.mode === next)
        if (chosen !== undefined) onValueChange(chosen.mode)
      }}
    >
      {MODES.map(({ mode, label, shortcut, icon }) => (
        <Hint
          key={mode}
          label={label}
          shortcut={shortcut}
          render={
            <ToolbarPrimitive.Button
              aria-label={label}
              aria-keyshortcuts={shortcutAttribute(shortcut)}
              render={<ToggleGroupItem value={mode} className={TOGGLE} />}
            >
              {icon}
            </ToolbarPrimitive.Button>
          }
        />
      ))}
    </ToggleGroup>
  )
}

const LOCK_LABEL = 'Lock node positions'

/**
 * Keeps the nodes where they are: while it is on, none can be dragged. A toggle's name never
 * changes with its state (WAI-ARIA's button pattern), so it is `Lock node positions` whether or not
 * it is pressed, and `aria-pressed` says whether it is. The glyph (an open lock, then a closed one)
 * and the ink show the state to the eye.
 */
export function CanvasLockToggle({
  locked,
  onLockedChange,
}: {
  locked: boolean
  onLockedChange: (locked: boolean) => void
}) {
  return (
    <Hint
      label={LOCK_LABEL}
      render={
        <ToolbarPrimitive.Button
          aria-label={LOCK_LABEL}
          render={
            <Toggle
              pressed={locked}
              onPressedChange={onLockedChange}
              className={TOGGLE}
            />
          }
        >
          {locked ? <LockKeyholeIcon /> : <LockKeyholeOpenIcon />}
        </ToolbarPrimitive.Button>
      }
    />
  )
}
