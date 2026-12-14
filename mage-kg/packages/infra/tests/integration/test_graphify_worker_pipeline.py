"""The worker over graphify's real pipeline: what it answers, where its files and cache go, that it
never touches the repository, that its process pool runs beside the engine's channel, and that a
failed attempt leaves the last good index in place.

The worker's lifecycle (limits, cancellation, the protocol) is held with stand-ins in the other
`test_*worker*` modules; here every run indexes for real, so each takes a few seconds.
"""

import asyncio
import hashlib
from pathlib import Path

import pytest
from mage_core.index.model import IndexCounts, IndexDiagnostics, IndexFailure, VersionLabel
from mage_core.index.worker import Indexed, IndexRequest
from mage_core.testing.index.graph import write_small_repository
from mage_core.testing.index.worker import a_request, names_in
from mage_indexing.graphify_adapter import GRAPH_FILE, build_index
from mage_infra.fs.layout import RepoMageLayout
from mage_infra.index import subprocess as engine_side
from mage_infra.testing.index_worker import adapter_python, fingerprint, script_python

# graphify binds its word-count index to the first cache root a process sees and warns when a
# later call names another (graphify.cache._ensure_stat_index, #3989). The worker runs one index
# per process; the reference index the first test makes runs in the test process.
pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

DEADLINE_S = 180.0


async def index(request: IndexRequest, *, python: str | None = None) -> Indexed:
    worker = (
        engine_side.SubprocessIndexWorker()
        if python is None
        else engine_side.SubprocessIndexWorker(python=python)
    )
    async with asyncio.timeout(DEADLINE_S):
        outcome = await worker.run(request, on_phase=lambda phase: None)
    assert isinstance(outcome, Indexed), outcome
    return outcome


def cache_entries(out_dir: Path) -> dict[str, int]:
    """graphify's per-file cache entries under `out_dir`, each with its modification time."""
    return {
        str(entry.relative_to(out_dir)): entry.stat().st_mtime_ns
        for entry in (out_dir / "cache" / "ast").rglob("*.json")
    }


def digest(file: Path) -> str:
    return hashlib.sha256(file.read_bytes()).hexdigest()


def folders_named(root: Path, name: str) -> list[Path]:
    return [entry for entry in root.rglob(name) if entry.is_dir()]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return write_small_repository(tmp_path / "repo")


@pytest.fixture
def out_dir(tmp_path: Path) -> Path:
    """An external output folder used by contract comparisons where `out_dir` sits apart from
    `repo` (like the reference index). Production runs pass `RepoMageLayout(repo).index`."""
    return tmp_path / "external-out" / "r1" / "index"


def non_mage_fingerprint(repo: Path) -> dict[str, tuple[str, int, int, str]]:
    return {
        path: meta
        for path, meta in fingerprint(repo).items()
        if path != ".mage" and not path.startswith(".mage/")
    }


async def test_the_worker_answers_what_the_adapter_reports(
    repo: Path, tmp_path: Path, out_dir: Path
) -> None:
    answer = await index(a_request(repo, out_dir))
    reference = build_index(repo, tmp_path / "reference", on_phase=lambda phase: None)

    walk = reference.walk
    assert answer == Indexed(
        version_label=VersionLabel(reference.version_label),
        graphify_version=reference.graphify_version,
        counts=IndexCounts(
            files=len(walk.kept),
            code_files=len(walk.code),
            nodes=reference.nodes,
            relations=reference.relations,
            relations_dropped=reference.relations_dropped,
            rationale_stripped=reference.rationale_stripped,
            failed_sources=reference.failed_sources,
            skipped_sources=reference.skipped_sources,
        ),
        diagnostics=IndexDiagnostics(
            unclassified=walk.unclassified,
            sensitive=walk.sensitive,
            ignored=walk.ignored,
            pruned_dirs=walk.pruned_dirs,
            walk_errors=walk.walk_errors,
        ),
        kept=walk.kept,
        report_sha256=reference.report_sha256,
        manifest_sha256=digest(out_dir / "manifest.json"),
        digests_sha256=reference.digests_sha256,
        graph_sha256=reference.graph_sha256,
    )
    assert answer.report_sha256 == digest(out_dir / "report.md")
    assert answer.digests_sha256 == digest(out_dir / "digests.json")
    assert answer.graph_sha256 == digest(out_dir / "graph.json")
    assert answer.counts.nodes > 0
    assert ".env" not in answer.kept
    assert ".env" in answer.diagnostics.sensitive


async def test_an_index_writes_nothing_outside_dot_mage_in_the_repository(
    repo: Path, out_dir: Path
) -> None:
    before = non_mage_fingerprint(repo)

    await index(a_request(repo, out_dir))

    assert non_mage_fingerprint(repo) == before


