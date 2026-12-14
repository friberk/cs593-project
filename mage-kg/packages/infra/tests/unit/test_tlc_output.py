"""The TLC adapter's readers of SANY's and TLC's output, on outputs saved from the
`tla2tools.jar` that ships with `mage_infra` (TLC 2026.12.03.193208; `data/tlc/`, with the run
folders' paths replaced by `/work/<module>-1`). A TLC run's `tlc-<name>.txt` is its `-tool`
output, and `tlc-<name>.trace.json` the counterexample `-dumpTrace json` wrote beside it."""

from pathlib import Path

from mage_core.specs import SpecConfig, SpecOperator, SpecProblem, SpecRun, TraceStep
from mage_infra.specs.tlc import parse_tool, read_xml, sany_problems

DATA = Path(__file__).parent / "data" / "tlc"


def _saved(name: str) -> str:
    return (DATA / name).read_text(encoding="utf-8")


def test_a_semantic_error_gives_the_given_path_its_line_and_its_message() -> None:
    problems = sany_problems(_saved("sany-broken.txt"), {"Broken": "specs/Broken.tla"})

    assert problems == (SpecProblem("specs/Broken.tla", 7, "Unknown operator: `y'."),)


def test_a_parse_error_gives_the_line_where_the_parser_stopped() -> None:
    problems = sany_problems(_saved("sany-syntax.txt"), {"Syntax": "Syntax.tla"})

    assert [(p.path, p.line) for p in problems] == [("Syntax.tla", 3)]
    assert 'Was expecting "Expression or Instance"' in problems[0].message


def test_a_module_that_cannot_be_found_is_a_problem_of_the_module_that_extends_it() -> None:
    problems = sany_problems(_saved("sany-missing.txt"), {"Missing": "Missing.tla"})

    assert problems == (
        SpecProblem(
            "Missing.tla", 1, "Cannot find source file for module Nope imported in module Missing."
        ),
    )


def test_an_output_with_no_error_has_no_problems() -> None:
    clean = (
        "****** SANY2 Version 2.2\n\n"
        "Parsing file /work/A-1/A.tla\n"
        "Semantic processing of module A\n"
    )

    assert sany_problems(clean, {"A": "A.tla"}) == ()


def test_the_export_gives_only_the_modules_own_declarations() -> None:
    reading = read_xml(_saved("top.xml"), _saved("Top.tla"))

    assert reading.module == "Top"
    assert reading.extends == ("Naturals",)
    assert reading.constants == ()
    assert reading.variables == ("L_x", "y")
    # an instance's copies (`L!Step`, `L!+`) and a LET's definitions (`Twice`) are not its own
    assert [op.name for op in reading.operators] == ["LStep", "Other", "vars", "Keep"]


def test_a_primed_variable_is_a_write_and_unchanged_is_a_read() -> None:
    reading = read_xml(_saved("top.xml"), _saved("Top.tla"))

    operators = {op.name: op for op in reading.operators}
    assert operators["LStep"] == SpecOperator(
        "LStep", 1, 5, frozenset({"y"}), frozenset(), frozenset(), level=2
    )
    assert operators["Other"] == SpecOperator(
        "Other",
        0,
        6,
        frozenset({"y"}),
        frozenset({"y"}),
        frozenset(),
        level=2,
        flows=frozenset({("y", "y")}),  # y' = y + 1: the new value reads y
    )
    assert operators["Keep"].calls == frozenset({"vars"})
    assert operators["vars"].reads == frozenset({"L_x", "y"})


def _trace(name: str) -> str | None:
    saved = DATA / f"{name}.trace.json"
    return saved.read_text(encoding="utf-8") if saved.exists() else None


def _run(
    name: str, config: str = "", *, finished: bool = True, output: str | None = None
) -> SpecRun:
    return parse_tool(
        _saved(f"{name}.txt") if output is None else output,
        SpecConfig("base", config),
        {},
        finished=finished,
        trace=_trace(name),
    )


def test_a_broken_invariant_is_violated_with_its_trace_its_coverage_and_its_counts() -> None:
    run = _run("tlc-violated")

    assert (run.config, run.outcome, run.violated, run.kind) == (
        "base",
        "violated",
        "Small",
        "invariant",
    )
    assert run.trace == (
        TraceStep("Initial predicate", {"x": "0"}),
        TraceStep("Step", {"x": "1"}),
    )
    assert run.coverage == {"Step": 3}
    assert (run.states, run.distinct, run.depth) == (2, 2, 2)


