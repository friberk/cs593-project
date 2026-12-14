"""At most `jvms` Java programs of one checker run at once, whatever the number of checks asked
for together.

The Java here is a script that marks itself running for a moment and records how many were
running when it started, so no JVM runs. The moment is the stand-in's work, not a wait of the
test: the test waits on the checks themselves."""

import asyncio
import stat
from pathlib import Path

from mage_core.specs import SpecConfig
from mage_core.sysml import SysmlDocument
from mage_infra.specs import TlcSpecChecker
from mage_infra.specs.tlc import MAX_JVMS

MODULE = SysmlDocument("Counter.tla", "---- MODULE Counter ----\nVARIABLE x\n====\n")


def _counting_java(folder: Path) -> tuple[Path, Path]:
    """A Java that, while it runs, holds a marker in `folder/running`, and appends to `counts`
    how many markers there were when it started."""
    running = folder / "running"
    running.mkdir()
    counts = folder / "counts"
    java = folder / "java"
    java.write_text(
        "#!/bin/sh\n"
        f'touch "{running}/$$"\n'
        f'ls "{running}" | wc -l >> "{counts}"\n'
        "sleep 0.3\n"
        f'rm "{running}/$$"\n',
        encoding="utf-8",
    )
    java.chmod(java.stat().st_mode | stat.S_IXUSR)
    return java, counts


async def _check_at_once(tmp_path: Path, checks: int, **options: int) -> list[int]:
    java, counts = _counting_java(tmp_path)
    checker = TlcSpecChecker(java, tmp_path / "tla2tools.jar", tmp_path / "work", **options)
    config = SpecConfig("Counter", "SPECIFICATION Spec\n")
    await asyncio.gather(
        *(checker.check([MODULE], "Counter", config, deadline_s=30) for _ in range(checks))
    )
    return [int(line) for line in counts.read_text(encoding="utf-8").split()]


async def test_no_more_jvms_than_the_bound_run_at_once(tmp_path: Path) -> None:
    started = await _check_at_once(tmp_path, MAX_JVMS + 2)

    assert len(started) == MAX_JVMS + 2
    assert max(started) <= MAX_JVMS


async def test_a_checker_may_be_given_a_bound_of_its_own(tmp_path: Path) -> None:
    started = await _check_at_once(tmp_path, 3, jvms=1)

    assert started == [1, 1, 1]


def test_the_bound_is_four_by_default() -> None:
    """Four JVMs of the engine's 2,048 MB heap each are 8 GB of heap at most (`MAGE_TLA_HEAP_MB`
    times `MAX_JVMS`), within a 16 GB machine with the engine and its agents beside them."""
    assert MAX_JVMS == 4
