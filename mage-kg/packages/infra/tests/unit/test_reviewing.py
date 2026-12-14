"""The review of an accepted piece of work (`mage_infra.agents.reviewing`), a step of the runner,
over `ScriptedSessions` in virtual time: a second session of the same agent, in the reviewer's
mode, that may not edit and hands in its objections; MAGE screens them, puts back whatever the
reviewer wrote, and sends those that stand to the writer's session once, keeping the revision only
when it is accepted, changes something and, for a specification, loses nothing."""

import asyncio
import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest
from mage_core.agents import (
    CheckedVerdict,
    CheckoutText,
    SpecVerdicts,
    TurnRequest,
    TurnResult,
    Usage,
)
from mage_core.json import JsonValue
from mage_core.runs import RunError, RunFailure
from mage_core.testing.agents import a_request, checks_of_answer
from mage_infra.agents import record as records
from mage_infra.agents.packet import REPOSITORY_TEXT
from mage_infra.agents.piece import Piece, RunnerSettings
from mage_infra.agents.review import (
    NEEDS_AN_OBJECTION,
    REVIEW_OPENING,
    REVIEW_RULES,
    REVISE_TEXT,
    line,
)
from mage_infra.agents.runner import SessionRunner, steps_for
from mage_infra.agents.sessions import Asked, Prompted, ToolServer, Wanted
from mage_infra.agents.work import WorkRegistry
from mage_infra.skills import packaged_skills_root
from mage_infra.testing import kept_review
from mage_infra.testing.agent_script import Script, ask, end, fail, hang, submit, tool, write
from mage_infra.testing.agent_script import Step as ScriptStep
from mage_infra.testing.sessions import (
    TOKEN_VARIABLE,
    ScriptedSession,
    ScriptedSessions,
    VirtualTime,
)
from pydantic import BaseModel

ANSWER = "answer.txt"
SHOP = "package Shop {\n    part def Till {\n        action def Charge;\n    }\n}\n"
CHARGED = (
    "package Shop {\n    part def Till {\n        action def Charge { doc /* ok */ }\n    }\n}\n"
)
CODE = "def charge(order):\n    result = provider.charge(order.total)\n    return result.ok\n"
RIGHT: dict[str, JsonValue] = {"answer": "right"}
REVISED: dict[str, JsonValue] = {"answer": "right", "revised": "yes"}
FIRST: dict[str, JsonValue] = {"answer": "right", "revised": ""}  # `RIGHT`, read as `Answer`
RATE_LIMITED = "rate limit reached"
REVIEW_MODE = "read-only"
WITHIN = 5.0
NO_VERDICT = "The review gave no verdict."
RUBRIC = "Judge whether each action says what its code does."


class Answer(BaseModel):
    answer: str
    revised: str = ""


def an_objection(**changes: Any) -> dict[str, Any]:
    objection: dict[str, Any] = {
        "kind": "fidelity",
        "file": "/Shop.sysml",
        "element": "Shop::Till::Charge",
        "path": "services/till.py",
        "quote": "return result.ok",
        "observed": "Charge says nothing of the provider's answer.",
        "proposed": "Say that it answers the provider's result.",
        "requires": "",
    }
    return objection | changes


def objects(*objections: dict[str, Any]) -> ScriptStep:
    verdict = "needs_revision" if objections else "satisfied"
    return tool("objections", verdict=verdict, objections=list(objections), expect="Recorded")


def a_server(token: str) -> ToolServer:
    return ToolServer("mage-work", ("mage", "mcp"), {TOKEN_VARIABLE: token})


@dataclass
class Permitted:
    """The permits a test's runner was asked for: each request with its `edits`."""

    given: list[tuple[TurnRequest, ToolServer, bool]]

    def __call__(
        self, request: TurnRequest, tools: ToolServer, *, edits: bool = True
    ) -> Callable[[Asked], bool]:
        self.given.append((request, tools, edits))
        return lambda _asked: True


@dataclass
class Bench:
    runner: SessionRunner
    sessions: ScriptedSessions
    registry: WorkRegistry
    time: VirtualTime
    permits: Permitted


ALL_REVIEWS = RunnerSettings(review="all")


def a_bench(
    script: Script,
    *,
    settings: RunnerSettings = ALL_REVIEWS,
    review_mode: str | None = REVIEW_MODE,
) -> Bench:
    """A runner whose steps are what `steps_for` gives for `settings` and `review_mode`."""
    registry, time, permits = WorkRegistry(), VirtualTime(), Permitted([])
    sessions = ScriptedSessions(script, registry, rate_limit_marks=("rate limit",))
    runner = SessionRunner(
        sessions,
        registry,
        settings,
        tools=a_server,
        permits=permits,
        steps=steps_for(settings, sessions, registry, a_server, permits, review_mode),
        clock=time.clock,
        now=time.now,
        sleep=time.sleep,
    )
    return Bench(runner, sessions, registry, time, permits)


def _write_digests(request: TurnRequest) -> None:
    digests = {
        path: hashlib.sha256((request.repository / path).read_bytes()).hexdigest()
        for path in sorted(request.kept)
    }
    request.graph_file.parent.mkdir(parents=True, exist_ok=True)
    request.graph_file.with_name("digests.json").write_text(
        json.dumps(digests, sort_keys=True), encoding="utf-8"
    )


def a_piece(
    root: Path, message_id: str, *, stage: str = "behavior", seed_digests: bool = True
) -> TurnRequest:
    """A piece of work of `stage` whose repository holds `services/till.py`, kept."""
    root.mkdir(parents=True, exist_ok=True)
    repository = root / "repository"
    (repository / "services").mkdir(parents=True, exist_ok=True)
    (repository / "services/till.py").write_text(CODE)
    request = replace(
        a_request(root, message_id=message_id),
        result_type=Answer,
        stage=stage,
        repository=repository,
        kept=frozenset({"services/till.py"}),
        review_rules=RUBRIC,
    )
    if seed_digests:
        _write_digests(request)
    return request


def writes() -> list[ScriptStep]:
    """The writer writes its model file and the right answer, and submits."""
    return [write("Shop.sysml", SHOP), write(ANSWER, "right"), submit(RIGHT), end()]


def revises(*more: ScriptStep) -> list[ScriptStep]:
    """The writer revises its model file and submits."""
    return [write("Shop.sysml", CHARGED), *more, submit(REVISED), end()]


async def run(
    bench: Bench,
    request: TurnRequest,
    *,
    review_facts: CheckoutText | None = None,
    graph_evidence: CheckoutText | None = None,
    spec_verdicts: SpecVerdicts | None = None,
) -> TurnResult:
    async with asyncio.timeout(WITHIN):
        return await bench.runner.run_turn(
            request,
            exact_checks=checks_of_answer,
            review_facts=review_facts,
            graph_evidence=graph_evidence,
            spec_verdicts=spec_verdicts,
        )


