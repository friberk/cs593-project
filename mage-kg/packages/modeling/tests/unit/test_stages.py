import re
from pathlib import PurePosixPath

import pytest
from mage_core.runfiles import Crossing, PairRelations, RelationExample
from mage_core.runs import DECLARED_STEPS
from mage_modeling.evidence import (
    BOUNDARY_TITLE,
    FOLDERS_TITLE,
    NEEDED_TITLE,
    NO_PART,
    PIECES_TITLE,
    render_boundary,
    render_folders,
    render_pieces,
    titled,
)
from mage_modeling.recipe import PartRef, Pass, Turn, TurnFacts, check_recipe
from mage_modeling.scaffolds.pieces import pieces_scaffold
from mage_modeling.scaffolds.ports import ports_refusal, ports_scaffold
from mage_modeling.scaffolds.system import system_scaffold
from mage_modeling.stages import BEHAVIOR, RECIPE, STAGES, STRUCTURE, SYSTEM
from mage_modeling.stages.common import instructions
from mage_modeling.stages.requirements import REQUIREMENTS
from mage_modeling.stages.results import (
    Again,
    BehaviorResult,
    ConnectResult,
    CutResult,
    RequirementsResult,
    SystemResult,
    VerificationResult,
)
from mage_modeling.stages.verification import VERIFICATION
from mage_modeling.stages.views import VIEWS
from mage_modeling.views import views_documents
from pydantic import BaseModel

NAMELESS_ROOT = PartRef("", "", True)
BOOKSHOP = PartRef("Bookshop", "Bookshop.sysml", True)
PAYMENTS = PartRef("Bookshop/Payments", "Bookshop/Payments.sysml", False)
GATEWAY = PartRef("Bookshop/Payments/Gateway", "Bookshop/Payments/Gateway.sysml", False)


def _turn(turn: Turn | None) -> Turn:
    assert turn is not None
    return turn


def _may_write(patterns: tuple[str, ...], path: str) -> bool:
    return any(PurePosixPath(path).full_match(pattern) for pattern in patterns)


def test_the_recipe_is_valid_and_its_passes_are_the_run_records_steps():
    check_recipe(RECIPE, STAGES, skills=frozenset({"mage-spec-generation", "mage-code-analysis"}))
    assert tuple(p.name for p in RECIPE.passes) == DECLARED_STEPS["derive"]


def test_the_system_pass_runs_at_the_root_and_the_structure_pass_on_every_part():
    assert [(p.stages, p.scope) for p in RECIPE.passes[:2]] == [
        (("system",), "root"),
        (("structure",), "every part"),
    ]


def test_the_behavior_pass_runs_on_every_part_all_at_once():
    assert RECIPE.passes[2] == Pass(
        "behavior", ("behavior",), "every part", order="all at once", share_conversation=False
    )


def test_the_verification_pass_runs_on_every_part_then_the_requirements_pass_at_the_root():
    assert RECIPE.passes[3:5] == (
        Pass(
            "verification",
            ("verification",),
            "every part",
            order="all at once",
            share_conversation=False,
        ),
        Pass("requirements", ("requirements",), "root", share_conversation=False),
    )
    assert STAGES["verification"] is VERIFICATION
    assert STAGES["requirements"] is REQUIREMENTS


def test_the_recipe_ends_with_the_views_pass_computed_at_the_root():
    assert len(RECIPE.passes) == 8
    assert RECIPE.passes[-1] == Pass("views", ("views",), "root")
    assert STAGES["views"] is VIEWS
    assert (VIEWS.name, VIEWS.needs, VIEWS.gives) == (
        "views",
        frozenset({"parts"}),
        frozenset({"views"}),
    )
    assert (VIEWS.before, VIEWS.after, VIEWS.compute) == (None, None, views_documents)


def test_each_stage_is_found_by_its_own_name():
    assert {name: stage.name for name, stage in STAGES.items()} == {
        "system": "system",
        "structure": "structure",
        "behavior": "behavior",
        "verification": "verification",
        "requirements": "requirements",
        "specification": "specification",
        "verdicts": "verdicts",
        "views": "views",
    }


def test_the_system_gives_the_parts_and_the_structure_needs_them():
    assert (SYSTEM.needs, SYSTEM.gives) == (frozenset(), frozenset({"parts"}))
    assert (STRUCTURE.needs, STRUCTURE.gives) == (frozenset({"parts"}), frozenset({"structure"}))


def test_the_system_has_one_turn_and_the_structure_a_turn_before_and_after_the_pieces():
    assert SYSTEM.before is not None
    assert SYSTEM.after is None
    assert STRUCTURE.before is not None
    assert STRUCTURE.after is not None


def test_a_connecting_a_verification_a_requirements_and_a_specification_turn_run_only_with_work():
    turns = [
        (name, kind, turn.runs_when)
        for name, stage in STAGES.items()
        for kind, turn in (("before", stage.before), ("after", stage.after))
        if turn is not None and turn.runs_when != "always"
    ]
    assert turns == [
        ("structure", "after", "the part has pieces"),
        ("verification", "after", "the part has test files"),
        ("requirements", "after", "the model has ways in or documents"),
        ("specification", "after", "MAGE generates a module"),
    ]


def test_the_cutting_turn_has_the_pieces_scaffold_and_tells_the_agent_code_writes_the_usages():
    cut = _turn(STRUCTURE.before)

    assert cut.scaffolds == (pieces_scaffold, ports_scaffold)
    assert "MAGE writes your part def's usage of it" in cut.instructions
    assert "your part def uses it as a part" not in cut.instructions


def test_the_cutting_turn_refuses_a_crossing_statement_whose_definition_cannot_be_right():
    assert _turn(STRUCTURE.before).refusals == (ports_refusal,)


def test_the_cutting_instructions_leave_the_ports_usage_to_code_where_a_statement_names_it():
    text = " ".join(_turn(STRUCTURE.before).instructions.split())
    assert "answer the crossing with that port definition: MAGE writes your port" in text
    assert "type your own port by that port definition" not in text
    assert "and your answer names it: MAGE writes the usage on your part def" in text
    assert "typed by it on your part def" not in text


def test_the_cutting_rubric_leaves_the_ports_role_to_code():
    rubric = " ".join(_turn(STRUCTURE.before).rubric.split())
    assert "Its role matches the crossing" not in rubric
    assert "typed by the other's port definition, conjugated" not in rubric


def test_each_turn_answers_with_its_own_result_type():
    assert _turn(SYSTEM.before).result_type is SystemResult
    assert _turn(STRUCTURE.before).result_type is CutResult
    assert _turn(STRUCTURE.after).result_type is ConnectResult


def test_the_system_turn_may_write_the_systems_file_and_one_file_per_main_part():
    assert _turn(SYSTEM.before).writable(NAMELESS_ROOT) == ("/*.sysml", "/*/*.sysml")


def test_the_system_turn_may_not_write_a_file_below_a_main_part():
    writable = _turn(SYSTEM.before).writable(NAMELESS_ROOT)
    assert _may_write(writable, "/Bookshop.sysml")
    assert _may_write(writable, "/Bookshop/Payments.sysml")
    assert not _may_write(writable, "/Bookshop/Payments/Gateway.sysml")


def test_the_system_turn_leaves_the_parts_tree_and_the_context_to_code():
    turn = _turn(SYSTEM.before)

    assert turn.scaffolds == (system_scaffold,)
    assert "MAGE writes the parts tree after your work" in turn.instructions
    assert "MAGE writes `part def <System>Context`" in turn.instructions
    assert "MAGE writes the parts tree and the context's definition" in turn.rubric


def test_the_system_rubric_leaves_the_structure_only_rule_to_the_checks():
    rubric = _turn(SYSTEM.before).rubric
    assert "The files model structure only" not in rubric


def test_a_cutting_turn_may_write_its_own_file_and_new_files_for_its_pieces():
    assert _turn(STRUCTURE.before).writable(PAYMENTS) == (
        "/Bookshop/Payments.sysml",
        "/Bookshop/Payments/*.sysml",
    )


def test_a_nested_piece_cuts_into_files_under_its_own_path():
    assert _turn(STRUCTURE.before).writable(GATEWAY) == (
        "/Bookshop/Payments/Gateway.sysml",
        "/Bookshop/Payments/Gateway/*.sysml",
    )


@pytest.mark.parametrize("part", [BOOKSHOP, PAYMENTS, GATEWAY])
def test_a_cutting_turn_may_write_its_pieces_files_but_not_their_pieces_files(part: PartRef):
    writable = _turn(STRUCTURE.before).writable(part)
    assert _may_write(writable, f"/{part.file}")
    assert _may_write(writable, f"/{part.path}/Piece.sysml")
    assert not _may_write(writable, f"/{part.path}/Piece/Inner.sysml")
    assert not _may_write(writable, "/Mage.sysml")


@pytest.mark.parametrize("part", [BOOKSHOP, PAYMENTS, GATEWAY])
def test_a_connecting_turn_may_write_only_its_own_file(part: PartRef):
    assert _turn(STRUCTURE.after).writable(part) == (f"/{part.file}",)


@pytest.mark.parametrize(
    ("result_type", "fields"),
    [
        (SystemResult, ["summary"]),
        (CutResult, ["summary"]),
        (ConnectResult, ["summary", "again"]),
        (BehaviorResult, ["summary", "again", "requests", "declined"]),
        (VerificationResult, ["summary"]),
        (RequirementsResult, ["summary", "satisfies", "verifies"]),
    ],
)
def test_every_result_type_starts_with_its_summary(result_type: type[BaseModel], fields: list[str]):
    assert list(result_type.model_fields) == fields


def test_a_piece_to_do_again_carries_its_instruction():
    assert list(Again.model_fields) == ["piece", "instruction"]


def test_a_result_reads_back_from_what_the_agent_answered():
    answer = {"summary": "Cut Payments into a gateway and its refunds."}
    assert CutResult.model_validate(answer).model_dump() == answer


