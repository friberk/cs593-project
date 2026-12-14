"""One piece of work as a state machine (`mage_infra.agents.work`), one test per row of its table
(`TRANSITIONS`) and per rule of what may be left open. The exact checks are a function of each
test (`Checks`), and its clock and an `asyncio.Event` inside its checks drive the timing."""

import asyncio
import contextlib
import hashlib
import json
import threading
from dataclasses import replace
from pathlib import Path
from typing import Any, get_args
from urllib.parse import quote

import pytest
from mage_core.agents import (
    CallSliceQuery,
    CheckoutText,
    EvidenceQuery,
    ExactChecks,
    GraphContextQuery,
    Opened,
    OwedItemsQuery,
    TurnRequest,
)
from mage_core.errors import ToolFailed
from mage_core.json import JsonValue
from mage_core.runs import RunError, RunFailure
from mage_core.testing.agents import a_request
from mage_infra import code_graph
from mage_infra.agents import image
from mage_infra.agents import record as records
from mage_infra.agents.image import Image
from mage_infra.agents.record import Record
from mage_infra.agents.review import TO_REPAIR, Objection, TurnReview
from mage_infra.agents.work import (
    ACCEPTED,
    NOTES_LIMIT,
    OVER,
    READ_LIMIT,
    STILL_CHECKING,
    STOPPED,
    Functions,
    Outcome,
    Phase,
    ReadSlice,
    Work,
)
from pydantic import BaseModel


class Summary(BaseModel):
    summary: str


CLEAN = "0 problems"
INVALID = "invalid Shop.sysml:1: the parser expected `;`"
MISSING = "doc-missing Shop::Till: the part definition has no `doc`"
UNTIED = "relation-untied Shop: Till and Door are related in the code graph, and not in the model"
UNTIED_TOO = (
    "relation-untied Shop: Till and Bell are related in the code graph, and not in the model"
)
DONE: JsonValue = {"summary": "Done."}
REVISED: JsonValue = {"summary": "Revised."}
SATISFIED = TurnReview(verdict="satisfied", objections=[])
TILL = "part def Shop { part till; }\n"
DOOR = "part def Shop { part door; }\n"
STATED = "relation-untied Shop: Till and Bell are related in the code graph, and not in the model"
BLOCKING = ("invalid Shop/TillFill.tla:2: the parser expected `==`",)


def a_piece(tmp_path: Path, **changes: Any) -> TurnRequest:
    """A piece of work on a checkout that holds the part's file, MAGE's own file and the `.git`
    pointer; it may write `/Shop.sysml` and the part's files."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    request = replace(
        a_request(
            tmp_path,
            message_id="behavior/Shop/behavior.after.0",
            writable=("/Shop.sysml", "/Shop/*.sysml", "/Shop/*.tla"),
        ),
        result_type=Summary,
        **changes,
    )
    (request.checkout / "Shop").mkdir(exist_ok=True)
    (request.checkout / "Shop.sysml").write_text("part def Shop;\n")
    (request.checkout / "Mage.sysml").write_text("library package Mage;\n")
    (request.checkout / ".git").write_text("gitdir: /store/.git/worktrees/shop\n")
    return request


class Checks:
    """The exact checks as a test plays them: its answers in order, the last one again once they
    run out; the folder of each run, and the files it held then."""

    def __init__(self, *answers: str) -> None:
        self.answers = list(answers) or [CLEAN]
        self.folders: list[Path] = []
        self.seen: list[Image] = []

    async def __call__(self, folder: Path) -> str:
        self.folders.append(folder)
        self.seen.append(image.take(folder))
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


class Clock:
    """The test's clock: time moves only when the test moves it."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class Held(Checks):
    """Checks that move `clock` by `takes` seconds as they start, then hold until `release` is
    set, and only then read their folder."""

    def __init__(self, clock: Clock, *answers: str, takes: float = 0.0) -> None:
        super().__init__(*answers)
        self.clock = clock
        self.takes = takes
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.finished = asyncio.Event()

    async def __call__(self, folder: Path) -> str:
        self.clock.now += self.takes
        self.started.set()
        await self.release.wait()
        answer = await super().__call__(folder)
        self.finished.set()
        return answer


class Swallowing:
    """Exact checks that move `clock` past the wait as they start, hold until they are
    cancelled, swallow the cancellation, and then answer clean all the same (or raise, when
    `raises`)."""

    def __init__(self, clock: Clock, *, raises: bool = False) -> None:
        self.clock = clock
        self.raises = raises
        self.ended = asyncio.Event()

    async def __call__(self, _folder: Path) -> str:
        self.clock.now += 46.0
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.Event().wait()
        self.ended.set()
        if self.raises:
            raise RuntimeError("the checker was cut off")
        return CLEAN


class Lingering:
    """A function of a folder that moves `clock` by `takes` as it starts and holds until it is
    cancelled; then it waits for `let_end`, logs that it ended (in `log`, when given), and ends
    cancelled (or raises, when `raises`). `task` is the task it ran in."""

    def __init__(
        self,
        clock: Clock,
        *,
        takes: float = 0.0,
        raises: bool = False,
        log: list[str] | None = None,
    ) -> None:
        self.clock = clock
        self.takes = takes
        self.raises = raises
        self.started = asyncio.Event()
        self.cut = asyncio.Event()
        self.let_end = asyncio.Event()
        self.log: list[str] = [] if log is None else log
        self.task: asyncio.Task[Any] | None = None

    async def __call__(self, _folder: Path) -> str:
        self.task = asyncio.current_task()
        self.clock.now += self.takes
        self.started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.cut.set()
            await self.let_end.wait()
            self.log.append("ended")
            if self.raises:
                raise RuntimeError("cut off") from None
            raise
        return CLEAN


async def settled(work: Work, log: list[str]) -> None:
    """`work` settled, and logged as settled in `log`."""
    await work.settle()
    log.append("settled")


class Owed:
    """`open_obligations` as a test plays it: its answers in order, and the checkout's files and
    the `not_kept` it was given at each call."""

    def __init__(self, *answers: Opened) -> None:
        self.answers = list(answers)
        self.calls: list[tuple[Image, tuple[str, ...]]] = []

    async def __call__(self, checkout: Path, not_kept: tuple[str, ...] = ()) -> Opened:
        self.calls.append((image.take(checkout), not_kept))
        return self.answers.pop(0)


def a_work(
    request: TurnRequest,
    checks: ExactChecks | None = None,
    *,
    tool_wait_s: float = 45.0,
    clock: Clock | None = None,
    quick_checks: CheckoutText | None = None,
    graph_evidence: CheckoutText | EvidenceQuery | None = None,
    owed_items: OwedItemsQuery | None = None,
    graph_context: GraphContextQuery | None = None,
    call_slice: CallSliceQuery | None = None,
) -> Work:
    return Work(
        request,
        Functions(
            checks or Checks(),
            quick_checks,
            graph_evidence,
            owed_items=owed_items,
            graph_context=graph_context,
            call_slice=call_slice,
        ),
        Record(request.message_id, request.thread_id),
        before=image.take(request.checkout),
        tool_wait_s=tool_wait_s,
        clock=clock or Clock(),
    )


def edit(request: TurnRequest, text: str = TILL, path: str = "Shop.sysml") -> None:
    target = request.checkout / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)


# --- working: a submission ---------------------------------------------------------------------


async def test_a_result_not_of_its_type_is_answered_with_what_the_type_needs_and_not_checked(
    tmp_path: Path,
) -> None:
    checks = Checks()
    work = a_work(a_piece(tmp_path), checks)

    answer = await work.submit({"summery": "Done."})

    assert "summary" in answer
    assert checks.folders == []
    assert work.state == "working"


async def test_a_result_with_a_field_its_type_does_not_have_is_not_of_its_type(
    tmp_path: Path,
) -> None:
    checks = Checks()
    work = a_work(a_piece(tmp_path), checks)

    answer = await work.submit({"summary": "Done.", "pieces": []})

    assert "pieces" in answer
    assert checks.folders == []
    assert work.state == "working"


async def test_a_result_given_as_a_json_string_is_read_as_the_object(tmp_path: Path) -> None:
    checks = Checks(CLEAN)
    work = a_work(a_piece(tmp_path), checks)

    answer = await work.submit('{"summary": "Done."}')
    await work.settle()

    assert answer.startswith(ACCEPTED)
    assert len(checks.folders) == 1
    assert work.outcome().result == DONE


async def test_a_string_that_is_not_the_json_of_an_object_is_not_of_its_type(
    tmp_path: Path,
) -> None:
    checks = Checks()
    work = a_work(a_piece(tmp_path), checks)

    answers = [await work.submit("Done."), await work.submit('["Done."]')]

    assert all("JSON object" in answer for answer in answers)
    assert checks.folders == []


async def test_mage_sysml_a_dotted_path_and_the_git_pointer_are_put_back(tmp_path: Path) -> None:
    request = a_piece(tmp_path)
    checks = Checks(INVALID)
    work = a_work(request, checks)
    before = image.take(request.checkout)
    edit(request)
    edit(request, "library package Mage { }\n", "Mage.sysml")
    edit(request, "gitdir: /elsewhere\n", ".git")
    edit(request, "part def Hidden;\n", ".hidden/Hidden.sysml")
    edit(request, "a note\n", "Notes/todo.txt")

    answer = await work.submit(DONE)

    on_disk = image.take(request.checkout)
    for kept_as_it_was in ("Mage.sysml", ".git"):
        assert on_disk[kept_as_it_was] == before[kept_as_it_was]
    assert checks.seen[0]["Mage.sysml"] == before["Mage.sysml"]
    assert ".git" not in checks.seen[0]  # the folder checked holds no pointer to the store
    for removed in (".hidden/Hidden.sysml", "Notes/todo.txt"):
        assert removed not in on_disk
        assert removed not in checks.seen[0]
        assert f"/{removed}" in answer
    assert on_disk["Shop.sysml"] == checks.seen[0]["Shop.sysml"] == TILL.encode()
    assert "/Mage.sysml" in answer
    assert "/.git" in answer
    assert INVALID in answer


async def test_the_folder_a_submission_is_checked_in_holds_no_git_pointer(tmp_path: Path) -> None:
    request = a_piece(tmp_path)
    checks = Checks()
    work = a_work(request, checks)

    await work.submit(DONE)

    assert ".git" not in checks.seen[0]
    assert not (checks.folders[0] / ".git").exists()
    assert (request.checkout / ".git").is_file()  # the checkout keeps its own


@pytest.mark.parametrize("message_id", [".", "..", "a/b"])
async def test_any_message_id_names_one_folder_of_the_images_and_of_the_scratch(
    tmp_path: Path, message_id: str
) -> None:
    request = a_piece(tmp_path, message_id=message_id)
    checks = Checks()
    work = a_work(request, checks)

    await work.submit(DONE)

    images, scratch = (
        (request.run_dir / "images").resolve(),
        (request.run_dir / "scratch").resolve(),
    )
    assert image.saved_in(request).resolve().parent == images
    assert (image.saved_in(request) / "receipt.work").is_dir()
    assert checks.folders[0].resolve().parent.parent == scratch


