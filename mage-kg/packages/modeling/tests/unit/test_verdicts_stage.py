"""The computed `verdicts` pass (plan "Taming the turns", group 4, g4.18; rulings R31): after the
specification pass, code writes into the model what the parts' specifications say. No agent writes
SysML for a specification.

The model is a small shop, built by hand in the shapes the readers give: the system `Shop`
(`Shop.sysml`) has two pieces, `Till`, modelled in place in the system's file, and `Desk`, with a
file of its own (`Shop/Desk.sysml`); each performs one action of one accept and one send, which
the generator follows. A part's specification is given as the runner gives it (`SpecInputs`): its
files, the checker's reading of its module and its runs, built by hand.
"""

import json
from collections.abc import Sequence
from dataclasses import replace

from mage_core.index.graph import CodeGraph
from mage_core.specs import SpecFile, SpecOperator, SpecReading, SpecRun, TraceStep
from mage_core.sysml import (
    DirectedFeature,
    ElementKind,
    ModelElement,
    ModelFacts,
    Perform,
    PortTyping,
    Step,
    Succession,
    SysmlDocument,
)
from mage_modeling.checks import CheckInput, exact_checks
from mage_modeling.recipe import Pass, check_recipe
from mage_modeling.specs import PartSpec, SpecInputs
from mage_modeling.specs.checked import spec_parts
from mage_modeling.stages import RECIPE, STAGES, VERDICTS
from mage_modeling.stages.verdicts import specification_findings, verdicts_documents

SHOP_FILE = "Shop.sysml"
DESK_FILE = "Shop/Desk.sysml"
REQUIREMENTS_FILE = "Shop/Requirements.sysml"
SPECIFICATIONS_FILE = "Shop/Specifications.sysml"
SHOP = "Shop::Shop"
TILL = "Shop::Till"
DESK = "Desk::Desk"
RING = "Shop::Ring"
GREET = "Desk::Greet"
GREETED = "ShopRequirements::greeted"


def element(name: str, kind: ElementKind, document: str) -> ModelElement:
    return ModelElement(name, kind, document, None, None, (), ())


def leaf(part: str, action: str, port_def: str, port: str, document: str, item: str) -> ModelFacts:
    """One leaf: a part that performs one action, which takes an item in through its port and
    sends one back."""
    package = part.split("::", 1)[0]
    return ModelFacts(
        elements=(
            element(port_def, "port def", document),
            element(action, "action def", document),
            element(part, "part def", document),
            element(f"{part}::{port}", "port", document),
        ),
        libraries=frozenset(),
        ports=(
            PortTyping(f"{action}::{port}", port_def, False),
            PortTyping(f"{part}::{port}", port_def, False),
        ),
        directed=(
            DirectedFeature(port_def, "asked", "in", "item", f"{package}::{item}"),
            DirectedFeature(port_def, "answered", "out", "item", f"{package}::{item}"),
            DirectedFeature(action, port, "in", "port", port_def),
        ),
        performs=(Perform(part, f"{part}::run", action, ((port, f"{part}::{port}"),)),),
        steps=(
            Step(action, "take", "accept", f"{action}::{port}", f"{package}::{item}", "asked"),
            Step(action, "give", "send", f"{action}::{port}", None, sends=f"new {package}::{item}"),
        ),
        successions=(
            Succession(action, "start", "take", False),
            Succession(action, "take", "give", False),
            Succession(action, "give", "take", False),
        ),
    )


