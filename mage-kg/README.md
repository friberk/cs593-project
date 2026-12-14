# mage-toolkit

Model-based Agentic Software Engineering (MAGE) toolkit: typed engineering models of a codebase,
linked to the code and kept honest by executable checks. It ships as a cross-platform **Tauri** desktop
app over a local Python engine, which can also serve the UI to a browser.
the architecture, rules and repo map.

## Prerequisites

- [mise](https://mise.jdx.dev/), which installs uv, Node, pnpm, lefthook, Rust (for the Tauri
  shell) and Java (Temurin 21, for the TLA+ tools) at the pinned versions
- Xcode command-line tools on macOS, for the Tauri shell
- git

## Quickstart

```sh
mise install            # uv, node, pnpm, lefthook, rust, java
uv sync                 # Python workspace
pnpm install            # web app, desktop e2e and commit tooling
lefthook install        # git hooks: commitlint, formatters, branch-deletion guard
mise run test           # all unit tests: pytest, Vitest, the desktop e2e helper tests, cargo test
```

## Run the engine

```sh
uv run mage daemon      # run the engine in the foreground; Ctrl-C stops it
uv run mage ui          # open MAGE in the browser, starting an engine if none is running
uv run mage status      # is an engine running? (--json for scripts; exit 0 yes, 1 no)
uv run mage mcp         # serve MAGE's tools to your coding agent over stdio (see below)
uv run mage setup       # install MAGE's five skills for your coding agent and register `mage mcp` with it
```

- The engine binds `127.0.0.1` on a free port and writes `engine.json` (URL, port, pid and the
  per-launch token, mode `0600`) to its data folder. `mage status` shows the folder and the URL, and
  no command prints the token.
- **Data folder.** `--profile prod` (the default) uses the OS app-data folder for `dev.mage.desktop`
  (`~/Library/Application Support/dev.mage.desktop` on macOS). `dev` and `e2e` use
  `dev.mage.desktop.dev` and `dev.mage.desktop.e2e`, plus a per-checkout key. `--data-dir <dir>`
  (or `MAGE_DATA_DIR`) overrides all of them.
- The engine keeps its folder private (`0700`), tightening an existing profile folder. It never
  changes a folder you name with `--data-dir`, but logs a warning when other users can read it.
- `mage ui` exits `1` when no browser could be opened. It then prints the engine's URL (never the
  token) with a hint to run `mage ui` again from a session that has a browser.
- **One engine per folder.** A second `mage daemon` on the same folder exits `3` and names the running
  URL. Exit `1` is a start-up failure (for example a failed migration; the database and its backup
  are kept). Exit `2` is a usage error.
- `mage daemon --reload` restarts the server when `apps/engine/src` or `packages/*/src` changes,
  keeping the port and token. `--parent-watchdog` (used by the desktop shell) stops the engine when
  stdin closes. The two cannot be combined.
- Logs go to stdout and to `logs/engine.log` in the data folder (rotated at 5 MB, 3 backups).
- Settings come from `MAGE_*` environment variables (`MAGE_PROFILE`, `MAGE_DATA_DIR`, `MAGE_PORT`,
  `MAGE_WEB_DIST`, `MAGE_WEB_PORT`, `MAGE_LOG_LEVEL`, `MAGE_BROWSE_START`,
  `MAGE_JOBS_POLLING_INTERVAL_S`), and command-line options override them.
  `MAGE_ENGINE_TOKEN` fixes the token, for tests only.
