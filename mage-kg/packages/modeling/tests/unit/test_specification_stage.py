"""The `specification` stage (plan "Taming the turns", group 4, g4.17): each part's TLA+
specification, written by code where the model decides it and by the agent where the code must be
read. Each test holds one rule in the words the texts use for it."""

from dataclasses import fields
from pathlib import PurePosixPath

import pytest
from mage_core.runs import DECLARED_STEPS
from mage_core.sysml import ModelFacts
from mage_modeling.evidence import GENERATED_TITLE
from mage_modeling.recipe import GenerateInput, PartRef, Pass, Turn, TurnFacts, check_recipe
from mage_modeling.specs.generate import generated_files
from mage_modeling.stages import RECIPE, STAGES
from mage_modeling.stages.results import SpecificationResult
from mage_modeling.stages.specification import DECISION_FORM, FORM, SPECIFICATION

ROOT = PartRef("Bookshop", "Bookshop.sysml", is_root=True)
BILLING = PartRef("Bookshop/Billing", "Bookshop/Billing.sysml", is_root=False)
PAYMENTS = PartRef("Bookshop/Payments", "Bookshop/Payments.sysml", is_root=False)
GATEWAY = PartRef("Bookshop/Payments/Gateway", "Bookshop/Payments/Gateway.sysml", is_root=False)
FACTS = TurnFacts(
    ("services/payments/api.py",),
    ("Bookshop.sysml", "Bookshop/Payments.sysml", "Mage.sysml"),
    (),
)


def _turn() -> Turn:
    assert SPECIFICATION.after is not None
    return SPECIFICATION.after


INSTRUCTIONS = _turn().instructions
RUBRIC = _turn().rubric
BOTH = [pytest.param(INSTRUCTIONS, id="instructions"), pytest.param(RUBRIC, id="rubric")]
# the folders the agent adapter vendors that the specification turn lists (the adapter's own test,
# `packages/infra/tests/unit/test_specification_skills.py`, holds these names to its folder)
LISTED_SKILLS = frozenset({"mage-spec-generation", "mage-code-analysis"})


def _may_write(part: PartRef, path: str) -> bool:
    return any(PurePosixPath(path).full_match(p) for p in _turn().writable(part))


# --- the stage and its place ---------------------------------------------------------------------


def test_the_specification_stage_has_one_turn_after_the_pieces_and_needs_the_requirements():
    assert SPECIFICATION.name == "specification"
    assert (SPECIFICATION.before, SPECIFICATION.compute) == (None, None)
    assert SPECIFICATION.needs == frozenset({"requirements"})
    assert SPECIFICATION.gives == frozenset({"specification"})
    assert STAGES["specification"] is SPECIFICATION


def test_the_specification_turn_is_given_its_evidence_answers_with_its_result_and_holds_no_ties():
    turn = _turn()
    assert turn.evidence == ("specification", "exits")
    assert turn.ties is False
    assert turn.result_type is SpecificationResult
    assert list(SpecificationResult.model_fields) == ["summary", "again"]
    assert SpecificationResult.model_fields["summary"].description
    assert SpecificationResult.model_fields["again"].description


def test_the_specification_pass_runs_on_every_part_in_waves_after_the_requirements():
    names = [one.name for one in RECIPE.passes]
    assert names.index("specification") == names.index("requirements") + 1
    (found,) = [one for one in RECIPE.passes if one.name == "specification"]
    assert found == Pass(
        "specification", ("specification",), "every part", order="waves", share_conversation=False
    )
    check_recipe(RECIPE, STAGES, skills=LISTED_SKILLS)


def test_the_specification_turn_lists_specular_s_two_skills_of_extraction_and_no_other_turn_any():
    assert _turn().skills == ("mage-spec-generation", "mage-code-analysis")
    others = [
        turn
        for stage in STAGES.values()
        for turn in (stage.before, stage.after)
        if turn is not None and turn is not _turn()
    ]
    assert others
    assert all(turn.skills == () for turn in others)


def test_the_run_record_declares_the_specification_step_in_the_recipe_s_order():
    assert "specification" in DECLARED_STEPS["derive"]
    assert tuple(one.name for one in RECIPE.passes) == DECLARED_STEPS["derive"]


# --- what the turn may write ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("part", "pattern"),
    [
        (ROOT, "/Bookshop/*Fill.tla"),
        (BILLING, "/Bookshop/Billing/*Fill.tla"),
        (PAYMENTS, "/Bookshop/Payments/*Fill.tla"),
        (GATEWAY, "/Bookshop/Payments/Gateway/*Fill.tla"),
    ],
)
def test_a_turn_may_write_the_fill_files_in_its_part_s_folder(part: PartRef, pattern: str):
    assert _turn().writable(part) == (pattern,)


