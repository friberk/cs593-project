"""`mage hook` and `mage_infra.mcp.names` must stay light without heavy engine imports."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

_HEAVY_MODULES = (
    "fastapi",
    "uvicorn",
    "mage_engine.api",
    "mage_infra.mcp.server",
    "mage_engine.runtime.engine",
    "mage_engine.settings",
    "dbos",
    "sqlalchemy",
    "mcp",
    "acp",
    "opensysml",
)


def _run_python(code: str, *, env: dict[str, str] | None = None, stdin: str = "") -> str:
    done = subprocess.run(
        [sys.executable, "-c", code],
        input=stdin,
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    return done.stdout.strip()


def test_importing_mcp_names_pulls_nothing_heavy() -> None:
    forbidden = list(
        (*_HEAVY_MODULES, "mage_infra.mcp.model_tools", "mage_core.usecases", "mcp_types")
    )
    code = (
        "import json, sys, mage_infra.mcp.names as n; "
        f"loaded = [m for m in {forbidden!r} if m in sys.modules]; "
        "print(json.dumps({'names': list(n.MODEL_TOOL_NAMES), 'loaded': loaded}))"
    )
    out = json.loads(_run_python(code))
    assert "inspect_code" in out["names"]
    assert "views" in out["names"]
    assert out["loaded"] == []


def test_importing_cli_does_not_import_heavy_modules() -> None:
    code = (
        "import sys, json, mage_engine.cli; "
        f"loaded = [m for m in {list(_HEAVY_MODULES)!r} if m in sys.modules]; "
        "print(json.dumps(loaded))"
    )
    assert json.loads(_run_python(code)) == []


def test_invoking_mage_hook_in_populated_repo_leaves_heavy_modules_unimported(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    mage_dir = repo / ".mage"
    index_dir = mage_dir / "index"
    index_dir.mkdir(parents=True)
    (mage_dir / "meta.json").write_text(
        json.dumps(
            {
                "id": "v1",
                "run_id": "run-1",
                "pass_name": "views",
                "code_version": "cv-1",
                "published_at": "2026-12-07T00:00:00Z",
            }
        ),
        encoding="utf-8",
    )
    (mage_dir / "realizations.json").write_text(
        json.dumps(
            {
                "version_id": "v1",
                "parts": {
                    "Shop::Payments": {
                        "patterns": ["src/payments/**/*.py"],
                        "requirements_count": 2,
                        "verification_cases": ["VerifyCharge"],
                        "violated_verdicts": [],
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    (index_dir / "index.json").write_text(
        json.dumps({"version_label": "cv-1", "kept": ["src/payments/charge.py"]}),
        encoding="utf-8",
    )
    (index_dir / "manifest.json").write_text(
        json.dumps({"src/payments/charge.py": {"ast_hash": "abc"}}),
        encoding="utf-8",
    )
    (repo / "src" / "payments").mkdir(parents=True)
    (repo / "src" / "payments" / "charge.py").write_text("def charge(): pass\n", encoding="utf-8")

    data_dir = tmp_path / "mage_data"
    cases = [
        (
            "claude",
            "session-start",
            {"session_id": "s1", "cwd": str(repo), "source": "startup"},
        ),
        (
            "claude",
            "pre-read",
            {
                "session_id": "s1",
                "cwd": str(repo),
                "tool_name": "Read",
                "tool_input": {"file_path": str(repo / "src/payments/charge.py")},
            },
        ),
        (
            "claude",
            "pre-edit",
            {
                "session_id": "s1",
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": str(repo / "src/payments/charge.py")},
            },
        ),
        (
            "claude",
            "post-tool",
            {
                "session_id": "s1",
                "cwd": str(repo),
                "tool_name": "mcp__mage__inspect_code",
                "tool_input": {"target": "src/payments/charge.py"},
            },
        ),
        (
            "claude",
            "stop",
            {"session_id": "s1", "cwd": str(repo), "stop_hook_active": False},
        ),
        (
            "agy",
            "session-start",
            {"conversationId": "c1", "cwd": str(repo)},
        ),
        (
            "agy",
            "pre-edit",
            {
                "conversationId": "c1",
                "cwd": str(repo),
                "toolCall": {
                    "id": "tc1",
                    "name": "edit_file",
                    "args": {"Path": str(repo / "src/payments/charge.py")},
                },
            },
        ),
    ]

    for idx, (host, event, payload) in enumerate(cases):
        diag_path = tmp_path / f"diag_{idx}.json"
        code = (
            "import os, sys, json; "
            "from pathlib import Path; "
            f"os.environ['MAGE_DATA_DIR'] = {str(data_dir)!r}; "
            "from mage_engine.cli import main; "
            f"sys.argv = ['mage', 'hook', {event!r}, '--host', {host!r}]; "
            "code = 0\n"
            "try:\n"
            "    main()\n"
            "except SystemExit as exc:\n"
            "    code = int(exc.code or 0)\n"
            f"loaded = [m for m in {list(_HEAVY_MODULES)!r} if m in sys.modules]; "
            f"Path({str(diag_path)!r}).write_text("
            "json.dumps({'exit': code, 'loaded': loaded}), encoding='utf-8')\n"
        )
        done = subprocess.run(
            [sys.executable, "-c", code],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            check=True,
        )
        diag = json.loads(diag_path.read_text(encoding="utf-8"))
        assert diag["exit"] == 0, (
            f"{host}/{event} failed: stdout={done.stdout!r} stderr={done.stderr!r}"
        )
        assert diag["loaded"] == [], f"{host}/{event} imported heavy modules: {diag['loaded']}"
        # stdout must be valid JSON
        json.loads(done.stdout)