def test_a_run_with_no_error_holds_and_an_action_never_taken_is_covered_zero_times() -> None:
    run = _run("tlc-holds")

    assert (run.outcome, run.violated, run.kind, run.trace) == ("holds", None, None, ())
    assert run.coverage == {"Go": 2, "Never": 0}
    assert (run.states, run.distinct, run.depth) == (3, 3, 3)


def test_a_run_stopped_at_its_deadline_is_incomplete_with_what_it_had_counted() -> None:
    run = _run("tlc-incomplete", finished=False)

    assert (run.outcome, run.violated, run.trace) == ("incomplete", None, ())
    assert run.states > 0
    assert run.distinct > 0
    assert run.depth > 0
    assert set(run.coverage) == {"Step", "Turn"}


def test_a_run_stopped_at_its_deadline_reads_no_trace_even_when_one_is_given() -> None:
    run = parse_tool(
        _saved("tlc-violated.txt"),
        SpecConfig("base", ""),
        {},
        finished=False,
        trace=_trace("tlc-violated"),
    )

    assert (run.outcome, run.violated, run.trace) == ("incomplete", None, ())


def test_a_module_tlc_cannot_parse_ends_in_error_with_the_parsers_problem() -> None:
    run = parse_tool(
        _saved("tlc-invalid.txt"),
        SpecConfig("base", ""),
        {"Broken": "specs/Broken.tla"},
        finished=True,
        trace=None,
    )

    assert run.outcome == "error"
    assert "specs/Broken.tla:7: Unknown operator: `y'." in run.message


def test_an_error_while_checking_ends_in_error_with_tlcs_words() -> None:
    run = _run("tlc-crash")

    assert (run.outcome, run.trace) == ("error", ())
    assert "Cannot cast tlc2.value.impl.StringValue" in run.message


def test_a_broken_action_property_is_violated_as_an_action_property() -> None:
    run = _run("tlc-action")

    assert (run.outcome, run.violated, run.kind) == ("violated", "Grows", "action property")
    assert [(step.action, step.state["x"]) for step in run.trace] == [
        ("Initial predicate", "0"),
        ("Up", "1"),
        ("Up", "2"),
        ("Wrap", "0"),
    ]


def test_a_behaviour_that_ends_by_stuttering_ends_with_a_stuttering_step_in_its_last_state() -> (
    None
):
    run = _run("tlc-temporal", "SPECIFICATION Spec\nPROPERTIES Other Reaches\n")

    assert [(step.action, dict(step.state)) for step in run.trace] == [
        ("Initial predicate", {"x": "0"}),
        ("Next", {"x": "1"}),
        ("Next", {"x": "2"}),
        ("Stuttering", {"x": "2"}),
    ]


def test_a_behaviour_that_stutters_from_its_first_state_is_it_and_a_stuttering_step() -> None:
    run = _run("tlc-spin", "SPECIFICATION Spec\nPROPERTY Reaches\n")

    assert run.trace == (
        TraceStep("Initial predicate", {"x": "0"}),
        TraceStep("Stuttering", {"x": "0"}),
    )


def test_a_trace_that_ends_in_a_loop_ends_with_the_step_back_and_the_earlier_states_values() -> (
    None
):
    run = _run("tlc-loop", "SPECIFICATION Spec\nPROPERTY Reaches\n")

    assert [(step.action, dict(step.state)) for step in run.trace] == [
        ("Initial predicate", {"x": "0"}),
        ("Flip", {"x": "1"}),
        ("Flip", {"x": "0"}),
    ]


def test_an_initial_state_that_breaks_an_invariant_is_a_trace_of_one_state() -> None:
    run = _run("tlc-initial")

    assert (run.outcome, run.violated, run.kind) == ("violated", "Pos", "invariant")
    assert run.trace == (TraceStep("Initial predicate", {"x": "0", "y": '"a"'}),)
    assert run.depth == 1


def test_each_value_is_tlcs_json_of_it_as_compact_text() -> None:
    run = _run("tlc-values")

    taken = run.trace[1]
    assert taken.action == "Take"
    assert {name: taken.state[name] for name in ("ch", "got", "txt", "mv", "strset", "fnset")} == {
        "ch": '[{"req":"a1","val":"a long string value to wrap the line maybe","other":[1,2,3]}]',
        "got": '{"a1":1,"a2":0}',
        "txt": '"say \\"hi\\"\\n"',
        "mv": '"a1"',  # a model value reads as a string
        "strset": '["r1","r2"]',  # a set reads as a sequence
        "fnset": '{"2":2,"3":3}',
    }