def test_a_part_writes_its_own_fill_and_its_pieces_in_place_but_no_other_file():
    assert _may_write(PAYMENTS, "/Bookshop/Payments/PaymentsFill.tla")
    assert _may_write(PAYMENTS, "/Bookshop/Payments/CheckoutFill.tla")
    for other in (
        "/Bookshop/Payments/Gateway/GatewayFill.tla",  # a piece with a file of its own
        "/Bookshop/Billing/BillingFill.tla",  # a sibling
        "/Bookshop/BookshopFill.tla",  # the part above
        "/Bookshop/Payments/Payments.tla",  # MAGE's
        "/Bookshop/Payments/PaymentsState.tla",
        "/Bookshop/Payments/Payments.cfg",
        "/Bookshop/Payments.sysml",
        "/Mage.sysml",
    ):
        assert not _may_write(PAYMENTS, other), other


# --- what code writes ----------------------------------------------------------------------------

DESK_FACTS = ModelFacts(elements=(), libraries=frozenset())


def test_the_turn_generates_what_code_writes_for_its_part_s_definition():
    turn = _turn()
    assert turn.generates is not None
    given = GenerateInput(ROOT, DESK_FACTS, (), {})
    assert turn.generates(given) == generated_files("Bookshop::Bookshop", DESK_FACTS, (), {})


# --- the message ---------------------------------------------------------------------------------


def test_the_message_names_the_files_to_write_and_lists_the_code_and_model_files():
    text = _turn().message(PAYMENTS, FACTS, "")
    assert text.startswith("Write the specification of your part, `Payments`,")
    assert "`/Bookshop/Payments/PaymentsFill.tla`" in text
    assert "`/Bookshop/Payments/<Piece>Fill.tla`" in text
    assert "- services/payments/api.py\n" in text
    assert "- /Bookshop/Payments.sysml\n" in text


def test_the_message_says_mage_writes_only_what_it_generates_and_where_that_is_shown():
    text = _turn().message(PAYMENTS, FACTS, "")
    assert "MAGE has written the rest of each module there." not in text
    assert (
        "MAGE has written there the rest of each module it generates: the evidence shows each "
        "one, or says why MAGE generates none."
    ) in text


def test_an_instruction_comes_first_in_the_message():
    assert _turn().message(PAYMENTS, FACTS, "Fix it.").startswith("Fix it.\n\n")


def test_the_root_s_message_says_it_is_the_system():
    assert "Your part is the system itself." in _turn().message(ROOT, FACTS, "")
    assert "Your part is the system itself." not in _turn().message(PAYMENTS, FACTS, "")


# --- the instructions ----------------------------------------------------------------------------


def test_the_instructions_say_what_code_writes_and_that_the_agent_may_not_change_it():
    for rule in (
        "**`<N>Fill.tla`, the one file of each module you write.**",
        "A write to one of its files is refused, and MAGE writes them over all the same: write "
        "only the `Fill` files.",
        "The order of the steps is the model's, by construction",
    ):
        assert rule in INSTRUCTIONS
    # the agent may not write MAGE's files, and its checks see them as code writes them, so it is
    # never shown `spec-generated-changed` (test_derivation_flow.py: a generated file the agent
    # changed is checked as code writes it)
    assert "spec-generated-changed" not in INSTRUCTIONS


def test_the_instructions_name_the_run_module_s_operators_as_the_generator_writes_them():
    # skeleton.py and compose.py write Init, PartNext, EnvNext and Spec; no operator Next
    assert "`Init`, `PartNext` (the model's steps and yours), `EnvNext` and `Spec`;" in INSTRUCTIONS
    assert "`Init`, `Next`, `Spec`" not in INSTRUCTIONS


def test_the_instructions_send_the_agent_to_the_code_from_the_evidence_and_beyond():
    assert "`evidence` lists your part's code files" in INSTRUCTIONS
    assert "read further wherever you need to" in INSTRUCTIONS
    assert "Nothing runs the repository's code" in INSTRUCTIONS


def test_the_instructions_say_where_to_split_a_step():
    assert (
        "Split a step wherever another request can come between two of its reads and writes: a "
        "load and a store of shared state (`_counter += 1` is both), a read again after a store, "
        "a call whose reply can be lost."
    ) in INSTRUCTIONS


