"""A test's outcome says what the test asserts (rulings R43, `mtk-dq6.42`): an outcome's formula
reads a value of the part's state the test's assertion is about, not only that a generated step
was reached; or the Fill says why the specification cannot express it (hand-built readings)."""

from mage_core.index.graph import CodeGraph
from mage_core.specs import SpecOperator, SpecReading
from mage_core.sysml import (
    DirectedFeature,
    ModelElement,
    ModelFacts,
    PortTyping,
    SysmlDocument,
)
from mage_modeling.findings import findings, render_findings
from mage_modeling.specs import PartSpec, SpecInputs
from mage_modeling.specs.checked import spec_problems
from mage_modeling.specs.obligations import inexpressible_tests, outcome_problems
from mage_modeling.specs.tags import read_tags

OWNERS = "OwnerCare::OwnerCare"
FILL = "PetClinic/OwnerCare/OwnerCareFill.tla"
TEST = "src/test/java/org/springframework/samples/petclinic/owner/PetValidatorTests.java"
VALIDATED = f'\\* @test PetValid {TEST} validate "assertFalse(errors.hasErrors())"\n'
NO_FACTS = ModelFacts((), frozenset())
OWNER_FACTS = ModelFacts(
    (ModelElement(OWNERS, "part def", "PetClinic/OwnerCare.sysml", None, None, (), ()),),
    frozenset(),
)


def _op(name: str, line: int, reads: str = "", writes: str = "", calls: str = "") -> SpecOperator:
    return SpecOperator(
        name,
        0,
        line,
        frozenset(reads.split()),
        frozenset(writes.split()),
        frozenset(calls.split()),
        1,
    )


def _reading(*operators: SpecOperator, variables: str = "") -> SpecReading:
    generated = "step_CreatePet cur_CreatePet attr_CreatePet_hasErrors got_CreatePet_takeCheck "
    generated += "ch_petRequests_request ch_petRequests_valid env_petRequests_request"
    return SpecReading(
        "OwnerCare",
        ("OwnerCareFill",),
        ("Req", "CreatePetInst"),
        tuple(f"{generated} {variables}".split()),
        (_op("agentVars", 2, reads=variables), *operators),
    )


def _problems(
    fill: str, *operators: SpecOperator, variables: str = "", facts: ModelFacts = NO_FACTS
) -> list[str]:
    spec = PartSpec(
        OWNERS,
        "OwnerCare",
        (SysmlDocument(FILL, fill),),
        _reading(*operators, variables=variables),
        (),
        (),
    )
    found = outcome_problems((spec,), {OWNERS: read_tags(fill, FILL)}, facts)
    return [f"{p.code} {p.where}: {p.message}" for p in found]


def test_an_outcome_that_only_says_a_generated_step_was_reached_asserts_nothing() -> None:
    reached = _op("Outcome_PetValid", 5, reads="step_CreatePet")

    (found,) = _problems(VALIDATED, reached)

    assert found.startswith(f"spec-test-outcome-unasserted {FILL}:1: ")
    assert "assertFalse(errors.hasErrors())" in found
    assert "which value of your state does this assertion check" in found
    assert "and where does your specification set it?" in found
    assert '\\* @not-expressible PetValid "<reason>"' in found


def test_an_outcome_that_reads_a_value_of_the_parts_state_says_what_the_test_asserts() -> None:
    valid = _op("Outcome_PetValid", 5, reads="step_CreatePet attr_CreatePet_hasErrors")

    assert _problems(VALIDATED, valid) == []


def test_a_variable_of_the_agents_own_carries_a_value() -> None:
    counted = _op("Outcome_PetValid", 5, reads="successfulPetRequests")

    assert _problems(VALIDATED, counted, variables="successfulPetRequests") == []


def test_an_accepted_boolean_carries_a_value() -> None:
    got = _op("Outcome_PetValid", 5, reads="got_CreatePet_takeCheck")

    assert _problems(VALIDATED, got) == []


