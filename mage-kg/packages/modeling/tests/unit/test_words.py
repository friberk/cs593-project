from mage_core.sysml import ElementKind, ModelElement, ModelFacts, SysmlDocument
from mage_modeling.words import fill_word_problems, word_problems


def facts_of(name: str, kind: ElementKind, doc: str | None) -> ModelFacts:
    return ModelFacts((ModelElement(name, kind, "Model.sysml", doc, None, (), ()),), frozenset())


def found(name: str, kind: ElementKind, doc: str | None) -> list[tuple[str, str]]:
    return [(p.code, p.where) for p in word_problems(facts_of(name, kind, doc))]


def test_a_requirement_doc_of_one_sentence_passes() -> None:
    assert found("R::Pay", "requirement def", "The system shall pay.") == []


def test_a_requirement_doc_of_two_sentences_is_refused() -> None:
    assert found("R::Pay", "requirement def", "The system shall pay. It shall also bill.") == [
        ("doc-not-one-sentence", "R::Pay")
    ]


def test_a_number_with_a_point_does_not_end_a_sentence() -> None:
    assert found("R::Pay", "requirement def", "The system shall answer within 1.5 seconds.") == []


def test_a_question_or_exclamation_ends_a_sentence() -> None:
    assert found("R::Pay", "requirement def", "Does it pay? It shall.") == [
        ("doc-not-one-sentence", "R::Pay")
    ]


def test_the_one_sentence_rule_is_for_requirement_defs_only() -> None:
    assert found("P::Pay", "part def", "Pays. Bills.") == []


def test_component_in_a_name_is_refused() -> None:
    assert found("P::PaymentComponent", "part def", "Pays.") == [
        ("word-component", "P::PaymentComponent")
    ]


def test_component_in_a_doc_is_refused() -> None:
    assert found("P::Port", "port def", "The component's door.") == [("word-component", "P::Port")]
    assert found("U::Pay", "use case def", "A component pays.") == [("word-component", "U::Pay")]


def test_components_in_any_case_is_refused() -> None:
    assert found("P::Pay", "part def", "Components pay.") == [("word-component", "P::Pay")]


def test_a_longer_word_passes() -> None:
    assert found("P::Pay", "part def", "Componentry pays.") == []


def test_the_word_in_a_package_name_before_the_last_segment_passes() -> None:
    assert found("Component::Pay", "part def", "Pays.") == []


def test_the_word_in_a_requirement_doc_passes() -> None:
    assert found("R::Pay", "requirement def", "The component shall pay.") == []


def test_a_requirement_def_named_with_the_word_is_refused() -> None:
    assert found("R::ComponentPays", "requirement def", "The system shall pay.") == [
        ("word-component", "R::ComponentPays")
    ]


# The word in a TLA+ Fill (the specification stage's `_LANGUAGE`: names, comments)

FILL = "Bookshop/Billing/BillingFill.tla"


def in_fill(text: str, path: str = FILL) -> list[tuple[str, str]]:
    return [(p.code, p.where) for p in fill_word_problems((SysmlDocument(path, text),))]


def test_a_fill_that_never_says_the_word_passes() -> None:
    assert in_fill("---- MODULE BillingFill ----\n\\* The invoices issued.\n====\n") == []


def test_the_word_in_a_name_of_a_fill_is_refused_at_its_line() -> None:
    text = "---- MODULE BillingFill ----\nVARIABLES invoiceComponent\n====\n"
    assert in_fill(text) == [("word-component", f"{FILL}:2")]


def test_the_word_in_a_name_with_underscores_or_in_a_string_is_refused() -> None:
    text = 'Billing_component_Load(p) == TRUE\nphase0 == "componentReady"\n'
    assert in_fill(text) == [("word-component", f"{FILL}:1"), ("word-component", f"{FILL}:2")]


def test_the_word_in_a_comment_of_a_fill_is_refused() -> None:
    text = "\\* Each component keeps a counter.\nAgentInit == TRUE (* the components *)\n"
    assert in_fill(text) == [("word-component", f"{FILL}:1"), ("word-component", f"{FILL}:2")]


def test_the_word_in_a_comment_over_several_lines_is_refused_at_its_line() -> None:
    text = "(* The invoices,\n   one per component.\n*)\nAgentInit == TRUE\n"
    assert in_fill(text) == [("word-component", f"{FILL}:2")]


def test_the_word_in_a_sentence_of_a_tag_is_refused() -> None:
    for tag in (
        '\\* @says InvoicesUnique "No two components share a number."',
        '\\* @unstated InvoicesUnique "No component says it."',
        '\\* @assumption concurrent "Two components call it at once."',
        '\\* @nothing "It is a component of no behavior."',
    ):
        assert in_fill(tag) == [("word-component", f"{FILL}:1")], tag


def test_the_word_copied_from_the_code_or_the_model_in_a_tag_passes() -> None:
    for tag in (
        '\\* @code counter lib/component.py ComponentRegistry "self.components += 1"',
        '\\* @test numbered tests/test_component.py test_component "assert component"',
        '\\* @not-specified ComponentA.run ComponentB.take "The reply is not read."',
        "\\* @model counter Registry::Registry",
    ):
        assert in_fill(tag) == [], tag


def test_only_a_fill_is_held_to_the_word() -> None:
    assert in_fill("VARIABLES component\n", "Bookshop/Billing/Billing.tla") == []
    assert in_fill("VARIABLES component\n", "Bookshop/Billing/Billing.cfg") == []


def test_a_longer_word_in_a_fill_passes() -> None:
    assert in_fill("\\* Componentry.\nVARIABLES componentry\n") == []
