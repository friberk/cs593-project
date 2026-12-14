"""The JVM's heap is bounded when the adapter is given a size, and left to Java when it is not.

The Java here is a script that records how it was started, so no JVM runs."""

import stat
from pathlib import Path

from mage_core.specs import SpecConfig
from mage_core.sysml import SysmlDocument
from mage_infra.specs import TlcSpecChecker

MODULE = SysmlDocument("Counter.tla", "---- MODULE Counter ----\nVARIABLE x\n====\n")


def _recording_java(folder: Path) -> tuple[Path, Path]:
    log = folder / "started.txt"
    java = folder / "java"
    java.write_text(f'#!/bin/sh\necho "$@" >> {log}\n', encoding="utf-8")
    java.chmod(java.stat().st_mode | stat.S_IXUSR)
    return java, log


async def _started_with(tmp_path: Path, **options: int) -> str:
    java, log = _recording_java(tmp_path)
    checker = TlcSpecChecker(java, tmp_path / "tla2tools.jar", tmp_path / "work", **options)
    await checker.check(
        [MODULE], "Counter", SpecConfig("Counter", "SPECIFICATION Spec\n"), deadline_s=30
    )
    return log.read_text(encoding="utf-8")


async def test_the_jvm_is_given_the_heap_size_it_is_bounded_to(tmp_path: Path) -> None:
    started = await _started_with(tmp_path, heap_mb=1536)

    assert started.startswith("-Xmx1536m ")


async def test_without_a_size_the_jvm_keeps_its_own_default(tmp_path: Path) -> None:
    started = await _started_with(tmp_path)

    assert "-Xmx" not in started
