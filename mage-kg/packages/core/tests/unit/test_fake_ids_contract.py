import pytest
from mage_core.ids import Ids
from mage_core.testing.ids import FakeIds, IdsContract


class TestFakeIdsContract(IdsContract):
    @pytest.fixture
    def ids(self) -> Ids:
        return FakeIds()


def test_fake_ids_count_up_from_one() -> None:
    ids = FakeIds()

    assert [ids.new("repo"), ids.new("run"), ids.new("run")] == [
        "repo_" + "1".rjust(26, "0"),
        "run_" + "2".rjust(26, "0"),
        "run_" + "3".rjust(26, "0"),
    ]
