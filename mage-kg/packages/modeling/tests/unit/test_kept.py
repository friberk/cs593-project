"""What earlier passes published is kept: a turn whose `keeps` is set changes nothing the run's
last published version holds, and adds to the files it had only elements of the kinds it keeps,
or an outside part in the context package."""

from dataclasses import replace

from mage_core.sysml import (
    Case,
    DirectedFeature,
    ElementKind,
    Joining,
    ModelElement,
    ModelFacts,
    PortTyping,
)
from mage_modeling.checks import CheckInput, exact_checks
from mage_modeling.kept import kept_problems
from mage_modeling.stages import BEHAVIOR, REQUIREMENTS

assert BEHAVIOR.after is not None
assert REQUIREMENTS.after is not None
BEHAVIOR_KEEPS = BEHAVIOR.after.keeps
REQUIREMENTS_KEEPS = REQUIREMENTS.after.keeps

SYSTEM_FILE = "Bookshop.sysml"
BILLING_FILE = "Bookshop/Billing.sysml"
PAYMENTS_FILE = "Bookshop/Payments.sysml"
VERIFICATION_FILE = "Bookshop/BillingVerification.sysml"
REQUIREMENTS_FILE = "Bookshop/Requirements.sysml"


def element(
    name: str,
    kind: ElementKind,
    document: str,
    *,
    doc: str | None = None,
    realizations: tuple[str, ...] = (),
    element_id: str | None = None,
) -> ModelElement:
    return ModelElement(name, kind, document, doc, element_id, realizations, ())


INVOICE_ITEM = DirectedFeature(
    "Billing::InvoicePort", "invoice", "out", "item", "Billing::Invoice", False
)
INVOICING = Joining(
    "Bookshop::Bookshop::invoicing",
    "connection",
    SYSTEM_FILE,
    "Bookshop::Bookshop",
    ("Payments::Payments", "Billing::Billing"),
    None,
    ("Payments::Payments::invoices", "Billing::Billing::invoices"),
)
CASE = Case(
    "BillingVerification::InvoiceNumbering",
    "verification",
    VERIFICATION_FILE,
    "Billing::Billing",
    (),
    (),
    (),
)

# The toy's shape as its verification pass publishes it, by hand.
PUBLISHED = ModelFacts(
    elements=(
        element("Bookshop", "package", SYSTEM_FILE),
        element("Bookshop::Bookshop", "part def", SYSTEM_FILE, doc="Sells books.", element_id="1"),
        element("Bookshop::Bookshop::invoicing", "connection", SYSTEM_FILE),
        element("BookshopContext", "package", SYSTEM_FILE),
        element("BookshopContext::BookshopContext", "part def", SYSTEM_FILE, doc="The outside."),
        element("Billing", "package", BILLING_FILE),
        element(
            "Billing::Billing",
            "part def",
            BILLING_FILE,
            doc="Bills each order.",
            realizations=("services/billing.py",),
        ),
        element("Billing::Billing::invoices", "port", BILLING_FILE),
        element("Billing::Invoice", "item def", BILLING_FILE, doc="An invoice."),
        element("Billing::InvoicePort", "port def", BILLING_FILE, doc="Hands out invoices."),
        element("Billing::InvoicePort::invoice", "item", BILLING_FILE),
        element("Payments", "package", PAYMENTS_FILE),
        element("Payments::Payments", "part def", PAYMENTS_FILE, doc="Takes payment."),
        element("Payments::Payments::invoices", "port", PAYMENTS_FILE),
        element("BillingVerification", "package", VERIFICATION_FILE),
        element("BillingVerification::InvoiceNumbering", "verification def", VERIFICATION_FILE),
    ),
    libraries=frozenset(),
    joinings=(INVOICING,),
    ports=(
        PortTyping("Billing::Billing::invoices", "Billing::InvoicePort", False),
        PortTyping("Payments::Payments::invoices", "Billing::InvoicePort", True),
    ),
    cases=(CASE,),
    directed=(INVOICE_ITEM,),
)
FILES = frozenset(
    {"Mage.sysml", SYSTEM_FILE, BILLING_FILE, PAYMENTS_FILE, VERIFICATION_FILE, REQUIREMENTS_FILE}
)


def with_elements(facts: ModelFacts, *added: ModelElement) -> ModelFacts:
    return replace(facts, elements=(*facts.elements, *added))


