"""What a derived model leaves open (requirements and views design, section 4.4): computed, and
never a problem."""

from dataclasses import replace
from typing import Literal

from mage_core.index.graph import CodeGraph, GraphNode, NodeObservation
from mage_core.specs import TraceStep
from mage_core.sysml import (
    Case,
    ElementKind,
    ModelElement,
    ModelFacts,
    PropertyMark,
    Satisfaction,
)
from mage_modeling.findings import (
    Findings,
    ModelFindingsReport,
    NotSpecifiedLeaf,
    Unchecked,
    Violation,
    complete_findings_summary,
    findings,
    render_findings,
)
from mage_modeling.specs.verdicts import Verdict

PAYMENTS_TEST = "tests/test_payments.py"
SMOKE_TEST = "tests/test_smoke.py"
TESTS = frozenset({PAYMENTS_TEST, SMOKE_TEST})


def an_element(qualified_name: str, kind: ElementKind, document: str) -> ModelElement:
    return ModelElement(qualified_name, kind, document, "Documented.", None, (), ())


def a_case(name: str, verifies: tuple[str, ...]) -> Case:
    return Case(name, "verification", "Bookshop/PaymentsVerification.sysml", None, (), verifies, ())


FACTS = ModelFacts(
    elements=(
        an_element("Bookshop::Bookshop", "part def", "Bookshop.sysml"),
        an_element("Payments::Payments", "part def", "Bookshop/Payments.sysml"),
        an_element("Payments::Checkout", "part def", "Bookshop/Payments.sysml"),
        an_element("Gateway::Gateway", "part def", "Bookshop/Payments/Gateway.sysml"),
        an_element("Billing::Billing", "part def", "Bookshop/Billing.sysml"),
        an_element("R::Paid", "requirement def", "Bookshop/Requirements.sysml"),
        an_element("R::Once", "requirement def", "Bookshop/Requirements.sysml"),
        an_element("R::Fast", "requirement def", "Bookshop/Requirements.sysml"),
        an_element("R::paid", "requirement", "Bookshop/Requirements.sysml"),
    ),
    libraries=frozenset(),
    cases=(
        a_case("V::ChargedOnce", ("R::Once",)),
        a_case("V::Smoke", ()),
        Case("R::Pay", "use case", "Bookshop/Requirements.sysml", None, (), ("R::Fast",), ()),
    ),
    satisfactions=(Satisfaction("R::Once", "Payments::Payments", "Bookshop::Bookshop"),),
)
REACH = {
    PAYMENTS_TEST: {"Payments::Payments": 2, "Gateway::Gateway": 1},
    SMOKE_TEST: {},
}


def test_the_findings_are_the_requirements_and_cases_left_open_and_the_parts_no_test_reaches():
    assert findings(FACTS, TESTS, REACH) == Findings(
        unsatisfied=("R::Fast", "R::Paid"),
        unverified=("R::Fast", "R::Paid"),  # a use case verifies nothing
        verifying_nothing=("V::Smoke",),
        unreached=("Billing::Billing",),  # Checkout has no file of its own; the system is no part
    )


def test_a_reach_of_none_does_not_reach_a_part():
    reach = {PAYMENTS_TEST: {"Payments::Payments": 0, "Gateway::Gateway": 0, "Billing::Billing": 4}}
    assert findings(FACTS, TESTS, reach).unreached == ("Gateway::Gateway", "Payments::Payments")


def test_only_the_reach_of_test_files_counts():
    reach = {**REACH, "services/billing.py": {"Billing::Billing": 3}}
    assert findings(FACTS, TESTS, reach).unreached == ("Billing::Billing",)