def test_the_instructions_give_both_frame_forms_for_an_agents_own_action():
    # genVars includes attr_* variables; AgentKeepsGenerated holds UNCHANGED structVars
    assert "(`UNCHANGED genVars`; only the `attr_` variables are yours to set)" not in INSTRUCTIONS
    for rule in (
        "`structVars` is every generated variable except the `attr_` variables, while `genVars` "
        "includes the `attr_` variables too",
        "an action of your own that sets no `attr_` variable writes `UNCHANGED genVars`",
        "one that sets an `attr_` variable writes `UNCHANGED structVars` and leaves every other "
        "`attr_` variable unchanged",
        "never `UNCHANGED genVars`",
    ):
        assert rule in INSTRUCTIONS


def test_the_instructions_say_to_write_each_effect_last():
    assert "**Write each action's effect last:**" in INSTRUCTIONS
    assert (
        "write `UNCHANGED agentVars` only as the last conjunct of an action, as the stub does: TLC "
        "refuses it before every other variable has its next value."
    ) in INSTRUCTIONS


def test_the_instructions_say_how_to_set_the_attribute_a_decision_reads():
    for rule in (
        "**Set the attribute a decision reads.**",
        "the generated actions after it read `attr_<A>_<name>[p]`",
        "only the step before the decision sets it, in its Effect",
        "`spec-decision-unset`",
        "choose it there once, `\\E v \\in BOOLEAN`",
        "never set it to one value",
        "`TRUE (* free choice: ... *)`",
        f"```\n{DECISION_FORM}```",
    ):
        assert rule in INSTRUCTIONS, rule


def test_the_instructions_say_that_every_exit_of_a_way_in_is_owed():
    for rule in (
        "**Account for every exit of a way in.**",
        "a `return`, a throw, a `catch` or `except`, or its last statement",
        '`\\* @exit-not-modelled <path> <symbol> "<the line>" "<why>"`',
        "`spec-exit-unaccounted`",
        "on which path does the code leave here, and what does it answer?",
    ):
        assert rule in INSTRUCTIONS, rule


def test_the_instructions_tie_every_element_to_the_model_and_to_the_code_with_a_quote():
    for rule in (
        "`\\* @model <element> <qualified name of a model element>`",
        '`\\* @code <element> <path> <symbol> "<quote>"`',
        "a quote copied from inside that symbol: the line where the element happens",
        '`\\* @bound <constant> "<reason>"`',
    ):
        assert rule in INSTRUCTIONS


def test_the_instructions_state_each_property_with_a_requirement_or_as_unstated():
    for rule in (
        "A property is an operator of your `Fill` that no other operator uses",
        "`\\* @requirement <property> <requirement usage>`",
        '`\\* @unstated <property> "<why no file states it>"`',
        '`\\* @says <property> "<the requirement, in one sentence>"`',
        "`\\* @premise <property> <operator>`",
    ):
        assert rule in INSTRUCTIONS


def test_the_instructions_set_bounds_and_name_each_assumption_as_a_scenario():
    for rule in (
        "`Bound_<constant> == ...`",
        '`\\* @assumption <scenario> "<why the code allows it>"`',
        "`Scenario_<scenario>_<constant> == ...`",
        "(`spec-check-incomplete`)",
    ):
        assert rule in INSTRUCTIONS


def test_the_instructions_leave_the_base_bounds_of_the_generated_constants_to_code():
    """`mtk-dq6.49`: code bounds `Req` and each `<A>Inst` in the state module (one request, one
    instance); the agent sets more only in a scenario, and never defines them."""
    assert (
        "MAGE bounds `Req` and each `<A>Inst` itself, in `<N>State.tla`: one request and one "
        "instance of each action, the fewest that run every action. Never define "
        "`Bound_Req` or `Bound_<A>Inst`"
    ) in INSTRUCTIONS
    assert (
        "a scenario of two at once sets both, `Scenario_<s>_Req` and `Scenario_<s>_<A>Inst`"
    ) in INSTRUCTIONS
    assert 'Bound_Req == {"r1", "r2"}' not in INSTRUCTIONS
    assert "Bound_IssueInvoiceInst" not in INSTRUCTIONS


def test_the_instructions_say_a_scenario_runs_only_the_actions_it_names():
    """Q1 (ADR 0059): code writes every cfg, and a scenario that raises one action's instances
    runs none of the others, so one that means two ways in at once names both; the form's
    scenario example says so too."""
    assert (
        "MAGE writes every cfg, and a scenario is your only lever on what a check runs."
    ) in INSTRUCTIONS
    assert (
        "a scenario that means two different ways in at once (a charge and a refund) names both: "
        "`Scenario_<s>_ChargeOrderInst` and `Scenario_<s>_RefundInst`."
    ) in INSTRUCTIONS
    assert "A scenario runs only the actions it names" in FORM