def test_a_step_of_an_action_with_a_parameter_is_named_by_the_action_alone() -> None:
    run = _run("tlc-billing")

    assert (run.outcome, run.violated) == ("violated", "InvoiceNumbersUnique")
    assert [step.action for step in run.trace[:4]] == [
        "Initial predicate",
        "Env_invoices_amount",
        "IssueInvoice_takeRequest",
        "IssueInvoice_Load",
    ]
    assert run.trace[-1].state["invoices"] == '[["r1",2],["r2",2]]'


def test_a_broken_temporal_property_is_the_one_tlc_names_not_every_one_the_cfg_lists() -> None:
    run = _run("tlc-temporal", "SPECIFICATION Spec\nPROPERTIES Other Reaches\n")

    assert (run.outcome, run.violated, run.kind) == ("violated", "Reaches", "temporal property")


def test_two_broken_temporal_properties_are_both_named_as_tlc_names_them() -> None:
    run = _run("tlc-two-temporal", "SPECIFICATION Spec\nPROPERTIES Reaches Also\n")

    assert (run.outcome, run.violated, run.kind) == (
        "violated",
        "Reaches, Also",
        "temporal property",
    )


def test_three_broken_temporal_properties_are_named_in_tlcs_order() -> None:
    said = _saved("tlc-two-temporal.txt").replace(
        "Temporal properties Reaches and Also were violated.",
        "Temporal properties Reaches, Also, and Third were violated.",
    )

    run = _run("tlc-two-temporal", "SPECIFICATION Spec\nPROPERTIES Other\n", output=said)

    assert run.violated == "Reaches, Also, Third"


def test_temporal_properties_tlc_does_not_name_are_the_ones_the_configuration_lists() -> None:
    said = _saved("tlc-two-temporal.txt").replace(
        "Temporal properties Reaches and Also were violated.",
        "Temporal properties were violated.",
    )

    run = _run("tlc-two-temporal", "SPECIFICATION Spec\nPROPERTIES Reaches Also\n", output=said)

    assert (run.outcome, run.violated) == ("violated", "Reaches, Also")


def test_a_violated_run_that_left_no_trace_file_is_an_error_that_says_so() -> None:
    run = parse_tool(
        _saved("tlc-violated.txt"), SpecConfig("base", ""), {}, finished=True, trace=None
    )

    assert (run.outcome, run.violated, run.kind, run.trace) == ("error", None, None, ())
    assert "Invariant Small is violated." in run.message
    assert "no whole counterexample" in run.message


def test_a_violated_run_whose_trace_file_was_cut_short_is_an_error_that_says_so() -> None:
    whole = _trace("tlc-violated")
    assert whole is not None

    run = parse_tool(
        _saved("tlc-violated.txt"),
        SpecConfig("base", ""),
        {},
        finished=True,
        trace=whole[: len(whole) // 2],
    )

    assert (run.outcome, run.trace) == ("error", ())
    assert "no whole counterexample" in run.message


def test_parse_tool_preserves_error_trace_from_tool_messages_while_keeping_trace_empty() -> None:
    run = parse_tool(
        _saved("tlc-crash.txt"),
        SpecConfig("base", ""),
        {},
        finished=True,
        trace=None,
    )

    assert (run.outcome, run.trace) == ("error", ())
    assert run.error_trace == (TraceStep("Initial predicate", {"x": "0"}),)


def test_parse_tool_preserves_stuttering_and_loop_steps_in_error_trace_without_trace_file() -> None:
    spin_run = parse_tool(
        _saved("tlc-spin.txt"),
        SpecConfig("base", "SPECIFICATION Spec\nPROPERTY Reaches\n"),
        {},
        finished=True,
        trace=None,
    )
    assert spin_run.outcome == "error"
    assert spin_run.trace == ()
    assert spin_run.error_trace == (
        TraceStep("Initial predicate", {"x": "0"}),
        TraceStep("Stuttering", {"x": "0"}),
    )

    loop_run = parse_tool(
        _saved("tlc-loop.txt"),
        SpecConfig("base", "SPECIFICATION Spec\nPROPERTY Reaches\n"),
        {},
        finished=True,
        trace=None,
    )
    assert loop_run.outcome == "error"
    assert loop_run.trace == ()
    assert loop_run.error_trace == (
        TraceStep("Initial predicate", {"x": "0"}),
        TraceStep("Flip", {"x": "1"}),
        TraceStep("Flip", {"x": "0"}),
    )