def test_the_findings_are_written_one_list_each_with_none_for_an_empty_one():
    assert render_findings(findings(FACTS, TESTS, REACH)) == (
        "Requirements nothing satisfies (2):\n"
        "- R::Fast\n"
        "- R::Paid\n"
        "Requirements no verification case verifies (2):\n"
        "- R::Fast\n"
        "- R::Paid\n"
        "Verification cases that verify no requirement (1):\n"
        "- V::Smoke\n"
        "Parts no test file reaches (1):\n"
        "- Billing::Billing"
    )
    assert render_findings(Findings((), (), (), ())) == (
        "Requirements nothing satisfies: none.\n"
        "Requirements no verification case verifies: none.\n"
        "Verification cases that verify no requirement: none.\n"
        "Parts no test file reaches: none."
    )


HTTP_TEST = "tests/test_http.py"
SYSTEMS_CASE = "BookshopVerification::RespondsOverHttp"
UNSEEN = "The framework dispatches each request to its controller."


def with_systems_case(
    not_in_graph: str | None, reach: int = 0
) -> tuple[ModelFacts, dict[str, dict[str, int]]]:
    """The bookshop with a case of the system's own that realizes `tests/test_http.py`, says
    `not_in_graph`, and whose test the graph relates to `reach` code."""
    document = "Bookshop/BookshopVerification.sysml"
    element = ModelElement(
        SYSTEMS_CASE, "verification def", document, "Documented.", None, (HTTP_TEST,), ()
    )
    case = Case(
        SYSTEMS_CASE,
        "verification",
        document,
        "Bookshop::Bookshop",
        (),
        ("R::Fast",),
        (),
        not_in_graph=not_in_graph,
    )
    facts = replace(FACTS, elements=(*FACTS.elements, element), cases=(*FACTS.cases, case))
    return facts, {**REACH, HTTP_TEST: {"Bookshop::Bookshop": reach}}


def test_a_systems_case_backed_by_a_reading_where_the_graph_gives_no_reach_is_listed():
    facts, reach = with_systems_case(UNSEEN)
    tests = TESTS | {HTTP_TEST}

    found = findings(facts, tests, reach)

    assert found.unseen == (f"{SYSTEMS_CASE}: {HTTP_TEST} ({UNSEEN})",)
    assert render_findings(found).endswith(
        "Verified by a reading; the graph gives no reach (1):\n"
        f"- {SYSTEMS_CASE}: {HTTP_TEST} ({UNSEEN})"
    )


def test_a_case_is_not_listed_as_read_without_a_reason_or_where_the_graph_gives_reach():
    def unseen(not_in_graph: str | None, reach: int = 0) -> tuple[str, ...]:
        facts, test_reach = with_systems_case(not_in_graph, reach)
        return findings(facts, TESTS | {HTTP_TEST}, test_reach).unseen

    assert unseen(None) == ()  # unbacked: a problem of the checks, not a finding
    assert unseen(" ") == ()
    assert unseen(UNSEEN, reach=2) == ()
    assert "the graph gives no reach" not in render_findings(findings(FACTS, TESTS, REACH))


MODULE = "Billing"


def a_verdict(
    prop: str,
    result: Literal["holds", "violated", "unchecked"],
    *,
    scenario: str = "base",
    assumptions: tuple[str, ...] = (),
    trace: tuple[str, ...] = (),
) -> Verdict:
    return Verdict(
        "Billing::Billing",
        MODULE,
        MODULE if scenario == "base" else f"{MODULE}_{scenario}",
        scenario,
        assumptions,
        prop,
        result,
        10,
        tuple(TraceStep(action, {}) for action in ("Initial predicate", *trace)),
    )


VERDICTS = (
    a_verdict("InvoiceOnce", "violated", trace=("Issue", "Issue")),
    a_verdict(
        "NoLoss", "violated", scenario="retries", assumptions=("Two retries.",), trace=("Drop",)
    ),
    a_verdict("Fair", "unchecked"),
    a_verdict("Sound", "holds"),
)
STATED = {(MODULE, "InvoiceOnce"): "R::Once"}


