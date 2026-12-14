#!/usr/bin/env python3
"""Generate the web API client from the engine's OpenAPI document (`mise run gen:client`).

1. Export the document from `mage_engine.api.openapi` (no server) and pipe it through Biome into
   the committed `apps/web/openapi.json`.
2. Run Orval on it: fetch client, TanStack Query hooks and MSW handler factories into
   `apps/web/src/shared/api/generated/`, every call through `src/shared/api/mutator.ts`.
3. Format the output with Biome, under the repository's own configuration.

`--check` does the same in a scratch folder outside the tree, compares the result with the
committed files, lists what is stale and exits 1. It writes nothing in the tree; `mise run lint`
runs it.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

WEB = Path("apps/web")
OPENAPI_JSON = WEB / "openapi.json"
GENERATED = WEB / "src/shared/api/generated"

# What the pipeline reads, relative to the root. `node_modules` is linked, not copied.
INPUT_FILES = [
    Path("biome.json"),
    WEB / "package.json",
    WEB / "orval.config.ts",
    WEB / "tsconfig.json",
    WEB / "tsconfig.app.json",
    WEB / "tsconfig.node.json",
    WEB / "tsconfig.e2e.json",
]
# Orval reads the mutator's signature; the generated folder inside is its own output.
API_SOURCES = WEB / "src/shared/api"

DEFAULT_TIMEOUT_S = 300.0


class PipelineError(Exception):
    """A tool the pipeline runs failed, did not start, or took too long."""


def run(
    args: Sequence[str | Path], *, cwd: Path, timeout_s: float, stdin: str | None = None
) -> str:
    command = " ".join(str(arg) for arg in args)
    try:
        result = subprocess.run(
            [str(arg) for arg in args],
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            cwd=cwd,
            input=stdin,
        )
    except subprocess.TimeoutExpired as error:
        raise PipelineError(f"`{command}` timed out after {timeout_s:g} s") from error
    except OSError as error:
        raise PipelineError(f"`{command}` could not start: {error}") from error
    if result.returncode != 0:
        raise PipelineError(
            f"`{command}` exited {result.returncode}:\n{result.stdout}{result.stderr}"
        )
    return result.stdout


def biome(root: Path) -> Path:
    return root / "node_modules/.bin/biome"


def orval(root: Path) -> Path:
    return root / WEB / "node_modules/.bin/orval"


def export_openapi(root: Path, *, timeout_s: float) -> str:
    return run([sys.executable, "-m", "mage_engine.api.openapi"], cwd=root, timeout_s=timeout_s)


def build(root: Path, *, timeout_s: float) -> None:
    """Write `openapi.json` and the generated client under `root`."""
    formatted = run(
        [biome(root), "format", "--stdin-file-path", OPENAPI_JSON],
        cwd=root,
        timeout_s=timeout_s,
        stdin=export_openapi(root, timeout_s=timeout_s),
    )
    (root / OPENAPI_JSON).write_text(formatted, encoding="utf-8")
    run([orval(root)], cwd=root / WEB, timeout_s=timeout_s)
    run([biome(root), "check", "--write", GENERATED], cwd=root, timeout_s=timeout_s)


def stage_inputs(source: Path, target: Path) -> None:
    """Copy what the pipeline reads from `source` into the empty folder `target`."""
    for relative in INPUT_FILES:
        (target / relative).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / relative, target / relative)
    shutil.copytree(
        source / API_SOURCES,
        target / API_SOURCES,
        ignore=shutil.ignore_patterns("generated"),
    )
    (target / "node_modules").symlink_to(source / "node_modules")
    (target / WEB / "node_modules").symlink_to(source / WEB / "node_modules")


def output_files(root: Path) -> dict[Path, bytes]:
    """Every file the pipeline owns under `root`, by path relative to it."""
    owned = [root / OPENAPI_JSON, *sorted((root / GENERATED).rglob("*"))]
    return {path.relative_to(root): path.read_bytes() for path in owned if path.is_file()}


def stale_files(root: Path, *, timeout_s: float) -> list[str]:
    """`<verdict> <path>` for each committed file that differs from a fresh generation."""
    with tempfile.TemporaryDirectory(prefix="gen-client-") as scratch:
        fresh_root = Path(scratch)
        stage_inputs(root, fresh_root)
        build(fresh_root, timeout_s=timeout_s)
        fresh = output_files(fresh_root)
    committed = output_files(root)
    stale: list[str] = []
    for path in sorted(fresh.keys() | committed.keys()):
        if path not in committed:
            stale.append(f"missing     {path}")
        elif path not in fresh:
            stale.append(f"unexpected  {path}")
        elif fresh[path] != committed[path]:
            stale.append(f"differs     {path}")
    return stale


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0] if __doc__ else None)
    parser.add_argument(
        "--check",
        action="store_true",
        help="compare a fresh generation with the committed files; write nothing",
    )
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help="the repository root")
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_S,
        metavar="SECONDS",
        help="how long each tool may run (default: %(default)g)",
    )
    args = parser.parse_args(argv)
    root: Path = args.root.resolve()
    timeout_s: float = args.timeout

    try:
        if not args.check:
            build(root, timeout_s=timeout_s)
            print(f"Generated {OPENAPI_JSON} and {GENERATED}.")
            return 0
        stale = stale_files(root, timeout_s=timeout_s)
    except (PipelineError, OSError) as error:
        print(f"gen_client: {error}", file=sys.stderr)
        return 2

    if not stale:
        print("The generated API client is up to date.")
        return 0
    print("The generated API client is stale:")
    for line in stale:
        print(f"  {line}")
    print("Run `mise run gen:client` and commit the result.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