def test_the_instructions_say_which_run_must_take_each_step():
    """A step of the model must be taken in the base run; an action of the agent's own, in the
    base run or a scenario (a fault it models as an assumption is taken where that allows it)."""
    for rule in (
        "every step of the model must be taken in the base run (`spec-step-unreached`)",
        "an action of your own must be taken in the base run or in one of your scenarios",
    ):
        assert rule in INSTRUCTIONS


def test_the_instructions_read_each_test_as_an_outcome_or_say_why_not():
    for rule in (
        '`\\* @test <outcome> <test path> <test function> "<quote>"`',
        "`Outcome_<outcome> == ...`",
        '`\\* @not-a-test-outcome <test path> "<reason>"`',
    ):
        assert rule in INSTRUCTIONS


def test_the_instructions_word_the_boundary_rule_as_the_evidence_does():
    assert (
        "For each call the evidence lists into or out of your part, one action of yours cites "
        "one end of it with `@code`, or "
        '`\\* @not-specified <source symbol> <target symbol> "<why the specification leaves it '
        'out>"` says why not; the checks report a call with neither (`spec-boundary-unanswered`).'
    ) in INSTRUCTIONS


def test_the_instructions_give_the_way_out_of_a_part_with_nothing_to_specify():
    assert '`\\* @nothing "<reason>"`' in INSTRUCTIONS
    # a Fill that says it is checked for nothing else, its tags included (test_spec_checked.py)
    assert (
        "MAGE then checks nothing else of the module, and records the part as not specified."
    ) in INSTRUCTIONS
    assert "but its tags" not in INSTRUCTIONS
    # a form MAGE does not follow is no problem of the turn (rulings R30): MAGE says it
    assert "spec-form-unsupported" not in INSTRUCTIONS
    assert (
        "A form of the model the generated module does not follow is not yours to answer: MAGE "
        "writes no files for it and records the part as not specified, with the reason."
    ) in INSTRUCTIONS


def test_the_instructions_say_a_composition_leaves_out_a_piece_that_says_nothing():
    # rulings R36: the generator composes the pieces that are specified, and one that says
    # `@nothing` is left out, its ports open as an outside part's are
    assert (
        "the modules of the pieces that are specified composed, each connection one shared channel"
    ) in INSTRUCTIONS
    assert (
        "A piece whose `Fill` says `@nothing` is left out of it, and its ports are open, as an "
        "outside part's are; a part none of whose pieces is specified is recorded as not "
        "specified, and has no file to write."
    ) in INSTRUCTIONS
    assert "the pieces' modules composed" not in INSTRUCTIONS


def test_the_instructions_name_the_environment_as_the_generated_module_writes_it():
    assert "`env_<port>_<element>`" in INSTRUCTIONS
    assert "`env_<port>`" not in INSTRUCTIONS
    assert "`Budget_<port>_<element>`" in INSTRUCTIONS
    assert "`MaxRepeats`" in INSTRUCTIONS
    assert "`Bound_MaxRepeats`" in INSTRUCTIONS


def test_the_instructions_close_with_the_triage_rule():
    text = INSTRUCTIONS
    assert "a violated property is reported, never a fault of your work" in text
    assert "Never weaken a property to make it hold." in text
    assert (
        "Before you say the code has the fault, go through the trace step by step and find, in "
        "the code, the guard that would stop each step: where the code has it, the specification "
        "lacks it, so model it"
    ) in text
    assert text.index("## When a property is violated") > text.index("## How to write a `Fill`")


def test_the_instructions_say_how_this_work_is_checked_and_nothing_of_writing_sysml():
    for rule in (
        "Edit only your `Fill` files.",
        "`check` runs MAGE's quick checks over your working folder as it is now, with MAGE's own "
        "files written again as they will be: that SANY reads every module of your "
        "specification, and the rules of the tags, with no TLC run.",
        "`submit` runs the full checks, the same with TLC's check under each cfg",
        "MAGE holds your work to each problem that lies in your `Fill` files or in no file.",
        "Notes: what you write in your notes file, with `notes`, later agents read as true.",
        "Do not paste your files into it: the review is handed your files as they are on disk",
    ):
        assert rule in INSTRUCTIONS
    for untrue in (
        "`check_model`",
        "every part and port definition has a `doc`",
        "in a piece of work that connects pieces",
    ):
        assert untrue not in INSTRUCTIONS


