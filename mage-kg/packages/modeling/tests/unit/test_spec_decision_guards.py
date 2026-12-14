"""A decision's guard is kept in the specification (`mtk-dq6.37`): a guard the behavior model
states over what the generator has a variable for is a guard of the generated action, and the
step before the decision may set the attribute it reads.

The facts are built by hand in the shape the real OpenSysML gives for `UpdateOwner` of the first
spring-petclinic run (`OwnerCare.sysml`), cut down:

    action def UpdateOwner {
        in port requests : OwnerWebPort;
        action takeRequest accept request : OwnerWebRequest via requests;
        attribute hasErrors : ScalarValues::Boolean;
        attribute idMatchesRoute : ScalarValues::Boolean;
        action validateOwner;
        decide validation;
        decide routeIdentifier;
        action returnForm send new WebResponse via requests;
        action returnEditRedirect send new WebResponse via requests;
        action setRouteIdAndSave;
        action returnDetailsRedirect send new WebResponse via requests;
        first start then takeRequest;
        first takeRequest then validateOwner;
        first validateOwner then validation;
        first validation if hasErrors then returnForm;
        first validation if not hasErrors then routeIdentifier;
        first routeIdentifier if not idMatchesRoute then returnEditRedirect;
        first routeIdentifier if idMatchesRoute then setRouteIdAndSave;
        ...
    }
"""

from dataclasses import replace

from mage_core.index.graph import CodeGraph
from mage_core.specs import SpecReading
from mage_core.sysml import (
    ActionAttribute,
    DirectedFeature,
    ElementKind,
    ModelElement,
    ModelFacts,
    Perform,
    PortTyping,
    Step,
    Succession,
    SuccessionGuard,
    SysmlDocument,
)
from mage_modeling.evidence import render_specification
from mage_modeling.specs import PartSpec, SpecInputs
from mage_modeling.specs.checked import spec_problems
from mage_modeling.specs.context import spec_context
from mage_modeling.specs.decisions import unset_problems
from mage_modeling.specs.opened import open_statements
from mage_modeling.specs.skeleton import FreeGuard, free_guards, leaf_files, not_followed
from mage_modeling.specs.tags import SpecTags
from mage_modeling.specs.trace import TraceEdge, build_trace
from mage_modeling.stages.verdicts import verdicts_documents

FILE = "PetClinic/OwnerCare.sysml"
PART = "OwnerCare::OwnerCare"
UPDATE = "OwnerCare::UpdateOwner"
PORT = "OwnerCare::OwnerWebPort"
BOOLEAN = "ScalarValues::Boolean"


def element(name: str, kind: ElementKind) -> ModelElement:
    return ModelElement(name, kind, FILE, None, None, (), ())


def plain(source: str, target: str) -> Succession:
    return Succession(UPDATE, source, target, False)


def guarded(source: str, target: str, text: str, reads: tuple[str, str] | None) -> Succession:
    return Succession(
        UPDATE, source, target, True, SuccessionGuard(reads, text.startswith("not "), text)
    )


def send(name: str) -> Step:
    return Step(UPDATE, name, "send", f"{UPDATE}::requests", None, sends="new OwnerCare::Response")