@pytest.mark.parametrize(
    ("result_type", "removed"),
    [
        (SystemResult, ("system", "pieces")),
        (CutResult, ("pieces",)),
        (BehaviorResult, ("added",)),
        (VerificationResult, ("cases",)),
        (RequirementsResult, ("use_cases", "requirements")),
    ],
)
def test_a_result_with_a_field_the_model_already_says_is_refused(
    result_type: type[BaseModel], removed: tuple[str, ...]
):
    answer: dict[str, object] = {
        name: "s" if name == "summary" else [] for name in result_type.model_fields
    }
    result_type.model_validate(answer)
    for field in removed:
        with pytest.raises(ValueError, match="Extra inputs are not permitted"):
            result_type.model_validate({**answer, field: []})


@pytest.mark.parametrize(
    "result_type",
    [
        SystemResult,
        CutResult,
        ConnectResult,
        BehaviorResult,
        VerificationResult,
        RequirementsResult,
    ],
)
def test_the_schema_the_agent_is_sent_lists_only_the_fields_of_its_type(
    result_type: type[BaseModel],
):
    schema = result_type.model_json_schema()
    assert list(schema["properties"]) == list(result_type.model_fields)
    assert schema["additionalProperties"] is False


@pytest.mark.parametrize(
    "result_type",
    [
        SystemResult,
        CutResult,
        ConnectResult,
        BehaviorResult,
        VerificationResult,
        RequirementsResult,
        Again,
    ],
)
def test_every_field_is_described_for_the_agent(result_type: type[BaseModel]):
    assert all(field.description for field in result_type.model_fields.values())


PAYMENTS_FACTS = TurnFacts(
    ("services/payments/api.py", "services/payments/refunds.py"),
    ("Bookshop.sysml", "Bookshop/Billing.sysml", "Bookshop/Payments.sysml", "Mage.sysml"),
    (),
)
ALL_TURNS = [
    pytest.param(_turn(SYSTEM.before), NAMELESS_ROOT, id="system"),
    pytest.param(_turn(STRUCTURE.before), PAYMENTS, id="structure.before"),
    pytest.param(_turn(STRUCTURE.after), PAYMENTS, id="structure.after"),
    pytest.param(_turn(BEHAVIOR.after), PAYMENTS, id="behavior"),
]


def test_the_first_message_omits_code_files_dump_and_lists_model_files():
    from mage_modeling.stages import common as stages_common

    assert not hasattr(stages_common, "code_files")
    text = _turn(STRUCTURE.before).message(
        PAYMENTS, TurnFacts(("services/payments/api.py",), ("Bookshop.sysml",), ()), ""
    )
    assert "services/payments/api.py" not in text
    assert "Bookshop.sysml" in text


@pytest.mark.parametrize(("turn", "part"), ALL_TURNS)
def test_every_message_omits_code_files_and_lists_each_model_file(turn: Turn, part: PartRef):
    text = turn.message(part, PAYMENTS_FACTS, "")
    assert all(path not in text for path in PAYMENTS_FACTS.code_files)
    assert all(f"- /{path}\n" in text for path in PAYMENTS_FACTS.model_files)


def test_the_message_lists_the_notes_files_after_the_model_files():
    facts = TurnFacts(
        ("services/payments/api.py",), ("Bookshop.sysml",), (), notes_files=("AGENTS.md", "a/b.md")
    )
    text = _turn(STRUCTURE.before).message(PAYMENTS, facts, "")
    notes = "The notes files agents have written, by name:\n- AGENTS.md\n- a/b.md\n"
    assert notes in text
    assert text.index("The model files in your working folder:") < text.index(notes)


@pytest.mark.parametrize(("turn", "part"), ALL_TURNS)
def test_an_instruction_is_put_first_in_the_message(turn: Turn, part: PartRef):
    instruction = "Bookshop.sysml: 1 problem: not-covered services/payments/refunds.py"
    assert turn.message(part, PAYMENTS_FACTS, instruction).startswith(instruction + "\n\n")


@pytest.mark.parametrize(("turn", "part"), ALL_TURNS)
def test_without_an_instruction_the_message_starts_with_the_task(turn: Turn, part: PartRef):
    text = turn.message(part, PAYMENTS_FACTS, "")
    assert text.split(" ", 1)[0] in {"Write", "Model", "Connect"}


def test_the_cutting_message_names_the_parts_file_its_definition_and_where_pieces_go():
    text = _turn(STRUCTURE.before).message(PAYMENTS, PAYMENTS_FACTS, "")
    assert "`/Bookshop/Payments.sysml`" in text
    assert "`Payments::Payments`" in text
    assert "`/Bookshop/Payments/<Piece>.sysml`" in text


def test_a_part_with_no_code_file_of_its_own_says_so():
    text = _turn(STRUCTURE.before).message(PAYMENTS, TurnFacts((), ("Bookshop.sysml",), ()), "")
    assert "- none\n" in text


def test_the_connecting_message_names_the_pieces_with_agents_of_their_own():
    facts = TurnFacts((), ("Bookshop/Payments/Gateway.sysml",), ("Gateway", "Refunds"))
    text = _turn(STRUCTURE.after).message(PAYMENTS, facts, "")
    assert "- Gateway\n" in text
    assert "- Refunds\n" in text
    assert "`/Bookshop/Payments/`" in text


def test_only_the_systems_connecting_message_hands_it_the_outside():
    after = _turn(STRUCTURE.after)
    assert "context package" in after.message(BOOKSHOP, PAYMENTS_FACTS, "")
    assert "context package" not in after.message(PAYMENTS, PAYMENTS_FACTS, "")


TURNS = [
    pytest.param(_turn(SYSTEM.before), id="system"),
    pytest.param(_turn(STRUCTURE.before), id="structure.before"),
    pytest.param(_turn(STRUCTURE.after), id="structure.after"),
    pytest.param(_turn(BEHAVIOR.after), id="behavior"),
]


@pytest.mark.parametrize("turn", TURNS)
def test_every_turn_says_the_exact_checks_look_at_where_each_model_file_lies(turn: Turn):
    assert "that every model file lies where the model keeps it" in turn.instructions


@pytest.mark.parametrize("turn", TURNS)
def test_every_rubric_tells_the_review_to_read_files_and_does_not_ask_for_the_exact_checks(
    turn: Turn,
):
    assert "MAGE's exact checks report 0 problems" not in turn.rubric
    assert "`run_exact_checks`" not in turn.rubric
    assert "or with `read`" in turn.rubric
    assert "never as its summary describes them" in turn.rubric


@pytest.mark.parametrize("turn", TURNS)
def test_every_rubric_judges_that_each_doc_states_a_responsibility(turn: Turn):
    assert "`doc` states a responsibility" in turn.rubric


@pytest.mark.parametrize("turn", [_turn(SYSTEM.before), _turn(STRUCTURE.before)])
def test_the_modelling_rubrics_judge_that_the_parts_follow_the_design(turn: Turn):
    assert "reflect the design of the code, not merely its folders" in turn.rubric


@pytest.mark.parametrize("turn", TURNS)
def test_the_instructions_carry_the_rules_the_runs_taught(turn: Turn):
    for rule in ("glob pattern", "qualified name", 'never "component"', "`check` runs"):
        assert rule in turn.instructions


@pytest.mark.parametrize("turn", TURNS)
def test_the_instructions_carry_every_shared_rule(turn: Turn):
    for rule in (
        "SysML v2 as OpenSysML accepts it",
        "Nothing outside SysML",
        '`@Mage::Realization { path = "<glob pattern>"; }`',
        '`@Mage::Unassigned { path = "<glob pattern>"; }`',
        "`folder/**`",
        "has a `doc`",
        "Never import another part's package with a wildcard",
        "Edit only your own files",
        "The code graph's evidence shows how the code hangs together",
        "only facts you verified",
        "Do not paste your files",
    ):
        assert rule in turn.instructions


@pytest.mark.parametrize("turn", [_turn(STRUCTURE.before), _turn(STRUCTURE.after)])
def test_the_structure_graders_do_not_hold_the_ids_mage_added_against_the_agent(turn: Turn):
    assert "no ids" not in turn.rubric


@pytest.mark.parametrize("turn", TURNS)
def test_the_instructions_keep_the_ids_mage_added(turn: Turn):
    assert "Keep every id annotation already in a file exactly as it is" in turn.instructions


@pytest.mark.parametrize("turn", TURNS)
def test_the_word_component_appears_only_in_the_rule_against_it(turn: Turn):
    for text in (turn.instructions, turn.rubric):
        assert text.count("component") == text.count('never "component"')


@pytest.mark.parametrize("turn", TURNS)
def test_no_text_points_at_lines_within_a_file(turn: Turn):
    texts = (turn.instructions, turn.rubric, turn.message(PAYMENTS, PAYMENTS_FACTS, ""))
    for text in texts:
        for word in ("startLine", "endLine", "line number", "line range", "lines)"):
            assert word not in text


@pytest.mark.parametrize("turn", TURNS)
def test_each_paragraph_reaches_the_agent_as_one_line(turn: Turn):
    for text in (turn.instructions, turn.rubric):
        assert " \\" not in text
        assert not any(line.endswith(" ") for line in text.splitlines())


def test_the_system_turn_writes_the_system_the_outside_and_the_main_parts():
    text = _turn(SYSTEM.before).instructions
    for rule in (
        "`/<System>.sysml`",
        "`/<System>/<Part>.sysml`",
        "context package",
        "black-box",
        "empty package",
        "Parts follow the design, not merely the folders",
        "Your notes file is `AGENTS.md`",
    ):
        assert rule in text


def test_the_cutting_turn_says_how_to_cut_and_when_a_piece_gets_its_own_agent():
    text = _turn(STRUCTURE.before).instructions
    for rule in (
        "directed features",
        "conjugated",
        "`enum def`",
        "modelled in place",
        "`/<part path>/<Piece>.sysml`",
        "strictly fewer code files than your part",
        "`bind`",
        "`dependency`",
        "lowest part that uses it",
    ):
        assert rule in text


