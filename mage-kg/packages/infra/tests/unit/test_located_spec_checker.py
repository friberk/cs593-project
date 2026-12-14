"""The checker the engine holds finds Java and the jar when a specification is first checked, and
fails that derivation, in words that say what to do, when either is missing.

The Java here is a script, so no JVM runs; the jar is any file."""

import asyncio
import hashlib
import stat
from pathlib import Path

import pytest
from mage_core.errors import ToolFailed
from mage_core.specs import SpecConfig, SpecLogContext
from mage_core.sysml import SysmlDocument
from mage_infra.specs import LocatedSpecChecker, default_jar
from mage_infra.specs.located import JAR_SHA256, JAR_VERSION

MODULE = SysmlDocument("Counter.tla", "---- MODULE Counter ----\nVARIABLE x\n====\n")
CONFIG = SpecConfig("Counter", "SPECIFICATION Spec\n")


def _java(folder: Path, *, works: bool = True, name: str = "java") -> tuple[Path, Path]:
    """A Java program, and the log of how it was started (apart from `-version`)."""
    folder.mkdir(parents=True, exist_ok=True)
    log = folder / "started.txt"
    java = folder / name
    version = (
        'echo "openjdk version 21" >&2; exit 0'
        if works
        else ('echo "Unable to locate a Java Runtime." >&2; exit 1')
    )
    java.write_text(
        f'#!/bin/sh\nif [ "$1" = "-version" ]; then {version}; fi\necho "$@" >> {log}\n',
        encoding="utf-8",
    )
    java.chmod(java.stat().st_mode | stat.S_IXUSR)
    return java, log


def _jar(folder: Path) -> Path:
    jar = folder / "tla2tools.jar"
    jar.write_bytes(b"not a real jar")
    return jar


async def _check(checker: LocatedSpecChecker) -> None:
    await checker.check([MODULE], "Counter", CONFIG, deadline_s=30)


async def _failure(checker: LocatedSpecChecker) -> str:
    with pytest.raises(ToolFailed) as failed:
        await _check(checker)
    assert failed.value.tool == "TLA+ tools"
    return failed.value.cause


def _checker(
    tmp_path: Path,
    environ: dict[str, str],
    *,
    java: Path | None = None,
    jar: Path | None = None,
) -> LocatedSpecChecker:
    return LocatedSpecChecker(tmp_path / "work", java=java, jar=jar, environ=environ)


async def test_with_no_java_the_check_fails_naming_what_is_missing_and_how_to_get_it(
    tmp_path: Path,
) -> None:
    detail = await _failure(
        _checker(tmp_path, {"PATH": str(tmp_path / "empty")}, jar=_jar(tmp_path))
    )

    assert "Java" in detail
    assert "mise install" in detail
    assert "MAGE_JAVA" in detail
    assert "tools:tla" not in detail  # the jar ships with MAGE: there is nothing to fetch


async def test_with_no_jar_the_check_fails_naming_the_path_looked_at_and_the_setting_that_named_it(
    tmp_path: Path,
) -> None:
    java, _ = _java(tmp_path / "bin")
    missing = tmp_path / "cache" / "tla2tools.jar"

    detail = await _failure(_checker(tmp_path, {}, java=java, jar=missing))

    assert str(missing) in detail
    assert "MAGE_TLA_JAR" in detail
    assert "tools:tla" not in detail


def test_the_jar_that_ships_with_mage_infra_is_the_pinned_one() -> None:
    """MAGE keeps the TLA+ tools itself (ADR 0057): upstream replaces the file behind its 1.8
    download address at every build, so no download could be pinned."""
    jar = default_jar()

    assert jar.parts[-4:] == ("mage_infra", "specs", "tools", "tla2tools.jar")
    assert hashlib.sha256(jar.read_bytes()).hexdigest() == JAR_SHA256
    assert JAR_VERSION == "2026.12.03.193208"


async def test_with_neither_the_one_message_names_both(tmp_path: Path) -> None:
    missing = tmp_path / "cache" / "tla2tools.jar"

    detail = await _failure(_checker(tmp_path, {"PATH": ""}, jar=missing))

    assert "Java" in detail
    assert str(missing) in detail