- **Your coding agent does the modelling.** "Derive models" runs each piece of work in a session of
  your own coding agent over ACP, with MAGE's tools served over MCP, as the agent is set up for you
  (its login, its default model): MAGE holds no model key. Codex (`codex-acp` on the `PATH`) is the
  one agent MAGE knows today. The settings are `MAGE_AGENT` (default `codex`), `MAGE_AGENT_COMMAND`
  (the agent's command, when it is not on the `PATH` under its usual name), `MAGE_AGENT_MODEL` and
  `MAGE_AGENT_EFFORT` (unset: the agent's own defaults), `MAGE_REVIEW` (`behavior-specification`
  by default, `all`, or `off`), `MAGE_REVIEW_MODEL`, `MAGE_REVIEW_EFFORT`, `MAGE_AGENT_SESSIONS` (sessions at once,
  default 4, 1 to 16), `MAGE_WORK_LIMIT_S` (default 600 per piece of work),
  `MAGE_SPEC_WORK_LIMIT_S` (default 1200 for a specification) and `MAGE_RATE_LIMIT_PATIENCE_S`
  (default 1800: how long MAGE waits out the agent's rate limit). A `MAGE_AGENT` MAGE does not
  know, without `MAGE_AGENT_COMMAND`, or a `MAGE_AGENT_COMMAND` that is empty or cannot be split,
  is a bad setting: `mage daemon` exits 2 and names it. The agent is started with the engine's
  environment less every `MAGE_*` variable. A derivation whose agent cannot be used fails at its
  first task as `agent-unavailable`, saying why. `MAGE_SPEC_CHECKS` is the
  profile of the specification checks' deadlines, `full` (the default) or `fast`. `MAGE_ACP_ADDITIONAL_DIRS`
  controls whether ACP sessions receive packaged skills as extra readable directories (`off` by default, or `packaged`).
- **`mage setup`** is safe to run twice. For each coding agent MAGE knows and finds on the `PATH`
  (Codex today) copier-only `mage setup` recursively installs the five packaged skills (`mage`,
  `mage-modeling`, `mage-sysml-v2`, `mage-spec-generation`, and `mage-code-analysis`, with
  `mage-modeling/references/stages/`) under `~/.agents/skills` (or `<repo>/.agents/skills` when
  `--project` is passed) and registers `mage mcp` as the MCP
  server `mage` with the agent's own `mcp add` command. A skill is written only where nothing is
  (or only what an interrupted install of it left) or where its `SKILL.md` carries MAGE's marker
  (`metadata: mage-managed: "true"`): anything else there (your own skill of the same name, a
  folder with other files and no `SKILL.md`, a symlink or ancestor symlink, a directory) is left as it is, reported
  as `kept yours: <path>`, and the command exits 1. Inside a skill of MAGE's, managed files
  (packaged `SKILL.md` and `references/`) are kept in sync recursively and retired MAGE files are
  safely pruned on upgrade while unmanaged extra files added by the user (such as personal notes
  files) stay untouched. A server named `mage` that starts another
  command, or that is not a command, is reported, left as it is, and the command exits 1. It
  reports each path it wrote, whether `codex-acp` and `mage` are on the `PATH` (the agent starts
  the bare `mage mcp`), and how to undo it: the agent's own command (`codex mcp remove mage`),
  only for a server that starts `mage mcp` (when the agent lists names only, with a word to check
  what it starts first), and the skill folders that are MAGE's to delete. Each of the agent's
  commands has a 30 s limit, and a failure with one agent is reported as `failed: <why>` and
  never stops the others. Without `--project`, it writes nothing about a key or a sign-in and nothing under a
  repository.
- **`mage mcp`** is the server the agent starts, named `mage`: over stdio it serves MAGE's model
  tools (`repositories`, `derive`, `run`, `cancel`, `model`, `views`, `view`, `findings` and
  `touches`) of the engine running on the data folder. It lists them with no engine, so listing
  them never starts one; a call starts one, detached, when none is running (with `--data-dir`
  only when you named one), and a start that fails names the engine's log. An engine that is
  running but does not answer in time is busy: the call says to ask again, and no second engine
  is started. `derive` never queues a derivation behind a running one: it names the run that is
  running. A session that MAGE itself started for a piece of work gets the work tools instead,
  through MAGE's own bridge (`python -m mage_infra.mcp.bridge`, with `MAGE_MCP_URL` and
  `MAGE_WORK_TOKEN` set for it), which never starts an engine; the engine serves both at `/mcp`.
- **TLA+ tools.** The engine starts without Java or the jar; only the specification passes need
  them, and a derivation without them fails at that pass, saying what is missing. Java is the
  absolute `MAGE_JAVA`, else `JAVA_HOME/bin/java`, else `java` on the `PATH` (a mise shim that
  fails outside the repository is refused, so start the engine through `mise run` or set
  `MAGE_JAVA`); the jar is the absolute `MAGE_TLA_JAR`, else the one that ships inside
  `mage_infra` (`mage_infra/specs/tools/tla2tools.jar`, TLC 2026.12.03.193208, pinned by its
  SHA-256; ADR 0057).
  `MAGE_TLA_HEAP_MB` (default 2048) bounds each check's JVM heap.

### Data folder

| Path | Holds |
|---|---|
| `mage.sqlite3` | repositories, runs, their steps and events, and each repository's saved code map view (migrated at start-up, backed up first in `backups/`) |
| `dbos.sqlite3` | the job runner's (DBOS) record of each run's job, so a run survives the engine stopping or crashing |
| `repositories/<id>/` | one folder per repository: `index/` (the code graph graphify wrote, its report, manifest and index record, and graphify's cache: derived data), `model/` (the git store of the published model versions), `memory/` (the agents' notes) and `runs/<run id>/` (a derivation's frozen index, its pieces of work's records and checkout images, and its objections) |
| `tlc/` | the work folders of the TLA+ checks |
| `logs/engine.log` | the engine's log |
| `engine.json`, `engine.lock` | where the running engine listens, and the lock that keeps it one per folder |

- **Repositories are read in place.** MAGE never copies or writes to a folder you add. The data
  folder and its `logs/` are never listed or watched, even inside a folder you add, and cannot be
  added themselves.
- **Browsing.** The engine browses any folder you can read; `MAGE_BROWSE_START` (an absolute path;
  unset means your home folder) sets where the add dialog opens.
- **Start-up.** The engine migrates the database (backing it up first), starts the job runner,
  which resumes the derivations a crash or a stop cut off (a stop waits up to 2 s for running
  jobs), settles the runs its records still call active, and then starts every repository: it
  loads the graph its index record names (a record whose graph is missing or unreadable is removed,
  and the repository counts as not indexed), watches the folder and asks for a fresh index. A run
  whose job record is gone (`dbos.sqlite3` deleted) is recorded `interrupted`; start another.
- **Deleting a data folder by hand.** `rm -rf <dir>` is enough.

## Develop

```sh
mise run dev            # the dev engine (hot reload) and the Tauri window; Ctrl-C stops both
mise run dev:web        # the same engine and Vite in a browser at http://localhost:5173
mise run test:unit      # pytest, Vitest, the desktop e2e helper tests and cargo test
mise run test:int       # integration tests against real adapters in temp folders
mise run e2e            # supervisor only, under the e2e guard: Playwright against the real engine, in Chromium, Firefox, WebKit
mise run e2e:desktop    # supervisor only: builds the Tauri shell for e2e, then WebdriverIO drives the real app under the guard (opens a window)
mise run gen:client     # regenerate the web API client from the engine's OpenAPI (see below)
mise run lint           # also: fmt, typecheck
```

- `dev` and `dev:web` run `uv sync` (visibly, so a first-run sync does not look hung), start
  `uv run mage daemon --profile dev --reload`, wait for it, then start the front end. They stop with
  Ctrl-C, and refuse to start when an engine for this checkout is already running (stop it first;
  `uv run mage status --profile dev` shows its pid).
- **One `dev` window per machine.** Every checkout's dev shell has the identifier
  `dev.mage.desktop.dev`, so a second launch is handed to the window already open, whichever
  checkout it came from. `mise run dev` therefore refuses to start while a dev window is open (and
  fails with the same message if its app exits at once, within `MAGE_DEV_HANDOFF_SECONDS`). Quit the
  other window, or use `mise run dev:web`, which any number of checkouts can run side by side on
  their own `MAGE_WEB_PORT`.
- The `dev` window attaches to that engine and never starts one itself. Closing the window leaves the
  engine running. `dev:web` proxies `/api` to the engine and adds its token on the server side, so
  the token never reaches the browser.
- `tauri dev` compiles a shell that knows the checkout it was built in, so run it from the checkout
  whose engine you want (each worktree has its own).
- Run Tauri commands through mise (`mise exec -- pnpm -C apps/desktop tauri …`): the crate needs the
  pinned Rust.
- `e2e:desktop` builds a debug shell with the `e2e` cargo feature and its own config
  (`tauri.e2e.conf.json`: identifier `dev.mage.desktop.e2e`, binary `mage-desktop-e2e`, so its WebKit
  storage never touches your `tauri dev` window). WebdriverIO starts that app once and runs the smoke
  specs against it (launch, a second launch, the code map rendering under the shell's CSP, closing
  the window, quitting). The code map spec adds a throwaway `py-ddd` copy through the engine's API and
  removes it again, so the `e2e` profile's data folder is left as it was found. The app starts and stops
  its own engine on the `e2e` profile's data folder, so it refuses to start while an e2e engine is
  running (`uv run mage status --profile e2e`). It opens a real window and needs no macOS permission.
  Run it once at a time.
- Docker is not used: the Docker stack was removed in Phase 2 and is recoverable from commit
  `75a1914`.

### Adding a repository on the desktop

The **Add repository** dialog lists any folder the engine can read. In the desktop app it also has a
**Choose folder…** button that opens the operating system's own folder panel (the Tauri dialog plugin,
granted `dialog:allow-open` only). The chosen folder is browsed and selected in the same dialog; a
cancel changes nothing. The browser build has no such button.