def test_the_instructions_show_the_form_and_write_no_sysml():
    assert FORM in INSTRUCTIONS
    assert "Write no SysML in this piece of work" in INSTRUCTIONS


# --- deciding what to specify, and Specular's skills (plan "extraction", E2) --------------------


def test_the_instructions_say_which_skills_the_turn_has_and_that_its_text_governs_first():
    text = INSTRUCTIONS
    skills = text.index("## Reference skills")
    assert skills < text.index("## Decide what to specify, before you write")
    section = text[skills : text.index("## Decide what to specify")]
    for rule in (
        "You have two MAGE skills, `mage-spec-generation` and `mage-code-analysis`, in MAGE's "
        "skills folder named above, each in the folder of its name:",
        "`mage-code-analysis`: read `mage-code-analysis/references/deciding-what-to-specify.md`",
        "`mage-spec-generation`: read `mage-spec-generation/references/writing-a-fill.md` for "
        "steps 3\u20135",
        "Where this text and a skill differ, this text governs.",
    ):
        assert rule in section, rule
    assert "examples/" not in section
    assert "Specular" not in section


def test_the_instructions_decide_what_to_specify_before_the_writing():
    text = INSTRUCTIONS
    decide = text.index("## Decide what to specify, before you write")
    assert decide < text.index("## How to write a `Fill`")
    for rule in (
        "decide what of it is worth checking step by step and what is not, each with a reason.",
        "It is worth it where the order of things matters:",
        "It is not worth it where one request does its work alone with nothing shared",
        "Group what can go wrong by mechanism, not by file: a scenario is one way the code lets "
        "requests interleave or fail",
        "and its assumption says why the code allows it.",
    ):
        assert rule in text[decide:], rule


def test_the_instructions_write_each_decision_where_mage_keeps_it_and_keep_no_brief():
    for rule in (
        "Write each decision where MAGE keeps it, in your `Fill`:",
        "each scenario, as an `@assumption` and its `Scenario_…` bounds (step 8);",
        "a property no document states, with `@unstated` and `@says` (step 7);",
        "a part with nothing worth it, with `@nothing` and its reason (step 11), though a "
        "definition MAGE generates no module for gets no `Fill` at all, as above.",
        "What you leave out inside your part, your summary says, with why.",
        "MAGE keeps no brief, analysis report or list of suspected defects: the tags are the "
        "decision.",
    ):
        assert rule in INSTRUCTIONS, rule
    assert "what of your part you left out and why" in INSTRUCTIONS


def test_the_instructions_word_a_boundary_call_left_out_as_the_boundary_rule_counts_it():
    # holds._boundary: a call is answered when an action cites either end, and a `@not-specified`
    # of such a call is `statement-unneeded` ("an action of the part cites it")
    assert (
        "a call across your boundary that no action of yours cites at either end, with "
        "`@not-specified` and its reason (step 10); a call one of whose ends an action already "
        "cites is answered, and a `@not-specified` for it is refused as not needed, so what you "
        "leave out of it your summary says;"
    ) in INSTRUCTIONS
    assert "a call across your boundary you leave out, with `@not-specified`" not in INSTRUCTIONS


def test_the_instructions_say_what_mage_has_in_place_of_what_a_skill_names():
    text = INSTRUCTIONS
    lacks = text.index("## MAGE's specification environment")
    assert text.index("## How to write a `Fill`") < lacks < text.index("## When a property is")
    for rule in (
        'A citation is `@code <element> <path> <symbol> "<quote>"` inside a kept file of the '
        "repository, never a line number.",
        "MAGE generates `<N>State.tla`, `<N>.tla`, and every `.cfg` file: you write "
        "`<N>Fill.tla` only (and `<Piece>Fill.tla` for any piece modelled in place).",
        "Model faults explicitly with your own bounded fault counters (`0` in `Bound_…`, raised "
        "in `Scenario_…` with `@assumption`), and a property about such a fault names no "
        "`@premise` (step 7).",
        "You run no TLC and no shell: `submit` runs every check;",
        "There is no git history, no issue tracker, no network, and no helper agents:",
    ):
        assert rule in text[lacks:], rule
    assert "specular" not in text.lower()
    # said once, in the deciding step
    assert "There is no modeling brief, defect ledger or analysis report to write" not in text


