from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from mage_core.runs import (
    DECLARED_STEPS,
    WORKFLOW_REVISION,
    DeriveRequest,
    DeriveScope,
    Run,
    RunError,
    RunStatus,
    RunStep,
    StepStatus,
    coalesce_derive_requests,
    planned_steps_for,
)

T0 = datetime(2026, 10, 28, 9, 0, tzinfo=UTC)
FAILURE = RunError("folder-missing", "the folder is missing")
INTERRUPTION = RunError("interrupted", "the engine stopped during the run")


def at(seconds: int) -> datetime:
    return T0 + timedelta(seconds=seconds)


def queued() -> Run:
    return Run.new("run_1", "repo_1", "derive", at(0), trigger="manual")


def running() -> Run:
    return queued().start(at(1))


def statuses(run: Run) -> list[StepStatus]:
    return [step.status for step in run.steps]


def test_a_new_run_is_queued_with_pending_declared_steps() -> None:
    run = queued()

    assert run.status is RunStatus.QUEUED
    assert run.is_active
    assert not run.is_terminal
    assert run.created_at == at(0)
    assert (run.started_at, run.finished_at, run.error) == (None, None, None)
    assert run.steps == tuple(
        RunStep(name, StepStatus.PENDING, None, None, None, None, None)
        for name in (
            "system",
            "structure",
            "behavior",
            "verification",
            "requirements",
            "specification",
            "verdicts",
            "views",
        )
    )


def test_a_run_has_a_trigger() -> None:
    assert queued().trigger == "manual"


def test_a_run_cannot_be_made_without_a_trigger() -> None:
    with pytest.raises(TypeError, match="trigger"):
        Run.new("run_1", "repo_1", "derive", at(0))  # pyright: ignore[reportCallIssue]


def test_derive_is_the_run_kind() -> None:
    assert set(DECLARED_STEPS) == {"derive"}


def test_a_derive_run_declares_its_eight_passes_and_has_its_trigger() -> None:
    run = Run.new("run_1", "repo_1", "derive", at(0), trigger="manual")

    passes = (
        "system",
        "structure",
        "behavior",
        "verification",
        "requirements",
        "specification",
        "verdicts",
        "views",
    )
    assert DECLARED_STEPS["derive"] == passes
    assert (run.kind, run.trigger) == ("derive", "manual")
    assert [step.name for step in run.steps] == list(passes)
    assert statuses(run) == [StepStatus.PENDING] * 8


def test_the_workflow_revision_matches_the_recorded_contract() -> None:
    # The job runner's application version names the revision, so workflows left by an engine
    # with other steps are never resumed against these. Revision 6 added flow jobs (the
    # `mage.flow` workflow, and a root flow in place of steps); revision 7 changes the derivation
    # flow's tasks (a connecting turn's verification, its correction rounds and its merge);
    # revision 8 renames the agents' tool of the code graph's evidence to `graph_evidence`, so a
    # conversation saved at revision 7 is not resumed against it; revision 9 adds the behavior pass,
    # a third declared step; revision 10 adds the verification and requirements passes; revision
    # 11 adds the views pass; revision 12 gates every turn of a derivation (each is asked, then
    # verified by MAGE with tasks of its own, then merged); revision 13 asks the agent whether it
    # is ready, as the run's first task, and holds a result to its rules before the port returns;
    # revision 14 runs every piece of work in a coding agent's session, whose request and result
    # the port reshaped (no grader, no count of model calls), so a run of 13 is not resumed;
    # revision 15 records a round's result with why the rules refused it, and sends a refused
    # round back with no verification of its own, so a run of 14 is not resumed;
    # revision 16 widens the agent port and `mage-work` MCP tools with `owed_items`,
    # `graph_context`, `call_slice`, and `evidence(section=...)`, so a run of 15 is not resumed;
    # revision 17 stops a part's rounds and the final checks' once a round ends as any earlier
    # one ended, so a run of 16 that went on would now stop, and is not resumed;
    # revision 18 switches to canonical packaged skills, removes `TurnRequest.skill_files` and
    # inline skill pasting, guarantees the writer and reviewer derivation floor, and adds opt-in
    # `acp_additional_dirs`, so a run of 17 is not resumed;
    # revision 19 wires `SessionObserver` into writer and reviewer sessions (sanitized
    # `acp_tool_calls`, `native_tool_calls`, `context_snapshots`) and persists `queue_wait_ms` on
    # piece records, so a run of 18 is not resumed; revision 20 deletes `second_look`, `outlines`,
    # `Refining`/`Refinement`, `"second-look"`, and compat re-exports, flips `review` default to
    # `"behavior-specification"`, and hardens MCP fatal source-drift handling, so a run of 19 is
    # not resumed; revision 21 lands Wave A §3.2-3.4 (compact TLC error summaries + raw log sink,
    # coordinate-normalized bounded multiset loop detection across R42 checks, and per-stage
    # writer effort routing), so a run of 20 is not resumed; revision 22 ships first-party
    # derivation skills, retired-path upgrade pruning, authoritative floor wording, Jinja2 stage
    # prompts, render-time `Turn.pointers`, and updated `specification` prompts, so a run of 21 is
    # not resumed; revision 23 completes Wave B (`--until` per-step resume, superset
    # `derive_waiting`, verified checkpoints, early `views`, and HTTP/MCP/dev-runner integration),
    # so a run of 22 is not resumed; revision 24 switches `ModelStore` to `SqliteModelStore`
    # (`current`, `published_for_run`, drops `latest`, `remove`, and `bookkeeping`), so a run of
    # 23 is not resumed; revision 25 adds part-scoped incremental derivation (`wf25`), so a run
    # of 24 is not resumed.
    assert WORKFLOW_REVISION == 25