def test_the_connecting_turn_connects_the_pieces_and_never_edits_their_files():
    text = _turn(STRUCTURE.after).instructions
    for rule in (
        "interfaces and connections",
        "by the provider's port definition, conjugated",
        "`again`",
        "Never edit a piece's file",
    ):
        assert rule in text


def test_the_connecting_instructions_say_where_the_pieces_ports_are_listed():
    text = " ".join(_turn(STRUCTURE.after).instructions.split())
    assert (
        "Your pieces' ports are listed in your message under \"How the code graph "
        "relates your pieces:\", each with the definition that types it; read a piece's file "
        "for what that list does not show."
    ) in text
    assert "Read your pieces' finished files first" not in text


def test_the_connecting_instructions_write_a_connection_only_between_ports_that_exist():
    text = _turn(STRUCTURE.after).instructions
    assert "only between ports that exist in the files in your working folder" in text
    assert "must pass the checks `submit` runs" in text


def test_the_connecting_instructions_leave_out_a_connection_whose_port_a_piece_lacks():
    text = _turn(STRUCTURE.after).instructions
    assert "leave that connection out for now" in text
    assert (
        "name the piece in `again`, with the port it must add (its name, its port definition, "
        "conjugated or not) and what it is for"
    ) in text
    assert "write the connection then" in text


def test_the_connecting_instructions_name_only_the_parts_own_pieces_in_again():
    text = _turn(STRUCTURE.after).instructions
    assert (
        "`again` names only your part's own pieces, the ones your message lists under "
        '"The pieces with agents of their own"'
    ) in text
    assert "name the own piece that holds it, and say in the instruction where the fault is" in text


def test_the_connecting_rubric_leaves_out_a_connection_to_a_port_no_file_has():
    rubric = _turn(STRUCTURE.after).rubric
    assert "a port that no file has is left out of the agent's file, never written" in rubric


def test_the_connecting_rubric_asks_for_no_name_in_again_that_is_not_an_own_piece():
    rubric = _turn(STRUCTURE.after).rubric
    assert (
        "Each name in `again` is one of the part's own pieces, the ones the message "
        'lists under "The pieces with agents of their own"'
    ) in rubric
    assert "you never ask for a name that is not one of them" in rubric


def test_the_connecting_rubric_leaves_the_port_typing_of_a_wrong_file_to_the_checks():
    rubric = _turn(STRUCTURE.after).rubric
    sentence = "is typed by the provider's port definition, conjugated; where a piece's own file"
    assert sentence not in rubric


@pytest.mark.parametrize("turn", TURNS)
def test_the_instructions_say_every_import_is_written_with_a_visibility(turn: Turn):
    for rule in ("`private import`", "visibility", "`public`, `private` or `protected`"):
        assert rule in turn.instructions


@pytest.mark.parametrize("turn", TURNS)
def test_the_instructions_say_every_import_is_private_and_the_checks_refuse_any_other(turn: Turn):
    assert "Use `private import` for every import" in turn.instructions
    assert "unless the imported name" not in turn.instructions


@pytest.mark.parametrize("turn", TURNS)
def test_the_instructions_say_an_import_goes_inside_the_files_package(turn: Turn):
    assert "inside the file's package, never at the file's top" in turn.instructions


@pytest.mark.parametrize("turn", [_turn(STRUCTURE.before), _turn(STRUCTURE.after)])
def test_the_instructions_say_a_connection_is_given_a_name_so_that_it_gets_an_id(turn: Turn):
    assert "connection <name> connect <a> to <b>;" in turn.instructions
    assert "gets no id from MAGE" in turn.instructions
    assert "a named interface usage (`interface <name> : <InterfaceDef> connect <a> to <b>;`)" in (
        turn.instructions
    )


@pytest.mark.parametrize("turn", TURNS)
def test_no_example_writes_a_connection_without_a_name(turn: Turn):
    for text in (turn.instructions, turn.rubric, turn.message(BOOKSHOP, PAYMENTS_FACTS, "")):
        assert "`connect " not in text


def test_the_connecting_message_for_the_system_asks_for_named_connections_to_the_outside():
    message = _turn(STRUCTURE.after).message(BOOKSHOP, PAYMENTS_FACTS, "")
    assert "give each connection a name" in message


def test_the_connecting_rubric_leaves_the_name_of_a_connection_to_the_checks():
    rubric = _turn(STRUCTURE.after).rubric
    assert "Each `connection` and `interface` usage has a name" not in rubric


def test_the_connecting_rubric_leaves_the_ends_of_a_connection_to_the_checks():
    rubric = _turn(STRUCTURE.after).rubric
    assert "Each connection joins a port that uses to the port that offers" not in rubric


@pytest.mark.parametrize("turn", TURNS)
def test_the_forbidden_wildcard_import_example_has_its_visibility(turn: Turn):
    assert "(`private import Payments::*;`)" in turn.instructions


EVERY_TURN = [
    pytest.param(turn, id=f"{stage.name}.{kind}")
    for stage in STAGES.values()
    for kind, turn in (("before", stage.before), ("after", stage.after))
    if turn is not None
]
MODEL_TURNS = [
    pytest.param(turn, id=f"{stage.name}.{kind}")
    for stage in STAGES.values()
    if stage.name != "specification"
    for kind, turn in (("before", stage.before), ("after", stage.after))
    if turn is not None
]
"""The turns that write the SysML model; the specification turn writes TLA+ only."""


@pytest.mark.parametrize("turn", EVERY_TURN)
def test_every_grader_holds_the_agent_only_to_the_files_it_may_write_in_this_turn(turn: Turn):
    for rule in (
        "Hold the agent only to the files it may write in this piece of work",
        "(a piece with an agent of its own, a sibling, the part above)",
        "never ask for a change in it",
        "never hold its content against the agent",
    ):
        assert turn.rubric.count(rule) == 1


@pytest.mark.parametrize("turn", EVERY_TURN)
def test_every_grader_refuses_only_for_what_the_turns_agent_can_change(turn: Turn):
    for rule in (
        "Nor can it change what an earlier pass published, where this piece of work keeps it",
        "nor what MAGE writes: the ids, what it writes after the work, and the modules it "
        "generates",
        "A fault you find in what the agent cannot change is no reason for `needs_revision`: say "
        "it as a remark, an observation, and judge the work on what the agent could do",
        "whether its summary says such a fault, or how, is no reason for `needs_revision` either",
    ):
        assert turn.rubric.count(rule) == 1
    assert "a criterion is met when the agent's result asks for the change" not in turn.rubric


@pytest.mark.parametrize("turn", MODEL_TURNS)
def test_every_worker_says_a_fault_in_what_it_cannot_change_and_does_not_try_to_change_it(
    turn: Turn,
):
    assert (
        "A fault you find in what you cannot change (a file another agent owns, what an earlier "
        "pass published where this piece of work keeps it, what MAGE writes) goes in your result: "
        "in `again` or `requests` where this text says so, and otherwise in your summary, "
        "plainly, with the file and the reason. Never try to change it."
    ) in turn.instructions


def test_the_cutting_rubric_counts_a_piece_file_as_the_agents_only_when_this_turn_created_it():
    rubric = _turn(STRUCTURE.before).rubric
    assert "each piece file this piece of work created directly under its part's folder" in rubric
    assert (
        "A piece file that was already there when the work began, one the message lists "
        "among the model files, belongs to that piece's agent."
    ) in rubric


def test_the_cutting_rubric_judges_docs_ports_and_new_pieces_only_in_the_agents_files():
    rubric = _turn(STRUCTURE.before).rubric
    assert "In the agent's files, each part def's and port def's `doc` states a responsibility" in (
        rubric
    )
    assert "the ports, items and attributes in the agent's files are those the code really has" in (
        rubric
    )
    assert (
        "A piece that the agent hands to an agent of its own is big or intricate enough" in rubric
    )


def test_the_cutting_rubric_leaves_the_structure_only_rule_to_the_checks():
    rubric = _turn(STRUCTURE.before).rubric
    assert "The agent's files model structure only" not in rubric


def test_the_cutting_instructions_count_a_piece_file_as_the_agents_only_in_the_turn_that_made_it():
    text = _turn(STRUCTURE.before).instructions
    assert (
        "Your own files are your part's file and the piece files you create in this piece of work."
        in text
    )
    assert (
        "A piece file that is already in your working folder when your work begins belongs to its "
        "piece's agent, even one you created earlier."
    ) in text


def test_a_part_done_again_asks_a_piece_with_an_agent_of_its_own_through_its_connecting_turn():
    text = _turn(STRUCTURE.before).instructions
    assert (
        "When you are run again with an instruction and it needs a change inside a piece that has "
        "an agent of its own, change your own file as far as it goes, leaving out the `bind` or "
        "connection that needs that change, say in your summary what the piece must change, and "
        "stop there"
    ) in text
    assert "once this work ends, MAGE gives you your part's connecting work" in text
    assert (
        "and there you name the piece in `again`, and write what you left out once the piece "
        "has changed"
    ) in text


def test_a_parts_cutting_and_connecting_turns_share_one_conversation():
    (structure,) = [one for one in RECIPE.passes if "structure" in one.stages]
    assert structure.share_conversation
    assert STRUCTURE.before is not None
    assert STRUCTURE.after is not None


@pytest.mark.parametrize(
    "turn", [_turn(STRUCTURE.before), _turn(STRUCTURE.after)], ids=["before", "after"]
)
def test_the_structure_rubrics_name_the_file_this_turns_message_names(turn: Turn):
    assert "its part's own file, which the message names" in turn.rubric


@pytest.mark.parametrize("turn", TURNS)
def test_an_agent_is_told_submit_runs_the_checks_mage_holds_its_work_to(turn: Turn):
    assert "`submit` runs the same checks" in turn.instructions
    assert "the same ones the grader runs" not in turn.instructions
    assert (
        "MAGE holds your work to each problem that lies in your own files, or in a piece's file "
        "your result does not name in `again`."
    ) in turn.instructions