def test_the_instructions_check_a_premise_on_the_base_bounds_alone():
    # configs.configs builds each premise cfg on the base bounds, never a scenario's
    for rule in (
        "and the premise must be reachable under the base bounds: MAGE checks it there, with no "
        "scenario's bounds.",
        "A property whose premise only a scenario makes true (a reply lost, two requests at once) "
        "names no `@premise`: it is checked under that scenario as every property is, and your "
        "summary says that its premise is the scenario's.",
        "a property about such a fault names no `@premise` (step 7).",
    ):
        assert rule in INSTRUCTIONS, rule


def test_the_instructions_say_what_a_verdict_on_an_eventuality_means_with_no_fairness():
    # skeleton.py and compose.py write `Spec == Init /\ [][PartNext \/ EnvNext]_vars`: no fairness;
    # a violated eventuality is a verdict, never a problem (test_spec_verdicts_on_real_tlc.py)
    for rule in (
        "MAGE's `Spec` has no fairness: a run may stop in any state.",
        "a property that something eventually happens (`<>`, `~>`) is violated wherever a run can "
        "stop before it happens, and that verdict says only that nothing in the specification "
        "forces the step, never that the code does not take it.",
        "Write no fairness, `LiveSpec`, symmetry or view: MAGE's cfgs use none, and an operator no "
        "other operator uses is a property to MAGE.",
    ):
        assert rule in INSTRUCTIONS, rule
    assert "is reported violated by stuttering" not in INSTRUCTIONS


# --- the rubric ----------------------------------------------------------------------------------


def test_the_rubric_judges_quotes_splits_assumptions_and_unstated_sentences():
    for rule in (
        "Each `@code` quote shows what its element does: read the file",
        "Each step the agent split matches the code",
        "Each `@assumption`'s reason is true of the code",
        "Each `@says` sentence says what its operator checks",
    ):
        assert rule in RUBRIC


def test_the_rubric_judges_the_decisions_of_what_to_specify():
    for rule in (
        "What the `Fill` specifies is where the order of things matters in the code",
        "each scenario is one mechanism of the code, whatever files it spans",
        "Each `@nothing`, `@not-specified`, `@not-a-test-outcome` and `@bound` reason is true of "
        "the code.",
        "The summary says what of the part the agent left out, and why.",
    ):
        assert rule in RUBRIC, rule


def test_the_rubric_holds_mage_s_text_over_a_skill_and_reads_a_verdict_with_its_assumptions():
    for rule in (
        "MAGE's text governs where a skill differs: never ask for a line-number citation",
        "The summary reads each verdict with its assumptions: MAGE's specification has no "
        "fairness, so a violated eventuality (`<>`, `~>`) says only that nothing forces the step, "
        "never that the code does not take it.",
        "A property whose condition or `@premise` excludes a code path backed by the part's code, "
        "or a guard or atomic step that hides an interruptible window in the code without a "
        "`@code` tie to a real lock or guard, is a `fidelity` objection.",
    ):
        assert rule in RUBRIC, rule
    # a violated property is a finding, never a fault of the work (verdicts.run_problems)
    assert "eventually happens (`<>`, `~>`) does not pass" not in RUBRIC


def test_the_rubric_judges_no_count_and_never_asks_to_weaken_a_property():
    assert "never judge a count" in RUBRIC
    assert "never ask for a property to be weakened" in RUBRIC


def test_the_rubric_names_the_agent_s_files_and_every_other_spec_file_as_mage_s():
    assert "`/Bookshop/Billing/BillingFill.tla`" in RUBRIC
    assert "every other `.tla` and `.cfg` file there is MAGE's" in RUBRIC


def test_the_instructions_and_the_rubric_send_both_to_the_generated_modules_in_the_evidence():
    assert f'"{GENERATED_TITLE}"' in INSTRUCTIONS
    assert f'"{GENERATED_TITLE}"' in RUBRIC
    assert "After MAGE's exact checks, your first messages hold the modules" not in RUBRIC


def test_the_instructions_say_a_definition_mage_generates_nothing_for_gets_no_fill():
    assert (
        "where it names a definition MAGE generates no module for, with why, write no `Fill` for "
        "it and say so in your summary"
    ) in INSTRUCTIONS


def test_the_rubric_leaves_the_fill_s_fit_to_the_generated_modules_to_the_exact_checks():
    for rule in (
        "That each `Fill` fits the modules MAGE generates (SANY reads them together, TLC's checks "
        "finish and take every step, the hold) is what MAGE's exact checks establish",
        "never refuse the work because you cannot run SANY or TLC yourself",
        "Judge what code cannot",
    ):
        assert rule in RUBRIC


def test_the_rubric_never_asks_for_the_modules_of_a_definition_mage_generates_none_of():
    assert (
        "A definition MAGE generates no module for is not specified: never ask for its modules, "
        "nor for a `Fill` of it"
    ) in RUBRIC


