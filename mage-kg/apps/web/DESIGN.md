---
name: MAGE
description: A working instrument for reading a codebase as one canvas of layers, the code and the models derived from it, under one selection.
colors:
  background: "oklch(1 0 0)"
  foreground: "oklch(0.145 0 0)"
  sidebar: "oklch(0.985 0 0)"
  card: "oklch(1 0 0)"
  primary: "oklch(0.205 0 0)"
  primary-foreground: "oklch(0.985 0 0)"
  secondary: "oklch(0.97 0 0)"
  muted-foreground: "oklch(0.54 0 0)"
  border: "oklch(0.922 0 0)"
  ring: "oklch(0.556 0 0)"
  success: "oklch(0.627 0.17 149)"
  warning: "oklch(0.705 0.17 62)"
  destructive: "oklch(0.577 0.245 27.325)"
  graph-edge: "oklch(0.6 0 0)"
  graph-external-hover: "oklch(0.94 0 0)"
  graph-canvas-dot: "oklch(0.87 0 0)"
  graph-group: "oklch(0 0 0 / 3%)"
  background-dark: "oklch(0.145 0 0)"
  foreground-dark: "oklch(0.985 0 0)"
  sidebar-dark: "oklch(0.205 0 0)"
  card-dark: "oklch(0.205 0 0)"
  primary-dark: "oklch(0.922 0 0)"
  primary-foreground-dark: "oklch(0.205 0 0)"
  secondary-dark: "oklch(0.269 0 0)"
  muted-foreground-dark: "oklch(0.708 0 0)"
  border-dark: "oklch(1 0 0 / 10%)"
  ring-dark: "oklch(0.556 0 0)"
  success-dark: "oklch(0.723 0.19 150)"
  warning-dark: "oklch(0.795 0.16 75)"
  destructive-dark: "oklch(0.704 0.191 22.216)"
  graph-edge-dark: "oklch(0.55 0 0)"
  graph-external-hover-dark: "oklch(0.31 0 0)"
  graph-canvas-dot-dark: "oklch(0.32 0 0)"
  graph-group-dark: "oklch(1 0 0 / 3%)"
typography:
  wordmark:
    fontFamily: "Geist Variable, sans-serif"
    fontSize: "1.125rem"
    fontWeight: 600
    letterSpacing: "0.025em"
  headline:
    fontFamily: "Geist Variable, sans-serif"
    fontSize: "1rem"
    fontWeight: 500
    letterSpacing: "-0.025em"
  title:
    fontFamily: "Geist Variable, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 500
    letterSpacing: "-0.025em"
  body:
    fontFamily: "Geist Variable, sans-serif"
    fontSize: "0.75rem"
    fontWeight: 400
    lineHeight: 1.625
  label:
    fontFamily: "Geist Variable, sans-serif"
    fontSize: "0.75rem"
    fontWeight: 500
    lineHeight: 1.625
  kbd:
    fontFamily: "Geist Variable, sans-serif"
    fontSize: "0.625rem"
    fontWeight: 500
  mono:
    fontFamily: "Geist Mono Variable, ui-monospace, monospace"
    fontSize: "0.75rem"
    fontWeight: 400
    fontFeature: "tnum"
  edge-count:
    fontFamily: "Geist Variable, ui-sans-serif, system-ui, sans-serif"
    fontSize: "0.75rem"
    fontWeight: 500
    fontFeature: "tnum"
rounded:
  xs: "2px"
  sm: "6px"
  md: "8px"
  lg: "10px"
  xl: "14px"
  full: "9999px"
spacing:
  "1": "4px"
  "1.5": "6px"
  "2": "8px"
  "3": "12px"
  "4": "16px"
  "6": "24px"
  "8": "32px"
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.primary-foreground}"
    typography: "{typography.label}"
    rounded: "{rounded.md}"
    padding: "0 8px"
    height: "28px"
  button-secondary:
    backgroundColor: "{colors.secondary}"
    textColor: "{colors.primary}"
    typography: "{typography.label}"
    rounded: "{rounded.md}"
    padding: "0 8px"
    height: "28px"
  button-unavailable:
    backgroundColor: "{colors.secondary}"
    textColor: "{colors.muted-foreground}"
    typography: "{typography.label}"
    rounded: "{rounded.md}"
    padding: "0 8px 0 6px"
    height: "28px"
  button-ghost-icon:
    textColor: "{colors.foreground}"
    rounded: "{rounded.md}"
    size: "24px"
  sidebar-row:
    backgroundColor: "{colors.sidebar}"
    textColor: "{colors.foreground}"
    typography: "{typography.body}"
    rounded: "{rounded.md}"
    padding: "8px"
    height: "32px"
  shell-header:
    backgroundColor: "{colors.background}"
    padding: "0 12px"
    height: "48px"
  shell-alert:
    backgroundColor: "{colors.card}"
    textColor: "{colors.foreground}"
    typography: "{typography.body}"
    rounded: "{rounded.lg}"
    padding: "6px 8px"
  tooltip:
    backgroundColor: "{colors.foreground}"
    textColor: "{colors.background}"
    typography: "{typography.body}"
    rounded: "{rounded.md}"
    padding: "6px 12px"
  kbd:
    backgroundColor: "{colors.secondary}"
    textColor: "{colors.muted-foreground}"
    typography: "{typography.kbd}"
    rounded: "{rounded.xs}"
    padding: "0 4px"
    height: "20px"
  empty-media-icon:
    backgroundColor: "{colors.secondary}"
    textColor: "{colors.foreground}"
    rounded: "{rounded.md}"
    size: "32px"
  map-node:
    backgroundColor: "{colors.background}"
    textColor: "{colors.foreground}"
    typography: "{typography.label}"
    rounded: "{rounded.md}"
    padding: "0 8px"
    height: "32px"
  map-node-external:
    backgroundColor: "{colors.secondary}"
    textColor: "{colors.foreground}"
    typography: "{typography.label}"
    rounded: "{rounded.md}"
    padding: "0 8px"
    height: "32px"
  map-node-external-hover:
    backgroundColor: "{colors.graph-external-hover}"
  map-group:
    backgroundColor: "{colors.graph-group}"
    rounded: "{rounded.lg}"
    padding: "32px 12px 12px"
  map-group-tab:
    backgroundColor: "{colors.secondary}"
    textColor: "{colors.foreground}"
    typography: "{typography.label}"
    height: "24px"
  map-edge-count:
    backgroundColor: "{colors.card}"
    textColor: "{colors.foreground}"
    typography: "{typography.edge-count}"
    rounded: "{rounded.sm}"
    padding: "2px 5px"
    height: "22px"
  excerpt:
    backgroundColor: "{colors.secondary}"
    textColor: "{colors.foreground}"
    typography: "{typography.mono}"
    rounded: "{rounded.lg}"
---

# Design System: MAGE

## Overview

**Creative North Star: "The Instrument Panel"**

MAGE is a working instrument, not a dashboard. The shell is classic shadcn in black and white: the
**Mira** style on the **neutral** base, zero chroma everywhere, organised the way Orca is: edge to edge,
a full-height sidebar, a code map that takes the whole work area, and the selected node's details in a card that floats over it. The
finish bar is Linear and ChatGPT. The engineer keeps it open beside their editor for hours, so the
density is Mira's own: controls and rows at 12px, nothing decorative, nothing that competes with the
code map (and, from Phase 5A, the model), which are the only reasons the screen exists.

The signature is **the imprint**: the one quiet line in the header strip that says what the code map
shows, whether it is current and what it missed (`8 modules · 3 files could not be fully parsed`,
`Updating…`). It changes its words while the map updates, and nothing else on screen speaks for the
map, and, since Phase 5A, for the model drawn on it. Models are **layers on that one canvas**, not a
second pane (design §22.1): the header's "…" menu turns Code and the Structural model on or off, a
component is an outline round the modules it holds, and the spotlight is a selection that lights its
counterpart on the same canvas and dims the rest. There is no seam between two panes.

Rejected on purpose: the dashboard-of-cards default and the neon "AI tool" look.

**Key Characteristics:**
- Zero-chroma neutrals; white ground in light, near-black (never pure black) in dark.
- The sidebar sits one surface step off the work area; borders are hairlines.
- Colour appears only for state: the shell alerts, and run and repository status glyphs.
- Geist at 12px for UI, Geist Mono for code: paths, qualified names, line numbers, ids and hashes. A
  count is never code: wherever it is (a zoom, a menu, the meta line, a node, the tooltip, the details
  card, the sidebar, a dialog) it is Geist with tabular figures.
- Flat at rest; only overlays cast shadows.
- Opaque, 2px, ≥3:1 focus rings in both themes.
- Light and dark are both first-class; the theme follows the OS with a remembered override.

## Colors

A grey scale with no hue at all, plus three state colours held in reserve.

### Primary
- **Ink** (`primary`; dark `primary-dark`): the one solid fill. The wordmark tile, the enabled
  primary button, the active tab underline (`foreground`). In dark it inverts to a pale grey slab with
  dark text.

### Neutral
- **Paper** (`background`) / **Night** (`background-dark`): the work area: the map, the header strip. Night is `oklch(0.145 0 0)`, never `#000`.
- **Shelf** (`sidebar`, `sidebar-dark`): one surface step off the ground. Used by the sidebar
  only, so the chrome frames the work area without a shadow.
- **Card** (`card`, `card-dark`): the alert surface. The page surface in light, one step lighter than
  Night (the Shelf value) in dark.
- **Wash** (`secondary`, `secondary-dark`): shared by `--secondary`, `--muted` and `--accent`. Hover
  surfaces, the quiet secondary button, empty-state icon tiles, keycaps.
- **Graphite** (`muted-foreground`, `muted-foreground-dark`): secondary text: descriptions,
  "Not scanned yet", group labels, the Search row.
- **Hairline** (`border`, `border-dark`): every divider. Opaque grey in light,
  10% white alpha in dark (the input stroke is 15% in dark).
- **Focus Grey** (`ring`, `ring-dark`): `--ring` and `--sidebar-ring`, the same value in both themes.

### State (reserved)
- **Healthy** (`success`): a run that succeeded. Nothing says "all is well" on its own.
- **Amber** (`warning`): in progress or degraded.
- **Red** (`destructive`): failed, unreachable, or (later) a violation.

### Named Rules
**The Colour Is State Rule.** Hue appears only to report state: green healthy, amber in progress or
degraded, red failed. Nothing is coloured for emphasis, branding or kind. Every state colour pairs
with a label or glyph; an alert's glyph always sits next to its title.

**The Zero Chroma Rule.** Every neutral is `oklch(L 0 0)`. No tinted greys, no blue sidebar primary.

### Recorded departures from stock Mira on neutral
- Dark `--sidebar-primary` is `oklch(0.922 0 0)`, neutral, where stock Mira ships a blue.
- Light `--muted-foreground` is `oklch(0.54 0 0)`, not 0.556, so secondary text reaches 4.61:1 measured
  (4.64:1 computed) on `--muted` (WCAG AA).
- `--ring` and `--sidebar-ring` are `oklch(0.556 0 0)` in both themes (see Components, Focus).

## Typography

**Body Font:** Geist Variable (with sans-serif)
**Label/Mono Font:** Geist Mono Variable (with ui-monospace, monospace)

**Character:** One neutral grotesque at small sizes, with its mono sibling for code (a path, a name
in the source, a line number, an id or a hash). The pairing reads like a terminal that learned manners.

### Hierarchy
- **Wordmark** (600, 18px, tracking 0.025em): "MAGE" on the landing; the sidebar header uses the same
  weight and tracking at row size. There is no logo yet; the "M" tile is a placeholder mark.
- **Headline** (500, 16px, tight): the landing's empty-state title, the only 16px text in the app.
- **Title** (500, 14px, tight): empty-state titles in the panes, and the details card's head (the node's name).
- **Body** (400, 12px, line-height 1.625): everything else: rows, descriptions, breadcrumb, tooltips.
  Empty-state descriptions cap at `max-w-xs` / `max-w-sm`.
