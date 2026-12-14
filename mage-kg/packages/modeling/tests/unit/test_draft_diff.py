"""Unit tests for pure IO-free `mage_modeling.draft_diff`."""

from __future__ import annotations

from mage_core.drafts import DraftScope
from mage_core.sysml import (
    Case,
    DirectedFeature,
    ElementKind,
    Joining,
    ModelElement,
    ModelFacts,
    Planned,
    PortTyping,
    Satisfaction,
    Source,
    SysmlDocument,
    WayInTie,
)
from mage_modeling.draft_diff import (
    DraftDiff,
    ElementDelta,
    PlannedDelta,
    PlannedItem,
    TlaPropertyDelta,
    draft_diff,
)


def _el(
    qname: str,
    kind: ElementKind,
    document: str,
    *,
    doc: str | None = "Documented.",
    element_id: str | None = None,
    realizations: tuple[str, ...] = (),
    unassigned: tuple[str, ...] = (),
    sources: tuple[Source, ...] = (),
    planned: tuple[Planned, ...] = (),
) -> ModelElement:
    return ModelElement(
        qname,
        kind,
        document,
        doc,
        element_id,
        realizations,
        unassigned,
        sources=sources,
        planned=planned,
    )


def _empty_facts() -> ModelFacts:
    return ModelFacts(elements=(), libraries=frozenset())


def test_greenfield_add_draft_computes_planned_items_and_added_targets() -> None:
    draft_facts = ModelFacts(
        elements=(
            _el("Billing", "package", "Billing.sysml"),
            _el(
                "Billing::Billing",
                "part def",
                "Billing.sysml",
                planned=(Planned("services/billing.py", "Implement billing module"),),
            ),
            _el(
                "Billing::IssueInvoice",
                "action def",
                "Billing.sysml",
                planned=(Planned("services/billing.py", "Implement issue_invoice"),),
            ),
            _el(
                "BillingRequirements::InvoiceUnique",
                "requirement def",
                "Billing/Requirements.sysml",
                sources=(Source("docs/requirements.md", "Invoices are unique."),),
                planned=(Planned("services/billing.py", "Enforce unique invoice IDs"),),
            ),
            _el(
                "BillingVerification::InvoiceTests",
                "verification def",
                "Billing/Verification.sysml",
                planned=(Planned("tests/test_billing.py", "Verify invoice issuance"),),
            ),
        ),
        libraries=frozenset(),
        cases=(
            Case(
                "BillingVerification::InvoiceTests",
                "verification",
                "Billing/Verification.sysml",
                "Billing::Billing",
                (),
                ("BillingRequirements::InvoiceUnique",),
                (),
            ),
        ),
    )

    diff = draft_diff(_empty_facts(), draft_facts)

    assert isinstance(diff, DraftDiff)
    assert diff.parts == ElementDelta(added=("Billing::Billing",))
    assert diff.actions == ElementDelta(added=("Billing::IssueInvoice",))
    assert diff.requirements == ElementDelta(added=("BillingRequirements::InvoiceUnique",))
    assert diff.verification_cases == ElementDelta(added=("BillingVerification::InvoiceTests",))
    assert diff.planned == PlannedDelta(
        added=(
            PlannedItem(
                "Billing::Billing",
                "part def",
                "Billing.sysml",
                "services/billing.py",
                "Implement billing module",
            ),
            PlannedItem(
                "Billing::IssueInvoice",
                "action def",
                "Billing.sysml",
                "services/billing.py",
                "Implement issue_invoice",
            ),
            PlannedItem(
                "BillingRequirements::InvoiceUnique",
                "requirement def",
                "Billing/Requirements.sysml",
                "services/billing.py",
                "Enforce unique invoice IDs",
            ),
            PlannedItem(
                "BillingVerification::InvoiceTests",
                "verification def",
                "Billing/Verification.sysml",
                "tests/test_billing.py",
                "Verify invoice issuance",
            ),
        ),
        current=(
            PlannedItem(
                "Billing::Billing",
                "part def",
                "Billing.sysml",
                "services/billing.py",
                "Implement billing module",
            ),
            PlannedItem(
                "Billing::IssueInvoice",
                "action def",
                "Billing.sysml",
                "services/billing.py",
                "Implement issue_invoice",
            ),
            PlannedItem(
                "BillingRequirements::InvoiceUnique",
                "requirement def",
                "Billing/Requirements.sysml",
                "services/billing.py",
                "Enforce unique invoice IDs",
            ),
            PlannedItem(
                "BillingVerification::InvoiceTests",
                "verification def",
                "Billing/Verification.sysml",
                "tests/test_billing.py",
                "Verify invoice issuance",
            ),
        ),
    )
    assert diff.scope == DraftScope(
        added_targets=("services/billing.py", "tests/test_billing.py"),
        modified_targets=(),
        removed_targets=(),
        touched_parts=("Billing::Billing",),
    )