TILL_FACTS = leaf(TILL, RING, "Shop::OrderPort", "orders", SHOP_FILE, "Order")
DESK_FACTS = leaf(DESK, GREET, "Desk::VisitPort", "visits", DESK_FILE, "Visit")
FACTS = ModelFacts(
    elements=(
        element("Shop", "package", SHOP_FILE),
        element(SHOP, "part def", SHOP_FILE),
        element("Shop::Shop::till", "part", SHOP_FILE),
        element("Shop::Shop::desk", "part", SHOP_FILE),
        element("Desk", "package", DESK_FILE),
        *TILL_FACTS.elements,
        *DESK_FACTS.elements,
        element("ShopRequirements::Greeted", "requirement def", REQUIREMENTS_FILE),
        element(GREETED, "requirement", REQUIREMENTS_FILE),
    ),
    libraries=frozenset(),
    references=(
        ("Shop::Shop::till", TILL),
        ("Shop::Shop::desk", DESK),
        (GREETED, "ShopRequirements::Greeted"),
    ),
    ports=(*TILL_FACTS.ports, *DESK_FACTS.ports),
    directed=(*TILL_FACTS.directed, *DESK_FACTS.directed),
    performs=(*TILL_FACTS.performs, *DESK_FACTS.performs),
    steps=(*TILL_FACTS.steps, *DESK_FACTS.steps),
    successions=(*TILL_FACTS.successions, *DESK_FACTS.successions),
)
DOCUMENTS = (
    SysmlDocument(SHOP_FILE, "package Shop { }\n"),
    SysmlDocument(DESK_FILE, "package Desk { }\n"),
    SysmlDocument(REQUIREMENTS_FILE, "package ShopRequirements { }\n"),
)

DESK_FILL = """\
---- MODULE DeskFill ----
EXTENDS DeskState
\\* @requirement Welcomed ShopRequirements::greeted
\\* @unstated OneClerk "No file says the desk has one clerk; greet serves one visit at a time."
\\* @says OneClerk "The desk greets one visitor at a time."
\\* @assumption crowd "two visitors at once"
Welcomed == TRUE
OneClerk == TRUE
====
"""


def an_operator(name: str) -> SpecOperator:
    return SpecOperator(name, 0, 1, frozenset(), frozenset(), frozenset())


def a_run(config: str, outcome: str = "holds", violated: str | None = None) -> SpecRun:
    trace = (
        (
            TraceStep("Initial predicate", {"step_Greet": '"start"'}),
            TraceStep("Greet_take", {"step_Greet": '"take"'}),
        )
        if outcome == "violated"
        else ()
    )
    return SpecRun(
        config,
        outcome,  # type: ignore[arg-type]
        violated,
        None if violated is None else "invariant",
        trace,
        {},
        7,
        5,
        2,
        0.1,
        "",
    )


def a_spec(
    part: str,
    module: str,
    folder: str,
    fill: str,
    operators: Sequence[str] = (),
    runs: Sequence[SpecRun] = (),
) -> PartSpec:
    files = (
        SysmlDocument(f"{folder}/{module}.tla", f"---- MODULE {module} ----\n====\n"),
        SysmlDocument(f"{folder}/{module}Fill.tla", fill),
    )
    reading = SpecReading(module, (), (), (), tuple(an_operator(o) for o in operators))
    return PartSpec(part, module, files, reading, (), tuple(runs))


def specs_of(*parts: PartSpec) -> SpecInputs:
    return SpecInputs(tuple(parts), CodeGraph((), ()), {}, {})


def test_a_specification_case_uses_a_safe_subject_name_for_a_reserved_lowered_part() -> None:
    facts = leaf(
        "Action::Action",
        "Action::Glow",
        "Action::SignalPort",
        "signals",
        "Shop/Action.sysml",
        "Signal",
    )
    spec = a_spec("Action::Action", "Action", "Shop/Action", "", (), (a_run("Action"),))

    written = verdicts_documents(facts, DOCUMENTS, specs_of(spec))

    assert "subject action2 : Action::Action;" in the_file(written, SPECIFICATIONS_FILE)


DESK_SPEC = a_spec(
    "Desk::Desk",
    "Desk",
    "Shop/Desk",
    DESK_FILL,
    ("Welcomed", "OneClerk"),
    (a_run("Desk"), a_run("Desk_crowd", "violated", "OneClerk")),
)
NOTHING = '\\* @nothing "The till only rings up what the desk sends it."\n'
TILL_SPEC = a_spec(TILL, "Till", "Shop", f"---- MODULE TillFill ----\n{NOTHING}====\n")
SHOP_SPEC = a_spec(SHOP, "Shop", "Shop", "---- MODULE ShopFill ----\n====\n", (), ())


