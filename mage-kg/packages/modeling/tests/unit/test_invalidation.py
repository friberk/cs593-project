"""Pure unit tests for `mage_modeling.derivation.invalidation` (Spec 4 §§3.2-3.3)."""

from dataclasses import replace

import pytest
from mage_core.index.graph import CodeGraph, GraphNode, GraphRelation
from mage_core.sysml import (
    ElementKind,
    ModelElement,
    ModelFacts,
    Planned,
    SysmlDocument,
)
from mage_modeling.conformance import ConformanceFinding, ConformanceReport
from mage_modeling.derivation.invalidation import (
    AGENT_PASSES,
    CODE_INVALIDATED_PASSES,
    TEST_INVALIDATED_PASSES,
    dependency_cone,
    extend_invalidation_for_requests,
    file_ownership_exemptions,
    plan_invalidation,
    pull_request_parts,
    sibling_uses,
)


def _el(
    qualified_name: str,
    kind: ElementKind = "part def",
    document: str = "Bookshop.sysml",
    *,
    doc: str | None = "Documented.",
    element_id: str | None = None,
    realizations: tuple[str, ...] = (),
    unassigned: tuple[str, ...] = (),
    planned: tuple[Planned, ...] = (),
) -> ModelElement:
    return ModelElement(
        qualified_name=qualified_name,
        kind=kind,
        document=document,
        doc=doc,
        element_id=element_id,
        realizations=realizations,
        unassigned=unassigned,
        planned=planned,
    )


def _bookshop_facts(*, with_ids: bool = False) -> ModelFacts:
    """Bookshop -> (Billing, Orders, Payments -> (Gateway, Checkout in-place))."""
    return ModelFacts(
        elements=(
            _el("Bookshop", "package", "Bookshop.sysml", doc=None),
            _el(
                "Bookshop::Bookshop",
                "part def",
                "Bookshop.sysml",
                element_id="id-bookshop" if with_ids else None,
            ),
            _el("BookshopContext", "package", "Bookshop.sysml", doc=None),
            _el(
                "BookshopContext::CardProvider",
                "part def",
                "Bookshop.sysml",
                element_id="id-card" if with_ids else None,
            ),
            _el("Billing", "package", "Bookshop/Billing.sysml", doc=None),
            _el(
                "Billing::Billing",
                "part def",
                "Bookshop/Billing.sysml",
                element_id="id-billing" if with_ids else None,
                realizations=("services/billing.py",),
            ),
            _el("Orders", "package", "Bookshop/Orders.sysml", doc=None),
            _el(
                "Orders::Orders",
                "part def",
                "Bookshop/Orders.sysml",
                element_id="id-orders" if with_ids else None,
                realizations=("services/orders.py",),
            ),
            _el("Payments", "package", "Bookshop/Payments.sysml", doc=None),
            _el(
                "Payments::Payments",
                "part def",
                "Bookshop/Payments.sysml",
                element_id="id-payments" if with_ids else None,
                realizations=("services/payments/**",),
            ),
            _el(
                "Payments::Checkout",
                "part def",
                "Bookshop/Payments.sysml",
                element_id="id-checkout" if with_ids else None,
                realizations=("services/payments/api.py",),
            ),
            _el("Gateway", "package", "Bookshop/Payments/Gateway.sysml", doc=None),
            _el(
                "Gateway::Gateway",
                "part def",
                "Bookshop/Payments/Gateway.sysml",
                element_id="id-gateway" if with_ids else None,
                realizations=("services/payments/gateway/**",),
            ),
            _el("BillingVerification", "package", "Bookshop/BillingVerification.sysml", doc=None),
            _el(
                "BillingVerification::InvoiceNumbering",
                "verification def",
                "Bookshop/BillingVerification.sysml",
                element_id="id-bill-ver" if with_ids else None,
                realizations=("tests/test_billing.py",),
            ),
            _el("PaymentsVerification", "package", "Bookshop/PaymentsVerification.sysml", doc=None),
            _el(
                "PaymentsVerification::Charging",
                "verification def",
                "Bookshop/PaymentsVerification.sysml",
                element_id="id-pay-ver" if with_ids else None,
                realizations=("tests/test_payments.py",),
            ),
            _el("BookshopRequirements", "package", "Bookshop/Requirements.sysml", doc=None),
            _el(
                "BookshopRequirements::PaidOrder",
                "requirement def",
                "Bookshop/Requirements.sysml",
                element_id="id-req-def" if with_ids else None,
            ),
            _el(
                "BookshopRequirements::paidOrder",
                "requirement",
                "Bookshop/Requirements.sysml",
                doc=None,
                element_id="id-req-usage" if with_ids else None,
            ),
        ),
        libraries=frozenset(),
    )