def saved(request: TurnRequest) -> records.Record:
    record = records.read(request)
    assert record is not None
    return record


# --- the reviewer's session ----------------------------------------------------------------------


def test_runner_settings_defaults_to_behavior_specification_without_second_look() -> None:
    defaults = RunnerSettings()
    assert defaults.review == "behavior-specification"
    assert "second_look" not in RunnerSettings.__dataclass_fields__
    assert "refining" not in Piece.__dataclass_fields__


async def test_the_reviewers_session_is_opened_in_the_review_mode(tmp_path: Path) -> None:
    reviewer = Wanted(model="small", effort="low")
    settings = replace(ALL_REVIEWS, reviewer=reviewer)
    bench = a_bench({"mode": [writes()], "mode#review": [[objects(), end()]]}, settings=settings)
    request = a_piece(tmp_path, "mode")

    await run(bench, request)

    writer, reviewing = bench.sessions.opened
    assert reviewing.wanted == Wanted(model="small", effort="low", mode=REVIEW_MODE)
    assert reviewing.cwd == request.checkout
    assert [edits for _request, _tools, edits in bench.permits.given] == [True, False]
    assert bench.permits.given[1][1] is reviewing.tools
    found = bench.registry.find(reviewing.tools.env[TOKEN_VARIABLE])
    assert found is None  # the reviewer's token is forgotten once its session is closed
    assert writer.tools.env[TOKEN_VARIABLE] != reviewing.tools.env[TOKEN_VARIABLE]


async def test_the_review_mode_replaces_the_reviewers_own_mode(tmp_path: Path) -> None:
    settings = replace(ALL_REVIEWS, reviewer=Wanted(model="small", mode="careful"))
    bench = a_bench(
        {"replaced": [writes()], "replaced#review": [[objects(), end()]]}, settings=settings
    )

    await run(bench, a_piece(tmp_path, "replaced"))

    assert bench.sessions.opened[1].wanted == Wanted(model="small", mode=REVIEW_MODE)


async def test_with_no_review_mode_the_reviewers_own_mode_stands(tmp_path: Path) -> None:
    reviewer = Wanted(model="small", mode="careful")
    settings = replace(ALL_REVIEWS, reviewer=reviewer)
    bench = a_bench(
        {"own": [writes()], "own#review": [[objects(), end()]]}, settings=settings, review_mode=None
    )

    await run(bench, a_piece(tmp_path, "own"))

    assert bench.sessions.opened[1].wanted == reviewer


async def test_a_reviewer_cannot_submit(tmp_path: Path) -> None:
    submits = tool("submit", result={"answer": "wrong"}, expect="There is no tool `submit`")
    bench = a_bench({"strays": [writes()], "strays#review": [[submits, objects(), end()]]})

    request = a_piece(tmp_path, "strays")

    result = await run(bench, request)

    assert result.ending == "satisfied"
    assert result.result == FIRST
    assert saved(request).reviewed == {"verdict": "satisfied", "objections": []}


async def test_what_a_reviewer_wrote_is_put_back_even_with_no_objection(tmp_path: Path) -> None:
    wrote = [write("Shop.sysml", CHARGED), write("stray.txt", "stray"), objects(), end()]
    bench = a_bench({"wrote": [writes()], "wrote#review": [wrote]})
    request = a_piece(tmp_path, "wrote")

    result = await run(bench, request)

    assert result.result == FIRST
    assert (request.checkout / "Shop.sysml").read_text() == SHOP
    assert not (request.checkout / "stray.txt").exists()
    writer, reviewer = bench.sessions.opened
    assert reviewer.closed
    assert len(writer.prompts) == 1  # no revision


async def test_the_reviewers_session_and_token_are_closed_when_its_prompt_fails(
    tmp_path: Path,
) -> None:
    broken = [write("stray.txt", "stray"), fail("the reviewer's process is gone")]
    bench = a_bench({"broken": [writes()], "broken#review": [broken]})
    request = a_piece(tmp_path, "broken")

    with pytest.raises(Exception, match="the reviewer's process is gone"):
        await run(bench, request)

    writer, reviewing = bench.sessions.opened
    assert reviewing.closed
    assert writer.closed
    assert bench.registry.find(reviewing.tools.env[TOKEN_VARIABLE]) is None
    assert not (request.checkout / "stray.txt").exists()


async def test_the_reviewers_prompt_is_cut_at_the_limit_of_the_piece_of_work(
    tmp_path: Path,
) -> None:
    bench = a_bench({"slow": [writes()], "slow#review": [[hang()]]})
    request = a_piece(tmp_path, "slow")

    result = await run(bench, request)

    assert result.ending == "satisfied"
    limit = RunnerSettings().work_limit_s
    assert limit <= bench.time.clock() < limit + 1
    assert bench.sessions.opened[1].calls == ["cancel", "close"]
    assert len(bench.sessions.opened[1].prompts) == 1  # no reminder past the limit
    assert saved(request).review == NO_VERDICT


async def test_the_reviewers_prompt_is_cancelled_once_its_objections_are_in(
    tmp_path: Path,
) -> None:
    bench = a_bench({"lingers": [writes()], "lingers#review": [[objects(), hang()]]})

    await run(bench, a_piece(tmp_path, "lingers"))

    settle_s = RunnerSettings().settle_s
    assert settle_s <= bench.time.clock() <= 2 * settle_s
    assert bench.sessions.opened[1].calls == ["cancel", "close"]


async def test_a_rate_limit_of_the_reviewers_prompt_is_waited_for(tmp_path: Path) -> None:
    bench = a_bench(
        {"limited": [writes()], "limited#review": [[fail(RATE_LIMITED)], [objects(), end()]]}
    )
    request = a_piece(tmp_path, "limited")

    result = await run(bench, request)

    assert result.ending == "satisfied"
    assert len(bench.sessions.opened[1].prompts) == 2
    assert saved(request).reviewed == {"verdict": "satisfied", "objections": []}


async def test_both_sessions_hold_the_piece_of_works_one_slot(tmp_path: Path) -> None:
    settings = replace(ALL_REVIEWS, sessions_at_once=1)
    script = {
        "one": [writes()],
        "one#review": [[objects(), end()]],
        "two": [writes()],
        "two#review": [[objects(), end()]],
    }
    bench = a_bench(script, settings=settings)

    async with asyncio.timeout(WITHIN):
        await asyncio.gather(
            run(bench, a_piece(tmp_path / "1", "one")), run(bench, a_piece(tmp_path / "2", "two"))
        )

    first = [s.prompts[0].splitlines()[0] for s in bench.sessions.opened]
    one = ["Piece of work: one", "Review of the piece of work: one"]
    two = ["Piece of work: two", "Review of the piece of work: two"]
    assert first in (one + two, two + one)
    assert bench.sessions.most_at_once == 2


