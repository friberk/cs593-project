"""Test support for the `Ids` port: a sequential fake and the contract every id source meets.

Each adapter's tests subclass `IdsContract` as `Test<Adapter>Contract` and override the `ids`
fixture.
"""

import re

import pytest

from mage_core.ids import Ids

_ID = re.compile(r"(?P<prefix>[a-z]+)_[0-9a-hjkmnp-tv-z]{26}")
"""A prefix, `_`, and 26 characters of lowercase Crockford base32 (no i, l, o or u)."""

_CROCKFORD = "0123456789abcdefghjkmnpqrstvwxyz"


class FakeIds:
    """An `Ids` that counts up from 1 across all prefixes: `run_000…001`, `repo_000…002`, …"""

    def __init__(self) -> None:
        self._count = 0

    def new(self, prefix: str) -> str:
        self._count += 1
        digits: list[str] = []
        value = self._count
        for _ in range(26):
            value, digit = divmod(value, 32)
            digits.append(_CROCKFORD[digit])
        return f"{prefix}_{''.join(reversed(digits))}"


class IdsContract:
    """Behaviour every `Ids` must show."""

    @pytest.fixture
    def ids(self) -> Ids:
        raise NotImplementedError("override with the id source under test")

    @pytest.mark.parametrize("prefix", ["repo", "run"])
    def test_ids_carry_the_prefix_and_26_characters(self, ids: Ids, prefix: str) -> None:
        match = _ID.fullmatch(ids.new(prefix))

        assert match is not None
        assert match["prefix"] == prefix

    def test_ids_are_unique(self, ids: Ids) -> None:
        made = [ids.new("run") for _ in range(10_000)]

        assert len(set(made)) == len(made)

    def test_ids_sort_by_creation(self, ids: Ids) -> None:
        # Made in a tight loop, so many share one millisecond: the order must hold inside it too.
        made = [ids.new("run") for _ in range(10_000)]

        assert made == sorted(made)
