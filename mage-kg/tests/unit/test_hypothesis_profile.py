from datetime import timedelta

from hypothesis import settings


def test_the_mage_profile_is_loaded_derandomized_and_without_a_database() -> None:
    assert settings.default.derandomize is True
    assert settings.default.database is None
    assert settings.default.deadline == timedelta(seconds=2)
    assert settings.default.print_blob is False