def test_a_mismatch_of_model_and_code_the_turn_cannot_repair_is_said_in_the_summary():
    assert (
        "A mismatch between the model and the code that this piece of work cannot repair in "
        "its `Fill` files"
    ) in RUBRIC
    assert "never ask for a request" in RUBRIC
    assert "each mismatch between the model and the code that your `Fill` cannot repair" in (
        INSTRUCTIONS
    )


def test_the_rubric_holds_only_the_agent_s_own_splits_to_the_code():
    assert (
        "A generated step is the model's: never ask for one to be split or merged with another"
    ) in RUBRIC


# --- the shape of the texts ----------------------------------------------------------------------


@pytest.mark.parametrize("text", BOTH)
def test_the_word_component_appears_only_in_the_rule_against_it(text: str):
    assert text.count("component") == text.count('never "component"')


@pytest.mark.parametrize("text", BOTH)
def test_no_line_of_the_texts_ends_in_white_space(text: str):
    assert not any(line.endswith((" ", "\t")) for line in text.splitlines())


@pytest.mark.parametrize("text", BOTH)
def test_each_paragraph_outside_the_form_reaches_the_agent_as_one_line(text: str):
    prose = text.replace(FORM, "")
    assert " \\\n" not in prose
    assert all(len(line) > 100 or not line.endswith(",") for line in prose.splitlines())


def test_the_turn_runs_its_agent_only_when_mage_generates_a_module_for_it():
    # rulings R39, point 3: a turn whose definitions MAGE writes no module for has nothing for
    # an agent to write, and is skipped with the reasons
    assert _turn().runs_when == "MAGE generates a module"


def test_the_rubric_holds_a_fault_in_a_pieces_fill_to_the_result_s_again():
    assert (
        "A fault in the `Fill` of one of the part's pieces with an agent of its own lies in "
        "another piece of work's file: the agent names that piece in `again`, with an instruction"
    ) in RUBRIC
    assert "never ask for a request, which the result cannot carry" not in RUBRIC


def test_your_result_says_what_again_is_for():
    assert (
        "`again` names each of your part's own pieces with an agent of its own whose `Fill` "
        "must change, with an instruction precise enough to act on"
    ) in INSTRUCTIONS


def test_the_turn_names_each_retained_skill_reference_and_carries_no_skill_files() -> None:
    """No inline `skill_files` are pasted anymore; the stage instructions name the retained
    reference files in the packaged skill folders."""
    assert "skill_files" not in {field.name for field in fields(Turn)}
    turn = SPECIFICATION.after
    assert turn is not None
    for path in (
        "mage-spec-generation/references/writing-a-fill.md",
        "mage-spec-generation/references/faults-and-bounds.md",
        "mage-spec-generation/references/properties.md",
        "mage-spec-generation/references/counterexample-triage.md",
        "mage-code-analysis/references/deciding-what-to-specify.md",
        "mage-code-analysis/references/shared-state.md",
        "mage-code-analysis/references/messages-between-parts.md",
        "mage-code-analysis/references/state-machines.md",
    ):
        assert f"`{path}`" in turn.instructions
    assert turn.pointers == (
        ("spec-premise-unreached", "mage-spec-generation/references/properties.md"),
        ("spec-step-unreached", "mage-spec-generation/references/properties.md"),
        ("spec-check-incomplete", "mage-spec-generation/references/faults-and-bounds.md"),
        ("spec-check-unfinished", "mage-spec-generation/references/faults-and-bounds.md"),
    )


def test_the_instructions_say_a_part_with_pieces_writes_its_own_actions_fill_as_a_leafs():
    # rulings R40, executable support
    text = SPECIFICATION.after.instructions if SPECIFICATION.after else ""
    assert "**`<N>Own`**" in text
    assert "`<N>OwnFill.tla`, which you write as a leaf's" in text
    assert "the code no piece holds is its own module's to answer" in text


# --- what a specification owes (rulings R43) -----------------------------------------------------


def test_the_instructions_say_what_is_owed_in_the_deciding_step() -> None:
    deciding = INSTRUCTIONS.split("## Decide what to specify, before you write")[1].split("## ")[0]

    assert "owed, not chosen" in deciding
    assert '\\* @no-property <requirement> "<reason>"' in deciding
    assert "what must stay distinct or consistent when two of its writers run at once" in deciding
    assert "\\* @shared <variable> <property>" in deciding
    assert '\\* @no-invariant <variable> "<reason>"' in deciding
    assert '\\* @one-at-a-time <variable> <path> <symbol> "<quote>" "<reason>"' in deciding


