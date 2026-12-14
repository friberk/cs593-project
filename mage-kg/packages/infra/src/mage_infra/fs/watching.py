"""`WatchfilesWatcher`: a repository folder watched by `watchfiles` in a thread of its own.

One daemon thread per repository (`watch <folder>`) runs `watchfiles.watch`, never anyio's or the
default executor's threads: a watch lives as long as the repository does and must not take a worker
that other work waits for. Stopping sets a `threading.Event` that the Rust watcher polls every
`step_ms`, so the thread ends within `step_ms` plus one poll.

- The filter is `watch_filter=None`: watchfiles' default drops `.git` and `node_modules`, and
  `is_relevant` alone decides what is reported.
- `step_ms` is the quiet interval that closes a batch, and `debounce_ms` only the longest a batch
  may grow. The watcher forwards every batch that holds a relevant path; the quiet period the
  indexer wants is the indexer's.
- **Readiness.** `watchfiles.watch` builds its Rust watcher, which establishes the native watch,
  before it yields anything. `yield_on_timeout` makes its first yield an empty tick after
  `_TICK_MS` when nothing changed, so the first yield of any kind means "watching", and `start`
  returns then. A write made right after it was reported in 500 of 500 trials on macOS FSEvents.
- Any exception in the thread (`ENOSPC` from inotify, a missing folder, which watchfiles itself
  ignores once `ignore_permission_denied` is set), or a watch that returns without being stopped,
  is logged at WARNING, reported as `limited` and ends the thread; nothing more is reported. The
  indexer starts a new watch every minute while the watch is limited, so a folder that keeps
  failing is logged at WARNING only for its first failure, and at DEBUG after, until a watch of it
  succeeds again.
"""

import asyncio
import contextlib
import logging
import threading
from collections.abc import Callable, Collection
from pathlib import Path

import watchfiles
from mage_core.watching import OnNotice, Updates, Watch, WatchNotice, WatchTarget, is_relevant

logger = logging.getLogger(__name__)

_TICK_MS = 100
"""The longest the Rust watcher waits for a change before `watch` yields an empty tick."""


class _Failures:
    """Which folders' last watch failed, so a failure that repeats is logged once (the watch
    threads share it)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._failing: set[Path] = set()

    def failed(self, folder: Path, error: Exception) -> None:
        with self._lock:
            first = folder not in self._failing
            self._failing.add(folder)
        logger.log(
            logging.WARNING if first else logging.DEBUG, "watching %s failed: %r", folder, error
        )

    def succeeded(self, folder: Path) -> None:
        with self._lock:
            self._failing.discard(folder)


class WatchfilesWatcher:
    """A `FolderWatcher` on `watchfiles`."""

    def __init__(self, *, debounce_ms: int = 1000, step_ms: int = 50) -> None:
        self._debounce_ms = debounce_ms
        self._step_ms = step_ms
        self._failures = _Failures()

    async def start(self, target: WatchTarget, on_notice: OnNotice) -> Watch:
        watch = _WatchfilesWatch(
            target, on_notice, self._debounce_ms, self._step_ms, self._failures
        )
        await watch.begin()
        return watch


class _WatchfilesWatch:
    def __init__(
        self,
        target: WatchTarget,
        on_notice: OnNotice,
        debounce_ms: int,
        step_ms: int,
        failures: _Failures,
    ) -> None:
        self._target = target
        self._failures = failures
        self._on_notice = on_notice
        self._debounce_ms = debounce_ms
        self._step_ms = step_ms
        self._loop = asyncio.get_running_loop()
        self._ignored: frozenset[str] = frozenset()
        self._updates: Updates = "live"
        self._closed = False
        self._stop = threading.Event()
        self._watching = asyncio.Event()
        self._ended = asyncio.Event()
        self._thread = threading.Thread(
            target=self._run, name=f"watch {target.folder}", daemon=True
        )

    @property
    def updates(self) -> Updates:
        return self._updates

    def ignore(self, prefixes: Collection[str]) -> None:
        self._ignored = frozenset(prefixes)

    async def begin(self) -> None:
        self._thread.start()
        try:
            await self._watching.wait()
        except BaseException:
            await self.stop()
            raise

    async def stop(self) -> None:
        self._closed = True
        self._stop.set()
        await self._ended.wait()
        self._thread.join()  # the thread has posted its last signal: it is ending now

    def _run(self) -> None:
        try:
            _require_folder(self._target.folder)
            ready = False
            for changes in watchfiles.watch(
                self._target.folder,
                watch_filter=None,
                debounce=self._debounce_ms,
                step=self._step_ms,
                stop_event=self._stop,
                rust_timeout=_TICK_MS,
                yield_on_timeout=True,
                debug=False,
                raise_interrupt=False,
                ignore_permission_denied=True,
            ):
                if not ready:
                    ready = True
                    self._failures.succeeded(self._target.folder)
                    self._post(self._watching.set)
                relevant = sorted(
                    {
                        path
                        for _change, path in changes
                        if is_relevant(path, self._target, self._ignored)
                    }
                )
                if relevant:
                    self._post(self._deliver, WatchNotice(tuple(relevant), "live"))
            if not self._stop.is_set():
                raise RuntimeError("the watch ended without being stopped")
        except Exception as error:
            self._failures.failed(self._target.folder, error)
            self._post(self._deliver, WatchNotice((), "limited"))
        finally:
            self._post(self._watching.set)
            self._post(self._ended.set)

    def _post(self, callback: Callable[..., object], *arguments: WatchNotice) -> None:
        # the loop may be gone when the thread ends after a loop that was closed without a stop
        with contextlib.suppress(RuntimeError):
            self._loop.call_soon_threadsafe(callback, *arguments)

    def _deliver(self, notice: WatchNotice) -> None:
        if self._closed or self._updates == "limited":
            return
        if notice.updates == "limited":
            self._updates = "limited"
        self._on_notice(notice)


def _require_folder(folder: Path) -> None:
    # `ignore_permission_denied` also makes watchfiles skip a path that does not exist, so a
    # missing folder would be watched in silence instead of failing
    if not folder.is_dir():
        raise FileNotFoundError(f"{folder} is not a folder")
