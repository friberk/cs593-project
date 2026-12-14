"""A check asks TLC for its counterexample as a JSON file in the check's own folder, and reads it
there before the folder goes: only for a run that ended on its own.

The Java here is a script that plays a saved TLC 1.8 run (`data/tlc/`): it prints the run's
`-tool` output and writes its trace file where TLC would, so no JVM runs."""

import stat
from pathlib import Path

from mage_core.specs import SpecConfig, SpecLogContext, TraceStep
from mage_core.sysml import SysmlDocument
from mage_infra.specs import TlcSpecChecker
from mage_infra.specs.tlc import SpecRawLog

DATA = Path(__file__).parent / "data" / "tlc"
MODULE = SysmlDocument("specs/Violated.tla", "---- MODULE Violated ----\n====\n")
CONFIG = SpecConfig("Violated", "INVARIANT Small\n")


def _java(folder: Path, *, writes_trace: bool = True, hangs: bool = False) -> tuple[Path, Path]:
    """A Java that plays the saved run of `Violated`, and the log of the arguments it was given."""
    folder.mkdir(parents=True, exist_ok=True)
    log = folder / "started.txt"
    java = folder / "java"
    lines = [
        "#!/bin/sh",
        f'echo "$@" >> "{log}"',
        f'cat "{DATA / "tlc-violated.txt"}"',
        f'cp "{DATA / "tlc-violated.trace.json"}" trace.json' if writes_trace else ":",
        "exec sleep 30" if hangs else "exit 12",
    ]
    java.write_text("\n".join(lines) + "\n", encoding="utf-8")
    java.chmod(java.stat().st_mode | stat.S_IXUSR)
    return java, log


async def test_a_check_asks_tlc_for_its_trace_as_json_and_for_no_trace_exploration_spec(
    tmp_path: Path,
) -> None:
    java, log = _java(tmp_path / "bin")

    await TlcSpecChecker(java, tmp_path / "tla2tools.jar", tmp_path / "work").check(
        [MODULE], "Violated", CONFIG, deadline_s=30
    )

    started = log.read_text(encoding="utf-8")
    assert "-dumpTrace json trace.json" in started
    assert "-noGenerateSpecTE" in started


async def test_a_violated_check_reads_its_counterexample_from_the_trace_file_and_leaves_nothing(
    tmp_path: Path,
) -> None:
    java, _ = _java(tmp_path / "bin")
    work = tmp_path / "work"

    run = await TlcSpecChecker(java, tmp_path / "tla2tools.jar", work).check(
        [MODULE], "Violated", CONFIG, deadline_s=30
    )

    assert (run.outcome, run.violated) == ("violated", "Small")
    assert run.trace == (
        TraceStep("Initial predicate", {"x": "0"}),
        TraceStep("Step", {"x": "1"}),
    )
    assert list(work.iterdir()) == []


async def test_a_violated_check_with_no_trace_file_is_an_error(tmp_path: Path) -> None:
    java, _ = _java(tmp_path / "bin", writes_trace=False)

    run = await TlcSpecChecker(java, tmp_path / "tla2tools.jar", tmp_path / "work").check(
        [MODULE], "Violated", CONFIG, deadline_s=30
    )

    assert (run.outcome, run.trace) == ("error", ())
    assert "trace.json" in run.message


async def test_a_check_stopped_at_its_deadline_reads_no_trace_file(tmp_path: Path) -> None:
    java, _ = _java(tmp_path / "bin", hangs=True)

    run = await TlcSpecChecker(java, tmp_path / "tla2tools.jar", tmp_path / "work").check(
        [MODULE], "Violated", CONFIG, deadline_s=2
    )

    assert (run.outcome, run.violated, run.trace) == ("incomplete", None, ())


async def test_tlc_spec_checker_forwards_raw_output_to_log_sink_on_error_and_timeout(
    tmp_path: Path,
) -> None:
    seen: list[SpecRawLog] = []
    ctx = SpecLogContext(run_id="r1", piece_slug="Violated", run_dir=tmp_path / "run")

    java_err, _ = _java(tmp_path / "bin_err", writes_trace=False)
    err_run = await TlcSpecChecker(java_err, tmp_path / "tla2tools.jar", tmp_path / "work1").check(
        [MODULE], "Violated", CONFIG, deadline_s=30, log_context=ctx, log_sink=seen.append
    )
    assert err_run.outcome == "error"

    java_hang, _ = _java(tmp_path / "bin_hang", hangs=True)
    hang_run = await TlcSpecChecker(
        java_hang, tmp_path / "tla2tools.jar", tmp_path / "work2"
    ).check([MODULE], "Violated", CONFIG, deadline_s=1.0, log_context=ctx, log_sink=seen.append)
    assert hang_run.outcome == "incomplete"

    assert len(seen) == 2
    assert seen[0].finished is True
    assert seen[1].finished is False
    assert seen[0].log_context == ctx
    assert "Invariant Small is violated." in seen[0].stdout
    assert "Invariant Small is violated." in seen[1].stdout