BOOKSHOP_CODE = frozenset(
    {
        "services/billing.py",
        "services/orders.py",
        "services/payments/api.py",
        "services/payments/gateway/client.py",
        "tests/test_billing.py",
        "tests/test_payments.py",
    }
)
BOOKSHOP_TESTS = frozenset({"tests/test_billing.py", "tests/test_payments.py"})


def _finding(
    code: str,
    part: str | None,
    path: str,
    message: str = "drift",
) -> ConformanceFinding:
    return ConformanceFinding(code=code, part=part, path=path, message=message)


# --- 1. Test-only drift vs code/boundary drift --------------------------------------------------


@pytest.mark.parametrize(
    ("code", "path", "message"),
    [
        ("test-untied", "tests/test_billing.py", "drift"),
        ("test-answered-twice", "tests/test_billing.py", "drift"),
        ("verification-unbacked", "Bookshop/BillingVerification.sysml", "drift"),
        ("subject-not-reached-most", "Bookshop/BillingVerification.sysml", "drift"),
        ("quote-not-found", "Bookshop/BillingVerification.sysml", "drift"),
        ("quote-unobserved", "Bookshop/BillingVerification.sysml", "drift"),
        ("observation-uncited", "Bookshop/BillingVerification.sysml", "drift"),
        ("case-unobserved", "Bookshop/BillingVerification.sysml", "drift"),
        ("source-missing", "Bookshop/BillingVerification.sysml", "drift"),
        ("pattern-matches-nothing", "Bookshop/BillingVerification.sysml", "missing test"),
        (
            "statement-unneeded",
            "Bookshop/BillingVerification.sysml",
            "@Mage::NotVerifying unneeded",
        ),
    ],
)
def test_test_only_drift_invalidates_only_part_in_verification(
    code: str, path: str, message: str
) -> None:
    facts = _bookshop_facts()
    # Payments calls Billing: if Billing had code drift, Payments and Bookshop would invalidate too.
    # For test-only drift, ONLY Billing in verification is invalidated.
    uses = [("Payments::Payments", "Billing::Billing"), ("Orders::Orders", "Payments::Payments")]
    plan = plan_invalidation(
        facts,
        drifted_parts=("Billing::Billing",),
        findings=(_finding(code, "Billing::Billing", path, message),),
        changed_files=("tests/test_billing.py",),
        code=BOOKSHOP_CODE,
        tests=BOOKSHOP_TESTS,
        uses=uses,
    )

    assert plan.fallback_to_full is False
    assert not plan.is_empty
    assert plan.code_parts == frozenset()
    assert plan.test_only_parts == frozenset({"Billing::Billing"})
    assert plan.cone == frozenset()
    assert plan.invalidated == {
        "structure": (),
        "behavior": (),
        "verification": ("Billing::Billing", "Bookshop::Bookshop"),
        "specification": (),
    }
    assert plan.inherited == ("system", "structure", "behavior", "specification")


def test_nested_test_only_drift_closes_parent_of_only_in_verification() -> None:
    facts = _bookshop_facts()
    uses = [("Payments::Payments", "Billing::Billing")]
    plan = plan_invalidation(
        facts,
        drifted_parts=("Gateway::Gateway",),
        findings=(_finding("test-untied", "Gateway::Gateway", "tests/test_gateway.py"),),
        changed_files=("tests/test_gateway.py",),
        code=BOOKSHOP_CODE,
        tests=BOOKSHOP_TESTS,
        uses=uses,
    )

    assert plan.fallback_to_full is False
    assert plan.test_only_parts == frozenset({"Gateway::Gateway"})
    assert plan.invalidated == {
        "structure": (),
        "behavior": (),
        "verification": ("Bookshop::Bookshop", "Gateway::Gateway", "Payments::Payments"),
        "specification": (),
    }
    assert plan.inherited == ("system", "structure", "behavior", "specification")