def test_start_moves_queued_to_running() -> None:
    run = queued().start(at(1))

    assert run.status is RunStatus.RUNNING
    assert run.started_at == at(1)
    assert run.is_active


def test_step_progress_is_bounded_by_total() -> None:
    run = running().start_step("system", at(2)).report("system", 15, 10)

    step = run.step("system")
    assert (step.done, step.total) == (10, 10)


def test_progress_never_goes_backwards_within_a_step_execution() -> None:
    run = running().start_step("system", at(2)).report("system", 5, 10).report("system", 3, 10)

    assert run.step("system").done == 5


def test_a_restarted_step_execution_may_count_from_zero() -> None:
    run = (
        running()
        .start_step("system", at(2))
        .report("system", 5, 10)
        .start_step("system", at(3))
        .report("system", 0, 10)
    )

    step = run.step("system")
    assert (step.done, step.started_at) == (0, at(3))


def test_a_succeeded_step_starts_again_when_re_executed_after_a_crash() -> None:
    # The engine died after the step's work was recorded but before its runner saw it complete,
    # so the runner executes the step again.
    succeeded = (
        running().start_step("system", at(2)).report("system", 10, 10).finish_step("system", at(3))
    )

    again = succeeded.start_step("system", at(4))

    assert again.step("system") == RunStep(
        "system", StepStatus.RUNNING, None, None, at(4), None, None
    )


def test_a_finished_step_ignores_late_progress() -> None:
    finished = (
        running().start_step("system", at(2)).report("system", 4, 10).finish_step("system", at(3))
    )

    assert finished.report("system", 9, 10) == finished


def test_finishing_a_step_twice_keeps_the_first_outcome() -> None:
    finished = running().start_step("system", at(2)).finish_step("system", at(3))

    again = finished.finish_step("system", at(4), error=FAILURE)

    assert again == finished
    assert again.step("system").status is StepStatus.SUCCEEDED


def test_an_undeclared_step_is_refused() -> None:
    with pytest.raises(ValueError, match="declares no step 'list'"):
        running().start_step("list", at(2))


def test_a_step_cannot_start_before_its_run() -> None:
    with pytest.raises(ValueError, match="run_1"):
        queued().start_step("system", at(1))


def test_succeed_requires_every_step_succeeded() -> None:
    half_done = running().start_step("system", at(2)).finish_step("system", at(3))
    with pytest.raises(ValueError, match="structure"):
        half_done.succeed(at(4))

    almost_done = half_done.start_step("structure", at(4)).finish_step("structure", at(5))
    with pytest.raises(
        ValueError, match="behavior, verification, requirements, specification, verdicts, views"
    ):
        almost_done.succeed(at(6))

    done = almost_done
    for second, step in enumerate(
        ("behavior", "verification", "requirements", "specification", "verdicts", "views"),
        start=6,
    ):
        done = done.start_step(step, at(second)).finish_step(step, at(second))
    run = done.succeed(at(10))

    assert run.status is RunStatus.SUCCEEDED
    assert run.finished_at == at(10)
    assert run.is_terminal
    assert not run.is_active


