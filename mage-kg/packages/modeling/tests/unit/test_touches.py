"""What a change touches, on facts built by hand; the toy's model is held by the integration test
`test_what_a_change_touches_on_the_toy.py`."""

from mage_core.index.graph import GraphNode, GraphRelation, LoadedGraph
from mage_core.index.model import VersionLabel
from mage_core.sysml import (
    Case,
    ModelElement,
    ModelFacts,
    Satisfaction,
    SpecificationMark,
    SysmlDocument,
)
from mage_modeling.touches import (
    CallerWitness,
    Touched,
    TouchesReport,
    TransitiveCaller,
    touches,
    touches_with_callers,
)

FILE = "Bookshop/Payments.sysml"
DOCUMENTS = [SysmlDocument(FILE, "")]


def _facts(*patterns: str) -> ModelFacts:
    return ModelFacts(
        elements=(
            ModelElement("Payments::Payments", "part def", FILE, None, None, patterns, ()),
            ModelElement("Other::Other", "part def", "Other.sysml", None, None, ("**",), ()),
        ),
        libraries=frozenset(),
        satisfactions=(Satisfaction("Reqs::Refunds", "Payments::Payments", "Reqs"),),
        cases=(
            Case(
                "Verify::Refunding",
                "verification",
                "V.sysml",
                "Other::Other",
                (),
                ("Reqs::Refunds",),
                (),
            ),
        ),
        specifications=(
            SpecificationMark(
                ("Payments::Payments",), "Bookshop/Payments.sysml", "specs/P", "Payments"
            ),
        ),
    )


def test_a_path_gives_what_its_element_satisfies_has_verified_and_specifies() -> None:
    assert touches(DOCUMENTS, _facts("services/**"), ["services/pay.py"]) == (
        Touched(
            "services/pay.py",
            "Payments::Payments",
            ("Reqs::Refunds",),
            ("Verify::Refunding",),
            ("Payments",),
        ),
    )


def test_an_element_of_a_document_not_given_is_left_out() -> None:
    assert touches(DOCUMENTS, _facts("nothing/**"), ["services/pay.py"]) == (
        Touched("services/pay.py", None, (), (), ()),
    )


def test_a_malformed_pattern_matches_nothing() -> None:
    assert touches(DOCUMENTS, _facts("../x"), ["x"]) == (Touched("x", None, (), (), ()),)


def _call_graph() -> LoadedGraph:
    nodes = [
        GraphNode("f_pay", "pay()", "function", "python", "services/pay.py", 10),
        GraphNode("f_refund", "refund()", "function", "python", "services/pay.py", 30),
        GraphNode("f_checkout", "checkout()", "function", "python", "services/checkout.py", 15),
        GraphNode("f_api", "post_order()", "function", "python", "api/routes.py", 20),
        GraphNode("file_imp", "services/importer.py", "file", "python", "services/importer.py", 1),
        GraphNode("cls_sub", "SubPay", "class", "python", "services/sub.py", 5),
        GraphNode("file_pay", "services/pay.py", "file", "python", "services/pay.py", 1),
    ]
    relations = [
        GraphRelation(
            "f_checkout",
            "f_pay",
            "calls",
            confidence="EXTRACTED",
            confidence_score=1.0,
            source_location="services/checkout.py:18",
        ),
        GraphRelation(
            "f_api",
            "f_checkout",
            "indirect_call",
            confidence="INFERRED",
            confidence_score=0.7,
            source_location="api/routes.py:25",
        ),
        # non-call relations MUST NOT be walked as callers
        GraphRelation("file_imp", "f_pay", "imports", confidence="EXTRACTED"),
        GraphRelation("cls_sub", "f_pay", "inherits", confidence="EXTRACTED"),
        GraphRelation("file_pay", "f_pay", "contains", confidence="EXTRACTED"),
        # sibling function in same file calling pay()
        GraphRelation(
            "f_refund",
            "f_pay",
            "calls",
            confidence="EXTRACTED",
            confidence_score=1.0,
            source_location="services/pay.py:35",
        ),
    ]
    return LoadedGraph(VersionLabel("v1"), nodes, relations)