def test_test_only_drift_with_explicit_request_parts_promotes_to_full_cone() -> None:
    facts = _bookshop_facts()
    uses = [("Payments::Payments", "Billing::Billing")]
    plan = plan_invalidation(
        facts,
        drifted_parts=("Billing::Billing",),
        request_parts=("Billing::Billing",),
        findings=(_finding("test-untied", "Billing::Billing", "tests/test_billing.py"),),
        code=BOOKSHOP_CODE,
        tests=BOOKSHOP_TESTS,
        uses=uses,
    )

    assert plan.fallback_to_full is False
    assert plan.code_parts == frozenset({"Billing::Billing"})
    assert plan.test_only_parts == frozenset()
    expected = ("Billing::Billing", "Bookshop::Bookshop", "Payments::Payments")
    assert plan.invalidated == {p: expected for p in CODE_INVALIDATED_PASSES}
    assert plan.inherited == ("system",)


def test_root_test_only_finding_without_part_invalidates_root_verification_only() -> None:
    facts = _bookshop_facts()
    tests = BOOKSHOP_TESTS | {"tests/test_smoke.py"}
    plan = plan_invalidation(
        facts,
        findings=(_finding("test-untied", None, "tests/test_smoke.py"),),
        changed_files=("tests/test_smoke.py",),
        code=BOOKSHOP_CODE | {"tests/test_smoke.py"},
        tests=tests,
    )

    assert plan.fallback_to_full is False
    assert plan.invalidated == {
        "structure": (),
        "behavior": (),
        "verification": ("Bookshop::Bookshop",),
        "specification": (),
    }
    assert plan.inherited == ("system", "structure", "behavior", "specification")


# --- 2. Dependency cone (`cone(P)`) & code/boundary drift --------------------------------------


def test_cone_includes_ancestors_and_transitive_caller_siblings_but_not_callees() -> None:
    facts = _bookshop_facts()
    # Orders -> Payments -> Billing (callers depend on callees only)
    # Within Payments: Gateway -> Checkout (in-place)
    uses = [
        ("Orders::Orders", "Payments::Payments"),
        ("Payments::Payments", "Billing::Billing"),
        ("Gateway::Gateway", "Payments::Checkout"),
    ]
    # Code drift on Payments::Payments:
    # - Payments is impacted
    # - Orders calls Payments -> caller sibling invalidated
    # - Bookshop is ancestor -> invalidated
    # - Billing is a CALLEE of Payments -> preserved!
    # - Gateway is a child of Payments; not affected when only Payments::Payments drifted
    cone = dependency_cone(("Payments::Payments",), facts, uses=uses)
    assert cone == frozenset({"Bookshop::Bookshop", "Orders::Orders", "Payments::Payments"})

    # Code drift on leaf Gateway::Gateway:
    # - Gateway is impacted
    # - Payments is ancestor -> invalidated
    # - Bookshop is ancestor -> invalidated
    # - Orders calls Payments (caller sibling of ancestor Payments) -> invalidated!
    # - Billing is callee of Payments -> preserved!
    leaf_cone = dependency_cone(("Gateway::Gateway",), facts, uses=uses)
    assert leaf_cone == frozenset(
        {"Bookshop::Bookshop", "Gateway::Gateway", "Orders::Orders", "Payments::Payments"}
    )


def test_cone_handles_inplace_piece_drift_and_sibling_cycles() -> None:
    facts = _bookshop_facts()
    # Mutual cycle between Billing and Orders; Gateway calls Checkout (in-place inside Payments)
    uses = [
        ("Billing::Billing", "Orders::Orders"),
        ("Orders::Orders", "Billing::Billing"),
        ("Gateway::Gateway", "Payments::Checkout"),
    ]
    # Drift on in-place Payments::Checkout -> Gateway calls Checkout -> Gateway invalidated;
    # Checkout lives in Payments -> Payments and Bookshop invalidated; Billing/Orders unaffected.
    cone_inplace = dependency_cone(("Payments::Checkout",), facts, uses=uses)
    assert cone_inplace == frozenset(
        {"Bookshop::Bookshop", "Gateway::Gateway", "Payments::Payments"}
    )

    # Drift on Billing in cycle Billing <-> Orders -> both invalidated + root
    cone_cycle = dependency_cone(("Billing::Billing",), facts, uses=uses)
    assert cone_cycle == frozenset({"Billing::Billing", "Bookshop::Bookshop", "Orders::Orders"})