async def nothing_owed(_checkout: Path, not_kept: tuple[str, ...] = ()) -> Opened:
    return Opened((), True)


async def test_statements_only_mage_writes_are_taken_out_on_disk_too_and_named(
    tmp_path: Path,
) -> None:
    request = a_piece(tmp_path, open_obligations=nothing_owed)
    checks = Checks()
    work = a_work(request, checks)
    stated = '\\* @open relation-untied Shop "Till and Door"\n'
    edit(request, f"---- MODULE ShopFill ----\nTill == 1\n{stated}====\n", "Shop/TillFill.tla")

    answer = await work.submit(DONE)

    unstated = b"---- MODULE ShopFill ----\nTill == 1\n====\n"
    assert checks.seen[0]["Shop/TillFill.tla"] == unstated
    assert (request.checkout / "Shop" / "TillFill.tla").read_bytes() == unstated
    assert answer.endswith(
        "MAGE took out of /Shop/TillFill.tla the statements only MAGE writes: do not write them."
    )


async def test_statements_only_code_writes_are_taken_out_of_what_the_agent_changed(
    tmp_path: Path,
) -> None:
    request = a_piece(tmp_path, open_obligations=nothing_owed)
    stated = '\\* @open relation-untied Shop "Till and Door"\n'
    edit(request, f"---- MODULE ShopFill ----\n{stated}====\n", "Shop/DoorFill.tla")
    checks = Checks()
    work = a_work(request, checks)
    edit(request, f"---- MODULE ShopFill ----\nTill == 1\n{stated}====\n", "Shop/TillFill.tla")

    await work.submit(DONE)

    assert checks.seen[0]["Shop/TillFill.tla"] == b"---- MODULE ShopFill ----\nTill == 1\n====\n"
    assert checks.seen[0]["Shop/DoorFill.tla"].decode().count("@open") == 1  # not the agent's


async def test_statements_stay_when_nothing_may_be_left_open(tmp_path: Path) -> None:
    request = a_piece(tmp_path)
    checks = Checks()
    work = a_work(request, checks)
    stated = '\\* @open relation-untied Shop "Till and Door"\n'
    edit(request, f"---- MODULE ShopFill ----\n{stated}====\n", "Shop/TillFill.tla")

    await work.submit(DONE)

    assert b"@open" in checks.seen[0]["Shop/TillFill.tla"]


async def test_the_rules_are_asked_on_the_bytes_taken(tmp_path: Path) -> None:
    asked: list[tuple[Path, JsonValue, Image]] = []

    async def rules(folder: Path, result: JsonValue) -> str | None:
        asked.append((folder, result, image.take(folder)))
        return None

    request = a_piece(tmp_path, result_rules=rules)
    checks = Checks()
    work = a_work(request, checks)
    before = image.take(request.checkout)
    edit(request)
    edit(request, "changed\n", "Mage.sysml")

    await work.submit(DONE)

    ((folder, result, seen),) = asked
    assert folder != request.checkout
    assert folder.is_relative_to(request.run_dir / "scratch")
    assert folder == checks.folders[0]
    assert result == DONE
    assert seen["Shop.sysml"] == TILL.encode()
    assert seen["Mage.sysml"] == before["Mage.sysml"]


async def test_a_result_the_rules_refuse_is_answered_with_their_reason_and_not_checked(
    tmp_path: Path,
) -> None:
    async def rules(_folder: Path, _result: JsonValue) -> str | None:
        return "Name a piece that is one."

    checks = Checks()
    work = a_work(a_piece(tmp_path, result_rules=rules), checks)

    answer = await work.submit(DONE)

    assert "Name a piece that is one." in answer
    assert checks.folders == []
    assert work.state == "working"


async def test_clean_checks_save_the_receipt_before_accepted_is_answered(tmp_path: Path) -> None:
    request = a_piece(tmp_path)
    work = a_work(request, Checks(CLEAN))
    edit(request)
    edit(request, "part def Till;\n", "Shop/Till.sysml")

    answer = await work.submit(DONE)

    assert answer.startswith(ACCEPTED)
    assert work.state == "accepted"
    saved = records.read(request)
    assert saved is not None
    assert saved.receipt is not None
    assert saved.receipt["result"] == DONE
    assert saved.receipt["phase"] == "work"
    assert image.load(image.saved_in(request) / "receipt.work") == {
        "Shop.sysml": TILL.encode(),
        "Shop/Till.sysml": b"part def Till;\n",
    }


async def test_new_problems_are_answered_and_the_work_goes_on(tmp_path: Path) -> None:
    request = a_piece(tmp_path)
    work = a_work(request, Checks(INVALID, CLEAN))
    edit(request, "part def Shop { part till }\n")

    first = await work.submit(DONE)
    state = work.state
    edit(request)
    second = await work.submit(DONE)

    assert INVALID in first
    assert not first.startswith(STOPPED)
    assert state == "working"
    assert second.startswith(ACCEPTED)


async def test_each_submission_is_recorded_with_its_answer(tmp_path: Path) -> None:
    request = a_piece(tmp_path)
    work = a_work(request, Checks(INVALID, CLEAN))

    answers = [await work.submit({"summary": 1}), await work.submit(DONE), await work.submit(DONE)]

    saved = records.read(request)
    assert saved is not None
    assert [s["answer"] for s in saved.submissions] == answers
    assert [s["result"] for s in saved.submissions] == [{"summary": 1}, DONE, DONE]
    assert [s["phase"] for s in saved.submissions] == ["work"] * 3


# --- checking: the checks' answer, the wait, and a submission while they run --------------------


async def test_a_cycle_of_problems_ends_the_repairs(tmp_path: Path) -> None:
    work = a_work(a_piece(tmp_path), Checks(INVALID, MISSING, INVALID))

    answers = [await work.submit(DONE) for _ in range(3)]

    assert [answer.startswith(STOPPED) for answer in answers] == [False, False, True]
    assert INVALID in answers[2]
    assert work.state == "stopped"


async def test_the_same_problems_as_the_last_end_the_repairs(tmp_path: Path) -> None:
    work = a_work(a_piece(tmp_path), Checks(INVALID, INVALID))

    first = await work.submit(DONE)
    second = await work.submit(DONE)

    assert not first.startswith(STOPPED)
    assert second.startswith(STOPPED)
    assert INVALID in second
    assert work.state == "stopped"


async def test_only_openable_codes_for_the_second_time_end_the_repairs(tmp_path: Path) -> None:
    request = a_piece(tmp_path, openable=frozenset({"relation-untied"}))
    work = a_work(request, Checks(UNTIED, UNTIED_TOO))

    first = await work.submit(DONE)
    state = work.state
    second = await work.submit(DONE)

    assert UNTIED in first
    assert not first.startswith(STOPPED)  # first valid: its one repair of them
    assert state == "working"
    assert second.startswith(STOPPED)
    assert UNTIED_TOO in second
    assert work.state == "stopped"


async def test_openable_codes_among_others_are_problems_like_any_other(tmp_path: Path) -> None:
    request = a_piece(tmp_path, openable=frozenset({"relation-untied"}))
    work = a_work(request, Checks(f"{INVALID}\n{UNTIED}", f"{INVALID}\n{UNTIED_TOO}", UNTIED))

    answers = [await work.submit(DONE) for _ in range(3)]

    assert not any(answer.startswith(STOPPED) for answer in answers)
    assert work.state == "working"


async def test_openable_only_answers_that_are_not_consecutive_end_the_repairs(
    tmp_path: Path,
) -> None:
    request = a_piece(tmp_path, openable=frozenset({"relation-untied"}))
    work = a_work(request, Checks(UNTIED, INVALID, UNTIED_TOO))

    answers = [await work.submit(DONE) for _ in range(3)]

    assert [answer.startswith(STOPPED) for answer in answers] == [False, False, True]
    assert work.state == "stopped"


async def test_openable_codes_with_files_put_back_do_not_count_toward_the_end(
    tmp_path: Path,
) -> None:
    request = a_piece(tmp_path, openable=frozenset({"relation-untied"}))
    work = a_work(request, Checks(UNTIED, UNTIED_TOO))
    edit(request, "library package Mage { }\n", "Mage.sysml")

    first = await work.submit(DONE)
    second = await work.submit(DONE)

    assert "/Mage.sysml" in first
    assert not second.startswith(STOPPED)  # the first does not count: it had a file put back
    assert work.state == "working"


async def test_the_same_refusal_answered_before_ends_the_repairs(tmp_path: Path) -> None:
    async def rules(_folder: Path, _result: JsonValue) -> str | None:
        return "Name a piece that is one."

    checks = Checks()
    work = a_work(a_piece(tmp_path, result_rules=rules), checks)

    first = await work.submit(DONE)
    second = await work.submit(DONE)

    assert not first.startswith(STOPPED)
    assert second.startswith(STOPPED)
    assert "Name a piece that is one." in second
    assert work.state == "stopped"
    assert checks.folders == []
    await work.settle()
    assert work.outcome() == Outcome("stuck", DONE, "Name a piece that is one.")


async def test_different_refusals_go_on(tmp_path: Path) -> None:
    refusals = ["Name a piece that is one.", "Name each piece once."]

    async def rules(_folder: Path, _result: JsonValue) -> str | None:
        return refusals.pop(0)

    work = a_work(a_piece(tmp_path, result_rules=rules))

    answers = [await work.submit(DONE), await work.submit(DONE)]

    assert not any(answer.startswith(STOPPED) for answer in answers)
    assert work.state == "working"


async def test_still_checking_when_the_wait_passes_and_the_check_goes_on(tmp_path: Path) -> None:
    clock = Clock()
    checks = Held(clock, CLEAN, takes=46.0)
    work = a_work(a_piece(tmp_path), checks, clock=clock)

    answer = await work.submit(DONE)
    state = work.state
    checks.release.set()
    await checks.finished.wait()

    assert answer == STILL_CHECKING
    assert state == "checking"
    assert work.state == "accepted"


async def test_a_submission_while_checking_gets_that_checks_one_answer_and_starts_nothing(
    tmp_path: Path,
) -> None:
    clock = Clock()
    request = a_piece(tmp_path)
    checks = Held(clock, CLEAN, takes=46.0)
    work = a_work(request, checks, clock=clock)
    edit(request)

    first = await work.submit(DONE)
    edit(request, DOOR)
    checks.release.set()
    second = await work.submit({"summary": "Something else."})
    third = await work.submit(DONE)

    assert first == STILL_CHECKING
    assert second.startswith(ACCEPTED)
    assert not third.startswith(ACCEPTED)  # the one answer is given once
    assert len(checks.folders) == 1
    await work.settle()
    assert work.outcome().result == DONE
    assert (request.checkout / "Shop.sysml").read_text() == TILL