@pytest.mark.parametrize("turn", TURNS)
def test_an_agent_asks_for_a_problem_left_in_a_file_that_is_not_its_own(turn: Turn):
    assert (
        "until it accepts your work, or until each problem left lies in a file that is not yours "
        "and your result asks for its change"
    ) in turn.instructions


@pytest.mark.parametrize("turn", EVERY_TURN)
def test_no_grader_is_told_to_place_a_problem_of_the_exact_checks(turn: Turn):
    for text in (
        "nor a problem the exact checks report in it",
        "The exact checks report each problem as",
        "Set a problem aside",
        "set the problem aside",
        "the rule above sets aside",
    ):
        assert text not in turn.rubric


RELATED = (
    "Payments::Payments: the code graph relates these pairs of its pieces:\n"
    "- Checkout and Gateway: 2 relations (1 calls, 1 imports_from); not tied\n"
    "  - services/payments/api.py charge_order() calls services/payments/gateway/client.py "
    ".charge()"
)


def test_only_the_connecting_turn_and_the_behavior_turn_hold_the_ties_of_their_pieces():
    # a behavior turn may connect two of its pieces (spec 6.3), so it is held as the connecting one
    assert {
        f"{stage.name}.{kind}": turn.ties
        for stage in STAGES.values()
        for kind, turn in (("before", stage.before), ("after", stage.after))
        if turn is not None
    } == {
        "system.before": False,
        "structure.before": False,
        "structure.after": True,
        "behavior.after": True,
        "verification.after": False,
        "requirements.after": False,
        "specification.after": False,
    }


def test_the_connecting_turn_is_given_the_evidence_of_its_pieces_and_holds_their_ties():
    turn = _turn(STRUCTURE.after)
    assert (turn.evidence, turn.ties) == (("pieces",), True)


def test_the_connecting_message_lists_the_related_pairs_before_the_model_files():
    given = titled([(PIECES_TITLE, RELATED)])
    facts = TurnFacts(("services/payments/api.py",), ("Bookshop.sysml",), ("Gateway",), given)
    text = _turn(STRUCTURE.after).message(PAYMENTS, facts, "")
    section = f"How the code graph relates your pieces:\n{RELATED}\n"
    assert section in text
    assert text.count(PIECES_TITLE) == 1  # the title comes with the evidence, never twice
    assert text.index(section) < text.index("The model files in your working folder:")


def test_the_connecting_messages_heading_does_not_say_what_the_pairs_text_says():
    # the pairs text opens with its own line: the pairs, no pair, or a model that cannot be read
    facts = TurnFacts(
        (),
        ("Bookshop.sysml",),
        (),
        titled([(PIECES_TITLE, "Payments::Payments: the code graph relates no pair")]),
    )
    text = _turn(STRUCTURE.after).message(PAYMENTS, facts, "")
    assert "relates these pairs" not in text


def test_the_message_of_a_turn_given_no_pairs_as_a_turn_without_ties_is_has_no_heading():
    text = _turn(STRUCTURE.after).message(PAYMENTS, PAYMENTS_FACTS, "")
    assert "How the code graph relates your pieces" not in text


def test_the_connecting_turn_starts_from_the_pairs_the_graph_relates():
    text = _turn(STRUCTURE.after).instructions
    assert (
        'Start from the pairs of pieces that your message lists under "How the code graph '
        'relates your pieces:"'
    ) in text
    assert (
        "decide how the model ties the two from the graph's evidence there and from the pieces' "
        "finished files"
    ) in text
    assert (
        "read a code file only for what the graph cannot tell: what passes between the two "
        "pieces, and why"
    ) in text


def test_the_connecting_turn_can_see_the_pairs_as_its_model_now_stands():
    text = _turn(STRUCTURE.after).instructions
    assert (
        "`evidence` gives the same list for the model as your working folder holds it now, with "
        "how each pair is tied"
    ) in text


def test_the_connecting_turn_names_the_kinds_of_tie():
    text = _turn(STRUCTURE.after).instructions
    assert (
        "where something passes between the two pieces as the system runs, a named connection "
        "through their ports"
    ) in text
    assert (
        "where one piece only uses the other's code and nothing passes between the two as the "
        "system runs (tests that call the code they test), a dependency between the two pieces' "
        "definitions, written in your own package: `dependency <name> from <A> to <B>;`"
    ) in text
    assert "a reference ties the pair too" in text
    assert "It never stands in for a connection where something passes between the two" in text


def test_the_connecting_turn_states_a_related_pair_that_is_rightly_not_connected():
    text = _turn(STRUCTURE.after).instructions
    assert (
        'say why in your part def: `@Mage::NotConnected { one = "<piece>"; other = "<piece>"; '
        'reason = "<why>"; }`'
    ) in text
    assert "a reason that is true of the code" in text


def test_the_connecting_turn_states_not_connected_only_for_a_pair_the_graph_relates():
    text = _turn(STRUCTURE.after).instructions
    rule = (
        "Write `@Mage::NotConnected` only for a pair the code graph relates: a pair the graph "
        "does not relate needs neither a tie nor a statement, and MAGE refuses a statement for "
        "one. (Where the code does join two pieces the graph does not relate, out of its sight, "
        "keep the connection with its reason, as the next point says; a dependency needs no "
        "reason.)"
    )
    assert text.count(rule) == 1


def test_the_connecting_rubric_holds_a_statement_to_a_pair_the_graph_relates():
    rubric = _turn(STRUCTURE.after).rubric
    criterion = (
        "- `@Mage::NotConnected` stands only for a pair that the evidence lists: a statement "
        "for a pair the graph does not relate is untrue, and the agent's file has none."
    )
    assert rubric.count(criterion) == 1


def test_the_connecting_turn_may_find_a_relation_of_the_graph_not_real():
    text = _turn(STRUCTURE.after).instructions
    assert (
        "A pair is also rightly not connected where the graph's relation between the two is not "
        "real (two things that only share a name): read the code of its examples to see it, and "
        "the reason then says so."
    ) in text


def test_the_connecting_turn_keeps_a_connection_the_graph_does_not_back_only_with_its_reason():
    text = _turn(STRUCTURE.after).instructions
    assert (
        "A connection between two pieces that the graph does not relate is kept only with the "
        "reason inside it"
    ) in text
    assert '{ @Mage::NotInGraph { reason = "<why>"; } }' in text


def test_the_connecting_turn_states_a_pair_whose_port_is_missing_until_it_is_brought_back():
    text = _turn(STRUCTURE.after).instructions
    assert (
        "meanwhile, where the code graph relates the pair, state the pair as not connected with "
        "a reason that starts `waits for <Piece>`"
    ) in text
    assert "write the connection then, in place of the statement" in text


def test_the_connecting_rubric_no_longer_sends_the_grader_to_the_code_to_find_relations():
    rubric = _turn(STRUCTURE.after).rubric
    assert (
        "Read the code under `/repo/` to see which pieces call or import each other" not in rubric
    )


def test_the_connecting_rubric_judges_each_tie_by_its_evidence():
    rubric = _turn(STRUCTURE.after).rubric
    assert (
        "a reference or a dependency does not stand where something passes between the two "
        "pieces as the system runs, which calls for ports and a connection"
    ) in rubric


def test_the_connecting_rubric_holds_each_stated_reason_to_the_code():
    rubric = _turn(STRUCTURE.after).rubric
    assert (
        "Each stated reason, in a `@Mage::NotConnected` or a `@Mage::NotInGraph`, is true of the "
        "code and is not a way to avoid a connection"
    ) in rubric


def test_the_connecting_rubric_leaves_a_wait_for_a_piece_to_mage():
    # MAGE holds it: `wait-unnamed` (plan-g3 3.17)
    assert "A reason that says the pair waits for a piece" not in _turn(STRUCTURE.after).rubric


def test_the_connecting_instructions_say_how_a_wait_is_written_and_how_long_mage_accepts_it():
    text = " ".join(_turn(STRUCTURE.after).instructions.split())
    assert (
        "state the pair as not connected with a reason that starts `waits for <Piece>` "
        '(`reason = "waits for Billing to add the port invoices";`): MAGE accepts it only while '
        "your result names that piece in `again`, and a piece you named stays named in every "
        "later round of this piece of work."
    ) in text


def test_a_piece_named_in_again_stays_named_in_the_later_rounds_of_the_turn():
    description = ConnectResult.model_fields["again"].description
    assert description is not None
    assert description.endswith(
        "A piece you named in an earlier round of this piece of work stays named; name it again "
        "only to change its instruction."
    )


@pytest.mark.parametrize("turn", TURNS)
def test_every_turn_says_the_exact_checks_hold_the_ties_in_a_turn_that_connects_pieces(turn: Turn):
    assert (
        "and, in a piece of work that connects pieces, that every pair of pieces the code graph "
        "relates is "
        "tied or stated as not connected, that every connection between two pieces the graph "
        "does not relate says why it holds, and that no statement says two pieces the graph does "
        "not relate are not connected"
    ) in turn.instructions


# The system turn and the cutting turn start from the code graph's evidence (spec section 5).

SYSTEM_TURN = _turn(SYSTEM.before)
CUT_TURN = _turn(STRUCTURE.before)
BEHAVIOR_TURN = _turn(BEHAVIOR.after)
FOLDERS = (
    "The code graph has 3 relations between two code files, 2 of them between files of two "
    "different folders."
)
BOUNDARY = (
    "- Your part uses `Billing::Billing`: 1 relation (1 calls)\n"
    "  - services/payments/api.py charge_order() calls services/billing.py issue_invoice()"
)
PIECES = render_pieces((), None, None)


def test_the_system_and_cutting_turns_are_given_their_evidence_kinds():
    assert (SYSTEM_TURN.evidence, SYSTEM_TURN.ties) == (("folders", "shape", "pieces"), False)
    assert (CUT_TURN.evidence, CUT_TURN.ties) == (("boundary", "shape", "pieces"), False)