def the_file(written: Sequence[SpecFile], path: str) -> str:
    (text,) = [file.text for file in written if file.path == path]
    return text


# --- the stage and its place --------------------------------------------------------------------


def test_the_verdicts_pass_is_computed_at_the_root_after_the_specification_pass() -> None:
    names = [one.name for one in RECIPE.passes]
    assert names[names.index("specification") + 1] == "verdicts"
    assert RECIPE.passes[names.index("verdicts")] == Pass("verdicts", ("verdicts",), "root")
    assert STAGES["verdicts"] is VERDICTS
    assert VERDICTS.needs == frozenset({"specification"})
    assert VERDICTS.gives == frozenset({"verdicts"})
    assert (VERDICTS.before, VERDICTS.after) == (None, None)
    assert VERDICTS.compute is verdicts_documents
    check_recipe(RECIPE, STAGES, skills=frozenset({"mage-spec-generation", "mage-code-analysis"}))


# --- what it writes -----------------------------------------------------------------------------


def test_a_model_with_no_specifications_given_gives_no_document() -> None:
    assert verdicts_documents(FACTS, DOCUMENTS, None) == ()


def test_a_way_in_the_specification_pass_left_with_no_specification_is_stated() -> None:
    """A computed pass has no agent to send back: every part that performs a way in no
    specification covers is stated not specified, with why."""
    text = the_file(verdicts_documents(FACTS, DOCUMENTS, specs_of()), SPECIFICATIONS_FILE)

    for part in (DESK, TILL):
        assert (
            f'    @Mage::NotSpecified about {part} {{ reason = "{part} has no specification MAGE '
            'could attach: no specification of it was written in the specification pass."; }\n'
        ) in text


def test_a_specified_leaf_gets_a_case_a_mark_about_its_ways_in_and_a_verdict_of_each_run() -> None:
    text = the_file(verdicts_documents(FACTS, DOCUMENTS, specs_of(DESK_SPEC)), SPECIFICATIONS_FILE)

    assert text.startswith(
        "package ShopSpecifications {\n    verification def DeskSpecification {\n"
    )
    assert (
        '        @Mage::Specification { path = "Shop/Desk/Desk.tla"; module = "Desk";'
        ' config = "Shop/Desk/Desk.cfg"; }\n'
    ) in text
    assert (
        "        @VerificationCases::VerificationMethod"
        " { kind = VerificationCases::VerificationMethodKind::analyze; }\n"
    ) in text
    assert "        subject desk : Desk::Desk;\n" in text
    assert (
        '    @Mage::Specification about Desk::Greet { path = "Shop/Desk/Desk.tla";'
        ' module = "Desk"; config = "Shop/Desk/Desk.cfg"; }\n'
    ) in text
    assert (
        '    @Mage::Verdict about DeskSpecification { config = "Shop/Desk/Desk.cfg";'
        ' result = "holds"; property = "Welcomed"; states = 7; trace = ""; assumptions = ""; }\n'
    ) in text
    assert (
        '    @Mage::Verdict about DeskSpecification { config = "Shop/Desk/Desk_crowd.cfg";'
        ' result = "violated"; property = "OneClerk"; states = 7;'
        ' trace = "Shop/Desk/Desk.Desk_crowd.trace.json"; assumptions = "two visitors at once"; }\n'
    ) in text


def test_a_verdict_states_the_deadline_its_run_was_given() -> None:
    """So that a reader knows the profile it ran under (`checked.PROFILES`): an `unchecked` of
    the `fast` profile's 60 s is not one of the `full` profile's 300 s."""
    timed = replace(DESK_SPEC, deadlines={"Desk": 20.0, "Desk_crowd": 20.0})
    text = the_file(verdicts_documents(FACTS, DOCUMENTS, specs_of(timed)), SPECIFICATIONS_FILE)

    assert (
        '    @Mage::Verdict about DeskSpecification { config = "Shop/Desk/Desk.cfg";'
        ' result = "holds"; property = "Welcomed"; states = 7; trace = ""; assumptions = "";'
        " deadline = 20.0; }\n"
    ) in text