def test_code_drift_on_part_with_separate_test_only_part_merges_pass_sets() -> None:
    facts = _bookshop_facts()
    # Orders does NOT use Billing; Billing calls Payments (so Payments change wouldn't touch Billing
    # unless Billing called Payments; here Orders calls Payments and Billing is independent).
    uses = [("Orders::Orders", "Payments::Payments")]
    plan = plan_invalidation(
        facts,
        drifted_parts=("Billing::Billing", "Payments::Payments"),
        findings=(
            _finding("way-in-unmodelled", "Payments::Payments", "services/payments/api.py"),
            _finding("test-untied", "Billing::Billing", "tests/test_billing.py"),
        ),
        code=BOOKSHOP_CODE,
        tests=BOOKSHOP_TESTS,
        uses=uses,
    )

    assert plan.fallback_to_full is False
    assert plan.code_parts == frozenset({"Payments::Payments"})
    assert plan.test_only_parts == frozenset({"Billing::Billing"})
    code_tuple = ("Bookshop::Bookshop", "Orders::Orders", "Payments::Payments")
    assert plan.invalidated == {
        "structure": code_tuple,
        "behavior": code_tuple,
        "verification": (
            "Billing::Billing",
            "Bookshop::Bookshop",
            "Orders::Orders",
            "Payments::Payments",
        ),
        "specification": code_tuple,
    }
    assert plan.inherited == ("system",)


def test_spec_code_drift_triggers_code_cone_across_all_four_part_passes() -> None:
    facts = _bookshop_facts()
    plan = plan_invalidation(
        facts,
        drifted_parts=("Billing::Billing",),
        findings=(
            _finding("spec-code-quote", "Billing::Billing", "Bookshop/Billing/BillingFill.tla"),
        ),
        code=BOOKSHOP_CODE,
        tests=BOOKSHOP_TESTS,
    )
    assert plan.fallback_to_full is False
    expected = ("Billing::Billing", "Bookshop::Bookshop")
    assert plan.invalidated == {p: expected for p in CODE_INVALIDATED_PASSES}


def test_sibling_uses_extracts_edges_from_code_graph() -> None:
    facts = _bookshop_facts()
    graph = CodeGraph(
        nodes=(
            GraphNode("n_ord", "place_order", "function", "python", "services/orders.py", 1),
            GraphNode("n_pay", "charge", "function", "python", "services/payments/api.py", 1),
            GraphNode("n_bill", "invoice", "function", "python", "services/billing.py", 1),
            GraphNode(
                "n_gw",
                "post",
                "function",
                "python",
                "services/payments/gateway/client.py",
                1,
            ),
        ),
        relations=(
            GraphRelation("n_ord", "n_pay", "calls"),
            GraphRelation("n_pay", "n_bill", "calls"),
            GraphRelation("n_pay", "n_gw", "calls"),
            # `contains` is in NOT_USES and must not create dependency edges
            GraphRelation("n_bill", "n_ord", "contains"),
        ),
    )
    model_files = frozenset(e.document for e in facts.elements)
    computed = sibling_uses(facts, model_files, BOOKSHOP_CODE, BOOKSHOP_TESTS, graph)
    assert ("Orders::Orders", "Payments::Payments") in computed["Bookshop::Bookshop"]
    assert ("Payments::Payments", "Billing::Billing") in computed["Bookshop::Bookshop"]
    assert ("Billing::Billing", "Orders::Orders") not in computed["Bookshop::Bookshop"]
    assert ("Payments::Checkout", "Gateway::Gateway") in computed["Payments::Payments"]

    plan = plan_invalidation(
        facts,
        drifted_parts=("Billing::Billing",),
        findings=(_finding("exit-unanswered", "Billing::Billing", "services/billing.py"),),
        code=BOOKSHOP_CODE,
        tests=BOOKSHOP_TESTS,
        graph=graph,
    )
    assert plan.invalidated["structure"] == (
        "Billing::Billing",
        "Bookshop::Bookshop",
        "Orders::Orders",
        "Payments::Payments",
    )


def test_request_parts_accepts_short_names_and_part_paths() -> None:
    facts = _bookshop_facts()
    report = ConformanceReport(
        model_version_id="v1",  # type: ignore[arg-type]
        code_version="c1",
        stale=False,
        summary_status="clean",
        changed_files=(),
        ledger=(),
        findings=(),
        drifted_parts=(),
    )
    plan = plan_invalidation(
        facts,
        report=report,
        request_parts=("Billing", "Bookshop/Payments/Gateway"),
        code=BOOKSHOP_CODE,
        tests=BOOKSHOP_TESTS,
    )
    assert plan.fallback_to_full is False
    expected = ("Billing::Billing", "Bookshop::Bookshop", "Gateway::Gateway", "Payments::Payments")
    assert plan.invalidated == {p: expected for p in CODE_INVALIDATED_PASSES}


# --- 3. ADR 0048 runtime request-carrying pull helper -------------------------------------------