@pytest.mark.parametrize(
    ("turn", "part", "given", "task", "files"),
    [
        pytest.param(
            SYSTEM_TURN,
            NAMELESS_ROOT,
            titled([(FOLDERS_TITLE, FOLDERS), (PIECES_TITLE, PIECES)]),
            "Write the system",
            "The model files in your working folder:",
            id="system",
        ),
        pytest.param(
            CUT_TURN,
            PAYMENTS,
            titled([(BOUNDARY_TITLE, BOUNDARY), (PIECES_TITLE, PIECES)]),
            "Model the inside of your part",
            "The model files in your working folder:",
            id="structure.before",
        ),
    ],
)
def test_the_system_and_cutting_messages_carry_the_evidence_they_are_given(
    turn: Turn, part: PartRef, given: str, task: str, files: str
):
    facts = TurnFacts(("services/payments/api.py",), ("Bookshop.sysml",), (), given)
    text = turn.message(part, facts, "")
    assert f"{given}\n" in text
    for title in (FOLDERS_TITLE, BOUNDARY_TITLE, PIECES_TITLE):
        assert text.count(title) == given.count(title)  # the titles come with the evidence
    assert text.index(task) < text.index(given) < text.index(files)


@pytest.mark.parametrize("turn", [SYSTEM_TURN, CUT_TURN], ids=["system", "structure.before"])
def test_a_message_given_no_evidence_has_no_evidence_section(turn: Turn):
    text = turn.message(PAYMENTS, PAYMENTS_FACTS, "")
    for title in (FOLDERS_TITLE, BOUNDARY_TITLE, PIECES_TITLE):
        assert title not in text


@pytest.mark.parametrize("turn", EVERY_TURN)
def test_every_turn_given_evidence_is_told_of_the_evidence_tool_after_how_to_read(turn: Turn):
    assert turn.evidence
    (tools,) = [p for p in turn.instructions.split("\n\n") if p.startswith("`evidence` gives")]
    assert "the message you were given" in tools
    assert "as your working folder holds it now" in tools
    assert turn.instructions.index("Read before you write.") < turn.instructions.index(tools)


def test_a_turn_given_no_evidence_is_not_told_of_the_evidence_tool():
    assert "`evidence` gives" not in instructions("intro\n", "## Task\n\nDo it.\n")


def test_the_connecting_turn_is_not_given_the_shape():
    assert _turn(STRUCTURE.after).evidence == ("pieces",)


@pytest.mark.parametrize("turn", EVERY_TURN)
def test_every_turn_is_told_to_start_from_the_shape_of_the_code(turn: Turn):
    text = turn.instructions
    assert "`/overview/`" not in text  # a session is given no report on the code graph
    assert (
        "When your message gives the shape of the code over your part, start there; the graph "
        "only guides you: read whatever else you need."
    ) in text


def test_the_system_instructions_start_from_the_folders_and_keep_a_folder_as_evidence():
    text = SYSTEM_TURN.instructions
    for rule in (
        f'Start from what your message holds under "{FOLDERS_TITLE}"',
        "either belong to one part or are two parts that work together, and the examples show "
        "which",
        "Read a code file for what the graph cannot tell, which is what a folder's code is for.",
        "A folder is evidence, not the answer",
    ):
        assert rule in text


@pytest.mark.parametrize("turn", [SYSTEM_TURN, CUT_TURN], ids=["system", "structure.before"])
def test_the_system_and_cutting_turns_say_why_heavily_related_pieces_are_separate(turn: Turn):
    text = turn.instructions
    assert f'call `evidence`: under "{PIECES_TITLE}"' in text
    assert "or the cut changes" in text
    assert "`@Mage::Separate { one = " in text


def test_the_cutting_turn_starts_from_its_boundary():
    text = CUT_TURN.instructions
    assert f'Start from what your message holds under "{BOUNDARY_TITLE}"' in text
    assert '"Your part uses `Billing::Billing`"' in text
    assert '"`Payments::Payments` uses your part"' in text
    assert "Answer each other part the section lists, in each direction it lists" in text


def test_the_cutting_turn_says_what_code_in_no_part_holds():
    assert (
        "code of the part above yours that none of its pieces holds, a file the part above "
        "shares with a part beside it"
    ) in CUT_TURN.instructions


def test_the_cutting_turn_writes_a_calls_values_as_one_item_definition():
    # rulings R39, point 2: an item of a port is what arrives or leaves in one call
    text = CUT_TURN.instructions
    assert "An item of a port is what arrives or leaves in one call" in text
    assert "in item request : InvoiceRequest;" in text
    assert "`items-share-a-type`" in text
    assert "what arrives or leaves in one call" in CUT_TURN.rubric


CUT_TEXTS = [
    pytest.param(CUT_TURN.instructions, id="instructions"),
    pytest.param(CUT_TURN.rubric, id="rubric"),
]


@pytest.mark.parametrize("text", CUT_TEXTS)
def test_the_cutting_instructions_and_rubric_name_every_way_to_answer_a_crossing(text: str):
    for way in (
        # a port
        "where something passes between the two as the system runs",
        # a reference
        "specializes or is typed by one of the other's",
        # the stated-reason cases
        "a reference that is the other part's to write",
        "a name that is only re-exported, or imported and never called",
        "code in no part",
        "the graph's relation is not real (two things that only share a name)",
    ):
        assert way in text


@pytest.mark.parametrize("text", CUT_TEXTS)
def test_the_cutting_texts_give_one_example_of_each_case_in_the_bookshops_names(text: str):
    for example in (
        "Payments calls Billing as an order is paid",
        "the invoice that comes back is an `out` of Billing's port, though Payments is the caller",
        "Payments' gateway specializes our `Provider`",
        "a script at the repository's top that no part holds imports Payments' code",
    ):
        assert example in text


@pytest.mark.parametrize("text", CUT_TEXTS)
def test_the_cutting_texts_say_the_direction_gives_the_role_not_the_items_direction(text: str):
    assert "The direction gives the role, never the direction of an item" in text
    assert "`in` and `out` features" in text
    assert "never from the direction of the crossing" in text


def test_the_cutting_instructions_put_an_offered_port_on_the_parts_own_definition():
    text = CUT_TURN.instructions
    assert (
        "your part offers a port for it, on your part def itself, even though the other part is "
        "not yours to connect"
    ) in text
    assert "modelling the called code as a sub-part does not answer the crossing" in text


def test_the_cutting_instructions_cover_a_declaration_that_is_not_in_the_checkout_yet():
    text = CUT_TURN.instructions
    for rule in (
        "a port that uses gets a port definition of your part's own for now",
        "a reference is left out",
        '`evidence` says, under "What each part your part uses declares now:", whether '
        "the other part has a port yet",
        "The part above brings the two together when it connects its pieces",
        # the wait is stated in the model, not in the summary
        "a `@Mage::Crossing` for the crossing names the port, if there is one, and, as its reason, "
        "the declaration it waits for",
        '`@Mage::Crossing { other = "Billing::Billing"; direction = "out"; through = "invoices"; '
        'reason = "waits for Billing\'s port definition for invoices"; }`',
        "a reference left out is stated the same way, with no port",
    ):
        assert rule in text
    assert "Look for it with `grep` over the model files" not in text
    assert "names the declaration of the other part that the port or the reference" not in text


def test_the_cutting_rubric_covers_a_declaration_that_is_not_in_the_checkout_yet():
    rubric = CUT_TURN.rubric
    for rule in (
        "a port with a port definition of the agent's own, or a reference left out, is a full "
        "answer when the crossing's `@Mage::Crossing` states the declaration it waits for as its "
        "reason, and no more is owed for it",
        "The evidence says whether the other part has a port yet: accept the wait where it says "
        "none, and only there",
        "never ask for a reference to, or a port typed by, a declaration that no file in the "
        "working folder has",
    ):
        assert rule in rubric
    assert "that the declaration is indeed in no file" not in rubric
    assert "names the declaration it waits for" not in rubric


@pytest.mark.parametrize("turn", [SYSTEM_TURN, CUT_TURN], ids=["system", "structure.before"])
def test_the_graders_go_through_the_evidence_of_their_first_messages(turn: Turn):
    assert (
        f'Go through what the evidence you are given lists under "{PIECES_TITLE}"'
    ) in turn.rubric


def test_the_cutting_grader_goes_through_the_evidence_for_the_boundary():
    rubric = CUT_TURN.rubric
    assert (f'Go through what the evidence you are given lists under "{BOUNDARY_TITLE}"') in rubric
    assert "a crossing with no answer does not pass" not in rubric


def test_the_cutting_grader_judges_the_answers_the_checks_hold_a_crossing_to():
    rubric = CUT_TURN.rubric
    assert (
        "Every crossing the evidence lists is answered: MAGE refuses one with no answer "
        "(`crossing-unanswered`) and a statement for a crossing the graph does not have "
        "(`statement-unneeded`). Judge whether each answer is the right one"
    ) in rubric


def test_the_cutting_grader_reads_every_example_before_it_accepts_a_stated_reason():
    rubric = CUT_TURN.rubric
    assert "A stated reason is never accepted unread." in rubric
    assert (
        "Before you accept a stated reason as the answer to a crossing, read the files the "
        'evidence lists for it under "Read before you accept:", both files of every example '
        "listed for that crossing (there are at most five)"
    ) in rubric
    assert 'a reason that says "not real" must be true of all of them' in rubric
    assert "look with `grep` for a use from code that is not a test" not in rubric
    assert "one of that crossing's examples" not in rubric


def test_the_cutting_instructions_say_the_grader_opens_every_example_of_a_crossing():
    text = CUT_TURN.instructions
    assert (
        "The review opens both files of every example of a crossing before it accepts a stated "
        "reason"
    ) in text
    assert 'a reason that says "not real" must be true of all of them' in text


def test_the_cutting_grader_opens_the_examples_to_judge_a_ports_features():
    assert "open both files of its examples to judge this" in CUT_TURN.rubric


