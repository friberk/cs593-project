"""Unit tests for pure precomputed `realizations` map builder (`mage_modeling.realizations`)."""

from mage_core.specs import TraceStep
from mage_core.sysml import (
    Case,
    ModelElement,
    ModelFacts,
    Satisfaction,
    SpecificationMark,
    SysmlDocument,
)
from mage_modeling.realizations import build_realizations
from mage_modeling.specs.published import published_verdicts
from mage_modeling.specs.verdicts import Verdict


def _part_def(
    qualified_name: str,
    document: str,
    realizations: tuple[str, ...] = (),
) -> ModelElement:
    return ModelElement(qualified_name, "part def", document, None, None, realizations, ())


def test_build_realizations_empty_facts_returns_empty_map() -> None:
    facts = ModelFacts(elements=(), libraries=frozenset())

    assert build_realizations(facts) == {}


def test_build_realizations_extracts_patterns_requirements_cases_and_violated_verdicts() -> None:
    facts = ModelFacts(
        elements=(
            _part_def("Bookshop::Bookshop", "Bookshop.sysml"),
            _part_def(
                "Payments::Payments",
                "Bookshop/Payments.sysml",
                ("src/payments/**/*.py", "src/payments/api.py"),
            ),
            _part_def(
                "Billing::Billing",
                "Bookshop/Billing.sysml",
                ("src/billing.py",),
            ),
            ModelElement(
                "Bookshop::Bookshop::payments",
                "part",
                "Bookshop.sysml",
                None,
                None,
                (),
                (),
            ),
            ModelElement(
                "Verify::PaymentsTests",
                "verification def",
                "Bookshop/PaymentsVerification.sysml",
                None,
                None,
                ("tests/test_payments.py",),
                (),
            ),
            ModelElement(
                "Reqs::RefundDone",
                "requirement def",
                "Bookshop/Requirements.sysml",
                None,
                None,
                (),
                (),
            ),
            ModelElement(
                "Payments::Charge",
                "action def",
                "Bookshop/Payments.sysml",
                None,
                None,
                (),
                (),
            ),
        ),
        libraries=frozenset(),
        satisfactions=(
            Satisfaction("Reqs::ChargeOnce", "Payments::Payments", "Bookshop::Bookshop"),
            Satisfaction("Reqs::RefundDone", "Payments::Payments", "Bookshop::Bookshop"),
        ),
        cases=(
            # Subject is Payments, verifies one satisfied req (deduped) plus one new req
            Case(
                "Verify::VerifyChargeOrder",
                "verification",
                "Bookshop/PaymentsVerification.sysml",
                "Payments::Payments",
                (),
                ("Reqs::ChargeOnce", "Reqs::DeclineZero"),
                (),
            ),
            # Subject is Bookshop, verifies a requirement satisfied by Payments -> linked to both
            Case(
                "Verify::VerifyRefund",
                "verification",
                "Bookshop/BookshopVerification.sysml",
                "Bookshop::Bookshop",
                (),
                ("Reqs::RefundDone",),
                (),
            ),
            # Use case must NOT appear in verification_cases
            Case(
                "Reqs::PayOrder",
                "use case",
                "Bookshop/Requirements.sysml",
                "Payments::Payments",
                (),
                ("Reqs::IgnoredUseCaseReq",),
                (),
            ),
        ),
    )
    verdicts = (
        Verdict(
            part="Payments::Payments",
            module="Payments",
            config="Payments",
            scenario="base",
            assumptions=(),
            property="ValidOrder",
            result="holds",
            states=12,
            trace=(),
        ),
        Verdict(
            part="Payments::Payments",
            module="Payments",
            config="Payments_concurrent",
            scenario="concurrent",
            assumptions=("two callers",),
            property="InvoiceRace",
            result="violated",
            states=8,
            trace=(TraceStep("Charge", {}),),
        ),
        Verdict(
            part="Payments::Payments",
            module="Payments",
            config="Payments_retry",
            scenario="retry",
            assumptions=("retries",),
            property="InvoiceRace",
            result="violated",
            states=9,
            trace=(TraceStep("Retry", {}),),
        ),
        Verdict(
            part="Payments::Payments",
            module="Payments",
            config="Payments_slow",
            scenario="slow",
            assumptions=("slow",),
            property="EventualDone",
            result="unchecked",
            states=100,
            trace=(),
        ),
        Verdict(
            part="Bookshop::Bookshop",
            module="Bookshop",
            config="Bookshop_race",
            scenario="race",
            assumptions=("overlap",),
            property="Payments_InvoiceRace",
            result="violated",
            states=15,
            trace=(TraceStep("Pay", {}),),
        ),
    )

    built = build_realizations(facts, verdicts=verdicts)

    assert "version_id" not in built
    assert built == {
        "Billing::Billing": {
            "patterns": ["src/billing.py"],
            "requirements_count": 0,
            "verification_cases": [],
            "violated_verdicts": [],
        },
        "Bookshop::Bookshop": {
            "patterns": [],
            "requirements_count": 1,
            "verification_cases": ["Verify::VerifyRefund"],
            "violated_verdicts": ["Bookshop::Payments_InvoiceRace"],
        },
        "Payments::Payments": {
            "patterns": ["src/payments/**/*.py", "src/payments/api.py"],
            "requirements_count": 3,
            "verification_cases": ["Verify::VerifyChargeOrder", "Verify::VerifyRefund"],
            "violated_verdicts": ["Payments::InvoiceRace"],
        },
    }


