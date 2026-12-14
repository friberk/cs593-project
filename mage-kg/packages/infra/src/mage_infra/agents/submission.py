"""A submission of a piece of work (`mage_infra.agents.work`), before and after its checks: its
result read as the stage's type; its bytes, with what lies outside the patterns the piece of work
may write put back as it was (in those bytes and on disk) and the statements only code writes
taken out; the wait for its checks; the answer that names what was put back; its line in the
record; and the receipt, saved before `accepted` is answered."""

import asyncio
import json
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import cast

from mage_core.agents import TurnRequest
from mage_core.json import JsonValue
from mage_modeling.specs.opened import without_statements
from pydantic import TypeAdapter, ValidationError

from mage_infra.agents import image
from mage_infra.agents import record as records
from mage_infra.agents.image import Image
from mage_infra.agents.record import Record
from mage_infra.agents.review import NotActedOn
from mage_infra.agents.schemas import result_schema
from mage_infra.code_graph import dotted


@dataclass(frozen=True)
class Submission:
    """A submission of the result's type: its phase, its result (as read) and the objections it
    declined, the bytes its checks run on (the checkout as it was at the call, what lies outside
    the patterns put back, the statements only MAGE writes taken out), the paths put back and
    the paths the statements were taken out of."""

    phase: str
    result: JsonValue
    declined: tuple[NotActedOn, ...]
    taken: Image
    put_back: tuple[str, ...]
    unstated: tuple[str, ...]


def allowed(request: TurnRequest, path: str) -> bool:
    """Whether the piece of work may write the checkout's file `path` (no dotted path, no
    `Mage.sysml`, and one of its patterns)."""
    return not dotted(path) and records.writable(request, f"/{path}")


def outside(request: TurnRequest) -> Callable[[str], bool]:
    """Whether a file of the checkout lies outside what the piece of work may write."""

    def lies_outside(path: str) -> bool:
        return not allowed(request, path)

    return lies_outside


def typed(result_type: type, given: JsonValue | str) -> tuple[JsonValue, None] | tuple[None, str]:
    """`given` read as the result's type, as JSON (a string that holds an object's JSON is that
    object; a field the type does not have is refused); else what the type needs, for the
    agent."""
    adapter = TypeAdapter[object](result_type)
    needs = "Call `submit` again with `result` as a JSON object of this schema:\n" + json.dumps(
        result_schema(result_type)
    )
    value: object = given
    if isinstance(given, str):
        try:
            value = json.loads(given)
        except ValueError:
            value = None
    if not isinstance(value, dict):
        return None, f"MAGE could not read `result`: it is not a JSON object. {needs}"
    try:
        read = adapter.validate_python(value, extra="forbid")
    except ValidationError as error:
        wrong = "; ".join(
            f"{'.'.join(str(at) for at in e['loc']) or 'result'}: {e['msg']}"
            for e in error.errors()
        )
        why = f"MAGE could not read `result` as this piece of work's result ({wrong})."
        return None, f"{why} {needs}"
    return cast(JsonValue, adapter.dump_python(read, mode="json")), None


def prepared(
    request: TurnRequest,
    before: Image,
    taken: Image,
    result: JsonValue,
    declined: Sequence[NotActedOn],
    phase: str,
) -> Submission:
    """The submission of `taken` (the checkout's bytes at the call): what lies outside the
    patterns is put back as `before` holds it, in those bytes and on disk, and named; where code
    states what is open (`TurnRequest.open_obligations`), the files the agent changed lose the
    statements only code writes, in those bytes and on disk, and are named."""
    out = outside(request)
    named = {p for p in {*taken, *before} if out(p) and taken.get(p) != before.get(p)}
    named |= set(image.put_back(request.checkout, before, only=out))
    mine = {p: data for p, data in taken.items() if allowed(request, p)}
    unstated: dict[str, bytes] = {}
    if request.open_obligations is not None:
        changed = {p: data for p, data in mine.items() if before.get(p) != data}
        unstated = {p: new for p, data in changed.items() if (new := _unstated(data)) != data}
        image.put_back(request.checkout, unstated, only=unstated.__contains__)
    kept = {p: data for p, data in before.items() if out(p)}
    return Submission(
        phase,
        result,
        tuple(declined),
        mine | unstated | kept,
        tuple(sorted(named)),
        tuple(sorted(unstated)),
    )


async def waited(
    check: asyncio.Future[str],
    clock: Callable[[], float],
    wait_s: float,
    progress: Callable[[], Awaitable[None]] | None,
    every_s: float,
) -> bool:
    """Whether `check` ended within `wait_s` of `clock`; meanwhile `progress` is called every
    `every_s` of it. Nothing sleeps: it waits on the check itself, and reads `clock` each time
    it wakes."""
    started = reported = clock()
    timeout = 0.0  # the first wait lets the check start
    while True:
        await asyncio.wait((check,), timeout=timeout)
        if check.done():
            return True
        now = clock()
        if now - started >= wait_s:
            return False
        if progress is not None and now - reported >= every_s:
            reported = now
            await progress()
            timeout = 0.0
            continue
        due = started + wait_s
        timeout = (due if progress is None else min(due, reported + every_s)) - now


def with_changes(text: str, submission: Submission) -> str:
    """`text`, with what MAGE changed of the submission named after it: what it put back, then
    the files it took statements out of."""
    if submission.put_back:
        named = _named(submission.put_back)
        text += f"\n\nMAGE put back what this piece of work may not write, as it was: {named}."
    if submission.unstated:
        named = _named(submission.unstated)
        text += f"\n\nMAGE took out of {named} the statements only MAGE writes: do not write them."
    return text


def _named(paths: Sequence[str]) -> str:
    return ", ".join(f"/{path}" for path in paths)


def recorded(
    request: TurnRequest,
    record: Record,
    phase: str,
    result: JsonValue | str,
    answer: str,
    submission: Submission | None,
) -> str:
    """`answer`, once the submission and it are in the record, which is saved."""
    put_back = [] if submission is None else list(submission.put_back)
    record.submissions.append(
        {"phase": phase, "result": result, "put_back": cast(JsonValue, put_back), "answer": answer}
    )
    records.save(request, record)
    return answer


def save_receipt(request: TurnRequest, record: Record, submission: Submission) -> None:
    """The receipt of an accepted submission: the bytes of its allowed files saved under the run's
    folder (`receipt.<phase>` among the piece of work's images), and its result, phase and
    declined objections in the record, which is saved."""
    folder = image.saved_in(request) / f"receipt.{submission.phase}"
    image.save(folder, {p: data for p, data in submission.taken.items() if allowed(request, p)})
    record.receipt = {
        "phase": submission.phase,
        "result": submission.result,
        "declined": [cast(JsonValue, d.model_dump()) for d in submission.declined],
        "saved": folder.relative_to(request.run_dir).as_posix(),
    }
    records.save(request, record)


def _unstated(data: bytes) -> bytes:
    try:
        return without_statements(data.decode("utf-8")).encode("utf-8")
    except UnicodeDecodeError:
        return data