@pytest.mark.parametrize("turn", [SYSTEM_TURN, CUT_TURN], ids=["system", "structure.before"])
def test_the_graders_check_a_reason_for_separate_parts_in_the_code(turn: Turn):
    rubric = turn.rubric
    assert "its reason is true of the code" in rubric
    assert (
        "before you accept it, read the files the evidence lists for it under "
        '"Read before you accept:"'
    ) in rubric
    assert "one of that pair's examples" not in rubric
    assert "A high or low share of relations inside" in rubric


@pytest.mark.parametrize("turn", [SYSTEM_TURN, CUT_TURN], ids=["system", "structure.before"])
def test_the_graders_judge_the_pairs_the_evidence_lists_as_needing_a_reason(turn: Turn):
    rubric = turn.rubric
    assert (
        f'For each pair listed under "{NEEDED_TITLE}", MAGE refuses a missing `@Mage::Separate` '
        "(`separation-unstated`); judge that its reason is true of the code"
    ) in rubric
    # the count is the evidence's, not the grader's
    assert "take the pairs with the most relations" not in rubric
    assert "until together they carry more than half" not in rubric
    assert "at most five pairs" not in rubric


@pytest.mark.parametrize("turn", [SYSTEM_TURN, CUT_TURN], ids=["system", "structure.before"])
def test_a_grader_reads_what_the_evidence_lists_for_each_pair_that_needs_a_reason(turn: Turn):
    rubric = turn.rubric
    assert 'read the files the evidence lists for it under "Read before you accept:"' in rubric
    assert "every example listed for that pair" not in rubric


def test_the_evidences_title_of_the_pairs_that_need_a_reason_is_quoted_exactly():
    assert NEEDED_TITLE == "The pairs that need a reason why they are separate pieces:"


@pytest.mark.parametrize(
    ("turn", "who", "statement"),
    [
        (CUT_TURN, "your part's definition", "pieces"),
        (SYSTEM_TURN, "the system's definition", "main parts"),
    ],
    ids=["structure.before", "system"],
)
def test_the_instructions_say_where_the_reason_for_a_separate_pair_is_stated(
    turn: Turn, who: str, statement: str
):
    text = turn.instructions
    assert f'The pairs that need a reason are listed under "{NEEDED_TITLE}"' in text
    assert (
        f"{who} says why, true of the code: "
        '`@Mage::Separate { one = "<piece>"; other = "<piece>"; reason = "<why>"; }`'
    ) in text
    assert f"separate {statement}" in text
    assert "or the cut changes" in text
    assert "The numbers are no score" in text
    assert "the review opens both files of each of that pair's first two examples" in text
    # the count is the evidence's, not the agent's
    assert "until together they carry more than half" not in text
    assert "at most five pairs" not in text
    assert "your result's summary says why in a sentence" not in text


@pytest.mark.parametrize("turn", EVERY_TURN)
def test_every_grader_is_told_where_the_code_is(turn: Turn):
    assert (
        "The repository's code files, which the evidence's examples and the message's code-file "
        "manifest name by their path in the repository (`services/billing.py`), are read in "
        "the repository, where they lie, or with `read`."
    ) in turn.rubric


@pytest.mark.parametrize(("turn", "part"), ALL_TURNS)
def test_every_grader_is_told_the_model_files_are_in_the_working_folder_never_the_repository(
    turn: Turn, part: PartRef
):
    rubric = turn.rubric
    assert (
        "The model files that are not the agent's own (a piece's, a sibling's) are in its "
        "working folder, at the paths the message lists "
        'under "The model files in your working folder:" (`/Bookshop/Payments.sysml`): read them '
        "there"
    ) in rubric
    assert "The model files in your working folder:" in turn.message(part, PAYMENTS_FACTS, "")
    assert "A `.sysml` model file is never in the repository" in rubric
    assert "never ask the agent to put one there" in rubric


@pytest.mark.parametrize("text", CUT_TEXTS)
def test_the_waiting_rule_holds_whatever_the_reason_the_declaration_is_missing(text: str):
    for rule in (
        "whatever the reason",
        "two parts that use each other are modelled at the same time",
        "a piece that the part above models in place gets its ports only when that part "
        "connects its pieces",
    ):
        assert rule in text


def test_a_part_used_is_modelled_before_unless_the_two_use_each_other_or_it_is_modelled_in_place():
    assert (
        "A part your part uses is modelled before yours, so its file in your working folder "
        "already "
        "shows its finished ports, unless the two use each other, or it is a piece that the part "
        "above models in place, whose ports come only when that part connects its pieces."
    ) in CUT_TURN.instructions


@pytest.mark.parametrize("text", CUT_TEXTS)
def test_a_crossing_answered_by_a_port_or_a_reference_owes_no_statement_for_its_examples(
    text: str,
):
    for rule in (
        f'A crossing is one item of the section "{BOUNDARY_TITLE}": another part, or code in no '
        "part, in one direction, with its examples. It needs one answer, not one for each "
        "example",
        "where a port or a reference answers a crossing, no statement is owed for its other "
        "examples",
        "A stated reason that answers a whole crossing must still be true of every example "
        "listed for it",
    ):
        assert rule in text
    assert "such as the tests that also call that code" not in text


@pytest.mark.parametrize("text", CUT_TEXTS)
def test_a_reference_never_stands_in_for_the_port_a_run_time_call_of_its_crossing_needs(
    text: str,
):
    assert (
        "a call among them that does work as the system runs still gets its port, even where a "
        "reference answers the rest: a crossing can need both a reference and a port"
    ) in text


def test_the_cutting_grader_never_asks_a_sentence_for_one_example_of_an_answered_crossing():
    assert "never ask for one" in CUT_TURN.rubric


@pytest.mark.parametrize("text", CUT_TEXTS)
def test_a_call_of_an_inherited_method_on_the_inheriting_class_is_answered_by_the_inheritance(
    text: str,
):
    for gone in (
        "the calls your declaration makes of what it inherits",
        "the calls that declaration makes of what it inherits",
        "or calls what it inherits from yours",
        "whichever of its classes makes the call",
    ):
        assert gone not in text
    # each side says it once: the side of the inheriting class, and the side of the base class
    held = "when the call is made on an object of that inheriting class, or by that class on itself"
    assert text.count(held) == 2
    assert "never by a port" in text


WORK = (
    "where something passes between the two as the system runs: a call that asks the other's "
    "code to do work (to look something up, store, compute, send or call other code)"
)


@pytest.mark.parametrize("text", CUT_TEXTS)
def test_a_port_answers_a_call_that_asks_the_other_parts_code_to_do_work(text: str):
    assert text.count(WORK) == 1
    assert text.count("to do work") == 1
    assert "A call made as the system runs that the inheritance does not answer" not in text


@pytest.mark.parametrize("text", CUT_TEXTS)
def test_the_port_line_leaves_a_call_the_inheritance_answers_to_the_inheritance(text: str):
    # one verdict: an inherited method that does work, called on the inheriting class, is no port
    assert text.count(f"{WORK}, apart from a call the inheritance answers.") == 1


def test_the_cutting_instructions_offer_and_use_a_port_for_a_call_that_does_work():
    text = CUT_TURN.instructions
    assert "Where the other part makes such a call of yours, your part offers a port" in text
    assert (
        "Where your part makes such a call of the other's, your part def gets a port typed "
        "by the other's port definition, conjugated"
    ) in text
    assert "passes something to or from your part by such a call is answered by a port" in text


def test_the_cutting_rubric_answers_code_in_no_part_by_a_port_only_for_a_call_that_does_work():
    assert (
        "passes something to or from the agent's part by a call that does work is answered by a "
        "port"
    ) in CUT_TURN.rubric


@pytest.mark.parametrize("text", CUT_TEXTS)
def test_an_accessor_of_a_data_object_passes_nothing_beyond_the_object_and_owes_no_port(
    text: str,
):
    # the sentence a measurement found pushing ports for getters is gone, on both sides
    assert "is a call as the system runs, and is answered as one" not in text
    assert "own class" not in text
    assert "the object itself is what passed" not in text
    assert "no sentence for each accessor" not in text
    for rule in (
        "A call that only reads or sets the fields of a data object the code holds (an entity, a "
        "record, a value), inherited or not, does no work: it passes nothing beyond the object, "
        "which is an item where it is declared",
        "the side that holds the object answers it by a declaration of its own typed by the "
        "other part's definition (an item, an attribute, or the port that brought it), or "
        "waiting for it, and the side that declares the class by a stated reason for the "
        "crossing, that of a reference that is the other part's to write",
    ):
        assert text.count(rule) == 1, rule


@pytest.mark.parametrize("text", CUT_TEXTS)
def test_code_in_no_part_that_only_reads_or_sets_fields_of_a_data_object_gets_a_stated_reason(
    text: str,
):
    assert "and so is code in no part that only reads or sets the fields of " in text


@pytest.mark.parametrize("text", CUT_TEXTS)
def test_the_cutting_texts_give_an_accessor_and_work_in_the_bookshops_names(text: str):
    assert "Payments reads the total of the `Invoice` that Billing handed back" in text
    assert "no port, since `Invoice` is an item of Billing's port" in text
    assert "Payments calls Billing's `issue_invoice()`: work, and the port" in text


@pytest.mark.parametrize("text", CUT_TEXTS)
def test_an_accessor_is_told_from_work_by_one_rule_that_gives_one_verdict(text: str):
    assert (
        "in the file that declares the called method, one of the two files of the example (it "
        "may be the file the object's class inherits the method from): a method of a "
        "repository, service, controller or gateway is work whatever it returns; a method of any "
        "other class is an accessor only when it just returns or sets fields of its own object "
        "(a getter, a setter, a constructor that only stores what it is given, an accessor of a "
        "collection it carries); any other method of it (it validates, computes from several "
        "fields, changes other objects) is work."
    ) in text
    # the list of the classes whose methods are work stands once
    assert text.count("repository, service, controller or gateway") == 1
    assert "a service, a repository" not in text
    assert "one that queries a store" not in text


def test_the_cutting_grader_tells_the_two_apart_whatever_the_statement_calls_them():
    assert "Tell the two apart, whatever the statement calls them, in the file" in CUT_TURN.rubric