def test_a_stated_property_is_marked_on_the_requirement_it_states_and_verified() -> None:
    text = the_file(verdicts_documents(FACTS, DOCUMENTS, specs_of(DESK_SPEC)), SPECIFICATIONS_FILE)

    assert (
        '    @Mage::Property about ShopRequirements::greeted { module = "Desk";'
        ' operator = "Welcomed"; }\n'
    ) in text
    assert "            verify ShopRequirements::greeted;\n" in text


def test_an_unstated_property_becomes_a_marked_requirement_its_case_verifies() -> None:
    text = the_file(verdicts_documents(FACTS, DOCUMENTS, specs_of(DESK_SPEC)), SPECIFICATIONS_FILE)

    assert (
        "    requirement def DeskOneClerk {\n"
        "        doc /* The desk greets one visitor at a time. */\n"
        '        @Mage::Property { module = "Desk"; operator = "OneClerk"; unstated = "No file'
        ' says the desk has one clerk; greet serves one visit at a time."; }\n'
        "    }\n"
        "    requirement deskOneClerk : DeskOneClerk;\n"
    ) in text
    assert "            verify ShopSpecifications::deskOneClerk;\n" in text


def test_a_violated_verdict_s_counterexample_is_written_beside_its_module() -> None:
    written = verdicts_documents(FACTS, DOCUMENTS, specs_of(DESK_SPEC))

    trace = json.loads(the_file(written, "Shop/Desk/Desk.Desk_crowd.trace.json"))
    assert trace == [
        {"action": "Initial predicate", "state": {"step_Greet": '"start"'}},
        {"action": "Greet_take", "state": {"step_Greet": '"take"'}},
    ]
    assert "Shop/Desk/Desk.Desk.trace.json" not in [file.path for file in written]


def test_the_specifications_trace_is_written_beside_the_attachment() -> None:
    written = verdicts_documents(FACTS, DOCUMENTS, specs_of(DESK_SPEC))

    trace = json.loads(the_file(written, "Shop/Specifications.trace.json"))
    assert {"nodes", "edges"} <= set(trace)


def test_a_part_with_nothing_to_specify_is_stated_not_specified_with_its_agent_s_reason() -> None:
    text = the_file(
        verdicts_documents(FACTS, DOCUMENTS, specs_of(DESK_SPEC, TILL_SPEC)), SPECIFICATIONS_FILE
    )

    assert (
        "    @Mage::NotSpecified about Shop::Till"
        ' { reason = "The till only rings up what the desk sends it."; }\n'
    ) in text
    assert "TillSpecification" not in text


def test_a_leaf_the_generator_does_not_follow_is_stated_not_specified_with_its_reason() -> None:
    forked = replace(
        FACTS,
        steps=(*FACTS.steps, Step(GREET, "split", "fork", None, None)),
        successions=(*FACTS.successions, Succession(GREET, "take", "split", False)),
    )

    text = the_file(verdicts_documents(forked, DOCUMENTS, None), SPECIFICATIONS_FILE)

    (line,) = [line for line in text.splitlines() if "@Mage::NotSpecified about Desk::Desk" in line]
    assert line.endswith('the part is not specified."; }')
    assert "Desk::Greet::split" in line


def test_a_composition_that_holds_a_leaf_not_followed_is_stated_not_specified_too() -> None:
    forked = replace(
        FACTS,
        steps=(*FACTS.steps, Step(GREET, "split", "fork", None, None)),
        successions=(*FACTS.successions, Succession(GREET, "take", "split", False)),
    )

    text = the_file(verdicts_documents(forked, DOCUMENTS, specs_of(SHOP_SPEC)), SPECIFICATIONS_FILE)

    assert (
        '    @Mage::NotSpecified about Shop::Shop { reason = "its piece Desk::Desk is not' in text
    )
    assert "verification def ShopSpecification" not in text


