import asyncio
import inspect
from dataclasses import fields, replace
from pathlib import Path

import pytest
from mage_core.agents import (
    CallSliceQuery,
    GraphContextQuery,
    TurnRequest,
    TurnResult,
    Usage,
)
from mage_core.testing.agents import FakeAgentRunner, ScriptedTurn, a_request

DONE = TurnResult("satisfied", {"ok": True}, None, Usage(prompts=1))


async def clean(_checkout: Path) -> str:
    return "0 problems"


async def test_a_turn_with_no_script_fails_naming_its_message_id(tmp_path: Path) -> None:
    runner = FakeAgentRunner({})

    with pytest.raises(LookupError, match="m-unknown"):
        await runner.run_turn(a_request(tmp_path, message_id="m-unknown"), exact_checks=clean)


async def test_a_turn_ends_with_any_scripted_ending_and_feedback(tmp_path: Path) -> None:
    failed = TurnResult("failed", None, "the rubric was not met", Usage(prompts=3))
    runner = FakeAgentRunner({"m1": ScriptedTurn(result=failed)})

    result = await runner.run_turn(a_request(tmp_path, message_id="m1"), exact_checks=clean)

    assert result == failed


async def test_asked_and_threads_record_each_turn_that_ran_in_order(tmp_path: Path) -> None:
    runner = FakeAgentRunner({"a": ScriptedTurn(result=DONE), "b": ScriptedTurn(result=DONE)})

    await runner.run_turn(
        a_request(tmp_path, message_id="a", thread_id="run/x"), exact_checks=clean
    )
    await runner.run_turn(
        a_request(tmp_path, message_id="b", thread_id="run/y"), exact_checks=clean
    )
    await runner.run_turn(
        a_request(tmp_path, message_id="a", thread_id="run/x"), exact_checks=clean
    )

    assert runner.asked == ["a", "b"]
    assert runner.threads == {"a": "run/x", "b": "run/y"}


async def test_a_turn_lets_other_tasks_run_so_a_flow_that_never_ends_cannot_starve_a_timeout(
    tmp_path: Path,
) -> None:
    runner = FakeAgentRunner({"m1": ScriptedTurn(result=DONE)})
    ran: list[str] = []

    async def other() -> None:
        ran.append("other")

    waiting = asyncio.create_task(other())  # runs only when the loop gets to run it

    await runner.run_turn(a_request(tmp_path, message_id="m1"), exact_checks=clean)

    assert ran == ["other"]
    await waiting


async def test_a_script_can_be_a_function_of_the_request(tmp_path: Path) -> None:
    def script(request: TurnRequest) -> ScriptedTurn:
        return ScriptedTurn(attempts=((("out.txt", request.message),),), result=DONE)

    runner = FakeAgentRunner(script)
    request = a_request(tmp_path, message_id="any", message="hello")

    await runner.run_turn(request, exact_checks=clean)

    assert (request.checkout / "out.txt").read_text() == "hello"


async def test_a_held_turn_waits_until_released(tmp_path: Path) -> None:
    runner = FakeAgentRunner({"m1": ScriptedTurn(result=DONE)})
    runner.hold("m1")

    task = asyncio.create_task(
        runner.run_turn(a_request(tmp_path, message_id="m1"), exact_checks=clean)
    )
    async with asyncio.timeout(5):
        await runner.held("m1")
    assert not task.done()

    runner.release("m1")
    async with asyncio.timeout(5):
        assert await task == DONE


async def test_a_turn_cut_off_while_held_runs_again_when_entered_again(tmp_path: Path) -> None:
    runner = FakeAgentRunner({"m1": ScriptedTurn(result=DONE)})
    runner.hold("m1")
    task = asyncio.create_task(
        runner.run_turn(a_request(tmp_path, message_id="m1"), exact_checks=clean)
    )
    async with asyncio.timeout(5):
        await runner.held("m1")
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    runner.release("m1")
    await runner.run_turn(a_request(tmp_path, message_id="m1"), exact_checks=clean)

    assert runner.asked == ["m1", "m1"]


async def test_a_finished_message_id_on_another_conversation_is_a_turn_of_its_own(
    tmp_path: Path,
) -> None:
    # A conversation holds the ids of its messages, so a later run's turn of the same name, on a
    # thread of its own, runs.
    runner = FakeAgentRunner(
        lambda request: ScriptedTurn(
            attempts=((("thread.txt", request.thread_id),),),
            result=TurnResult("satisfied", {"thread": request.thread_id}, None, Usage(prompts=1)),
        )
    )
    first, later = tmp_path / "first", tmp_path / "later"
    first.mkdir()
    later.mkdir()

    await runner.run_turn(
        a_request(first, message_id="m1", thread_id="run_1/part"), exact_checks=clean
    )
    result = await runner.run_turn(
        a_request(later, message_id="m1", thread_id="run_2/part"), exact_checks=clean
    )

    assert runner.asked == ["m1", "m1"]
    assert result.result == {"thread": "run_2/part"}
    assert (later / "checkout" / "thread.txt").read_text() == "run_2/part"