def test_a_violated_property_is_reported_with_its_scenario_assumptions_requirement_and_trace():
    assert findings(FACTS, TESTS, REACH, VERDICTS, STATED).violated == (
        Violation("Billing::Billing", "InvoiceOnce", "base", (), "R::Once", ("Issue", "Issue")),
        Violation(
            "Billing::Billing", "NoLoss", "retries", ("Two retries.",), "unstated", ("Drop",)
        ),
    )


def test_a_property_that_holds_is_no_finding():
    held = (a_verdict("Sound", "holds"),)
    found = findings(FACTS, TESTS, REACH, held, STATED)
    assert (found.violated, found.unchecked) == ((), ())


def test_a_property_not_checked_to_the_end_is_listed_with_its_scenario():
    assert findings(FACTS, TESTS, REACH, VERDICTS, STATED).unchecked == (
        Unchecked("Billing::Billing", "Fair", "base"),
    )


REQUIREMENTS_FILE = "Bookshop/Requirements.sysml"
MARKED = ModelFacts(
    elements=(
        *FACTS.elements,
        an_element("R::once", "requirement", REQUIREMENTS_FILE),
        an_element("R::fast", "requirement", REQUIREMENTS_FILE),
    ),
    libraries=frozenset(),
    references=(("R::once", "R::Once"), ("R::fast", "R::Fast")),
    property_marks=(
        PropertyMark("R::Once", ("R::Once",), MODULE, "InvoiceOnce", "No document says it."),
        PropertyMark("R::Fast", ("R::Fast",), MODULE, "Quick", "Only the code says it."),
        # a stated property's mark: about the usage it states, written in the attachment's package
        PropertyMark("Specs", ("R::paid",), MODULE, "Paid", ""),
    ),
)


def test_the_marked_requirements_are_listed_apart_by_their_usage_and_a_stated_one_never_is():
    """A requirement is named by its usage on both sides: a `@requirement` tag names one, and a
    marked definition is listed by the usage that types it (g4.18)."""
    found = findings(MARKED, TESTS, REACH, (), {(MODULE, "InvoiceOnce"): "R::once"})
    assert found.unstated_requirements == ("R::fast",)


def test_a_marked_requirement_no_document_states_is_not_unsatisfied():
    """`satisfy` allocates a stated requirement to a part; a property read out of the code is the
    part's whose specification defines it, and is listed under the unstated ones only (R36)."""
    facts = replace(
        MARKED,
        elements=(
            *MARKED.elements,
            an_element("R::Once", "requirement def", REQUIREMENTS_FILE),
            an_element("R::Paid", "requirement def", REQUIREMENTS_FILE),
        ),
    )
    found = findings(facts, TESTS, REACH)
    assert "R::Once" not in found.unsatisfied
    assert "R::Paid" in found.unsatisfied
    assert "R::once" in found.unstated_requirements


def test_the_mark_of_a_stated_property_is_no_unstated_requirement():
    assert "Specs" not in findings(MARKED, TESTS, REACH).unstated_requirements
    assert "R::paid" not in findings(MARKED, TESTS, REACH).unstated_requirements


def test_a_marked_requirement_with_no_usage_is_listed_by_its_definition():
    unused = ModelFacts(
        elements=FACTS.elements, libraries=frozenset(), property_marks=MARKED.property_marks[:1]
    )
    assert findings(unused, TESTS, REACH).unstated_requirements == ("R::Once",)


def test_the_same_input_gives_the_same_text_with_the_specification_lists_after_the_others():
    text = render_findings(findings(FACTS, TESTS, REACH, VERDICTS, STATED))
    assert text == render_findings(findings(FACTS, TESTS, REACH, tuple(reversed(VERDICTS)), STATED))
    assert text.endswith(
        "Properties the specifications violate (2):\n"
        "- Billing::Billing, InvoiceOnce, base run: states R::Once; actions: Issue, Issue\n"
        "- Billing::Billing, NoLoss, scenario retries (Two retries.): "
        "states no requirement (unstated); actions: Drop\n"
        "Properties not checked to the end (1):\n"
        "- Billing::Billing, Fair, base run"
    )