def test_a_composition_none_of_whose_pieces_is_specified_is_stated_not_specified() -> None:
    """Every leaf says `@nothing`, so code composes none and writes no file of the composition
    (rulings R36): it is not specified, with the generator's reason, and owes no Fill."""
    nothing = a_spec(DESK, "Desk", "Shop/Desk", f"---- MODULE DeskFill ----\n{NOTHING}====\n")
    specs = specs_of(nothing, TILL_SPEC)

    text = the_file(verdicts_documents(FACTS, DOCUMENTS, specs), SPECIFICATIONS_FILE)

    assert (
        '    @Mage::NotSpecified about Shop::Shop { reason = "none of its pieces is specified"; }'
    ) in text
    assert "verification def ShopSpecification" not in text
    assert checked(specs, SPECIFYING) == []


def test_a_composition_is_specified_by_its_case_and_covers_its_specified_leaves_ways_in() -> None:
    text = the_file(
        verdicts_documents(FACTS, DOCUMENTS, specs_of(DESK_SPEC, SHOP_SPEC)), SPECIFICATIONS_FILE
    )

    assert "    verification def ShopSpecification {\n" in text
    assert "        subject shop : Shop::Shop;\n" in text
    assert (
        '    @Mage::Specification about Desk::Greet { path = "Shop/Shop.tla"; module = "Shop";'
        ' config = "Shop/Shop.cfg"; }\n'
    ) in text


def test_the_same_model_and_specifications_give_the_same_text() -> None:
    given = specs_of(DESK_SPEC, TILL_SPEC, SHOP_SPEC)
    reversed_ = specs_of(SHOP_SPEC, TILL_SPEC, DESK_SPEC)
    assert verdicts_documents(FACTS, DOCUMENTS, given) == verdicts_documents(
        FACTS, DOCUMENTS, reversed_
    )


# --- what the findings are given ----------------------------------------------------------------


def test_the_findings_are_given_the_verdicts_the_stated_requirements_and_what_is_not_specified():
    found = specification_findings(FACTS, DOCUMENTS, specs_of(DESK_SPEC, TILL_SPEC))

    assert [(v.property, v.result) for v in found.verdicts] == [
        ("OneClerk", "holds"),
        ("Welcomed", "holds"),
        ("OneClerk", "violated"),
        ("Welcomed", "unchecked"),
    ]
    assert found.stated == {("Desk", "Welcomed"): GREETED}
    assert found.not_specified == ((TILL, "The till only rings up what the desk sends it."),)


# --- what holds a specification turn to its parts (rulings R31) ---------------------------------


def checked(
    specs: SpecInputs | None,
    held: frozenset[str],
    facts: ModelFacts = FACTS,
    *,
    part: str | None = None,
) -> list[str]:
    given = CheckInput(
        problems=(),
        facts=facts,
        kept=frozenset(),
        code=frozenset(),
        ids_before={},
        part=part,
        own_agent_pieces=frozenset(),
        model_files=frozenset({"Mage.sysml", *(d.path for d in DOCUMENTS)}),
        held=held,
        specifications=specs,
    )
    return [p.where for p in exact_checks(given) if p.code == "spec-fill-missing"]


SPECIFYING = frozenset({"structure", "behavior", "specification"})


def test_each_part_code_writes_a_specification_for_owes_its_fill_once_the_duty_holds() -> None:
    assert checked(specs_of(), SPECIFYING) == [
        "Shop/Desk/DeskFill.tla",
        "Shop/ShopFill.tla",
        "Shop/TillFill.tla",
    ]


def test_a_fill_written_or_saying_nothing_is_owed_nothing() -> None:
    assert checked(specs_of(DESK_SPEC, TILL_SPEC, SHOP_SPEC), SPECIFYING) == []
    assert checked(specs_of(DESK_SPEC), SPECIFYING) == ["Shop/ShopFill.tla", "Shop/TillFill.tla"]


def test_a_turn_below_the_root_owes_the_fills_of_its_own_part_only() -> None:
    """A turn's specifications are its own part's (the runner checks the Fills in its folder):
    every other part's Fill, written or not, is owed at that part's own turn and in the final
    checks, never at this one, where no agent could write it."""
    assert checked(specs_of(), SPECIFYING, part=DESK) == ["Shop/Desk/DeskFill.tla"]
    assert checked(specs_of(DESK_SPEC), SPECIFYING, part=DESK) == []


