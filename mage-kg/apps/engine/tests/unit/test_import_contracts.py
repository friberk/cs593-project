"""The import-linter contract that keeps `mage_engine.testing` out of production names every
production module of the engine: a module it misses could import the test support unseen."""

import ast
import pkgutil
import re
import tomllib
from pathlib import Path
from typing import Any

import mage_engine

_PYPROJECT = Path(__file__).resolve().parents[4] / "pyproject.toml"
_CONTRACT = "The engine never imports its own test support"


def test_the_test_support_ban_covers_every_production_module_of_the_engine() -> None:
    config = tomllib.loads(_PYPROJECT.read_text())
    contracts = config["tool"]["importlinter"]["contracts"]
    contract = next(c for c in contracts if c["name"] == _CONTRACT)
    production = {
        f"mage_engine.{module.name}"
        for module in pkgutil.iter_modules(mage_engine.__path__)
        if module.name != "testing"
    }

    assert contract["forbidden_modules"] == ["mage_engine.testing"]
    assert set(contract["source_modules"]) == production


IO_LIBRARIES = {"acp", "opensysml", "mcp"}
"""The agent and SysML libraries, which belong to adapters in `mage_infra`."""

REMOVED_LIBRARIES = {
    "deepagents",
    "dulwich",
    "langchain",
    "langchain_core",
    "langchain_openai",
    "langgraph",
    "openai",
}
"""The libraries of the removed runners and git model store: no module imports one, no package
depends on one, and the IO contract no longer names them."""

_ROOT = _PYPROJECT.parent


def contract_named(name: str) -> dict[str, Any]:
    config = tomllib.loads(_PYPROJECT.read_text())
    return next(c for c in config["tool"]["importlinter"]["contracts"] if c["name"] == name)


def test_core_indexing_and_modeling_may_not_import_the_agent_and_store_libraries() -> None:
    contract = contract_named("Core, indexing and modeling do no IO")

    assert set(contract["forbidden_modules"]) >= IO_LIBRARIES


def test_the_io_contract_names_no_removed_library() -> None:
    contract = contract_named("Core, indexing and modeling do no IO")

    assert not set(contract["forbidden_modules"]) & REMOVED_LIBRARIES


def _imported(source: Path) -> set[str]:
    tree = ast.parse(source.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module.split(".")[0])
    return names


def test_no_module_of_the_workspace_imports_a_removed_library() -> None:
    importing = {
        path.relative_to(_ROOT).as_posix(): found
        for folder in ("apps", "packages", "scripts")
        for path in (_ROOT / folder).rglob("*.py")
        if "node_modules" not in path.parts and "skills_data" not in path.parts
        if (found := _imported(path) & REMOVED_LIBRARIES)
    }

    assert importing == {}


def test_no_package_of_the_workspace_depends_on_a_removed_library() -> None:
    names = {name.replace("_", "-") for name in REMOVED_LIBRARIES} | {"langgraph-checkpoint-sqlite"}
    depending = {
        pyproject.relative_to(_ROOT).as_posix(): sorted(
            dependency
            for dependency in tomllib.loads(pyproject.read_text())["project"].get(
                "dependencies", []
            )
            if re.split(r"[=<>!~\[ ;]", dependency, maxsplit=1)[0] in names
        )
        for pyproject in (_ROOT / "packages").glob("*/pyproject.toml")
    }

    assert {path: found for path, found in depending.items() if found} == {}