def test_the_cutting_instructions_tell_the_agent_to_tell_the_two_apart_as_its_grader_does():
    text = CUT_TURN.instructions
    assert (
        "Tell the two apart as the review does, whatever your statement calls them, in the file"
    ) in text
    assert "The grader tells the two apart" not in text


ACCESSOR_TIE = (
    "Where one piece only reads or sets the fields of a data object of the other's (a getter, a "
    "setter, a constructor that only stores what it is given), nothing passes between the two as "
    "the system runs: a reference (a declaration typed by the other's definition) or a dependency "
    "ties the pair, never ports and a connection."
)


def test_the_connecting_instructions_tie_a_pair_of_accessors_by_a_reference_or_a_dependency():
    text = _turn(STRUCTURE.after).instructions
    assert text.count(ACCESSOR_TIE) == 1
    assert text.index("It never stands in for a connection where something passes") < (
        text.index(ACCESSOR_TIE)
    )


def test_the_connecting_rubric_ties_a_pair_of_accessors_by_a_reference_or_a_dependency():
    rubric = _turn(STRUCTURE.after).rubric
    assert rubric.count(ACCESSOR_TIE) == 1
    assert rubric.index("which calls for ports and a connection.") < rubric.index(ACCESSOR_TIE)


@pytest.mark.parametrize("text", CUT_TEXTS)
def test_a_use_that_is_not_at_run_time_is_also_a_re_export_or_an_import_never_called(text: str):
    assert "a name that is only re-exported, or imported and never called" in text


@pytest.mark.parametrize("turn", EVERY_TURN)
def test_no_rubric_holds_the_sentence_about_a_section_that_cannot_be_listed(turn: Turn):
    # the evidence says there is nothing to answer in such a section; the grader is not told twice
    assert "Where the evidence says a section cannot be listed" not in turn.rubric
    assert "look with `grep` for a use from code that is not a test" not in turn.rubric


@pytest.mark.parametrize("turn", [SYSTEM_TURN, CUT_TURN], ids=["system", "structure.before"])
def test_the_instructions_leave_the_evidence_to_describe_itself(turn: Turn):
    for described in (
        "up to five examples, each written",
        "It shows at most 30 pairs",
        "Before the system's file is written, it says so",
        "It gives the totals of the relations",
        "the most related first, each with",
    ):
        assert described not in turn.instructions


# What the texts quote from the evidence, held to what the evidence really says.
EXAMPLE = RelationExample("a.py", "a()", "calls", "b.py", "b()")
QUOTED = {
    "Your part uses `Billing::Billing`": render_boundary(
        [Crossing("Billing::Billing", True, (("calls", 1),), (EXAMPLE,))]
    ),
    "`Payments::Payments` uses your part": render_boundary(
        [Crossing("Payments::Payments", False, (("calls", 1),), (EXAMPLE,))]
    ),
    "code in no part": render_boundary([Crossing(NO_PART, True, (("calls", 1),), (EXAMPLE,))]),
    "there is no pair of pieces to compare": render_pieces((), None, None),
    "the most related first": render_folders(
        {"a": frozenset({"a/a.py"}), "b": frozenset({"b/b.py"})},
        [PairRelations("a", "b", (("calls", 1),), (EXAMPLE,))],
        [PairRelations("a/a.py", "b/b.py", (("calls", 1),), (EXAMPLE,))],
    ),
}


@pytest.mark.parametrize("phrase", list(QUOTED))
def test_each_phrase_the_texts_quote_is_in_the_evidence(phrase: str):
    assert phrase in QUOTED[phrase]


def test_the_texts_quote_the_evidence_as_it_is():
    cut, system = CUT_TURN.instructions, SYSTEM_TURN.instructions
    assert '"Your part uses `Billing::Billing`"' in cut
    assert '"`Payments::Payments` uses your part"' in cut
    assert '"code in no part"' in cut
    assert '"there is no pair of pieces to compare"' in cut
    assert '"the most related first"' in system
    for title, texts in (
        (FOLDERS_TITLE, (system,)),
        (BOUNDARY_TITLE, (cut, CUT_TURN.rubric)),
        (PIECES_TITLE, (system, cut, SYSTEM_TURN.rubric, CUT_TURN.rubric)),
    ):
        for text in texts:
            assert f'"{title}"' in text


@pytest.mark.parametrize("text", CUT_TEXTS)
def test_code_in_no_part_is_one_rule_by_whether_it_runs_with_the_system(text: str):
    assert (
        "code in no part that is no part of the running system (a script, a build file) is "
        "answered by a stated reason that says what it is"
    ) in text
    assert ("code in no part that runs as the system runs and passes something to or from") in text
    assert "and nothing waits for it" in text
    assert "A port is still right" not in text
    assert "a port is right too" not in text


def test_the_waiting_rule_is_for_another_parts_declaration_only():
    assert "never for code in no part" in CUT_TURN.rubric


MAGE_ANSWERS_TWO_KINDS = (
    'MAGE answers two kinds of crossing by itself, and the evidence says so: an "in" crossing '
    'whose relations are all `inherits`, and an "out" crossing whose relations are all '
    "`inherits` and whose code lies in one piece with an agent of its own (that piece's agent "
    "writes the reference)"
)


def test_the_crossings_mage_answers_by_itself_are_said_in_the_instructions():
    text = CUT_TURN.instructions
    assert MAGE_ANSWERS_TWO_KINDS in text
    assert "(the evidence lists those crossings)" in text
    assert "a reference that a piece with an agent of its own will write" not in text


def test_the_grader_owes_no_answer_for_a_crossing_mage_answers_by_itself():
    assert MAGE_ANSWERS_TWO_KINDS + ": nothing is owed for them" in CUT_TURN.rubric


@pytest.mark.parametrize("text", CUT_TEXTS)
def test_no_sentence_is_owed_for_what_code_computes_in_the_evidence(text: str):
    assert "the summary names the piece and the declaration it will build on" not in text


def test_a_port_without_a_crossing_is_still_one_the_code_really_has():
    assert "it is still a port the code really has" in CUT_TURN.rubric


AGENT_TURNS = [
    turn for stage in STAGES.values() for turn in (stage.before, stage.after) if turn is not None
]
"""Every turn of the recipe that has an agent."""


@pytest.mark.parametrize("turn", AGENT_TURNS, ids=lambda turn: turn.result_type.__name__)
def test_no_agent_text_asks_for_what_the_model_already_says(turn: Turn):
    for text in (turn.instructions, turn.rubric):
        assert "`added`" not in text
        assert "`own_agent`" not in text
        assert "`use_cases`" not in text
        assert "`requirements` name" not in text
        assert "`cases`" not in text
        assert "lists every piece" not in text
        assert "lists every main part" not in text
        assert "result names the system" not in text
        assert "the result lists every piece" not in text
        assert "names the ties you wrote" not in text


def test_the_cutting_summary_says_for_each_piece_why_it_gets_an_agent_of_its_own_or_not():
    assert (
        "Your result's summary says what you modelled and why, and, for each piece, why it gets "
        "an agent of its own or why it does not. Your answers to the evidence are statements in "
        "your file."
    ) in _turn(STRUCTURE.before).instructions


@pytest.mark.parametrize(
    ("result_type", "holds"),
    [
        (SystemResult, ("What you wrote and why",)),
        (
            CutResult,
            (
                "What you modelled and why",
                "for each piece you cut, one sentence on why it gets an agent of its own or why "
                "it does not",
            ),
        ),
    ],
)
def test_the_summary_says_what_it_must_hold(result_type: type[BaseModel], holds: tuple[str, ...]):
    description = result_type.model_fields["summary"].description or ""
    assert "A few sentences" not in description
    assert "Do not paste your files" in description
    for item in holds:
        assert item in description


@pytest.mark.parametrize("result_type", [SystemResult, CutResult])
def test_the_summary_asks_for_no_answer_to_the_evidence_that_the_model_holds(
    result_type: type[BaseModel],
):
    description = result_type.model_fields["summary"].description or ""
    assert "Your answers to the evidence are statements in your file." in description
    assert "each crossing you answer by a sentence" not in description
    assert "why the two are separate" not in description
    assert "the most related pairs" not in description


def test_the_cutting_summary_names_neither_a_wait_nor_a_reference_a_piece_will_write():
    description = CutResult.model_fields["summary"].description or ""
    assert "waits for" not in description
    assert "will write" not in description


def test_the_cutting_instructions_read_plainly():
    text = CUT_TURN.instructions
    assert "Another part there is" in text
    assert "An other part" not in text
    assert "(a part and another part's tests are enough for that)" not in text
    assert (
        "one part calling the other, and the other inheriting from the first, is enough"
    ) in text
    assert "tests calling the other" not in text  # a test file is no part's code
    # way 1 keeps the offered port at its front; the sub-parts and pieces come after the list
    assert text.index("3. A stated reason") < text.index(
        "modelling the called code as a sub-part does not answer the crossing"
    )


ASKS_FOR_MORE = re.compile(
    r"\b(raise|increase|maximi[sz]e|minimi[sz]e)\b|more relations inside|fewer relations|"
    r"fewer crossing",
    re.IGNORECASE,
)


@pytest.mark.parametrize("turn", EVERY_TURN)
def test_no_text_asks_for_more_relations_inside_pieces(turn: Turn):
    for text in (turn.instructions, turn.rubric):
        for line in text.splitlines():
            assert not ASKS_FOR_MORE.search(line), line


def test_a_port_without_a_crossing_is_not_held_against_the_agent():
    assert "A port without a crossing is not held against the agent" in CUT_TURN.rubric


# Names of the repository a measurement is scored on (spec 8.2): no text may teach them.
OTHER_REPOSITORY = re.compile(
    r"\b(Owner|Pet|Visit|Vet|Clinic|Person|BaseEntity|NamedEntity)|(?i:petclinic)"
)