- Any folder can be added: a git repository, a folder inside one, or a folder without git. Only
  the filesystem root and MAGE's own data folder (and anything inside it) are refused, with
  `folder-not-allowed`. The dialog opens in `$HOME` unless `MAGE_BROWSE_START` names another
  folder; the desktop shell passes `MAGE_BROWSE_START` on to the engine it starts, with
  `MAGE_WEB_PORT` and `MAGE_LOG_LEVEL`.
- **macOS privacy.** The first time MAGE opens a folder such as Documents, Desktop or Downloads, macOS
  asks whether MAGE may access it. If access was not allowed, turn it on in System Settings › Privacy
  & Security › Files and Folders, then choose the folder again.

### End-to-end tests

`mise run e2e` makes two throwaway folders (`MAGE_E2E_DATA_DIR` for the engine and
`MAGE_E2E_FIXTURES_DIR` for the fixture folders), builds the UI into `$MAGE_E2E_DATA_DIR/web`
(`MAGE_E2E_WEB_DIST`, so no run rewrites files that another run's engine serves; `apps/web/dist` is not
an e2e input), and has Playwright start the real engine on the data folder (port 48765,
`MAGE_BROWSE_START` set to the fixtures folder). The suite then runs in Chromium, Firefox and WebKit,
all against that one engine. It uses no network.

