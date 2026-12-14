from dataclasses import replace
from pathlib import Path
from typing import get_args

import mage_core.agents
from mage_core.agents import (
    AgentRateLimited,
    AgentUnavailable,
    TurnEnding,
    TurnResult,
    Usage,
)
from mage_core.errors import DomainError
from mage_core.testing.agents import a_request


def test_the_port_names_no_grader_and_no_model_call() -> None:
    """A piece of work runs in a coding agent's session: the port keeps nothing of the old
    runners' grader rounds, their bound on replies, or their failed model call."""
    assert "grader_error" not in get_args(TurnEnding)
    for name in ("GRADER_ROUNDS", "WORKING_REPLIES", "ModelCallFailed"):
        assert not hasattr(mage_core.agents, name), name


def test_a_piece_of_work_may_end_blocked() -> None:
    assert "blocked" in get_args(TurnEnding)


def test_a_result_carries_what_its_agent_used_and_no_count_of_model_calls() -> None:
    reported = TurnResult("satisfied", {}, None, Usage(prompts=2, tool_calls=5, tokens=900))

    assert reported.usage == Usage(prompts=2, tool_calls=5, tokens=900, cached_tokens=None)
    assert not hasattr(reported, "model_calls")


def test_a_usage_counts_the_prompts_that_gave_it_no_usage_and_starts_at_none() -> None:
    assert Usage().unreported_prompts == 0
    assert Usage(prompts=3, unreported_prompts=1).unreported_prompts == 1
    assert Usage().fresh_input_tokens is None
    assert Usage(fresh_input_tokens=0).fresh_input_tokens == 0
    assert Usage(fresh_input_tokens=0) != Usage(fresh_input_tokens=None)


def test_a_request_names_no_stage_no_result_rules_and_no_quick_checks_until_given(
    tmp_path: Path,
) -> None:
    request = a_request(tmp_path, message_id="m")

    assert request.stage == ""
    assert request.result_rules is None
    assert request.quick_checks is None


def test_an_unavailable_agent_names_what_to_do_in_its_reason() -> None:
    error = AgentUnavailable("Sign in to the agent first.")

    assert error.reason == "Sign in to the agent first."
    assert isinstance(error, DomainError)


def test_a_rate_limited_agent_names_how_long_it_waited() -> None:
    error = AgentRateLimited(waited_s=1800.0)

    assert error.waited_s == 1800.0
    assert isinstance(error, DomainError)


def test_a_request_carries_the_rules_its_review_judges_by(tmp_path: Path) -> None:
    request = replace(a_request(tmp_path, message_id="m"), review_rules="- Each doc fits the code.")

    assert request.review_rules == "- Each doc fits the code."


def test_a_request_is_not_put_back_until_it_says_so(tmp_path: Path) -> None:
    """Only a piece of work that writes a specification is put back as it was before it when
    code cannot state open what it owes (`mtk-dq6.49`)."""
    assert not a_request(tmp_path, message_id="m").puts_back


def test_a_request_defaults_work_limit_kind_and_fallback_inventory(tmp_path: Path) -> None:
    request = a_request(tmp_path, message_id="m")

    assert request.work_limit_kind == "standard"
    assert request.other_kept_files == ()
    assert request.other_kept_total == 0

    spec_request = replace(
        request,
        work_limit_kind="specification",
        other_kept_files=("config/application.yaml", "pom.xml"),
        other_kept_total=5,
    )
    assert spec_request.work_limit_kind == "specification"
    assert spec_request.other_kept_files == ("config/application.yaml", "pom.xml")
    assert spec_request.other_kept_total == 5


def test_structured_problem_and_check_report_hold_exact_and_normalized_fields() -> None:
    from mage_core.agents import CheckReport, StructuredExactChecks, StructuredProblem

    problem = StructuredProblem(
        code="invalid",
        location="Bookshop/Payments.sysml:12:4",
        message="unexpected token at line 12",
        normalized_location="Bookshop/Payments.sysml",
        normalized_message="unexpected token at line <line>",
    )
    report = CheckReport(
        text="invalid Bookshop/Payments.sysml:12:4: unexpected token",
        problems=(problem,),
    )

    assert report.problems == (problem,)
    assert "unexpected token" in report.text
    assert isinstance(StructuredExactChecks, type)