# --- which pieces of work are reviewed -----------------------------------------------------------


async def test_review_off_opens_no_second_session(tmp_path: Path) -> None:
    bench = a_bench({"off": [writes()]}, settings=replace(ALL_REVIEWS, review="off"))

    result = await run(bench, a_piece(tmp_path, "off"))

    assert result.ending == "satisfied"
    assert len(bench.sessions.opened) == 1


async def test_the_setting_behavior_specification_skips_structure(tmp_path: Path) -> None:
    settings = replace(ALL_REVIEWS, review="behavior-specification")
    script = {
        "structure": [writes()],
        "behavior": [writes()],
        "behavior#review": [[objects(), end()]],
        "specification": [writes()],
        "specification#review": [[objects(), end()]],
    }
    bench = a_bench(script, settings=settings)

    for stage in ("structure", "behavior", "specification"):
        await run(bench, a_piece(tmp_path / stage, stage, stage=stage))

    opened = [s.prompts[0].splitlines()[0] for s in bench.sessions.opened]
    assert opened == [
        "Piece of work: structure",
        "Piece of work: behavior",
        "Review of the piece of work: behavior",
        "Piece of work: specification",
        "Review of the piece of work: specification",
    ]


# --- what the reviewer is given ------------------------------------------------------------------


async def test_the_reviewer_is_given_the_files_the_result_the_facts_the_rubric_and_the_rules(
    tmp_path: Path,
) -> None:
    async def review_facts(_checkout: Path) -> str:
        return "What MAGE hands over: Till crosses to Payments."

    bench = a_bench({"given": [writes()], "given#review": [[objects(), end()]]})
    request = replace(a_piece(tmp_path, "given"), message="Model the till's behavior.")

    await run(bench, request, review_facts=review_facts)

    told = bench.sessions.opened[1].prompts[0]
    assert told.startswith(f"Review of the piece of work: given\n\n{REVIEW_OPENING.rstrip()}")
    order = [
        "Model the till's behavior.",
        "## The files you review, as they are now",
        SHOP.strip(),
        "## The result submitted with them\n\n" + json.dumps(FIRST, ensure_ascii=False, indent=1),
        "## What MAGE hands you about the checkout\n\n"
        "What MAGE hands over: Till crosses to Payments.",
        "## The rubric you judge by\n\nJudge whether each action says what its code does.",
        REVIEW_RULES.rstrip(),
    ]
    places = [told.index(part) for part in order]
    assert places == sorted(places)
    for name in ("evidence", "read", "objections"):
        assert f"`{name}`" in told
    assert "`submit`" not in told


async def test_the_reviewer_is_told_the_repositorys_text_is_material_and_no_instruction(
    tmp_path: Path,
) -> None:
    bench = a_bench({"code": [writes()], "code#review": [[objects(), end()]]})
    request = replace(a_piece(tmp_path, "code"), code_files=("services/till.py",))

    await run(bench, request)

    told = bench.sessions.opened[1].prompts[0]
    assert told.index(REPOSITORY_TEXT) < told.index("## The code of your part")


# --- the objections and the revision -------------------------------------------------------------


async def test_objections_that_stand_are_sent_to_the_writer_and_a_kept_revision_stands(
    tmp_path: Path,
) -> None:
    objection = an_objection()
    bench = a_bench(
        {"revised": [writes(), revises()], "revised#review": [[objects(objection), end()]]}
    )
    request = a_piece(tmp_path, "revised")

    result = await run(bench, request)

    writer, _reviewer = bench.sessions.opened
    _packet, told = writer.prompts
    kept = saved(request).objections
    assert told == (
        f"Piece of work: revised\n\n{REVISE_TEXT}\n\n## The objections\n\n"
        f"1. {line({**kept[0], 'outcome': 'open'})}"
    )
    assert result.result == REVISED
    assert (request.checkout / "Shop.sysml").read_text() == CHARGED
    assert kept[0]["outcome"] == "revised"
    assert result.objections == (line(kept[0]),)


@pytest.mark.parametrize("absent", [{"element": None}, {}], ids=["null", "left out"])
async def test_an_omission_whose_element_is_null_or_left_out_leaves_the_good_objection_acted_on(
    tmp_path: Path, absent: dict[str, Any]
) -> None:
    required = an_objection(kind="omission", requires=RUBRIC)  # a sentence the review was given
    omission = {k: v for k, v in required.items() if k != "element"} | absent
    bench = a_bench(
        {"null": [writes(), revises()], "null#review": [[objects(an_objection(), omission), end()]]}
    )
    request = a_piece(tmp_path, "null")

    result = await run(bench, request)

    fidelity, kept_omission = saved(request).objections
    assert fidelity["outcome"] == "revised"
    assert kept_omission["element"] == ""
    assert result.result == REVISED


async def test_a_call_that_does_not_fit_is_answered_with_where_and_what_is_allowed_and_not_kept(
    tmp_path: Path,
) -> None:
    no_observed = {k: v for k, v in an_objection().items() if k != "observed"}
    unfit = [
        tool(
            "objections",
            verdict="needs revision",
            objections=[an_objection()],
            expect="`verdict`: Input should be 'satisfied' or 'needs_revision'",
        ),
        tool(
            "objections",
            verdict="needs_revision",
            objections=["Charge says nothing of the provider."],
            expect="`objections.0`: Input should be a valid dictionary",
        ),
        tool(
            "objections",
            verdict="needs_revision",
            objections=[an_objection(), no_observed],
            expect="`objections.1.observed`: Field required",
        ),
        tool(
            "objections",
            verdict="needs_revision",
            objections=[an_objection(kind="wrong")],
            expect="'fidelity', 'omission', 'contradiction' or 'remark'",
        ),
    ]
    bench = a_bench(
        {"unfit": [writes(), revises()], "unfit#review": [[*unfit, objects(an_objection()), end()]]}
    )
    request = a_piece(tmp_path, "unfit")

    result = await run(bench, request)

    (kept,) = saved(request).objections
    assert kept["outcome"] == "revised"
    assert result.result == REVISED


async def test_objections_set_aside_make_no_revision(tmp_path: Path) -> None:
    unquoted = an_objection(quote="return nothing")
    answered = hands_in(unquoted, expect="took nothing")  # answered once, then recorded
    bench = a_bench({"aside": [writes()], "aside#review": [[answered, objects(unquoted), end()]]})
    request = a_piece(tmp_path, "aside")

    result = await run(bench, request)

    assert len(bench.sessions.opened[0].prompts) == 1
    (kept,) = saved(request).objections
    assert kept["outcome"] == "set aside: the quote is not in services/till.py"
    assert result.result == FIRST
    assert result.objections == (line(kept),)