**Left behind (ADR 0032).** The specs below were written against the old API and the Python corpus
the code map was built from, so they are expected to fail until a later plan adapts the web app;
the guard and the build are unchanged.

- **Only the supervisor runs e2e**, one run at a time (`e2e`, `e2e:desktop`, and any `playwright test`
  or WebdriverIO run). Nobody else runs it, starts an engine (`mage daemon`) or drives a browser from a
  script or an MCP tool.
- **The guard.** `scripts/dev/e2e_guard.py [--] COMMAND…` (Python standard library, macOS and Linux)
  runs the command; `mise run e2e` puts the build, `playwright install` and `playwright test` under it,
  and `mise run e2e:desktop` the WebdriverIO phase only (a debug `tauri build` may pass 4 GiB
  legitimately).
  - **One run at a time.** It first takes an exclusive `flock` on `${TMPDIR:-/tmp}/mage-e2e.lock` and
    holds it until it exits. A second guard fails at once with `Another e2e run is active (pid <n>);
    wait for it to finish.` and exit code 2. It then refuses to start (exit 2) while the e2e port
    (`MAGE_E2E_PORT`) already accepts connections on 127.0.0.1.
  - **Which processes.** It starts the command in a new session and, every 0.5 s, reads every
    process with `ps -A` (macOS and Linux alike). A process is known by its id and its start time
    (on Linux, the kernel's tick count from `/proc/<pid>/stat`), so a reused id is never a stranger.
    Tracked:
    - a process whose **parent** is tracked (so a child that detached or was orphaned stays
      tracked);
    - a process in the command's **process group** that is not its leader (an orphan the last sample
      missed);
    - **on macOS only**, a Playwright browser's **launchd-started XPC services**: a process with
      parent 1 whose executable lies inside a `*.xpc/` bundle under the install folder
      (`…/ms-playwright/<browser>-<revision>/`) of a tracked process, and that started no earlier
      than that process. A browser host (`Playwright.app/…`, a Chromium or Firefox binary) is never
      taken by folder: its helpers come through the parent chain, and an orphaned host of someone
      else stays a stranger. This finds WebKit's
      `WebContent`, `GPU` and `Networking` services, which XPC starts and no parent chain reaches
      (macOS names the terminal app as their responsible process, which links them to nothing of
      ours). A helper from another revision's folder, or one that started before the browser, is not
      taken. **This rule is off while another browser from the same folder and revision runs outside
      the run** (the Playwright MCP, say, or another script: its helpers have parent 1 too and cannot
      be told apart). The guard then prints `e2e guard: another browser runs from <folder> outside
      this run (pid <n>), so this run's helpers there are not watched one by one; the system memory
      checks still are.` once and adopts nothing new from that folder; helpers adopted earlier stay
      tracked. A launcher such as `/bin/bash …/pw_run.sh` runs from `/bin`, so it names no folder.

    **Not tracked:** the helpers of the **system's WebKit**
    (`/System/Library/Frameworks/WebKit.framework/…`), which the Tauri window under
    `mise run e2e:desktop` uses. Every other WebKit app on the machine runs the same files, so no path
    or parent says they are the run's. Under `e2e:desktop` only the system checks (the compressor and
    critical memory pressure) stop a runaway in them. A process spawned and orphaned between two
    samples, outside the command's group and any tracked browser folder, can also escape. The guard
    never touches a process outside what is tracked.
  - **Memory.** When one process passes `MAGE_E2E_MAX_PROCESS_GIB` (default 4) of resident memory, the
    run passes `MAGE_E2E_MAX_TOTAL_GIB` (default 16), or the system runs low (macOS: the memory
    compressor grew by more than 6 GiB since the guard started, from `vm_stat`, or `sysctl
    kern.memorystatus_vm_pressure_level` reports 4, critical; Linux: `MemAvailable` under 1 GiB), it
    SIGKILLs every process it holds, then sweeps with fresh snapshots until nothing is left. It prints
    `e2e guard: stopped the run: <name> (pid <n>) reached <x> GiB, over the <limit>.` (or the total,
    or the system reading, and for pressure its level) and the five largest processes to stderr, and
    exits with 3. If it cannot read the process table (`ps` fails, a line of its output does not
    parse, or the command is missing from it) or the system's memory, it kills everything it last saw
    and the command's group and stops the same way (`e2e guard: stopped the run: cannot read the
    process table (…)`, exit 3): a guard that cannot see must not leave the run unwatched.
  - **Otherwise** it exits with the command's exit code, after killing any process of the run still
    alive (an orphaned browser or engine) and saying how many. A kill the system refuses is reported,
    not counted. Ctrl-C, SIGTERM or SIGHUP sent to the guard goes to every process of the run (the
    command is in another session, so the terminal would never reach it), and a run still going 15 s
    later is killed. **A SIGKILL of the guard itself cannot be caught**: the run is then no longer
    guarded.
  - **Exit codes:** the command's own; 2 the guard refused to start (a second run, a busy port, an
    unopenable lock file, no command, an unsupported platform); 3 the guard stopped the run. **Exit 2
    or 3 means the guard only when its `e2e guard:` message is printed** (or the "Another e2e run is
    active" line): the command may exit with 2 or 3 of its own.
  - `MAGE_E2E_GUARD_VERBOSE=1` prints each process as it joins the tree.

- **Fixture folders.** A `fixtures` setup project builds them with the same deterministic builder
  the Python tests use (`python -m mage_infra.testing.fixture_repos <dest> small --copy <suffix> …`),
  and saves what it built in `corpus.json`. Each browser project gets its own copy for every
  purpose, so an edit or a commit in one never wakes another's watcher:
  - `plain-<project>`: the same files without git. A journey adds it through the dialog and reads
    its `content` version;
  - `small-sub-<project>`: a journey adds its `src` subfolder and reads the `main` version;
  - `small-edit-<project>`: a journey edits a file (the version gains "uncommitted changes" within
    15 s), then reverts it (the old label and the first tree id return);
  - `small-commit-<project>`: a journey edits, then commits (the commit in the label changes, the
    mark goes, the tree stays);
  - `small-<project>`: the Run tab (Rescan, `Scan · manual`), the refusal of a repeat and the
    removal;
  - `small-held-<project>`: a folder whose first scan a spec holds open (below);
  - `small-held-look-light-<project>` and `small-held-look-dark-<project>`: the folders whose first scan
    the `Derive models` look test holds open, one for each theme (a scan that was released is Ready for
    good);
  - `small-seed-<project>`: the specs that only need a repository to look at;
  - a copy with a very long name, for the add dialog's layout and the 390px workspace header;
  - the Python corpus, for the code map (`code-map.spec.ts`, and two scans in `a11y.spec.ts`):
    `py-ddd-<project>` (layered, with namespace packages and a cycle), `py-cycle-<project>` (a runtime
    cycle and a type-only import) and `py-src-<project>` (test code and partial files) are read-only;
    `py-src-edit-<project>` is the copy the edit journey adds a module to; `py-none-seed-<project>` is
    a scanned folder with no Python;
  - `py-ddd-models-<project>`: the copy `models.spec.ts` derives and browses. Its journeys run in
    order, the first deriving the model of `py-ddd` (eight components, no `modules` component) and
    the others using it: the card's words, the lens, the Show menu by hover, a second derive that
    changes nothing, and Code off. `py-ddd-models-a11y-<project>` is the accessibility scans' own,
    derived through the API in the fixture (`a11y.spec.ts`: the structural map, a component's card
    and the open `Code ›` and `Structural model ›` submenus, in light and dark).

  No spec assumes an empty app or a made-up repository id, and every test adds what it needs.
  `folders.ts` edits, reverts and commits a fixture in place (the commit through the builder's
  `--commit REPO -m MESSAGE` form) and reads a repository's tree id from the API. Waits on the
  watcher are Playwright's auto-waiting `expect` with a bound, never a sleep.
- **Seeding.** `seed.ts` adds a project's seed repository through the API and waits until it is
  Ready; specs take it as the `repositoryId` fixture, and the corpus copies as `dddRepositoryId`,
  `cycleRepositoryId`, `pythonRepositoryId`, `editRepositoryId` and `noPythonRepositoryId`. Ready
  means scanned: the map says when its index has landed, and every wait for it is a bounded `expect`
  (30 s).
- **The code map journeys** (`code-map.spec.ts`) read the map as its tree: each node is a `treeitem`
  named by what it is (`api, package, 3 modules`, `a, module, in an import cycle`). They cover the
  packages and modules, an import edge, an outside package, a cycle (and the type-only import that
  closes none), the edition line, the inspector with an excerpt, the test filter, search, the
  keyboard, and a folder with no Python. Two journeys measure the nodes' boxes (`positionsOf` in
  `folders.ts`, `stability.ts`) with reduced motion on, and assert the layout's stability property
  (open question 7): expanding a package leaves every node not right of or below a grown sibling
  exactly where it was, moves the others by the growth they lie beyond, and keeps their order;
  adding a module to a package moves nothing inside it.
- **Holding a scan.** The e2e engine runs with `apps/web/e2e/support/git` first on its `PATH`: the
  real git, except that `ls-files` (found anywhere in the arguments, after `-c core.fsmonitor=false
  -C <folder>`) in a folder whose name contains `held-` waits until its gate file
  (`$MAGE_E2E_FIXTURES_DIR/<folder>.gate`) is removed. `holdScan` (`hold.ts`) makes the gate, so the
  run chip can be read at the `List files` step on any machine. The shim is a POSIX shell script, so
  the suite runs on macOS and Linux.
- **Cleaning up.** The task deletes both folders when it ends (a plain `rm -rf`: nothing in them is
  read-only or unlistable).

### Generating the API client

The web app's API client, TanStack Query hooks and msw test handlers are generated from the engine's
OpenAPI document, never written by hand.

```sh
mise run gen:client     # regenerate apps/web/openapi.json and apps/web/src/shared/api/generated/
```

- The task exports the document from `mage_engine.api.openapi` (no engine needs to run), formats it
  with Biome into `apps/web/openapi.json`, runs Orval (`apps/web/orval.config.ts`) and formats the
  output with Biome. Commit the result with the API change that caused it.
- `mise run lint` runs `uv run python scripts/web/gen_client.py --check`: it regenerates in a scratch
  folder outside the tree and lists every stale, missing or extra file. It writes nothing.
- The event stream (`GET /api/events`) is the one operation Orval skips: the web app reads it with
  `apiFetch` and `eventsource-parser`, in the browser and in the desktop shell.

Environment variables for development:

| Variable | Meaning |
|---|---|
| `MAGE_WEB_PORT` | The port Vite listens on (default 5173, and it must be free). The engine allows this origin for CORS in dev, and `dev` points the Tauri window at it. |
| `MAGE_DEV_READY_TIMEOUT` | Seconds `mise run dev` and `dev:web` wait for the engine before giving up (default 120). |
| `MAGE_DEV_HANDOFF_SECONDS` | A `mise run dev` window that exits cleanly sooner than this handed its launch to another dev window (default 10). |
| `MAGE_ENGINE_ATTACH_ONLY` | `1` makes the desktop shell never start an engine, only attach to one. `mise run dev` sets it. Without it, the shell starts `mage daemon --profile dev` itself and stops it on quit, passing it only `MAGE_WEB_PORT`, `MAGE_LOG_LEVEL` and `MAGE_BROWSE_START` of the `MAGE_*` variables. |
| `MAGE_UV` | Overrides where the shell looks for `uv` when it starts an engine. |
| `MAGE_PROFILE` (build time) | `e2e` when the shell is compiled makes it start and attach to the `e2e` profile's engine instead of `dev`'s. `mise run e2e:desktop` builds the e2e shell with it. |
| `MAGE_E2E_PORT` | The engine's port in `mise run e2e` (default 48765). The guard refuses to start while it accepts connections. |
| `MAGE_E2E_WEB_DIST` | The folder the e2e engine serves the UI from. `mise run e2e` builds into it (`$MAGE_E2E_DATA_DIR/web`); the Playwright config requires it. |
| `MAGE_E2E_MAX_PROCESS_GIB`, `MAGE_E2E_MAX_TOTAL_GIB` | The e2e guard's limits on one process's and the whole tree's resident memory (default 4 and 16 GiB). |
| `MAGE_E2E_GUARD_VERBOSE` | `1` makes the e2e guard print each process as it joins the run's tree. |
| `MAGE_E2E_TOKEN` | The engine's token in `mise run e2e` (default `e2e-token-not-a-secret-0000000000000000000`). Not a secret: the engine listens on loopback in a throwaway folder. |

The e2e suite uses `http://127.0.0.1:<port>` throughout, never `localhost`: the engine's session cookie
is host-scoped. Run it once per machine with browsers installed (the task installs them).

Commits follow [Conventional Commits](https://www.conventionalcommits.org/) and are checked by the
`commit-msg` hook. Branches are archival and are never deleted, renamed or force-moved.