def test_brownfield_adjust_computes_modified_elements_and_realizing_targets() -> None:
    base_facts = ModelFacts(
        elements=(
            _el("Bookshop::Bookshop", "part def", "Bookshop.sysml"),
            _el(
                "Payments::Payments",
                "part def",
                "Bookshop/Payments.sysml",
                element_id="el-1",
                realizations=("services/payments/**",),
            ),
            _el("Payments::Payments::charges", "port", "Bookshop/Payments.sysml"),
            _el("Payments::ChargePort", "port def", "Bookshop/Payments.sysml"),
            _el("Payments::ChargeOrder", "action def", "Bookshop/Payments.sysml"),
            _el(
                "PaymentsVerification::ChargeTests",
                "verification def",
                "Bookshop/PaymentsVerification.sysml",
                realizations=("tests/test_payments.py",),
            ),
        ),
        libraries=frozenset(),
        ports=(PortTyping("Payments::Payments::charges", "Payments::ChargePort", False),),
        directed=(
            DirectedFeature("Payments::ChargePort", "amount", "in", "item", "ScalarValues::Real"),
        ),
        way_ins=(WayInTie("Payments::ChargeOrder", "services/payments/api.py", "charge_order"),),
        cases=(
            Case(
                "PaymentsVerification::ChargeTests",
                "verification",
                "Bookshop/PaymentsVerification.sysml",
                "Payments::Payments",
                (),
                ("Reqs::ChargeOnce",),
                (),
            ),
        ),
    )

    draft_facts = ModelFacts(
        elements=(
            _el("Bookshop::Bookshop", "part def", "Bookshop.sysml"),
            # element_id omitted / changed alone must NOT mark Payments::Payments modified
            _el(
                "Payments::Payments",
                "part def",
                "Bookshop/Payments.sysml",
                element_id=None,
                realizations=("services/payments/**",),
            ),
            _el("Payments::Payments::charges", "port", "Bookshop/Payments.sysml"),
            _el("Payments::Payments::refunds", "port", "Bookshop/Payments.sysml"),
            _el("Payments::ChargePort", "port def", "Bookshop/Payments.sysml"),
            _el("Payments::ChargeOrder", "action def", "Bookshop/Payments.sysml"),
            _el(
                "PaymentsVerification::ChargeTests",
                "verification def",
                "Bookshop/PaymentsVerification.sysml",
                realizations=("tests/test_payments.py",),
            ),
        ),
        libraries=frozenset(),
        ports=(
            PortTyping("Payments::Payments::charges", "Payments::ChargePort", True),
            PortTyping("Payments::Payments::refunds", "Payments::ChargePort", False),
        ),
        directed=(
            DirectedFeature("Payments::ChargePort", "amount", "in", "item", "ScalarValues::Real"),
            DirectedFeature(
                "Payments::ChargePort", "currency", "in", "item", "ScalarValues::String"
            ),
        ),
        way_ins=(WayInTie("Payments::ChargeOrder", "services/payments/api.py", "charge_order"),),
        cases=(
            Case(
                "PaymentsVerification::ChargeTests",
                "verification",
                "Bookshop/PaymentsVerification.sysml",
                "Payments::Payments",
                (),
                ("Reqs::ChargeOnce", "Reqs::RefundRecorded"),
                (),
            ),
        ),
    )

    diff = draft_diff(base_facts, draft_facts)

    assert diff.parts == ElementDelta()
    assert diff.ports == ElementDelta(
        added=("Payments::Payments::refunds",),
        modified=("Payments::ChargePort", "Payments::Payments::charges"),
    )
    assert diff.actions == ElementDelta()
    assert diff.verification_cases == ElementDelta(modified=("PaymentsVerification::ChargeTests",))
    assert diff.scope == DraftScope(
        added_targets=(),
        modified_targets=("services/payments/**", "tests/test_payments.py"),
        removed_targets=(),
        touched_parts=("Payments::Payments",),
    )