def test_pull_request_parts_adds_pulled_part_and_ancestors_to_behavior_only() -> None:
    facts = _bookshop_facts()
    # Initially only Payments + Bookshop were in behavior cone; Payments asks Gateway or Billing.
    active = frozenset({"Bookshop::Bookshop", "Payments::Payments"})
    pulled_billing = pull_request_parts(active, ("Bookshop/Billing",), facts)
    assert pulled_billing == frozenset(
        {"Billing::Billing", "Bookshop::Bookshop", "Payments::Payments"}
    )

    # Pulling deep part Gateway adds Gateway + its parent Payments + Bookshop, not Billing or Orders
    pulled_gw = pull_request_parts(frozenset(), ("Bookshop/Payments/Gateway",), facts)
    assert pulled_gw == frozenset({"Bookshop::Bookshop", "Gateway::Gateway", "Payments::Payments"})

    # Extending an InvalidationPlan adds pulled part + ancestors to `behavior`, `verification`, and
    # `specification`, and clears those passes from `inherited`.
    test_only_plan = plan_invalidation(
        facts,
        drifted_parts=("Billing::Billing",),
        findings=(_finding("test-untied", "Billing::Billing", "tests/test_billing.py"),),
        code=BOOKSHOP_CODE,
        tests=BOOKSHOP_TESTS,
    )
    extended = extend_invalidation_for_requests(
        test_only_plan, ("Bookshop/Payments/Gateway",), facts
    )
    expected_pulled = (
        "Bookshop::Bookshop",
        "Gateway::Gateway",
        "Payments::Payments",
    )
    assert extended.invalidated["structure"] == ()
    assert extended.invalidated["behavior"] == expected_pulled
    assert extended.invalidated["verification"] == (
        "Billing::Billing",
        "Bookshop::Bookshop",
        "Gateway::Gateway",
        "Payments::Payments",
    )
    assert extended.invalidated["specification"] == expected_pulled
    assert extended.inherited == ("system", "structure")


# --- 4. Root structural fallback (`fallback_to_full=True`) --------------------------------------


def test_unassigned_new_code_file_triggers_fallback_to_full() -> None:
    facts = _bookshop_facts()
    plan = plan_invalidation(
        facts,
        code=BOOKSHOP_CODE | {"services/brand_new.py"},
        tests=BOOKSHOP_TESTS,
    )
    assert plan.fallback_to_full is True
    assert any("services/brand_new.py" in reason for reason in plan.fallback_reasons)


def test_not_covered_finding_triggers_fallback_to_full() -> None:
    facts = _bookshop_facts()
    plan = plan_invalidation(
        facts,
        findings=(_finding("not-covered", None, "services/brand_new.py"),),
    )
    assert plan.fallback_to_full is True


def test_explicitly_unassigned_code_file_does_not_trigger_fallback() -> None:
    facts = replace(
        _bookshop_facts(),
        elements=(
            *_bookshop_facts().elements,
            _el(
                "Bookshop::Legacy",
                "item def",
                "Bookshop.sysml",
                unassigned=("services/legacy.py",),
            ),
        ),
    )
    plan = plan_invalidation(
        facts,
        code=BOOKSHOP_CODE | {"services/legacy.py"},
        tests=BOOKSHOP_TESTS,
    )
    assert plan.fallback_to_full is False
    assert plan.is_empty is True


def test_emptied_part_or_emptied_piece_triggers_fallback_to_full() -> None:
    facts = _bookshop_facts()
    # All files of Billing removed
    no_billing = BOOKSHOP_CODE - {"services/billing.py"}
    plan_billing = plan_invalidation(facts, code=no_billing, tests=BOOKSHOP_TESTS)
    assert plan_billing.fallback_to_full is True
    assert any("Billing::Billing" in reason for reason in plan_billing.fallback_reasons)

    # All files of own-agent piece Gateway removed
    no_gateway = BOOKSHOP_CODE - {"services/payments/gateway/client.py"}
    plan_gateway = plan_invalidation(facts, code=no_gateway, tests=BOOKSHOP_TESTS)
    assert plan_gateway.fallback_to_full is True
    assert any("Gateway::Gateway" in reason for reason in plan_gateway.fallback_reasons)