OWNER_CARE = ModelFacts(
    elements=(
        element("OwnerCare", "package"),
        element(PORT, "port def"),
        element(UPDATE, "action def"),
        element(PART, "part def"),
        element(f"{PART}::ownerRequests", "port"),
    ),
    libraries=frozenset(),
    ports=(
        PortTyping(f"{UPDATE}::requests", PORT, False),
        PortTyping(f"{PART}::ownerRequests", PORT, False),
    ),
    directed=(
        DirectedFeature(PORT, "request", "in", "item", "OwnerCare::OwnerWebRequest"),
        DirectedFeature(PORT, "response", "out", "item", "OwnerCare::Response"),
        DirectedFeature(UPDATE, "requests", "in", "port", PORT),
    ),
    performs=(
        Perform(PART, f"{PART}::updateOwner", UPDATE, (("requests", f"{PART}::ownerRequests"),)),
    ),
    steps=(
        Step(
            UPDATE,
            "takeRequest",
            "accept",
            f"{UPDATE}::requests",
            "OwnerCare::OwnerWebRequest",
            "request",
        ),
        Step(UPDATE, "validateOwner", "action", None, None),
        Step(UPDATE, "validation", "decide", None, None),
        Step(UPDATE, "routeIdentifier", "decide", None, None),
        send("returnForm"),
        send("returnEditRedirect"),
        Step(UPDATE, "setRouteIdAndSave", "action", None, None),
        send("returnDetailsRedirect"),
    ),
    successions=(
        plain("start", "takeRequest"),
        plain("takeRequest", "validateOwner"),
        plain("validateOwner", "validation"),
        guarded("validation", "returnForm", "hasErrors", ("", "hasErrors")),
        guarded("validation", "routeIdentifier", "not hasErrors", ("", "hasErrors")),
        guarded(
            "routeIdentifier", "returnEditRedirect", "not idMatchesRoute", ("", "idMatchesRoute")
        ),
        guarded("routeIdentifier", "setRouteIdAndSave", "idMatchesRoute", ("", "idMatchesRoute")),
        plain("returnForm", "takeRequest"),
        plain("returnEditRedirect", "takeRequest"),
        plain("setRouteIdAndSave", "returnDetailsRedirect"),
        plain("returnDetailsRedirect", "takeRequest"),
    ),
    attributes=(
        ActionAttribute(UPDATE, "hasErrors", BOOLEAN),
        ActionAttribute(UPDATE, "idMatchesRoute", BOOLEAN),
    ),
)


def run_text(facts: ModelFacts = OWNER_CARE) -> str:
    assert not_followed(PART, facts) == ()
    return leaf_files(PART, facts).run.text


def operator(text: str, name: str) -> str:
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"{name}("))
    body = [lines[start]]
    for line in lines[start + 1 :]:
        if not line.startswith("    "):
            break
        body.append(line)
    return "\n".join(body)


def enabling(name: str, facts: ModelFacts = OWNER_CARE) -> str:
    """The enabling condition of the generated action `UpdateOwner_<name>`: its first conjunct."""
    return operator(run_text(facts), f"UpdateOwner_{name}").splitlines()[1]


def with_guards(*found: Succession) -> ModelFacts:
    """The facts with the successions out of `validation` replaced by `found`."""
    kept = [s for s in OWNER_CARE.successions if s.source != "validation"]
    return replace(OWNER_CARE, successions=(*kept, *found))


# --- the guards it reads ----------------------------------------------------------------------


def test_a_guard_on_an_attribute_of_the_action_reads_its_generated_variable() -> None:
    assert enabling("returnForm") == (
        '    /\\ ((step_UpdateOwner[p] = "validateOwner" /\\ attr_UpdateOwner_hasErrors[p]))'
    )


def test_guards_through_two_decisions_are_both_read() -> None:
    assert enabling("setRouteIdAndSave") == (
        '    /\\ ((step_UpdateOwner[p] = "validateOwner" /\\ ~attr_UpdateOwner_hasErrors[p] '
        "/\\ attr_UpdateOwner_idMatchesRoute[p]))"
    )
    assert enabling("returnEditRedirect") == (
        '    /\\ ((step_UpdateOwner[p] = "validateOwner" /\\ ~attr_UpdateOwner_hasErrors[p] '
        "/\\ ~attr_UpdateOwner_idMatchesRoute[p]))"
    )


def test_a_conjunction_of_attributes_is_read_from_its_text() -> None:
    facts = with_guards(
        guarded("validation", "returnForm", "hasErrors and not idMatchesRoute", None),
        guarded("validation", "routeIdentifier", "not hasErrors", ("", "hasErrors")),
    )
    assert enabling("returnForm", facts) == (
        '    /\\ ((step_UpdateOwner[p] = "validateOwner" /\\ attr_UpdateOwner_hasErrors[p] '
        "/\\ ~attr_UpdateOwner_idMatchesRoute[p]))"
    )


