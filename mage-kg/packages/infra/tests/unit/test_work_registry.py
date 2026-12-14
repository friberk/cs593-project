"""The registry of the pieces of work by their session's token (`mage_infra.agents.work`): a
token finds its work and says whether it is the reviewer's; a closed work's tokens answer
`OVER`; a token nobody registered finds nothing."""

from pathlib import Path

from mage_core.json import JsonValue
from mage_core.testing.agents import a_request
from mage_infra.agents import image
from mage_infra.agents.record import Record
from mage_infra.agents.work import OVER, Functions, Work, WorkRegistry

DONE: JsonValue = {"summary": "Done."}


async def clean(_folder: Path) -> str:
    return "0 problems"


def a_work(root: Path) -> Work:
    root.mkdir(parents=True, exist_ok=True)
    request = a_request(root, message_id="structure/Shop/structure.before.0")
    return Work(
        request,
        Functions(clean, None, None),
        Record(request.message_id, request.thread_id),
        before=image.take(request.checkout),
        tool_wait_s=45.0,
    )


def test_a_token_finds_its_work(tmp_path: Path) -> None:
    registry = WorkRegistry()
    work = a_work(tmp_path)

    token = registry.register(work)

    assert registry.find(token) == (work, False)


def test_a_reviewer_token_reaches_only_the_reviewers_tools(tmp_path: Path) -> None:
    registry = WorkRegistry()
    work = a_work(tmp_path)

    writers = registry.register(work)
    reviewers = registry.register(work, reviewer=True)

    assert reviewers != writers
    assert registry.find(reviewers) == (work, True)
    assert registry.find(writers) == (work, False)


def test_each_token_is_new_and_hard_to_guess(tmp_path: Path) -> None:
    registry = WorkRegistry()
    work = a_work(tmp_path)

    tokens = {registry.register(work) for _ in range(20)}

    assert len(tokens) == 20
    assert min(len(token) for token in tokens) >= 32


def test_a_token_nobody_registered_finds_nothing(tmp_path: Path) -> None:
    registry = WorkRegistry()
    registry.register(a_work(tmp_path))

    assert registry.find("not a token") is None


async def test_a_closed_work_answers_over(tmp_path: Path) -> None:
    registry = WorkRegistry()
    work = a_work(tmp_path)
    writers = registry.register(work)
    reviewers = registry.register(work, reviewer=True)

    registry.close(work)

    for token in (writers, reviewers):
        found = registry.find(token)
        assert found is not None
        assert await found[0].submit(DONE) == OVER
        assert await found[0].evidence() == OVER
    assert work.state == "ended"


def test_a_forgotten_token_finds_nothing_and_its_works_other_tokens_stay(tmp_path: Path) -> None:
    registry = WorkRegistry()
    work = a_work(tmp_path)
    writers = registry.register(work)
    reviewers = registry.register(work, reviewer=True)

    registry.forget(reviewers)

    assert registry.find(reviewers) is None
    assert registry.find(writers) == (work, False)
    assert work.state == "working"
