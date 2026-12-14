"""Every fenced `sysml` and `tla` block in the first-party derivation skills must parse cleanly
under real `OpenSysmlTool` and real SANY (`TlcSpecChecker`). Short anti-pattern or gotcha
fragments belong in plain `text` or untagged fences so every executable example stays valid.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from mage_core.sysml import SysmlDocument
from mage_infra.skills import packaged_skills_root
from mage_infra.specs import TlcSpecChecker, default_jar
from mage_infra.sysml import OpenSysmlTool
from mage_modeling.library import MAGE_FILE, MAGE_SYSML

REPO = Path(__file__).resolve().parents[4]
GOLDENS = REPO / "packages" / "modeling" / "tests" / "data" / "toy_skeleton"
JAR = default_jar()
pytestmark = pytest.mark.integration

_FENCE = re.compile(r"^```(?P<lang>sysml|tla)\n(?P<body>.*?)^```$", re.MULTILINE | re.DOTALL)
_TLA_MODULE = re.compile(r"----\s+MODULE\s+([A-Za-z0-9_]+)\s+----")


def _java() -> Path:
    found = subprocess.run(
        ["mise", "which", "java"], cwd=REPO, capture_output=True, text=True, check=False
    )
    if found.returncode != 0 or not JAR.is_file():
        pytest.fail("Java for the TLA+ tools is missing: run `mise install` once")
    return Path(found.stdout.strip())


def _examples(lang: str) -> list[tuple[str, str]]:
    root = packaged_skills_root()
    blocks: list[tuple[str, str]] = []
    for skill in ("mage-sysml-v2", "mage-spec-generation", "mage-code-analysis"):
        for md in sorted((root / skill).rglob("*.md")):
            text = md.read_text(encoding="utf-8")
            rel = md.relative_to(root).as_posix()
            for idx, match in enumerate(_FENCE.finditer(text), start=1):
                if match.group("lang") == lang:
                    blocks.append((f"{rel}#{idx}", match.group("body")))
    return blocks


@pytest.fixture
async def tool() -> AsyncIterator[OpenSysmlTool]:
    started = await OpenSysmlTool.start()
    try:
        yield started
    finally:
        await started.close()


@pytest.fixture
def tlc(tmp_path: Path) -> TlcSpecChecker:
    return TlcSpecChecker(java=_java(), jar=JAR, work=tmp_path / "work")


async def test_all_fenced_sysml_examples_in_skills_parse_cleanly(tool: OpenSysmlTool) -> None:
    blocks = _examples("sysml")
    assert any(label.startswith("mage-sysml-v2/") for label, _ in blocks)
    mage_lib = SysmlDocument(MAGE_FILE, MAGE_SYSML)
    for label, body in blocks:
        problems = await tool.check([mage_lib, SysmlDocument("skill_example.sysml", body)])
        assert problems == (), f"{label} failed OpenSysmlTool check: {problems}"


async def test_all_fenced_tla_examples_in_skills_pass_sany(tlc: TlcSpecChecker) -> None:
    blocks = _examples("tla")
    assert any(label.startswith("mage-spec-generation/") for label, _ in blocks)
    billing_state = SysmlDocument(
        "BillingState.tla", (GOLDENS / "BillingState.tla").read_text("utf-8")
    )
    for label, body in blocks:
        module_match = _TLA_MODULE.search(body)
        assert module_match is not None, f"{label} must declare a valid `---- MODULE <Name> ----`"
        module = module_match.group(1)
        files = (
            (billing_state, SysmlDocument("BillingFill.tla", body))
            if module == "BillingFill"
            else (SysmlDocument(f"{module}.tla", body),)
        )
        reading = await tlc.read(files, module)
        assert reading.operators or reading.variables or reading.constants, (
            f"{label} produced empty SANY reading"
        )
