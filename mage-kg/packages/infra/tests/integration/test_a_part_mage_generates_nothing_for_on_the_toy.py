"""A part MAGE generates no specification for, on the toy (rulings R39, point 3).

The model is the toy's finished model with Billing's port in the form the first real run's
structure pass wrote (toy-1): the values of one call as items of one port, two of them of one
type, which Billing's accepts by type reach two of. It is read by the real OpenSysML as text,
never through the structure pass's checks (which refuse that form now, G3): a model published
before that rule, and the generator's other refusals, still reach the specification pass.

- No agent is asked for Billing's specification: its turn generates nothing (the runner's
  `runs_when`, over `generate.generates_nothing`), with the generator's reason.
- Billing is stated as not specified, with that reason, by the verdicts pass and the findings.
- A `BillingFill.tla` left in the model is `spec-fill-not-generated`, and nothing else is held
  of it.
"""

import pytest
from mage_core.index.graph import CodeGraph
from mage_core.specs import SpecReading
from mage_core.sysml import ModelFacts, SysmlDocument
from mage_infra.testing.toy_model import Model, Toy, edited, held_in, the_toys_finished_model
from mage_modeling.specs import PartSpec, SpecInputs
from mage_modeling.specs.generate import generates_nothing
from mage_modeling.stages.specification import SPECIFICATION
from mage_modeling.stages.verdicts import specification_findings, verdicts_documents

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

BILLING_FILE = "Bookshop/Billing.sysml"
BILLING_FILL = "Bookshop/Billing/BillingFill.tla"
NOT_FOLLOWED = "reaches no single element of a port of the part"
PORT_ITEMS = (
    "        in attribute amount : ScalarValues::Real;\n",
    "        in attribute amount : ScalarValues::Real;\n"
    "        in item orderId : ScalarValues::String;\n"
    "        in item currency : ScalarValues::String;\n",
)
ACCEPTS = (
    "        action takeRequest accept amount : ScalarValues::Real via invoices;\n",
    "        action takeOrderId accept orderId : ScalarValues::String via invoices;\n"
    "        action takeCurrency accept currency : ScalarValues::String via invoices;\n"
    "        action takeRequest accept amount : ScalarValues::Real via invoices;\n",
)
SUCCESSIONS = (
    "        first start then takeRequest;\n",
    "        first start then takeOrderId;\n"
    "        first takeOrderId then takeCurrency;\n"
    "        first takeCurrency then takeRequest;\n",
)


def toy_1s_form() -> Model:
    """The toy's finished model with Billing's port and accepts as toy-1 had them."""
    model = the_toys_finished_model()
    for old, new in (PORT_ITEMS, ACCEPTS, SUCCESSIONS):
        model = edited(model, BILLING_FILE, old, new)
    return model


async def facts_of(toy: Toy, model: Model) -> tuple[ModelFacts, list[SysmlDocument]]:
    documents = [SysmlDocument(path, model[path]) for path in sorted(model)]
    assert await toy.tool.check(documents) == (), "the model is valid SysML"
    return await toy.tool.facts(documents), documents


def stray_fill() -> SpecInputs:
    """A `BillingFill.tla` as an agent wrote it where MAGE wrote no module."""
    fill = SysmlDocument(BILLING_FILL, "---- MODULE BillingFill ----\nEXTENDS BillingState\n====\n")
    part = PartSpec("Billing::Billing", "Billing", (fill,), None, (), ())
    return SpecInputs((part,), CodeGraph((), ()), {}, {})


async def test_the_toys_own_form_has_a_module_for_every_part(toy: Toy) -> None:
    facts, _ = await facts_of(toy, the_toys_finished_model())

    for part in ("Billing::Billing", "Payments::Payments", "Bookshop::Bookshop"):
        assert generates_nothing(part, facts) == (), part


async def test_no_agent_is_asked_for_a_part_mage_generates_nothing_for(toy: Toy) -> None:
    facts, _ = await facts_of(toy, toy_1s_form())

    billing = generates_nothing("Billing::Billing", facts)

    assert SPECIFICATION.after is not None
    assert SPECIFICATION.after.runs_when == "MAGE generates a module"  # the runner's skip
    assert {reason.where for reason in billing} == {"Billing::Billing"}
    assert all(NOT_FOLLOWED in reason.reason for reason in billing)
    assert {r.reason.split(" ", 1)[0] for r in billing} == {
        "Billing::IssueInvoice::takeOrderId",
        "Billing::IssueInvoice::takeCurrency",
    }
    # A port with several items of one direction defeats its other end too: Checkout's send to
    # Billing reaches no single element either. So Payments' turn (Checkout, modelled in place,
    # and the composition that holds it) and the system's (which composes both) are skipped as
    # well, each composition per R30; Gateway, with a file of its own, is still specified.
    payments = generates_nothing("Payments::Payments", facts)
    assert {reason.where for reason in payments} == {"Payments::Checkout", "Payments::Payments"}
    system = generates_nothing("Bookshop::Bookshop", facts)
    assert {reason.where for reason in system} == {"Bookshop::Bookshop"}
    assert {r.reason.split(" is not specified")[0] for r in system} == {
        "its piece Billing::Billing",
        "its piece Payments::Checkout",
    }
    assert generates_nothing("Gateway::Gateway", facts) == ()


async def test_the_part_is_stated_as_not_specified_with_the_generators_reason(toy: Toy) -> None:
    facts, documents = await facts_of(toy, toy_1s_form())

    found = dict(specification_findings(facts, documents, None).not_specified)
    (written,) = [
        d for d in verdicts_documents(facts, documents) if d.path.endswith("Specifications.sysml")
    ]

    assert NOT_FOLLOWED in found["Billing::Billing"]
    assert "@Mage::NotSpecified about Billing::Billing" in written.text


async def test_a_fill_left_where_mage_generates_nothing_is_the_new_problem_and_only_it(
    toy: Toy,
) -> None:
    found = await toy.problems(
        toy_1s_form(), toy.graph, held=held_in("specification"), specifications=stray_fill()
    )

    at_the_fill = [code for code, where in found if where.split(":")[0] == BILLING_FILL]
    assert at_the_fill == ["spec-fill-not-generated"]


async def test_a_fill_where_mage_generates_a_module_is_no_such_problem(toy: Toy) -> None:
    reading = SpecReading("Billing", (), (), (), ())
    spec = PartSpec("Billing::Billing", "Billing", stray_fill().parts[0].files, reading, (), ())

    found = await toy.problems(
        the_toys_finished_model(),
        toy.graph,
        held=held_in("specification"),
        specifications=SpecInputs((spec,), CodeGraph((), ()), {}, {}),
    )

    assert "spec-fill-not-generated" not in [code for code, _ in found]