def test_the_conjuncts_it_cannot_read_stay_a_free_choice_beside_those_it_reads() -> None:
    facts = with_guards(
        guarded("validation", "returnForm", "hasErrors and request.page > 1", None),
        guarded("validation", "routeIdentifier", "not hasErrors", ("", "hasErrors")),
    )
    assert enabling("returnForm", facts) == (
        '    /\\ ((step_UpdateOwner[p] = "validateOwner" /\\ attr_UpdateOwner_hasErrors[p] '
        "/\\ TRUE (* free choice: request.page > 1 *)))"
    )


def test_a_guard_of_a_form_it_cannot_read_stays_a_free_choice() -> None:
    for text in ("not (hasErrors and idMatchesRoute)", "hasErrors or idMatchesRoute"):
        facts = with_guards(
            guarded("validation", "returnForm", text, None),
            guarded("validation", "routeIdentifier", "not hasErrors", ("", "hasErrors")),
        )
        assert enabling("returnForm", facts) == (
            f'    /\\ ((step_UpdateOwner[p] = "validateOwner" /\\ TRUE (* free choice: {text} *)))'
        ), text


def test_an_attribute_that_is_no_boolean_stays_a_free_choice() -> None:
    facts = replace(
        OWNER_CARE,
        attributes=(
            ActionAttribute(UPDATE, "hasErrors", "ScalarValues::Integer"),
            ActionAttribute(UPDATE, "idMatchesRoute", BOOLEAN),
        ),
    )
    assert enabling("returnForm", facts) == (
        '    /\\ ((step_UpdateOwner[p] = "validateOwner" /\\ TRUE (* free choice: hasErrors *)))'
    )


# --- the step that sets it --------------------------------------------------------------------


def test_the_step_before_a_decision_may_set_the_attributes_the_decision_reads() -> None:
    text = run_text()
    validate = operator(text, "UpdateOwner_validateOwner")
    unchanged = next(line for line in validate.splitlines() if "UNCHANGED" in line)
    assert "attr_UpdateOwner_hasErrors" not in unchanged
    assert "attr_UpdateOwner_idMatchesRoute" not in unchanged
    save = operator(text, "UpdateOwner_setRouteIdAndSave")
    assert "attr_UpdateOwner_hasErrors" in next(x for x in save.splitlines() if "UNCHANGED" in x)


def test_the_stub_says_which_hook_sets_the_attribute() -> None:
    stub = leaf_files(PART, OWNER_CARE).stub.text
    assert (
        "\\* UpdateOwner_validateOwner_Effect sets attr_UpdateOwner_hasErrors and "
        "attr_UpdateOwner_idMatchesRoute"
    ) in stub


# --- what holds the assignment ------------------------------------------------------------------

STUB_EFFECT = (
    "UpdateOwner_validateOwner_Effect(p) ==\n"
    "    /\\ \\E v \\in BOOLEAN : attr_UpdateOwner_hasErrors' = "
    "[attr_UpdateOwner_hasErrors EXCEPT ![p] = v]\n"
    "    /\\ \\E v \\in BOOLEAN : attr_UpdateOwner_idMatchesRoute' = "
    "[attr_UpdateOwner_idMatchesRoute EXCEPT ![p] = v]\n"
    "    /\\ UNCHANGED agentVars\n"
)
"""The stub's hook: it chooses both attributes freely, so that its base can run."""
UNSET_EFFECT = "UpdateOwner_validateOwner_Effect(p) == UNCHANGED agentVars\n"
"""A hook that sets neither attribute (as the stub's was before `mtk-dq6.49`)."""
SETS_BOTH = (
    "UpdateOwner_validateOwner_Effect(p) ==\n"
    "    /\\ \\E e \\in BOOLEAN : attr_UpdateOwner_hasErrors' = "
    "[attr_UpdateOwner_hasErrors EXCEPT ![p] = e]\n"
    "    /\\ attr_UpdateOwner_idMatchesRoute' = "
    "[attr_UpdateOwner_idMatchesRoute EXCEPT ![p] = TRUE]\n"
    "    /\\ UNCHANGED agentVars\n"
)
TIES = (
    "\\* @code attr_UpdateOwner_hasErrors OwnerController.java processUpdateOwnerForm "
    '"hasErrors()"\n'
    "\\* @code attr_UpdateOwner_idMatchesRoute OwnerController.java processUpdateOwnerForm "
    '"owner.getId()"\n'
)