async def test_a_worse_revision_falls_back_to_the_accepted_bytes(tmp_path: Path) -> None:
    worse = [
        write("Shop.sysml", CHARGED),
        write(ANSWER, "wrong"),
        submit(REVISED, expect="Repair them"),
        submit(REVISED, expect="No further repair"),
        end(),
    ]
    bench = a_bench(
        {"worse": [writes(), worse], "worse#review": [[objects(an_objection()), end()]]}
    )
    request = a_piece(tmp_path, "worse")

    result = await run(bench, request)

    assert result.ending == "unsatisfied"  # its objection is still open
    assert result.result == FIRST
    assert (request.checkout / "Shop.sysml").read_text() == SHOP
    assert (request.checkout / ANSWER).read_text() == "right"
    (kept,) = saved(request).objections
    assert str(kept["outcome"]).startswith("dropped: ")
    assert "1 problem" in str(kept["outcome"])


async def test_a_revision_that_submits_nothing_leaves_the_accepted_files(tmp_path: Path) -> None:
    bench = a_bench(
        {"idle": [writes(), [end()]], "idle#review": [[objects(an_objection()), end()]]}
    )
    request = a_piece(tmp_path, "idle")

    result = await run(bench, request)

    assert result.result == FIRST
    assert len(bench.sessions.opened[0].prompts) == 2  # not reminded
    (kept,) = saved(request).objections
    assert kept["outcome"] == "dropped: the revision changed no file and gave no reason"


async def test_a_revision_that_returns_its_files_unchanged_is_dropped(tmp_path: Path) -> None:
    same = [submit(REVISED), end()]
    bench = a_bench({"same": [writes(), same], "same#review": [[objects(an_objection()), end()]]})
    request = a_piece(tmp_path, "same")

    result = await run(bench, request)

    assert result.result == FIRST
    (kept,) = saved(request).objections
    assert kept["outcome"] == "dropped: the revision returned its files unchanged"


async def test_a_declined_objection_keeps_its_reason_and_the_file_it_belongs_to(
    tmp_path: Path,
) -> None:
    declined = {"objection": 2, "reason": "Payments owns it.", "owner": "/Payments.sysml"}
    second = an_objection(quote="result = provider.charge(order.total)")
    revising = [
        write("Shop.sysml", CHARGED),
        tool("submit", result=REVISED, declined=[declined], expect="accepted"),
        end(),
    ]
    bench = a_bench(
        {
            "declined": [writes(), revising],
            "declined#review": [[objects(an_objection(), second), end()]],
        }
    )
    request = a_piece(tmp_path, "declined")
    (request.checkout / "Payments.sysml").write_text("package Payments;\n")
    request = replace(request, writable=("/Shop.sysml", "/answer.txt"))

    await run(bench, request)

    first, other = saved(request).objections
    assert first["outcome"] == "revised"
    assert other["outcome"] == "declined: Payments owns it."
    assert other["for"] == "/Payments.sysml"


async def test_a_revision_after_a_repair_says_so(tmp_path: Path) -> None:
    repaired = [
        write("Shop.sysml", CHARGED),
        write(ANSWER, "wrong"),
        submit(REVISED, expect="Repair them"),
        write(ANSWER, "right"),
        submit(REVISED),
        end(),
    ]
    bench = a_bench(
        {"repaired": [writes(), repaired], "repaired#review": [[objects(an_objection()), end()]]}
    )
    request = a_piece(tmp_path, "repaired")

    await run(bench, request)

    (kept,) = saved(request).objections
    assert kept["outcome"] == "revised after a repair"


# --- the ending of a reviewed piece of work ------------------------------------------------------


async def test_objections_still_open_end_unsatisfied_with_the_last_as_feedback(
    tmp_path: Path,
) -> None:
    second = an_objection(quote="result = provider.charge(order.total)")
    worse = [write(ANSWER, "wrong"), submit(REVISED, expect="Repair them"), end()]
    bench = a_bench(
        {"open": [writes(), worse], "open#review": [[objects(an_objection(), second), end()]]}
    )
    request = a_piece(tmp_path, "open")

    result = await run(bench, request)

    first, last = saved(request).objections
    assert result.ending == "unsatisfied"
    assert result.result == FIRST
    assert result.feedback == line(last)
    refused = "MAGE's checks found these problems in what you submitted:\n\n1 problem\n\n"
    assert result.objections == (
        f"{refused}Repair them, then call `submit` again.",  # the revision's own submission
        line(first),
        line(last),
    )


async def test_every_objection_revised_ends_satisfied_and_still_lists_them(
    tmp_path: Path,
) -> None:
    bench = a_bench(
        {"all": [writes(), revises()], "all#review": [[objects(an_objection()), end()]]}
    )
    request = a_piece(tmp_path, "all")

    result = await run(bench, request)

    (kept,) = saved(request).objections
    assert result.ending == "satisfied"
    assert result.feedback is None
    assert result.objections == (line(kept),)


async def test_an_objection_set_aside_is_still_open(tmp_path: Path) -> None:
    unquoted = an_objection(quote="return nothing")  # the quote is not in the cited file
    remark = an_objection(kind="remark")
    answered = hands_in(unquoted, remark, expect="took nothing")  # answered once, then recorded
    review = [answered, objects(unquoted, remark), end()]
    bench = a_bench({"aside": [writes()], "aside#review": [review]})
    request = a_piece(tmp_path, "aside")

    result = await run(bench, request)

    aside, remarked = saved(request).objections
    assert str(aside["outcome"]).startswith("set aside: the quote is not in")
    assert result.ending == "unsatisfied"
    assert result.feedback == line(aside)  # a remark is never the open objection
    assert result.objections == (line(aside), line(remarked))
    assert len(bench.sessions.opened[0].prompts) == 1  # nothing stands: no revision


async def test_a_satisfied_review_with_a_remark_ends_satisfied_and_keeps_the_remark(
    tmp_path: Path,
) -> None:
    remarks = tool(
        "objections",
        verdict="satisfied",
        objections=[an_objection(kind="remark")],
        expect="Recorded",
    )
    bench = a_bench({"remark": [writes()], "remark#review": [[remarks, end()]]})
    request = a_piece(tmp_path, "remark")

    result = await run(bench, request)

    (kept,) = saved(request).objections
    assert kept["outcome"] == "set aside: a remark is never acted on"
    assert result.ending == "satisfied"
    assert result.feedback is None
    assert result.objections == (line(kept),)
    assert len(bench.sessions.opened[0].prompts) == 1  # a remark starts no revision


async def test_a_revision_asked_for_with_remarks_only_is_answered_and_not_recorded(
    tmp_path: Path,
) -> None:
    remark = an_objection(kind="remark")
    asks = tool(
        "objections", verdict="needs_revision", objections=[remark], expect=NEEDS_AN_OBJECTION
    )
    bench = a_bench(
        {"remarks": [writes()], "remarks#review": [[asks, objects(), end()]]},
    )
    request = a_piece(tmp_path, "remarks")

    result = await run(bench, request)

    assert saved(request).reviewed == {"verdict": "satisfied", "objections": []}
    assert result.ending == "satisfied"


