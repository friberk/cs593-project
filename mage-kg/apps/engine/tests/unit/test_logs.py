import logging
from collections.abc import Iterator
from pathlib import Path

import pytest
from mage_engine.runtime.logs import configure_logging
from mage_engine.testing.daemon import log_problems

TOKEN = "s3cr3t-token-value-that-must-never-be-logged"


@pytest.fixture(autouse=True)
def _restore_root_logger() -> Iterator[None]:
    """configure_logging owns the root logger; give pytest's handlers back afterwards."""
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    yield
    for handler in root.handlers:
        handler.close()
    root.handlers[:] = handlers
    root.setLevel(level)


def test_log_records_never_contain_the_token(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    log_file = tmp_path / "logs" / "engine.log"
    configure_logging(log_file, "info", TOKEN)

    logging.getLogger("mage_engine.test").info("message %s with arg %s", TOKEN, f"x{TOKEN}x")

    stdout = capsys.readouterr().out
    file_text = log_file.read_text()
    for output in (stdout, file_text):
        assert TOKEN not in output
        assert "message *** with arg x***x" in output


def test_exception_text_never_contains_the_token(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    log_file = tmp_path / "logs" / "engine.log"
    configure_logging(log_file, "info", TOKEN)

    try:
        raise RuntimeError(f"bad token {TOKEN}")
    except RuntimeError:
        logging.getLogger("mage_engine.test").exception("failed")

    stdout = capsys.readouterr().out
    file_text = log_file.read_text()
    for output in (stdout, file_text):
        assert TOKEN not in output
        assert "RuntimeError: bad token ***" in output


def test_level_filters_debug_records(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging(tmp_path / "engine.log", "info", TOKEN)

    logging.getLogger("mage_engine.test").debug("hidden detail")

    assert "hidden detail" not in capsys.readouterr().out


def test_a_malformed_record_is_logged_redacted_instead_of_raising(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    log_file = tmp_path / "engine.log"
    configure_logging(log_file, "info", TOKEN)

    # One placeholder, two args: formatting fails. The logging call must not raise.
    logging.getLogger("mage_engine.test").info("one %s for " + TOKEN, "a", TOKEN)

    for output in (capsys.readouterr().out, log_file.read_text()):
        assert TOKEN not in output
        assert "one %s for ***" in output
        assert "('a', '***')" in output


def test_the_problems_of_an_engine_log_are_its_warnings_and_errors_with_their_tracebacks(
    tmp_path: Path,
) -> None:
    log_file = tmp_path / "logs" / "engine.log"
    configure_logging(log_file, "info", TOKEN)
    logger = logging.getLogger("mage_engine.test")

    logger.info("migrated\nthe second line of an info record")
    try:
        raise ValueError("b'HEAD' changed during commit")
    except ValueError:
        logger.exception("flow derive.part of run run_1 raised")
    logger.info("still running")
    logger.warning("a model call ran over 60 s")
    problems = log_problems(log_file.read_text("utf-8"))

    assert "ERROR mage_engine.test: flow derive.part of run run_1 raised\n" in problems
    assert "Traceback (most recent call last):\n" in problems
    assert "ValueError: b'HEAD' changed during commit\n" in problems
    assert problems.endswith("WARNING mage_engine.test: a model call ran over 60 s\n")
    for info in ("migrated", "the second line of an info record", "still running"):
        assert info not in problems


def test_an_unprintable_message_is_logged_as_such_instead_of_raising(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    class Unprintable:
        def __str__(self) -> str:
            raise RuntimeError("no")

    configure_logging(tmp_path / "engine.log", "info", TOKEN)

    logging.getLogger("mage_engine.test").info(Unprintable())

    assert "<unprintable log message>" in capsys.readouterr().out