async def test_the_graph_evidence_given_to_a_turn_is_recorded_by_its_message_id(
    tmp_path: Path,
) -> None:
    async def evidence(_checkout: Path) -> str:
        return "Payments and Billing: the graph relates them"

    runner = FakeAgentRunner({"a": ScriptedTurn(result=DONE), "b": ScriptedTurn(result=DONE)})

    await runner.run_turn(
        a_request(tmp_path, message_id="a"), exact_checks=clean, graph_evidence=evidence
    )
    await runner.run_turn(a_request(tmp_path, message_id="b"), exact_checks=clean)

    assert runner.graph_evidence == {"a": evidence, "b": None}


async def test_the_review_facts_given_to_a_turn_are_recorded_by_its_message_id(
    tmp_path: Path,
) -> None:
    async def facts(_checkout: Path) -> str:
        return "The problems of your part: 0 problems"

    runner = FakeAgentRunner({"a": ScriptedTurn(result=DONE), "b": ScriptedTurn(result=DONE)})

    await runner.run_turn(
        a_request(tmp_path, message_id="a"), exact_checks=clean, review_facts=facts
    )
    await runner.run_turn(a_request(tmp_path, message_id="b"), exact_checks=clean)

    assert runner.review_facts == {"a": facts, "b": None}


async def test_owed_items_graph_context_and_call_slice_are_recorded_by_message_id(
    tmp_path: Path,
) -> None:
    async def owed(
        _checkout: Path,
        *,
        category: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
        example_offset: int = 0,
        example_limit: int | None = None,
    ) -> str:
        return "{}"

    async def context(
        _target: str,
        *,
        direction: str = "both",
        depth: int = 1,
        min_confidence: str = "all",
        max_nodes: int = 80,
        max_edges: int = 200,
        include_source: bool = True,
        cursor: str | None = None,
    ) -> str:
        return f"context:{include_source}:{cursor}"

    async def slice_fn(
        _entry_symbol: str,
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
        return f"slice:{include_source}:{cursor}"

    runner = FakeAgentRunner({"a": ScriptedTurn(result=DONE), "b": ScriptedTurn(result=DONE)})

    await runner.run_turn(
        a_request(tmp_path, message_id="a"),
        exact_checks=clean,
        owed_items=owed,
        graph_context=context,
        call_slice=slice_fn,
    )
    await runner.run_turn(a_request(tmp_path, message_id="b"), exact_checks=clean)

    assert runner.owed_items == {"a": owed, "b": None}
    assert runner.graph_context == {"a": context, "b": None}
    assert runner.call_slice == {"a": slice_fn, "b": None}
    ctx_sig = inspect.signature(GraphContextQuery.__call__)
    slice_sig = inspect.signature(CallSliceQuery.__call__)
    assert ctx_sig.parameters["include_source"].default is True
    assert ctx_sig.parameters["cursor"].default is None
    assert slice_sig.parameters["include_source"].default is True
    assert slice_sig.parameters["cursor"].default is None
    assert await context("x.py", cursor="cur-1") == "context:True:cur-1"
    assert await slice_fn("entry", cursor="cur-2") == "slice:True:cur-2"


async def test_the_skills_a_turn_lists_are_recorded_by_its_message_id(tmp_path: Path) -> None:
    runner = FakeAgentRunner({"a": ScriptedTurn(result=DONE), "b": ScriptedTurn(result=DONE)})

    await runner.run_turn(
        a_request(tmp_path, message_id="a", skills=("mage-spec-generation", "mage-code-analysis")),
        exact_checks=clean,
    )
    await runner.run_turn(a_request(tmp_path, message_id="b"), exact_checks=clean)

    assert runner.skills == {"a": ("mage-spec-generation", "mage-code-analysis"), "b": ()}


def test_turn_request_carries_no_skill_files_field() -> None:
    assert "skill_files" not in {field.name for field in fields(TurnRequest)}


async def test_the_checks_after_a_write_run_after_each_file_an_attempt_writes(
    tmp_path: Path,
) -> None:
    """The request's `quick_checks` (S1, item 5), over the checkout as each write left it."""
    seen: list[str] = []

    async def written(checkout: Path) -> str:
        seen.append((checkout / "a.txt").read_text())
        return "0 problems"

    turn = ScriptedTurn(attempts=((("a.txt", "one"),), (("a.txt", "two"),)), result=DONE)
    runner = FakeAgentRunner({"m1": turn})
    request = replace(a_request(tmp_path, message_id="m1"), quick_checks=written)

    async def failing(_checkout: Path) -> str:
        return "1 problem"

    await runner.run_turn(request, exact_checks=failing)

    assert seen == ["one", "two"]


async def test_the_rules_are_given_the_scripted_result_with_the_requests_checkout(
    tmp_path: Path,
) -> None:
    runner = FakeAgentRunner({"m1": ScriptedTurn(result=DONE)})
    given: list[tuple[Path, object]] = []

    async def rules(checkout: Path, result: object) -> str | None:
        given.append((checkout, result))
        return None

    request = replace(a_request(tmp_path, message_id="m1"), result_rules=rules)

    result = await runner.run_turn(request, exact_checks=clean)

    assert given == [(request.checkout, {"ok": True})]
    assert result == DONE


async def test_a_result_the_rules_refuse_with_no_correction_left_ends_unsatisfied_with_the_reason(
    tmp_path: Path,
) -> None:
    runner = FakeAgentRunner({"m1": ScriptedTurn(result=DONE)})

    async def rules(_checkout: Path, _result: object) -> str | None:
        return "Not this."

    request = replace(a_request(tmp_path, message_id="m1"), result_rules=rules)

    result = await runner.run_turn(request, exact_checks=clean)

    assert result.ending == "unsatisfied"
    assert result.feedback == "Not this."
    assert result.result == {"ok": True}


async def test_a_fake_with_no_unavailable_reason_is_ready() -> None:
    assert await FakeAgentRunner({}).ready() is None


async def test_a_turn_preserves_none_vs_zero_on_usage_fresh_input_tokens(tmp_path: Path) -> None:
    zero = TurnResult("satisfied", {"ok": True}, None, Usage(prompts=1, fresh_input_tokens=0))
    missing = TurnResult("satisfied", {"ok": True}, None, Usage(prompts=1, fresh_input_tokens=None))
    runner = FakeAgentRunner({"z": ScriptedTurn(result=zero), "m": ScriptedTurn(result=missing)})

    zero_result = await runner.run_turn(a_request(tmp_path, message_id="z"), exact_checks=clean)
    missing_result = await runner.run_turn(a_request(tmp_path, message_id="m"), exact_checks=clean)

    assert zero_result.usage.fresh_input_tokens == 0
    assert missing_result.usage.fresh_input_tokens is None
    assert zero_result.usage != missing_result.usage


async def test_spec_verdicts_are_recorded_by_message_id(tmp_path: Path) -> None:
    from mage_core.agents import CheckedVerdict

    async def verdicts(_checkout: Path) -> tuple[CheckedVerdict, ...]:
        return (CheckedVerdict("InvoiceOnce", "Billing.cfg", "holds"),)

    runner = FakeAgentRunner({"a": ScriptedTurn(result=DONE), "b": ScriptedTurn(result=DONE)})

    await runner.run_turn(
        a_request(tmp_path, message_id="a"), exact_checks=clean, spec_verdicts=verdicts
    )
    await runner.run_turn(a_request(tmp_path, message_id="b"), exact_checks=clean)

    assert runner.spec_verdicts == {"a": verdicts, "b": None}


async def test_fake_agent_runner_forwards_structured_checks_while_keeping_textual_answers(
    tmp_path: Path,
) -> None:
    from mage_core.agents import CheckReport, StructuredExactChecks, StructuredProblem

    problem = StructuredProblem(
        code="invalid",
        location="Bookshop.sysml:4",
        message="expected '}'",
        normalized_location="Bookshop.sysml",
        normalized_message="expected '}'",
    )

    class StructuredChecks:
        def __init__(self) -> None:
            self.calls = 0

        async def __call__(self, _checkout: Path) -> str:
            self.calls += 1
            return "invalid Bookshop.sysml:4: expected '}'"

        async def check_structured(self, _checkout: Path) -> CheckReport:
            self.calls += 1
            return CheckReport(
                text="invalid Bookshop.sysml:4: expected '}'",
                problems=(problem,),
            )

    checks = StructuredChecks()
    assert isinstance(checks, StructuredExactChecks)
    runner = FakeAgentRunner(
        {"a": ScriptedTurn(result=TurnResult("unsatisfied", {"ok": True}, None, Usage(prompts=1)))}
    )

    result = await runner.run_turn(a_request(tmp_path, message_id="a"), exact_checks=checks)

    assert checks.calls == 1
    assert result.objections == ("The exact checks report: invalid Bookshop.sysml:4: expected '}'",)
    assert runner.structured_checks["a"] == [
        CheckReport(text="invalid Bookshop.sysml:4: expected '}'", problems=(problem,))
    ]