def test_what_the_request_counters_and_an_items_channel_hold_is_no_value() -> None:
    served = _op(
        "Outcome_PetValid",
        5,
        reads="cur_CreatePet env_petRequests_request ch_petRequests_request",
    )

    assert len(_problems(VALIDATED, served)) == 1


def test_a_boolean_channel_carries_its_value() -> None:
    facts = ModelFacts(
        (ModelElement(OWNERS, "part def", "PetClinic/OwnerCare.sysml", None, None, (), ()),),
        frozenset(),
        ports=(PortTyping(f"{OWNERS}::petRequests", "OwnerCare::PetPort", False),),
        directed=(
            DirectedFeature("OwnerCare::PetPort", "request", "in", "item", "OwnerCare::Pet"),
            DirectedFeature(
                "OwnerCare::PetPort", "valid", "out", "attribute", "ScalarValues::Boolean"
            ),
        ),
    )
    sent = _op("Outcome_PetValid", 5, reads="ch_petRequests_valid")

    assert _problems(VALIDATED, sent, facts=facts) == []
    assert len(_problems(VALIDATED, sent)) == 1  # no facts: the channel's type cannot be read


def test_a_flag_of_the_agents_own_that_only_records_a_generated_step_is_no_value() -> None:
    flagged = SpecOperator(
        "CreatePet_validatePet_Effect",
        1,
        4,
        frozenset({"validated"}),
        frozenset({"validated"}),
        frozenset(),
        2,
        flows=frozenset({("validated", "validated")}),
    )
    init = SpecOperator(
        "AgentInit",
        0,
        3,
        frozenset(),
        frozenset(),
        frozenset(),
        1,
        equals=frozenset({("validated", "CreatePetInst")}),
    )
    reached = _op("Outcome_PetValid", 5, reads="validated")

    assert len(_problems(VALIDATED, init, flagged, reached, variables="validated")) == 1


def test_a_value_read_through_an_operator_the_outcome_calls_counts() -> None:
    helper = _op("Valid", 4, reads="attr_CreatePet_hasErrors")
    valid = _op("Outcome_PetValid", 5, calls="Valid")

    assert _problems(VALIDATED, helper, valid) == []


def test_a_reason_the_specification_cannot_express_the_assertion_answers_and_is_a_finding() -> None:
    reason = (
        "\\* @not-expressible PetValid \"The validator's errors object is Spring's, "
        "not the part's state.\"\n"
    )
    empty = VALIDATED.replace("PetValid", "PetGone") + '\\* @not-expressible PetGone ""\n'
    reached = _op("Outcome_PetValid", 5, reads="step_CreatePet")
    gone = _op("Outcome_PetGone", 7, reads="step_CreatePet")

    found = _problems(VALIDATED + reason + empty, reached, gone)

    assert [line.split(" ", 1)[0] for line in found] == ["spec-test-outcome-unasserted"]
    assert "PetGone" in found[0]
    listed = inexpressible_tests([SysmlDocument(FILL, VALIDATED + reason + empty)])
    assert listed == (
        f"{TEST} validate: The validator's errors object is Spring's, not the part's state. "
        f"({FILL})",
    )
    text = render_findings(findings(NO_FACTS, frozenset(), {}, not_expressible=listed))
    assert "Tests whose assertion the specifications cannot express (1):" in text


def test_the_exact_checks_hold_outcomes_from_the_specification_duty_on() -> None:
    reached = _op("Outcome_PetValid", 5, reads="step_CreatePet")
    spec = PartSpec(
        OWNERS, "OwnerCare", (SysmlDocument(FILL, VALIDATED),), _reading(reached), (), ()
    )
    inputs = SpecInputs((spec,), CodeGraph((), ()), {}, {})

    def codes(held: frozenset[str]) -> list[str]:
        found = spec_problems(inputs, OWNER_FACTS, frozenset(), held=held)
        return [p.code for p in found if p.code == "spec-test-outcome-unasserted"]

    assert codes(frozenset({"specification"})) == ["spec-test-outcome-unasserted"]
    assert codes(frozenset()) == []
