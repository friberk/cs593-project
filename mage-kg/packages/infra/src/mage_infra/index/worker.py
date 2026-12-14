"""The index worker: the subprocess body that indexes one repository's folder, away from the engine.

The engine starts it as `python -I -B -m mage_infra.index.worker <request file>`, in the output
folder, with a fixed environment (`worker_environment`), in a session of its own. `main` reads the
request, runs graphify's pipeline over the folder through the graphify adapter, and writes one JSON
line per phase and one outcome line (`mage_infra.index.protocol`) to the engine.

- **The channel.** graphify runs its extraction in child processes that print to the real
  descriptors 1 and 2, which no redirect inside this process catches. So `main` first copies
  descriptor 1 (the engine's pipe) to a private descriptor that no child inherits, and points 1
  and 2 at the log (descriptor 2 is the log file the engine opened). Only this module writes to
  the private descriptor; everything else that is printed lands in the log.
- **The watchdog.** A thread reads stdin until it ends, kills the processes of graphify's pool
  (they would wait for ever for a parent that is gone) and exits at once with status 70: the engine
  never writes to stdin, so it ends only when the engine is gone and a worker never outlives its
  engine.
- **The write guard** (`install_write_guard`): an audit hook that refuses every write into the
  repository's folder. It watches this process only. graphify's own worker processes (fresh
  interpreters) read the repository and write only the cache they are given, in the output
  folder. Audit hooks cannot be removed, so only `main` installs it, and it never runs in an
  engine or a test process.
- A failed attempt is an `IndexFailure` outcome (the folder is not there) or an exit status the
  engine reports; the files an earlier index left in the output folder are only replaced by the
  adapter's final rename. POSIX only.
"""

import multiprocessing
import os
import sys
import threading
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import TYPE_CHECKING, TextIO

from mage_core.index.model import (
    IndexCounts,
    IndexDiagnostics,
    IndexFailure,
    IndexPhase,
    VersionLabel,
)
from mage_core.index.worker import FOLDER_MISSING, Indexed, IndexRequest

from mage_infra.index import protocol

if TYPE_CHECKING:
    from mage_indexing.graphify_adapter import IndexReport

WATCHDOG_EXIT = 70
"""The worker's exit status when its stdin ends: the engine is gone."""

_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC
_WRITE_MODES = frozenset("wax+")

# Each audit event that changes the file system, with the position of every path it changes and of
# the `dir_fd` that path is relative to (`None`: it takes none). A `rename` changes both its ends.
type _Change = tuple[int, int | None]
_CHANGES: dict[str, tuple[_Change, ...]] = {
    "os.mkdir": ((0, 2),),
    "os.mkfifo": ((0, 2),),
    "os.mknod": ((0, 3),),
    "os.chmod": ((0, 2),),
    "os.chown": ((0, 3),),
    "os.utime": ((0, 3),),
    "os.rmdir": ((0, 1),),
    "os.remove": ((0, 1),),
    "os.truncate": ((0, None),),
    "os.rename": ((0, 2), (1, 3)),
    "os.link": ((0, 2), (1, 3)),
    "os.symlink": ((1, 2),),
    "shutil.rmtree": ((0, 1),),
}


class WriteRefused(BaseException):
    """The write guard refused a change inside the repository. A `BaseException`, so no
    `except Exception` on the way can swallow it."""


class _WriteGuard:
    """The audit hook `install_write_guard` installs. A path is compared as written (made
    absolute) and resolved (symlinks followed), and the guard refuses the change when either lies
    inside the repository and outside every allowed folder. A relative path is read against the
    working folder. A path relative to a `dir_fd` cannot be placed, so it is let through: the
    only changes made that way are inside folders the worker was given (`shutil.rmtree` names its
    top folder in its own event first, so it is judged there)."""

    def __init__(self, folder: Path, allow: Iterable[Path]) -> None:
        self._repository = _spellings([folder])
        self._allowed = _spellings(allow)

    def __call__(self, event: str, args: tuple[object, ...]) -> None:
        if event == "open":
            if _opens_for_writing(args[1], args[2]):
                self._check(event, args[0], None)
            return
        for position, dir_fd in _CHANGES.get(event, ()):
            self._check(event, _at(args, position), _at(args, dir_fd))

    def _check(self, event: str, path: object, dir_fd: object) -> None:
        if path is None or isinstance(path, int):  # an open file, which no path names
            return
        try:
            text = os.fsdecode(path)  # pyright: ignore[reportArgumentType] - str, bytes or a PathLike
        except TypeError:
            return
        if dir_fd is not None and not os.path.isabs(text):
            return
        if any(
            self._refuses(spelling) for spelling in (os.path.abspath(text), os.path.realpath(text))
        ):
            raise WriteRefused(f"refused: {event} {text}")

    def _refuses(self, path: str) -> bool:
        return _under(path, self._repository) and not _under(path, self._allowed)