def test_no_fill_is_owed_before_the_specification_duty_holds() -> None:
    assert checked(specs_of(), frozenset({"structure", "behavior"})) == []
    assert checked(specs_of(), frozenset()) == []


def test_no_fill_is_owed_when_the_caller_gives_no_specifications() -> None:
    """`None` is a caller that did not say (rulings R34); the runner gives them, empty when no
    part has a Fill, from the specification pass on."""
    assert checked(None, SPECIFYING) == []


def test_a_part_code_does_not_follow_owes_no_fill() -> None:
    forked = replace(
        FACTS,
        steps=(*FACTS.steps, Step(GREET, "split", "fork", None, None)),
        successions=(*FACTS.successions, Succession(GREET, "take", "split", False)),
    )
    assert checked(specs_of(), SPECIFYING, forked) == ["Shop/TillFill.tla"]


def test_a_part_with_pieces_none_of_which_performs_an_action_owes_no_fill() -> None:
    """Code writes a composition once a leaf under it is read, so with no leaf to specify there
    is nothing to compose and no stub is ever written."""
    assert checked(specs_of(), SPECIFYING, replace(FACTS, performs=())) == []


def test_a_fill_saying_nothing_with_an_empty_reason_is_stated_with_that_as_its_reason() -> None:
    """The gate refuses it (`spec-nothing-unreasoned`); were one to reach this pass, its empty
    reason is never written as one: the part is stated with what is wrong."""
    empty = a_spec(TILL, "Till", "Shop", '---- MODULE TillFill ----\n\\* @nothing ""\n====\n')
    written = verdicts_documents(FACTS, DOCUMENTS, specs_of(DESK_SPEC, empty))
    assert (
        '@Mage::NotSpecified about Shop::Till { reason = "Shop::Till has no specification MAGE '
        "could attach: Till's Fill says @nothing with no reason.\"; }"
    ) in the_file(written, SPECIFICATIONS_FILE)


# --- a Fill for a module MAGE did not generate (rulings R39, point 3) ---------------------------

NOT_GENERATED = "spec-fill-not-generated"
FORKED = replace(
    FACTS,
    steps=(*FACTS.steps, Step(GREET, "split", "fork", None, None)),
    successions=(*FACTS.successions, Succession(GREET, "take", "split", False)),
)


def problems_of(
    specs: SpecInputs | None, held: frozenset[str], facts: ModelFacts = FACTS
) -> list[tuple[str, str, str]]:
    given = CheckInput(
        problems=(),
        facts=facts,
        kept=frozenset(),
        code=frozenset(),
        ids_before={},
        part=None,
        own_agent_pieces=frozenset(),
        model_files=frozenset({"Mage.sysml", *(d.path for d in DOCUMENTS)}),
        held=held,
        specifications=specs,
    )
    return [(p.code, p.where, p.message) for p in exact_checks(given) if p.code.startswith("spec")]


def test_a_fill_of_a_part_code_does_not_follow_is_a_problem_that_says_why_and_to_delete_it():
    incomplete = replace(DESK_SPEC, runs=(a_run("Desk", "incomplete"),))

    found = problems_of(specs_of(incomplete, TILL_SPEC, SHOP_SPEC), SPECIFYING, FORKED)

    at_desk = [(c, m) for c, w, m in found if w.split(":")[0] == "Shop/Desk/DeskFill.tla"]
    assert [code for code, _ in at_desk] == [NOT_GENERATED]  # nothing else is held of it
    ((_, message),) = at_desk
    assert message.startswith(
        f"MAGE generates no module for {DESK}, so it is not specified: {GREET}::split is a fork"
    )
    assert "Delete this file" in message
    # Shop, whose piece Desk is not specified, is not composed either: its Fill is one too
    assert (NOT_GENERATED, "Shop/ShopFill.tla") in [(c, w) for c, w, _ in found]


