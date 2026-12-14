"""The `mage` command line: `mage daemon`, `mage ui`, `mage status`, `mage mcp`, `mage setup`,
`mage draft`, and `mage hook`.

No command ever prints a token: `mage ui` hands the tokenised URL to the browser only, and
`mage mcp` keeps its session's token to itself.
"""

from __future__ import annotations

import json
import subprocess
import sys
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Literal
from urllib.parse import quote

import typer
from pydantic import ValidationError

import mage_engine
from mage_engine.runtime.paths import EnginePaths, Profile, repo_root

if TYPE_CHECKING:
    from mage_infra.mcp.bridge import Engine, Slow

    from mage_engine.runtime.discovery import Discovery
    from mage_engine.settings import EngineSettings

app = typer.Typer(
    name="mage",
    help="The MAGE local engine.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_show_locals=False,  # a local may hold the token
)

ProfileOption = Annotated[
    Profile | None,
    typer.Option(help="Engine profile: prod, dev or e2e. [env: MAGE_PROFILE; default: prod]"),
]
DataDirOption = Annotated[
    Path | None,
    typer.Option(help="Data folder, overriding the profile's. [env: MAGE_DATA_DIR]"),
]


@app.callback()
def _group() -> None:  # pyright: ignore[reportUnusedFunction] -- registered by the decorator
    """The MAGE local engine."""


@app.command()
def daemon(
    profile: ProfileOption = None,
    data_dir: DataDirOption = None,
    port: Annotated[
        int | None,
        typer.Option(
            min=0,
            max=65535,
            help="Port on 127.0.0.1; 0 lets the OS pick. [env: MAGE_PORT; default: 0]",
        ),
    ] = None,
    reload: Annotated[
        bool, typer.Option(help="Restart the server when engine sources change (development).")
    ] = False,
    parent_watchdog: Annotated[
        bool, typer.Option(help="Stop when stdin closes (the parent process is gone).")
    ] = False,
) -> None:
    """Run the engine in the foreground until SIGINT or SIGTERM."""
    if reload and parent_watchdog:
        raise typer.BadParameter(
            "--reload and --parent-watchdog cannot be combined", param_hint="--reload"
        )
    settings = _settings(profile=profile, data_dir=data_dir, port=port)
    raise typer.Exit(run_engine(settings, reload=reload, parent_watchdog=parent_watchdog))


@app.command()
def ui(profile: ProfileOption = None, data_dir: DataDirOption = None) -> None:
    """Open MAGE in the browser, starting an engine in the foreground if none is running."""
    settings = _settings(profile=profile, data_dir=data_dir)
    running = _running_engine(_paths(settings))
    if running is not None:
        raise typer.Exit(0 if _open_browser(running) else 1)
    raise typer.Exit(run_engine(settings, on_ready=_open_browser))


@app.command()
def status(
    profile: ProfileOption = None,
    data_dir: DataDirOption = None,
    as_json: Annotated[bool, typer.Option("--json", help="Print the facts as JSON.")] = False,
) -> None:
    """Report whether an engine is running on the data folder (exit 0) or not (exit 1)."""
    settings = _settings(profile=profile, data_dir=data_dir)
    paths = _paths(settings)
    running = _running_engine(paths)
    facts = {
        "running": running is not None,
        "url": running.url if running is not None else None,
        "pid": running.pid if running is not None else None,
        "profile": running.profile if running is not None else settings.profile,
        "version": running.version if running is not None else mage_engine.__version__,
        "data_dir": str(paths.data_dir),
        "discovery_file": str(paths.discovery),
    }
    if as_json:
        typer.echo(json.dumps(facts))
    else:
        headline = (
            f"MAGE engine running at {running.url} (pid {running.pid})"
            if running is not None
            else "MAGE engine not running"
        )
        typer.echo(headline)
        typer.echo(f"profile: {facts['profile']}")
        typer.echo(f"version: {facts['version']}")
        typer.echo(f"data dir: {paths.data_dir}")
        typer.echo(f"discovery file: {paths.discovery}")
    raise typer.Exit(0 if running is not None else 1)