async def test_worker_writes_into_dot_mage_index_while_excluding_it_from_scan(
    repo: Path,
) -> None:
    mage_layout = RepoMageLayout(repo)
    (mage_layout.root / "model").mkdir(parents=True)
    (mage_layout.root / "model" / "System.sysml").write_text("package System {}", encoding="utf-8")
    before_source = non_mage_fingerprint(repo)

    answer = await index(a_request(repo, mage_layout.index))

    assert mage_layout.graph.is_file()
    assert mage_layout.manifest.is_file()
    assert mage_layout.report.is_file()
    assert mage_layout.digests.is_file()
    assert not any(path == ".mage" or path.startswith(".mage/") for path in answer.kept)
    assert non_mage_fingerprint(repo) == before_source


async def test_graphifys_cache_lives_in_the_output_folder_and_the_next_index_finds_it(
    repo: Path, tmp_path: Path, out_dir: Path
) -> None:
    request = a_request(repo, out_dir)

    first = await index(request)
    entries = cache_entries(out_dir)
    second = await index(request)

    assert entries  # graphify cached what it extracted, inside the output folder
    assert names_in(out_dir) == {
        "graph.json",
        "report.md",
        "manifest.json",
        "digests.json",
        "cache",
    }
    assert folders_named(tmp_path, "graphify-out") == []
    assert cache_entries(out_dir) == entries  # a hit rewrites nothing, and adds nothing
    assert second.version_label == first.version_label


async def test_a_repository_with_no_code_is_indexed(tmp_path: Path, out_dir: Path) -> None:
    folder = tmp_path / "notes"
    folder.mkdir()
    (folder / "README.md").write_text("# notes\n", encoding="utf-8")

    answer = await index(a_request(folder, out_dir))

    assert answer.counts.code_files == 0
    assert answer.counts.nodes == 0
    assert answer.kept == ("README.md",)
    assert (out_dir / "graph.json").is_file()


# -- the process pool -----------------------------------------------------------------------------

_POOL_SPY = """
import pathlib

import graphify.extract as graphify_extract
from mage_indexing.graphify_adapter import build_index as real_build_index

real_extract_parallel = graphify_extract._extract_parallel


def build_index(root, out_dir, *, on_phase):
    def spy(*args, **kwargs):
        ran = real_extract_parallel(*args, **kwargs)
        pathlib.Path(out_dir, "pool.says").write_text(str(ran))
        return ran

    graphify_extract._extract_parallel = spy
    return real_build_index(root, out_dir, on_phase=on_phase)
"""


async def test_graphifys_process_pool_runs_beside_the_engines_channel(
    tmp_path: Path, out_dir: Path
) -> None:
    # twenty uncached code files or more, and graphify extracts in a pool of processes that print
    # to the descriptors the worker's own were copied from
    folder = tmp_path / "many"
    (folder / "pkg").mkdir(parents=True)
    for number in range(25):
        (folder / "pkg" / f"m{number}.py").write_text(
            f"def f{number}():\n    return {number}\n", encoding="utf-8"
        )

    answer = await index(
        a_request(folder, out_dir), python=adapter_python(tmp_path, "spy", _POOL_SPY)
    )

    assert (out_dir / "pool.says").read_text("utf-8") == "True"
    assert answer.counts.code_files == 25
    assert answer.counts.nodes >= 25


# -- a failed attempt -----------------------------------------------------------------------------


async def test_a_failed_attempt_leaves_the_last_good_index_as_it_was(
    repo: Path, tmp_path: Path, out_dir: Path
) -> None:
    request = a_request(repo, out_dir)
    await index(request)
    kept = {
        name: digest(out_dir / name)
        for name in ("graph.json", "report.md", "manifest.json", "digests.json")
    }
    (repo / "app" / "pay.py").write_text("def charge():\n    return 2\n", encoding="utf-8")
    dies = script_python(tmp_path, "dies", "sys.exit(9)")

    outcome = await engine_side.SubprocessIndexWorker(python=dies).run(
        request, on_phase=lambda phase: None
    )

    assert isinstance(outcome, IndexFailure)
    assert {name: digest(out_dir / name) for name in kept} == kept
    assert names_in(out_dir) == {
        "graph.json",
        "report.md",
        "manifest.json",
        "digests.json",
        "cache",
    }


async def test_an_index_that_runs_past_its_limit_leaves_the_last_good_index_as_it_was(
    repo: Path, tmp_path: Path, out_dir: Path
) -> None:
    request = a_request(repo, out_dir)
    await index(request)
    before = digest(out_dir / GRAPH_FILE)
    blocked = script_python(tmp_path, "blocked", "signal.pause()")

    outcome = await engine_side.SubprocessIndexWorker(python=blocked, timeout_s=0.01).run(
        request, on_phase=lambda phase: None
    )

    assert outcome == IndexFailure("timed-out", "the index did not finish within 0.01 s")
    assert digest(out_dir / GRAPH_FILE) == before


def test_the_staged_files_the_engine_removes_are_the_ones_the_adapter_names() -> None:
    import mage_indexing.graphify_adapter as adapter

    assert getattr(adapter, "_TEMPORARY_PREFIX") == engine_side.STAGING_PREFIX  # noqa: B009