def test_touches_with_callers_without_include_callers_skips_graph() -> None:
    report = touches_with_callers(
        DOCUMENTS,
        _facts("services/pay.py"),
        ["services/pay.py"],
        graph=_call_graph(),
        include_callers=False,
    )
    assert report == TouchesReport(
        direct=(
            Touched(
                "services/pay.py",
                "Payments::Payments",
                ("Reqs::Refunds",),
                ("Verify::Refunding",),
                ("Payments",),
            ),
        ),
        transitive_callers=(),
        callers_status="not_requested",
    )


def test_touches_with_callers_reports_unavailable_when_graph_is_missing() -> None:
    report = touches_with_callers(
        DOCUMENTS,
        _facts("services/pay.py"),
        ["services/pay.py"],
        graph=None,
        include_callers=True,
    )
    assert report.callers_status == "unavailable"
    assert report.transitive_callers == ()
    assert len(report.direct) == 1


def test_touches_with_callers_walks_call_relations_only_up_to_depth() -> None:
    docs = [
        SysmlDocument(FILE, ""),
        SysmlDocument("Bookshop/Checkout.sysml", ""),
        SysmlDocument("Bookshop/Api.sysml", ""),
    ]
    facts = ModelFacts(
        elements=(
            ModelElement(
                "Payments::Payments", "part def", FILE, None, None, ("services/pay.py",), ()
            ),
            ModelElement(
                "Checkout::Checkout",
                "part def",
                "Bookshop/Checkout.sysml",
                None,
                None,
                ("services/checkout.py",),
                (),
            ),
            ModelElement("Api::Api", "part def", "Bookshop/Api.sysml", None, None, ("api/**",), ()),
            ModelElement(
                "Importer::Importer",
                "part def",
                FILE,
                None,
                None,
                ("services/importer.py",),
                (),
            ),
        ),
        libraries=frozenset(),
        satisfactions=(Satisfaction("Reqs::Refunds", "Payments::Payments", "Reqs"),),
        cases=(),
        specifications=(),
    )

    depth1 = touches_with_callers(
        docs,
        facts,
        ["services/pay.py"],
        symbols=["services/pay.py#pay"],
        graph=_call_graph(),
        depth=1,
        include_callers=True,
    )
    assert depth1.callers_status == "computed"
    assert {(c.node_id, c.depth) for c in depth1.transitive_callers} == {
        ("f_checkout", 1),
        ("f_refund", 1),
    }

    depth2 = touches_with_callers(
        docs,
        facts,
        ["services/pay.py"],
        symbols=["pay"],
        graph=_call_graph(),
        depth=2,
        include_callers=True,
    )
    assert depth2.callers_status == "computed"
    by_id = {c.node_id: c for c in depth2.transitive_callers}
    assert set(by_id) == {"f_checkout", "f_refund", "f_api"}
    assert "file_imp" not in by_id
    assert "cls_sub" not in by_id
    assert "file_pay" not in by_id

    assert by_id["f_checkout"] == TransitiveCaller(
        node_id="f_checkout",
        label="checkout()",
        kind="function",
        file="services/checkout.py",
        line=15,
        depth=1,
        witness=CallerWitness(
            source_id="f_checkout",
            target_id="f_pay",
            relation="calls",
            direction="caller",
            confidence="EXTRACTED",
            source_location="services/checkout.py:18",
        ),
        elements=(Touched("services/checkout.py", "Checkout::Checkout", (), (), ()),),
    )
    assert by_id["f_api"] == TransitiveCaller(
        node_id="f_api",
        label="post_order()",
        kind="function",
        file="api/routes.py",
        line=20,
        depth=2,
        witness=CallerWitness(
            source_id="f_api",
            target_id="f_checkout",
            relation="indirect_call",
            direction="caller",
            confidence="INFERRED",
            source_location="api/routes.py:25",
        ),
        elements=(Touched("api/routes.py", "Api::Api", (), (), ()),),
    )
