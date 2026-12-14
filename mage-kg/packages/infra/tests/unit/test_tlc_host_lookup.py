"""Java looks this host's name up in a hosts file of the run's own, which names it, so that a
host whose name the system cannot resolve does not stall every JVM's start (TLC asks for the
local host; on this machine Java's look-up took 5.0 s a start, measured 2026-11-30).

The Java here is a script that records its arguments and the hosts file it was pointed at, so no
JVM runs."""

import socket
import stat
from pathlib import Path

from mage_core.specs import SpecConfig
from mage_core.sysml import SysmlDocument
from mage_infra.specs import TlcSpecChecker

MODULE = SysmlDocument("Counter.tla", "---- MODULE Counter ----\nVARIABLE x\n====\n")
PROPERTY = "-Djdk.net.hosts.file="


def _recording_java(folder: Path) -> tuple[Path, Path]:
    log = folder / "started.txt"
    java = folder / "java"
    java.write_text(
        "#!/bin/sh\n"
        f'echo "$@" >> {log}\n'
        'for arg in "$@"; do\n'
        f'  case "$arg" in {PROPERTY}*) cat "${{arg#{PROPERTY}}}" >> {log};; esac\n'
        "done\n",
        encoding="utf-8",
    )
    java.chmod(java.stat().st_mode | stat.S_IXUSR)
    return java, log


async def test_every_java_start_resolves_this_hosts_name_from_its_own_hosts_file(
    tmp_path: Path,
) -> None:
    java, log = _recording_java(tmp_path)
    checker = TlcSpecChecker(java, tmp_path / "tla2tools.jar", tmp_path / "work")

    await checker.check(
        [MODULE], "Counter", SpecConfig("Counter", "SPECIFICATION Spec\n"), deadline_s=30
    )

    arguments, *hosts = log.read_text(encoding="utf-8").splitlines()
    assert PROPERTY in arguments
    assert f"127.0.0.1 {socket.gethostname()}" in hosts
    assert "127.0.0.1 localhost" in hosts