def without(facts: ModelFacts, name: str) -> ModelFacts:
    return replace(facts, elements=tuple(e for e in facts.elements if e.qualified_name != name))


def changed(facts: ModelFacts, name: str, **fields: object) -> ModelFacts:
    return replace(
        facts,
        elements=tuple(
            replace(e, **fields) if e.qualified_name == name else e  # type: ignore[arg-type]
            for e in facts.elements
        ),
    )


def found(
    facts: ModelFacts, keeps: frozenset[ElementKind] | None = BEHAVIOR_KEEPS
) -> list[tuple[str, str]]:
    assert keeps is not None
    return [(p.code, p.where) for p in kept_problems(PUBLISHED, facts, keeps, FILES)]


# --- what a turn changes of what was published --------------------------------------------------


def test_the_published_model_as_it_stands_passes() -> None:
    assert found(PUBLISHED) == []


def test_an_id_added_or_changed_is_no_change() -> None:
    facts = changed(PUBLISHED, "Bookshop::Bookshop", element_id="2")
    facts = changed(facts, "Billing::Billing", element_id="3")

    assert found(facts) == []


def test_a_behavior_turn_that_changes_a_part_defs_doc_is_refused() -> None:
    facts = changed(PUBLISHED, "Billing::Billing", doc="Bills each order, and refunds it.")

    problems = kept_problems(PUBLISHED, facts, BEHAVIOR_KEEPS or frozenset(), FILES)

    assert [(p.code, p.where, p.also) for p in problems] == [
        ("published-changed", "Billing::Billing", BILLING_FILE)
    ]
    assert "doc" in problems[0].message


def test_a_behavior_turn_that_changes_a_realization_is_refused() -> None:
    facts = changed(PUBLISHED, "Billing::Billing", realizations=("services/**",))

    assert found(facts) == [("published-changed", "Billing::Billing")]


def test_a_behavior_turn_that_removes_an_item_of_a_port_def_is_refused_once() -> None:
    facts = replace(without(PUBLISHED, "Billing::InvoicePort::invoice"), directed=())

    assert found(facts) == [("published-changed", "Billing::InvoicePort::invoice")]


def test_a_behavior_turn_that_retypes_an_item_is_refused() -> None:
    facts = replace(PUBLISHED, directed=(replace(INVOICE_ITEM, type="ScalarValues::Real"),))

    assert found(facts) == [("published-changed", "Billing::InvoicePort::invoice")]


def test_an_item_turned_around_is_refused() -> None:
    facts = replace(PUBLISHED, directed=(replace(INVOICE_ITEM, direction="in"),))

    assert found(facts) == [("published-changed", "Billing::InvoicePort::invoice")]


def test_a_behavior_turn_that_removes_a_connection_is_refused() -> None:
    facts = replace(without(PUBLISHED, "Bookshop::Bookshop::invoicing"), joinings=())

    assert found(facts) == [("published-changed", "Bookshop::Bookshop::invoicing")]


def test_a_connection_with_other_ends_is_refused() -> None:
    other = replace(INVOICING, ports=("Payments::Payments::invoices", "Billing::Billing::other"))

    assert found(replace(PUBLISHED, joinings=(other,))) == [
        ("published-changed", "Bookshop::Bookshop::invoicing")
    ]


def test_a_port_typed_by_another_definition_is_refused() -> None:
    facts = replace(
        PUBLISHED,
        ports=(
            PortTyping("Billing::Billing::invoices", "Billing::InvoicePort", True),
            PUBLISHED.ports[1],
        ),
    )

    assert found(facts) == [("published-changed", "Billing::Billing::invoices")]


def test_an_element_moved_to_another_file_is_refused() -> None:
    facts = changed(PUBLISHED, "Billing::Invoice", document=PAYMENTS_FILE)

    assert found(facts) == [("published-changed", "Billing::Invoice")]


# --- what a behavior turn adds ------------------------------------------------------------------


def test_a_behavior_turn_that_adds_an_item_to_an_existing_port_def_passes() -> None:
    facts = with_elements(PUBLISHED, element("Billing::InvoicePort::settled", "item", BILLING_FILE))
    facts = replace(
        facts,
        directed=(
            *facts.directed,
            DirectedFeature("Billing::InvoicePort", "settled", "in", "item", "Billing::Invoice"),
        ),
    )

    assert found(facts) == []