async def test_a_java_that_does_not_run_where_the_checks_run_is_refused_with_its_own_words(
    tmp_path: Path,
) -> None:
    """A mise shim outside the repository, or the macOS stub: found on the path, no Java."""
    stub, _ = _java(tmp_path / "bin", works=False)

    detail = await _failure(_checker(tmp_path, {"PATH": str(stub.parent)}, jar=_jar(tmp_path)))

    assert str(stub) in detail
    assert "Unable to locate a Java Runtime" in detail


async def test_java_is_found_on_the_path_as_an_absolute_path_and_started_with_the_jar(
    tmp_path: Path,
) -> None:
    java, log = _java(tmp_path / "bin")
    jar = _jar(tmp_path)

    await _check(_checker(tmp_path, {"PATH": str(java.parent)}, jar=jar))

    started = log.read_text(encoding="utf-8")
    assert f"-cp {jar} tlc2.TLC" in started


async def test_java_home_comes_before_the_path(tmp_path: Path) -> None:
    home_java, home_log = _java(tmp_path / "home" / "bin")
    path_java, path_log = _java(tmp_path / "other")

    await _check(
        _checker(
            tmp_path,
            {"JAVA_HOME": str(tmp_path / "home"), "PATH": str(path_java.parent)},
            jar=_jar(tmp_path),
        )
    )

    assert home_log.exists()
    assert not path_log.exists()
    assert home_java.exists()


async def test_the_javas_that_is_given_comes_before_both(tmp_path: Path) -> None:
    given, given_log = _java(tmp_path / "given")
    _, path_log = _java(tmp_path / "other")

    await _check(
        _checker(tmp_path, {"PATH": str(tmp_path / "other")}, java=given, jar=_jar(tmp_path))
    )

    assert given_log.exists()
    assert not path_log.exists()


async def test_a_java_that_is_given_and_does_not_run_is_not_replaced_by_another(
    tmp_path: Path,
) -> None:
    given, _ = _java(tmp_path / "given", works=False)
    _, path_log = _java(tmp_path / "other")

    detail = await _failure(
        _checker(tmp_path, {"PATH": str(tmp_path / "other")}, java=given, jar=_jar(tmp_path))
    )

    assert str(given) in detail
    assert not path_log.exists()


async def test_the_heap_is_bounded_when_a_size_is_given(tmp_path: Path) -> None:
    java, log = _java(tmp_path / "bin")
    checker = LocatedSpecChecker(
        tmp_path / "work", java=java, jar=_jar(tmp_path), heap_mb=1536, environ={}
    )

    await _check(checker)

    assert log.read_text(encoding="utf-8").startswith("-Xmx1536m ")


async def test_a_missing_tool_is_looked_for_again_at_the_next_check(tmp_path: Path) -> None:
    """The user puts the jar `MAGE_TLA_JAR` names in place and derives again, without restarting
    the engine."""
    jar = tmp_path / "cache" / "tla2tools.jar"
    java, log = _java(tmp_path / "bin")
    checker = _checker(tmp_path, {}, java=java, jar=jar)
    await _failure(checker)

    jar.parent.mkdir()
    jar.write_bytes(b"now it is there")
    await _check(checker)

    assert log.exists()


async def test_read_fails_the_same_way_as_check(tmp_path: Path) -> None:
    checker = _checker(tmp_path, {"PATH": ""}, jar=tmp_path / "missing.jar")

    with pytest.raises(ToolFailed) as failed:
        await checker.read([MODULE], "Counter")

    assert failed.value.tool == "TLA+ tools"


async def test_locate_finds_the_tools_without_checking_a_specification(tmp_path: Path) -> None:
    java, log = _java(tmp_path / "bin")
    checker = _checker(tmp_path, {}, java=java, jar=_jar(tmp_path))

    await checker.locate()

    assert not log.exists()  # only `java -version` ran


async def test_locate_fails_as_a_check_does_when_a_tool_is_missing(tmp_path: Path) -> None:
    checker = _checker(tmp_path, {"PATH": ""}, jar=tmp_path / "missing.jar")

    with pytest.raises(ToolFailed) as failed:
        await checker.locate()

    assert failed.value.tool == "TLA+ tools"
    assert str(tmp_path / "missing.jar") in failed.value.cause


