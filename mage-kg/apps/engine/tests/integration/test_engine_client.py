"""The engine test support's client (`mage_engine.testing.client`) against a real engine: its
answers, its raw answers and its waits on the event stream."""

from pathlib import Path

import pytest
from mage_engine.testing.client import LiveEngine


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "README.md").write_text("# notes\n", encoding="utf-8")
    return notes


async def test_get_returns_the_json_of_a_successful_answer(engine: LiveEngine) -> None:
    assert await engine.get("/api/repositories") == []


async def test_get_fails_the_test_on_any_other_answer(engine: LiveEngine) -> None:
    with pytest.raises(AssertionError, match="404"):
        await engine.get("/api/repositories/repo_missing")


async def test_get_raw_returns_the_answer_as_it_is(engine: LiveEngine) -> None:
    response = await engine.get_raw("/api/repositories/repo_missing")

    assert response.status_code == 404
    assert response.json()["type"] == "urn:magetk:problem:repository-not-found"


async def test_wait_for_event_finds_an_event_recorded_before_the_wait(
    engine: LiveEngine, folder: Path
) -> None:
    added = await engine.post("/api/repositories", json={"path": str(folder)})

    event = await engine.wait_for_event("repository.added")

    assert event == {"repository_id": added["id"]}
    assert event.event_type == "repository.added"


async def test_wait_for_event_matches_the_payload_fields_given(
    engine: LiveEngine, folder: Path
) -> None:
    added = await engine.post("/api/repositories", json={"path": str(folder)})

    event = await engine.wait_for_event("repository.index_changed", state="ready")

    assert (event["repository_id"], event["state"]) == (added["id"], "ready")


async def test_wait_for_event_after_another_skips_it_and_everything_before(
    engine: LiveEngine, folder: Path
) -> None:
    added = await engine.post("/api/repositories", json={"path": str(folder)})
    first = await engine.wait_for_event("repository.index_changed", state="ready")

    await engine.post(f"/api/repositories/{added['id']}/index")
    second = await engine.wait_for_event("repository.index_changed", after=first)

    assert second.event_id > first.event_id
    assert second["attempt_id"] != first["attempt_id"]


async def test_wait_for_event_fails_the_test_at_its_deadline(engine: LiveEngine) -> None:
    with pytest.raises(AssertionError, match=r"no repository\.removed event"):
        await engine.wait_for_event("repository.removed", deadline_s=0.5)


async def test_a_restart_serves_the_same_data_folder(engine: LiveEngine, folder: Path) -> None:
    added = await engine.post("/api/repositories", json={"path": str(folder)})

    await engine.restart()

    assert [repository["id"] for repository in await engine.get("/api/repositories")] == [
        added["id"]
    ]