def test_a_leaf_that_is_not_specified_is_reported_with_the_reason_the_generator_gave():
    reasons = (("Gateway::Gateway", "its action forks"), ("Billing::Billing", "a join"))
    found = findings(FACTS, TESTS, REACH, not_specified=reasons)
    assert found.not_specified == (
        NotSpecifiedLeaf("Billing::Billing", "a join"),
        NotSpecifiedLeaf("Gateway::Gateway", "its action forks"),
    )
    assert render_findings(found).endswith(
        "Leaves not specified (2):\n"
        "- Billing::Billing: a join\n"
        "- Gateway::Gateway: its action forks"
    )


def test_the_ways_in_with_one_path_no_action_is_tied_to_are_listed():
    untied = ("Payments::Payments: `status` in services/payments/api.py",)
    found = findings(FACTS, TESTS, REACH, ways_in_untied=untied)
    assert found.ways_in_untied == untied
    assert render_findings(found).endswith(
        "Ways in with one path out that no action of the behavior is tied to (1):\n"
        "- Payments::Payments: `status` in services/payments/api.py"
    )


def test_no_untied_way_in_says_nothing_of_them():
    assert "Ways in with one path out" not in render_findings(findings(FACTS, TESTS, REACH))


def test_a_case_that_rests_on_no_observation_mage_could_read_is_listed_apart():
    """The rule owes nothing the reader cannot find (`mtk-dq6.51`, ruling 1): it is a finding."""
    facts, reach = with_systems_case(UNSEEN, reach=1)
    tests = TESTS | {HTTP_TEST}
    only_runs = CodeGraph(
        (GraphNode("http_fn", "test_front_page()", "function", "python", HTTP_TEST, 1),),
        (),
    )
    checks = CodeGraph(
        (
            GraphNode(
                "http_fn",
                "test_front_page()",
                "function",
                "python",
                HTTP_TEST,
                1,
                observations=(NodeObservation(2, "assert", "assert client.get('/').ok"),),
            ),
        ),
        (),
    )

    listed = findings(facts, tests, reach, graph=only_runs)

    assert listed.unobserved == (
        f"{SYSTEMS_CASE}: rests on no observation MAGE could read ({HTTP_TEST})",
    )
    assert "Claims that rest on no observation MAGE could read (1):" in render_findings(listed)
    assert findings(facts, tests, reach, graph=checks).unobserved == ()
    assert findings(facts, tests, reach).unobserved == ()  # no graph: nothing to say


def test_complete_findings_summary_computes_all_four_graph_and_source_backed_lists() -> None:
    facts, reach = with_systems_case(UNSEEN, reach=0)
    tests = TESTS | {HTTP_TEST}
    only_runs = CodeGraph(
        (GraphNode("http_fn", "test_front_page()", "function", "python", HTTP_TEST, 1),),
        (),
    )
    untied = ("Payments::Payments: `status` in services/payments/api.py",)

    report = complete_findings_summary(
        facts,
        tests=tests,
        test_reach=reach,
        ways_in_untied=untied,
        frozen_graph=only_runs,
        test_statuses={HTTP_TEST: "verified"},
    )

    assert isinstance(report, ModelFindingsReport)
    assert report.findings.unreached == ("Billing::Billing",)
    assert report.findings.unseen == (f"{SYSTEMS_CASE}: {HTTP_TEST} ({UNSEEN})",)
    assert report.findings.ways_in_untied == untied
    assert report.findings.unobserved == (
        f"{SYSTEMS_CASE}: rests on no observation MAGE could read ({HTTP_TEST})",
    )
    for key in (
        "unsatisfied",
        "unverified",
        "verifying_nothing",
        "unreached",
        "unseen",
        "ways_in_untied",
        "unobserved",
    ):
        assert report.statuses[key] == "computed"


