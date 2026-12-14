"""The checker the engine holds, finding the real Java and the real jar by itself and bounding the
JVM's heap."""

import subprocess
from pathlib import Path

import pytest
from mage_core.testing.specs import FIXTURES
from mage_infra.specs import LocatedSpecChecker, default_jar

REPOSITORY = Path(__file__).resolve().parents[4]


def _java() -> Path:
    """The Java that mise gives this repository, as a program on a path of its own."""
    found = subprocess.run(
        ["mise", "which", "java"], cwd=REPOSITORY, capture_output=True, text=True, check=False
    )
    if found.returncode != 0 or not default_jar().is_file():
        pytest.fail("Java for the TLA+ tools is missing: run `mise install` once")
    return Path(found.stdout.strip())


async def test_java_found_on_the_path_and_the_default_jar_check_a_module_within_a_bounded_heap(
    tmp_path: Path,
) -> None:
    java = _java()
    checker = LocatedSpecChecker(tmp_path / "work", heap_mb=512, environ={"PATH": str(java.parent)})
    fixture = FIXTURES["Counter"]

    run = await checker.check(fixture.files, "Counter", fixture.config, deadline_s=60.0)

    assert (run.outcome, run.states) == ("holds", 4)