def test_a_behavior_turn_that_adds_a_port_and_a_port_def_passes() -> None:
    facts = with_elements(
        PUBLISHED,
        element("Payments::PaymentRequestsPort", "port def", PAYMENTS_FILE, doc="Orders in."),
        element("Payments::PaymentRequestsPort::order", "item", PAYMENTS_FILE),
        element("Payments::OrderToPay", "item def", PAYMENTS_FILE, doc="An order."),
        element("Payments::OrderToPay::total", "attribute", PAYMENTS_FILE),
        element("Payments::Payments::paymentRequests", "port", PAYMENTS_FILE),
    )

    assert found(facts) == []


def test_a_behavior_turn_that_adds_an_action_def_and_a_perform_passes() -> None:
    facts = with_elements(
        PUBLISHED,
        element("Billing::IssueInvoice", "action def", BILLING_FILE, doc="Way in."),
        element("Billing::IssueInvoice::invoices", "port", BILLING_FILE),
        element("Billing::IssueInvoice::takeRequest", "accept", BILLING_FILE),
        element("Billing::IssueInvoice::takeRequest::amount", "reference", BILLING_FILE),
        element("Billing::IssueInvoice::charged", "decision", BILLING_FILE),
        element("Billing::IssueInvoice::issue", "send", BILLING_FILE),
        element("Billing::Billing::issueInvoice", "perform", BILLING_FILE),
        element("Billing::Billing::issueInvoice::invoices", "port", BILLING_FILE),
    )

    assert found(facts) == []


def test_what_a_scaffold_writes_in_a_behavior_turn_passes_as_an_agents_writing_does() -> None:
    # a port from a crossing's answer, a perform with its ports bound, a connection: code writes
    # them through the editor after the agent's round (plan-g3), and the checks see them in memory
    port = "Payments::Payments::gateway"
    facts = with_elements(
        PUBLISHED,
        element(port, "port", PAYMENTS_FILE),
        element("Payments::Payments::charge", "perform", PAYMENTS_FILE),
        element("Payments::Payments::charge::gateway", "port", PAYMENTS_FILE),
        element("Payments::Payments::charging", "connection", PAYMENTS_FILE),
    )
    facts = replace(facts, ports=(*facts.ports, PortTyping(port, "Gateway::ChargePort", True)))

    assert found(facts) == []


def test_an_element_of_no_kind_the_tool_names_is_never_refused() -> None:
    facts = with_elements(PUBLISHED, element("Billing::Billing::@3", "other", BILLING_FILE))

    assert found(facts, REQUIREMENTS_KEEPS) == []


def test_a_behavior_turn_that_adds_a_part_def_to_a_parts_package_is_refused() -> None:
    facts = with_elements(
        PUBLISHED, element("Billing::Ledger", "part def", BILLING_FILE, doc="Keeps the books.")
    )

    problems = kept_problems(PUBLISHED, facts, BEHAVIOR_KEEPS or frozenset(), FILES)

    assert [(p.code, p.where, p.also) for p in problems] == [
        ("addition-not-allowed", "Billing::Ledger", BILLING_FILE)
    ]


def test_a_behavior_turn_that_adds_a_part_def_and_a_part_to_the_context_passes() -> None:
    facts = with_elements(
        PUBLISHED,
        element("BookshopContext::CardProvider", "part def", SYSTEM_FILE, doc="Charges cards."),
        element("BookshopContext::BookshopContext::cardProvider", "part", SYSTEM_FILE),
    )

    assert found(facts) == []


def test_a_part_inside_an_outside_part_is_no_outside_part() -> None:
    facts = with_elements(
        PUBLISHED,
        element("BookshopContext::CardProvider", "part def", SYSTEM_FILE, doc="Charges cards."),
        element("BookshopContext::CardProvider::bank", "part", SYSTEM_FILE),
    )

    assert found(facts, REQUIREMENTS_KEEPS) == [
        ("addition-not-allowed", "BookshopContext::CardProvider::bank")
    ]


# --- what a requirements turn adds and changes --------------------------------------------------


def test_a_requirements_turn_that_adds_an_action_def_to_the_systems_file_is_refused() -> None:
    facts = with_elements(
        PUBLISHED, element("Bookshop::PayForOrder", "action def", SYSTEM_FILE, doc="Pays.")
    )

    assert found(facts, REQUIREMENTS_KEEPS) == [("addition-not-allowed", "Bookshop::PayForOrder")]


