"""What a specification states is owed, not chosen (rulings R43, point 1): the obligations code
holds on a Fill's tags and on the checker's reading of its modules (hand-built facts, readings and
tags)."""

from mage_core.index.graph import CodeGraph
from mage_core.specs import SpecOperator, SpecReading
from mage_core.sysml import ModelElement, ModelFacts, Satisfaction, SysmlDocument
from mage_modeling.specs import PartSpec, SpecInputs
from mage_modeling.specs.checked import spec_problems
from mage_modeling.specs.obligations import requirement_problems, shared_problems
from mage_modeling.specs.tags import read_tags

BILLING = "Billing::Billing"
SHOP = "Shop::Shop"
INVOICED = "ShopRequirements::Invoiced"  # the requirement definition
INVOICED_USAGE = "ShopRequirements::invoiced"  # its usage, what `@requirement` names
FILL = "Shop/Billing/BillingFill.tla"


def _element(name: str, kind: str, document: str) -> ModelElement:
    return ModelElement(name, kind, document, None, None, (), ())  # type: ignore[arg-type]


def _facts(*, by: str = BILLING) -> ModelFacts:
    return ModelFacts(
        (
            _element(SHOP, "part def", "Shop.sysml"),
            _element(BILLING, "part def", "Shop/Billing.sysml"),
            _element(INVOICED, "requirement def", "Shop/Requirements.sysml"),
            _element(INVOICED_USAGE, "requirement", "Shop/Requirements.sysml"),
        ),
        frozenset(),
        references=((INVOICED_USAGE, INVOICED),),
        satisfactions=(Satisfaction(INVOICED, by, "ShopRequirements"),),
    )


def _op(name: str, line: int, reads: str = "") -> SpecOperator:
    return SpecOperator(name, 0, line, frozenset(reads.split()), frozenset(), frozenset(), 1)


def _spec(fill: str, *operators: SpecOperator) -> PartSpec:
    reading = SpecReading("Billing", ("BillingFill",), (), (), operators)
    return PartSpec(BILLING, "Billing", (SysmlDocument(FILL, fill),), reading, (), ())


def _problems(fill: str, *operators: SpecOperator, facts: ModelFacts | None = None) -> list[str]:
    spec = _spec(fill, *operators)
    found = requirement_problems((spec,), {BILLING: read_tags(fill, FILL)}, facts or _facts())
    return [f"{p.code} {p.where}: {p.message}" for p in found]


NUMBERED = _op("Numbered", 4, "invoices")


def test_a_requirement_the_part_satisfies_with_no_property_is_owed() -> None:
    fill = '\\* @unstated Numbered "No file says so."\n'

    (found,) = _problems(fill, NUMBERED)

    assert found.startswith(f"spec-requirement-unstated {FILL}: ")
    assert INVOICED_USAGE in found
    assert f"\\* @requirement <Property> {INVOICED_USAGE}" in found
    assert f'\\* @no-property {INVOICED_USAGE} "<reason>"' in found


def test_a_property_tied_to_the_requirement_states_it() -> None:
    fill = f"\\* @requirement Numbered {INVOICED_USAGE}\n"

    assert _problems(fill, NUMBERED) == []


def test_a_reason_there_is_no_property_in_this_part_states_it() -> None:
    fill = f'\\* @no-property {INVOICED_USAGE} "Billing numbers invoices; who paid is Payments."\n'

    assert _problems(fill, NUMBERED) == []


def test_an_empty_reason_states_nothing() -> None:
    fill = f'\\* @no-property {INVOICED_USAGE} ""\n'

    assert [p.split(" ", 1)[0] for p in _problems(fill, NUMBERED)] == ["spec-requirement-unstated"]


def test_a_requirement_tag_on_no_operator_of_the_module_states_nothing() -> None:
    fill = f"\\* @requirement Missing {INVOICED_USAGE}\n"

    assert [p.split(" ", 1)[0] for p in _problems(fill, NUMBERED)] == ["spec-requirement-unstated"]


def test_a_requirement_the_system_satisfies_is_owed_by_every_part() -> None:
    fill = '\\* @unstated Numbered "No file says so."\n'

    assert len(_problems(fill, NUMBERED, facts=_facts(by=SHOP))) == 1


def test_a_requirement_of_another_part_is_not_owed() -> None:
    fill = '\\* @unstated Numbered "No file says so."\n'

    assert _problems(fill, NUMBERED, facts=_facts(by="Payments::Payments")) == []


# held from the specification duty on, and not when the caller said no duty (rulings R34)


def _codes(held: frozenset[str]) -> list[str]:
    fill = '\\* @unstated Numbered "No file says so."\n'
    inputs = SpecInputs((_spec(fill, NUMBERED),), CodeGraph((), ()), {}, {})
    return [p.code for p in spec_problems(inputs, _facts(), frozenset(), held=held)]


def test_the_exact_checks_hold_a_requirement_from_the_specification_duty_on() -> None:
    assert "spec-requirement-unstated" in _codes(frozenset({"specification"}))