def install_write_guard(folder: Path, *, allow: Iterable[Path] = ()) -> None:
    """Refuses, from now on and in this whole process, every write into `folder` (`WriteRefused`):
    opens for writing, and creating, deleting, renaming, linking and changing files and folders.
    `allow` names folders inside it that stay writable (the index's own, when it lives there)."""
    sys.addaudithook(_WriteGuard(folder, allow))


def _at(args: tuple[object, ...], position: int | None) -> object:
    return args[position] if position is not None and position < len(args) else None


def _opens_for_writing(mode: object, flags: object) -> bool:
    if isinstance(flags, int) and flags & _WRITE_FLAGS:
        return True
    return isinstance(mode, str) and not _WRITE_MODES.isdisjoint(mode)


def _spellings(folders: Iterable[Path]) -> tuple[str, ...]:
    """Each folder as written (made absolute) and resolved."""
    names = {os.path.abspath(folder) for folder in folders}
    return tuple(sorted(names | {os.path.realpath(name) for name in names}))


def _under(path: str, folders: Iterable[str]) -> bool:
    return any(path == folder or path.startswith(folder.rstrip("/") + "/") for folder in folders)


def main(argv: list[str]) -> int:
    """Indexes the request `argv` names, tells the engine, and returns the exit status (0 whenever
    an outcome was written, a failure included). Installs what is process-wide (the channel, the
    watchdog, the write guard), so it runs only as the process entry."""
    (request_file,) = argv
    channel = _claim_the_channels()
    threading.Thread(target=_watch_stdin, name="stdin watchdog", daemon=True).start()
    request = protocol.read_request(Path(request_file))
    install_write_guard(Path(request.folder), allow=[Path(request.out_dir)])
    outcome = _index(request, lambda phase: _say(channel, protocol.phase_line(phase)))
    _say(channel, protocol.outcome_line(outcome))
    return 0


def _claim_the_channels() -> TextIO:
    """Returns the file the worker's lines go to, on a private copy of the engine's pipe (not
    inherited by any child), and points descriptors 1 and 2 at the log."""
    channel = os.dup(1)  # a new descriptor is not inherited
    os.dup2(2, 1)
    return os.fdopen(channel, "w", encoding="utf-8")


def _say(channel: TextIO, line: str) -> None:
    channel.write(line)
    channel.flush()


def _watch_stdin() -> None:
    while os.read(0, 65536):  # never a buffered read: one would abort the interpreter at exit
        pass
    for child in multiprocessing.active_children():  # a pool's processes wait for ever for a parent
        child.kill()  # that is gone (graphify's extraction runs in one)
    os._exit(WATCHDOG_EXIT)


def _index(request: IndexRequest, on_phase: Callable[[IndexPhase], None]) -> Indexed | IndexFailure:
    folder = Path(request.folder)
    if not folder.is_dir():
        return FOLDER_MISSING
    # imported only now: graphify must find the channels claimed, since it prints on import too
    from mage_indexing.graphify_adapter import build_index

    return _indexed(build_index(folder, Path(request.out_dir), on_phase=on_phase))


def _indexed(report: IndexReport) -> Indexed:
    walk = report.walk
    return Indexed(
        version_label=VersionLabel(report.version_label),
        graphify_version=report.graphify_version,
        counts=IndexCounts(
            files=len(walk.kept),
            code_files=len(walk.code),
            nodes=report.nodes,
            relations=report.relations,
            relations_dropped=report.relations_dropped,
            rationale_stripped=report.rationale_stripped,
            failed_sources=report.failed_sources,
            skipped_sources=report.skipped_sources,
        ),
        diagnostics=IndexDiagnostics(
            unclassified=walk.unclassified,
            sensitive=walk.sensitive,
            ignored=walk.ignored,
            pruned_dirs=walk.pruned_dirs,
            walk_errors=walk.walk_errors,
        ),
        kept=walk.kept,
        report_sha256=getattr(report, "report_sha256", None),
        manifest_sha256=getattr(report, "manifest_sha256", None),
        digests_sha256=getattr(report, "digests_sha256", None),
        graph_sha256=getattr(report, "graph_sha256", None),
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
