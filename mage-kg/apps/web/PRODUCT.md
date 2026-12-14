# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

The primary user is a software engineer who points MAGE at a folder of code they work on, usually a git repository. They read its
structure, derive engineering models from it, and, in later versions, use those models to govern the
coding agents that change it. They work at a desk with the app open beside their editor, often for long
sessions.

Demo audiences (talks, papers, reviews) see the same working screen. There is no separate demo mode.

## Product Purpose

MAGE (Model-based Agentic Software Engineering) keeps typed engineering models of a codebase linked to
the code, keeps them honest with executable checks, and uses them to govern coding agents. v1:
- adds local folders of code, read in place (git optional);
- indexes them into a code graph and shows it as a browsable map;
- runs **Derive models** as a tracked job (deterministic in v1, with no AI);
- shows the resulting model as a layer on the same canvas as the code map, with linked highlighting.

Success: an engineer can open a repository and understand its structure and its model as layers of one
canvas, without leaving the app, and trust that what they see matches the code at a known version.

## Positioning

Spec and agent tools are Markdown-centric. None of them renders typed models, obligations or
traceability edges, or shows which obligations govern the file or diff under review. MAGE's view is the
model and the code as layers of one canvas under one selection, pinned to the state of the code it was read from, with nothing hidden
or silently truncated.

## Operating Context

- Runs locally: the desktop app (Tauri) over a local engine on the developer's laptop. The same
  engine also opens in a browser through `mage ui`. Localhost only, protected by a per-launch
  token; no user accounts or login in v1.
- Repositories are local folders, read in place and never changed (git is optional, and a watcher keeps
  each one current). MAGE never writes to the user's working copy in v1.
- Long-term target: an Orca- or Kiro-class agentic development environment (agents in worktrees, runs,
  review), so the shell must grow without being rebuilt.

## Capabilities and Constraints

- Phase 1 delivered the app shell, and it stays empty until real data exists. Repositories, versions
  and runs arrived in Phase 3 and the code map in Phase 4 (packages, modules, imports, external
  packages, import cycles and live updates, with the details card's source excerpts). Derived
  structural models and linked highlighting arrived in Phase 5A: the model is a layer on the code
  map's canvas, chosen under `Show`, not a second pane. Structural checks with violations come in
  Phase 5B.
- Vocabulary: **repository**, **version** (what a repository's code is at a moment; the UI shows no
  branch, commit or hash for it), **code map**,
  **model**, **run** (a tracked job with steps), **details** (the card that floats over the map
  and describes the selected node).
- The code map's vocabulary (Phase 4; the words the UI uses, defined in the code map's surface
  brief):
  - **package** (a folder of Python modules; a **namespace package** has no `__init__.py`),
    **module** (one Python file; a loose one is a **script**), **folder** (a directory that is not a
    package; a **source root** such as `src/` is the folder module names are counted from);
  - **import** (one module naming another; an **import edge** on the map stands for all the imports
    between two nodes, with their count; a **type-only** import sits inside `if TYPE_CHECKING:`);
  - **external package**: a package from outside the repository, either the **standard library**
    or a **third-party package**. The map shows who imports it, not what it contains;
  - **cycle** (an **import cycle**: modules or packages that import each other round a loop;
    type-only imports never make one);
  - **test code** (modules and packages the map recognises as tests; hidden until shown, and the
    header's menu always says so);
  - **files that could not be fully parsed** (what the index missed, stated on the map when there
    are any);
  - **indexing** (MAGE reading the folder's Python into a map) and **updating** (a new map is being
    made while the previous one stays on screen, and the source excerpts read as
    updating until it arrives);
  - **the version a map shows**: nothing while the map is current, and "previous version" with the
    time it was indexed while it updates. The map never claims to be current when it is not.
- Every UI element comes from the shadcn/ui ecosystem (Base UI primitives). No custom CSS and no
  hand-built components where an ecosystem component exists.
- Light and dark themes are both first-class. The app follows the operating system's setting and
  remembers a manual override.
- Anything hidden, filtered or truncated is always stated on screen.

## Brand Commitments

- Name: **MAGE**, shown as a wordmark. There is no logo yet.
- Visual canon (user's binding choice): classic shadcn, black and white. The craft bar is set by Linear,
  ChatGPT and Orca, and the organisation follows Orca and Potpie. Shell layout: Orca-style edge to edge,
  with a full-height sidebar and the code map across the work area, the selected node's details in
  a card that floats over it. Problems with the
  engine show as alerts at the top of the work area, only while they last.
- shadcn style **Mira** on the **neutral** base colour. Typeface **Geist** with **Geist Mono**.

## Evidence on Hand

- Real repositories, versions and scan runs exist: a repository is added from any folder the engine
  can read, scanned in place, kept current by a watcher without a run, and listed in the sidebar
  with its live state. The code map is real too: it shows a repository's packages, modules,
  imports, external packages and import cycles, states what it could not parse, and updates on its own as the folder changes, keeping the
  previous map on screen while a new one is made. A map comes back as you left it: a node you
  dragged stays where you put it (through filters, folding and new versions), what you opened and
  filtered and where you were looking are kept, across a reload and an engine restart, until you
  ask for `Reset layout`. The details card shows the selected node (what it
  holds, what it imports and what imports it, with the lines and whether each is type-only), and opens
  a class or function to its source excerpt, saying so when the file changed or the version was
  replaced. `Derive models` makes a structural model of a repository's components on demand, with
  no AI: the map draws each as an outline round the modules it holds (or as one node when Code is
  off), and selecting one lights its code and dims the rest. Nothing is fabricated: every row, hash
  and state comes from the engine.
- Service health is real (`GET /api/health`: engine components).
- Reference screenshots studied for Phase 1: Orca, Potpie's Graph Explorer, Kiro, Linear, ChatGPT
  (recorded in the Phase 1 plan).

## Product Principles

1. The tool disappears into the task. Familiar controls, standard navigation, no ornament.
2. Code and model are layers of one canvas. Whatever is selected in one layer is lit in the other.
3. Never hide the truth. What is hidden, truncated, stale or failing is stated where you look for it.
4. Keyboard first. Everything reachable from ⌘K and the keyboard.
5. Honest about currency. A view that is not showing the current code says so.

## Accessibility & Inclusion

WCAG 2.2 AA. Keyboard reachable with visible focus, correct roles and labels, `prefers-reduced-motion`
respected, and both themes meeting contrast requirements. Colour never carries meaning alone: status
always pairs a colour with a glyph or label.

**Known gap (Phase 4.5, deferred by the user on 2026-11-01; bead `mtk-bp2.45`):** a code map node can
be placed only by dragging. There is no keyboard or single-pointer way to move one, and `Reset layout`
only resets placement. This does not meet WCAG 2.1.1 (A) or 2.5.7 (AA) for node placement. The planned
fix is a "Move node" action (arrow keys nudge, a click drops, Escape cancels).