def test_the_rubric_holds_the_reasons_of_what_is_owed_to_the_code() -> None:
    assert "`@no-property`, `@no-invariant`, `@one-at-a-time`" in RUBRIC
    assert "each `@shared` property asks what two writers must keep distinct" in RUBRIC


# petclinic-4 (2026-11-30): objections 4, 5 and 11 asked for a `@not-specified` for a call inside
# the part, which the checks refuse as `statement-unneeded`.


def test_the_rubric_says_a_call_inside_the_part_owes_no_statement_and_is_no_objection() -> None:
    said = "A call inside the part (both of its ends in the part's code) needs no `@not-specified`"
    assert said in RUBRIC
    assert "its absence is no objection" in RUBRIC


def test_the_instructions_say_a_call_inside_the_part_needs_no_citation_and_no_statement():
    assert "A call inside your part (both of its ends in your part's code) needs neither" in (
        INSTRUCTIONS
    )


# --- a test's outcome says what the test asserts (`mtk-dq6.42`) ----------------------------------


def test_the_instructions_say_an_outcome_reads_the_value_its_assertion_is_about() -> None:
    step = INSTRUCTIONS.split("9. **Read each of your part's own test files as an outcome.**")[1]
    step = step.split("10. **")[0]

    assert "reads a value of your state that the assertion is about" in step
    assert "not only that a step was reached" in step
    assert "the database's behaviour or a framework's" in step
    assert '\\* @not-expressible <outcome> "<reason>"' in step


def test_the_rubric_holds_an_outcome_to_what_its_test_asserts() -> None:
    assert "Each `Outcome_` reads the value its test's assertion checks" in RUBRIC
    assert "each `@not-expressible` reason is true" in RUBRIC


def test_the_instructions_say_that_what_is_left_open_is_codes_to_state():
    """`mtk-dq6.49`: a turn that ends owing obligations ends with them stated open by code."""
    assert (
        "If your work ends with your files valid and an obligation still owed, MAGE states it "
        'open in your Fill (`\\* @open <code> <where> "<problem>"`): a finding of the '
        "specification, which a later piece of work meets. Never write `@open` yourself: MAGE "
        "leaves out "
        "every one you write, and holds your files to every obligation again."
    ) in INSTRUCTIONS


def test_the_instructions_say_what_becomes_of_files_mage_may_not_keep():
    """`mtk-dq6.55`: a turn that ends with its files invalid is put back, and says so."""
    assert (
        "If your work ends with a problem MAGE may not state open (your files do not read, keep "
        "what MAGE generated, or run to their end), MAGE puts back the files as they were before "
        "your work and states that yours were not kept (`@not-kept`), first among the findings: "
        "your specification is then not the part's."
    ) in INSTRUCTIONS


def test_the_instructions_tell_an_error_of_tlc_from_a_check_that_did_not_finish():
    """`mtk-dq6.55`: "incomplete" is a deadline; an error of TLC is its own problem."""
    assert (
        "An error of TLC in a check is `spec-check-error`, with TLC's own words and the cfg: "
        "mend what it names; it is never a matter of bounds."
    ) in INSTRUCTIONS


def test_the_instructions_say_a_checks_own_cfg_past_its_deadline_is_that_checks_alone():
    """`mtk-dq6.55`: the base's deadline is validity; a scenario's or outcome's own is not."""
    assert (
        "A scenario's, a test outcome's or a premise's own cfg that does not finish is "
        "`spec-check-unfinished`: give it smaller bounds of its own; left so, MAGE states it open "
        "and keeps the rest of your specification."
    ) in INSTRUCTIONS


def test_the_instructions_owe_no_exit_the_behavior_answers_and_no_catch():
    """`mtk-dq6.55`: as the behavior owes them."""
    assert (
        "An exit the behavior of the action already answers (its `@Mage::Exit`, or its "
        "`@Mage::ExitNotModelled` with a reason; the evidence marks it) is accounted for, and a "
        "`catch` or `except` is no exit you owe; an exit the behavior left open is still yours."
    ) in INSTRUCTIONS


def test_the_instructions_let_an_outcome_set_its_own_bound():
    """`mtk-dq6.55`: as a scenario does, for an outcome that needs two records to tell apart."""
    assert (
        "An outcome that needs more than code's bounds (two records to tell apart) sets its own, "
        "in its cfg alone: `TestBound_<outcome>_<constant> == ...` (the base keeps code's)."
    ) in INSTRUCTIONS