async def test_concurrent_checks_write_distinct_raw_logs_and_never_leak_run_dir(
    tmp_path: Path,
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    java = bin_dir / "java"
    java.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "-version" ]; then echo "openjdk version 21" >&2; exit 0; fi\n'
        'echo "RAW_STDOUT: $*"\n'
        'echo "RAW_STDERR: $*" >&2\n'
        'echo "@!@!@STARTMSG 2193:0 @!@!@"\n'
        'echo "Model checking completed. No error has been found."\n'
        'echo "@!@!@ENDMSG 2193 @!@!@"\n',
        encoding="utf-8",
    )
    java.chmod(java.stat().st_mode | stat.S_IXUSR)
    run_dir = tmp_path / "data" / "work" / "repo1" / "run1"
    checker = LocatedSpecChecker(tmp_path / "work", java=java, jar=_jar(tmp_path), environ={})

    runs = await asyncio.gather(
        checker.check(
            [MODULE],
            "Counter",
            SpecConfig("Counter", "SPECIFICATION Spec\n"),
            deadline_s=30,
            log_context=SpecLogContext(
                run_id="run1", piece_slug="Bookshop/Billing", run_dir=run_dir
            ),
        ),
        checker.check(
            [MODULE],
            "Counter",
            SpecConfig("Counter_concurrent", "SPECIFICATION Spec\n"),
            deadline_s=30,
            log_context=SpecLogContext(
                run_id="run1", piece_slug="Bookshop/Billing", run_dir=run_dir
            ),
        ),
        checker.check(
            [MODULE],
            "Counter",
            SpecConfig("Counter", "SPECIFICATION Spec\n"),
            deadline_s=30,
            log_context=SpecLogContext(
                run_id="run1", piece_slug="Bookshop/Billing", run_dir=run_dir
            ),
        ),
    )

    assert [r.outcome for r in runs] == ["holds", "holds", "holds"]
    for run in runs:
        assert str(run_dir) not in run.message
        assert "/tlc/" not in run.message

    slug_dir = run_dir / "tlc" / "Bookshop__Billing"
    logs = sorted(slug_dir.iterdir())
    assert len(logs) == 3
    assert len([p for p in logs if p.name.startswith("Counter__") and p.suffix == ".log"]) == 2
    assert (
        len([p for p in logs if p.name.startswith("Counter_concurrent__") and p.suffix == ".log"])
        == 1
    )
    for log_path in logs:
        body = log_path.read_text(encoding="utf-8")
        assert "RAW_STDOUT:" in body
        assert "RAW_STDERR:" in body


async def test_timeout_writes_raw_stdout_and_stderr_without_leaking_run_dir(
    tmp_path: Path,
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    java = bin_dir / "java"
    java.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "-version" ]; then echo "openjdk version 21" >&2; exit 0; fi\n'
        'echo "RAW_TIMEOUT_STDOUT"\n'
        'echo "RAW_TIMEOUT_STDERR" >&2\n'
        "exec sleep 30\n",
        encoding="utf-8",
    )
    java.chmod(java.stat().st_mode | stat.S_IXUSR)
    run_dir = tmp_path / "data" / "work" / "repo1" / "run2"
    checker = LocatedSpecChecker(tmp_path / "work", java=java, jar=_jar(tmp_path), environ={})

    run = await checker.check(
        [MODULE],
        "Counter",
        SpecConfig("Counter_slow", "SPECIFICATION Spec\n"),
        deadline_s=1.0,
        log_context=SpecLogContext(run_id="run2", piece_slug="Payments", run_dir=run_dir),
    )

    assert run.outcome == "incomplete"
    assert str(run_dir) not in run.message
    logs = list((run_dir / "tlc" / "Payments").glob("Counter_slow__*.log"))
    assert len(logs) == 1
    body = logs[0].read_text(encoding="utf-8")
    assert "RAW_TIMEOUT_STDOUT" in body
    assert "RAW_TIMEOUT_STDERR" in body