def test_partial_file_removal_and_planned_part_do_not_trigger_emptied_fallback() -> None:
    # Billing realizes two files; removing one leaves the other -> NOT emptied!
    # Also add a @Mage::Planned part with no realizations -> NOT emptied!
    base = _bookshop_facts()
    elements = tuple(
        replace(e, realizations=("services/billing.py", "services/billing_helper.py"))
        if e.qualified_name == "Billing::Billing"
        else e
        for e in base.elements
    )
    facts = replace(
        base,
        elements=(
            *elements,
            _el(
                "Shipping::Shipping",
                "part def",
                "Bookshop/Shipping.sysml",
                planned=(Planned("services/shipping.py", "Future module"),),
            ),
        ),
    )
    plan = plan_invalidation(
        facts,
        drifted_parts=("Billing::Billing",),
        findings=(
            _finding("pattern-matches-nothing", "Billing::Billing", "Bookshop/Billing.sysml"),
        ),
        code=BOOKSHOP_CODE,
        tests=BOOKSHOP_TESTS,
    )
    assert plan.fallback_to_full is False
    assert plan.invalidated["structure"] == ("Billing::Billing", "Bookshop::Bookshop")


def test_empty_cone_returns_empty_invalidated_and_all_agent_passes_inherited() -> None:
    facts = _bookshop_facts()
    plan = plan_invalidation(facts, code=BOOKSHOP_CODE, tests=BOOKSHOP_TESTS)
    assert plan.fallback_to_full is False
    assert plan.is_empty is True
    assert plan.invalidated == {p: () for p in CODE_INVALIDATED_PASSES}
    assert plan.inherited == AGENT_PASSES


# --- 5. File-ownership exemptions & `ids_removable` ---------------------------------------------


def test_file_ownership_exemptions_test_only_exempts_verification_and_requirements() -> None:
    facts = _bookshop_facts(with_ids=True)
    texts = (
        SysmlDocument("Bookshop/Billing/BillingFill.tla", ""),
        SysmlDocument("Bookshop/Payments/PaymentsFill.tla", ""),
        SysmlDocument("Bookshop/Payments.verification.after.0.open.json", "{}"),
        SysmlDocument("Bookshop/Payments.behavior.after.0.open.json", "{}"),
        SysmlDocument("Bookshop/Specifications.trace.json", "{}"),
    )
    invalidated = {
        "structure": (),
        "behavior": (),
        "verification": ("Payments::Payments",),
        "specification": (),
    }

    exemptions = file_ownership_exemptions(invalidated, facts, texts)

    assert exemptions.exempted_files == frozenset(
        {
            "Bookshop/PaymentsVerification.sysml",
            "Bookshop/Requirements.sysml",
            "Bookshop/Payments.verification.after.0.open.json",
        }
    )
    # Only IDs in PaymentsVerification.sysml and Requirements.sysml are removable!
    assert exemptions.ids_removable == frozenset({"id-pay-ver", "id-req-def", "id-req-usage"})
    assert "Bookshop/Payments.sysml" not in exemptions.exempted_files
    assert "Bookshop/BillingVerification.sysml" not in exemptions.exempted_files
    assert "id-payments" not in exemptions.ids_removable
    assert "id-billing" not in exemptions.ids_removable


def test_file_ownership_exemptions_code_cone_excludes_preserved_parts_and_children() -> None:
    facts = _bookshop_facts(with_ids=True)
    texts = (
        SysmlDocument("Bookshop/BookshopFill.tla", ""),
        SysmlDocument("Bookshop/Bookshop.cfg", ""),
        SysmlDocument("Bookshop/Billing/BillingFill.tla", ""),
        SysmlDocument("Bookshop/Payments/PaymentsFill.tla", ""),
        SysmlDocument("Bookshop/Payments/CheckoutFill.tla", ""),
        SysmlDocument("Bookshop/Payments/Gateway/GatewayFill.tla", ""),
        SysmlDocument("Bookshop/Payments.structure.before.0.open.json", "{}"),
        SysmlDocument("Bookshop/Specifications.sysml", ""),
        SysmlDocument("Bookshop/Specifications.trace.json", "{}"),
    )
    invalidated = {
        pass_name: ("Bookshop::Bookshop", "Orders::Orders", "Payments::Payments")
        for pass_name in CODE_INVALIDATED_PASSES
    }

    exemptions = file_ownership_exemptions(invalidated, facts, texts)

    assert exemptions.exempted_files == frozenset(
        {
            "Bookshop.sysml",
            "Bookshop/BookshopVerification.sysml",
            "Bookshop/BookshopFill.tla",
            "Bookshop/Bookshop.cfg",
            "Bookshop/Orders.sysml",
            "Bookshop/OrdersVerification.sysml",
            "Bookshop/Payments.sysml",
            "Bookshop/PaymentsVerification.sysml",
            "Bookshop/Payments/PaymentsFill.tla",
            "Bookshop/Payments/CheckoutFill.tla",
            "Bookshop/Payments.structure.before.0.open.json",
            "Bookshop/Requirements.sysml",
        }
    )
    # Preserved parts (Billing, Gateway) and verdicts artifacts are NOT exempted
    assert "Bookshop/Billing.sysml" not in exemptions.exempted_files
    assert "Bookshop/BillingVerification.sysml" not in exemptions.exempted_files
    assert "Bookshop/Billing/BillingFill.tla" not in exemptions.exempted_files
    assert "Bookshop/Payments/Gateway.sysml" not in exemptions.exempted_files
    assert "Bookshop/Payments/Gateway/GatewayFill.tla" not in exemptions.exempted_files
    assert "Bookshop/Specifications.sysml" not in exemptions.exempted_files
    assert "Bookshop/Specifications.trace.json" not in exemptions.exempted_files

    assert exemptions.ids_removable == frozenset(
        {
            "id-bookshop",
            "id-card",
            "id-orders",
            "id-payments",
            "id-checkout",
            "id-pay-ver",
            "id-req-def",
            "id-req-usage",
        }
    )

    with_verdicts = file_ownership_exemptions(invalidated, facts, texts, include_verdicts=True)
    assert "Bookshop/Specifications.sysml" in with_verdicts.exempted_files
    assert "Bookshop/Specifications.trace.json" in with_verdicts.exempted_files