def test_a_requirements_turn_that_adds_an_attribute_to_an_actor_def_is_refused() -> None:
    facts = with_elements(
        PUBLISHED,
        element("BookshopContext::PaymentRequester", "part def", SYSTEM_FILE, doc="Asks."),
        element("BookshopContext::PaymentRequester::name", "attribute", SYSTEM_FILE),
    )

    assert found(facts, REQUIREMENTS_KEEPS) == [
        ("addition-not-allowed", "BookshopContext::PaymentRequester::name")
    ]


def test_a_requirements_turn_that_adds_an_actor_def_with_only_a_doc_passes() -> None:
    facts = with_elements(
        PUBLISHED,
        element("BookshopContext::PaymentRequester", "part def", SYSTEM_FILE, doc="Asks."),
    )

    assert found(facts, REQUIREMENTS_KEEPS) == []


def test_a_verification_case_that_gains_a_verify_and_an_objective_passes() -> None:
    gained = replace(CASE, verifies=("BookshopRequirements::PaidOrderIsInvoiced",), objective="")

    assert found(replace(PUBLISHED, cases=(gained,)), REQUIREMENTS_KEEPS) == []


def test_a_verification_case_whose_subject_changes_is_refused() -> None:
    moved = replace(CASE, subject="Payments::Payments")

    assert found(replace(PUBLISHED, cases=(moved,)), REQUIREMENTS_KEEPS) == [
        ("published-changed", "BillingVerification::InvoiceNumbering")
    ]


def test_a_verification_case_that_loses_a_verify_is_refused() -> None:
    verifying = replace(CASE, verifies=("BookshopRequirements::PaidOrderIsInvoiced",))
    published = replace(PUBLISHED, cases=(verifying,))

    assert [(p.code, p.where) for p in kept_problems(published, PUBLISHED, frozenset(), FILES)] == [
        ("published-changed", "BillingVerification::InvoiceNumbering")
    ]


def test_the_new_requirements_file_is_not_judged() -> None:
    facts = with_elements(
        PUBLISHED,
        element("BookshopRequirements", "package", REQUIREMENTS_FILE),
        element("BookshopRequirements::PayForAnOrder", "use case def", REQUIREMENTS_FILE),
        element("BookshopRequirements::PaidOrderIsInvoiced", "requirement def", REQUIREMENTS_FILE),
        element("BookshopRequirements::paidOrderIsInvoiced", "requirement", REQUIREMENTS_FILE),
    )

    assert found(facts, REQUIREMENTS_KEEPS) == []


# --- when it is checked -------------------------------------------------------------------------


def checked(
    published: ModelFacts | None, keeps: frozenset[ElementKind] | None, facts: ModelFacts
) -> list[str]:
    given = CheckInput(
        problems=(),
        facts=facts,
        kept=frozenset({"services/billing.py"}),
        code=frozenset(),
        ids_before={},
        part=None,
        own_agent_pieces=frozenset(),
        model_files=FILES,
        published=published,
        keeps=keeps,
    )
    return [
        p.code
        for p in exact_checks(given)
        if p.code in ("published-changed", "addition-not-allowed")
    ]


REWORDED = changed(
    with_elements(PUBLISHED, element("Billing::Ledger", "part def", BILLING_FILE, doc="Books.")),
    "Billing::Billing",
    doc="Bills.",
)


def test_the_exact_checks_hold_a_turn_that_keeps_to_what_was_published() -> None:
    assert checked(PUBLISHED, BEHAVIOR_KEEPS, REWORDED) == [
        "addition-not-allowed",
        "published-changed",
    ]


def test_a_turn_with_no_keeps_or_with_no_published_version_is_not_checked() -> None:
    assert checked(PUBLISHED, None, REWORDED) == []
    assert checked(None, BEHAVIOR_KEEPS, REWORDED) == []


def test_behaviors_turn_keeps_and_the_requirements_turn_adds_no_kind() -> None:
    assert BEHAVIOR_KEEPS is not None
    assert "action def" in BEHAVIOR_KEEPS
    assert "part def" not in BEHAVIOR_KEEPS
    assert frozenset() == REQUIREMENTS_KEEPS