def a_spec(fill: str) -> PartSpec:
    stub = leaf_files(PART, OWNER_CARE).stub
    return PartSpec(PART, "OwnerCare", (SysmlDocument(stub.path, fill),), None, (), ())


def unset(fill: str) -> list[tuple[str, str]]:
    return [(p.where, p.message) for p in unset_problems(a_spec(fill), OWNER_CARE)]


def test_an_attribute_a_decision_reads_that_no_effect_sets_is_a_problem_at_its_hook() -> None:
    stub = leaf_files(PART, OWNER_CARE).stub.text.replace(STUB_EFFECT, UNSET_EFFECT)
    found = unset(stub)

    assert [message.split(" is read")[0] for _, message in found] == [
        "attr_UpdateOwner_hasErrors",
        "attr_UpdateOwner_idMatchesRoute",
    ]
    where, message = found[0]
    line = stub.splitlines().index(UNSET_EFFECT.rstrip("\n")) + 1
    assert where == f"PetClinic/OwnerCare/OwnerCareFill.tla:{line}"
    assert "the decision OwnerCare::UpdateOwner::validation (`hasErrors`)" in message
    assert "UpdateOwner_validateOwner_Effect sets no value of it" in message
    assert "@code attr_UpdateOwner_hasErrors" in message


def test_an_attribute_set_in_its_hook_still_needs_its_code_tie() -> None:
    stub = leaf_files(PART, OWNER_CARE).stub.text
    found = unset(stub.replace(STUB_EFFECT, SETS_BOTH))

    assert len(found) == 2
    assert all("sets no value" not in message for _, message in found)
    assert all("has no @code tie" in message for _, message in found)


def test_an_attribute_set_in_its_hook_and_tied_to_the_code_is_no_problem() -> None:
    stub = leaf_files(PART, OWNER_CARE).stub.text
    assert unset(stub.replace(STUB_EFFECT, TIES + SETS_BOTH)) == []


def test_the_exact_checks_hold_it() -> None:
    stub = leaf_files(PART, OWNER_CARE).stub.text
    specs = SpecInputs((a_spec(stub),), CodeGraph((), ()), {}, {})
    codes = [p.code for p in spec_problems(specs, OWNER_CARE, frozenset())]
    assert codes.count("spec-decision-unset") == 2


def test_what_code_stated_open_is_no_problem_of_the_checks() -> None:
    """`mtk-dq6.49`: an obligation a Fill states open (`specs.opened`) is a finding, not a
    problem. A statement is matched by its code and place, and opens one problem (`mtk-dq6.55`):
    both attributes of the hook are unset at the hook's line, and a statement of one opens one."""
    stub = leaf_files(PART, OWNER_CARE).stub
    specs = SpecInputs((a_spec(stub.text),), CodeGraph((), ()), {}, {})
    owed = [p for p in spec_problems(specs, OWNER_CARE, frozenset())]
    [first, *_] = [p for p in owed if p.code == "spec-decision-unset"]
    found = open_statements((first,), (stub,))
    assert found is not None
    [stated] = found

    specs = SpecInputs((a_spec(stated.text),), CodeGraph((), ()), {}, {})
    codes = [p.code for p in spec_problems(specs, OWNER_CARE, frozenset())]

    assert codes.count("spec-decision-unset") == 1


# --- what stays free is said ---------------------------------------------------------------------

OR_GUARD = "hasErrors or idMatchesRoute"
PARTLY_FREE = with_guards(
    guarded("validation", "returnForm", OR_GUARD, None),
    guarded("validation", "routeIdentifier", "not hasErrors and request.page > 1", None),
)
VALIDATION = f"{UPDATE}::validation"