def test_a_fill_of_a_part_with_nothing_to_specify_or_of_no_part_is_a_problem():
    sign = a_spec("Shop::Sign", "Sign", "Shop", "---- MODULE SignFill ----\n====\n")
    ghost = a_spec("Ghost::Ghost", "Ghost", "Shop/Ghost", "---- MODULE GhostFill ----\n====\n")
    lonely = replace(
        FACTS, elements=(*FACTS.elements, element("Shop::Sign", "part def", SHOP_FILE))
    )

    found = problems_of(specs_of(sign, ghost), SPECIFYING, lonely)

    flagged = {where: message for code, where, message in found if code == NOT_GENERATED}
    assert "it performs no action and has no pieces" in flagged["Shop/SignFill.tla"]
    assert "it is no part definition of the model" in flagged["Shop/Ghost/GhostFill.tla"]


def test_a_fill_away_from_where_mage_writes_its_module_is_a_problem():
    astray = a_spec(DESK, "Desk", "Shop", DESK_FILL)  # Desk's module lies in Shop/Desk/

    found = problems_of(specs_of(astray), SPECIFYING)

    (message,) = [
        m for code, where, m in found if code == NOT_GENERATED and where == "Shop/DeskFill.tla"
    ]
    assert "Shop/Desk/DeskFill.tla" in message


def test_a_fill_of_a_module_mage_generates_is_no_such_problem():
    found = problems_of(specs_of(DESK_SPEC, TILL_SPEC, SHOP_SPEC), SPECIFYING)
    assert NOT_GENERATED not in [code for code, _, _ in found]


def test_no_fill_is_held_to_what_mage_generates_before_the_specification_duty_holds():
    assert problems_of(specs_of(DESK_SPEC), frozenset({"structure", "behavior"}), FORKED) == [
        (c, w, m) for c, w, m in problems_of(specs_of(DESK_SPEC), frozenset(), FORKED)
    ]
    assert NOT_GENERATED not in [
        code for code, _, _ in problems_of(specs_of(DESK_SPEC), frozenset(), FORKED)
    ]


# --- a part with pieces that performs an action itself (rulings R40) ------------------------------

OPEN = "Shop::Open"
OPENING = replace(
    FACTS,
    elements=(*FACTS.elements, element(OPEN, "action def", SHOP_FILE)),
    performs=(*FACTS.performs, Perform(SHOP, f"{SHOP}::open", OPEN, ())),
    # a form the skeleton does not follow: the Shop's own actions are left out
    steps=(*FACTS.steps, Step(OPEN, "together", "fork", None, None)),
)


def test_a_composition_whose_part_performs_is_specified_and_states_what_it_leaves_out() -> None:
    text = the_file(
        verdicts_documents(OPENING, DOCUMENTS, specs_of(DESK_SPEC, SHOP_SPEC)), SPECIFICATIONS_FILE
    )

    assert "    verification def ShopSpecification {\n" in text
    (covered,) = [
        line
        for line in text.splitlines()
        if "@Mage::Specification about" in line and 'module = "Shop"' in line
    ]
    assert "Desk::Greet" in covered
    assert OPEN not in covered
    (stated,) = [
        line for line in text.splitlines() if "@Mage::NotSpecified about Shop::Shop" in line
    ]
    assert f"{SHOP}'s own actions ({OPEN}) are not specified: {OPEN}::together is a fork" in stated


def test_the_findings_are_given_the_action_a_composition_leaves_out() -> None:
    found = specification_findings(OPENING, DOCUMENTS, specs_of(DESK_SPEC, SHOP_SPEC))

    # Till, given no specification here, is stated too
    assert [where for where, _ in found.not_specified] == [SHOP, TILL]


# --- the own module of a part with pieces that performs (rulings R40, executable support) --------