def test_exempt_files_allows_editing_removing_and_adding_in_requirements_and_verification() -> None:
    payments_verification = "Bookshop/PaymentsVerification.sysml"
    pay_case = Case(
        "PaymentsVerification::Charging",
        "verification",
        payments_verification,
        "Payments::Payments",
        (),
        (),
        (),
    )
    req_case = Case(
        "BookshopRequirements::PayForOrder",
        "use case",
        REQUIREMENTS_FILE,
        "Bookshop::Bookshop",
        ("BookshopContext::Customer",),
        (),
        ("Payments::ChargeOrder",),
    )
    baseline = replace(
        PUBLISHED,
        elements=(
            *PUBLISHED.elements,
            element("PaymentsVerification", "package", payments_verification),
            element(
                "PaymentsVerification::Charging",
                "verification def",
                payments_verification,
                doc="Verifies charging.",
                element_id="id-pay-case",
            ),
            element("BookshopRequirements", "package", REQUIREMENTS_FILE),
            element(
                "BookshopRequirements::PaidOrder",
                "requirement def",
                REQUIREMENTS_FILE,
                doc="Old requirement.",
                element_id="id-req-def",
            ),
            element(
                "BookshopRequirements::paidOrder",
                "requirement",
                REQUIREMENTS_FILE,
                element_id="id-req-usage",
            ),
            element(
                "BookshopRequirements::PayForOrder",
                "use case def",
                REQUIREMENTS_FILE,
                doc="Old use case.",
                element_id="id-uc",
            ),
        ),
        cases=(CASE, pay_case, req_case),
    )
    updated = replace(
        without(
            without(baseline, "BookshopRequirements::paidOrder"),
            "PaymentsVerification::Charging",
        ),
        cases=(
            CASE,
            Case(
                "PaymentsVerification::UpdatedCharging",
                "verification",
                payments_verification,
                "Payments::Checkout",
                (),
                (),
                (),
            ),
            Case(
                "BookshopRequirements::PayForOrder",
                "use case",
                REQUIREMENTS_FILE,
                "Bookshop::Bookshop",
                ("BookshopContext::Shopper",),
                (),
                ("Payments::Refund",),
            ),
        ),
    )
    updated = changed(
        updated, "BookshopRequirements::PaidOrder", doc="Updated requirement.", element_id=None
    )
    updated = with_elements(
        updated,
        element(
            "PaymentsVerification::UpdatedCharging",
            "verification def",
            payments_verification,
            doc="Updated case.",
        ),
        element(
            "BookshopRequirements::NewRequirement",
            "requirement def",
            REQUIREMENTS_FILE,
            doc="Added requirement.",
        ),
    )

    exempt = frozenset({REQUIREMENTS_FILE, payments_verification})
    assert (
        kept_problems(
            baseline,
            updated,
            REQUIREMENTS_KEEPS or frozenset(),
            FILES | exempt,
            exempt_files=exempt,
        )
        == []
    )
    check = CheckInput(
        problems=(),
        facts=updated,
        kept=frozenset({"services/billing.py"}),
        code=frozenset(),
        ids_before={},
        part=None,
        own_agent_pieces=frozenset(),
        model_files=FILES | exempt,
        published=baseline,
        keeps=REQUIREMENTS_KEEPS,
        exempt_files=exempt,
    )
    assert [
        p.code
        for p in exact_checks(check)
        if p.code in ("published-changed", "addition-not-allowed")
    ] == []


def test_exempt_files_still_guards_preserved_files_and_cross_file_moves() -> None:
    payments_verification = "Bookshop/PaymentsVerification.sysml"
    baseline = with_elements(
        PUBLISHED,
        element("BookshopRequirements", "package", REQUIREMENTS_FILE),
        element("BookshopRequirements::PaidOrder", "requirement def", REQUIREMENTS_FILE),
        element("PaymentsVerification", "package", payments_verification),
        element("PaymentsVerification::Charging", "verification def", payments_verification),
    )
    exempt = frozenset({REQUIREMENTS_FILE, payments_verification})

    edited_preserved = changed(baseline, "Billing::Billing", doc="Changed in preserved file.")
    moved_out = changed(edited_preserved, "Billing::Invoice", document=REQUIREMENTS_FILE)
    added_preserved = with_elements(
        moved_out, element("Billing::Ledger", "part def", BILLING_FILE, doc="Illegal addition.")
    )

    problems = kept_problems(
        baseline,
        added_preserved,
        BEHAVIOR_KEEPS or frozenset(),
        FILES | exempt,
        exempt_files=exempt,
    )
    assert [(p.code, p.where) for p in problems] == [
        ("addition-not-allowed", "Billing::Ledger"),
        ("published-changed", "Billing::Billing"),
        ("published-changed", "Billing::Invoice"),
    ]


