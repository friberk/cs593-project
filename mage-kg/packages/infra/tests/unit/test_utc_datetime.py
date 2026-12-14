from datetime import UTC, datetime, timedelta, timezone

import pytest
from mage_infra.db.schema import UtcDateTime
from sqlalchemy.dialects import sqlite

_DIALECT = sqlite.dialect()  # pyright: ignore[reportUnknownMemberType] -- SQLAlchemy's untyped factory


def _stored(value: datetime) -> str | None:
    return UtcDateTime().process_bind_param(value, _DIALECT)


def _loaded(text: str) -> datetime | None:
    return UtcDateTime().process_result_value(text, _DIALECT)


def test_a_time_is_stored_as_utc_text_to_the_microsecond() -> None:
    assert _stored(datetime(2026, 10, 28, 9, 0, 1, 123456, tzinfo=UTC)) == (
        "2026-10-28T09:00:01.123456Z"
    )


def test_a_whole_second_keeps_its_fraction_so_stored_times_sort_as_text() -> None:
    assert _stored(datetime(2026, 10, 28, 9, 0, 1, tzinfo=UTC)) == "2026-10-28T09:00:01.000000Z"


def test_a_time_with_an_offset_is_stored_in_utc() -> None:
    two_hours_ahead = timezone(timedelta(hours=2))

    assert _stored(datetime(2026, 10, 28, 11, 0, tzinfo=two_hours_ahead)) == (
        "2026-10-28T09:00:00.000000Z"
    )


def test_a_naive_time_is_refused() -> None:
    with pytest.raises(ValueError, match="naive"):
        _stored(datetime(2026, 10, 28, 9, 0))


def test_a_stored_time_reads_back_as_utc() -> None:
    read = _loaded("2026-10-28T09:00:01.123456Z")

    assert read == datetime(2026, 10, 28, 9, 0, 1, 123456, tzinfo=UTC)
    assert read is not None
    assert read.tzinfo is UTC


def test_a_missing_time_stays_missing() -> None:
    column = UtcDateTime()

    assert column.process_bind_param(None, _DIALECT) is None
    assert column.process_result_value(None, _DIALECT) is None