def test_no_duty_held_holds_no_obligation() -> None:
    assert "spec-requirement-unstated" not in _codes(frozenset())
    assert "spec-requirement-unstated" not in _codes(frozenset({"verification"}))


# --- shared state owes an invariant and two writers (rulings R43, point 1) ---------------------


def _shared_spec(fill: str, *operators: SpecOperator, system: bool = False) -> PartSpec:
    reading = SpecReading(
        "Billing",
        ("BillingFill",),
        ("Req", "IssueInvoiceInst"),
        ("counter", "phase", "issued"),
        operators,
    )
    files = [SysmlDocument(FILL, fill)]
    if system:
        files.append(SysmlDocument("Shop/Billing/BillingSystem.tla", ""))
    return PartSpec(BILLING, "Billing", tuple(files), reading, (), ())


def _shared(fill: str, *operators: SpecOperator, system: bool = False) -> list[str]:
    spec = _shared_spec(fill, *operators, system=system)
    found = shared_problems((spec,), {BILLING: read_tags(fill, FILL)})
    return [f"{p.code} {p.message}" for p in found]


def _codes_of(found: list[str]) -> list[str]:
    return [line.split(" ", 1)[0] for line in found]


def _sop(
    name: str,
    *,
    reads: str = "",
    writes: str = "",
    equals: frozenset[tuple[str, str | None]] = frozenset(),
    flows: frozenset[tuple[str, str]] = frozenset(),
    binds: int = 0,
    elements: int | None = None,
    calls: str = "",
) -> SpecOperator:
    return SpecOperator(
        name,
        0,
        1,
        frozenset(reads.split()),
        frozenset(writes.split()),
        frozenset(calls.split()),
        1,
        equals=equals,
        flows=flows,
        binds=binds,
        elements=elements,
    )


AGENT_VARS = _sop("agentVars", reads="counter phase issued")
INIT = _sop(
    "AgentInit",
    reads="counter phase issued",
    equals=frozenset({("counter", None), ("phase", "IssueInvoiceInst"), ("issued", None)}),
)
STORE = _sop(
    "IssueInvoice_Store",
    reads="phase",
    writes="counter phase",
    flows=frozenset({("counter", "phase"), ("phase", "phase")}),
)
ISSUE = _sop(
    "IssueInvoice_issue_Effect",
    reads="issued counter",
    writes="issued",
    flows=frozenset({("issued", "issued"), ("issued", "counter")}),
)
ONE = _sop("Bound_IssueInvoiceInst", elements=1)
TWO = _sop("Scenario_concurrent_IssueInvoiceInst", elements=2)
UNIQUE = _sop("Unique", reads="issued", binds=2)
NUMBERED_ONE = _sop("HasNumber", reads="issued", binds=1)
BILLING_OPS = (AGENT_VARS, INIT, STORE, ISSUE, ONE, TWO)
CONCURRENT = '\\* @assumption concurrent "Nothing keeps two calls apart."\n'
UNIQUE_TAGS = '\\* @unstated Unique "No file says so."\n'
NUMBERED_TAGS = '\\* @unstated HasNumber "No file says so."\n'


def test_a_shared_variable_no_property_compares_across_instances_is_owed_an_invariant() -> None:
    found = _shared(CONCURRENT + NUMBERED_TAGS, *BILLING_OPS, NUMBERED_ONE)

    assert _codes_of(found) == ["spec-shared-invariant-missing", "spec-shared-invariant-missing"]
    counter = next(f for f in found if f.startswith("spec-shared-invariant-missing counter"))
    assert "IssueInvoice_Store" in counter
    assert "what must stay distinct or consistent when two of these run at once?" in counter
    assert '\\* @no-invariant counter "<reason>"' in counter
    assert "\\* @shared counter <Property>" in counter


def test_a_property_comparing_two_of_what_is_built_from_it_answers_for_it() -> None:
    assert _shared(CONCURRENT + UNIQUE_TAGS, *BILLING_OPS, UNIQUE) == []


def test_a_property_the_fill_ties_to_the_variable_answers_for_it() -> None:
    shared = "\\* @shared counter HasNumber\n\\* @shared issued HasNumber\n"
    tags = CONCURRENT + NUMBERED_TAGS + shared

    assert _shared(tags, *BILLING_OPS, NUMBERED_ONE) == []


def test_a_tie_to_a_property_that_reads_nothing_built_from_it_answers_nothing() -> None:
    elsewhere = _sop("Elsewhere", reads="phase", binds=2)
    tags = (
        CONCURRENT
        + UNIQUE_TAGS
        + '\\* @unstated Elsewhere "No file says so."\n\\* @shared counter Elsewhere\n'
    )
    other = _sop("Unique", reads="issued", binds=2)
    store = _sop("IssueInvoice_Store", reads="phase", writes="counter")  # no flow into issued
    issue = _sop("IssueInvoice_issue_Effect", reads="issued", writes="issued")

    found = _shared(tags, AGENT_VARS, INIT, store, issue, ONE, TWO, other, elsewhere)

    assert _codes_of(found) == ["spec-shared-invariant-missing"]
    assert found[0].startswith("spec-shared-invariant-missing counter")