def test_exempt_files_excludes_directed_and_port_typings_from_exempted_part_file() -> None:
    pay_port_item = DirectedFeature(
        "Payments::PayPort", "charge", "in", "item", "Payments::Charge", False
    )
    baseline = replace(
        with_elements(
            PUBLISHED,
            element("Payments::PayPort", "port def", PAYMENTS_FILE, doc="Pay port."),
            element("Payments::PayPort::charge", "item", PAYMENTS_FILE),
        ),
        directed=(INVOICE_ITEM, pay_port_item),
    )
    updated = replace(
        without(baseline, "Payments::Payments::invoices"),
        directed=(INVOICE_ITEM,),
        ports=(PUBLISHED.ports[0],),
    )

    exempt = frozenset({PAYMENTS_FILE})
    assert (
        kept_problems(baseline, updated, BEHAVIOR_KEEPS or frozenset(), FILES, exempt_files=exempt)
        == []
    )
    # Changing Billing's preserved port typing is still caught
    broken_billing = replace(
        updated,
        ports=(PortTyping("Billing::Billing::invoices", "Billing::InvoicePort", True),),
    )
    assert [
        (p.code, p.where)
        for p in kept_problems(
            baseline, broken_billing, BEHAVIOR_KEEPS or frozenset(), FILES, exempt_files=exempt
        )
    ] == [("published-changed", "Billing::Billing::invoices")]


def test_exempt_elements_protects_structure_elements_on_invalidated_part_file() -> None:
    action_order = DirectedFeature(
        "Billing::IssueInvoice", "order", "in", "item", "Billing::Invoice", False
    )
    baseline = replace(
        with_elements(
            PUBLISHED,
            element("Billing::IssueInvoice", "action def", BILLING_FILE, doc="Issues invoice."),
            element("Billing::IssueInvoice::order", "port", BILLING_FILE),
            element("Billing::Billing::issue", "perform", BILLING_FILE),
        ),
        directed=(INVOICE_ITEM, action_order),
        ports=(
            *PUBLISHED.ports,
            PortTyping("Billing::IssueInvoice::order", "Billing::InvoicePort", False),
        ),
    )
    exempt_behavior = frozenset(
        {"Billing::IssueInvoice", "Billing::IssueInvoice::order", "Billing::Billing::issue"}
    )
    exempt_files = frozenset({BILLING_FILE})

    # Rewriting/removing behavior elements + their DirectedFeature/PortTyping is permitted
    replaced_behavior = replace(
        with_elements(
            without(
                without(
                    without(baseline, "Billing::IssueInvoice"),
                    "Billing::IssueInvoice::order",
                ),
                "Billing::Billing::issue",
            ),
            element("Billing::CreateInvoice", "action def", BILLING_FILE, doc="Creates invoice."),
        ),
        directed=(INVOICE_ITEM,),
        ports=PUBLISHED.ports,
    )
    assert (
        kept_problems(
            baseline,
            replaced_behavior,
            BEHAVIOR_KEEPS or frozenset(),
            FILES,
            exempt_files=exempt_files,
            exempt_elements=exempt_behavior,
        )
        == []
    )

    # Modifying/deleting structure elements or adding a part def to the shared file is STILL refused
    mutated_structure = replace(
        changed(
            with_elements(
                without(baseline, "Billing::InvoicePort"),
                element("Billing::Ledger", "part def", BILLING_FILE, doc="Illegal part."),
            ),
            "Billing::Billing",
            doc="Rewritten in behavior!",
        ),
        ports=(
            PortTyping("Billing::Billing::invoices", "Billing::InvoicePort", True),
            PUBLISHED.ports[1],
            baseline.ports[2],
        ),
    )
    problems = kept_problems(
        baseline,
        mutated_structure,
        BEHAVIOR_KEEPS or frozenset(),
        FILES,
        exempt_files=exempt_files,
        exempt_elements=exempt_behavior,
    )
    assert sorted((p.code, p.where) for p in problems) == [
        ("addition-not-allowed", "Billing::Ledger"),
        ("published-changed", "Billing::Billing"),
        ("published-changed", "Billing::Billing::invoices"),
        ("published-changed", "Billing::InvoicePort"),
    ]
