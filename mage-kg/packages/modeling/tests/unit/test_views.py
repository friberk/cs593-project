from dataclasses import replace

import pytest
from mage_core.index.graph import CodeGraph
from mage_core.specs import SpecOperator, SpecReading
from mage_core.sysml import ElementKind, ModelElement, ModelFacts, PropertyMark, SysmlDocument
from mage_core.testing.sysml import STEP_6_VIEWS, FakeSysmlTool, step_5
from mage_modeling.specs import PartSpec, SpecInputs
from mage_modeling.views import views_documents


def element(name: str, kind: ElementKind, document: str = "Shop.sysml") -> ModelElement:
    return ModelElement(name, kind, document, "Documented.", None, (), ())


ROOT = element("Shop::Shop", "part def")
DOCUMENTS = (SysmlDocument("Shop.sysml", "package Shop { part def Shop; }"),)


def test_no_top_file_gives_no_document() -> None:
    assert views_documents(ModelFacts((), frozenset()), ()) == ()


def test_parts_view_selects_the_system_recursively_and_only_parts() -> None:
    result = views_documents(ModelFacts((ROOT,), frozenset()), DOCUMENTS)
    assert len(result) == 1
    assert result[0].path == "Shop/Views.sysml"
    assert "package ShopViews {" in result[0].text
    assert "expose Shop::**;" in result[0].text
    assert (
        "(@SysML::PartDefinition or @SysML::PartUsage) and not @SysML::ConnectionUsage"
        in result[0].text
    )
    assert "render Views::asTreeDiagram;" in result[0].text


@pytest.mark.parametrize(
    ("extra", "view", "selection", "standard"),
    [
        (
            (element("ShopContext::ShopContext", "part def"),),
            "context",
            "ShopContext::ShopContext",
            "StandardViewDefinitions::InterconnectionView",
        ),
        (
            (element("Shop::Shop::piece", "part"),),
            "insideShop",
            "Shop::Shop",
            "StandardViewDefinitions::InterconnectionView",
        ),
        (
            (element("Shop::Api", "port def"),),
            "interfaces",
            "Shop::Api",
            "StandardViewDefinitions::GridView",
        ),
        (
            (element("Shop::Run", "action def"),),
            "actionsShop",
            "Shop::Run",
            "StandardViewDefinitions::ActionFlowView",
        ),
        (
            (element("Shop::Buy", "use case def"),),
            "useCases",
            "Shop::Buy",
            "OpenSysMLRenderings::CaseView",
        ),
        (
            (element("Shop::Safe", "requirement def"),),
            "requirements",
            "Shop::Safe",
            "StandardViewDefinitions::GridView",
        ),
    ],
)
def test_content_gets_its_standard_view(
    extra: tuple[ModelElement, ...], view: str, selection: str, standard: str
) -> None:
    text = views_documents(ModelFacts((ROOT, *extra), frozenset()), DOCUMENTS)[0].text
    assert f"view {view} : {standard}" in text
    assert f"expose {selection};" in text


def test_model_without_content_gets_no_optional_views() -> None:
    text = views_documents(ModelFacts((ROOT,), frozenset()), DOCUMENTS)[0].text
    for name in (
        "context",
        "insideShop",
        "interfaces",
        "actionsShop",
        "useCases",
        "requirements",
        "satisfaction",
        "verification",
    ):
        assert f"view {name} " not in text


def test_order_of_facts_and_documents_does_not_change_a_byte() -> None:
    facts = ModelFacts(
        (ROOT, element("Shop::Z", "port def"), element("Shop::A", "port def")), frozenset()
    )
    documents = (*DOCUMENTS, SysmlDocument("Shop/Views.sysml", "old text"))
    assert views_documents(facts, documents) == views_documents(
        replace(facts, elements=tuple(reversed(facts.elements))), tuple(reversed(documents))
    )


def test_each_part_with_ports_in_the_top_file_gets_an_inside_view() -> None:
    facts = ModelFacts(
        (ROOT, element("Shop::Worker", "part def"), element("Shop::Worker::api", "port")),
        frozenset(),
    )
    text = views_documents(facts, DOCUMENTS)[0].text
    assert "view insideWorker :" in text
    assert "expose Shop::Worker;" in text


def test_inside_view_names_distinguish_parts_that_share_a_short_name() -> None:
    facts = ModelFacts(
        (
            ROOT,
            element("A::Worker", "part def", "Shop/A.sysml"),
            element("A::Worker::api", "port", "Shop/A.sysml"),
            element("B::Worker", "part def", "Shop/B.sysml"),
            element("B::Worker::api", "port", "Shop/B.sysml"),
        ),
        frozenset(),
    )
    text = views_documents(facts, DOCUMENTS)[0].text
    assert "view insideA_Worker :" in text
    assert "view insideB_Worker :" in text