async def test_an_answer_no_call_waited_for_is_given_to_the_next_submission(
    tmp_path: Path,
) -> None:
    clock = Clock()
    checks = Held(clock, INVALID, takes=46.0)
    work = a_work(a_piece(tmp_path), checks, clock=clock)

    await work.submit(DONE)
    checks.release.set()
    await checks.finished.wait()
    state = work.state
    answer = await work.submit(DONE)

    assert state == "working"
    assert INVALID in answer
    assert len(checks.folders) == 1


async def test_checked_waits_for_the_running_check_and_gives_its_answer(tmp_path: Path) -> None:
    clock = Clock()
    checks = Held(clock, CLEAN, takes=46.0)
    work = a_work(a_piece(tmp_path), checks, clock=clock)

    first = await work.submit(DONE)
    waiting = asyncio.create_task(work.checked())
    done, _ = await asyncio.wait((waiting,), timeout=0)
    checks.release.set()
    answer = await waiting

    assert first == STILL_CHECKING
    assert not done  # it waited while the check held
    assert answer is not None
    assert answer.startswith(ACCEPTED)
    assert work.state == "accepted"


async def test_checked_gives_the_answer_of_an_ended_check_no_call_had(tmp_path: Path) -> None:
    clock = Clock()
    checks = Held(clock, INVALID, takes=46.0)
    work = a_work(a_piece(tmp_path), checks, clock=clock)

    await work.submit(DONE)
    checks.release.set()
    await checks.finished.wait()
    answer = await work.checked()

    assert answer is not None
    assert INVALID in answer
    assert work.state == "working"


async def test_checked_is_none_when_no_check_waits_for_a_call(tmp_path: Path) -> None:
    work = a_work(a_piece(tmp_path), Checks(INVALID))

    before = await work.checked()
    await work.submit(DONE)  # its answer is had by the call itself
    after = await work.checked()

    assert before is None
    assert after is None


async def test_checked_is_none_when_the_check_is_cancelled(tmp_path: Path) -> None:
    clock = Clock()
    checks = Held(clock, CLEAN, takes=46.0)
    work = a_work(a_piece(tmp_path), checks, clock=clock)

    await work.submit(DONE)
    waiting = asyncio.create_task(work.checked())
    await asyncio.wait((waiting,), timeout=0)
    work.stop()
    answer = await waiting

    assert answer is None
    assert work.state == "stopped"


async def test_the_answer_checked_gave_is_not_given_twice(tmp_path: Path) -> None:
    clock = Clock()
    checks = Held(clock, INVALID, CLEAN, takes=46.0)
    work = a_work(a_piece(tmp_path), checks, clock=clock)

    await work.submit(DONE)
    checks.release.set()
    first = await work.checked()
    second = await work.checked()
    submitted = await work.submit(DONE)  # a check of its own

    assert first is not None
    assert INVALID in first
    assert second is None
    assert submitted.startswith(ACCEPTED)
    assert len(checks.folders) == 2


class Ticking(Clock):
    """A clock that moves 50 s on each reading: every wait has passed when it is next read."""

    def __call__(self) -> float:
        self.now += 50.0
        return self.now


async def test_a_submission_waiting_on_a_check_past_its_own_wait_is_still_checking(
    tmp_path: Path,
) -> None:
    checks = Held(Clock())
    work = a_work(a_piece(tmp_path), checks, clock=Ticking())

    first = await work.submit(DONE)
    second = await work.submit({"summary": "Something else."})
    state = work.state
    checks.release.set()
    third = await work.submit(DONE)

    assert first == second == STILL_CHECKING
    assert state == "checking"
    assert third.startswith(ACCEPTED)
    assert len(checks.folders) == 1


async def test_whoever_waits_for_accepted_finds_the_receipt_saved(tmp_path: Path) -> None:
    clock = Clock()
    request = a_piece(tmp_path)
    checks = Held(clock, CLEAN, takes=46.0)
    work = a_work(request, checks, clock=clock)
    edit(request)

    async def waiting() -> tuple[str, JsonValue, Image | None]:
        answer = await work.submit(DONE)
        saved = records.read(request)  # read at once, as the answer arrives
        receipt = None if saved is None else saved.receipt
        return answer, receipt, image.load(image.saved_in(request) / "receipt.work")

    first = await work.submit(DONE)
    waiter = asyncio.create_task(waiting())
    checks.release.set()
    answer, receipt, saved_files = await waiter

    assert first == STILL_CHECKING
    assert answer.startswith(ACCEPTED)
    assert receipt is not None
    assert saved_files == {"Shop.sysml": TILL.encode()}


def test_phases_exclude_second_look() -> None:
    assert get_args(Phase) == ("work", "revision")


async def test_an_answer_no_call_had_in_one_phase_is_not_given_in_the_next(
    tmp_path: Path,
) -> None:
    clock = Clock()
    request = a_piece(tmp_path)
    checks = Held(clock, CLEAN, INVALID, takes=46.0)
    work = a_work(request, checks, clock=clock)
    edit(request)
    first = await work.submit(DONE)
    checks.release.set()
    await checks.finished.wait()  # accepted, and no call has had the answer
    work.stop()
    await work.settle()
    work.begin("revision")
    edit(request, DOOR)

    second = await work.submit(REVISED)

    assert first == STILL_CHECKING
    assert INVALID in second  # its own check's answer
    assert len(checks.folders) == 2
    assert checks.seen[1]["Shop.sysml"] == DOOR.encode()


async def test_an_edit_during_a_check_is_not_in_its_answer(tmp_path: Path) -> None:
    request = a_piece(tmp_path)
    checks = Held(Clock())
    work = a_work(request, checks)
    edit(request)

    submitting = asyncio.create_task(work.submit(DONE))
    await checks.started.wait()
    edit(request, DOOR)
    checks.release.set()
    answer = await submitting

    assert answer.startswith(ACCEPTED)
    assert checks.seen[0]["Shop.sysml"] == TILL.encode()


async def test_progress_is_reported_every_ten_seconds_of_a_check(tmp_path: Path) -> None:
    clock = Clock()
    checks = Held(clock, CLEAN, takes=10.0)
    reported: list[float] = []

    async def progress() -> None:
        reported.append(clock.now)
        clock.now += 10.0
        if len(reported) == 2:
            checks.release.set()

    work = a_work(a_piece(tmp_path), checks, clock=clock)

    answer = await work.submit(DONE, progress=progress)

    assert reported == [10.0, 20.0]
    assert answer.startswith(ACCEPTED)


# --- stop, blocked, begin, end --------------------------------------------------------------------


async def test_stop_cancels_a_running_check(tmp_path: Path) -> None:
    checks = Held(Clock())
    work = a_work(a_piece(tmp_path), checks)

    submitting = asyncio.create_task(work.submit(DONE))
    await checks.started.wait()
    work.stop()

    assert await submitting == OVER
    assert work.state == "stopped"
    assert checks.folders == []  # cancelled while it held, before it read its folder
    assert await work.submit(DONE) == OVER


async def test_stop_while_working_takes_no_more_submissions(tmp_path: Path) -> None:
    checks = Checks(INVALID)
    work = a_work(a_piece(tmp_path), checks)
    await work.submit(DONE)

    work.stop()

    assert work.state == "stopped"
    assert await work.submit(DONE) == OVER
    assert len(checks.folders) == 1


async def test_a_check_that_ends_despite_its_cancel_acts_on_nothing(tmp_path: Path) -> None:
    clock = Clock()
    request = a_piece(tmp_path)
    checks = Swallowing(clock)
    work = a_work(request, checks, clock=clock)
    edit(request)
    answer = await work.submit(DONE)

    work.stop()
    await checks.ended.wait()  # it answered clean after its cancel
    await work.settle()

    assert answer == STILL_CHECKING
    saved = records.read(request)
    assert saved is not None
    assert saved.receipt is None
    assert saved.submissions == []
    assert not image.saved_in(request).exists()
    assert work.outcome() == Outcome("stuck", DONE, None)


async def test_a_check_that_raises_after_its_cancel_acts_on_nothing(tmp_path: Path) -> None:
    clock = Clock()
    request = a_piece(tmp_path)
    work = a_work(request, Swallowing(clock, raises=True), clock=clock)
    await work.submit(DONE)

    work.stop()
    await work.settle()

    saved = records.read(request)
    assert saved is not None
    assert saved.error is None
    assert work.outcome() == Outcome("stuck", DONE, None)


async def test_a_failure_after_the_state_moved_makes_settle_raise_it(tmp_path: Path) -> None:
    request = a_piece(tmp_path)
    record_file = request.run_dir / records.RECORDS / f"{quote(request.message_id, safe='')}.json"

    async def checks(_folder: Path) -> str:
        record_file.mkdir(parents=True)  # from here, the record cannot be saved
        return INVALID

    work = a_work(request, checks)

    with pytest.raises(IsADirectoryError):
        await work.submit(DONE)  # the answer cannot be recorded either
    with pytest.raises(IsADirectoryError):
        await work.settle()