@pytest.mark.parametrize(("turn", "part"), ALL_TURNS)
def test_no_text_names_what_another_repository_holds(turn: Turn, part: PartRef):
    facts = TurnFacts(
        PAYMENTS_FACTS.code_files,
        PAYMENTS_FACTS.model_files,
        (),
        titled([(BOUNDARY_TITLE, BOUNDARY), (PIECES_TITLE, PIECES)]),
    )
    for text in (turn.instructions, turn.rubric, turn.message(part, facts, "")):
        assert not OTHER_REPOSITORY.search(text)


@pytest.mark.parametrize("turn", MODEL_TURNS)
def test_every_turn_tells_agents_to_leave_test_files_out_of_the_parts(turn: Turn):
    assert (
        "Leave test files out of the parts: a later pass gives each of them a verification case."
        in turn.instructions
    )


# The statements the texts ask for. `packages/infra/tests/integration/test_stage_text_examples.py`
# holds each of them to the real OpenSysML and reads it back as a fact.
CROSSING_BY_A_PORT = (
    '@Mage::Crossing { other = "<as listed>"; direction = "in"; through = "<port>"; '
    'definition = "<PortDef>"; }'
)
CROSSING_BY_A_REASON = (
    '@Mage::Crossing { other = "<as listed>"; direction = "<as listed>"; reason = "<why>"; }'
)
CROSSING_OF_THE_BOOKSHOP_IN = (
    '@Mage::Crossing { other = "Payments::Payments"; direction = "in"; through = "invoices"; '
    'definition = "Billing::InvoicePort"; }'
)
CROSSING_OF_THE_BOOKSHOP_OUT = (
    '@Mage::Crossing { other = "Billing::Billing"; direction = "out"; through = "invoices"; '
    'definition = "Billing::InvoicePort"; }'
)
CROSSING_OF_A_SCRIPT = (
    '@Mage::Crossing { other = "code in no part"; direction = "in"; reason = "seed.py, a '
    "script in no part, imports our charge_order to fill a test shop with orders; it is no "
    'part of the running system"; }'
)


def test_the_cutting_instructions_show_each_answer_to_a_crossing_as_a_statement():
    text = CUT_TURN.instructions
    for statement in (
        CROSSING_BY_A_PORT,
        CROSSING_BY_A_REASON,
        CROSSING_OF_THE_BOOKSHOP_IN,
        CROSSING_OF_THE_BOOKSHOP_OUT,
        CROSSING_OF_A_SCRIPT,
    ):
        assert f"`{statement}`" in text, statement


def test_the_cutting_instructions_say_mage_writes_the_port_a_statement_names_when_it_is_missing():
    text = CUT_TURN.instructions
    assert (
        "MAGE writes the port usage from it when the port is not there yet, conjugated for an "
        '"out" crossing'
    ) in text
    assert "a `port def` of your own" in text


def test_the_port_a_crossing_is_answered_by_is_named_through_never_port():
    for text in (CUT_TURN.instructions, SYSTEM_TURN.instructions, BEHAVIOR_TURN.instructions):
        assert 'port = "' not in text


@pytest.mark.parametrize("text", CUT_TEXTS)
def test_no_crossing_text_says_a_test_makes_a_crossing(text: str):
    # test files are left out of the boundary, so no crossing is a test's
    for gone in (
        "the other part's tests call",
        "your part is the tests",
        "the tests of Orders",
        "our tests call",
        "tests only",
        "such as the tests",
        "a test inside Payments",
    ):
        assert gone not in text, gone


def test_the_cutting_instructions_say_test_files_are_left_out_of_the_boundary():
    assert "Test files are left out of what the section lists" in CUT_TURN.instructions


@pytest.mark.parametrize("turn", EVERY_TURN)
def test_no_rubric_holds_the_sentence_that_the_evidence_now_says_itself(turn: Turn):
    assert "look with `grep` for a use from code that is not a test" not in turn.rubric


def test_no_stage_text_module_keeps_the_unlisted_section_constant():
    import mage_modeling.stages.common as common

    assert not hasattr(common, "GRADER_EVIDENCE_UNLISTED")


@pytest.mark.parametrize(
    ("turn", "codes"),
    [
        (CUT_TURN, ("crossing-unanswered", "separation-unstated", "statement-unneeded")),
        (SYSTEM_TURN, ("separation-unstated", "statement-unneeded")),
    ],
    ids=["structure.before", "system"],
)
def test_the_rubrics_name_the_problems_the_checks_hold_the_answers_to(
    turn: Turn, codes: tuple[str, ...]
):
    for code in codes:
        assert f"`{code}`" in turn.rubric


def test_the_cutting_rubric_judges_a_port_a_reference_and_a_stated_reason_as_the_answers():
    rubric = CUT_TURN.rubric
    assert "A port is the answer where something passes between the two" in rubric
    assert "A reference is the answer where a declaration of the agent's specializes" in rubric
    assert "A stated reason (a `@Mage::Crossing` with a `reason`) is a full answer for:" in rubric
    assert "A sentence in the result's summary is a full answer" not in rubric


def test_the_system_rubric_judges_the_reason_for_a_separate_pair_stated_in_the_model():
    rubric = SYSTEM_TURN.rubric
    assert "Two parts whose code mostly works on each other's" in rubric
    assert "`@Mage::Separate`" in rubric
    assert "the result's summary gives a reason" not in rubric


def test_code_writes_the_binds_and_connections_after_a_connecting_or_a_behavior_turn():
    from mage_modeling.scaffolds.joins import joins_scaffold

    assert _turn(STRUCTURE.after).scaffolds == (joins_scaffold,)
    assert _turn(BEHAVIOR.after).scaffolds[0] is joins_scaffold


def test_the_connecting_instructions_say_where_mage_writes_the_bind_and_the_connection():
    text = _turn(STRUCTURE.after).instructions
    assert (
        "MAGE writes it after your work where the piece's port and your part's port are the only "
        "two of their port definition and direction left unbound."
    ) in text
    assert (
        "MAGE writes the connection after your work where a related pair has exactly one port "
        "that uses and one that offers the same port definition; write it yourself to name it "
        "otherwise, or where there are more"
    ) in text


def test_the_connecting_rubric_asks_for_no_bind_or_connection_mage_writes():
    rubric = _turn(STRUCTURE.after).rubric
    assert (
        "A connection or a `bind` MAGE writes after the work is not asked of the agent." in rubric
    )


def test_the_behavior_instructions_say_mage_writes_the_bind_to_the_parts_own_port():
    text = _turn(BEHAVIOR.after).instructions
    assert (
        "MAGE writes the `bind` once both ports exist and no other port of that definition and "
        "direction is left unbound"
    ) in text


def test_reviewer_constants_and_selective_pull_and_stage_prohibitions_are_present():
    from mage_modeling.stages import common
    from mage_modeling.stages.specification import SPECIFICATION

    assert hasattr(common, "REVIEWER_OPENS_FILES")
    assert hasattr(common, "REVIEWER_HOLDS_OWN_FILES")
    assert not hasattr(common, "GRADER_OPENS_FILES")
    assert not hasattr(common, "GRADER_HOLDS_OWN_FILES")

    assert "`other_kept`" in common.WORKING_TOOLS
    assert "`list_files`" in common.WORKING_TOOLS
    assert "`call_slice`" in common.WORKING_TOOLS
    assert "`graph_context`" in common.WORKING_TOOLS
    assert "`read`" in common.WORKING_TOOLS

    assert "ports" in SYSTEM_TURN.rubric.lower()
    assert "later stages" in SYSTEM_TURN.rubric.lower()
    assert "generated actions" in _turn(SPECIFICATION.after).rubric.lower()


def test_code_writes_the_performs_after_a_behavior_turn_beside_the_binds():
    from mage_modeling.scaffolds.joins import joins_scaffold
    from mage_modeling.scaffolds.performs import performs_scaffold

    assert _turn(BEHAVIOR.after).scaffolds == (joins_scaffold, performs_scaffold)


def test_the_behavior_instructions_say_mage_writes_the_perform_where_one_definition_fits():
    text = _turn(BEHAVIOR.after).instructions
    assert (
        "(MAGE writes that `perform` after your work when exactly one definition in your file "
        "has a port for each of the action's port parameters; write it yourself otherwise)"
    ) in text


def test_the_behavior_texts_leave_a_part_with_pieces_performing_none_to_the_exact_checks():
    turn = _turn(BEHAVIOR.after)
    assert "Your part itself gets no action of its own" not in turn.instructions
    assert "A part with pieces has no action of its own" not in turn.rubric
    assert "A part outside the system has none." in turn.rubric


def test_each_turn_reads_the_documents_and_test_files_its_texts_tell_it_to_open() -> None:
    """A direct turn has no `read_file`: it is given what its texts tell it to read (D2)."""
    reads = {
        name: tuple(turn.reads for turn in (stage.before, stage.after) if turn is not None)
        for name, stage in STAGES.items()
    }
    assert reads["requirements"] == (("documents", "tests"),)  # cites documents; opens tests
    assert reads["verification"] == (("own tests",),)
    assert reads["specification"] == (("own tests",),)  # its own test files as outcomes
    assert all(read == () for name in ("system", "structure", "behavior") for read in reads[name])


@pytest.mark.parametrize(
    "until",
    [
        "system",
        "structure",
        "behavior",
        "verification",
        "requirements",
        "specification",
        "verdicts",
    ],
)
def test_views_needs_only_parts_so_every_partial_recipe_with_views_passes_check_recipe(
    until: str,
) -> None:
    from mage_modeling.recipe import Recipe, RecipeInvalid

    cutoff = next(i for i, p in enumerate(RECIPE.passes) if p.name == until)
    partial = Recipe((*RECIPE.passes[: cutoff + 1], Pass(f"views@{until}", ("views",), "root")))
    check_recipe(partial, STAGES, skills=frozenset({"mage-spec-generation", "mage-code-analysis"}))

    with pytest.raises(RecipeInvalid, match="views needs parts"):
        check_recipe(Recipe((Pass("views", ("views",), "root"),)), STAGES)