OWN_FACTS = leaf(SHOP, OPEN, "Shop::DoorPort", "door", SHOP_FILE, "Visitor")
OPENED = replace(
    FACTS,
    elements=(*FACTS.elements, *(e for e in OWN_FACTS.elements if e.qualified_name != SHOP)),
    ports=(*FACTS.ports, *OWN_FACTS.ports),
    directed=(*FACTS.directed, *OWN_FACTS.directed),
    performs=(*FACTS.performs, *OWN_FACTS.performs),
    steps=(*FACTS.steps, *OWN_FACTS.steps),
    successions=(*FACTS.successions, *OWN_FACTS.successions),
)
SHOP_OWN_SPEC = a_spec(
    SHOP, "ShopOwn", "Shop", "---- MODULE ShopOwnFill ----\n====\n", (), (a_run("ShopOwn"),)
)


def test_the_own_module_of_a_part_with_pieces_is_its_fill_by_name() -> None:
    files = (SysmlDocument("Shop/ShopOwnFill.tla", ""), SysmlDocument("Shop/ShopFill.tla", ""))

    assert spec_parts(files, OPENED) == (
        (SHOP, "Shop", "Shop/ShopFill.tla"),
        (SHOP, "ShopOwn", "Shop/ShopOwnFill.tla"),
    )


def test_a_part_with_pieces_that_performs_owes_its_own_fill_beside_its_compositions() -> None:
    assert checked(specs_of(DESK_SPEC, TILL_SPEC, SHOP_SPEC), SPECIFYING, OPENED) == [
        "Shop/ShopOwnFill.tla"
    ]
    assert (
        checked(specs_of(DESK_SPEC, TILL_SPEC, SHOP_SPEC, SHOP_OWN_SPEC), SPECIFYING, OPENED) == []
    )


def test_an_own_fill_of_a_part_that_performs_nothing_itself_is_not_generated() -> None:
    found = problems_of(specs_of(DESK_SPEC, TILL_SPEC, SHOP_SPEC, SHOP_OWN_SPEC), SPECIFYING)

    flagged = {w: m for c, w, m in found if c == NOT_GENERATED}
    assert list(flagged) == ["Shop/ShopOwnFill.tla"]
    assert f"{SHOP} performs no action itself" in flagged["Shop/ShopOwnFill.tla"]


def test_an_own_fill_of_a_part_that_performs_is_held_as_a_leafs() -> None:
    found = problems_of(
        specs_of(DESK_SPEC, TILL_SPEC, SHOP_SPEC, SHOP_OWN_SPEC), SPECIFYING, OPENED
    )

    assert [w for c, w, _ in found if c == NOT_GENERATED] == []


def test_the_own_module_is_attached_as_a_specification_of_the_parts_own_ways_in() -> None:
    specs = specs_of(DESK_SPEC, TILL_SPEC, SHOP_SPEC, SHOP_OWN_SPEC)
    text = the_file(verdicts_documents(OPENED, DOCUMENTS, specs), SPECIFICATIONS_FILE)

    assert "    verification def ShopOwnSpecification {\n" in text
    assert (
        '    @Mage::Specification about Shop::Open { path = "Shop/ShopOwn.tla"; '
        'module = "ShopOwn"; config = "Shop/ShopOwn.cfg"; }\n'
    ) in text
    (composed,) = [
        line
        for line in text.splitlines()
        if "@Mage::Specification about" in line and 'module = "Shop";' in line
    ]
    assert composed.startswith("    @Mage::Specification about Desk::Greet, Shop::Open {")
    assert "@Mage::NotSpecified about Shop::Shop" not in text


def test_the_findings_are_given_the_tests_a_fill_says_it_cannot_express() -> None:
    """`mtk-dq6.42`: asserted by the test, not expressible in the specification."""
    fill = (
        DESK_FILL
        + '\\* @test greeted tests/test_desk.py test_greets "assert greeted"\n'
        + "\\* @not-expressible greeted \"The greeting is the template engine's, "
        + "not the desk's.\"\n"
    )
    desk = a_spec("Desk::Desk", "Desk", "Shop/Desk", fill, ("Welcomed", "OneClerk"))

    found = specification_findings(FACTS, DOCUMENTS, specs_of(desk, TILL_SPEC))

    assert found.not_expressible == (
        "tests/test_desk.py test_greets: The greeting is the template engine's, not the desk's. "
        "(Shop/Desk/DeskFill.tla)",
    )