@app.command()
def mcp(profile: ProfileOption = None, data_dir: DataDirOption = None) -> None:
    """Serve MAGE's tools to a coding agent over stdio: a session's work tools when MAGE started
    it (its token is in `MAGE_WORK_TOKEN`), else the model tools of the engine running on the
    data folder, which it starts when none is running."""
    import asyncio
    import os
    import shlex

    from mage_infra.mcp import bridge
    from mage_infra.mcp.model_tools import model_listing
    from mage_infra.mcp.names import USER_SERVER_NAME

    if os.environ.get(bridge.TOKEN_VARIABLE):
        bridge.main()  # reads no discovery file, and never starts an engine
        return
    settings = _settings(profile=profile, data_dir=data_dir)
    paths = _paths(settings)
    # The folder only when the user named one: the engine then tightens its own profile's folder.
    named = ("--data-dir", str(paths.data_dir)) if settings.data_dir is not None else ()
    start = ("daemon", "--profile", settings.profile, *named)
    asyncio.run(
        bridge.serve(
            lambda: _located(paths),
            absent=bridge.not_running(shlex.join(("mage", *start)), str(paths.log_file)),
            starting=bridge.Starting(_Detached(start)),
            listing=model_listing(),
            name=USER_SERVER_NAME,
        )
    )


@app.command("setup")
def setup_command(
    project: Annotated[
        Path | None,
        typer.Option(
            "--project",
            help=(
                "Install skills into a project repository instead of the user's global skills"
                " folder."
            ),
        ),
    ] = None,
) -> None:
    """Install MAGE's five skills for each coding agent found, and register its tools with it."""
    from mage_engine.setup import INSTALLS, run_command, setup

    report = setup(INSTALLS, run=run_command, home=Path.home(), project=project)
    for line in report.lines():
        typer.echo(line)
    raise typer.Exit(1 if report.failed else 0)


HookEventOption = Literal["session-start", "pre-read", "pre-edit", "post-tool", "stop"]
HookHostOption = Literal["claude", "agy"]


@app.command("hook")
def hook_command(
    event: Annotated[HookEventOption, typer.Argument(help="Hook lifecycle event to process.")],
    host: Annotated[
        HookHostOption,
        typer.Option("--host", help="Host payload dialect: claude or agy."),
    ],
) -> None:
    """Run a lightweight MAGE hook handler for Claude Code or Antigravity."""
    from mage_engine.hooks.runner import run_hook_stdio

    raise typer.Exit(run_hook_stdio(event, host))


draft_app = typer.Typer(
    name="draft",
    help="Manage model-first design drafts.",
    no_args_is_help=True,
)
app.add_typer(draft_app, name="draft")


def _stdin_is_tty() -> bool:
    return sys.stdin.isatty()


@draft_app.command("approve")
def draft_approve_command(
    draft_id: Annotated[str, typer.Argument(help="Design draft identifier to approve.")],
    repository: Annotated[
        Path | None,
        typer.Option(
            "--repository",
            "-r",
            help="Path inside the repository holding `.mage/history.sqlite3` (default: cwd).",
        ),
    ] = None,
    note: Annotated[
        str | None,
        typer.Option("--note", help="Optional approval note stored with the draft attribution."),
    ] = None,
    yes: Annotated[
        bool,
        typer.Option("--yes", "-y", help="Skip the confirmation prompt on an interactive TTY."),
    ] = False,
    profile: ProfileOption = None,
    data_dir: DataDirOption = None,
) -> None:
    """Approve a checked model-first design draft from `.mage/history.sqlite3`."""
    from mage_core.errors import DomainError
    from mage_infra.mcp.draft_tools import approve_draft_for_cli, inspect_draft_for_cli
    from mage_infra.system import SystemClock

    settings = _settings(profile=profile, data_dir=data_dir)
    paths = _paths(settings)
    clock = SystemClock()
    try:
        preview = inspect_draft_for_cli(
            draft_id,
            repository=repository,
            engine_db=paths.database,
            work_root=paths.work,
            clock=clock,
        )
    except (DomainError, FileNotFoundError, ValueError) as exc:
        typer.echo(f"MAGE: {exc}", err=True)
        raise typer.Exit(1) from None

    receipt = preview.draft.last_check
    assert receipt is not None
    typer.echo(
        f"Draft {preview.draft.draft_id}: {preview.draft.title}\n"
        f"Snapshot: {preview.tree_sha256}\n"
        f"Checks: valid={receipt.valid}, problems={receipt.problems_count}, "
        f"tlc_violated={receipt.tlc_violated}, tlc_unchecked={receipt.tlc_unchecked}"
    )

    if not _stdin_is_tty():
        typer.echo(
            "MAGE: `mage draft approve` requires interactive TTY confirmation.",
            err=True,
        )
        raise typer.Exit(1)
    if not yes and not typer.confirm(
        f"Approve design draft {preview.draft.draft_id}?", default=False
    ):
        typer.echo("MAGE: draft approval cancelled.", err=True)
        raise typer.Exit(1)

    try:
        approved, _ = approve_draft_for_cli(
            draft_id,
            repository=repository,
            engine_db=paths.database,
            work_root=paths.work,
            clock=clock,
            note=note,
            expected_tree_sha=preview.tree_sha256,
        )
    except (DomainError, FileNotFoundError, ValueError) as exc:
        typer.echo(f"MAGE: {exc}", err=True)
        raise typer.Exit(1) from None

    typer.echo(
        f"Approved draft {approved.draft_id} "
        f"(sha256={approved.approved_tree_sha}, by={approved.approved_by})"
    )