async def test_a_failure_whose_record_cannot_be_saved_still_stops_the_work(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    request = a_piece(tmp_path)
    record_file = request.run_dir / records.RECORDS / f"{quote(request.message_id, safe='')}.json"
    work = a_work(request)
    record_file.mkdir(parents=True)  # from here, the record cannot be saved
    failure = ToolFailed("submit", "PermissionError: errno 13 (Permission denied)")

    work.fail(failure)

    assert work.state == "stopped"
    assert await work.submit(DONE) == OVER
    with pytest.raises(ToolFailed):
        await work.settle()
    assert "IsADirectoryError" in caplog.text


async def test_a_cancel_of_settle_goes_through_and_a_later_settle_still_waits(
    tmp_path: Path,
) -> None:
    clock = Clock()
    checks = Lingering(clock, takes=46.0)
    work = a_work(a_piece(tmp_path), checks, clock=clock)
    await work.submit(DONE)

    settling = asyncio.create_task(work.settle())
    await checks.cut.wait()
    settling.cancel()
    with pytest.raises(asyncio.CancelledError):
        await settling
    later = asyncio.create_task(settled(work, checks.log))
    checks.let_end.set()
    await later

    assert checks.log == ["ended", "settled"]


async def test_settle_awaits_a_cancelled_check_before_it_puts_any_file_back(
    tmp_path: Path,
) -> None:
    clock = Clock()
    checks = Swallowing(clock)
    work = a_work(a_piece(tmp_path), checks, clock=clock)
    await work.submit(DONE)

    work.stop()
    await work.settle()

    assert checks.ended.is_set()


async def test_blocked_cancels_a_running_check_records_the_reason_and_keeps_the_files(
    tmp_path: Path,
) -> None:
    request = a_piece(tmp_path)
    checks = Held(Clock())
    work = a_work(request, checks)
    edit(request)
    reason = "The code this part names is not in the repository."

    submitting = asyncio.create_task(work.submit(DONE))
    await checks.started.wait()
    answer = work.blocked(reason)
    touched = await work.settle()

    assert await submitting == OVER
    assert answer != OVER
    assert work.state == "blocked"
    assert touched == ()
    assert (request.checkout / "Shop.sysml").read_text() == TILL
    assert work.outcome() == Outcome("blocked", feedback=reason)
    saved = records.read(request)
    assert saved is not None
    assert saved.blocked == reason


async def test_blocked_after_accepted_is_answered_over(tmp_path: Path) -> None:
    work = a_work(a_piece(tmp_path))
    await work.submit(DONE)

    assert work.blocked("Too late.") == OVER
    assert await work.submit(DONE) == OVER
    assert work.state == "accepted"


async def test_blocked_in_the_first_phase_puts_back_what_lies_outside_the_patterns(
    tmp_path: Path,
) -> None:
    request = a_piece(tmp_path)
    work = a_work(request)
    before = image.take(request.checkout)
    edit(request)
    edit(request, "library package Mage { }\n", "Mage.sysml")
    edit(request, "gitdir: /elsewhere\n", ".git")
    edit(request, "a note\n", "Notes/todo.txt")

    work.blocked("No code.")
    touched = await work.settle()

    on_disk = image.take(request.checkout)
    assert touched == (".git", "Mage.sysml", "Notes/todo.txt")
    assert on_disk == {**before, "Shop.sysml": TILL.encode()}  # the agent's own file stays
    assert work.outcome() == Outcome("blocked", feedback="No code.")


async def test_blocked_in_a_later_phase_falls_back_to_the_receipt(tmp_path: Path) -> None:
    request = a_piece(tmp_path)
    work = a_work(request)
    edit(request)
    await work.submit(DONE)
    await work.settle()
    work.begin("revision")
    edit(request, DOOR)
    reason = "The objection asks for code the repository does not have."

    work.blocked(reason)
    touched = await work.settle()

    assert work.state == "accepted"
    assert work.outcome() == Outcome("accepted", DONE)
    assert touched == ("Shop.sysml",)
    assert (request.checkout / "Shop.sysml").read_text() == TILL
    saved = records.read(request)
    assert saved is not None
    assert saved.blocked == reason


async def test_begin_keeps_the_receipt_and_forgets_the_problems_answered(tmp_path: Path) -> None:
    work = a_work(a_piece(tmp_path), Checks(INVALID, CLEAN, INVALID))
    await work.submit(DONE)
    await work.submit(DONE)

    work.begin("revision")
    began = (work.state, work.phase)
    answer = await work.submit(DONE)

    assert began == ("working", "revision")
    assert INVALID in answer
    assert not answer.startswith(STOPPED)


async def test_a_phase_begins_only_once_accepted(tmp_path: Path) -> None:
    work = a_work(a_piece(tmp_path))

    with pytest.raises(RuntimeError, match="accepted"):
        work.begin("revision")
    assert work.state == "working"


async def test_end_cancels_a_running_check(tmp_path: Path) -> None:
    checks = Held(Clock())
    work = a_work(a_piece(tmp_path), checks)

    submitting = asyncio.create_task(work.submit(DONE))
    await checks.started.wait()
    work.end()

    assert await submitting == OVER
    assert work.state == "ended"


async def test_end_keeps_the_outcome_and_answers_over(tmp_path: Path) -> None:
    work = a_work(a_piece(tmp_path))
    await work.submit(DONE)
    await work.settle()

    work.end()

    assert work.state == "ended"
    assert work.outcome() == Outcome("accepted", DONE)
    assert await work.submit(DONE) == OVER
    assert await work.settle() == ()


async def test_checks_that_raise_stop_the_work_and_its_settling_raises_it(tmp_path: Path) -> None:
    async def gone(_folder: Path) -> str:
        raise RuntimeError("the checker is gone")

    request = a_piece(tmp_path)
    work = a_work(request, gone)

    answer = await work.submit(DONE)

    assert answer.startswith(STOPPED)
    assert work.state == "stopped"
    with pytest.raises(RuntimeError, match="the checker is gone"):
        await work.settle()
    saved = records.read(request)
    assert saved is not None
    assert saved.error == "RuntimeError: the checker is gone"


# --- settle and the outcome -----------------------------------------------------------------------


async def test_an_outcome_is_had_only_once_settled(tmp_path: Path) -> None:
    work = a_work(a_piece(tmp_path))
    await work.submit(DONE)

    with pytest.raises(RuntimeError, match="settled"):
        work.outcome()


async def test_settle_puts_back_from_the_receipt_what_changed_after_accepted(
    tmp_path: Path,
) -> None:
    request = a_piece(tmp_path)
    before = image.take(request.checkout)
    work = a_work(request)
    edit(request)
    await work.submit(DONE)
    edit(request, DOOR)
    edit(request, "part def Door;\n", "Shop/Door.sysml")
    edit(request, "library package Mine;\n", "Mage.sysml")

    touched = await work.settle()
    again = await work.settle()

    assert touched == ("Mage.sysml", "Shop.sysml", "Shop/Door.sysml")
    assert again == ()
    assert image.take(request.checkout) == {**before, "Shop.sysml": TILL.encode()}
    assert work.outcome() == Outcome("accepted", DONE)


async def test_a_revision_that_is_not_accepted_falls_back_to_the_receipt(tmp_path: Path) -> None:
    request = a_piece(tmp_path)
    work = a_work(request, Checks(CLEAN, INVALID))
    edit(request)
    await work.submit(DONE)
    work.begin("revision")
    edit(request, DOOR)
    await work.submit(REVISED)
    work.stop()

    touched = await work.settle()

    assert work.state == "accepted"
    assert work.outcome() == Outcome("accepted", DONE)
    assert touched == ("Shop.sysml",)
    assert (request.checkout / "Shop.sysml").read_text() == TILL


async def test_a_later_phase_stopped_with_no_submission_falls_back_to_the_receipt(
    tmp_path: Path,
) -> None:
    request = a_piece(tmp_path)
    work = a_work(request)
    edit(request)
    await work.submit(DONE)
    await work.settle()
    work.begin("revision")
    edit(request, DOOR)
    work.stop()

    touched = await work.settle()

    assert work.state == "accepted"
    assert work.outcome() == Outcome("accepted", DONE)
    assert touched == ("Shop.sysml",)
    assert (request.checkout / "Shop.sysml").read_text() == TILL


async def test_an_accepted_revision_is_the_receipt_that_stands(tmp_path: Path) -> None:
    request = a_piece(tmp_path)
    work = a_work(request)
    edit(request)
    await work.submit(DONE)
    work.begin("revision")
    edit(request, DOOR)

    answer = await work.submit(REVISED)
    await work.settle()

    assert answer.startswith(ACCEPTED)
    assert work.outcome() == Outcome("accepted", REVISED)
    saved = records.read(request)
    assert saved is not None
    assert saved.receipt is not None
    assert saved.receipt["phase"] == "revision"
    assert image.load(image.saved_in(request) / "receipt.revision") == {"Shop.sysml": DOOR.encode()}
    assert image.load(image.saved_in(request) / "receipt.work") == {"Shop.sysml": TILL.encode()}


async def test_a_first_phase_stopped_with_a_typed_submission_is_put_back_to_its_bytes_and_stuck(
    tmp_path: Path,
) -> None:
    request = a_piece(tmp_path)
    work = a_work(request, Checks(INVALID, MISSING))
    edit(request, "part def Shop { part till }\n")
    await work.submit({"summary": "First."})
    edit(request)
    await work.submit(DONE)
    edit(request, DOOR)  # after its last submission
    work.stop()

    touched = await work.settle()

    assert work.state == "stopped"
    assert work.outcome() == Outcome("stuck", DONE, MISSING)
    assert touched == ("Shop.sysml",)
    assert (request.checkout / "Shop.sysml").read_text() == TILL


async def test_a_first_phase_stopped_with_no_typed_submission_is_put_back_to_before_and_nothing(
    tmp_path: Path,
) -> None:
    request = a_piece(tmp_path)
    before = image.take(request.checkout)
    checks = Checks()
    work = a_work(request, checks)
    edit(request)
    await work.submit({"summery": "Done."})
    work.stop()

    await work.settle()

    assert work.outcome() == Outcome("nothing")
    assert image.take(request.checkout) == before
    assert checks.folders == []


async def test_an_outcome_is_never_overwritten(tmp_path: Path) -> None:
    owed = Owed(Opened((STATED,), True))
    request = a_piece(tmp_path, open_obligations=owed, openable=frozenset({"relation-untied"}))
    work = a_work(request, Checks(UNTIED, UNTIED_TOO))
    edit(request)
    await work.submit(DONE)
    await work.submit(DONE)
    await work.settle()
    first = work.outcome()
    settled = image.take(request.checkout)
    edit(request, DOOR)

    touched = await work.settle()

    assert work.outcome() == first
    assert len(owed.calls) == 1
    assert touched == ("Shop.sysml",)
    assert image.take(request.checkout) == settled


# --- revert: a kept later phase dropped -----------------------------------------------------------


async def test_revert_after_a_kept_revision_makes_the_receipt_before_it_stand(
    tmp_path: Path,
) -> None:
    request = a_piece(tmp_path)
    work = a_work(request)
    edit(request)
    await work.submit(DONE)
    await work.settle()
    work.begin("revision")
    edit(request, DOOR)
    await work.submit(REVISED)
    await work.settle()

    touched = work.revert()

    assert touched == ("Shop.sysml",)
    assert (request.checkout / "Shop.sysml").read_text() == TILL
    assert work.state == "accepted"
    assert work.outcome() == Outcome("accepted", DONE)
    saved = records.read(request)
    assert saved is not None
    assert saved.receipt is not None
    assert (saved.receipt["phase"], saved.receipt["result"]) == ("work", DONE)


async def test_revert_is_refused_in_the_first_phase(tmp_path: Path) -> None:
    request = a_piece(tmp_path)
    work = a_work(request)
    edit(request)
    await work.submit(DONE)
    await work.settle()

    with pytest.raises(RuntimeError, match="later phase"):
        work.revert()
    assert work.outcome() == Outcome("accepted", DONE)


async def test_revert_is_refused_when_the_later_phase_was_not_accepted(tmp_path: Path) -> None:
    request = a_piece(tmp_path)
    work = a_work(request, Checks(CLEAN, INVALID))
    edit(request)
    await work.submit(DONE)
    await work.settle()
    work.begin("revision")
    edit(request, DOOR)
    await work.submit(REVISED)
    await work.settle()  # falls back to the first receipt

    with pytest.raises(RuntimeError, match="accepted"):
        work.revert()
    assert (request.checkout / "Shop.sysml").read_text() == TILL


async def test_revert_is_refused_before_the_later_phase_is_settled(tmp_path: Path) -> None:
    request = a_piece(tmp_path)
    work = a_work(request)
    edit(request)
    await work.submit(DONE)
    await work.settle()
    work.begin("revision")
    edit(request, DOOR)
    await work.submit(REVISED)

    with pytest.raises(RuntimeError, match="settled"):
        work.revert()


# --- what may be left open ------------------------------------------------------------------------


async def test_a_work_left_open_is_opened_and_never_accepted(tmp_path: Path) -> None:
    owed = Owed(Opened((STATED,), True))
    request = a_piece(tmp_path, open_obligations=owed, openable=frozenset({"relation-untied"}))
    work = a_work(request, Checks(UNTIED, UNTIED_TOO))
    edit(request)
    await work.submit(DONE)
    stopped = await work.submit(DONE)

    await work.settle()

    assert stopped.startswith(STOPPED)
    assert work.state == "stopped"
    assert work.outcome() == Outcome(
        "opened",
        DONE,
        f"MAGE ended the piece of work with what it still owed stated open:\n- {STATED}",
    )
    ((files, not_kept),) = owed.calls
    assert files["Shop.sysml"] == TILL.encode()
    assert not_kept == ()
    saved = records.read(request)
    assert saved is not None
    assert saved.opened == [STATED]
    assert not saved.put_back


async def test_a_work_not_put_back_left_with_more_than_it_may_leave_open_is_stuck(
    tmp_path: Path,
) -> None:
    owed = Owed(Opened((), False, BLOCKING))
    request = a_piece(tmp_path, open_obligations=owed)
    work = a_work(request, Checks(INVALID))
    edit(request)
    await work.submit(DONE)
    await work.submit(DONE)

    await work.settle()

    assert work.outcome() == Outcome("stuck", DONE, INVALID)
    assert len(owed.calls) == 1
    assert (request.checkout / "Shop.sysml").read_text() == TILL


async def test_a_specification_left_with_more_is_put_back_and_stated_not_kept(
    tmp_path: Path,
) -> None:
    owed = Owed(Opened((), False, BLOCKING), Opened((STATED,), True))
    request = a_piece(tmp_path, open_obligations=owed, puts_back=True)
    edit(request, "---- MODULE ShopFill ----\n====\n", "Shop/TillFill.tla")  # what code wrote
    before = image.take(request.checkout)
    work = a_work(request, Checks(INVALID))
    agents = "---- MODULE ShopFill ----\nTill ==\n====\n"
    edit(request, agents, "Shop/TillFill.tla")
    await work.submit(DONE)
    await work.submit(DONE)

    await work.settle()

    assert [not_kept for _, not_kept in owed.calls] == [(), BLOCKING]
    assert owed.calls[1][0] == before
    assert image.take(request.checkout) == before
    assert work.outcome() == Outcome(
        "opened",
        DONE,
        "MAGE ended the piece of work with what it still owed stated open over the files as they "
        f"were before it: the agent's files were not kept, for {BLOCKING[0]}:\n- {STATED}",
    )
    saved = records.read(request)
    assert saved is not None
    assert saved.not_kept == {"Shop/TillFill.tla": agents}
    assert saved.put_back


async def test_a_specification_that_cannot_be_stated_open_even_put_back_is_stuck(
    tmp_path: Path,
) -> None:
    owed = Owed(Opened((), False, BLOCKING), Opened((), False, BLOCKING))
    request = a_piece(tmp_path, open_obligations=owed, puts_back=True)
    before = image.take(request.checkout)
    work = a_work(request, Checks(INVALID))
    edit(request)
    await work.submit(DONE)
    await work.submit(DONE)

    await work.settle()

    assert work.outcome() == Outcome("stuck", DONE, INVALID)
    assert len(owed.calls) == 2
    assert image.take(request.checkout) == before


# --- the tools that change no state ---------------------------------------------------------------


def _refresh_digests(request: TurnRequest) -> None:
    digests: dict[str, str] = {}
    for path in sorted(request.kept):
        candidate = request.repository / path
        if candidate.exists() and candidate.is_file():
            try:
                digests[path] = hashlib.sha256(candidate.read_bytes()).hexdigest()
            except OSError:
                continue
    request.graph_file.parent.mkdir(parents=True, exist_ok=True)
    request.graph_file.with_name("digests.json").write_text(json.dumps(digests), encoding="utf-8")


def a_repository(request: TurnRequest) -> TurnRequest:
    """The request over a repository with a kept file, two the walk dropped, and two kept links:
    one to `.env`, one to a file out of the repository."""
    repository = request.repository
    (repository / "services").mkdir(parents=True)
    (repository / "suppliers").mkdir()
    (repository / "docs").mkdir()
    (repository / "services" / "billing.py").write_text("one\ntwo\nthree\nfour\n")
    (repository / "suppliers" / "price_list.py").write_text("IGNORED_MARKER\n")
    (repository / ".env").write_text("PAYMENT_KEY=sk-toy-0\n")
    (repository.parent / "outside.txt").write_text("OUTSIDE_MARKER\n")
    (repository / "docs" / "key.md").symlink_to("../.env")
    (repository / "docs" / "outside.md").symlink_to(repository.parent / "outside.txt")
    kept = {"services/billing.py", "docs/key.md", "docs/outside.md"}
    updated = replace(request, kept=frozenset(kept))
    _refresh_digests(updated)
    return updated


async def test_check_runs_the_quick_checks_on_the_checkout_as_it_is(tmp_path: Path) -> None:
    request = a_piece(tmp_path)
    exact, quick = Checks(INVALID), Checks(MISSING)
    work = a_work(request, exact, quick_checks=quick)
    edit(request)

    answer = await work.check()

    assert answer == MISSING
    assert quick.folders == [request.checkout]
    assert quick.seen[0]["Shop.sysml"] == TILL.encode()
    assert exact.folders == []
    assert work.state == "working"


async def test_check_without_quick_checks_runs_the_exact_checks(tmp_path: Path) -> None:
    request = a_piece(tmp_path)
    exact = Checks(INVALID)
    work = a_work(request, exact)

    assert await work.check() == INVALID
    assert exact.folders == [request.checkout]


class Slow:
    """A function of the checkout that moves `clock` past the wait as it starts and holds until
    it is cancelled, which it records."""

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.cancelled = asyncio.Event()

    async def __call__(self, _checkout: Path) -> str:
        self.clock.now += 46.0
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.cancelled.set()
            raise
        return CLEAN


async def test_a_check_that_does_not_finish_in_time_is_cancelled(tmp_path: Path) -> None:
    clock = Clock()
    slow = Slow(clock)
    work = a_work(a_piece(tmp_path), quick_checks=slow, clock=clock)

    async with asyncio.timeout(5):  # a guard: the clock alone decides the wait
        answer = await work.check()
        await slow.cancelled.wait()

    assert answer == (
        "MAGE's quick check did not finish in time: call `submit`, which checks in full."
    )
    assert work.state == "working"


async def test_a_late_check_that_raises_after_its_cancel_never_fails_the_piece_of_work(
    tmp_path: Path,
) -> None:
    clock = Clock()
    quick = Lingering(clock, takes=46.0, raises=True)
    quick.let_end.set()
    work = a_work(a_piece(tmp_path), quick_checks=quick, clock=clock)

    late = await work.check()
    accepted = await work.submit(DONE)
    await work.settle()

    assert late.startswith("MAGE's quick check did not finish in time")
    assert accepted.startswith(ACCEPTED)
    assert quick.log == ["ended"]
    assert work.outcome() == Outcome("accepted", DONE)


async def test_a_call_cut_while_settle_waits_is_awaited_before_it_returns(
    tmp_path: Path,
) -> None:
    clock, log = Clock(), list[str]()
    quick = Lingering(clock, takes=46.0, log=log)
    asked = Lingering(clock, takes=46.0, log=log)
    work = a_work(a_piece(tmp_path), quick_checks=quick, graph_evidence=asked, clock=clock)
    await work.check()
    await work.submit(DONE)

    settling = asyncio.create_task(settled(work, log))
    late = await work.evidence()  # the reviewer's, cut while settle waits on the quick check
    assert quick.task is not None
    quick.task.add_done_callback(lambda _: asked.let_end.set())  # after settle's own wake-up
    quick.let_end.set()
    async with asyncio.timeout(5):  # a guard
        await settling

    assert late.startswith("MAGE's evidence did not come in time")
    assert log == ["ended", "ended", "settled"]


async def test_a_caller_cancelled_during_a_quick_check_leaves_it_cancelled(
    tmp_path: Path,
) -> None:
    quick = Lingering(Clock())
    work = a_work(a_piece(tmp_path), quick_checks=quick)

    calling = asyncio.create_task(work.check())
    await quick.started.wait()
    calling.cancel()
    with pytest.raises(asyncio.CancelledError):
        await calling
    async with asyncio.timeout(5):  # a guard: the cancel reaches the check at once
        await quick.cut.wait()
    later = asyncio.create_task(settled(work, quick.log))
    quick.let_end.set()
    await later

    assert quick.log == ["ended", "settled"]


async def test_evidence_that_does_not_come_in_time_is_cancelled(tmp_path: Path) -> None:
    clock = Clock()
    slow = Slow(clock)
    work = a_work(a_piece(tmp_path), graph_evidence=slow, clock=clock)

    async with asyncio.timeout(5):  # a guard: the clock alone decides the wait
        answer = await work.evidence()
        await slow.cancelled.wait()

    assert answer == "MAGE's evidence did not come in time: go on without it, or ask again."
    assert work.state == "working"


async def test_evidence_answers_for_the_checkout_as_it_is(tmp_path: Path) -> None:
    request = a_piece(tmp_path)
    asked: list[Path] = []

    async def evidence(checkout: Path) -> str:
        asked.append(checkout)
        return "## Pieces\n\nTill and Door: 3 calls."

    work = a_work(request, graph_evidence=evidence)

    assert await work.evidence() == "## Pieces\n\nTill and Door: 3 calls."
    assert asked == [request.checkout]


async def test_evidence_says_so_when_the_piece_of_work_has_none(tmp_path: Path) -> None:
    answer = await a_work(a_piece(tmp_path)).evidence()

    assert "no evidence" in answer


async def test_read_answers_a_kept_file_and_refuses_one_the_walk_dropped(tmp_path: Path) -> None:
    request = a_repository(a_piece(tmp_path))
    work = a_work(request)

    whole = await work.read([ReadSlice("services/billing.py")])
    lines = await work.read(
        [ReadSlice(str(request.repository / "services" / "billing.py"), first=2, last=3)]
    )
    dropped = [
        await work.read([ReadSlice(path)])
        for path in ("suppliers/price_list.py", ".env", "../x.py")
    ]

    assert whole == "1\tone\n2\ttwo\n3\tthree\n4\tfour\n"
    assert lines == "2\ttwo\n3\tthree\n"
    for answer in dropped:
        assert "did not keep" in answer
        assert "IGNORED_MARKER" not in answer
        assert "sk-toy" not in answer
        assert "OUTSIDE_MARKER" not in answer


@pytest.mark.parametrize(
    "spelled", ["/services/billing.py", "./services/billing.py", "services//billing.py"]
)
async def test_read_takes_another_spelling_of_a_kept_file(tmp_path: Path, spelled: str) -> None:
    work = a_work(a_repository(a_piece(tmp_path)))

    assert await work.read([ReadSlice(spelled)]) == "1\tone\n2\ttwo\n3\tthree\n4\tfour\n"


async def test_read_answers_a_kept_dotted_file_as_dotted(tmp_path: Path) -> None:
    request = a_repository(a_piece(tmp_path))
    (request.repository / ".github").mkdir()
    (request.repository / ".github" / "ci.yml").write_text("on: push\n")
    updated = replace(request, kept=request.kept | {".github/ci.yml"})
    _refresh_digests(updated)
    work = a_work(updated)

    answer = await work.read([ReadSlice(".github/ci.yml")])

    assert "dotted" in answer
    assert "did not keep" not in answer
    assert "on: push" not in answer


async def test_read_answers_a_kept_link_out_as_one_that_leads_to_no_file_mage_serves(
    tmp_path: Path,
) -> None:
    work = a_work(a_repository(a_piece(tmp_path)))

    for path in ("docs/key.md", "docs/outside.md"):
        answer = await work.read([ReadSlice(path)])
        assert "does not lead to a file" in answer
        assert "did not keep" not in answer


@pytest.mark.parametrize(
    ("first", "last", "said"),
    [
        (9, None, "services/billing.py has 4 lines: line 9 is past its end."),
        (None, -1, "Lines are numbered from 1: services/billing.py has 4 lines."),
        (None, 0, "Lines are numbered from 1: services/billing.py has 4 lines."),
        (3, 2, "`last` (2) is before `first` (3): no line is between them."),
    ],
)
async def test_read_says_so_of_a_range_that_holds_no_line(
    tmp_path: Path, first: int | None, last: int | None, said: str
) -> None:
    work = a_work(a_repository(a_piece(tmp_path)))

    assert await work.read([ReadSlice("services/billing.py", first, last)]) == said


async def test_read_says_so_of_an_empty_file(tmp_path: Path) -> None:
    request = a_repository(a_piece(tmp_path))
    (request.repository / "services" / "__init__.py").write_text("")
    updated = replace(request, kept=request.kept | {"services/__init__.py"})
    _refresh_digests(updated)
    work = a_work(updated)

    assert await work.read([ReadSlice("services/__init__.py")]) == "services/__init__.py is empty."


async def test_a_file_over_the_limit_is_cut_with_its_count_of_lines_and_how_to_read_on(
    tmp_path: Path,
) -> None:
    request = a_repository(a_piece(tmp_path))
    line = "x" * 99
    count = READ_LIMIT // 100 * 2
    (request.repository / "services" / "big.py").write_text(f"{line}\n" * count)
    updated = replace(request, kept=request.kept | {"services/big.py"})
    _refresh_digests(updated)
    work = a_work(updated)

    answer = await work.read([ReadSlice("services/big.py")])

    body, _, said = answer.rpartition("\n\n")
    assert len(body) <= READ_LIMIT
    shown = body.count("\n") + 1
    assert body.endswith(f"{shown}\t{line}")
    assert said == (
        f"[services/big.py has {count} lines; MAGE shows lines 1 to {shown} of them, to keep an "
        f"answer within {READ_LIMIT:,} characters. Call `read` with `first` {shown + 1} for "
        "the rest.]"
    )
    assert await work.read([ReadSlice("services/big.py", first=shown + 1, last=shown + 1)]) == (
        f"{shown + 1}\t{line}\n"
    )


async def test_a_line_longer_than_the_limit_is_cut_and_said_so(tmp_path: Path) -> None:
    request = a_repository(a_piece(tmp_path))
    (request.repository / "services" / "min.js").write_text("y" * (READ_LIMIT + 10) + "\nz\n")
    updated = replace(request, kept=request.kept | {"services/min.js"})
    _refresh_digests(updated)
    work = a_work(updated)

    answer = await work.read([ReadSlice("services/min.js")])

    body, _, said = answer.rpartition("\n\n")
    assert len(body) <= READ_LIMIT
    assert body.startswith("1\tyyy")
    assert said == (
        f"[Line 1 of services/min.js has {READ_LIMIT + 10:,} characters; MAGE shows its start, to "
        f"keep an answer within {READ_LIMIT:,} characters. Call `read` with `first` 2 for the "
        "rest.]"
    )


async def test_read_reads_the_file_off_the_event_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work = a_work(a_repository(a_piece(tmp_path)))
    loop = threading.get_ident()
    read_on: list[int] = []
    verify_kept = code_graph.verify_kept_source

    def reading(*args: Any, **kwargs: Any) -> code_graph.SourceCheckResult:
        read_on.append(threading.get_ident())
        return verify_kept(*args, **kwargs)

    monkeypatch.setattr(code_graph, "verify_kept_source", reading)
    await work.read([ReadSlice("services/billing.py")])

    assert read_on
    assert loop not in read_on


async def test_notes_refuses_a_text_over_the_limit_and_writes_nothing(tmp_path: Path) -> None:
    request = a_piece(tmp_path)
    work = a_work(request)
    work.notes("Till takes payments.\n")

    answer = work.notes("x" * (NOTES_LIMIT + 1))

    assert f"{NOTES_LIMIT:,} characters" in answer
    assert (request.notes_dir / request.notes_file).read_text() == "Till takes payments.\n"
    assert work.notes("x" * NOTES_LIMIT) == "Your notes are written."


async def test_notes_writes_only_the_one_notes_file(tmp_path: Path) -> None:
    request = a_piece(tmp_path)
    before = image.take(request.checkout)
    work = a_work(request)

    work.notes("Till is the part that takes payments.\n")
    answer = work.notes("Till takes payments; Door lets customers in.\n")

    assert answer != OVER
    assert image.take(request.notes_dir) == {
        "notes.md": b"Till takes payments; Door lets customers in.\n"
    }
    assert image.take(request.checkout) == before


async def test_the_tools_answer_while_checking_and_change_no_state(tmp_path: Path) -> None:
    request = a_repository(a_piece(tmp_path))
    checks = Held(Clock())
    work = a_work(request, checks, quick_checks=Checks(CLEAN))

    submitting = asyncio.create_task(work.submit(DONE))
    await checks.started.wait()
    answers = [
        await work.check(),
        await work.evidence(),
        await work.read([ReadSlice("services/billing.py")]),
        work.notes("A note.\n"),
    ]
    state = work.state
    checks.release.set()
    await submitting

    assert OVER not in answers
    assert state == "checking"


async def test_accepted_answers_the_reviewers_tools_and_over_to_the_writers(
    tmp_path: Path,
) -> None:
    request = a_repository(a_piece(tmp_path))
    work = a_work(request)
    await work.submit(DONE)

    writers = [
        await work.submit(DONE),
        work.blocked("Late."),
        work.notes("Late."),
        await work.check(),
    ]
    reviewers = [await work.evidence(), await work.read([ReadSlice("services/billing.py")])]

    assert writers == [OVER] * 4
    assert OVER not in reviewers
    assert work.state == "accepted"


async def test_stopped_blocked_and_ended_answer_every_tool_over(tmp_path: Path) -> None:
    stopped, blocked, ended = (a_work(a_repository(a_piece(tmp_path / name))) for name in "sbe")
    stopped.stop()
    blocked.blocked("No code.")
    await ended.submit(DONE)
    ended.end()

    for work in (stopped, blocked, ended):
        answers = [
            await work.check(),
            await work.evidence(),
            await work.read([ReadSlice("services/billing.py")]),
            work.notes("A note."),
            await work.submit(DONE),
            work.blocked("Again."),
            work.objections(SATISFIED),
        ]
        assert answers == [OVER] * len(answers)


async def test_objections_are_recorded_once(tmp_path: Path) -> None:
    request = a_piece(tmp_path)
    work = a_work(request)
    await work.submit(DONE)
    objection = Objection(
        kind="fidelity",
        file="/Mage.sysml",  # a file the piece may not write: nothing the reviewer can repair
        element="Mage",
        path="services/door.py",
        quote="open()",
        observed="Door has no doc.",
        proposed="Give it one.",
    )

    first = work.objections(TurnReview(verdict="needs_revision", objections=[objection]))
    second = work.objections(SATISFIED)

    assert first != OVER
    assert second == OVER
    saved = records.read(request)
    assert saved is not None
    assert saved.reviewed == {"verdict": "needs_revision", "objections": [objection.model_dump()]}


async def test_objections_mage_cannot_find_are_answered_once_and_the_next_call_recorded(
    tmp_path: Path,
) -> None:
    request = a_piece(tmp_path)
    work = a_work(request)
    await work.submit(DONE)
    unfound = Objection(
        kind="fidelity",
        file="/Shop.sysml",
        element="Shop::Door",  # the file declares no Door
        path="services/door.py",
        quote="open()",
        observed="Door has no doc.",
        proposed="Give it one.",
    )
    review = TurnReview(verdict="needs_revision", objections=[unfound])

    first = work.objections(review)
    after_the_answer = records.read(request)
    second = work.objections(review)

    assert first.startswith(TO_REPAIR)
    assert "Objection 1: Shop::Door is not an element of /Shop.sysml." in first
    assert after_the_answer is None or after_the_answer.reviewed is None
    assert second == "Recorded. Stop now, and change nothing."
    saved = records.read(request)
    assert saved is not None
    assert saved.reviewed == review.model_dump()


async def test_the_record_keeps_what_the_reviewer_was_answered_at_the_call(
    tmp_path: Path,
) -> None:
    request = a_piece(tmp_path)
    work = a_work(request)
    await work.submit(DONE)
    unfound = Objection(
        kind="fidelity",
        file="/Shop.sysml",
        element="Shop::Door",  # the file declares no Door
        path="services/door.py",
        quote="open()",
        observed="Door has no doc.",
        proposed="Give it one.",
    )

    work.objections(TurnReview(verdict="needs_revision", objections=[unfound]))

    saved = records.read(request)  # saved at the answer: a piece cut after it still shows it
    assert saved is not None
    assert saved.reviewed is None
    assert saved.answered == [
        unfound.model_dump() | {"outcome": "set aside: Shop::Door is not an element of /Shop.sysml"}
    ]


async def test_objections_answer_only_once_the_work_is_accepted(tmp_path: Path) -> None:
    request = a_piece(tmp_path)
    work = a_work(request)

    assert work.objections(SATISFIED) == OVER
    saved = records.read(request)
    assert saved is None or saved.reviewed is None


async def test_work_counts_every_tool_call_and_persists_them(tmp_path: Path) -> None:
    request = a_repository(a_piece(tmp_path))

    async def graph_evidence(_checkout: Path) -> str:
        return "Evidence."

    work = a_work(request, Checks(CLEAN), quick_checks=Checks(CLEAN), graph_evidence=graph_evidence)

    await work.check()
    await work.check()
    await work.evidence()
    await work.read([ReadSlice("services/billing.py")])
    work.notes("A note.\n")
    await work.submit(DONE)
    await work.evidence()
    work.objections(SATISFIED)
    await work.settle()

    saved = records.read(request)
    assert saved is not None
    assert saved.tool_calls == {
        "check": 2,
        "evidence": 2,
        "read": 1,
        "notes": 1,
        "submit": 1,
        "objections": 1,
    }


async def test_work_counts_blocked_and_ignores_calls_answered_over(tmp_path: Path) -> None:
    request = a_repository(a_piece(tmp_path))
    work = a_work(request)

    await work.check()
    work.blocked("Missing source.")
    await work.settle()
    work.end()

    assert await work.check() == OVER
    assert await work.submit(DONE) == OVER
    saved = records.read(request)
    assert saved is not None
    assert saved.tool_calls == {"check": 1, "blocked": 1}


async def test_work_request_exposes_turn_request(tmp_path: Path) -> None:
    request = a_piece(tmp_path)
    work = a_work(request)

    assert work.request is request


async def test_evidence_passes_section_when_accepted_and_falls_back_for_one_arg_callable(
    tmp_path: Path,
) -> None:
    request = a_piece(tmp_path)
    seen_sections: list[tuple[Path, str | None]] = []

    async def sectioned(checkout: Path, *, section: str | None = None) -> str:
        seen_sections.append((checkout, section))
        return f"section={section}"

    work_sectioned = a_work(request, graph_evidence=sectioned)
    assert await work_sectioned.evidence() == "section=None"
    assert await work_sectioned.evidence("boundary") == "section=boundary"
    assert seen_sections == [(request.checkout, None), (request.checkout, "boundary")]

    seen_one: list[Path] = []

    async def one_arg(checkout: Path) -> str:
        seen_one.append(checkout)
        return "full"

    work_one = a_work(request, graph_evidence=one_arg)
    assert await work_one.evidence("boundary") == "full"
    assert seen_one == [request.checkout]


async def test_owed_items_graph_context_and_call_slice_follow_state_machine_and_record_calls(
    tmp_path: Path,
) -> None:
    request = a_piece(tmp_path)
    recorded: list[tuple[str, object]] = []

    async def owed(
        checkout: Path,
        *,
        category: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
        example_offset: int = 0,
        example_limit: int | None = None,
    ) -> str:
        recorded.append(
            ("owed_items", (checkout, category, limit, cursor, example_offset, example_limit))
        )
        return '{"status":"ok"}'

    async def ctx(
        target: str,
        *,
        direction: str = "both",
        depth: int = 1,
        min_confidence: str = "all",
        max_nodes: int = 80,
        max_edges: int = 200,
        include_source: bool = True,
        cursor: str | None = None,
    ) -> str:
        recorded.append(
            (
                "graph_context",
                (
                    target,
                    direction,
                    depth,
                    min_confidence,
                    max_nodes,
                    max_edges,
                    include_source,
                    cursor,
                ),
            )
        )
        return "ctx-ok"

    async def slc(
        entry_symbol: str,
        *,
        part: str | None = None,
        max_depth: int = 4,
        min_confidence: str = "all",
        max_nodes: int = 80,
        max_edges: int = 200,
        include_exits: bool = True,
        include_source: bool = True,
        cursor: str | None = None,
    ) -> str:
        recorded.append(
            (
                "call_slice",
                (
                    entry_symbol,
                    part,
                    max_depth,
                    min_confidence,
                    max_nodes,
                    max_edges,
                    include_exits,
                    include_source,
                    cursor,
                ),
            )
        )
        return "slice-ok"

    work = a_work(
        request,
        Checks(CLEAN),
        owed_items=owed,
        graph_context=ctx,
        call_slice=slc,
    )

    assert (
        await work.owed_items(
            category="spec", limit=10, cursor="c1", example_offset=2, example_limit=3
        )
        == '{"status":"ok"}'
    )
    assert (
        await work.graph_context(
            "a.py",
            direction="out",
            depth=2,
            min_confidence="EXTRACTED",
            max_nodes=20,
            max_edges=40,
            include_source=True,
            cursor="cur-ctx",
        )
        == "ctx-ok"
    )
    assert (
        await work.call_slice(
            "entry",
            part="Shop",
            max_depth=3,
            min_confidence="INFERRED",
            max_nodes=30,
            max_edges=50,
            include_exits=False,
            include_source=True,
            cursor="cur-slice",
        )
        == "slice-ok"
    )

    # Accepted state still answers all three (for reviewer).
    await work.submit(DONE)
    assert work.state == "accepted"
    assert await work.owed_items() == '{"status":"ok"}'
    assert await work.graph_context("b.py") == "ctx-ok"
    assert await work.call_slice("entry2") == "slice-ok"

    # Ended state answers OVER and does not record calls.
    work.end()
    assert await work.owed_items() == OVER
    assert await work.graph_context("c.py") == OVER
    assert await work.call_slice("entry3") == OVER

    saved = records.read(request)
    assert saved is not None
    assert saved.tool_calls["owed_items"] == 2
    assert saved.tool_calls["graph_context"] == 2
    assert saved.tool_calls["call_slice"] == 2
    assert ("graph_context", ("b.py", "both", 1, "all", 80, 200, True, None)) in recorded
    assert ("call_slice", ("entry2", None, 4, "all", 80, 200, True, True, None)) in recorded
    assert ("graph_context", ("a.py", "out", 2, "EXTRACTED", 20, 40, True, "cur-ctx")) in recorded
    assert (
        "call_slice",
        ("entry", "Shop", 3, "INFERRED", 30, 50, False, True, "cur-slice"),
    ) in recorded


async def test_owed_items_graph_context_and_call_slice_fallback_and_missing_domain_messages(
    tmp_path: Path,
) -> None:
    request = a_piece(tmp_path)
    work = a_work(request)

    assert "no owed items" in (await work.owed_items()).lower()
    assert "no code graph context" in (await work.graph_context("a.py")).lower()
    assert "no call slice" in (await work.call_slice("entry")).lower()

    async def fb_ctx(target: str, **_kwargs: object) -> str:
        return f"fallback-ctx:{target}"

    async def fb_slice(entry_symbol: str, **_kwargs: object) -> str:
        return f"fallback-slice:{entry_symbol}"

    assert await work.graph_context("x.py", fallback=fb_ctx) == "fallback-ctx:x.py"
    assert await work.call_slice("fn", fallback=fb_slice) == "fallback-slice:fn"


async def test_work_increments_explicit_checks_only_on_explicit_check_not_submit(
    tmp_path: Path,
) -> None:
    request = a_piece(tmp_path)
    work = a_work(request, Checks(INVALID, CLEAN), quick_checks=Checks(CLEAN))

    await work.check()
    await work.check()
    await work.submit(DONE)
    await work.submit(DONE)
    await work.settle()
    work.end()

    assert await work.check() == OVER
    saved = records.read(request)
    assert saved is not None
    assert saved.explicit_checks == 2
    assert saved.tool_calls == {"check": 2, "submit": 2}


async def test_batch_read_verifies_frozen_digests_includes_ast_header_and_enforces_aggregate_limit(
    tmp_path: Path,
) -> None:
    request = a_repository(a_piece(tmp_path))
    (request.repository / "services" / "helper.py").write_text("alpha\nbeta\ngamma\n")
    big_line = "z" * 99
    count = READ_LIMIT // 100
    (request.repository / "services" / "large.py").write_text(f"{big_line}\n" * count)
    updated = replace(
        request,
        kept=request.kept | {"services/helper.py", "services/large.py"},
    )
    updated.graph_file.write_text(
        json.dumps(
            {
                "directed": True,
                "nodes": [
                    {
                        "id": "fn_bill",
                        "label": "bill()",
                        "source_file": "services/billing.py",
                        "source_location": "L1",
                        "end_line": 4,
                        "_callable": True,
                    }
                ],
                "links": [],
            }
        ),
        encoding="utf-8",
    )
    _refresh_digests(updated)
    work = a_work(updated)

    batch = await work.read(
        [
            ReadSlice("services/billing.py", first=1, last=2),
            ReadSlice("services/helper.py", first=2, last=3),
            ReadSlice("services/large.py"),
        ]
    )
    assert "bill() (lines 1-4)" in batch
    assert "1\tone\n2\ttwo" in batch
    assert "2\tbeta\n3\tgamma" in batch
    assert len(batch) <= READ_LIMIT + 300  # header/footer overhead bounded around READ_LIMIT
    assert "40,000" in batch

    # Tampered file -> source_changed; missing digests.json -> source_unavailable (fail closed)
    (updated.repository / "services" / "billing.py").write_text("TAMPERED\n")
    changed = await work.read([ReadSlice("services/billing.py")])
    assert "source_changed" in changed
    assert "TAMPERED" not in changed

    updated.graph_file.with_name("digests.json").unlink()
    missing = await work.read([ReadSlice("services/helper.py")])
    assert "source_unavailable" in missing
    assert "alpha" not in missing


async def test_other_kept_and_list_files_paginate_within_5120_utf8_bytes_with_exact_next_offset(
    tmp_path: Path,
) -> None:
    other = tuple(f"docs/guide_{i:03d}_αβγ_{'x' * 50}.md" for i in range(120))
    code = tuple(f"services/mod_{i:03d}_λ_{'y' * 50}.py" for i in range(100))
    reads = tuple(f"tests/test_{i:03d}.py" for i in range(50))
    request = replace(
        a_piece(tmp_path),
        kept=frozenset((*code, *reads[:10], *other)),
        code_files=code,
        read_files=reads[:10],
        other_kept_files=other,
        other_kept_total=len(other),
    )
    reads = reads[:10]
    work = a_work(request)

    seen_other: list[str] = []
    offset = 0
    while True:
        raw = work.other_kept(offset=offset, limit=100)
        assert len(raw.encode("utf-8")) <= 5_120
        page = json.loads(raw)
        seen_other.extend(page["paths"])
        assert page["returned"] == len(page["paths"])
        if page["next_offset"] is None:
            break
        assert page["next_offset"] == offset + len(page["paths"])
        offset = page["next_offset"]
    assert seen_other == list(other)

    seen_code: list[str] = []
    offset = 0
    while True:
        raw = work.list_files("code", offset=offset, limit=100)
        assert len(raw.encode("utf-8")) <= 5_120
        page = json.loads(raw)
        assert page["section"] == "code"
        seen_code.extend(page["paths"])
        if page["next_offset"] is None:
            break
        assert page["next_offset"] == offset + len(page["paths"])
        offset = page["next_offset"]
    assert seen_code == list(code)

    reads_page = json.loads(work.list_files("reads", offset=0, limit=50))
    assert reads_page["paths"] == list(reads)
    assert reads_page["next_offset"] is None

    # Accepted (reviewer) still answers, ended answers OVER
    await work.submit(DONE)
    assert work.state == "accepted"
    assert json.loads(work.other_kept())["total"] == len(other)
    assert json.loads(work.list_files("reads"))["total"] == len(reads)
    work.end()
    assert work.other_kept() == OVER
    assert work.list_files("code") == OVER


async def test_record_seen_file_and_advisory_nudge_never_alter_cycle_signatures(
    tmp_path: Path,
) -> None:
    request = a_repository(a_piece(tmp_path))
    (request.repository / "services" / "other.py").write_text("x = 1\n")
    updated = replace(
        request,
        kept=request.kept | {"services/other.py"},
        code_files=("services/billing.py", "services/other.py"),
    )
    _refresh_digests(updated)
    work = a_work(updated, Checks(INVALID, INVALID))

    # Recording a dotted/unkept path is ignored; kept path is normalized & deduplicated
    work.record_seen_file(".env")
    work.record_seen_file("suppliers/price_list.py")
    work.record_seen_file("./services/billing.py")
    work.record_seen_file("services/billing.py")
    saved = records.read(updated)
    assert saved is not None
    assert saved.seen_files == ["services/billing.py"]

    # Submission 1 fails with INVALID; services/other.py is unread -> soft advisory nudge appended
    first = await work.submit(DONE)
    assert INVALID in first
    assert "services/other.py" in first
    assert STOPPED not in first

    # Agent reads services/other.py (changing seen_files!), then submits identical failing result
    await work.read([ReadSlice("services/other.py")])
    saved = records.read(updated)
    assert saved is not None
    assert saved.seen_files == ["services/billing.py", "services/other.py"]

    # Because _again(answer) checks raw answer BEFORE nudge, cycle detection fires -> STOPPED
    second = await work.submit(DONE)
    assert second.startswith(STOPPED)
    assert work.state == "stopped"


async def test_fatal_source_run_failure_in_check_evidence_and_owed_items_fails_work(
    tmp_path: Path,
) -> None:
    drift = RunFailure(RunError("source-changed", "services/billing.py changed"))
    unavail = RunFailure(RunError("source-unavailable", "services/billing.py unreadable"))

    async def failing_check(_checkout: Path) -> str:
        raise drift

    async def failing_evidence(_checkout: Path) -> str:
        raise unavail

    async def failing_owed(_checkout: Path, **_kwargs: object) -> str:
        raise drift

    w1 = a_work(a_piece(tmp_path / "c"), quick_checks=failing_check)
    with pytest.raises(RunFailure) as exc1:
        await w1.check()
    assert exc1.value is drift
    assert w1.state == "stopped"
    with pytest.raises(RunFailure) as settled1:
        await w1.settle()
    assert settled1.value is drift

    # Reviewer (accepted state) calling evidence hits fatal RunFailure -> stopped & settle raises
    w2 = a_work(a_piece(tmp_path / "e"), graph_evidence=failing_evidence)
    await w2.submit(DONE)
    assert w2.state == "accepted"
    with pytest.raises(RunFailure) as exc2:
        await w2.evidence()
    assert exc2.value is unavail
    assert w2.state == "stopped"
    with pytest.raises(RunFailure) as settled2:
        await w2.settle()
    assert settled2.value is unavail

    w3 = a_work(a_piece(tmp_path / "o"), owed_items=failing_owed)
    with pytest.raises(RunFailure) as exc3:
        await w3.owed_items()
    assert exc3.value is drift
    assert w3.state == "stopped"
    with pytest.raises(RunFailure) as settled3:
        await w3.settle()
    assert settled3.value is drift


async def test_other_kept_and_list_files_align_with_confined_kept_paths_and_stop_next_offset(
    tmp_path: Path,
) -> None:
    request = replace(
        a_piece(tmp_path),
        kept=frozenset({"src/keep.py", "src/dup.py", "docs/kept.md", "tests/t.py"}),
        code_files=("src/keep.py", ".env", "secret/unkept.py", "src/dup.py", "./src/dup.py"),
        read_files=(".git/config", "tests/t.py", "nope.py"),
        other_kept_files=("docs/kept.md", ".hidden/secret.txt", "unkept.md", "./docs/kept.md"),
        other_kept_total=5,
    )
    work = a_work(request)

    code_page = json.loads(work.list_files("code", offset=0, limit=50))
    assert code_page["paths"] == ["src/keep.py", "src/dup.py"]
    assert code_page["total"] == 2
    assert code_page["next_offset"] is None

    reads_page = json.loads(work.list_files("reads", offset=0, limit=50))
    assert reads_page["paths"] == ["tests/t.py"]
    assert reads_page["total"] == 1
    assert reads_page["next_offset"] is None

    other_page = json.loads(work.other_kept(offset=0, limit=50))
    assert other_page["paths"] == ["docs/kept.md"]
    assert other_page["total"] == 5
    assert other_page["omitted"] == 4
    assert other_page["next_offset"] is None

    exhausted = json.loads(work.other_kept(offset=1, limit=50))
    assert exhausted["paths"] == []
    assert exhausted["returned"] == 0
    assert exhausted["next_offset"] is None


async def test_normalized_repeat_limit_stops_on_3rd_consecutive_line_moving_submit(
    tmp_path: Path,
) -> None:
    from mage_infra.agents.work import NORMALIZED_REPEAT_LIMIT, TRANSITIONS

    assert NORMALIZED_REPEAT_LIMIT == 3
    assert any(
        state == "checking" and row.then == "stopped" for (state, _), row in TRANSITIONS.items()
    )

    work = a_work(
        a_piece(tmp_path),
        Checks(
            "invalid Shop.sysml:1: the parser expected `;`",
            "invalid Shop.sysml:2: the parser expected `;`",
            "invalid Shop.sysml:3: the parser expected `;`",
        ),
    )

    first = await work.submit(DONE)
    second = await work.submit(DONE)
    third = await work.submit(DONE)

    assert not first.startswith(STOPPED)
    assert not second.startswith(STOPPED)
    assert work.state == "stopped"
    assert third.startswith(STOPPED)
    await work.settle()
    assert work.outcome().kind == "stuck"


async def test_explicit_check_never_increments_normalized_or_exact_repeat_counts(
    tmp_path: Path,
) -> None:
    from mage_core.agents import CheckReport, StructuredProblem

    class StructuredLineMoving:
        def __init__(self) -> None:
            self.calls = 0

        async def __call__(self, _folder: Path) -> str:
            self.calls += 1
            return f"invalid Shop.sysml:{self.calls}: unexpected token at line {self.calls}"

        async def check_structured(self, _folder: Path) -> CheckReport:
            self.calls += 1
            line = self.calls
            return CheckReport(
                text=f"invalid Shop.sysml:{line}: unexpected token at line {line}",
                problems=(
                    StructuredProblem(
                        code="invalid",
                        location=f"Shop.sysml:{line}",
                        message=f"unexpected token at line {line}",
                        normalized_location="Shop.sysml",
                        normalized_message="unexpected token at line <line>",
                    ),
                ),
            )

    # No quick_checks -> Work.check() falls back to StructuredExactChecks.__call__ returning str.
    checks = StructuredLineMoving()
    work = a_work(a_piece(tmp_path), checks, quick_checks=None)

    for _ in range(5):
        checked_text = await work.check()
        assert isinstance(checked_text, str)
        assert "unexpected token" in checked_text

    assert work.state == "working"
    first = await work.submit(DONE)
    assert not first.startswith(STOPPED)
    checked_again = await work.check()
    assert "unexpected token" in checked_again
    second = await work.submit(DONE)
    assert not second.startswith(STOPPED)
    third = await work.submit(DONE)
    assert third.startswith(STOPPED)
    assert work.state == "stopped"


async def test_work_structured_multiset_dedup_port_suffixes_and_revision_reset(
    tmp_path: Path,
) -> None:
    from mage_core.agents import CheckReport, StructuredProblem

    p_line1 = StructuredProblem(
        code="invalid",
        location="Shop.sysml:1",
        message="expected ';' at line 1",
        normalized_location="Shop.sysml",
        normalized_message="expected ';' at line <line>",
    )
    p_line5 = StructuredProblem(
        code="invalid",
        location="Shop.sysml:5",
        message="expected ';' at line 5",
        normalized_location="Shop.sysml",
        normalized_message="expected ';' at line <line>",
    )
    p_line9 = StructuredProblem(
        code="invalid",
        location="Shop.sysml:9",
        message="expected ';' at line 9",
        normalized_location="Shop.sysml",
        normalized_message="expected ';' at line <line>",
    )
    port1 = StructuredProblem(
        "doc-missing", "Shop::Port1", "missing doc", "Shop::Port1", "missing doc"
    )
    port2 = StructuredProblem(
        "doc-missing", "Shop::Port2", "missing doc", "Shop::Port2", "missing doc"
    )
    port3 = StructuredProblem(
        "doc-missing", "Shop::Port3", "missing doc", "Shop::Port3", "missing doc"
    )

    reports = [
        CheckReport(text="2 problems", problems=(p_line1, p_line1)),
        CheckReport(text="1 problem (deduped)", problems=(p_line5,)),  # [p, p] -> [p] resets!
        CheckReport(text="1 problem (Port1)", problems=(port1,)),
        CheckReport(text="1 problem (Port2)", problems=(port2,)),
        CheckReport(text="1 problem (Port3)", problems=(port3,)),
        CheckReport(text="0 problems", problems=()),
    ]

    class SeqChecks:
        async def __call__(self, _folder: Path) -> str:
            return reports[0].text

        async def check_structured(self, _folder: Path) -> CheckReport:
            return reports.pop(0)

    work = a_work(a_piece(tmp_path / "dup"), SeqChecks())
    for _ in range(5):
        ans = await work.submit(DONE)
        assert not ans.startswith(STOPPED)
    accepted = await work.submit(DONE)
    assert accepted.startswith(ACCEPTED)

    # Revision resets normalized repeat counts; 2 in work + 2 in revision does not stop.
    rev_reports = [
        CheckReport(text="err1", problems=(p_line1,)),
        CheckReport(text="err2", problems=(p_line5,)),
        CheckReport(text="0 problems", problems=()),
        CheckReport(text="rev1", problems=(p_line1,)),
        CheckReport(text="rev2", problems=(p_line9,)),
        CheckReport(text="0 problems", problems=()),
    ]

    class RevChecks:
        async def __call__(self, _folder: Path) -> str:
            return rev_reports[0].text

        async def check_structured(self, _folder: Path) -> CheckReport:
            return rev_reports.pop(0)

    work2 = a_work(a_piece(tmp_path / "rev"), RevChecks())
    assert not (await work2.submit(DONE)).startswith(STOPPED)
    assert not (await work2.submit(DONE)).startswith(STOPPED)
    assert (await work2.submit(DONE)).startswith(ACCEPTED)
    work2.begin("revision")
    assert not (await work2.submit(DONE)).startswith(STOPPED)
    assert not (await work2.submit(DONE)).startswith(STOPPED)
    assert (await work2.submit(DONE)).startswith(ACCEPTED)


async def test_result_rule_refusal_with_moving_line_numbers_stops_at_3(tmp_path: Path) -> None:
    lines = {"n": 0}

    async def rules(_folder: Path, _result: JsonValue) -> str | None:
        lines["n"] += 1
        return f"Refusal at line {lines['n']}: fix your summary."

    work = a_work(a_piece(tmp_path, result_rules=rules))

    first = await work.submit(DONE)
    second = await work.submit(DONE)
    third = await work.submit(DONE)

    assert not first.startswith(STOPPED)
    assert not second.startswith(STOPPED)
    assert third.startswith(STOPPED)
    assert work.state == "stopped"