def test_failed_step_skips_the_rest_and_fails_the_run() -> None:
    run = (
        running()
        .start_step("system", at(2))
        .finish_step("system", at(3), error=FAILURE)
        .fail(at(4), FAILURE)
    )

    assert run.status is RunStatus.FAILED
    assert (run.error, run.finished_at) == (FAILURE, at(4))
    assert statuses(run) == [StepStatus.FAILED, *[StepStatus.SKIPPED] * 7]
    system_step = run.step("system")
    assert (system_step.error, system_step.finished_at) == (FAILURE, at(3))


def test_failing_while_a_step_runs_fails_that_step() -> None:
    run = running().start_step("system", at(2)).fail(at(3), FAILURE)

    assert statuses(run) == [StepStatus.FAILED, *[StepStatus.SKIPPED] * 7]
    system_step = run.step("system")
    assert (system_step.error, system_step.finished_at) == (FAILURE, at(3))


def test_cancel_marks_the_running_step_cancelled_and_the_rest_skipped() -> None:
    run = running().start_step("system", at(2)).cancel(at(3))

    assert run.status is RunStatus.CANCELLED
    assert (run.error, run.finished_at) == (None, at(3))
    assert statuses(run) == [StepStatus.CANCELLED, *[StepStatus.SKIPPED] * 7]
    assert run.step("system").finished_at == at(3)


def test_interrupt_marks_the_running_step_interrupted() -> None:
    run = (
        running()
        .start_step("system", at(2))
        .finish_step("system", at(3))
        .start_step("structure", at(3))
        .interrupt(at(4), INTERRUPTION)
    )

    assert run.status is RunStatus.INTERRUPTED
    assert (run.error, run.finished_at) == (INTERRUPTION, at(4))
    assert statuses(run) == [
        StepStatus.SUCCEEDED,
        StepStatus.INTERRUPTED,
        *[StepStatus.SKIPPED] * 6,
    ]
    structure_step = run.step("structure")
    assert (structure_step.error, structure_step.finished_at) == (INTERRUPTION, at(4))


def test_a_queued_run_can_be_cancelled_before_it_starts() -> None:
    run = queued().cancel(at(1))

    assert run.status is RunStatus.CANCELLED
    assert (run.started_at, run.finished_at) == (None, at(1))
    assert statuses(run) == [StepStatus.SKIPPED] * 8


ENDINGS: dict[str, Callable[[Run], Run]] = {
    "succeeded": lambda run: (
        run.start_step("system", at(2))
        .finish_step("system", at(3))
        .start_step("structure", at(3))
        .finish_step("structure", at(4))
        .start_step("behavior", at(4))
        .finish_step("behavior", at(5))
        .start_step("verification", at(5))
        .finish_step("verification", at(6))
        .start_step("requirements", at(6))
        .finish_step("requirements", at(6))
        .start_step("specification", at(6))
        .finish_step("specification", at(6))
        .start_step("verdicts", at(6))
        .finish_step("verdicts", at(6))
        .start_step("views", at(6))
        .finish_step("views", at(6))
        .succeed(at(6))
    ),
    "failed": lambda run: run.start_step("system", at(2)).fail(at(3), FAILURE),
    "cancelled": lambda run: run.cancel(at(2)),
    "interrupted": lambda run: run.interrupt(at(2), INTERRUPTION),
}

TRANSITIONS: dict[str, Callable[[Run], Run]] = {
    "start": lambda run: run.start(at(9)),
    "start_step": lambda run: run.start_step("structure", at(9)),
    "report": lambda run: run.report("system", 1, 2),
    "finish_step": lambda run: run.finish_step("system", at(9), error=FAILURE),
    "succeed": lambda run: run.succeed(at(9)),
    "fail": lambda run: run.fail(at(9), FAILURE),
    "cancel": lambda run: run.cancel(at(9)),
    "interrupt": lambda run: run.interrupt(at(9), INTERRUPTION),
    "inherit_step": lambda run: run.inherit_step("system", at(9), seed_version="seed_1"),
}