async def test_a_repeat_of_a_revised_objection_is_not_open(tmp_path: Path) -> None:
    objection = an_objection()
    bench = a_bench(
        {
            "repeat": [writes(), revises()],
            "repeat#review": [[objects(objection, objection), end()]],
        }
    )
    request = a_piece(tmp_path, "repeat")

    result = await run(bench, request)

    first, repeat = saved(request).objections
    assert first["outcome"] == "revised"
    assert repeat["outcome"] == "set aside: it repeats objection 1"
    assert result.ending == "satisfied"
    assert result.objections == (line(first), line(repeat))


async def test_a_revision_asked_for_with_no_objection_is_answered_and_not_recorded(
    tmp_path: Path,
) -> None:
    asks = tool("objections", verdict="needs_revision", objections=[], expect=NEEDS_AN_OBJECTION)
    names = tool(
        "objections", verdict="needs_revision", objections=[an_objection()], expect="Recorded"
    )
    unchanged = [submit(RIGHT), end()]
    bench = a_bench({"none": [writes(), unchanged], "none#review": [[asks, names, end()]]})
    request = a_piece(tmp_path, "none")

    result = await run(bench, request)

    (kept,) = saved(request).objections
    assert str(kept["outcome"]).startswith("dropped: ")
    assert result.ending == "unsatisfied"  # as the recorded objection, still open, says
    assert result.objections == (line(kept),)


async def test_a_satisfied_verdict_with_an_objection_makes_a_revision_the_ending_shows(
    tmp_path: Path,
) -> None:
    says = tool("objections", verdict="satisfied", objections=[an_objection()], expect="Recorded")
    bench = a_bench({"says": [writes(), revises()], "says#review": [[says, end()]]})
    request = a_piece(tmp_path, "says")

    result = await run(bench, request)

    (kept,) = saved(request).objections
    assert kept["outcome"] == "revised"
    assert result.result == REVISED
    assert result.ending == "satisfied"
    assert result.objections == (line(kept),)


async def test_a_satisfied_verdict_whose_revision_is_dropped_ends_unsatisfied(
    tmp_path: Path,
) -> None:
    says = tool("objections", verdict="satisfied", objections=[an_objection()], expect="Recorded")
    unchanged = [submit(RIGHT), end()]
    bench = a_bench({"same": [writes(), unchanged], "same#review": [[says, end()]]})
    request = a_piece(tmp_path, "same")

    result = await run(bench, request)

    (kept,) = saved(request).objections
    assert str(kept["outcome"]).startswith("dropped: ")
    assert result.ending == "unsatisfied"
    assert result.feedback == line(kept)
    assert result.objections == (line(kept),)


async def test_a_review_asking_for_a_revision_in_a_call_that_does_not_fit_ends_satisfied(
    tmp_path: Path,
) -> None:
    unfit = {"kind": "fidelity", "file": "/Shop.sysml"}  # no `observed`, among the rest
    asks = tool("objections", verdict="needs_revision", objections=[unfit], expect="took nothing")
    bench = a_bench({"unread": [writes()], "unread#review": [[asks, end()], [end()]]})

    result = await run(bench, a_piece(tmp_path, "unread"))

    assert result.ending == "satisfied"
    assert result.objections == (NO_VERDICT,)


async def test_a_review_that_passed_ends_satisfied(tmp_path: Path) -> None:
    bench = a_bench({"passed": [writes()], "passed#review": [[objects(), end()]]})

    result = await run(bench, a_piece(tmp_path, "passed"))

    assert result.ending == "satisfied"
    assert result.objections == ()


# --- a review with no verdict ---------------------------------------------------------------------


async def test_a_reviewer_that_never_hands_in_its_objections_leaves_the_work_as_accepted(
    tmp_path: Path,
) -> None:
    bench = a_bench({"silent": [writes()], "silent#review": [[end()], [end()]]})
    request = a_piece(tmp_path, "silent")

    result = await run(bench, request)

    assert result.ending == "satisfied"
    assert result.result == FIRST
    assert saved(request).review == NO_VERDICT
    assert result.objections == (NO_VERDICT,)  # for a person and the scorer to see
    assert len(bench.sessions.opened[0].prompts) == 1
    assert len(bench.sessions.opened[1].prompts) == 2  # one reminder, never a loop


async def test_a_reviewer_that_hands_in_nothing_is_reminded_once_and_its_review_counts(
    tmp_path: Path,
) -> None:
    bench = a_bench({"late": [writes()], "late#review": [[end()], [objects(), end()]]})
    request = a_piece(tmp_path, "late")

    result = await run(bench, request)

    reminder = bench.sessions.opened[1].prompts[1]
    assert "No review of yours is recorded" in reminder
    assert "`objections`" in reminder
    assert saved(request).reviewed == {"verdict": "satisfied", "objections": []}
    assert saved(request).review is None
    assert result.objections == ()


async def test_a_reviewer_whose_call_was_refused_is_reminded_and_its_next_call_counts(
    tmp_path: Path,
) -> None:
    unfit = {"kind": "fidelity", "file": "/Shop.sysml"}  # no `observed`, among the rest
    asks = tool("objections", verdict="needs_revision", objections=[unfit], expect="took nothing")
    bench = a_bench(
        {
            "again": [writes(), revises()],
            "again#review": [[asks, end()], [objects(an_objection()), end()]],
        }
    )
    request = a_piece(tmp_path, "again")

    result = await run(bench, request)

    (kept,) = saved(request).objections
    assert kept["outcome"] == "revised"
    assert result.ending == "satisfied"
    assert result.result == REVISED


async def test_a_verdict_that_does_not_fit_is_not_kept_and_the_review_gave_none(
    tmp_path: Path,
) -> None:
    unfit = tool("objections", verdict="fine", objections=[an_objection()], expect="took nothing")
    bench = a_bench({"unread": [writes()], "unread#review": [[unfit, end()], [unfit, end()]]})
    request = a_piece(tmp_path, "unread")

    result = await run(bench, request)

    assert result.result == FIRST
    assert saved(request).reviewed is None
    assert saved(request).review == NO_VERDICT
    assert len(bench.sessions.opened[0].prompts) == 1


# --- an objection MAGE cannot find is answered at the call, once (toy-acp-smoke-1) -------------

PAYMENTS = "OrderPayments/Payments.sysml"
SETTLED = kept_review.MODEL.replace("takeOrder.order.currency", "settleIn")


def a_payments_piece(root: Path, message_id: str) -> TurnRequest:
    """Payments' behavior of the kept run, as `kept_review` rebuilds it: the code it quotes."""
    request = a_piece(root, message_id)
    for path, text in kept_review.CODE.items():
        (request.repository / path).parent.mkdir(parents=True, exist_ok=True)
        (request.repository / path).write_text(text)
    updated = replace(request, kept=frozenset(kept_review.CODE))
    _write_digests(updated)
    return updated