def test_an_action_used_by_a_piece_gets_that_pieces_action_view() -> None:
    facts = ModelFacts(
        (ROOT, element("Shop::Worker", "part def"), element("Shop::Run", "action def")),
        frozenset(),
        references=(("Shop::Worker::run", "Shop::Run"),),
    )
    text = views_documents(facts, DOCUMENTS)[0].text
    assert "view actionsWorker : StandardViewDefinitions::ActionFlowView" in text


async def test_the_contracts_generated_views_are_what_the_generator_writes_over_step_5() -> None:
    """`mage_core` cannot import the generator, so the fake's contract holds a copy of what it
    writes over `step_5()` (with its own views left out): this test keeps the copy true."""
    model = [document for document in step_5() if document.path != "Bookshop/Views.sysml"]

    generated = views_documents(await FakeSysmlTool().facts(model), model)

    assert generated == (SysmlDocument("Bookshop/Views.sysml", STEP_6_VIEWS),)


def test_the_views_stage_changes_nothing_for_a_model_with_no_marked_property():
    facts = ModelFacts((ROOT, element("Shop::Safe", "requirement def")), frozenset())
    specs = SpecInputs((), CodeGraph((), ()), {}, {})

    assert views_documents(facts, DOCUMENTS, specs) == views_documents(facts, DOCUMENTS)
    assert "unstatedRequirements" not in views_documents(facts, DOCUMENTS, specs)[0].text


def a_marked_model(operator: str = "Once") -> tuple[ModelFacts, SpecInputs]:
    facts = ModelFacts(
        (
            ROOT,
            element("Shop::Stated", "requirement def"),
            element("Shop::Unstated", "requirement def"),
        ),
        frozenset(),
        property_marks=(
            PropertyMark("Shop::Unstated", ("Shop::Unstated",), "Billing", operator, "Nobody."),
        ),
    )
    reading = SpecReading(
        "Billing", (), (), (), (SpecOperator("Once", 0, 1, frozenset(), frozenset(), frozenset()),)
    )
    part = PartSpec("Billing::Billing", "Billing", (), reading, (), ())
    return facts, SpecInputs((part,), CodeGraph((), ()), {}, {})


def test_a_marked_property_is_shown_apart_from_the_requirements_a_document_states():
    facts, specs = a_marked_model()
    text = views_documents(facts, DOCUMENTS, specs)[0].text

    assert (
        "view requirements : StandardViewDefinitions::GridView {\n        expose Shop::Stated;"
        in text
    )
    assert "view unstatedRequirements : StandardViewDefinitions::GridView" in text
    assert "expose Shop::Unstated;" in text
    assert text.count("expose Shop::Unstated;") == 1


def test_a_mark_no_specification_confirms_is_shown_with_the_stated_requirements():
    facts, specs = a_marked_model(operator="Elsewhere")
    text = views_documents(facts, DOCUMENTS, specs)[0].text

    assert "unstatedRequirements" not in text
    assert text.count("expose Shop::Unstated;") == 1


def test_a_model_whose_requirements_are_all_marked_has_no_requirements_view():
    facts, specs = a_marked_model()
    only = replace(
        facts, elements=tuple(e for e in facts.elements if e.qualified_name != "Shop::Stated")
    )
    text = views_documents(only, DOCUMENTS, specs)[0].text

    assert "view requirements " not in text
    assert "view unstatedRequirements " in text


def test_system_stage_model_writes_parts_and_context_views_only() -> None:
    facts = ModelFacts(
        (
            ROOT,
            element("Shop::Billing", "part def", "Shop/Billing.sysml"),
            element("ShopContext::ShopContext", "part def"),
        ),
        frozenset(),
    )
    docs = (
        *DOCUMENTS,
        SysmlDocument("Shop/Billing.sysml", "package Billing { part def Billing; }"),
    )
    text = views_documents(facts, docs)[0].text

    assert "view parts : StandardViewDefinitions::GeneralView" in text
    assert "view context : StandardViewDefinitions::InterconnectionView" in text
    for absent in ("inside", "interfaces", "actions", "useCases", "requirements"):
        assert f"view {absent}" not in text


def test_verdicts_stage_specifications_document_drives_unstated_requirements_view() -> None:
    facts, specs = a_marked_model()
    specs_doc = SysmlDocument(
        "Shop/Specifications.sysml",
        "package ShopSpecifications { verification def BillingSpecification { } }\n",
    )
    docs = (*DOCUMENTS, specs_doc)
    text = views_documents(facts, docs, specs)[0].text

    assert "view requirements : StandardViewDefinitions::GridView" in text
    assert "view unstatedRequirements : StandardViewDefinitions::GridView" in text
    assert "expose Shop::Stated;" in text
    assert "expose Shop::Unstated;" in text
    assert views_documents(facts, docs, None)[0].text.count("unstatedRequirements") == 0