@pytest.mark.parametrize("ending", ENDINGS)
@pytest.mark.parametrize("transition", TRANSITIONS)
def test_a_terminal_run_never_changes(ending: str, transition: str) -> None:
    terminal = ENDINGS[ending](running())
    assert terminal.is_terminal

    assert TRANSITIONS[transition](terminal) == terminal


def test_derive_request_defaults_and_validates_until() -> None:
    default = DeriveRequest()
    assert (
        default.until,
        default.include_views,
        default.no_resume,
        default.no_cache,
        default.scope,
        default.parts,
    ) == (
        "views",
        True,
        False,
        False,
        "full",
        (),
    )
    for step in DECLARED_STEPS["derive"]:
        assert DeriveRequest(until=step).until == step
    valid_scopes: tuple[DeriveScope, ...] = ("full", "drifted")
    for scope in valid_scopes:
        assert DeriveRequest(scope=scope).scope == scope

    for invalid in ("", "unknown", "views@structure", "list"):
        with pytest.raises(ValueError, match="derive step"):
            DeriveRequest(until=invalid)

    with pytest.raises(ValueError, match="derive scope"):
        DeriveRequest(scope="scoped")  # type: ignore[arg-type]


def test_planned_steps_for_covers_full_partial_and_views_modes() -> None:
    assert planned_steps_for("derive", DeriveRequest()) == DECLARED_STEPS["derive"]
    assert planned_steps_for("derive", DeriveRequest(until="views", include_views=False)) == (
        "system",
        "structure",
        "behavior",
        "verification",
        "requirements",
        "specification",
        "verdicts",
    )
    assert planned_steps_for("derive", DeriveRequest(until="system", include_views=False)) == (
        "system",
    )
    assert planned_steps_for("derive", DeriveRequest(until="system", include_views=True)) == (
        "system",
        "views@system",
    )
    assert planned_steps_for("derive", DeriveRequest(until="structure", include_views=True)) == (
        "system",
        "structure",
        "views@structure",
    )
    assert planned_steps_for("derive", DeriveRequest(until="verdicts", include_views=True)) == (
        "system",
        "structure",
        "behavior",
        "verification",
        "requirements",
        "specification",
        "verdicts",
        "views@verdicts",
    )


def test_run_new_with_request_declares_planned_steps_and_preserves_request() -> None:
    request = DeriveRequest(until="structure", include_views=True, no_resume=True, no_cache=True)
    run = Run.new("run_1", "repo_1", "derive", at(0), trigger="manual", request=request)

    assert run.request == request
    assert run.planned_steps == ("system", "structure", "views@structure")
    assert [step.name for step in run.steps] == ["system", "structure", "views@structure"]
    assert all(not step.inherited and step.seed_version is None for step in run.steps)

    started = run.start(at(1)).start_step("system", at(2)).finish_step("system", at(3))
    assert started.request == request
    assert started.planned_steps == ("system", "structure", "views@structure")


def test_inherit_step_marks_step_succeeded_with_seed_metadata() -> None:
    run = (
        Run.new(
            "run_1",
            "repo_1",
            "derive",
            at(0),
            trigger="manual",
            request=DeriveRequest(until="structure", include_views=False),
        )
        .start(at(1))
        .inherit_step("system", at(2), seed_version="ver_seed_1")
    )

    step = run.step("system")
    assert step == RunStep(
        "system",
        StepStatus.SUCCEEDED,
        None,
        None,
        at(2),
        at(2),
        None,
        inherited=True,
        seed_version="ver_seed_1",
    )


def test_inherit_step_validates_seed_version_and_run_state() -> None:
    with pytest.raises(ValueError, match="seed_version"):
        running().inherit_step("system", at(2), seed_version="")

    with pytest.raises(ValueError, match="run_1"):
        queued().inherit_step("system", at(1), seed_version="ver_1")

    partial = Run.new(
        "run_1",
        "repo_1",
        "derive",
        at(0),
        trigger="manual",
        request=DeriveRequest(until="system", include_views=False),
    ).start(at(1))
    with pytest.raises(ValueError, match="structure"):
        partial.inherit_step("structure", at(2), seed_version="ver_1")