def test_the_guards_left_free_are_listed_with_what_is_free() -> None:
    assert free_guards(PART, OWNER_CARE) == ()
    assert free_guards(PART, PARTLY_FREE) == (
        FreeGuard(VALIDATION, f"{UPDATE}::returnForm", OR_GUARD),
        FreeGuard(VALIDATION, f"{UPDATE}::routeIdentifier", "request.page > 1"),
    )


def test_the_trace_ties_the_module_to_each_decision_whose_guard_is_free() -> None:
    reading = SpecReading("OwnerCare", (), (), (), ())
    spec = PartSpec(PART, "OwnerCare", (), reading, (), ())
    specs = SpecInputs((spec,), CodeGraph((), ()), {}, {})

    trace = build_trace(specs, {PART: SpecTags()}, PARTLY_FREE, ())

    assert TraceEdge("spec:OwnerCare", "free-choice", f"model:{VALIDATION}") in trace.edges
    (node,) = [n for n in trace.nodes if n.id == f"model:{VALIDATION}"]
    assert node.detail == (
        f"a free choice to {UPDATE}::returnForm: {OR_GUARD}; "
        f"a free choice to {UPDATE}::routeIdentifier: request.page > 1"
    )
    plain = build_trace(specs, {PART: SpecTags()}, OWNER_CARE, ())
    assert not [e for e in plain.edges if e.relation == "free-choice"]


def test_the_specification_turn_is_told_which_guards_stay_free() -> None:
    graph = CodeGraph((), ())
    text = render_specification(spec_context(PART, PARTLY_FREE, graph, (), {}, ()))
    assert f"validation, then returnForm if `{OR_GUARD}` (a free choice)" in text
    assert (
        "validation, then routeIdentifier if `not hasErrors and request.page > 1` "
        "(a free choice in part: `request.page > 1`)"
    ) in text
    read = render_specification(spec_context(PART, OWNER_CARE, graph, (), {}, ()))
    assert "validation, then returnForm if `hasErrors` (read from the action's own attribute)" in (
        read
    )


def test_the_verdicts_say_which_guards_the_specification_left_free() -> None:
    fill = SysmlDocument(
        "PetClinic/OwnerCare/OwnerCareFill.tla", "---- MODULE OwnerCareFill ----\n"
    )
    spec = PartSpec(PART, "OwnerCare", (fill,), SpecReading("OwnerCare", (), (), (), ()), (), ())
    specs = SpecInputs((spec,), CodeGraph((), ()), {}, {})
    documents = [SysmlDocument("PetClinic.sysml", ""), SysmlDocument(FILE, "")]

    def doc(facts: ModelFacts) -> str:
        (written,) = [
            d for d in verdicts_documents(facts, documents, specs) if d.path.endswith(".sysml")
        ]
        return next(line for line in written.text.splitlines() if "doc /*" in line)

    assert doc(PARTLY_FREE).endswith(
        "checked by TLC under each of its configurations. The guards it leaves a free choice, "
        f"so that a run may take the way whatever the condition: {VALIDATION} to "
        f"{UPDATE}::returnForm ({OR_GUARD}); {VALIDATION} to {UPDATE}::routeIdentifier "
        "(request.page > 1). */"
    )
    assert doc(OWNER_CARE).endswith("checked by TLC under each of its configurations. */")


def test_the_stub_chooses_the_attribute_freely_so_that_its_base_can_run() -> None:
    """MAGE's stub is a Fill TLC can check (`mtk-dq6.49`): a hook that must set a decision's
    attribute chooses it freely until the agent ties it to the code."""
    stub = leaf_files(PART, OWNER_CARE).stub.text

    assert (
        "UpdateOwner_validateOwner_Effect(p) ==\n"
        "    /\\ \\E v \\in BOOLEAN : attr_UpdateOwner_hasErrors' = "
        "[attr_UpdateOwner_hasErrors EXCEPT ![p] = v]\n"
        "    /\\ \\E v \\in BOOLEAN : attr_UpdateOwner_idMatchesRoute' = "
        "[attr_UpdateOwner_idMatchesRoute EXCEPT ![p] = v]\n"
        "    /\\ UNCHANGED agentVars\n"
    ) in stub
