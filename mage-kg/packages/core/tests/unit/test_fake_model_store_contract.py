from pathlib import Path

import pytest
from mage_core.json import JsonValue
from mage_core.modelstore import ModelStore
from mage_core.testing.clock import FakeClock
from mage_core.testing.modelstore import (
    BOOKSHOP,
    NOW,
    PAYMENTS,
    REPO,
    RUN,
    SEED,
    FakeModelStore,
    ModelStoreContract,
    PublishedVersions,
)


@pytest.fixture
def fake_store(tmp_path: Path) -> FakeModelStore:
    return FakeModelStore(tmp_path / "turns", clock=FakeClock(NOW))


class TestFakeModelStoreContract(ModelStoreContract):
    @pytest.fixture
    def store(self, fake_store: FakeModelStore) -> ModelStore:
        return fake_store

    @pytest.fixture
    def published_versions(self, fake_store: FakeModelStore) -> PublishedVersions:
        return fake_store.versions


async def test_fake_model_store_exposes_precomputed_realizations(
    fake_store: FakeModelStore,
) -> None:
    await fake_store.begin_run(REPO, RUN, seed=[SEED])
    await fake_store.write(REPO, RUN, [BOOKSHOP, PAYMENTS], message="structure")
    parts: dict[str, JsonValue] = {
        "Payments::Payments": {
            "patterns": ["services/payments/**"],
            "requirements_count": 1,
            "verification_cases": [],
            "violated_verdicts": [],
        }
    }

    version = await fake_store.publish(
        REPO, RUN, "structure", code_version="v1", realizations=parts
    )
    parts["Payments::Payments"] = "mutated"

    assert fake_store.realizations(REPO) == {
        "version_id": str(version.id),
        "parts": {
            "Payments::Payments": {
                "patterns": ["services/payments/**"],
                "requirements_count": 1,
                "verification_cases": [],
                "violated_verdicts": [],
            }
        },
    }

    await fake_store.write(REPO, RUN, [BOOKSHOP], message="views")
    await fake_store.publish(REPO, RUN, "views", code_version="v1", realizations=None)
    assert fake_store.realizations(REPO) is None