def test_brownfield_action_way_in_adjust_targets_the_actions_way_in_file() -> None:
    base_facts = ModelFacts(
        elements=(
            _el(
                "Payments::Payments",
                "part def",
                "Bookshop/Payments.sysml",
                realizations=("services/payments/**",),
            ),
            _el("Payments::ChargeOrder", "action def", "Bookshop/Payments.sysml"),
        ),
        libraries=frozenset(),
        way_ins=(WayInTie("Payments::ChargeOrder", "services/payments/api.py", "charge_order"),),
    )
    draft_facts = ModelFacts(
        elements=(
            _el(
                "Payments::Payments",
                "part def",
                "Bookshop/Payments.sysml",
                realizations=("services/payments/**",),
            ),
            _el(
                "Payments::ChargeOrder",
                "action def",
                "Bookshop/Payments.sysml",
                doc="Charges an order with idempotency.",
            ),
        ),
        libraries=frozenset(),
        way_ins=(WayInTie("Payments::ChargeOrder", "services/payments/api.py", "charge_order"),),
    )

    diff = draft_diff(base_facts, draft_facts)

    assert diff.actions == ElementDelta(modified=("Payments::ChargeOrder",))
    assert diff.scope == DraftScope(
        added_targets=(),
        modified_targets=("services/payments/api.py",),
        removed_targets=(),
        touched_parts=("Payments::Payments",),
    )


def test_remove_draft_computes_removed_elements_and_removed_targets() -> None:
    base_facts = ModelFacts(
        elements=(
            _el("Bookshop::Bookshop", "part def", "Bookshop.sysml"),
            _el("Bookshop::Bookshop::legacy", "part", "Bookshop.sysml"),
            _el("Bookshop::Bookshop::payments", "part", "Bookshop.sysml"),
            _el("Bookshop::Bookshop::toLegacy", "connection", "Bookshop.sysml"),
            _el(
                "Legacy::Legacy",
                "part def",
                "Bookshop/Legacy.sysml",
                realizations=("services/legacy/**",),
            ),
            _el(
                "LegacyVerification::LegacyTests",
                "verification def",
                "Bookshop/LegacyVerification.sysml",
                realizations=("tests/test_legacy.py",),
            ),
            _el(
                "Payments::Payments",
                "part def",
                "Bookshop/Payments.sysml",
                realizations=("services/payments/**",),
            ),
            _el("Payments::Payments::legacyPort", "port", "Bookshop/Payments.sysml"),
            _el("Reqs::OldReq", "requirement def", "Bookshop/Requirements.sysml"),
        ),
        libraries=frozenset(),
        joinings=(
            Joining(
                "Bookshop::Bookshop::toLegacy",
                "connection",
                "Bookshop.sysml",
                "Bookshop::Bookshop",
                ("Payments::Payments", "Legacy::Legacy"),
                None,
                ("Payments::Payments::legacyPort", None),
            ),
        ),
        satisfactions=(Satisfaction("Reqs::OldReq", "Legacy::Legacy", "Bookshop::Bookshop"),),
    )
    draft_facts = ModelFacts(
        elements=(
            _el("Bookshop::Bookshop", "part def", "Bookshop.sysml"),
            _el("Bookshop::Bookshop::payments", "part", "Bookshop.sysml"),
            _el(
                "Payments::Payments",
                "part def",
                "Bookshop/Payments.sysml",
                realizations=("services/payments/**",),
            ),
        ),
        libraries=frozenset(),
    )

    diff = draft_diff(base_facts, draft_facts)

    assert diff.parts == ElementDelta(
        modified=("Bookshop::Bookshop",),
        removed=("Bookshop::Bookshop::legacy", "Legacy::Legacy"),
    )
    assert diff.ports == ElementDelta(removed=("Payments::Payments::legacyPort",))
    assert diff.connections == ElementDelta(removed=("Bookshop::Bookshop::toLegacy",))
    assert diff.requirements == ElementDelta(removed=("Reqs::OldReq",))
    assert diff.verification_cases == ElementDelta(removed=("LegacyVerification::LegacyTests",))
    assert diff.scope == DraftScope(
        added_targets=(),
        modified_targets=("services/payments/**",),
        removed_targets=("services/legacy/**", "tests/test_legacy.py"),
        touched_parts=("Bookshop::Bookshop", "Legacy::Legacy", "Payments::Payments"),
    )