def run_engine(
    settings: EngineSettings,
    *,
    reload: bool = False,
    parent_watchdog: bool = False,
    on_ready: Callable[[Discovery], object] | None = None,
) -> int:
    """Lazily import and run the full engine server."""
    from mage_engine.runtime.engine import run_engine as _run_engine

    return _run_engine(
        settings,
        reload=reload,
        parent_watchdog=parent_watchdog,
        on_ready=on_ready,
    )


def _settings(**options: object) -> EngineSettings:
    """The settings, or a usage error (exit 2) naming each bad `MAGE_*` value."""
    from mage_engine.settings import load_settings

    try:
        return load_settings(**options)
    except ValidationError as exc:
        for error in exc.errors():
            name = "MAGE_" + "_".join(str(part) for part in error["loc"]).upper()
            typer.echo(
                f"MAGE: invalid setting {name}: {error['msg'].removeprefix('Value error, ')}",
                err=True,
            )
        raise typer.Exit(2) from None


def _paths(settings: EngineSettings) -> EnginePaths:
    return EnginePaths.resolve(settings.profile, repo_root(), settings.data_dir)


def _running_engine(paths: EnginePaths) -> Discovery | None:
    """The discovered engine, if it is alive: a crash leaves a stale file (Review Focus 2)."""
    from mage_engine.runtime.discovery import engine_is_alive, read_discovery

    discovery = read_discovery(paths.discovery)
    return discovery if discovery is not None and engine_is_alive(discovery) else None


def _located(paths: EnginePaths) -> Engine | Slow | None:
    """The MCP server of the engine the discovery file names, reached with the engine's own token;
    `Slow` when its process is alive and only its health probe timed out (it is busy, so none is
    started); None when there is no file, no such process, or nothing answers."""
    from mage_infra.mcp.bridge import Engine, Slow
    from mage_infra.mcp.names import PATH

    from mage_engine.runtime.discovery import engine_state, read_discovery

    discovery = read_discovery(paths.discovery)
    if discovery is None:
        return None
    match engine_state(discovery):
        case "alive":
            return Engine(f"{discovery.url}{PATH}", discovery.token)
        case "slow":
            return Slow()
        case "absent":
            return None


class _Detached:
    """Starts `python -m mage_engine <arguments>` in a session of its own, its input and output
    nowhere near the caller's (the bridge's stdout is its MCP channel): it outlives the caller.
    A start that ended (another engine held the lock) is reaped at the next start."""

    def __init__(self, arguments: tuple[str, ...]) -> None:
        self._command = (sys.executable, "-m", "mage_engine", *arguments)
        self._started: list[subprocess.Popen[bytes]] = []

    def __call__(self) -> None:
        self._started = [process for process in self._started if process.poll() is None]
        self._started.append(
            subprocess.Popen(
                self._command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        )


def _open_browser(engine: Discovery) -> bool:
    if webbrowser.open(f"{engine.url}/?token={quote(engine.token, safe='')}"):
        typer.echo(f"Opened MAGE at {engine.url}")
        return True
    typer.echo(
        f"Could not open a browser for MAGE at {engine.url}. "
        "Run `mage ui` again from a session that has one.",
        err=True,
    )
    return False


def main() -> None:
    app()


if __name__ == "__main__":
    main()
