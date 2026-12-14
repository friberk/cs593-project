"""Tests for gen_client.py, the body of `mise run gen:client` and of its `--check` gate in lint.

The pipeline runs for real (the engine's OpenAPI export, Biome and Orval) on a scratch workspace
under tmp_path: a copy of what the generator reads, plus the committed output to compare with. The
real tree is never written.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from mage_engine.api.openapi import openapi_document

SCRIPT = Path(__file__).resolve().parents[2] / "gen_client.py"
REPO_ROOT = SCRIPT.parents[2]

OPENAPI_JSON = Path("apps/web/openapi.json")
GENERATED = Path("apps/web/src/shared/api/generated")

# What the generator reads. `node_modules` is linked rather than copied.
INPUT_FILES = [
    Path("biome.json"),
    Path("apps/web/package.json"),
    Path("apps/web/orval.config.ts"),
    Path("apps/web/tsconfig.json"),
    Path("apps/web/tsconfig.app.json"),
    Path("apps/web/tsconfig.node.json"),
    Path("apps/web/tsconfig.e2e.json"),
]
API_SOURCES = Path("apps/web/src/shared/api")


def copy_committed_workspace(target: Path) -> Path:
    """The generator's inputs and its committed output, as they are in the repository."""
    for relative in [*INPUT_FILES, OPENAPI_JSON]:
        (target / relative).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / relative, target / relative)
    shutil.copytree(REPO_ROOT / API_SOURCES, target / API_SOURCES)
    (target / "node_modules").symlink_to(REPO_ROOT / "node_modules")
    (target / "apps/web/node_modules").symlink_to(REPO_ROOT / "apps/web/node_modules")
    return target


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    return copy_committed_workspace(tmp_path / "workspace")


def run_gen_client(workspace: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(workspace), *args],
        check=False,
        capture_output=True,
        text=True,
        timeout=300,
    )


def snapshot(workspace: Path) -> dict[str, str]:
    """Every file the generator could touch, by relative path, with a digest of its bytes."""
    files = [workspace / OPENAPI_JSON, *(workspace / GENERATED).rglob("*")]
    return {
        str(path.relative_to(workspace)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in files
        if path.is_file()
    }


@pytest.mark.skip(
    reason="ADR 0032: the generated web client is left stale until the app is adapted (mtk-jji)"
)
def test_check_passes_on_fresh_output(workspace: Path) -> None:
    before = snapshot(workspace)

    result = run_gen_client(workspace, "--check")

    assert result.returncode == 0, result.stdout + result.stderr
    assert snapshot(workspace) == before


def test_check_reports_stale_files_and_writes_nothing(workspace: Path) -> None:
    generated = workspace / GENERATED
    health = next(generated.rglob("health.ts"))
    health.write_text(health.read_text() + "// edited by hand\n")
    next(generated.glob("model/healthOut.ts")).unlink()
    (generated / "model/stray.ts").write_text("export type Stray = never\n")
    (workspace / OPENAPI_JSON).write_text("{}\n")
    before = snapshot(workspace)

    result = run_gen_client(workspace, "--check")

    assert result.returncode == 1
    for stale in [
        str(OPENAPI_JSON),
        str(health.relative_to(workspace)),
        str(GENERATED / "model/healthOut.ts"),
        str(GENERATED / "model/stray.ts"),
    ]:
        assert stale in result.stdout
    assert "mise run gen:client" in result.stdout
    assert snapshot(workspace) == before


@pytest.mark.skip(
    reason="ADR 0032: the generated web client is left stale until the app is adapted (mtk-jji)"
)
def test_openapi_json_is_written_biome_formatted(workspace: Path) -> None:
    committed = snapshot(workspace)
    (workspace / OPENAPI_JSON).write_text("{}\n")
    shutil.rmtree(workspace / GENERATED)

    result = run_gen_client(workspace)

    assert result.returncode == 0, result.stdout + result.stderr
    written = (workspace / OPENAPI_JSON).read_text()
    assert json.loads(written) == openapi_document()
    # Formatted: indented, not the exporter's single line, and Biome has nothing left to change.
    assert written.startswith('{\n  "')
    reformatted = subprocess.run(
        [
            str(REPO_ROOT / "node_modules/.bin/biome"),
            "format",
            "--stdin-file-path",
            str(OPENAPI_JSON),
        ],
        check=True,
        capture_output=True,
        text=True,
        input=written,
        cwd=workspace,
    )
    assert reformatted.stdout == written
    # And the whole client is back, byte for byte, from the document alone.
    assert snapshot(workspace) == committed


def test_a_tool_that_cannot_start_exits_2_with_a_message(workspace: Path) -> None:
    (workspace / "node_modules").unlink()

    result = run_gen_client(workspace)

    assert result.returncode == 2
    assert "Traceback" not in result.stderr
    assert "biome" in result.stderr


def test_a_tool_that_takes_too_long_exits_2_with_a_message(workspace: Path) -> None:
    result = run_gen_client(workspace, "--timeout", "0.001")

    assert result.returncode == 2
    assert "Traceback" not in result.stderr
    assert "timed out" in result.stderr


def test_check_on_a_folder_without_the_client_sources_exits_2_with_a_message(
    tmp_path: Path,
) -> None:
    result = run_gen_client(tmp_path, "--check")

    assert result.returncode == 2
    assert "Traceback" not in result.stderr
    assert result.stderr != ""