def test_implementing_planned_element_moves_it_into_modified_targets() -> None:
    base_facts = ModelFacts(
        elements=(
            _el(
                "Billing::Billing",
                "part def",
                "Bookshop/Billing.sysml",
                planned=(Planned("services/billing.py", "New billing service"),),
            ),
        ),
        libraries=frozenset(),
    )
    draft_facts = ModelFacts(
        elements=(
            _el(
                "Billing::Billing",
                "part def",
                "Bookshop/Billing.sysml",
                realizations=("services/billing.py",),
            ),
        ),
        libraries=frozenset(),
    )

    diff = draft_diff(base_facts, draft_facts)

    assert diff.parts == ElementDelta(modified=("Billing::Billing",))
    assert diff.planned == PlannedDelta(
        removed=(
            PlannedItem(
                "Billing::Billing",
                "part def",
                "Bookshop/Billing.sysml",
                "services/billing.py",
                "New billing service",
            ),
        ),
        current=(),
    )
    assert diff.scope == DraftScope(
        added_targets=(),
        modified_targets=("services/billing.py",),
        removed_targets=(),
        touched_parts=("Billing::Billing",),
    )


def test_tla_property_deltas_track_fill_tags_and_cfg_invariants_and_spec_diffs() -> None:
    base_facts = ModelFacts(
        elements=(
            _el(
                "Payments::Payments",
                "part def",
                "Bookshop/Payments.sysml",
                realizations=("services/payments/**",),
            ),
        ),
        libraries=frozenset(),
    )
    base_texts = (
        SysmlDocument(
            "Bookshop/Payments/PaymentsFill.tla",
            "---- MODULE PaymentsFill ----\n"
            "\\* @model Payments Payments::Payments\n"
            "\\* @requirement NoDoubleCharge Reqs::noDoubleCharge\n"
            "NoDoubleCharge == count <= 1\n"
            '\\* @unstated OldProp "legacy"\n'
            "OldProp == TRUE\n"
            "====\n",
        ),
        SysmlDocument(
            "Bookshop/Payments/Payments.cfg",
            "SPECIFICATION Spec\n"
            "INVARIANT NoDoubleCharge\n"
            "INVARIANT OldProp\n"
            "PROPERTY AgentKeepsGenerated\n",
        ),
    )
    draft_texts = (
        SysmlDocument(
            "Bookshop/Payments/PaymentsFill.tla",
            "---- MODULE PaymentsFill ----\n"
            "\\* @model Payments Payments::Payments\n"
            "\\* @requirement NoDoubleCharge Reqs::noDoubleCharge\n"
            "NoDoubleCharge == count = 1\n"
            "\\* @requirement RefundBounded Reqs::refundBounded\n"
            "RefundBounded == refunded <= charged\n"
            "====\n",
        ),
        SysmlDocument(
            "Bookshop/Payments/Payments.cfg",
            "SPECIFICATION Spec\n"
            "INVARIANT NoDoubleCharge\n"
            "INVARIANT RefundBounded\n"
            "PROPERTY AgentKeepsGenerated\n",
        ),
    )

    diff = draft_diff(base_facts, base_facts, base_texts=base_texts, draft_texts=draft_texts)

    assert diff.tla_properties == TlaPropertyDelta(
        added=("PaymentsFill::RefundBounded",),
        modified=("PaymentsFill::NoDoubleCharge",),
        removed=("PaymentsFill::OldProp",),
    )
    assert "Payments::Payments" in diff.scope.touched_parts
    assert diff.scope.modified_targets == ("services/payments/**",)

    explicit = TlaPropertyDelta(added=("Custom::Prop",))
    overridden = draft_diff(base_facts, base_facts, spec_diffs=explicit)
    assert overridden.tla_properties == explicit