def test_inherit_step_replay_is_idempotent_and_start_step_reopens_cleanly() -> None:
    first = running().inherit_step("system", at(2), seed_version="ver_1")

    replayed = first.inherit_step("system", at(5), seed_version="ver_2")
    assert replayed == first

    reopened = first.start_step("system", at(6))
    assert reopened.step("system") == RunStep(
        "system",
        StepStatus.RUNNING,
        None,
        None,
        at(6),
        None,
        None,
        inherited=False,
        seed_version=None,
    )


def test_other_step_transitions_preserve_earlier_inherited_step_metadata() -> None:
    progressed = (
        Run.new(
            "run_1",
            "repo_1",
            "derive",
            at(0),
            trigger="manual",
            request=DeriveRequest(until="structure", include_views=True),
        )
        .start(at(1))
        .inherit_step("system", at(2), seed_version="ver_1")
        .start_step("structure", at(3))
        .report("structure", 1, 2)
        .finish_step("structure", at(4))
    )

    assert progressed.step("system").inherited is True
    assert progressed.step("system").seed_version == "ver_1"
    assert progressed.step("structure").inherited is False
    assert progressed.step("structure").seed_version is None

    failed = progressed.start_step("views@structure", at(5)).fail(at(6), FAILURE)
    assert failed.step("system").status is StepStatus.SUCCEEDED
    assert failed.step("system").inherited is True
    assert failed.step("system").seed_version == "ver_1"


def test_succeed_accepts_inherited_steps_and_still_requires_every_planned_step() -> None:
    partial = (
        Run.new(
            "run_1",
            "repo_1",
            "derive",
            at(0),
            trigger="manual",
            request=DeriveRequest(until="structure", include_views=True),
        )
        .start(at(1))
        .inherit_step("system", at(2), seed_version="ver_1")
    )

    with pytest.raises(ValueError, match="structure, views@structure"):
        partial.succeed(at(3))

    after_structure = partial.start_step("structure", at(3)).finish_step("structure", at(4))
    with pytest.raises(ValueError, match="views@structure"):
        after_structure.succeed(at(5))

    done = (
        after_structure.start_step("views@structure", at(5))
        .finish_step("views@structure", at(6))
        .succeed(at(7))
    )
    assert done.status is RunStatus.SUCCEEDED
    assert done.step("system").inherited is True
    assert done.step("system").seed_version == "ver_1"
    assert done.step("structure").inherited is False

    with pytest.raises(ValueError, match="started"):
        queued().succeed(at(1))


def test_coalesce_derive_requests_takes_the_superset() -> None:
    earlier = DeriveRequest(until="structure", include_views=False, no_resume=False, no_cache=False)
    later = DeriveRequest(until="behavior", include_views=True, no_resume=False, no_cache=True)

    assert coalesce_derive_requests(earlier, later) == DeriveRequest(
        until="behavior", include_views=True, no_resume=False, no_cache=True
    )
    assert coalesce_derive_requests(
        DeriveRequest(until="verdicts", include_views=False, no_resume=True, no_cache=False),
        DeriveRequest(until="system", include_views=True, no_resume=False, no_cache=False),
    ) == DeriveRequest(until="verdicts", include_views=True, no_resume=True, no_cache=False)


def test_coalesce_derive_requests_handles_drifted_and_full_scopes() -> None:
    drifted_pay = DeriveRequest(scope="drifted", parts=("Shop::Payments", "Shop::Billing"))
    drifted_ord = DeriveRequest(
        scope="drifted", parts=("Shop::Orders", "Shop::Payments"), no_cache=True
    )
    drifted_empty = DeriveRequest(scope="drifted", parts=())
    full_partial = DeriveRequest(until="structure", include_views=False, scope="full")

    assert coalesce_derive_requests(drifted_pay, drifted_ord) == DeriveRequest(
        scope="drifted",
        parts=("Shop::Billing", "Shop::Orders", "Shop::Payments"),
        no_cache=True,
    )
    assert coalesce_derive_requests(drifted_empty, drifted_pay) == DeriveRequest(
        scope="drifted",
        parts=("Shop::Billing", "Shop::Payments"),
    )
    assert coalesce_derive_requests(drifted_pay, full_partial) == DeriveRequest(
        until="views",
        include_views=True,
        scope="full",
        parts=(),
    )
    assert coalesce_derive_requests(full_partial, drifted_pay) == DeriveRequest(
        until="views",
        include_views=True,
        scope="full",
        parts=(),
    )
