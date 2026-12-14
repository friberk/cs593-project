"""Test support for the index worker: a folder's fingerprint, and stand-ins for its interpreter.

`fingerprint` records every entry of a folder (kind, size, modification time, and for a file its
content hash), so a test can show that nothing in a repository changed.

The stand-ins are executables to pass as `SubprocessIndexWorker(python=...)`; the worker runs
`[python, "-I", "-B", "-m", "mage_infra.index.worker", <request file>]` in the attempt's folder.
- `script_python` runs a script of the test's, and no worker at all;
- `adapter_python` runs the real worker (`mage_infra.index.worker`) with its adapter swapped for a
  module whose `build_index` is the test's code, so lifecycle and protocol tests need no graphify.

This is test support: production code never imports it.
"""

import hashlib
import os
import stat
import sys
from pathlib import Path

type Fingerprint = dict[str, tuple[str, int, int, str]]


def fingerprint(folder: Path) -> Fingerprint:
    """Every entry under `folder` (the folder itself excluded), by relative path."""
    entries: Fingerprint = {}
    for directory, names, files in os.walk(folder):
        for name in [*names, *files]:
            path = Path(directory, name)
            info = path.lstat()
            kind = "dir" if stat.S_ISDIR(info.st_mode) else "link" if path.is_symlink() else "file"
            digest = hashlib.sha256(path.read_bytes()).hexdigest() if kind == "file" else ""
            entries[str(path.relative_to(folder))] = (kind, info.st_size, info.st_mtime_ns, digest)
    return entries


def script_python(folder: Path, name: str, body: str) -> str:
    """An executable in `folder` that runs `body` as Python instead of the worker. `REQUEST` is the
    request file it was given (a `pathlib.Path`), and `os`, `signal`, `sys`, `json`, `time` and
    `pathlib` are imported."""
    return _executable(
        folder / name,
        "import json, os, pathlib, signal, sys, time\n"
        f"REQUEST = pathlib.Path(sys.argv[-1])\n{body}\n",
    )


_BOOT = """
import runpy, sys, types
adapter = types.ModuleType("mage_indexing.graphify_adapter")
exec(compile({adapter!r}, "<adapter>", "exec"), adapter.__dict__)
sys.modules["mage_indexing.graphify_adapter"] = adapter
runpy.run_module("mage_infra.index.worker", run_name="__main__", alter_sys=True)
"""


def adapter_python(folder: Path, name: str, adapter: str) -> str:
    """An executable in `folder` that runs the real worker, started in the same way, with the
    module `mage_indexing.graphify_adapter` replaced by the code in `adapter` (which defines
    `build_index(root, out_dir, *, on_phase)` and returns an object with the attributes of an
    `IndexReport`)."""
    boot = _BOOT.format(adapter=adapter)
    return _executable(
        folder / name,
        f"import os, sys\nreal = {sys.executable!r}\n"
        f"os.execv(real, [real, '-I', '-B', '-c', {boot!r}, sys.argv[-1]])\n",
    )


def _executable(path: Path, body: str) -> str:
    path.write_text(f"#!{sys.executable}\n{body}", "utf-8")
    path.chmod(0o755)
    return str(path)
