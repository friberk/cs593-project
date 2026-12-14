"""Test support for the `IndexWorker` port: an in-memory fake and the contract every worker meets.

Each adapter's tests subclass `IndexWorkerContract` as `Test<Adapter>Contract` and override
`worker`, `repository_folder` and `out_dir`.
"""

import asyncio
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from mage_core.index.model import (
    IndexCounts,
    IndexDiagnostics,
    IndexFailure,
    IndexPhase,
    VersionLabel,
)
from mage_core.index.worker import FOLDER_MISSING, Indexed, IndexRequest, IndexWorker

PHASES: tuple[IndexPhase, ...] = ("walk", "extract", "build", "analyse", "write")
FILES = ("graph.json", "report.md", "manifest.json")
"""What a worker leaves in `out_dir` when it indexes a folder."""


def a_request(repository_folder: Path, out_dir: Path, attempt_id: str = "att_1") -> IndexRequest:
    return IndexRequest(attempt_id, "r1", str(repository_folder), str(out_dir))


def an_indexed(label: str = "v1") -> Indexed:
    return Indexed(
        version_label=VersionLabel(label),
        graphify_version="0.9.105",
        counts=IndexCounts(
            files=2,
            code_files=1,
            nodes=3,
            relations=2,
            relations_dropped=0,
            rationale_stripped=0,
            failed_sources=0,
            skipped_sources=0,
        ),
        diagnostics=IndexDiagnostics(
            unclassified=(), sensitive=(), ignored=(), pruned_dirs=(), walk_errors=()
        ),
        kept=("main.py", "README.md"),
    )


def _is_folder(folder: str) -> bool:
    return Path(folder).is_dir()


def _write_files(out_dir: str) -> None:
    folder = Path(out_dir)
    folder.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        (folder / name).write_text("{}\n", encoding="utf-8")


def names_in(folder: Path) -> set[str]:
    """The names directly in `folder`: what a worker left there."""
    return {entry.name for entry in folder.iterdir()}


def _open_gate() -> asyncio.Event:
    gate = asyncio.Event()
    gate.set()
    return gate


@dataclass
class FakeIndexWorker:
    """An `IndexWorker` that does what a real one shows from outside: it reports its phases,
    writes the three files into `out_dir` and answers `an_indexed()`, or `FOLDER_MISSING` when the
    folder is not there.

    `script` queues outcomes to answer instead, one per run, in order: a scripted run reports its
    phases and answers as told, and touches no disk; a scripted exception is raised instead of
    answered, as a worker that cannot make its output folder would. `hold` makes a run wait, after
    its first phase, until `release`. `cancelled` counts the runs cancelled before they ended.
    """

    phases: tuple[IndexPhase, ...] = PHASES
    requests: list[IndexRequest] = field(default_factory=list[IndexRequest])
    cancelled: int = 0
    _scripted: deque[Indexed | IndexFailure | Exception] = field(
        default_factory=deque[Indexed | IndexFailure | Exception]
    )
    _gate: asyncio.Event = field(default_factory=_open_gate)

    @property
    def runs(self) -> int:
        return len(self.requests)

    def script(self, *outcomes: Indexed | IndexFailure | Exception) -> None:
        self._scripted.extend(outcomes)

    def hold(self) -> None:
        self._gate.clear()

    def release(self) -> None:
        self._gate.set()

    async def run(
        self, request: IndexRequest, *, on_phase: Callable[[IndexPhase], None]
    ) -> Indexed | IndexFailure:
        self.requests.append(request)
        scripted = self._scripted.popleft() if self._scripted else None
        if scripted is None and not _is_folder(request.folder):
            return FOLDER_MISSING
        phases = iter(self.phases)
        first = next(phases, None)
        if first is not None:
            on_phase(first)
        try:
            await self._gate.wait()
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        for phase in phases:
            on_phase(phase)
        if isinstance(scripted, Exception):
            raise scripted
        if scripted is not None:
            return scripted
        _write_files(request.out_dir)
        return an_indexed()


class IndexWorkerContract:
    """Behaviour every `IndexWorker` must show."""

    @pytest.fixture
    def worker(self) -> IndexWorker:
        raise NotImplementedError("override with a worker")

    @pytest.fixture
    def repository_folder(self) -> Path:
        raise NotImplementedError("override with a folder that holds a few source files")

    @pytest.fixture
    def out_dir(self) -> Path:
        raise NotImplementedError("override with a path in a temporary folder, free to write to")

    async def test_a_folder_is_indexed_and_its_files_are_written(
        self, worker: IndexWorker, repository_folder: Path, out_dir: Path
    ) -> None:
        outcome = await worker.run(
            a_request(repository_folder, out_dir), on_phase=lambda phase: None
        )

        assert isinstance(outcome, Indexed)
        assert outcome.kept
        assert set(FILES) <= names_in(out_dir)

    async def test_the_phases_arrive_in_order(
        self, worker: IndexWorker, repository_folder: Path, out_dir: Path
    ) -> None:
        seen: list[IndexPhase] = []

        await worker.run(a_request(repository_folder, out_dir), on_phase=seen.append)

        assert seen == ["walk", "extract", "build", "analyse", "write"]

    async def test_a_missing_folder_fails_as_folder_missing(
        self, worker: IndexWorker, repository_folder: Path, out_dir: Path
    ) -> None:
        outcome = await worker.run(
            a_request(repository_folder / "gone", out_dir), on_phase=lambda phase: None
        )

        assert isinstance(outcome, IndexFailure)
        assert outcome.type == "folder-missing"
        assert not (out_dir / "graph.json").exists()
