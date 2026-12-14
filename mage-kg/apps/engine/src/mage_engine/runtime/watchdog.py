"""The parent watchdog: a spawned engine stops when its parent's end of stdin closes.

A Tauri shell killed by SIGTERM or SIGKILL never runs its exit hook, but the kernel still closes
the pipe it held, so stdin reaching EOF is the one signal that always arrives (Phase 2 spike).
"""

import logging
import os
import sys
import threading
from collections.abc import Callable

logger = logging.getLogger(__name__)


def _read_until_eof(on_eof: Callable[[], None]) -> None:
    try:
        fd = sys.stdin.fileno()
        while os.read(fd, 4096):
            pass
    except (AttributeError, OSError, ValueError) as exc:  # no stdin, or it is already closed
        logger.info("parent watchdog cannot read stdin (%s); treating it as closed", exc)
    logger.info("stdin closed: the parent is gone, stopping the engine")
    on_eof()


def watch_stdin(on_eof: Callable[[], None]) -> threading.Thread:
    """Start a daemon thread that calls `on_eof` once stdin reaches end of file."""
    thread = threading.Thread(
        target=_read_until_eof, args=(on_eof,), name="parent-watchdog", daemon=True
    )
    thread.start()
    return thread