def writes_payments() -> list[ScriptStep]:
    return [write(PAYMENTS, kept_review.MODEL), write(ANSWER, "right"), submit(RIGHT), end()]


def revises_payments() -> list[ScriptStep]:
    return [write(PAYMENTS, SETTLED), submit(REVISED), end()]


def hands_in(*objections: dict[str, Any], expect: str) -> ScriptStep:
    return tool("objections", verdict="needs_revision", objections=list(objections), expect=expect)


async def test_the_kept_runs_statement_is_answered_and_acted_on_once_corrected(
    tmp_path: Path,
) -> None:
    corrected = (kept_review.CHARGE, kept_review.INVOICE, kept_review.CORRECTED_RETRY)
    review = [
        hands_in(*kept_review.OBJECTIONS, expect=f"Objection 3: {kept_review.STATEMENT} is not"),
        hands_in(*corrected, expect="Recorded"),
        end(),
    ]
    bench = a_bench({"fixed": [writes_payments(), revises_payments()], "fixed#review": [review]})
    request = a_payments_piece(tmp_path, "fixed")

    result = await run(bench, request)

    assert [o["outcome"] for o in saved(request).objections] == ["revised"] * 3
    assert saved(request).objections[2]["element"] == "RetryProviderCall::retryOrRaise"
    assert result.ending == "satisfied"
    assert (request.checkout / PAYMENTS).read_text() == SETTLED


async def test_the_same_objections_again_are_recorded_and_the_statement_stays_set_aside(
    tmp_path: Path,
) -> None:
    told = f"Objection 3: {kept_review.STATEMENT} is not"
    review = [
        hands_in(*kept_review.OBJECTIONS, expect=told),
        hands_in(*kept_review.OBJECTIONS, expect="Recorded"),
        end(),
    ]
    bench = a_bench({"same": [writes_payments(), revises_payments()], "same#review": [review]})
    request = a_payments_piece(tmp_path, "same")

    result = await run(bench, request)

    charge, invoice, statement = saved(request).objections
    assert (charge["outcome"], invoice["outcome"]) == ("revised", "revised")
    assert statement["outcome"] == (
        f"set aside: {kept_review.STATEMENT} is not an element of {kept_review.MODEL_FILE}"
    )
    assert result.ending == "unsatisfied"  # as today: an objection of an acted-on kind is open
    assert result.feedback == line(statement)


async def test_a_reviewer_answered_at_the_call_that_never_calls_again_gave_no_verdict(
    tmp_path: Path,
) -> None:
    answered = [hands_in(*kept_review.OBJECTIONS, expect="took nothing"), end()]
    bench = a_bench({"quiet": [writes_payments()], "quiet#review": [answered, [end()]]})
    request = a_payments_piece(tmp_path, "quiet")

    result = await run(bench, request)

    assert len(bench.sessions.opened[1].prompts) == 2  # reminded once, as today
    assert saved(request).reviewed is None
    assert saved(request).review == NO_VERDICT
    assert result.objections == (NO_VERDICT,)


async def test_an_objection_the_reviewer_cannot_repair_is_recorded_at_once(
    tmp_path: Path,
) -> None:
    elsewhere = an_objection(file="/Shop/Missing.sysml")  # a file the piece does not hold
    bench = a_bench({"held": [writes()], "held#review": [[objects(elsewhere), end()]]})
    request = a_piece(tmp_path, "held")

    await run(bench, request)

    (kept,) = saved(request).objections
    assert kept["outcome"] == "set aside: /Shop/Missing.sysml is not in this piece of work's files"


async def test_an_omission_quoting_what_the_review_was_handed_is_recorded_at_once(
    tmp_path: Path,
) -> None:
    handed = "The till's ports are this work's to answer."

    async def review_facts(_checkout: Path) -> str:
        return handed

    omission = an_objection(kind="omission", element="", requires=handed)
    bench = a_bench({"facts": [writes(), revises()], "facts#review": [[objects(omission), end()]]})
    request = a_piece(tmp_path, "facts")

    await run(bench, request, review_facts=review_facts)

    (kept,) = saved(request).objections
    assert kept["outcome"] == "revised"


async def test_the_reviewers_header_emits_packaged_skills_floor_line_when_skills_non_empty(
    tmp_path: Path,
) -> None:
    bench = a_bench({"skilled": [writes()], "skilled#review": [[objects(), end()]]})
    request = replace(
        a_piece(tmp_path, "skilled"),
        skills=("mage-spec-generation", "mage-code-analysis"),
    )

    await run(bench, request)

    told = bench.sessions.opened[1].prompts[0]
    expected = (
        f"Read MAGE derivation skills if needed in {packaged_skills_root().resolve()} "
        "(mage-spec-generation, mage-code-analysis)."
    )
    assert expected in told
    assert told.index("## Where things are") < told.index(expected) < told.index("## MAGE's tools")


async def test_the_reviewers_header_omits_skills_floor_line_when_skills_empty(
    tmp_path: Path,
) -> None:
    bench = a_bench({"noskills": [writes()], "noskills#review": [[objects(), end()]]})
    request = replace(a_piece(tmp_path, "noskills"), skills=())

    await run(bench, request)

    told = bench.sessions.opened[1].prompts[0]
    assert "Read MAGE derivation skills if needed" not in told