def test_identical_facts_with_only_element_ids_changed_produce_empty_diff() -> None:
    base = ModelFacts(
        elements=(_el("Bookshop::Bookshop", "part def", "Bookshop.sysml", element_id="id-1"),),
        libraries=frozenset(),
    )
    draft = ModelFacts(
        elements=(_el("Bookshop::Bookshop", "part def", "Bookshop.sysml", element_id="id-99"),),
        libraries=frozenset(),
    )

    diff = draft_diff(base, draft)

    assert diff.parts.is_empty
    assert diff.ports.is_empty
    assert diff.connections.is_empty
    assert diff.actions.is_empty
    assert diff.requirements.is_empty
    assert diff.verification_cases.is_empty
    assert diff.tla_properties.is_empty
    assert diff.planned.is_empty
    assert diff.scope == DraftScope()


async def test_draft_diff_integrates_with_fake_sysml_tool_facts() -> None:
    from mage_core.testing.sysml import FakeSysmlTool
    from mage_modeling.library import MAGE_FILE, MAGE_SYSML

    tool = FakeSysmlTool()
    mage_doc = SysmlDocument(MAGE_FILE, MAGE_SYSML)
    base_docs = [
        mage_doc,
        SysmlDocument(
            "Bookshop.sysml",
            "package Bookshop {\n"
            "    part def Bookshop {\n"
            "        doc /* Bookshop system. */\n"
            "        part payments : Payments::Payments;\n"
            "    }\n"
            "}\n",
        ),
        SysmlDocument(
            "Bookshop/Payments.sysml",
            "package Payments {\n"
            "    port def ChargePort;\n"
            "    part def Payments {\n"
            "        doc /* Takes payments. */\n"
            '        @Mage::Realization { path = "services/payments.py"; }\n'
            "        port charges : ChargePort;\n"
            "    }\n"
            "}\n",
        ),
    ]
    draft_docs = [
        *base_docs[:1],
        SysmlDocument(
            "Bookshop.sysml",
            "package Bookshop {\n"
            "    part def Bookshop {\n"
            "        doc /* Bookshop system. */\n"
            "        part payments : Payments::Payments;\n"
            "        part billing : Billing::Billing;\n"
            "        connection invoicing connect payments.invoices to billing.invoices;\n"
            "    }\n"
            "}\n",
        ),
        SysmlDocument(
            "Bookshop/Payments.sysml",
            "package Payments {\n"
            "    port def ChargePort;\n"
            "    port def InvoicePort;\n"
            "    part def Payments {\n"
            "        doc /* Takes payments. */\n"
            '        @Mage::Realization { path = "services/payments.py"; }\n'
            "        port charges : ChargePort;\n"
            "        port invoices : ~InvoicePort;\n"
            "    }\n"
            "}\n",
        ),
        SysmlDocument(
            "Bookshop/Billing.sysml",
            "package Billing {\n"
            "    part def Billing {\n"
            "        doc /* Issues invoices. */\n"
            '        @Mage::Planned { target = "services/billing.py"; '
            'reason = "Create billing service"; }\n'
            "        port invoices : Payments::InvoicePort;\n"
            "    }\n"
            "}\n",
        ),
    ]

    diff = draft_diff(await tool.facts(base_docs), await tool.facts(draft_docs))

    assert diff.parts == ElementDelta(added=("Billing::Billing", "Bookshop::Bookshop::billing"))
    assert diff.ports == ElementDelta(
        added=(
            "Billing::Billing::invoices",
            "Payments::InvoicePort",
            "Payments::Payments::invoices",
        )
    )
    assert diff.connections == ElementDelta(added=("Bookshop::Bookshop::invoicing",))
    assert diff.scope == DraftScope(
        added_targets=("services/billing.py",),
        modified_targets=("services/payments.py",),
        removed_targets=(),
        touched_parts=("Billing::Billing", "Bookshop::Bookshop", "Payments::Payments"),
    )