async def test_spec_checks_with_located_checker_writes_distinct_logs_for_concurrent_cfgs(
    tmp_path: Path,
) -> None:
    from collections.abc import Sequence
    from datetime import UTC, datetime

    from mage_core.specs import SpecFile, SpecReading, SpecRun
    from mage_core.sysml import ModelElement, ModelFacts
    from mage_core.testing.clock import FakeClock
    from mage_core.testing.disk import FakeDisk
    from mage_core.testing.index.excerpt import FakeFileReader
    from mage_core.testing.runfiles import FakeRunFiles
    from mage_core.testing.specs import FakeSpecChecker
    from mage_modeling.derivation.spec_readings import SpecChecks
    from mage_modeling.recipe import PartRef
    from mage_modeling.specs.checked import FULL

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    java = bin_dir / "java"
    java.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "-version" ]; then echo "openjdk version 21" >&2; exit 0; fi\n'
        'echo "RAW_SPEC_READINGS: $*"\n'
        'echo "@!@!@STARTMSG 2193:0 @!@!@"\n'
        'echo "Model checking completed. No error has been found."\n'
        'echo "@!@!@ENDMSG 2193 @!@!@"\n',
        encoding="utf-8",
    )
    java.chmod(java.stat().st_mode | stat.S_IXUSR)
    located = LocatedSpecChecker(tmp_path / "work", java=java, jar=_jar(tmp_path), environ={})
    fake_reader = FakeSpecChecker()

    class _MixedChecker:
        async def read(self, files: Sequence[SpecFile], module: str) -> SpecReading:
            return await fake_reader.read(files, module)

        async def check(
            self,
            files: Sequence[SpecFile],
            module: str,
            config: SpecConfig,
            *,
            deadline_s: float,
            log_context: SpecLogContext | None = None,
        ) -> SpecRun:
            return await located.check(
                files, module, config, deadline_s=deadline_s, log_context=log_context
            )

    files = (
        SysmlDocument(
            "Bookshop/Billing/BillingState.tla",
            "---- MODULE BillingState ----\nVARIABLES step_Issue\n====\n",
        ),
        SysmlDocument(
            "Bookshop/Billing/Billing.tla",
            "---- MODULE Billing ----\n"
            "EXTENDS BillingFill\n"
            "\\* @model Billing Billing::Billing\n"
            "\\* @model step_Issue Billing::Issue\n"
            "\\* @model Issue_do Billing::Issue\n"
            "Issue_do == step_Issue' = 1\n"
            "ModelNext == Issue_do\n"
            "====\n",
        ),
        SysmlDocument(
            "Bookshop/Billing/BillingFill.tla",
            "---- MODULE BillingFill ----\n"
            "EXTENDS BillingState\n"
            '\\* @assumption two "Two at once."\n'
            "agentVars == <<>>\n"
            "AgentInit == TRUE\n"
            "AgentNext == FALSE\n"
            "====\n",
        ),
    )
    facts = ModelFacts(
        elements=(
            ModelElement(
                "Billing::Billing",
                "part def",
                "Bookshop/Billing.sysml",
                "Bills.",
                None,
                ("services/billing.py",),
                (),
            ),
            ModelElement(
                "Billing::Issue", "action def", "Bookshop/Billing.sysml", "Issues.", None, (), ()
            ),
        ),
        libraries=frozenset(),
    )
    run_files = FakeRunFiles(tmp_path, digests={})
    frozen = await run_files.freeze("repo_a", "run_10")
    run_dir = await run_files.run_dir("repo_a", "run_10")
    reader = FakeFileReader(FakeDisk(FakeClock(datetime(2026, 12, 5, tzinfo=UTC))))
    spec_checks = SpecChecks(_MixedChecker(), run_files, reader, FULL)
    own_part = PartRef("Bookshop/Billing", "Bookshop/Billing.sysml", is_root=False)

    await spec_checks.spec_inputs(
        files,
        facts,
        frozen,
        "",
        generator=None,
        within="Bookshop/Billing",
        own_part=own_part,
        run_id="run_10",
        run_dir=run_dir,
        piece_slug="Bookshop/Billing",
    )

    logs = sorted((run_dir / "tlc" / "Bookshop__Billing").iterdir())
    assert len(logs) == 2
    assert any(p.name.startswith("Billing__") and p.suffix == ".log" for p in logs)
    assert any(p.name.startswith("Billing_two__") and p.suffix == ".log" for p in logs)
    for log_path in logs:
        assert "RAW_SPEC_READINGS:" in log_path.read_text(encoding="utf-8")