- **Label** (500, 12px): buttons, tab triggers, pane titles.
- **Kbd** (500, 10px): keycaps, in the sans face.
- **Mono** (400, 12px, tabular figures): code only: repository ids, versions and hashes, paths,
  qualified names, line numbers (a definition's span, the lines of an import), the engine's own detail
  text and a service's name in an alert. Never a count (below).

### Named Rules
**The Machine Text Rule.** If it is code, or an identifier a machine produced (a path, a qualified name,
a line number, an id, a hash, a service name, the engine's own detail text), it is Geist Mono. If a
person reads it as prose or a label, it is Geist. **A count is not code, anywhere** (the user's ruling,
2026-11-01, after ReUI's Flow blocks; round 2 of the code map made it hold everywhere): the zoom, the
counts in a menu or beside a filter, the meta line's module count, a node's module count, an edge's
count, the node tooltip's counts, the details card's section, row and import counts, the sidebar's
group count and status value (`412/5,310`, `Queued`) and a dialog's folder count are all
`font-sans tabular-nums`: Geist, with tabular figures so a column of them lines up. So is a time
(`indexed 14:02:11`), which is no code either. Mono is for code only, and a line number is code: a
definition's span (`12–48`) and the lines of an import (`lines 1, 5`) stay mono.

**The Mira Scale Rule.** Controls and rows are 12px (`text-xs/relaxed`). Do not scale the UI up to
14px body; size changes are reserved for titles.

## Layout

The shell is one row at full viewport height (`100svh`), edge to edge, no outer margin: the sidebar
(16rem) and the inset work area.

Inside the work area:
- **Header strip** (48px): sidebar toggle, a 16px vertical separator, the breadcrumb
  (`Repositories › mage-toolkit`; the repository name truncates first), the code map's quiet meta
  line, and page actions on the right (Derive models, a "…" menu; see "Workspace header" below). It is a container (`@container/header`), so what it holds fits itself to
  the strip, not to the window the sidebar takes room from.
- **Alerts** (only while something is wrong): the shell alerts, directly under the header strip, which
  keeps the title bar ("Shell alerts" below).
- **Code map:** the whole width of the work area, edge to edge from the strip's hairline to the
  bottom, with no strip above it and no column beside it. Its instruments are the pill at the bottom
  left and the minimap at the bottom right; what it floats are a notice or two at the top and the
  details card at the right. The models are layers drawn on this one canvas, never a second pane.
- **Details card:** floats over the right of the map while a node is selected (see "Details card").
  Nothing is reserved for it, and nothing shows when no node is selected.

Empty states in the code map are **top-anchored** at `36svh`, not centred, so a title sits where the
eye expects it whatever the pane's width.

Spacing is Tailwind's 4px grid: 4/6/8px inside controls, 8–12px horizontal padding on strips, 12px
between header items. The shell header is 48px.

### Responsive
- **≥1280px:** the full layout.
- **≥768px:** the details are a card over the map. Nothing about them is remembered: the card follows
  the URL's `node`.
- **<768px:** the details are a right sheet, 320px, with the card's head and body, and the sidebar
  becomes a sheet (18rem). The "Repositories" breadcrumb step hides wherever the
  header strip is under 42rem wide (a container query, so an open sidebar counts), the Derive models
  button gives up its word, and the meta line keeps the count and the status and clips its notes with an
  ellipsis.
- ⌘B collapses the sidebar to a 3rem icon rail at any desktop width. There is no shortcut for the
  details: they open with the selection and close with ✕, Escape or a click on the empty map.

### Named Rules
**The Hairline Rule.** Regions are divided by 1px hairlines and one surface step, never by gaps,
cards or shadows. Regions meet; what floats over the map (the details card, a notice) is an overlay,
and casts the overlay shadow.

## Elevation & Depth

Flat. Depth in the shell comes from one surface step (Shelf against Paper or Night) and hairlines.
Shadows belong to overlays only: menus (`shadow-md` with a 1px `foreground/10%` ring) and sheets
(`shadow-lg`). Dialogs and the command palette sit on the scrim with only the 1px `foreground/10%`
ring and no shadow. Tooltips are an inverted solid (foreground fill, background text) with no
shadow.

### Shadow Vocabulary
- **Menu** (Tailwind `shadow-md` + `ring-1 ring-foreground/10`): dropdowns and the theme menu.
- **Sheet** (Tailwind `shadow-lg`): the details sheet (under 768px) and the sidebar sheet below its breakpoint.
- **Floating** (Tailwind `shadow-md` + `ring-1 ring-foreground/10`, the Menu entry): a card that floats
  over the code map (the details card, the truncation notice). It lifts off the sheet, so it casts the
  overlay shadow. The pill does not: it sits in place.

### Named Rules
**The One Scrim Rule.** Every modal overlay (Dialog, Sheet, the command palette) dims the app with
the same scrim, `bg-black/50`, and no backdrop blur. This is a vendored design-system change,
applied in `dialog.tsx`, `alert-dialog.tsx` and `sheet.tsx`; keep it when re-pulling any of them.

**The Overlays Only Rule.** Nothing in the shell casts a shadow at rest. If it is part of the layout,
it is flat.

## Shapes

Gently rounded controls on a square shell. The base radius is 10px (`--radius: 0.625rem`): buttons,
inputs, tooltips and empty-state icon tiles use 8px; menus and the landing's shortcut sheet use 10px;
dialogs and the command palette 14px; keycaps 2px. The shell itself (sidebar, map, strips) has no radius at all: it runs edge to edge and meets at hairlines. A resize handle's grip is a 4×24px
pill that appears only on hover, drag or focus.

## Components

### Buttons
Quiet, compact, monochrome.
- **Shape:** 8px radius, 28px tall at the default size (24px `sm`, 20px `xs`; icon buttons 28/24/20px).
- **Primary:** Ink fill, light text, label type. Hover drops to 80% fill; press nudges 1px down.
- **Secondary:** Wash fill, Ink text; hover mixes in 5% foreground.
- **Outline:** a hairline border on a transparent ground (`dark:bg-input/30`); hover takes the input
  tint. The workspace header's buttons are outline (`Derive models` at `sm`, "…" at `icon-sm`), as
  ReUI's "Add step" and "…" are (round 2, 2026-11-01).
- **Ghost:** transparent; hover takes Wash (50% Wash in dark). Used for the pill's buttons, close and
  theme buttons.
- **Toggle:** a ghost-like cell that is `bg-muted` while pressed (shadcn `Toggle` and `ToggleGroup`,
  `aria-pressed`): the canvas pill's `Select` and `Pan` and its lock.
- **Focus:** see Focus below.

### Unavailable actions (signature)
A visible action that is not usable yet (Derive models, while a scan or a derive runs or before the
index is ready) renders through
`UnavailableAction`: the **secondary** surface with **Graphite** text and a not-allowed cursor; the
ghost variant stays transparent at rest and on hover, and the outline variant (the header's Derive
models) keeps its hairline and its resting surface and does not take the hover tint, in both themes. It stays focusable
(`focusableWhenDisabled`), its reason shows in a tooltip on hover and focus, and the same reason is tied
to the button with `aria-describedby`. It never renders as a 50%-opacity primary.

### Focus
Opaque grey, 2px, everywhere except a resize handle, which is 1px (see the Phase 5A note). Buttons, inputs and sidebar rows use `ring-2 ring-ring` (or
`ring-sidebar-ring`) with no alpha modifier. The value
(`oklch(0.556 0 0)`) holds ≥3:1 against both grounds (WCAG 2.2 1.4.11). A unit guard
(`src/test/focusRing.test.ts`) fails on any `ring-ring/NN`, `ring-sidebar-ring/NN` or
`ring-destructive/NN` in a component, so a re-pulled shadcn component must be normalised before it
ships.

`aria-invalid` rings are a solid `ring-destructive`. They mark an error, not focus, so they are
deliberately not the focus grey and carry no alpha.

### Sidebar
- **Header:** the "M" tile (24px, 8px radius, Ink in light, pale grey in dark) and the MAGE wordmark,
  over a hairline. The strip is 48px with its hairline, the shell header's height, so the two
  hairlines are one line in the browser and on desktop.
- **Search:** a plain borderless ghost row in Graphite, after Orca's. The ⌘K keycaps are always in the
  DOM (hidden from assistive technology; the row carries `aria-keyshortcuts`) but show only while the
  row is hovered or has focus; opens the palette.
- **Repositories group:** a muted group label with a count in Geist tabular figures, a live ghost add action (tooltip and
  label "Add repository") and the repository rows ("Repository list" below), or the line
  "No repositories yet".
- **Footer:** pinned below the scrolling repository list, over a hairline, holding two small ghost
  icon buttons (24px): Settings (a placeholder that does nothing yet; tooltip "Settings", and a
  screen-reader-only description, "Coming soon", says it does nothing) and a sun/moon toggle that shows the current theme and flips between light and dark
  ("Switch to dark theme" / "Switch to light theme"). "System" is chosen from the command palette.
  The two stack in the icon rail.
- **Rows:** 32px, 8px padding, 12px text, 16px lucide icons; hover takes the sidebar accent.
- **Icon rail:** 3rem, rows become 32px squares with tooltips.

### Repository list
One 32px row per repository in the sidebar's Repositories group, ordered by name without regard to
letter case. Leading, a 16px status glyph; then the name in Geist, truncating with an ellipsis; at the
right edge a Graphite value in Geist tabular figures (none while the repository is ready). The row is a link to `/repos/<id>` (`isActive` on its route). Phase 3
added no tokens.
- **Status** precedence: an active run (queued or scanning) first; then the latest observation's
  error, which is the latest knowledge of the folder (a failed scan and a failed automatic update both
  leave one, and it wins over an older cancelled or interrupted run); then a cancelled or interrupted
  run; otherwise ready, which the watcher keeps current: Queued (clock, Graphite, "Queued"),
  Scanning (spinner, amber, n/m of the running step's files, compact above 9,999: `12K/48K`, or
  "Scanning" while the total is unknown), Ready (neutral folder glyph, and **no word**: a ready row is its name only), Failed (red alert
  glyph; `Missing`, `Unreadable` or `Failed` for a folder that is missing, unreadable or hit an
  internal error, while the last good map stays shown), Not scanned yet (plain folder, Graphite,
  "Not scanned"), Cancelled (Graphite slashed circle) and Interrupted (amber bolt-off glyph).
- **No version text anywhere (ADR 0022).** A row names no branch, commit, content hash or `*`; the
  status word is the value. There is no git glyph: every row wears the plain folder.
- **Ready is neutral and silent on purpose.** It is the resting state of most rows for hours, and a
  column of green ticks, or of the word "Ready", would spend the state colour and the reader's attention
  on nothing (the user, 2026-11-01). Colour and words mark what moves or needs attention.
- **Colour never carries the state alone.** Amber measures 2.63:1 on Shelf in light, under the 3:1
  non-text minimum, so every amber glyph sits beside visible text that states the state (the n/m
  count, "Interrupted", "Missing", "Scanning"). The row's accessible name carries the word too:
  `mage-toolkit` (ready: the name alone), `mage-monorepo, Scanning, 412 of 5,310 files`, `legacy, Folder missing,
  showing the last good version`. The value is `aria-hidden`
  and spinners in rows are `aria-hidden`, so a list of them is not a list of live regions.
- **Tooltip** (right, hover and focus, expanded and rail): name, full path (mono, breaks anywhere), the
  status line (none when ready; `Folder missing · showing the last good version`) with the reason a scan
  failed under it, as the engine wrote it (breaks anywhere), what the scan skipped (by kind), the
  large-folder notice over 100,000 files, and `Live updates limited` when the engine says
  so. Its glyph inherits the tooltip's inverted text colour.
- **The row menu.** The row's "More for <name>" action (an ellipsis) opens a menu: `Rescan` (while no
  scan is under way) or `Stop scan` (while one is), each with a 16px glyph, a separator, then the one
  destructive item, "Remove repository". The palette's `Stop scan` does the same; a failure is said in the
  shell's alerts ("Shell alerts"), because the menu has closed.
- **The right edge is shared.** The row's "More for <name>" action replaces the value while it shows: on hover, focus inside
  or an open menu. At rest it is invisible but still in the tab order. Below 768px there is no hover,
  so in the sheet the action is always visible and the value sits to its left.
- **States:** three `SidebarMenuSkeleton` rows while loading (`aria-busy`); "Could not load
  repositories" with a "Try again" link button; "No repositories yet". In the icon rail rows are 32px
  squares showing the glyph only, and the value and action hide.
- A row never reorders when its status changes; the list updates from the event stream, never by polling.
- **Quiet updates.** An automatic update (`repository.tree_changed`) changes the row in place: no
  run, and nothing in the live region.

### Add repository dialog
A `Dialog` 32rem wide (the viewport less a 16px gutter at 390px) on the One Scrim, the same 1px ring and
14px radius as the palette. It browses folders the way a file panel does; there is no path field. Any
folder the engine can read can be added and git is optional. It opens on the engine's start folder
(the home folder unless the engine is told otherwise), and the path bar can climb to `/`.
- **Parts:** title and one sentence ("Choose a folder with code. MAGE reads it in place and never changes
  it."); a path bar (a ghost "Parent folder" icon button, one outline button per place the engine
  offers, a mono breadcrumb from `/`, a spinner while the next folder loads, an outline "Repository"
  badge when git says the current folder is one); a framed `Command` list (a filter field and 18rem of
  folders, `min(18rem, 45svh)` on a phone); a caption in Geist with tabular figures ("12 folders · hidden folders not shown");
  the inline problem slot; and the footer: [Choose folder… on desktop], the candidate line, Cancel, Add.
- **One selection rule:** the candidate is always the current folder, the one the breadcrumb ends on.
  Opening a row moves into it. Add is enabled on any folder once its listing has arrived (a repository,
  a subfolder of one, a folder with no git); the git badge is information only, and the engine decides
  what it will take. Add is disabled while the next folder loads, when the folder could not be listed,
  while a request is out, and after the engine refused this folder for good ("MAGE cannot add this
  folder", a bare repository, already added) until the folder changes. The candidate line ("Adds
  <path>", or "Choose a folder to add." when there is none) is what Add's `aria-describedby` names;
  while a problem from Add itself shows (a refusal, or one that leaves Add enabled, such as an
  unreadable folder), the problem describes Add instead and the candidate line is hidden, so two long
  mono paths never stack. A refused pick from "Choose folder…" is about another folder: it shows
  beside the list, the list stays on the current folder, and the candidate line and Add's description
  keep saying `Adds <current folder>`. The line returns when the folder changes. Below `sm` the problem's action ("Open
  repository") takes its own line under the detail, in the detail's column, so the path keeps the full
  width of the dialog.
- **Rows:** a folder glyph (the folder-git glyph for a repository), the name, outline badges "Added"
  and "Repository" (kinds, not states: no colour), a chevron. Keeping previous rows while a folder
  loads, with `aria-busy`, avoids a skeleton flash; the filter clears on every move.
- **Path bar:** the filesystem root (`/`, or a Windows drive such as `C:\`) as the first crumb, so the
  bar can go up to the top; then an ellipsis menu that lists the hidden folders, and the last two
  folders (one below 640px). The root crumb has a padded hit area, since it is one character wide. The
  last crumb gives way from the start and its full path is its title. At the root the root crumb is the
  current page. The places (v1: "Home") are outline buttons, so they read as jumps and not as a crumb;
  they stay while the next folder loads or fails. A path of any length therefore overflows only
  through its last crumb, which truncates: the bar never widens the dialog (checked at 390px).
- **Inline problems** use the problem's own title (label weight) and detail (Graphite) in an outline
  `Item` with a destructive alert glyph and `role="alert"`, cleared when the folder changes. "MAGE
  cannot add this folder" shows the engine's one sentence (the filesystem root, MAGE's own data
  folder, or a folder inside it); a bare repository shows title and detail; an already added one
  offers "Open repository"; an unreadable folder adds the platform's permission advice; a problem the
  build has no case for (an older engine's included) shows the same title and detail, so nothing
  renders blank or as a raw `type`. Details never clamp; they wrap
  anywhere. A folder the engine will not list replaces the list with an empty state (lock glyph, the
  macOS privacy sentence on a Mac) offering "Try again" and "Parent folder" (the first place when the
  folder has no parent, and `/` when nothing was ever listed, so a missing start folder is not a dead
  end).
- **Keyboard:** opening focuses the filter; arrows move through rows, Enter opens one, ⌘↑ (Ctrl+↑)
  goes to the parent, ⌘Enter (Ctrl+Enter) presses Add, Escape closes and focus returns to what opened
  the dialog. After an add, focus goes to the workspace heading. The palette never stacks on it. Tab
  order: Up, places, crumbs, filter, problem actions, Choose folder…, Cancel, Add.
- **Footer:** the candidate line sits above the buttons. The buttons keep one order in the DOM, in
  Tab and on screen: Choose folder… at the left (desktop only), then Cancel, then Add at the right.
  On a phone they stack in that same order, so Add is at the bottom, within reach of the thumb. No CSS
  `order` is used, so Tab never walks them in a different order than they are drawn.

### Remove confirmation
An `AlertDialog` titled "Remove <name>?" with the sentence "MAGE forgets this repository and its run
history. The folder on disk is not touched." (plus "Its active run is cancelled." while a run is
active). Cancel is outline and takes initial focus; Remove is the destructive variant. While the
request runs both buttons are disabled, Remove reads "Removing…" and Escape does not close. A failure
shows the same inline problem as the add dialog, and "repository not found" counts as done. Afterwards,
if that repository's workspace is on screen the app goes home, and focus moves to the next row, else the
previous one, else the group's add action; Cancel returns focus to the row's menu trigger.

### Shell alerts
`ShellAlertsView` is a `<section aria-label="Alerts">` directly under the header strip, rendered only
while at least one alert shows (nothing is drawn, and no landmark exists, while all is well). The
shell does not place it: it fills a slot that `ShellHeader` exposes (`BelowHeaderProvider`) and every
page's strip draws it, so the strip keeps the title bar (the desktop window's controls and drag
region) and the alert's glyph and title never sit under the traffic lights. The state behind the
alerts (`useShellAlerts`: the health query, the stream status the user was last told, the failures)
lives in the shell's frame and is called once, so a page change loses none of it: `Reconnecting…`
stays and the health check keeps its pace. The pages draw only the view (`ShellAlertsView`).
It is a column of shadcn `Alert`s with a hairline below, 6px apart, on the page surface. Each
alert is a 12px `Alert` (a 14px glyph beside a Label-weight title and a Graphite description) on the
`card` surface (the page surface in light, one step lighter in dark) with a hairline border; the
destructive ones take the destructive text colour and
glyph. Colour never carries it alone: every alert has a glyph and a title in words.

| Alert | Role | Title | Description |
|---|---|---|---|
| Engine starting (desktop only) | `status` | `Starting engine…` (an amber `Spinner`, still under reduced motion) | none |
| Engine failed (desktop only) | `alert` | `Engine not running` | the shell's reason (it ends in the console-log path, so it breaks anywhere), else `The engine stopped without saying why` |
| Health request failed | `alert` | `API unreachable` | `MAGE cannot reach the engine. It keeps trying; until then, what you see may be out of date.` |
| Health degraded | `alert` | `Degraded: <failing names>` (or `Degraded`) | one mono line per failing component, `<name>: <detail or "failing">` |
| Live updates reconnecting | `status` | `Reconnecting…` (amber `RefreshCwIcon`, turning only when motion is allowed) | `MAGE lost its live connection to the engine and is reconnecting. What you see may be out of date.` |
| Live updates stopped | `alert` | `Live updates stopped` | `MAGE cannot reach the engine's live updates. It keeps trying; until then, what you see may be out of date.` |
| Rescan or Stop scan failed | `alert`, dismissible | `Could not rescan <name>` / `Could not stop the scan of <name>` | the problem's detail, else `The engine did not answer. Try again in a moment.` |
| Copy path failed | `alert`, dismissible | `Could not copy the path of <name>` | `The clipboard did not accept it. Try again in a moment.` |

- **Precedence and flapping.** At most one engine alert (starting, failed, unreachable, degraded, in
  that order) and at most one live-updates alert, which is never shown beside a starting, failed or
  unreachable engine (one cause, one message). `Reconnecting…` is shown only once the stream has been
  reconnecting for a second (the store starts out reconnecting before the first connection, and a
  dropped connection usually returns within moments); `Live updates stopped` shows at once. A health
  request that failed keeps `API unreachable` on screen until one succeeds, through every retry, and
  nothing shows while the first health request is still pending. When a connected stream leaves
  `connected`, health is asked again at once, then every 2 s without retries, so a stale "healthy"
  never outlives the engine.
- **Action failures** are a Rescan or Stop scan the user chose from the sidebar row's menu, the
  header's "…" menu or the palette, or a Copy path chosen from the header's "…" menu, whose surface
  closed when they chose. Each stays until its `Dismiss` (a ghost icon button with a ✕, at
  the alert's top right) is pressed. A scan that was already under way when Rescan was chosen, and a run
  that had already finished when Stop scan was chosen, are not failures and show nothing.
- **Live region.** One visually hidden `aria-live="polite"` region, `role="status"` named `Run updates`,
  is mounted once in the shell. It announces a run queued, each step starting, each run finishing
  (`scan succeeded`, with no version), an automatic update that failed (`update failed, Folder
  missing`) and `Live updates resumed`, said only to a user who was told they were lost: the stream
  had been open, and the live-updates alert was drawn (an engine alert hides it, and the first
  connection of a page load follows a `reconnecting` that was never a loss). It never says that
  live updates stopped: the shell alert for that (`Reconnecting…` is a `status`, `Live updates
  stopped` an `alert`) is a live region of its own, and saying it twice would be heard twice, in the
  wrong words during a reconnect. It never announces `step.progress`
  ticks or a successful automatic update.

### Desktop title bar
The desktop window has no native title bar. The macOS traffic lights float over the top-left corner
(x 15-77, y 16-32, centred at y 24 on the 48px header strip; on desktop the sidebar header lines up
with it, hairline included, at y 47), and the sidebar header and shell header are the window's drag
regions (`data-tauri-drag-region="deep"`; their buttons stay clickable). Everything here is keyed on
`html[data-desktop]` (the `desktop:` Tailwind variant), so the browser looks as it did. Phase 2
added no colour, type, radius, shadow or motion tokens; the only new values are the inset spacings
below, all whole steps of the existing 4px scale.
- **Keep-out:** no control sits in the top-left 88 x 48px (`TRAFFIC_LIGHT_KEEP_OUT`).
- **Open sidebar:** the header's content starts at 88px (`desktop:pl-22`), after the lights.
- **Icon rail:** the rail is narrower than the lights, so its wordmark tile is hidden and the shell
  header's toggle moves right of them (`desktop:pl-12` on the header, which sits past the 48px
  rail). The rail's top 48px joins the header strip: it takes the page surface and covers the
  rail's right hairline, so neither a line nor a surface change runs under the lights, and the
  rail's resize handle starts below the title bar (`desktop:top-12`). "Go to home" in the palette
  still reaches the landing page.
- **Sheet (under 768px):** the shell header's toggle moves right of the lights
  (`desktop:pl-24`), as does the sheet's wordmark.
- `e2e/desktop-chrome.spec.ts` checks this in Chromium, WebKit (the engine behind the macOS
  webview) and Firefox, from `e2e/playwright.config.ts`.

### Workspace header
The strip over the code map (`WorkspaceHeader`, ADR 0024): the breadcrumb, a meta line, and on the
right Derive models and a "…" menu. It names no version, branch or commit (ADR 0022). Both buttons are
the **outline** variant (`sm` and `icon-sm`), like ReUI's "Add step" and "…" (round 2, 2026-11-01).

- **Breadcrumb:** `Repositories › <name>`. It shrinks far faster than the meta line and clips, so
  nothing of the strip is drawn under another; the name truncates first (ellipsis, a `title` with the
  whole), but keeps at least 5rem. `Repositories` hides where the strip is under 42rem wide.
- **The meta line** is one line of 12px Graphite that ends in an ellipsis where the strip is short, so
  its notes go first and the count and the status last. Its pieces are separated by an `aria-hidden`
  dot, numbers are Geist with tabular figures (`font-sans tabular-nums`), and each piece is there only when it applies, in this order:
  1. **An index that failed** (with an earlier map on screen): a destructive `CircleAlertIcon` and
     `The code map could not be updated` (a short word, `Update failed`, where the strip is under 42rem;
     the sentence stays for assistive technology), a tooltip with the engine's detail and the previous
     version, and an outline `xs` `Rescan` (`Starting…` while it is asked; tooltip `Scan the folder
     again and retry the index`).
  2. **The scan error** (the folder is missing or unreadable, and the last good version shows): a
     destructive glyph and the short word (`Missing`, `Unreadable`, `Failed`), `aria-hidden`, with the
     full words (`folder missing, showing the last good version`) for assistive technology and in the
     tooltip, which gives the engine's reason under them. The word never gives way: at 390px it is
     the only status on screen.
  3. **`Updating…`**, led by an amber `Spinner` that turns only when motion is allowed; its tooltip is
     `previous version, indexed 14:02:11` and the tree id, so the map never claims to be current.
  4. **`Resetting layout…`**, while the user's own `Reset layout` is under way: a `Spinner` in Graphite
     (not amber: the map is not out of date, it is being laid out again) that turns only when motion
     is allowed, then the words. No tooltip (it would only repeat them). Both are `aria-hidden`: a
     visually hidden polite `status` beside the line says `Resetting layout…` once, and is empty the
     rest of the time (it is in the page before it has anything to say, so the news is heard).
  5. **`Derive failed`** (Phase 5A): a red `CircleAlertIcon` and the words in the foreground, when the
     latest run is a derive that failed after the model on screen was derived (or there is no model).
     It leads the line after the statuses above, so a strip too narrow for the line, which is cut from
     its end, keeps it, and it opens that run's record in the details card, where the engine's own
     words say why. It replaces `derived <time> ago`.
  6. **`<n> modules`**, tests included, `1 module` in the singular. Not shown until there is a map to
     count (not while it loads or indexes, not for a repository with no Python).
  7. **`Components`**, while the structural layer is drawn with a model: what the canvas is grouped by.
  8. **`Deriving…`**, led by an amber `Spinner` that turns only when motion is allowed, while a derive
     run is active. It opens the run's steps in the details card (tooltip `Show the steps of this
     run`).
  9. **`derived <time> ago`**, once the model has a record (`derived 3 minutes ago`, then
     `, on a previous version` when the model was derived from older code than the map shows; the time
     in Geist with tabular figures, aging with the clock). It opens the run's record in the card
     (tooltip `Show the record of this run`). When the model is stale it leads the line instead, right
     after `Derive failed` would, before the module count and `Components`: a strip too narrow for the
     line cuts it from its end, so it cuts counts and never the model's currency. A stale disclosure also
     leads with a muted `History` glyph (`aria-hidden`, 14px, Graphite), as `Derive failed` leads with
     its own, so at phone width, where the words are wider than the strip, the sign of staleness still
     shows; the words and the button's name (`derived 3 minutes ago, on a previous version`) are
     unchanged, and a current model has no glyph.
  10. **Notes**, each a quiet tooltip trigger: `<n> files could not be fully parsed` (what that costs),
     `<n> names in several source roots` (the names and their roots), `<n> skipped` (the skips by kind,
     then up to eight paths as stored, each led by its kind: `special file events.pipe`,
     `case collision Readme.md (collides with README.md)`, `submodule vendor/lib (a1b2c3d)`) and
     `Live updates limited` (plain words: a tooltip would only repeat them).
- **Folding.** Two or more notes fold into one trigger, `<n> notes`, whose tooltip lists each on its own
  line: always while an index failure or a scan error shows, and where the strip is under 64rem
  (`@5xl/header`). Both forms are then in the page, and the container query draws one; a single note
  never folds.
- **The line is no live region.** An automatic update is quiet; the shell's run region says what it
  already says. The one exception is the user's own `Reset layout`, said once by the hidden status
  beside the line (item 4).
- **There is no Search.** The code map's search was removed for now (the user, 2026-11-01): the
  button, the `/` key, the palette's `Search the code map`, `CodeMapSearch`, `useCodeMapSearch`,
  `searchHits` and the search pick's plumbing (`usePick`, the details card's marked definition) are
  gone, and the engine's search API stays. The sidebar's ⌘K palette is untouched. Git history has it.
- **Derive models** is a live outline button from Phase 5A: it starts a derive run, on demand, with no
  AI. It is the unavailable action (`UnavailableAction`: Graphite text, no hover change; the reason in
  a tooltip and `aria-describedby`) only for one of three reasons, the first that holds: `Models are
  being derived`, `Available once the scan finishes`, `Available once this repository is indexed`.
  A second derive that changes nothing publishes nothing (the model's revision stays).
- **"…"** is an outline `icon-sm` button named `More for <name>` (`More for <name>, filters on` while a
  filter hides something, `More for <name>, Code is off` while a layer that holds something is off, the
  reasons joined with commas, with a 6px ink dot at its top right, `aria-hidden`,
  `ring-2 ring-background`; a layer with nothing in it, such as a model that does not exist yet, never
  marks it, and the filters are the code layer's, so with the code off they are not blamed),
  opening a menu in ReUI's style (`w-72`, aligned to its end, small Graphite group labels, a glyph before
  every item, a check at the right of a checkbox or radio item, a hairline between groups). It has two
  groups:
  1. **`Canvas`** (`controls/CanvasOptions.tsx`): `Snap to grid` (`Grid2x2Icon`, a checkbox on
     `layoutStore.snapToGrid`, on by default, 16px to match the dot grid), `Reset layout`
     (`RotateCcwIcon`; unavailable until a map is on screen, and while a reset runs, when it says
     `Resetting layout…` with a 14px Graphite `Spinner` in place of its glyph; it asks the canvas
     through the store, `requestReset`), then, after a hairline, the **`Show` group** (below), and after a
     last hairline `Minimap` (`MapIcon`, a checkbox). Choosing a preference, a layer option, a level or
     a filter leaves the menu open; `Reset layout` closes it.
     **The Show group** (`controls/ShowMenu.tsx`, design §22.2, Phase 5A) lists the four layers of the
     map, each a row of glyph, name, count in Geist tabular figures, a tick that says whether the layer
     is shown, and a `›`: `Code` (`CodeXmlIcon`, `<n>` modules), `Structural model · Components`
     (`ComponentIcon`, components), `Behavioral models` (`WorkflowIcon`) and `Quantitative models`
     (`GaugeIcon`). The row is a submenu trigger that opens its submenu on hover, or on → and Enter
     (← and Escape close it and focus returns to the row); a layer with nothing in it
     (`Behavioral models 0`) is not a submenu trigger at all but a plain disabled item, with no `›`
     and no popup role, and a blank of the `›`'s size keeps its room so the counts and ticks stay in
     one column (the rows that wait for the saved view stay disabled triggers, with their `›`); a trigger cannot also be a checkbox, so the
     submenu's first item (`Show code`, `Show structural model`, …) turns the layer on or off, the
     two-step toggle the user accepted. The row's name carries what the tick and the number say and
     **begins with the words the row shows, its count included** (WCAG 2.5.3, Label in Name; axe's
     `label-content-name-mismatch`): `Code, 9 modules, shown`, `Code, 9 modules, not shown`,
     `Structural model · Components, 3 components, shown`. The row draws a space between its label and
     its count, so its text reads `Code 9`, not `Code9`. A layer with nothing in it is disabled with a
     `0` and named `Behavioral models, 0 models`: the menu keeps its shape. `Code ›` holds
     `Show code`, a `Level` group (`Modules`, `Packages` with `<n> folded`) and a `Filters` group (the
     three filters, each with the glyph its nodes wear on the map and its count; the group's
     description is `<n> import edges not drawn`), which left the top level; `Structural model ›`
     holds `Show structural model` and a `Grouped by` radio with `Components`. The submenus use the
     dropdown's own sub-content (`rounded-lg`, `shadow-md`, ring), nothing of ours.
     With nothing shown (the code off, no other layer on with something in it) the pane says
     `Nothing is shown` and `Choose what to show in the … menu.` in the shell's empty state (a title
     and a description, as the other empty states, which the supervisor accepted over one sentence),
     and the canvas is not mounted, so nothing is laid out, and the details have no map to describe:
     no card and no sheet while the code is off (a `?node=` link waits, and Show code answers it).
     A layer is empty only when it holds nothing at all: the code is empty for a map with no package
     and no module, not for one of packages alone (its count says `0 modules`). The palette has a
     command for each layer (`Hide code`, `Show structural model`, …); an empty layer's is disabled
     with its reason.
     Which layers are on is saved per repository in the view document's `layers` (written only when a
     layer is off).
  2. **The repository's own**, labelled with its name (Graphite, truncating; ReUI labels its id the
     same way): `Rescan` or `Stop scan`, and `Copy path` (the folder's path; a clipboard that refuses is
     said in the shell's alerts, `Could not copy the path of <name>`, since the menu has closed).
  The Canvas group is drawn while no map is on screen too (the layers at zero and disabled,
  `Reset layout` unavailable), so the menu keeps its shape. It is the same until the repository's
  saved view has been read (the pane shows its skeleton meanwhile, a moment): the layers (and so
  `Level` and the filters under `Code ›`) and `Reset layout` are disabled, because a change would
  write the view before the saved one is applied and the next save would overwrite it. `Snap to
  grid` and `Minimap` are app-wide preferences and stay on. The items carry no reason: the wait is
  as short as the read, and the skeleton beside them says it.
- **There is no details toggle**: the details card follows the selection ("Details card").

### Empty states
An optional 32px Wash icon tile, a 14px title, a 12px Graphite description. In the panes
they are top-anchored at `36svh`. The landing is the one centred empty state: the "M" tile
(40px), the wordmark, a 16px title, one sentence, the Add repository action and a four-row shortcut
sheet (bordered, 10px radius, hairline row dividers, keycaps right-aligned).

The landing says only what it knows. Until the engine has listed the repositories it shows the tile
and wordmark with skeleton lines where the title, sentence and action will be (no first-run copy, no
button whose style would then flip). With none, it leads with "Add a repository to get started" and a
primary action; with some, "Open a repository" and a secondary action, because the sidebar then holds
the main path. If the list cannot be loaded it says "Could not load repositories" with a "Try again"
link button.

### Code map states (Phase 4, built; Phase 4.5)
The code map pane is in exactly one state, derived in this order (`useCodeMap`): loading (skeleton,
`Loading the code map`), load failure (`Could not load the code map`, `Try again`), failed (the last
failure is for the current version), updating (the ready index is of an older version, or a tree
route answered `tree-not-indexed` after the ready tree moved on, never an error), ready or no Python
found, indexing, and no code map yet. With a node selected in the URL and no map to describe it, no card
opens: the pane says the state it is in (its own words). The first view
is opened within one global budget (`initialExpanded`, pure, run once per repository): every folder
down to its packages, then each lone package, breadth first. An opening is taken only if the
repository's own nodes the default view then shows (folders, packages and modules; test code is
hidden and outside packages are not counted, since they stand at the top whatever opens) stay at
or below 40 (`FIRST_VIEW_NODE_BUDGET = 40`); one that does not fit is skipped and the next is tried.
A lone package must also have at most 30 direct children (`FIRST_VIEW_MAX_CHILDREN = 30`). Every state
without a map is the shell's `Empty`, top-anchored
at `36svh` under the header strip, which shows only what is known (the module count once there is a map).
`Indexing…` turns an amber `Spinner` only when motion is allowed; `No code map yet` never turns
(nothing is moving), and says its reason (never scanned, the last scan failed, cancelled,
interrupted, folder missing or unreadable), and for a failed scan or a folder that cannot be read it
names the problem in a second line in Geist Mono, as the engine wrote it (a detail that only
restates the status word is left out). The failed states and `No code map yet` offer `Rescan`
(outline `sm`, tooltip `Scan the folder again and retry the index`, `Starting…` while pending).

**The edition line is gone** (Phase 4.5): its promise, that the map always says what it shows and how
it was made, lives in the header's meta line ("Workspace header"). A map that is updating says
`Updating…` there with the previous version in the tooltip, an index that failed leads with `The code
map could not be updated` and `Rescan`, and what the index could not parse is a note. It names no
branch, commit or version label. The line is not a live region; an index that fails is announced once
in the live region (`<repo>: code map could not be updated`) when an earlier map is on screen, and by
its scan alone when no map was ever made; a ready index never is.

**What the map leaves out** is not a strip either. What the level and the filters hide is the header's
"…" menu (its counts and the mark on its button); the cut at the node limit floats as a notice
(below); a layout that failed floats an alert above it.

### Details card (Phase 4.5)
The selected node (the URL's `node`) of the tree the map shows, described in a card that floats over
the map. It is the canvas's `details` slot, a React Flow `Panel` (`FloatingPanel`, ADR 0024), so a
reveal and the first fit keep nodes out from under it.

- **Size and place:** `top-right`, 384px wide (`w-96`, never more than the canvas less 32px), 16px in
  from the top, the right and the bottom, so it runs the canvas's height under the 48px strip. Radius
  14px (`rounded-xl`), `popover` surface, the Floating shadow and a 1px `foreground/10%` ring. There is
  no footer: nothing in it is edited.
- **Head** (44px, a hairline under it): the kind's glyph (16px, Graphite), the node's **name** as the
  card's `h2` (500, 14px, truncating, with the whole in a `title`), the kind word in a secondary
  `Badge`, and ✕ at the far end (`Close details`, ghost `icon-sm`, a tooltip). The card is an `<aside>`
  named by that heading; until the node has loaded the heading says `Details`.
- **Body:** one scroll (`FloatingPanelBody`). Sections, not tabs: one scroll, so a module's imports are below its definitions and nothing
  is hidden behind a tab. From the top, in 12px padding: the qualified name (`shop.cart`; left out for
  a top-level package or a loose script, whose qualified name is its name, which the head says) and the
  path in mono (`Copy path` ghost button), outline badges for `Test code` and the import cycle, the counts
  line (a module's own classes and functions; what the map counts below a package or a folder, in the
  same words as the canvas's tooltip: one function, `holdings`), a namespace-package or
  previous-version note, then sections under hairlines, each led by a label and a count in Geist with tabular figures: `Contents`
  (a package's or folder's children, 50 then `Show n more`), `Classes and functions` (a `Source` row,
  then the definitions in source order with methods indented 16px; each a `Collapsible` that opens its
  excerpt, several at once; a node whose file defines nothing has only its `Source` row, with no heading
  drawn over it and never `Classes and functions 0`; a package's own file is `Defined in
  __init__.py`, since its header counts everything below the package), `Imports` and `Imported by` (one
  two-line row per other end: qualified name, then its lines and a `Type only` badge), and for a package
  `Imports, with its modules` and `Imported by, with its modules` built from every edge of the payload,
  each row opening to the lines per module. A Contents row's name is `<name>, <n> modules, <kind>[, test
  code]` (`catalog, 3 modules, namespace package`): the name, then the count the row draws, so the
  accessible name starts with the visible words (WCAG 2.5.3), with a word break between them in the DOM,
  since a flex row draws no gap and a reader would join `catalog3`. Import rows say `, test code` in
  their names too, in a package's lists as in a module's. A row that changes the selection is a TanStack
  `Link` to `?node=`; it reveals the node on the map first.
- **A component, and `Not in the model`** (Phase 5A; `ComponentDetails.tsx`): the URL's `node` may be a
  model node, `model:component:<id>` or `model:unmapped`, which `cardSelectionOf` reads into a
  discriminated union (`code`, `component`, `unmapped`) in one place; the card takes the model as a
  prop (`ModelOut | null`) and fetches nothing for such a selection. The head is the component's
  glyph, its **label** as the `h2` (as the map names it) and a `Component` badge; `Not in the model`
  is its own name with the dashed-circle glyph and no badge. A selection the model does not hold says
  `Not in this model` with `Clear selection`, and the head says `Details`. The body, in 12px padding
  and from the top:
  - the purpose (`description`, 12px foreground), or `No purpose yet` in Graphite;
  - what realizes it: `Realized by 3 files · src/modules/catalog` (`1 file` when there is one; the
    count is the component's own files and its parts', as the engine counts them (`files`), and the
    folder is its rule's path in Geist Mono). With several rules it reads `Realized by 5 files · 2 rules`.
    It reads `Not realized in the code` in 500 weight when no code realizes it;
  - `Part of <component>`, a row that selects the parent (the label alone, or the component's id
    where another component has the same label). A module, a package and a folder say it too, in the
    code card's header: a module from the component's `modules` list, and a package or a plain folder
    from its `folders` list, as the engine computed them with `realize` (`ComponentFacts.idOf`, the
    canvas's own `Membership`, built once per model and map; the UI never matches a rule's path
    against a node's). Any folder-shaped node, a package or a plain folder (`py-flat`'s `my-tools`),
    whose path is one of a component's folder rules says `Realizes <component>` instead, the mirror of
    that component's `Realized by`, and the row selects it (a plain comparison, not membership):
    `catalog`, a namespace package at `src/modules/catalog`, says `Realizes catalog`, and nothing ever
    says `Part of` itself. Test code, a folder no component lists, a module no component lists and
    every card with no model say nothing: a module is never `Part of Not in the model`;
  - the labels as a two-row list, `Correspondence` and `Intent`, each an outline `Badge` in the
    engine's words set as a label (`Derived`, `Checked`; `Code-only`, `Declared`);
  - sections under hairlines, each omitted while empty: `Modules` (its own, by qualified name, each a
    `Link` that selects the module), `Parts` (the components it contains by label, each with its file
    count, its own and its parts' (the card counts files throughout, as its header does; only the map's
    outlines and names count modules), or `Not realized in the code`, selecting the part) and `Relations`. A relation is one row
    that opens: a 14px `ArrowRight` glyph and `ordering · 1 import` for one it depends on, an `ArrowLeft`
    and `api · 1 import` for one that depends on it (outgoing first, each by name), a chevron before
    it. The glyph is `aria-hidden` and the direction is also said in words nobody sees, after the visible
    text so the row's name begins with the words on the screen (WCAG 2.5.3): `ordering · 1 import,
    outgoing` or `api · 1 import, incoming`. Open, it lists every import
    site as `source → target · line 1` in mono (`lines 3, 7`). A type-only site carries a `Type only`
    outline badge, as an import row of a module does; a list has no dashes to draw it with as the map
    does, so the mark is a word, and a site that runs has none. A relation to a component the model
    does not hold has no row and is not counted. A relation with no import left on the shown tree says `no imports` and has
    nothing to open.
  - **A derive run** is the card's third subject (the meta line's `Deriving…` and `derived <time>
    ago` open it). The head is the `Boxes` glyph, `Derive models` as the title and the run's state
    as a `secondary` `Badge` (`destructive`, with a glyph, when it failed). The body, each part only
    when it has something to say: an `Alert` with the engine's own words when the run failed; `Steps`
    (a count, then a row a step: a 14px glyph, its label (`Pin the version`, `Find components`,
    `Check the model`, `Publish`) and its state as a word at the end, `Waiting` in Graphite, a
    spinner and amber for `Running`, red with a glyph for `Failed`; colour never carries it alone);
    and `Record` once the run has published (a two-column list in the product's words, all in Geist
    with tabular figures and no id anywhere: `Version` (`This version` when the run read the tree the
    map shows, `A previous version` otherwise), `Model` (`Structure`), `Depth` (`2 levels`), `Rules`
    (`version 2`), `Checker` (`version 3`), `Outcome` and `Finished`, then `No AI used` in
    Graphite). Only the run that made the model on screen has a
    record. Nothing is a card in a card. In the meta line a derive that failed after the model on
    screen was derived (or with none) reads `Derive failed`, a red `CircleAlert` and the words in the
    foreground, first in the line so a narrow strip that cuts the line from its end keeps it; it
    opens the run's record.
  - `Not in the model` shows its module count (`3 modules`) and, under `Modules`, each module of the
    model's `unmapped` list as a row that selects it.

  Escape and ✕ close these cards as they close a module's, and the sheet below 768px holds the same
  head and body.
- **Behaviour:**
  - It is open while a node the map draws is selected, and nothing is reserved for it before then: a
    code node while Code is shown, a component or `Not in the model` while the structural model is
    drawn (its layer on and a model to draw), with Code on or off (`selectionDrawn`). A selection that
    is not drawn opens nothing and clears nothing.
  - Opening it never moves focus: focus stays on the node, and the card is the next tab stop (the tab
    order is the tree, the card, the truncation notice's action, then the pill).
  - ✕, Escape and a click on the empty map clear the selection; ✕ and Escape give focus back to the
    node's item (to the map's one tab stop when the node is not drawn). **Escape closes the innermost
    open thing first: a tooltip, a menu, then the card.** From ✕ it closes the card at once (✕ closes
    it itself); from another control with a tooltip open, such as `Copy path`, the first press closes
    the tooltip and the second the card.
  - The card never hides the node it describes. When it opens, or the selection changes while it is
    open, the view pans the least that clears the node (with the same margin a focused node keeps), never
    zooming: along x, because the card says it is cleared sideways (`data-clears="x"`, read by the canvas;
    its height is not the rule), over 200ms. A node too wide for
    the room it leaves is shown from its start. A link that asks for a node to be centred
    centres it in the room the card leaves, in the same one move. Later redraws of the map never pan.
  - The minimap makes way while it is open and comes back with it; the header menu's choice for it is
    untouched.
- **Under 768px** there is no card: the same head and body are a right sheet (320px), open while a node
  is selected. ✕, Escape or a tap outside close it, clear the selection and return focus to the node.
  It is not offered when there is no map to describe a node.
- **Nothing is remembered:** no width, no open state; the URL is the only state.

Excerpts use the shadcn `code-block` (core registry, vendored without its syntax highlighter): Geist
Mono 12px on Wash, 10px radius (`rounded-lg`), no border, line numbers from the excerpt's first line, no hue, at
most 20rem tall with its own scroll (a focusable scroller, a named `region`). Above the code, the engine's own reason
in Graphite (`Showing the first 2,000 lines`, `Showing the first 256 KiB`); a file that changed
since the version, or a version that a newer one replaced (`tree-not-indexed`), is an outline
`Item` with `FileClockIcon`, not an error. States: a skeleton while loading, `Not in this version` (with `Clear selection`), `Could not load details`
(with `Try again`).

### Keycaps and tooltips
Keycaps are 20px Wash chips with 10px sans text, 2px radius; inside a tooltip they invert to
translucent background. Tooltips are an inverted solid, 8px radius, 12px text, with an arrow.

### Command palette
A Dialog over the One Scrim, 14px radius, a 1px `foreground/10%` ring and no shadow. It does not stack on another open modal, and
closing it returns focus to whatever opened it.
An open repository adds `Rescan repository` (while no scan is under way) and `Stop scan` (while one is)
to the Repository group, so the keyboard reaches what the sidebar row's menu offers.

### Resize handles
None is drawn now: the docked inspector's went with the inspector (Phase 4.5), and models are layers
on the one canvas (Phase 5A), so there is no seam between code map and model to drag. A handle, when
one returns, is a 1px hairline with a widened hit area. The grip (4×24px, 50% Graphite) appears only
on hover, drag or keyboard focus; hover tints the line `ring/60`, dragging makes it solid `ring`.
Keyboard focus shows a 1px ring.

### Graph vocabulary (built for the code map in Phase 4; the component lens and the dimmed state in Phase 5A)
The token set for the code map, decided in Task 2 with the surface briefs
`src-features-code-map-codemappane-tsx.md` and `src-features-workspace-inspector-tsx.md` (both since
superseded by `src-features-code-map-codemapcanvas-tsx.md`) and built in
Task 18a, shared by the models (Phases 5A–5B). The tokens are in `src/index.css` (under `:root` and
`.dark`; the colours are also registered in `@theme inline` as `--color-graph-*`, so `bg-graph-node`
and the like work), `graphTokens.test.ts` holds that every one exists in both themes and that none is
a hex value, and React Flow's own colours come from pointing its `--xy-*` variables at them (the
unsuffixed ones, which win over its colour-mode defaults). **Built:** the nodes, groups, edges, tree,
tooltip, zoom-dependent detail, the controls (the canvas pill, the header's menu, the minimap, the
notices, the keys of the tree), the header's meta line and the details card, and, from Phase 5A, the
structural model's states: component outlines (realized, unrealized), `Not in the model`, relation arrows
and the dimmed spotlight ("The model's own nodes" below). **Not built yet:** proposed and violation
(Phase 5B). Where the build differs from the surface briefs, the
build is the record: a group's tab is 24px high (the brief said 28) and its top padding 32px (36),
the node tooltip waits 400ms, the first view is budgeted and fitted as below, and the zoom reset's
pill's zoom is `Zoom: <pct>%` (Phase 4.5).

React Flow's stylesheet is imported into the `components` layer (`@import … layer(components)`), so
Tailwind utilities on its elements win over its rules. Its `group` node type is never used: React
Flow's stylesheet gives `.react-flow__node-group` a fill, a border and 10px of padding, so an open
package or folder is a `container` node.

**Rules that hold for every graph view:**
- Node kinds (package, module, folder, external, class, function, model component) are told apart by
  lucide glyph, label and surface, never by hue. Our own code is outlined (a hairline on Paper);
  outside packages are filled and unstroked (Wash). Glyphs: package `PackageIcon` (open
  `PackageOpenIcon`), module `FileCodeIcon`, script `FileTerminalIcon`, folder `FolderIcon` (open
  `FolderOpenIcon`), source root `FolderRootIcon`, third-party package `BlocksIcon`, standard
  library `LibraryIcon`, class `BracesIcon`, function and method `SquareFunctionIcon`, test code
  `FlaskConicalIcon`, import cycle `IterationCwIcon`.
- `contains` is nesting (group nodes), not lines. `imports` and `depends_on` are 1px right-angle
  paths with rounded corners and a small closed arrowhead at the imported end, as in ReUI's flow
  blocks; parallel edges take lanes apart. Code↔model links are never drawn;
  the spotlight shows them (Phase 5A).
- A node is a 32px row (the sidebar row's height and type): 8px padding, a 16px glyph, the name in
  label weight, trailing marks in one span (cycle glyph, test glyph, module count in Geist with tabular figures, a 24px chevron: 4px
  apart and 8px after the name), 8px radius. Width comes from the name and the marks (112–256px, from
  the DOM's own numbers: 7.5px a name character, 7.2px a count character), so the layout knows it
  before render and a name of 24 characters or fewer is never cut. A group (an
  open package or folder) is a hairline container with 10px radius and a Wash label tab.
- **Each state owns one visual channel**, so they combine without ambiguity: hover = one surface
  step (surface; a standard-library name also turns ink, for contrast); keyboard focus = a 2px Focus Grey **outline at a 2px offset** (outline); selected =
  a 2px ink ring touching the stroke, no shadow, and the node's edges in ink (box-shadow ring);
  in-cycle = the 1px stroke turns ink plus the `IterationCwIcon` (border and glyph, never a hue;
  the selection ring is drawn outside the stroke, so a selected in-cycle node shows both);
  contains-a-cycle = the glyph alone in Graphite; test code = a Graphite name plus the flask glyph;
  dimmed (Phase 5A, built) = the surface and the border at `--graph-dimmed` (30%) and the type glyph
  with them (an icon, at 30% opacity), the text untouched;
  unrealized (Phase 5A, built) = a dashed border, the border's style and no colour of its own (it
  shares the border with the in-cycle stroke, which is its colour); proposed (Phase 5B) = a dashed
  outline plus a "Proposed" badge, which will need a channel of its own, since dashed is spoken for;
  violation (Phase 5B) = a destructive ring plus a warning glyph and count.
- **Recorded departure:** canvas nodes take focus as an offset outline, not `ring-2 ring-ring`,
  because the ring channel carries selection there and a focused selected node must show both. The
  colour and width are the shell's (Focus Grey, 2px).
- An edge's count shows when it stands for two or more imports, in a small bordered badge, ReUI's (a 22px
  Card chip, a hairline border, 6px radius, padding 2px 5px, 12px medium Geist with tabular figures in
  ink: a count is not code, so it is Geist, not mono, like every count in the node, the tooltip and the
  card), centred on the path as ReUI centres its "1.2M rows" labels, on an opaque Card in both themes
  so a line never runs through a number (ReUI's dark badge is a 4.8% white wash). The selected node's
  edges keep the same ink: the badge has one style.
  Type-only edges are dashed (`5 5`, ReUI's `stroke-dasharray: 5`). Count labels, and the names of modules and outside
  packages, hide below 50% zoom (`NAMES_FROM_ZOOM`; a name at half size is 6px): one threshold, read
  by the label, the edge count and the first fit.
- **The model's own nodes (Phase 5A, built; ADR 0028).** A structural model is drawn on the code map's
  canvas as component outlines, by `CodeMapCanvas` from its `structural` and `layers` props. Everything
  here is zero chroma, like the rest of the vocabulary:
  - **A component that holds modules is an open outline**, always open: the model's border
    (`--graph-component-border`, 1px at 3:1 or more on the canvas and on the fill) on a fill
    (`--graph-component`, 4% black or 5% white, so nested outlines stack one step deeper each), with
    its name on a tab (`--graph-component-label`, an opaque surface) that is the handle that drags it.
    The glyph is `ComponentIcon`; the marks after the name are the code's (the cycle glyph, and the
    module count in Geist with tabular figures: `3`, drawn from `data-count`). The rows it holds are
    the code's own modules, white cards in their hairline, so what the model draws and what the code
    is stay two things. Its parts nest inside it.
  - **A component that holds nothing drawn** (Code off, or no module left by the filters or the
    level) is one row, the card in the model's border, with the same glyph and count. Code off draws
    each top-level component this way, and the relations are the only arrows.
  - **An unrealized component** (no code its rules own: `component.realized === false`, and
    nothing else, never its size or its member count) is **dashed**: the border's style, with no
    new colour, and `Not realized in the code` in Graphite after its name in place of a count. An
    unrealized outline that holds realized parts is dashed too. Its relations are still drawn, with
    the count the shown tree gives (0 when no import is left).
  - **`Not in the model`** holds the code no component lists. It is code, not model: a package group's
    hairline and fill, a dashed circle for a glyph, and the number of modules it holds. It is drawn
    while a filter leaves one of them.
  - **A relation is the import edge made heavy**: 2px in `--graph-relation` (9.2:1 on light, 8.9:1 on
    dark, against 3.95:1 and 4.08:1 for an import), an arrowhead twice an import's size, dashed `5 5`
    when every import behind it is type-only and when no import is left (a count of 0, which would
    otherwise read as a live dependency; same stroke and colour, matching the dashed unrealized
    component), and its count always shown, 0 and 1 included, since the count is its whole claim. The canvas
    assigns no stacking level of its own (an attempt to give the leaves one made Firefox lose a
    selection click after a package opened), so an edge may cross a component row's words until a
    z-order scheme lands (a bead follows). Its badge sits at the middle of the path, offset 8px sideways to the side
    its direction names (`side`, as the up lane's). **Beside a vertical run, it is clear of the line**:
    between two outlines a relation is as short as the 24px gap, where a centred badge hid the whole line
    and its head. **On a horizontal run it stays on the line** (a down relation that crosses sideways
    has its middle on the cross run, `api → catalog` when `catalog` is selected, and the 8px offset
    leaves the badge over that segment, as an import's count is over its own). The arrowheads are
    always clear, and the two relations of an opposing pair, whose middles are a lane apart, put their
    counts one on each side rather than one on the other.
  - **The spotlight** (selecting a component): everything that is not its code fades. Its code is the
    component, what it holds and the outlines round it; the edges with an end in its code stay. What
    fades is the surface and the border (`bg-…/(--graph-dimmed)`, `border-…/(--graph-dimmed)`, which
    mix the colour with nothing at 30%), the node's type glyph (`opacity-(--graph-dimmed)`: an icon,
    not text, so a card does not keep a bright icon in a faded surface) and an edge's line and
    arrowhead. **Text never fades**:
    names, counts and the words keep their colour classes, so what is not lit is still legible, and
    the ink on the canvas it fades toward is 19.79:1 (Graphite 5.06:1) in light and 18.96:1 (7.63:1)
    in dark. A cycle's ink border fades with the rest. No other selection lights anything.
  - **Keys:** an outline is always open, so Right goes in, to its first part or module (never
    opens or closes it), Left goes out to the outline that holds the node, and Enter selects.
  - **The module count:** a component shows the modules it holds, its own and its parts' (`catalog`, whose
    three modules are its parts', says 3). A package's own file, its `__init__.py`, is not counted
    among them: it counts as 1 module only when it is the component's only code (no module of its own
    or of a part), so a realized component never says 0. `shop`, with four modules and `__init__.py`s
    of its own, says 4; `extras`, with nothing but its `__init__.py`, says 1. A component no code
    realizes shows no count.
  - **Words:** a component's name leads with its kind: `Component catalog, 3 modules`; one whose only
    code is its `__init__.py` says `1 module`, never `0 modules`; an unrealized one says `Component
    legacy, not realized in the code`; the cycle follows (`…, in an import cycle`); and two components of
    one label are told apart by the component they sit in, last (`Component application, 1 module, in
    catalog`), or by the folder of their package when they are top-level. `Not in the model, 6 modules`.
- **Groupings.** What holds the nodes is the grouping: the code's packages and folders (`code`) or the
  model's components (`structural:components`). A node has a different place in each, so each
  grouping remembers its own layout, viewport and pins (the view document's `layouts`, "As built,
  coming back"). Turning the structural layer on or off draws the other grouping as it was left, or
  fits it on its first visit.
- **As built, edges:** an import that runs down the page is React Flow's smooth step (12px corners, a 20px
  run before the first turn, the cross run at the middle between the two nodes: ReUI flow-3's own) from the middle of the importer's bottom to the middle of the imported
  node's top. One whose target lies wholly above the importer (a cycle's way home) uses a second pair
  of handles on the facing sides (`up-out` on the importer's top, `up-in` on the target's bottom) and
  runs straight up in a 6px lane beside the middle, the two edges of a pair in opposite lanes (by id
  order). One between a package and what it holds still swings out to one side by half the wider node
  plus 24px, in right angles with the same rounded corners, so it passes outside both. Where an import
  meets a node its handle is drawn as a 6px dot, ReUI's: `primary` with a 1px `card` ring (a near-black
  dot ringed white in light, a light dot ringed dark in dark, which leaves a hairline gap where an
  arrowhead meets its dot), the same on the selected node's edges, on the middle of the node's top or
  bottom. The arrowhead is a 12-unit `ArrowClosed` (React Flow draws it in a 20-unit box scaled by the
  stroke width: about 3px long and 4.8px wide on a 1px stroke), in the edge's own colour. A handle nothing meets stays
  invisible, and none is ever interactive. An import running back up has no dot: its lane lies 6px
  off the middle of the node, so a dot there would miss it, and it ends in its arrow alone.
  Routing edges round the nodes they pass (ELK's orthogonal sections) is not built (`mtk-4az.28`). Outside packages stand at the foot of the map in one
  packed block of their own (ELK `rectpacking`, landscape, in the last layer), ordered left to right
  by where the nodes that import them stand; ELK is not asked to route their imports, the canvas
  still draws every one. The count rides on its
  edge's layer, above its line and below the nodes. The selected node's edges are drawn last and in
  ink. Edges are hidden from assistive technology, as are their counts.
- **As built, a node:** the count of a package or folder is drawn from `data-count` (a `::after`), not
  written as text, because visible text that the node's name does not contain fails Label in Name
  (WCAG 2.5.3). The disclosure is a 24px ghost button that takes no tab stop and is hidden from
  assistive technology: the keys of the tree do its job. A group's tab is 24px high, sits on Wash with a
  `rounded-br-sm` corner, and the group's body takes no pointer (a click on its empty room pans or
  deselects; only the tab selects, opens, closes and drags the group).
- **As built, the tree:** React Flow's node layer is `role="tree"` (only while it holds nodes: the role
  comes in the commit that draws them, decided by React Flow's own store, never a render before),
  each node
  a `treeitem` with `aria-level`, `aria-setsize`, `aria-posinset`, `aria-expanded` and `aria-selected`,
  and exactly one node on the tab order (the one that last had focus, else the selected one, else the
  first). Enter selects, opens what is closed and never closes; Space selects; a click selects, a click
  on the disclosure or a double click opens or closes. The rest of the keys are in "The controls, as
  built" below, and the help text the tree is described by names exactly the keys that work: `Tab
  enters the map and Shift+Tab leaves it. Arrow keys move between nodes, Right opens a package and
  Left closes it. Home and End go to the first and last node. Enter inspects a node and opens a
  closed package. Space selects a node. V and H switch the pointer between Select and Pan. Plus and
  minus zoom, F or Shift 1 fits the map, and Shift 0 zooms to 100%. Escape clears the selection.`
  The disclosure takes no focus and starts no pan (`nopan`, and a press is not a focus change).
  Opening or closing a package draws it as another element (a package and its group), so the node
  that was toggled takes focus back once it is drawn in its new state, whether a key or a pointer
  toggled it, but only if the focus was lost with the old element (it is on the page) or is still in
  the canvas. If the user has moved it elsewhere in the meantime (Tab, a click into the details card,
  focus that was never in the canvas), it stays there. What the toggle asked for is read from the
  store, and is forgotten when the layout fails, when focus leaves the canvas, and when the map drawn
  next does not show it.
- **As built, the pointer's modes, the lock and the grid (Phase 4.6, round 2):** the pill's `Select` (V)
  and `Pan` (H; ReUI's names, called `Hand` until 2026-11-01) say what a drag does, and are an app-wide preference (`layoutStore.canvasMode`, with
  the lock and snap, none of them in the repository's view document). **Select** is the Phase 4.5
  behaviour below: a click selects, a drag moves a node, and a drag over empty canvas pans. **Pan**
  pans wherever a drag starts, a node included; no node can be moved, a click on a node or on empty
  canvas selects nothing (so the details card does not open), and every node wears the grab hand
  (`cursor-grab`, `active:cursor-grabbing`, put on the node by `flowOf`, since React Flow gives a node
  that cannot be dragged or selected no cursor). Pan is a pointer mode: the keyboard tree still
  selects, opens and closes, and a package's disclosure and a double click still open it (a click on
  the disclosure opens or closes, a drag that starts on it pans: it loses `nopan` while Pan is on). A stored `hand` is not migrated: it is no mode now, so the saved
  preference falls back to Select.
  **The lock** (`LockKeyhole` closed while it is on and `LockKeyholeOpen` while it is off, named
  `Lock node positions` whichever it is: a toggle's name does not change with its state, `aria-pressed`
  says it) keeps node positions only: while it is on, no node can be dragged (a drag that starts on
  one pans), but selecting, panning and zooming work. **Snap to grid** (the header menu) makes a drag snap to the 16px
  dot grid: React Flow snaps the node's position on the map, and the drop still goes through
  `clampToFrame` and `moveNode`, so the pin is the snapped position in its group's frame. A node has no
  `draggable` of its own: the canvas decides, by mode and lock.
- **As built, dragging (Phase 4.5):** any node can be moved with the pointer; an open package or
  folder only by its tab (its body is room that pans), whose cursor is `cursor-grab`, and
  `active:cursor-grabbing` while pressed (React Flow's own grab cursor on the other nodes). A press
  that moves less than 4px is a click and selects; a drag never selects. The dragged node follows
  the pointer at once, with no motion (the 200ms move would leave it trailing), and on the drop it
  stays where it was left: pinned, clamped below its group's tab and inside its left padding, so a
  group only grows right and down to hold it. Its group grows to hold a node dropped past its edge,
  and what lies right of or below the group moves aside, in the usual motion. Dropped back, or
  anywhere that needs less room (Phase 4.6), the group shrinks back to fit, never below the size it
  had before the drag, and what it pushed aside comes back by as much: all of it, exactly, when the
  node is back where it started (with Snap to grid on, a node that started off the grid can come
  back only to the nearest grid point, so its group may stay up to half a grid step, 8px, larger;
  with Snap off the return is exact). The group fits its content again; what it pushed aside comes
  back only where nothing has moved since. A node the user has placed since stays where it was put,
  and if the rest cannot come back without crowding, they stay too: a gap, never an overlap. Three
  cases keep room for now (`mtk-tz1.7`): a package inside the group that was opened after the drag
  and is still open (the room comes back when it closes); a growth the map made since that it has no
  record of, such as a new module that landed past the group's edge; and two groups that pushed the
  same node, returned in the order they grew (in the reverse order, everything comes back). Nothing
  else moves: two nodes dropped on top of each other stay so. A pin survives filters, folding, the
  level, a new version and a restart; `Reset layout` (the header's "…", the palette; called Tidy
  layout until 2026-11-01) forgets every pin and lays the map out afresh. There is no keyboard
  dragging (the tree's arrow keys move between nodes); Reset is the keyboard's way back, but it
  resets placement rather than achieving it. **Known gap:** placing a node without dragging (WCAG
  2.1.1 / 2.5.7) is deferred to `mtk-bp2.45` (a "Move node" action); see PRODUCT.md › Accessibility.
  The disclosure never starts a drag (`nodrag`).
- **As built, coming back:** a repository's view (what is open, the filters, the layout's positions
  and memory, the pins and the viewport) lives in the code-map store, per repository, outside the
  canvas, and is saved in the engine as it changes (ADR 0025), so a map comes back as it was left
  after a reload or a restart as well as when the canvas is mounted again (a window resized across
  the sheet's breakpoint, say) or switched back to a repository. Until the saved view has been read
  the map is its skeleton, so the first layout starts from it and nothing jumps; the view goes back
  to where it was left (saved when a move ends, and after the first fit) instead of fitting again. A
  repository with nothing saved is fitted once, on its first layout. Each grouping (the code's, or
  the structural model's, "Groupings") keeps its own layout, viewport and pins: the view document's
  `layouts` holds the structural ones, and a view saved before groupings keeps its positions as the
  code grouping's. Turning the structural layer off and on again brings each map back as it was left.
- **As built, a layout that fails:** with no map drawn yet, the full state (`The code map could not be
  drawn` and the error's message). With a map on screen, the map stays whole and usable under a
  floating alert at the top of the canvas (a panel, `role="alert"`, a destructive `CircleAlertIcon`,
  `The code map could not be redrawn. The last map is still shown.`; what the worker said goes to the
  console), above the truncation notice when both show, so the user can close what caused it; it goes
  when a layout succeeds. A failure belongs to its repository and is never shown on another.
- **As built, the tooltip:** one shared tooltip (a Base UI handle, with the node as its payload) shows
  the kind word, the path in mono, what the node holds (zeros left out, `holdings`, as the details card's
  body says it) and `In an import cycle`,
  `Contains an import cycle` or `Test code`, to the right of the node, on hover and on keyboard focus,
  after 400ms (the shell's own tooltips have no delay; arrowing through the tree must not flash one per
  node).
- **No React Flow attribution.** The canvas draws no watermark (`proOptions.hideAttribution`; the
  user's call, 2026-10-31). In development React Flow logs one console note about that, which
  `quietReactFlowAttribution` (`src/shared/dev/`, installed in `main.tsx`) drops, and only that one
  line.
- Anything hidden or cut is stated where the user looks for it: what the level and the filters hide
  is the header menu's counts, with a mark on its button while a filter hides something (no banner);
  the cut at the node limit is a floating notice; and a map that is out of date says so in the
  header's meta line (the code map brief).
- **The controls, as built** (Task 18b, moved by Phase 4.5; the code map brief says where each sits):
  - **The header strip** (`WorkspaceHeader`, "Workspace header") carries the meta line and the "…"
    menu; the module count is the line's, in Geist with tabular figures (`8 modules`).
  - **The header's "…" menu, `Canvas` group** (`controls/CanvasOptions.tsx`; it was the pill's view menu,
    `ViewMenu` and `CanvasMenu`, until 2026-11-01; "Workspace header" says how it is laid out): `Snap
    to grid`, `Reset layout`, group `Level` (two radio items, `Modules` and `Packages`, with `<n> folded`
    at Packages), group `Show` (a checkbox each for `Test code` (off), `Third-party packages` and
    `Standard library` (on), the glyph its nodes wear and the count right-aligned from `filterCounts`;
    a filter that covers nothing stays, disabled, with `0`), and `Minimap` (a checkbox on
    `layoutStore.minimapOpen`, an app-wide preference, on by default). When the view drops edges a
    Graphite line says `<n> import edges not drawn`; it is the Show group's description
    (`aria-describedby`), because text in a menu that is no item is out of reach of the arrow keys. What
    the menu says is computed by `useViewHidden` from the repository's view, so it is the same whether or
    not a canvas is mounted. The mark on the header's button is on while a filter (never the level)
    hides a node.
  - **The truncation notice** (`controls/TruncationNotice.tsx`, only while the node limit cuts the map):
    a floating card (`Floating`, `role="status"`) at the top centre of the canvas, an amber
    `TriangleAlertIcon`, `Showing 1,500 of 2,340 nodes. Close packages or switch to Packages to see the
    rest.` with its numbers in Geist tabular figures, and at the Modules level a ghost `Show packages`
    button. What a filter or the level hides is not here: it is the header menu's.
  - **The canvas pill** (`controls/CanvasPill.tsx`, "Canvas controls"): bottom left, 15px in, over
    the canvas (a React Flow panel, so reveals and fits keep nodes clear of it), after ReUI's Flow
    blocks: `[Select Pan]` (a `ToggleGroup` named `Canvas mode`, one mode always on, each with its
    tooltip and key, `Select` `V` and `Pan` `H`), a hairline, `Zoom out`, `Zoom: <n>%` (ReUI's menu,
    below; the percentage is Geist with tabular figures), `Zoom in`, a hairline and the lock. It has
    no Fit button (ReUI's has none: fitting is the zoom menu's first item) and no "…": the view options
    are the header's. The legends in its tooltips are the tree's own keys. 200ms, none
    under reduced motion.
  - **Reset layout** lays the map out again from scratch (an empty `previous` and no memory), only when
    asked: from the header's "…" menu (a request in the store, `requestReset`, which the canvas answers
    once a map is drawn) or from the palette. A request made before the canvas has mounted is
    dropped, and so is one that waits for a map when the layout fails and leaves none, so a map that
    comes later is never reset by an old ask. The selected node, else the one that last had focus, else
    the one nearest the centre of the pane stays where it is on screen: the view pans by its
    displacement, and it never fits or zooms. Every node's wrapper moves in one 200ms motion
    (`transition-transform`, `ease-view`, the ease the view's pans use, a token; off under reduced
    motion). The menu closes at once, so the busy state is on the header's meta line
    (`Resetting layout…`, with a spinner that stops turning under reduced motion and keeps its words)
    and on the menu's item if it is opened again. It is one fact in the store (`resetting`, per
    repository): the canvas sets it when it takes the ask up (or the palette runs the command), and a
    layout that lands, fails or overtakes the reset, or the canvas going away, clears it, exactly once.
    A second ask while it runs does nothing, and the palette command is unavailable while it runs
    (`Resetting layout…` is its reason). The result replaces the repository's saved positions and
    memory. A layout that answers after it (an expand while it runs) ends the wait,
    and a reset that is superseded is dropped. It resets the grouping on screen: the other
    grouping's pins and layout stay.
  - **Palette commands** (group `Code map`, listed after View) exist only while a map is on screen:
    `Show packages only` or `Show modules`, `Show test code` or `Hide test code`, `Zoom to fit` (Shift 1)
    and `Zoom to 100%` (Shift 0), the other pointer mode (`Switch to Pan` with the `H` keycap while the
    pointer is Select, `Switch to Select` with `V` while it is Pan; the keys are shown, not bound), `Lock node positions`
    or `Unlock node positions`, `Turn snap to grid off` or `Turn snap to grid on`, and
    `Reset the code map layout` (not runnable while it runs). A title says what the command will do, so
    it changes with its state. The canvas registers them through `useContextualCommands`
    (`src/shared/commands/contextual.tsx`), and the shell lists them with its own (`useCommands`).
  - **Minimap** (React Flow `MiniMap`; ReUI's, measured from its Flow blocks, 2026-11-01): bottom
    right in React Flow's own 15px panel margin, 200 x 150 (React Flow draws its overview in a 4:3
    box unless it is given an inline size, so any other box is letterboxed; the size is classes).
    Flat: the card's ground (`bg-card`), no ring, border, radius or shadow. The mask (what the view
    leaves out) is `muted` at 70% (`[&_.react-flow__minimap-mask]:fill-muted/70`); a node is
    `muted-foreground` at 35% with a radius of 5 and no stroke, a group the same at 10% so what is
    inside it stays visible, and the selected node `foreground` (ReUI has no selection; ink is the
    map's). The colours are classes on the nodes (`nodeClassName`), no inline fill, and there are no
    minimap tokens. It is a decorative overview with no contrast to meet: the map itself carries the
    information, and ReUI's nodes sit well under the 3:1 an edge keeps, by the user's choice. Hidden in a canvas narrower than 48rem (`@max-[48rem]:hidden`, a container query),
    where the pill takes the corner's width. Pannable and zoomable, `Code map overview`, out of the
    tab order. Hidden from the header menu, and remembered; hidden too while the details card is
    open, which floats over the same corner. The header's `Minimap` item is a preference: it stays
    checked while a canvas under 48rem hides the minimap (it comes back when the canvas is wide
    again), and is not disabled. The pill takes the same 15px panel margin at the bottom left, so
    the pill's and the minimap's bottom edges are on one line (`code-map.spec.ts` holds it).
  - **The first view and Zoom to fit leave 72px clear at the bottom** (`FIT_OPTIONS`), for the pill
    (36px tall, 15px in), so the fitted map is not drawn under it. The minimap (150px tall, bottom right) is not
    cleared: a map that runs to that corner may sit under it, and the minimap can be hidden from the
    header menu. Checked on 2026-11-01 at 1440 x 900 and 1100 x 700, on `py-ddd`, `py-cycle` and the
    fully opened `py-src`: after `Zoom to fit`, no node lay under the minimap's box, so the padding
    stands.
  - **The first view is fitted to what the repository wrote** (`firstViewFit`): its folders, packages,
    modules and loose scripts, never its outside packages, which stand in a block at the foot that can
    still be wider than the repository's own nodes. A fit (this one and the zoom menu's `Zoom to fit`) opens at
    150% at most, so a small map fills the pane. It never goes below the zoom at which names are drawn
    (`NAMES_FROM_ZOOM`, 50%): a repository whose own nodes do not fit there opens at 50%, centred on
    them, and the outside packages are reached by panning and in the minimap. It happens once, on a
    repository's first layout; a saved viewport wins on a return. `Zoom to fit` (the zoom menu, the
    palette, Shift 1, `F`) still fits everything, outside packages included.
  - **Keys**, on the canvas's single key handler (capture phase: a node's tooltip stops Escape for
    itself), heard only while focus is on a node, never in a field or on a control, never with Ctrl,
    Meta or Alt: Up and Down (next and previous visible node, no wrap), Right (open a closed package or
    folder; on an open one, its first child), Left (close an open one; else its parent group), Home and
    End, Enter (select, and open what is closed, never close), Space (select), `V` (Select) and `H`
    (Pan), `+` or `=` and `-` (zoom), Shift 1 or `F` (Zoom to fit), Shift 0 (Zoom to 100%), Escape
    (clear the selection). Shift 1 and Shift 0 are found by their place on the keyboard
    (`event.code`: Shift 1 types `!` on a US layout), except that the character typed wins: where
    Shift 1 or Shift 0 types `+` or `=` (Swiss German and Swiss French, and `=` on German, Nordic
    and Turkish Q layouts), that key zooms in, and `Zoom to fit` and `Zoom to 100%` are the zoom
    menu's and the palette's (`-` zooms out whichever key types it). Like every other key here they
    are heard only while focus is on a node of the map, not anywhere on the canvas as ReUI's are
    (WCAG 2.1.4: no character-key shortcut that is always on); the zoom menu and the palette are the
    way for everyone else. A focused node outside the
    view is panned to, never zoomed to, clear of the panels laid over the canvas (a 12px margin: the 2px
    outline at a 2px offset and 8px).
  - **Focus is the tree's only inside the node layer**: a press on a control in React Flow's root (the
    pill, the minimap) keeps its focus while a layout runs.
- Layout and motion: an update that adds no visible node moves nothing; an added module never
  moves the nodes inside its group, and moves neighbours only when the group must grow (S6, S3).
  An expand moves the nodes beside the package by the sum of the growth: right-hand nodes along x,
  nodes below along y, nodes in both along both; nothing else moves, and the view does not chase
  it with a pan. Changed positions move in one 200ms ease-out motion whatever the distance;
  `Reset layout` recomputes a fresh layout only on demand; control-driven pans and zooms 200ms;
  nothing under reduced motion; nothing fades in, nothing animates on a first layout.

**Tokens** (values in `oklch`; `=` names an existing token the graph token points at). Contrast was
computed in Task 2 and **re-measured in the build** (below the table):

| Token | Light | Dark | Use |
|---|---|---|---|
| `--graph-canvas` | `= --background` (1) | `= --background` (0.145) | the canvas ground |
| `--graph-canvas-dot` | `oklch(0.87 0 0)` | `oklch(0.32 0 0)` | React Flow `Background` dots, 1px every 16px (a pan reference) |
| `--graph-node` | `= --card` (1) | `= --card` (0.205) | collapsed package, module, script |
| `--graph-node-border` | `= --border` (0.922) | `= --border` (white 10%) | the hairline of our own nodes |
| `--graph-node-hover` | `= --accent` (0.97) | `= --accent` (0.269) | hover, one surface step |
| `--graph-folder` | `transparent` | `transparent` | folder and source-root nodes and groups: stroke only |
| `--graph-external` | `= --secondary` (0.97) | `= --secondary` (0.269) | third-party and standard-library nodes, unstroked |
| `--graph-external-hover` | `oklch(0.94 0 0)` | `oklch(0.31 0 0)` | hover on an external, one step off Wash (1.09:1 / 1.15:1). Graphite on it is 4.24:1 in light, under 4.5:1, so a standard-library name turns `--foreground` on hover (16.60:1 light; dark Graphite would hold 5.07:1, and ink is used in both for one rule) |
| `--graph-stdlib-foreground` | `= --muted-foreground` | `= --muted-foreground` | standard-library names at rest (4.64:1 / 5.83:1 on Wash); `--foreground` on hover |
| `--graph-test-foreground` | `= --muted-foreground` | `= --muted-foreground` | test-code names (5.06:1 / 6.91:1 on a node) |
| `--graph-group` | `oklch(0 0 0 / 3%)` | `oklch(1 0 0 / 3%)` | an open package's fill; it stacks, so each level of nesting is one step deeper |
| `--graph-group-border` | `= --border` | `= --border` | group hairline |
| `--graph-group-label` | `= --secondary` | `= --secondary` | the group's label tab |
| `--graph-edge` | `oklch(0.6 0 0)` | `oklch(0.55 0 0)` | import edges and arrowheads: ≥3:1 on the canvas and on four nested group fills (light 3.95 → 3.04, dark 4.08 → 3.11) |
| `--graph-edge-active` | `= --foreground` | `= --foreground` | the selected node's edges (their count badges are always ink) |
| `--graph-cycle` | `= --foreground` | `= --foreground` | the in-cycle stroke and glyph |
| `--graph-selected` | `= --foreground` | `= --foreground` | the 2px selection ring |
| `--graph-focus` | `= --ring` | `= --ring` | the 2px focus outline (4.73:1 / 4.18:1 on the canvas) |
| `--graph-component` | `oklch(0 0 0 / 4%)` | `oklch(1 0 0 / 5%)` | a component outline's fill; it stacks, so a part inside a component is one step deeper |
| `--graph-component-border` | `oklch(0.6 0 0)` | `oklch(0.55 0 0)` | a component's boundary, 1px, solid or dashed (unrealized): 3.95:1 / 4.08:1 on the canvas and 3.61:1 / 3.72:1 on the fill |
| `--graph-component-label` | `oklch(0.965 0 0)` | `oklch(0.3 0 0)` | the opaque tab of an open component: ink 17.88:1 / 13.06:1, Graphite 4.57:1 / 5.26:1 on it |
| `--graph-relation` | `oklch(0.4 0 0)` | `oklch(0.75 0 0)` | a relation's 2px arrow and its head: 9.21:1 / 8.90:1 on the canvas |
| `--graph-dimmed` | `30%` | `30%` | what a dimmed surface, border and edge keep of their colour (a percentage, so `color-mix` can take it; also an opacity). Text is never dimmed |

There are no minimap tokens (the `--graph-minimap*` rows went on 2026-11-01): the minimap is ReUI's,
drawn from `card`, `muted` and `muted-foreground` (see the minimap above), and `graphTokens.test.ts`
holds that none is declared.

**Contrast measured in the build** (Task 18a, headless Chromium, the real pixels behind each label with
its text hidden, a label's background taken as the colour most of three points along it, against the
labels' own computed colours; `axe` reports no violation in either theme on the corpus layouts and on
a map of 1,500 nodes):

| Text | Light | Dark |
|---|---|---|
| Node names and test-code names, on a node, a group tab or a nested group | 4.62:1 | 5.86:1 |
| Module counts on a tab | 4.62:1 | 5.86:1 |
| Edge counts on their badge (ink on Card; Phase 4.7, re-measured in the build: `oklch(0.145 0 0)` on `oklch(1 0 0)`, `oklch(0.985 0 0)` on `oklch(0.205 0 0)`) | 19.80:1 | 17.18:1 |

The component tokens (Phase 5A) are held by `graphTokens.test.ts`, which computes each contrast from the
theme's own `oklch(L 0 0)` values (luminance L cubed; an alpha laid over the canvas in sRGB): ink and Graphite on
the label tab at 4.5:1 or more (17.88:1 and 4.57:1 light, 13.06:1 and 5.26:1 dark), and the border and the
relation at 3:1 or more on the canvas and on the fill (nested to two levels the border keeps 3.31:1 and 3.28:1). The
count and the words on a closed component's row sit on Card, like a module's. Component tokens are
zero chroma, as every neutral is.

The badge was Graphite on Card (5.06:1 and 6.91:1) until Phase 4.7, and ink only on the selected node's
edges; it is ink always now, as ReUI's is (`foreground` text).

**Against ReUI flow-3** (Phase 4.7, measured from reui.io's live DOM in both themes): the path (12px
corners, 20px first run, the cross run at the middle), the 12-unit arrowhead, the 6px `primary` dots
ringed in `card`, the dashed `5 5` and the count badge all match. **The line colour does not, on the
user's choice (2026-11-01):** ReUI draws its edges at lightness 0.80 (light) and 0.40 (dark), which
is under 3:1 on its canvas; ours stay `--graph-edge` at 3:1 or more on the canvas and the group
fills (the token row above). Dots stay only where an edge meets a node, also the user's choice: ReUI
draws one on every handle.

One layering was measured on the way. With the groups drawn over the counts (each nesting level
tints what is under it) the edge counts read 4.00:1 in light and 4.82:1 in dark. Counts now ride on
their edge's layer, above the group fills.

Layout constants that are not colours live with the code: node height 32px, width 112–256px from the
name and its marks (`nodes/nodeVocabulary.ts`; the words of an unrealized component come after that, 6.3px a character, so they never cut its name), group padding 32px top and 12px elsewhere and the 24px
gap between siblings (`layout/anchorLayout.ts`), the type-only dash `5 5`, the arrowhead a 12-unit marker on a 1px stroke (React Flow draws it in a 20-unit box scaled by the stroke width: about 3px long and 4.8px wide), the corner radius 12px and first run 20px (`importPath.ts`), the dot handles 6px, the up-edge lane 6px (`LANE`), the gap of a relation's count from its line (8px, `labelTransform`), the edge-count and name
threshold (both 50% zoom, `NAMES_FROM_ZOOM`), the node tooltip delay (400ms) and the first-view
budget (`FIRST_VIEW_NODE_BUDGET`, 40, with `FIRST_VIEW_MAX_CHILDREN`, 30).

### Named rules for the graph vocabulary
**The One Channel Rule.** Each node state owns one visual channel (surface, outline, ring, stroke,
glyph), so states combine without ambiguity. A new state takes a channel no other state uses.

**The Names Whole Rule.** A node's name of 24 characters or fewer is never cut: width comes from the
name and its marks before render (`nodeWidth`), and below the names zoom (50%) a module's name is
hidden whole, never drawn under 6px.

**The Edition Rule.** A map that is not the current one says so in the header's meta line (`Updating…`,
`previous version` in its tooltip); no map names a branch or a commit (ADR 0022).

**The One Count Rule.** What a node holds is said by one function (`holdings`: zeros left out, then
modules, classes, functions) on the canvas tooltip and the details card alike. A package's own
`__init__.py` is listed under `Defined in __init__.py`, so a section's count cannot be read as the
header's total.

### Canvas controls (Phase 4.5, built)
The pieces the code map's canvas is made of (`src/shared/ui/canvas/canvas-toolbar.tsx`,
`floating-panel.tsx`; the surface brief is `.impeccable/surfaces/src-features-code-map-codemapcanvas-tsx.md`).
Each is a React Flow `Panel`, so the canvas keeps nodes out from under it. All colour comes from
tokens, so light and dark are the same classes.

- **The pill** (`CanvasToolbar`): a `Card size="sm"` laid out as a row (`gap-0.5 p-1`, 16px margin
  from the corner) that is a Base UI `Toolbar`: `role="toolbar"`, arrow keys move between its
  controls, and it is one tab stop. Surface is `bg-card` with the `ring-foreground/10` hairline and
  no shadow.
  - Cells are ghost `icon` buttons (28px, 14px glyphs). The mode toggles and the lock are shadcn
    `Toggle`s of the same 28px and glyph size (pressed: `bg-muted`, `aria-pressed`). The zoom
    percentage is a ghost default-size button, `w-12`, Geist with tabular figures. Separators are
    16px hairlines with `mx-0.5`.
  - Every control has a name and a top tooltip that repeats it, with its shortcut in `Kbd`s
    (`aria-keyshortcuts` says it to assistive technology). A `busy` control shows a spinner,
    says `aria-busy` and ignores clicks.
  - Moves take 200ms, none under reduced motion.
- **Menus** open above the pill, `side="top" align="start"`. The pill holds one, the **zoom menu**,
  anchored to its own trigger, `w-48`, ReUI's: `Zoom to fit` (with `⇧1` at its end), a hairline,
  then `Zoom to <n>%` (50, 100 and 200 by default; `Zoom to 100%` carries `⇧0`). `Zoom to fit`
  is `FIT_OPTIONS` (at most 150%). The keys are plain muted text at the item's end, as ReUI draws them
  (shadcn's `DropdownMenuShortcut`, not `Kbd` chips, which are for tooltips and the palette), written by
  `shortcutText` from the same registered shortcut the key handler and the palette command use, so the
  text cannot drift from the key (`⇧1` on macOS, `Shift+1` elsewhere). The key text is `aria-hidden`
  and the item says it with `aria-keyshortcuts`, as the palette and the pill's buttons do, so the
  names are exactly `Zoom to fit` and `Zoom to 100%`. `ZoomControls` is shared and takes the two
  keys as props (`fitShortcut`, `actualShortcut`; the code map's pill passes `ZOOM_SHORTCUTS`): with
  none, an item shows no key, so the component never shows a key its host does not handle. Focus
  returns to the trigger when a menu closes. (The view menu,
  which was anchored to the whole pill, is the header's "…" now, and the vendored `anchor` change it
  needed is reverted: no vendored component differs from its source for the canvas's sake.)
- **The mark** (the header's "…" button): a 6px `bg-foreground` dot with a `ring-2 ring-background` at
  the trigger's top right, `aria-hidden`; the name says it in words (`More for <name>, filters on`).
  Ink, not a hue: hidden is not an error. It is on while a filter hides a node ("Graph vocabulary", the
  header menu).
- **The layers** are the header's "…" menu's `Show` group (Workspace header); the canvas has no
  control of its own for them. What it draws is what they say: Code alone is the code map; Code and
  Structural draw the model's outlines holding the code's modules; Structural alone draws each
  top-level component as one node; neither draws nothing, and the pane says so instead of mounting the
  canvas. A layer that is on with nothing to draw (no model yet) draws the code alone, in the code's
  grouping. The pill, the zoom menu, the keys and the palette are the same for every grouping.
- **The details card** (`FloatingPanel`): an `<aside>` named by its title, `w-96` (at most the
  canvas less 32px), 16px from the top, right and bottom, `rounded-xl bg-popover shadow-md ring-1
  ring-foreground/10` (Floating). A 44px head (`border-b`, `pl-3 pr-2`) holds the title, an `h2`
  that truncates and takes focus from code (`tabIndex={-1}`), and a ghost `icon-sm` close
  button named `Close details`. The body is the one scroll container (`overflow-y-auto`), so the
  head stays put. There is no footer and no tabs: sections share one scroll. Escape inside the card
  closes it; a menu open inside takes the key first.

**The One Scroll Rule.** A floating card has one scroll container, its body; the head and the card
never scroll.

### Notes for later phases (not owed now)
- The Frame-style node card (ReUI `frame`, `icon-tile`; about 240 x 88px against our 150 x 32px) was
  not taken (gate G6: our nodes stay), so neither item is installed, nor ReUI's `badge`. The
  NodeToolbar above a selected node was not built either (G4). Look again in Phase 5A, when there
  are model actions to offer.
- There is no seam: Phase 5A drew the models as layers on the code map's canvas (design §22.1), and the
  spotlight is the component lens on that canvas (see "Graph vocabulary"). The header's meta line stays
  the signature.
- On the landing, tighten the tile-to-wordmark gap to about 8px so the tile and wordmark read as one
  lockup.
- The sidebar footer holds a Settings placeholder button that does nothing yet (the user's choice,
  Phase 4.5); give it a destination when there is something to set.

## Do's and Don'ts

### Do:
- **Do** keep every neutral at zero chroma (`oklch(L 0 0)`), and the dark ground at
  `oklch(0.145 0 0)`.
- **Do** use colour only for state, and always pair it with a label or glyph.
- **Do** set controls and rows at 12px Geist, paths, hashes, line numbers and other code in Geist
  Mono, and every count in Geist with tabular figures.
- **Do** divide regions with 1px hairlines and one surface step; keep the shell edge to edge.
- **Do** use opaque `ring-2 ring-ring` focus rings; normalise any re-pulled shadcn component that
  ships `ring-ring/50`.
- **Do** render not-yet-available actions through `UnavailableAction`: secondary surface, Graphite
  text, focusable, with its reason in a tooltip and `aria-describedby`.
- **Do** dim behind every modal with `bg-black/50` and no blur.
- **Do** top-anchor the code map's empty states at `36svh`, not centred.
- **Do** honour `prefers-reduced-motion`; the base layer already collapses animations.
- **Do** tell graph node kinds apart by glyph, label and surface (outlined own code, filled outside
  packages), and give each node state its own channel.
- **Do** state anything the map hides, cuts or has not yet updated where the user looks for it: counts
  and a mark in the header menu, a notice for the node limit, the meta line for a map that is not current.

### Don't:
- **Don't** use pure black (`#000`) as the dark ground.
- **Don't** colour anything for emphasis, branding or node kind; no blue sidebar primary.
- **Don't** add alpha to a focus ring colour (`ring-ring/50`); the unit guard will fail.
- **Don't** show an unavailable action as a 50%-opacity primary.
- **Don't** put shadows on shell surfaces, or blur the backdrop behind an overlay.
- **Don't** build the dashboard-of-cards layout or the neon "AI tool" look.
- **Don't** treat the proposed and violation states as shipped: the code map's tokens, nodes, edges,
  tree, controls and meta line are built (Phase 4, 4.5), and the component outlines, relations and the
  dimmed spotlight with them (Phase 5A); proposed and violation land with Phase 5B.
- **Don't** dim text. The spotlight fades surfaces, borders and lines only (`--graph-dimmed`); a name,
  a count and the words keep their colour classes.
- **Don't** colour a component, or draw an unrealized one in anything but the border's dash, or use
  a member count or a group to say it.
- **Don't** let a group fill tint an edge count: counts ride on their edge's layer, above the group
  fills and below the nodes.
- **Don't** give a graph token a hex value or leave it out of a theme; `graphTokens.test.ts` fails on both.