def test_invalidation_plan_to_json_matches_durable_seed_payload_shape() -> None:
    facts = _bookshop_facts()
    plan = plan_invalidation(
        facts,
        drifted_parts=("Billing::Billing",),
        findings=(_finding("test-untied", "Billing::Billing", "tests/test_billing.py"),),
        code=BOOKSHOP_CODE,
        tests=BOOKSHOP_TESTS,
    )
    payload = plan.to_json(seed_version="ver-123")
    assert payload == {
        "seed_version": "ver-123",
        "fallback_to_full": False,
        "fallback_reasons": [],
        "inherited": ["system", "structure", "behavior", "specification"],
        "invalidated": {
            "structure": [],
            "behavior": [],
            "verification": ["Billing::Billing", "Bookshop::Bookshop"],
            "specification": [],
        },
        "test_only_parts": ["Billing::Billing"],
    }
    assert set(TEST_INVALIDATED_PASSES) == {"verification"}


def test_file_ownership_exemptions_scoped_by_pass_name_and_test_only_parts() -> None:
    base = _bookshop_facts(with_ids=True)
    facts = replace(
        base,
        elements=(
            *base.elements,
            _el(
                "Payments::PayPort",
                "port def",
                "Bookshop/Payments.sysml",
                element_id="id-pay-port",
            ),
            _el(
                "Payments::Payments::pay",
                "port",
                "Bookshop/Payments.sysml",
                doc=None,
                element_id="id-pay-usage",
            ),
            _el(
                "Payments::Payments::charging",
                "connection",
                "Bookshop/Payments.sysml",
                doc=None,
                element_id="id-pay-conn",
            ),
            _el(
                "Payments::ChargeOrder",
                "action def",
                "Bookshop/Payments.sysml",
                element_id="id-charge-act",
            ),
            _el(
                "Payments::ChargeOrder::order",
                "port",
                "Bookshop/Payments.sysml",
                doc=None,
                element_id="id-charge-act-port",
            ),
            _el(
                "Payments::Payments::charge",
                "perform",
                "Bookshop/Payments.sysml",
                doc=None,
                element_id="id-charge-perform",
            ),
            _el(
                "GatewayVerification",
                "package",
                "Bookshop/GatewayVerification.sysml",
                doc=None,
            ),
            _el(
                "GatewayVerification::GatewayCases",
                "verification def",
                "Bookshop/GatewayVerification.sysml",
                element_id="id-gw-ver",
            ),
            _el("BookshopSpecifications", "package", "Bookshop/Specifications.sysml", doc=None),
            _el(
                "BookshopSpecifications::SpecCheck",
                "requirement def",
                "Bookshop/Specifications.sysml",
                element_id="id-spec-req",
            ),
        ),
    )
    texts = (
        SysmlDocument("Bookshop/Payments/PaymentsFill.tla", ""),
        SysmlDocument("Bookshop/Payments/Gateway/GatewayFill.tla", ""),
        SysmlDocument("Bookshop/Payments.structure.after.0.open.json", "{}"),
        SysmlDocument("Bookshop/Payments.behavior.after.0.open.json", "{}"),
        SysmlDocument("Bookshop/Payments/Gateway.verification.after.0.open.json", "{}"),
        SysmlDocument("Bookshop/Payments.verification.after.0.open.json", "{}"),
        SysmlDocument("Bookshop/Requirements.sysml", ""),
        SysmlDocument("Bookshop.requirements.after.0.open.json", "{}"),
        SysmlDocument("Bookshop/Specifications.sysml", ""),
        SysmlDocument("Bookshop/Specifications.trace.json", "{}"),
    )
    invalidated = {
        "structure": ("Bookshop::Bookshop", "Payments::Payments"),
        "behavior": ("Bookshop::Bookshop", "Payments::Payments"),
        "verification": ("Bookshop::Bookshop", "Gateway::Gateway", "Payments::Payments"),
        "specification": ("Bookshop::Bookshop", "Payments::Payments"),
    }
    test_only = frozenset({"Gateway::Gateway"})

    # 1. behavior pass: protects structure elements in Payments.sysml and ignores other passes
    behavior_ex = file_ownership_exemptions(
        invalidated,
        facts,
        texts,
        pass_name="behavior",
        test_only_parts=test_only,
    )
    assert behavior_ex.exempted_files == frozenset(
        {
            "Bookshop.sysml",
            "Bookshop/Payments.sysml",
            "Bookshop/Payments.behavior.after.0.open.json",
        }
    )
    assert behavior_ex.exempt_elements == frozenset(
        {
            "Payments::ChargeOrder",
            "Payments::ChargeOrder::order",
            "Payments::Payments::charge",
        }
    )
    assert behavior_ex.ids_removable == frozenset(
        {"id-charge-act", "id-charge-act-port", "id-charge-perform"}
    )

    # 2. verification pass: with pure test-only Gateway drift, wrappers are skipped
    test_only_inv = {
        "structure": (),
        "behavior": (),
        "verification": ("Bookshop::Bookshop", "Gateway::Gateway", "Payments::Payments"),
        "specification": (),
    }
    verification_ex = file_ownership_exemptions(
        test_only_inv,
        facts,
        texts,
        pass_name="verification",
        test_only_parts=test_only,
    )
    assert verification_ex.exempted_files == frozenset(
        {
            "Bookshop/GatewayVerification.sysml",
            "Bookshop/Payments/Gateway.verification.after.0.open.json",
        }
    )
    assert "Bookshop/BookshopVerification.sysml" not in verification_ex.exempted_files
    assert "Bookshop/PaymentsVerification.sysml" not in verification_ex.exempted_files
    assert verification_ex.exempt_elements == frozenset(
        {
            "GatewayVerification",
            "GatewayVerification::GatewayCases",
        }
    )
    assert verification_ex.ids_removable == frozenset({"id-gw-ver"})

    # 3. specification pass: only invalidated .tla/.cfg (not trace.json), no sysml elements
    spec_ex = file_ownership_exemptions(
        invalidated,
        facts,
        texts,
        pass_name="specification",
        test_only_parts=test_only,
    )
    assert spec_ex.exempted_files == frozenset({"Bookshop/Payments/PaymentsFill.tla"})
    assert spec_ex.exempt_elements == frozenset()
    assert spec_ex.ids_removable == frozenset()

    # 4. requirements pass: only Requirements.sysml + its open json (not Bookshop or Verification)
    req_ex = file_ownership_exemptions(
        invalidated,
        facts,
        texts,
        pass_name="requirements",
        test_only_parts=test_only,
    )
    assert req_ex.exempted_files == frozenset(
        {"Bookshop/Requirements.sysml", "Bookshop.requirements.after.0.open.json"}
    )
    assert req_ex.exempt_elements == frozenset(
        {
            "BookshopRequirements",
            "BookshopRequirements::PaidOrder",
            "BookshopRequirements::paidOrder",
        }
    )
    assert req_ex.ids_removable == frozenset({"id-req-def", "id-req-usage"})

    # 5. verdicts pass: only Specifications.sysml + Specifications.trace.json
    verdicts_ex = file_ownership_exemptions(
        invalidated,
        facts,
        texts,
        pass_name="verdicts",
        test_only_parts=test_only,
    )
    assert verdicts_ex.exempted_files == frozenset(
        {"Bookshop/Specifications.sysml", "Bookshop/Specifications.trace.json"}
    )
    assert verdicts_ex.exempt_elements == frozenset(
        {"BookshopSpecifications", "BookshopSpecifications::SpecCheck"}
    )
    assert verdicts_ex.ids_removable == frozenset({"id-spec-req"})