def test_complete_findings_summary_marks_unavailable_when_frozen_graph_is_missing() -> None:
    report = complete_findings_summary(
        FACTS,
        tests=None,
        test_reach=None,
        ways_in_untied=None,
        frozen_graph=None,
    )

    assert report.statuses["unreached"] == "unavailable"
    assert report.statuses["unseen"] == "unavailable"
    assert report.statuses["ways_in_untied"] == "unavailable"
    assert report.statuses["unobserved"] == "unavailable"
    assert report.findings.unreached == ()
    assert report.findings.unseen == ()
    assert report.findings.ways_in_untied == ()
    assert report.findings.unobserved == ()
    # model-only categories remain computed
    assert report.statuses["unsatisfied"] == "computed"
    assert report.findings.unsatisfied == ("R::Fast", "R::Paid")


def test_complete_findings_summary_reports_source_changed_and_source_unavailable() -> None:
    facts, reach = with_systems_case(UNSEEN, reach=0)
    tests = TESTS | {HTTP_TEST}
    only_runs = CodeGraph(
        (GraphNode("http_fn", "test_front_page()", "function", "python", HTTP_TEST, 1),),
        (),
    )

    changed = complete_findings_summary(
        facts,
        tests=tests,
        test_reach=reach,
        ways_in_untied=(),
        ways_in_status="source_changed",
        frozen_graph=only_runs,
        test_statuses={HTTP_TEST: "source_changed"},
    )
    assert changed.statuses["unreached"] == "computed"
    assert changed.statuses["unseen"] == "computed"
    assert changed.statuses["ways_in_untied"] == "source_changed"
    assert changed.statuses["unobserved"] == "source_changed"
    # never trusts changed source bytes
    assert changed.findings.ways_in_untied == ()
    assert changed.findings.unobserved == ()

    legacy = complete_findings_summary(
        facts,
        tests=tests,
        test_reach=reach,
        ways_in_untied=None,
        ways_in_status="source_unavailable",
        frozen_graph=only_runs,
        unobserved_status="source_unavailable",
    )
    assert legacy.statuses["ways_in_untied"] == "source_unavailable"
    assert legacy.statuses["unobserved"] == "source_unavailable"
    assert legacy.findings.ways_in_untied == ()
    assert legacy.findings.unobserved == ()


def test_remaining_planned_elements_are_surfaced_under_planned_unimplemented() -> None:
    from mage_core.sysml import Planned

    planned_part = replace(
        an_element("Shipping::Shipping", "part def", "Bookshop/Shipping.sysml"),
        planned=(Planned("services/shipping.py", "Implement shipping dispatcher"),),
    )
    planned_req = replace(
        an_element("R::TrackParcel", "requirement def", "Bookshop/Requirements.sysml"),
        planned=(Planned("tests/test_shipping.py", "Add tracking test"),),
    )
    facts_with_planned = replace(FACTS, elements=(*FACTS.elements, planned_part, planned_req))

    found = findings(facts_with_planned, TESTS, REACH)
    rendered = render_findings(found)
    summary = complete_findings_summary(facts_with_planned, TESTS, REACH)

    assert found.planned_unimplemented == (
        "R::TrackParcel -> tests/test_shipping.py (Add tracking test)",
        "Shipping::Shipping -> services/shipping.py (Implement shipping dispatcher)",
    )
    assert "planned-unimplemented" in rendered
    assert "Shipping::Shipping -> services/shipping.py (Implement shipping dispatcher)" in rendered
    assert "R::TrackParcel -> tests/test_shipping.py (Add tracking test)" in rendered
    assert summary.statuses["planned_unimplemented"] == "computed"
    assert summary.findings.planned_unimplemented == found.planned_unimplemented


def test_no_planned_elements_omits_planned_unimplemented_section() -> None:
    rendered = render_findings(findings(FACTS, TESTS, REACH))

    assert "planned-unimplemented" not in rendered