def test_a_reason_there_is_no_invariant_answers_and_an_empty_one_does_not() -> None:
    reasons = '\\* @no-invariant counter "Only its last value is read."\n'
    empty = '\\* @no-invariant issued ""\n'

    found = _shared(CONCURRENT + NUMBERED_TAGS + reasons + empty, *BILLING_OPS, NUMBERED_ONE)

    assert len(found) == 1
    assert found[0].startswith("spec-shared-invariant-missing issued")


def test_a_variable_with_a_value_for_each_instance_is_not_shared() -> None:
    per_instance = _sop("IssueInvoice_Load", reads="counter", writes="phase")
    init = _sop("AgentInit", equals=frozenset({("phase", "IssueInvoiceInst")}))
    agent_vars = _sop("agentVars", reads="phase")

    assert _shared(CONCURRENT, agent_vars, init, per_instance, ONE, TWO) == []


def test_a_variable_whose_value_cannot_be_told_owes_nothing() -> None:
    init = _sop("AgentInit", reads="counter")  # `counter \in 0..1`: no value read

    assert _shared("", _sop("agentVars", reads="counter"), init, STORE, ONE) == []


def test_a_shared_variable_no_check_writes_twice_at_once_is_owed_two_writers() -> None:
    found = _shared(UNIQUE_TAGS, *BILLING_OPS, UNIQUE)  # the scenario has no @assumption

    assert _codes_of(found) == ["spec-shared-writers-missing", "spec-shared-writers-missing"]
    counter = next(f for f in found if f.startswith("spec-shared-writers-missing counter"))
    assert "IssueInvoice" in counter
    assert "\\* @assumption <name>" in counter
    assert "Scenario_<name>_IssueInvoiceInst" in counter
    assert '\\* @one-at-a-time counter <path> <symbol> "<quote>" "<reason>"' in counter


def test_a_base_bound_of_two_instances_runs_two_writers() -> None:
    two = _sop("Bound_IssueInvoiceInst", elements=2)

    assert _shared(UNIQUE_TAGS, AGENT_VARS, INIT, STORE, ISSUE, two, UNIQUE) == []


def test_a_bound_whose_size_cannot_be_told_owes_nothing() -> None:
    range_ = _sop("Bound_IssueInvoiceInst")  # `1..2`: not written out

    assert _shared(UNIQUE_TAGS, AGENT_VARS, INIT, STORE, ISSUE, range_, UNIQUE) == []


def test_a_reason_the_code_runs_one_at_a_time_answers_for_two_writers() -> None:
    reasons = "".join(
        f'\\* @one-at-a-time {v} services/billing.py issue_invoice "with _lock:" "A lock."\n'
        for v in ("counter", "issued")
    )

    assert _shared(UNIQUE_TAGS + reasons, *BILLING_OPS, UNIQUE) == []


def test_writers_named_for_no_action_are_any_actions() -> None:
    post = _sop("Post_Ok", reads="phase", writes="counter")
    agent_vars = _sop("agentVars", reads="counter")
    init = _sop("AgentInit", equals=frozenset({("counter", None)}))
    tags = CONCURRENT + '\\* @no-invariant counter "A fault budget of the check."\n'

    assert _shared(tags, agent_vars, init, post, ONE, TWO) == []
    assert _codes_of(_shared(tags.replace(CONCURRENT, ""), agent_vars, init, post, ONE)) == [
        "spec-shared-writers-missing"
    ]


def test_a_composition_owes_nothing_of_shared_state() -> None:
    assert _shared("", *BILLING_OPS, NUMBERED_ONE, system=True) == []


def test_a_module_with_no_agent_variables_owes_nothing() -> None:
    assert _shared("", INIT, STORE, ISSUE, ONE) == []


def test_the_exact_checks_hold_shared_state_from_the_specification_duty_on() -> None:
    spec = _shared_spec(NUMBERED_TAGS, *BILLING_OPS, NUMBERED_ONE)
    inputs = SpecInputs((spec,), CodeGraph((), ()), {}, {})

    def shared(held: frozenset[str]) -> set[str]:
        found = spec_problems(inputs, _facts(), frozenset(), held=held)
        return {p.code for p in found if p.code.startswith("spec-shared-")}

    assert shared(frozenset({"specification"})) == {
        "spec-shared-invariant-missing",
        "spec-shared-writers-missing",
    }
    assert shared(frozenset()) == set()


def test_a_temporal_property_that_primes_a_variable_writes_nothing() -> None:
    grows = SpecOperator(
        "Grows", 0, 1, frozenset({"counter"}), frozenset({"counter"}), frozenset(), 3
    )
    agent_vars = _sop("agentVars", reads="counter")
    init = _sop("AgentInit", equals=frozenset({("counter", None)}))

    assert _shared("", agent_vars, init, grows, ONE) == []