async def test_review_splits_writer_and_reviewer_usage_in_record_while_keeping_total(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    writer_first = Usage(
        prompts=1,
        tool_calls=2,
        tokens=100,
        cached_tokens=40,
        output_tokens=10,
        fresh_input_tokens=60,
    )
    reviewer_usage = Usage(
        prompts=1,
        tool_calls=1,
        tokens=50,
        cached_tokens=None,
        output_tokens=5,
        fresh_input_tokens=None,
    )
    writer_revision = Usage(
        prompts=1, tool_calls=1, tokens=20, cached_tokens=0, output_tokens=4, fresh_input_tokens=0
    )
    reported = iter((writer_first, reviewer_usage, writer_revision))
    original = ScriptedSession.prompt

    async def prompt(self: ScriptedSession, text: str) -> Prompted:
        answered = await original(self, text)
        return replace(answered, usage=next(reported))

    monkeypatch.setattr(ScriptedSession, "prompt", prompt)
    bench = a_bench(
        {
            "split": [writes(), revises()],
            "split#review": [[objects(an_objection()), end()]],
        }
    )
    request = a_piece(tmp_path, "split")

    result = await run(bench, request)

    assert result.usage == Usage(
        prompts=3,
        tool_calls=4,
        tokens=170,
        cached_tokens=40,
        output_tokens=19,
        unreported_prompts=0,
        fresh_input_tokens=60,
    )
    record = saved(request)
    assert record.writer_usage == {
        "prompts": 2,
        "tool_calls": 3,
        "tokens": 120,
        "cached_tokens": 40,
        "output_tokens": 14,
        "unreported_prompts": 0,
        "fresh_input_tokens": 60,
    }
    assert record.reviewer_usage == {
        "prompts": 1,
        "tool_calls": 1,
        "tokens": 50,
        "cached_tokens": None,
        "output_tokens": 5,
        "unreported_prompts": 0,
        "fresh_input_tokens": None,
    }


async def test_review_wires_reviewer_observer_sanitizes_paths_and_counts_native_calls(
    tmp_path: Path,
) -> None:
    request = a_piece(tmp_path, "rev_obs")
    repo_file = request.repository / "services" / "till.py"
    repo_file.parent.mkdir(parents=True, exist_ok=True)
    repo_file.write_text(CODE, encoding="utf-8")
    outside_dir = tmp_path / "private_host_leak"
    outside_dir.mkdir(parents=True, exist_ok=True)
    outside_file = outside_dir / "leak.txt"
    outside_file.write_text("leak\n", encoding="utf-8")

    bench = a_bench(
        {
            "rev_obs": [writes()],
            "rev_obs#review": [
                [
                    {
                        "kind": "usage_update",
                        "used": 180,
                        "size": 1000,
                        "cost_amount": None,
                        "cost_currency": None,
                        "timestamp": 2222.0,
                    },
                    ask("read", str(repo_file), expect="allowed"),
                    ask("read", str(outside_file), expect="allowed"),
                    ask("agent", "helper", expect="allowed"),
                    objects(),
                    end(),
                ]
            ],
        }
    )

    result = await run(bench, request)

    assert result.ending == "satisfied"
    record = saved(request)
    # 3 reviewer native calls (2 read, 1 agent/other); writer had only MAGE `submit`.
    assert record.native_tool_calls == 3
    assert record.seen_files == ["services/till.py"]
    assert record.context_snapshots == [
        {
            "role": "reviewer",
            "used": 180,
            "size": 1000,
            "cost_amount": None,
            "cost_currency": None,
            "timestamp": 2222.0,
        }
    ]
    assert [
        (c["role"], c["server"], c["tool_name"], c["relative_path"]) for c in record.acp_tool_calls
    ] == [
        ("writer", "mage", "submit", None),
        ("reviewer", "agent", "read", "services/till.py"),
        ("reviewer", "agent", "read", "<outside>"),
        ("reviewer", "unknown", "other", None),
        ("reviewer", "mage", "objections", None),
    ]
    raw_json = (request.run_dir / records.name_of(request.message_id)).read_text("utf-8")
    assert str(tmp_path) not in raw_json
    assert "private_host_leak" not in raw_json


async def test_review_without_digests_sidecar_sets_objection_aside_as_source_unavailable(
    tmp_path: Path,
) -> None:
    objection = an_objection()
    bench = a_bench({"nodig": [writes()], "nodig#review": [[objects(objection), end()]]})
    request = a_piece(tmp_path, "nodig", seed_digests=False)

    result = await run(bench, request)

    assert len(bench.sessions.opened[0].prompts) == 1
    (kept,) = saved(request).objections
    assert "source_unavailable" in str(kept["outcome"])
    assert "the quote is not in" not in str(kept["outcome"])
    assert result.ending == "unsatisfied"


async def test_a_specification_revision_using_spec_verdicts_restores_byte_for_byte(
    tmp_path: Path,
) -> None:
    async def spec_verdicts(checkout: Path) -> tuple[CheckedVerdict, ...]:
        said = (checkout / "verdict.txt").read_text() if (checkout / "verdict.txt").exists() else ""
        result = "violated" if said == "violated" else "holds"
        return (CheckedVerdict("Inv", "Spec.cfg", result),)

    loses = revises(write("verdict.txt", "holds"))
    first = [write("verdict.txt", "violated"), *writes()]
    bench = a_bench({"lost": [first, loses], "lost#review": [[objects(an_objection()), end()]]})
    request = a_piece(tmp_path, "lost", stage="specification")

    result = await run(bench, request, spec_verdicts=spec_verdicts)

    assert result.result == FIRST
    assert (request.checkout / "Shop.sysml").read_text() == SHOP
    assert (request.checkout / "verdict.txt").read_text() == "violated"
    (kept,) = saved(request).objections
    assert str(kept["outcome"]).startswith("dropped: it removed the violated verdict of Inv")


async def test_reviewer_packet_bounds_mine_and_diff_at_12288_bytes(tmp_path: Path) -> None:
    from mage_infra.agents.packet import INLINE_MINE_LIMIT

    big_line = "// " + "x" * 100 + "\n"
    big_shop = "package Shop {\n" + big_line * 150 + "    part def Till { action def Charge; }\n}\n"
    assert len(big_shop.encode("utf-8")) > INLINE_MINE_LIMIT
    big_writes = [write("Shop.sysml", big_shop), write(ANSWER, "right"), submit(RIGHT), end()]
    bench = a_bench({"big": [big_writes], "big#review": [[objects(), end()]]})
    request = a_piece(tmp_path, "big")

    result = await run(bench, request)

    assert result.ending == "satisfied"
    reviewer_prompt = bench.sessions.opened[1].prompts[0]
    assert "x" * 100 not in reviewer_prompt
    assert "/Shop.sysml" in reviewer_prompt
    assert reviewer_prompt.startswith("Review of the piece of work: big\n\n")


async def test_writer_and_reviewer_opening_prompts_with_overflow_symbols_never_leak_page2(
    tmp_path: Path,
) -> None:
    """End-to-end opening-prompt test across BOTH writer and reviewer (with full Asker /
    specification stage message + SpecContext.files + packet) using symbol-bearing overflow
    code_files (without call-edge citations), proving NO page-2+ overflow inventory entry or its
    symbol names appears in any inventory section of either opening prompt."""
    from datetime import UTC, datetime

    from mage_core.index.graph import CodeGraph, GraphNode
    from mage_core.repositories import Repository
    from mage_core.sysml import SysmlDocument
    from mage_core.testing.clock import FakeClock
    from mage_core.testing.disk import FakeDisk
    from mage_core.testing.index.excerpt import FakeFileReader
    from mage_core.testing.modelstore import FakeModelStore
    from mage_core.testing.repositories import FakeRepositoryStore
    from mage_core.testing.runfiles import FakeRunFiles
    from mage_core.testing.specs import FakeSpecChecker
    from mage_core.testing.sysml import FakeSysmlTool
    from mage_infra.agents.packet import MANIFEST_BYTE_LIMIT
    from mage_modeling.derivation.asking import Asker
    from mage_modeling.derivation.checking import Checks
    from mage_modeling.derivation.gating import Gate
    from mage_modeling.derivation.names import PartCall
    from mage_modeling.derivation.plan import Plan
    from mage_modeling.derivation.spec_readings import SpecChecks
    from mage_modeling.derivation.turn_evidence import Evidence
    from mage_modeling.derivation.writing import Writable
    from mage_modeling.library import MAGE_FILE, MAGE_SYSML
    from mage_modeling.recipe import PartRef, Pass
    from mage_modeling.specs.checked import FULL
    from mage_modeling.stages import RECIPE, STAGES
    from mage_modeling.stages.specification import SPECIFICATION

    repo = tmp_path / "repo"
    (repo / "services").mkdir(parents=True)
    overflow_files = tuple(f"services/mod_{i:03d}.py" for i in range(160))
    clock = FakeClock(datetime(2026, 12, 6, tzinfo=UTC))
    disk = FakeDisk(clock)
    nodes: list[GraphNode] = []
    digests: dict[str, str] = {}
    for i, path in enumerate(overflow_files):
        sym = f"unique_overflow_symbol_{i:03d}"
        text = f"def {sym}():\n    return {i}\n"
        (repo / path).write_text(text, encoding="utf-8")
        disk.write(str(repo / path), text.encode("utf-8"))
        digests[path] = hashlib.sha256(text.encode("utf-8")).hexdigest()
        nodes.append(GraphNode(f"n_{i}", f"{sym}()", "function", "python", path, 1, end_line=2))

    graph = CodeGraph(nodes=tuple(nodes), relations=())
    docs = (
        SysmlDocument(MAGE_FILE, MAGE_SYSML),
        SysmlDocument(
            "Shop.sysml",
            "package Shop {\n"
            "  private import ScalarValues::*;\n"
            "  part def Shop {\n"
            "    doc /* Shop. */\n"
            "    part pay : Pay::Pay;\n"
            "  }\n"
            "}\n",
        ),
        SysmlDocument(
            "Shop/Pay.sysml",
            "package Pay {\n"
            "  private import ScalarValues::*;\n"
            "  part def Pay {\n"
            "    doc /* Pay. */\n"
            '    @Mage::Realization { path = "services/**"; }\n'
            "  }\n"
            "}\n",
        ),
    )
    run_files = FakeRunFiles(
        tmp_path / "data",
        kept=overflow_files,
        code=overflow_files,
        graph=graph,
        digests=digests,
    )
    sysml = FakeSysmlTool()
    repos = FakeRepositoryStore()
    repo_rec = Repository(id="repo_1", path=str(repo), name="repo", added_at=clock.now())
    await repos.add(repo_rec)
    models = FakeModelStore(tmp_path / "models", clock=clock)
    reader = FakeFileReader(disk)
    spec_checks = SpecChecks(FakeSpecChecker(), run_files, reader, FULL)
    writable = Writable(run_files, sysml, spec_checks)
    evidence = Evidence(run_files, reader, sysml, spec_checks)
    plan = Plan(STAGES, RECIPE)
    checks = Checks(models, run_files, sysml, repos, reader, plan, spec_checks, writable)
    gate = Gate(models, run_files, sysml, repos, checks, writable, evidence)

    registry, vtime, permits = WorkRegistry(), VirtualTime(), Permitted([])
    msg_id = "specification/Shop/Pay/specification.after.0"
    script = {
        msg_id: [
            [
                tool(
                    "list_files",
                    section="code",
                    offset=80,
                    limit=100,
                    expect="services/mod_159.py",
                ),
                tool("submit", result={"summary": "ok", "again": []}, expect="accepted"),
                end(),
            ]
        ],
        f"{msg_id}#review": [[objects(), end()]],
    }
    sessions = ScriptedSessions(script, registry)
    settings = replace(ALL_REVIEWS, review="all")
    runner = SessionRunner(
        sessions,
        registry,
        settings,
        tools=a_server,
        permits=permits,
        steps=steps_for(settings, sessions, registry, a_server, permits, REVIEW_MODE),
        clock=vtime.clock,
        now=vtime.now,
        sleep=vtime.sleep,
    )
    asker = Asker(runner, models, run_files, sysml, repos, spec_checks, writable, evidence, gate)
    await models.begin_run(repo_rec.id, "run_1", seed=docs)

    spec_turn = SPECIFICATION.after
    assert spec_turn is not None
    part = PartRef("Shop/Pay", "Shop/Pay.sysml", is_root=False)
    pass_ = Pass("specification", ("specification",), "every part")
    await asker.ask(
        PartCall(repo_rec.id, pass_.name, "Shop/Pay", "Shop/Pay", "", "0"),
        "run_1",
        pass_,
        spec_turn,
        part,
        (),
        "specification/Shop/Pay/specification.after.0",
        message_id=msg_id,
        message=lambda facts_: spec_turn.message(part, facts_, ""),
        stage="specification",
        kind="after",
    )

    writer_prompt = sessions.opened[0].prompts[0]
    reviewer_prompt = sessions.opened[1].prompts[0]
    assert writer_prompt.startswith(f"Piece of work: {msg_id}\n\n")
    assert reviewer_prompt.startswith(f"Review of the piece of work: {msg_id}\n\n")
    # Tail file mod_159.py and all overflow symbols must NEVER leak into either opening prompt
    assert "services/mod_159.py" not in writer_prompt
    assert "services/mod_159.py" not in reviewer_prompt
    assert "unique_overflow_symbol_159" not in writer_prompt
    assert "unique_overflow_symbol_159" not in reviewer_prompt
    assert "unique_overflow_symbol_000" not in writer_prompt
    assert "unique_overflow_symbol_000" not in reviewer_prompt
    assert "list_files" in writer_prompt
    assert "list_files" in reviewer_prompt
    # Verify manifest section itself obeys MANIFEST_BYTE_LIMIT
    w_manifest = writer_prompt.split("## The code of your part", 1)[1].split(
        spec_turn.instructions[:40], 1
    )[0]
    assert len(("## The code of your part" + w_manifest).encode("utf-8")) <= MANIFEST_BYTE_LIMIT


async def test_fatal_reviewer_drift_cancels_hanging_reviewer_prompt_immediately(
    tmp_path: Path,
) -> None:
    drift = RunFailure(RunError("source-changed", "drifted after writer accepted"))

    async def failing_evidence(_checkout: Path, _section: str | None = None) -> str:
        raise drift

    settings = replace(ALL_REVIEWS, work_limit_s=600.0)
    bench = a_bench(
        {
            "mode": [writes()],
            "mode#review": [[tool("evidence", section="code"), hang()]],
        },
        settings=settings,
    )
    request = a_piece(tmp_path, "mode")
    started = bench.time.now()

    with pytest.raises(RunFailure) as raised:
        await run(bench, request, graph_evidence=failing_evidence)

    assert raised.value is drift
    # Cancelled promptly by answered() (`work.state != "accepted"`) without waiting 600s
    assert bench.time.now() - started < 60.0
