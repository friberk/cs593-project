"""`FakeIndexWorker` (the graphify-era worker port) against its contract, and what only the fake
does: scripted outcomes and phases, holding a run, and counting the requests."""

import asyncio
from pathlib import Path

import pytest
from mage_core.index.model import IndexFailure, IndexPhase
from mage_core.index.worker import Indexed, IndexRequest, IndexWorker
from mage_core.testing.index.worker import (
    PHASES,
    FakeIndexWorker,
    IndexWorkerContract,
    a_request,
    an_indexed,
)


@pytest.fixture
def repository_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "repo"
    folder.mkdir()
    (folder / "main.py").write_text("print('hi')\n", encoding="utf-8")
    return folder


@pytest.fixture
def out_dir(tmp_path: Path) -> Path:
    return tmp_path / "out"


@pytest.fixture
def fake() -> FakeIndexWorker:
    return FakeIndexWorker()


class TestFakeIndexWorkerContract(IndexWorkerContract):
    @pytest.fixture
    def worker(self, fake: FakeIndexWorker) -> IndexWorker:
        return fake

    @pytest.fixture
    def repository_folder(self, repository_folder: Path) -> Path:
        return repository_folder

    @pytest.fixture
    def out_dir(self, out_dir: Path) -> Path:
        return out_dir


async def test_the_default_outcome_is_an_index_of_the_folder(
    fake: FakeIndexWorker, repository_folder: Path, out_dir: Path
) -> None:
    outcome = await fake.run(a_request(repository_folder, out_dir), on_phase=lambda phase: None)

    assert outcome == an_indexed()


async def test_a_scripted_outcome_is_returned_once_and_the_default_comes_back(
    fake: FakeIndexWorker, repository_folder: Path, out_dir: Path
) -> None:
    failure = IndexFailure("worker-failed", "the index worker stopped with exit status 1")
    scripted = an_indexed("v9")
    fake.script(failure, scripted)
    request = a_request(repository_folder, out_dir)

    outcomes = [await fake.run(request, on_phase=lambda phase: None) for _ in range(3)]

    assert outcomes == [failure, scripted, an_indexed()]


async def test_a_scripted_outcome_touches_no_disk(fake: FakeIndexWorker, tmp_path: Path) -> None:
    fake.script(an_indexed())
    request = IndexRequest("att_1", "r1", str(tmp_path / "nowhere"), str(tmp_path / "out"))

    outcome = await fake.run(request, on_phase=lambda phase: None)

    assert outcome == an_indexed()
    assert not (tmp_path / "out").exists()


async def test_the_phases_can_be_scripted(repository_folder: Path, out_dir: Path) -> None:
    worker = FakeIndexWorker(phases=("walk", "write"))
    seen: list[IndexPhase] = []

    await worker.run(a_request(repository_folder, out_dir), on_phase=seen.append)

    assert seen == ["walk", "write"]


async def test_every_request_is_recorded_and_counted(
    fake: FakeIndexWorker, repository_folder: Path, out_dir: Path
) -> None:
    first = a_request(repository_folder, out_dir, attempt_id="att_1")
    second = a_request(repository_folder, out_dir, attempt_id="att_2")

    await fake.run(first, on_phase=lambda phase: None)
    await fake.run(second, on_phase=lambda phase: None)

    assert fake.requests == [first, second]
    assert fake.runs == 2


async def test_a_held_run_reports_its_first_phase_and_waits_until_released(
    fake: FakeIndexWorker, repository_folder: Path, out_dir: Path
) -> None:
    fake.hold()
    seen: list[IndexPhase] = []
    first_reported = asyncio.Event()

    def on_phase(phase: IndexPhase) -> None:
        seen.append(phase)
        first_reported.set()

    run = asyncio.create_task(fake.run(a_request(repository_folder, out_dir), on_phase=on_phase))
    async with asyncio.timeout(5):
        await first_reported.wait()
    assert seen == [PHASES[0]]
    assert not run.done()

    fake.release()

    async with asyncio.timeout(5):
        outcome = await run
    assert isinstance(outcome, Indexed)
    assert seen == list(PHASES)


async def test_cancelling_a_held_run_cancels_it(
    fake: FakeIndexWorker, repository_folder: Path, out_dir: Path
) -> None:
    fake.hold()
    first_reported = asyncio.Event()
    run = asyncio.create_task(
        fake.run(a_request(repository_folder, out_dir), on_phase=lambda phase: first_reported.set())
    )
    async with asyncio.timeout(5):
        await first_reported.wait()

    run.cancel()

    with pytest.raises(asyncio.CancelledError):
        async with asyncio.timeout(5):
            await run


async def test_a_scripted_exception_is_raised_by_its_run_only(
    fake: FakeIndexWorker, repository_folder: Path, out_dir: Path
) -> None:
    fake.script(OSError("the output folder cannot be created"), an_indexed())
    request = a_request(repository_folder, out_dir)

    with pytest.raises(OSError, match="the output folder cannot be created"):
        await fake.run(request, on_phase=lambda phase: None)

    assert await fake.run(request, on_phase=lambda phase: None) == an_indexed()


async def test_a_run_cancelled_before_it_ends_is_counted(
    fake: FakeIndexWorker, repository_folder: Path, out_dir: Path
) -> None:
    fake.hold()
    first_reported = asyncio.Event()
    request = a_request(repository_folder, out_dir)
    run = asyncio.create_task(fake.run(request, on_phase=lambda phase: first_reported.set()))
    async with asyncio.timeout(5):
        await first_reported.wait()

    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        async with asyncio.timeout(5):
            await run
    fake.release()
    await fake.run(request, on_phase=lambda phase: None)  # a run that ends is not counted

    assert fake.cancelled == 1