def test_build_realizations_matches_verdict_by_specification_mark_when_part_blank() -> None:
    facts = ModelFacts(
        elements=(_part_def("Gateway::Gateway", "Bookshop/Gateway.sysml", ("src/gw.py",)),),
        libraries=frozenset(),
        specifications=(
            SpecificationMark(
                ("Gateway::Gateway",),
                "Bookshop/Specifications.sysml",
                "Bookshop/Gateway/Gateway.tla",
                "Gateway",
            ),
        ),
    )
    verdicts = (
        Verdict(
            part="",
            module="Gateway",
            config="Gateway_lost",
            scenario="lost",
            assumptions=("lost reply",),
            property="AtMostOneTakePerRequest",
            result="violated",
            states=10,
            trace=(TraceStep("Take", {}),),
        ),
    )

    built = build_realizations(facts, verdicts=verdicts)

    assert built == {
        "Gateway::Gateway": {
            "patterns": ["src/gw.py"],
            "requirements_count": 0,
            "verification_cases": [],
            "violated_verdicts": ["Gateway::AtMostOneTakePerRequest"],
        }
    }


def test_build_realizations_integrates_with_published_verdicts() -> None:
    specs_doc = SysmlDocument(
        "Bookshop/Specifications.sysml",
        "package BookshopSpecifications {\n"
        "    verification def GatewaySpecification {\n"
        '        @Mage::Specification { path = "G.tla"; module = "Gateway"; config = "G.cfg"; }\n'
        "        subject gateway : Gateway::Gateway;\n"
        "    }\n"
        '    @Mage::Verdict about GatewaySpecification { config = "G_lost.cfg"; '
        'result = "violated"; property = "AtMostOneTake"; states = 12; trace = ""; '
        'assumptions = "lost"; }\n'
        "}\n",
    )
    facts = ModelFacts(
        elements=(_part_def("Gateway::Gateway", "Bookshop/Gateway.sysml", ("src/gw.py",)),),
        libraries=frozenset(),
    )

    built = build_realizations(facts, verdicts=published_verdicts((specs_doc,), ()))

    assert built == {
        "Gateway::Gateway": {
            "patterns": ["src/gw.py"],
            "requirements_count": 0,
            "verification_cases": [],
            "violated_verdicts": ["Gateway::AtMostOneTake"],
        }
    }
