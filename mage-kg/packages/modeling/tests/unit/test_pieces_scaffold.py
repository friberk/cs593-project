from collections.abc import Sequence

from mage_core.sysml import AddPart, ModelElement, ModelFacts, SysmlDocument
from mage_modeling.recipe import PartRef, ScaffoldInput
from mage_modeling.scaffolds.pieces import pieces_scaffold

PAYMENTS = PartRef("Bookshop/Payments", "Bookshop/Payments.sysml", False)
ROOT = PartRef("Bookshop", "Bookshop.sysml", True)


def _def(name: str, file: str) -> ModelElement:
    return ModelElement(name, "part def", file, None, None, (), ())


def _given(
    part: PartRef,
    elements: Sequence[ModelElement],
    files: Sequence[str],
    references: Sequence[tuple[str, str]] = (),
) -> ScaffoldInput:
    return ScaffoldInput(
        part=part,
        facts=ModelFacts(tuple(elements), frozenset(), references=tuple(references)),
        documents=tuple(SysmlDocument(f, "") for f in files),
        tests=frozenset(),
        own_tests=None,
        pairs=None,
        result={},
    )


_PAYMENTS_DEFS = (
    _def("Payments::Payments", "Bookshop/Payments.sysml"),
    _def("Payments::Checkout", "Bookshop/Payments.sysml"),
    _def("Gateway::Gateway", "Bookshop/Payments/Gateway.sysml"),
)
_FILES = ("Bookshop/Payments.sysml", "Bookshop/Payments/Gateway.sysml")


def test_an_own_agent_piece_and_an_in_place_piece_each_get_a_usage() -> None:
    given = _given(PAYMENTS, _PAYMENTS_DEFS, _FILES)

    assert pieces_scaffold(given) == (
        AddPart("Bookshop/Payments.sysml", "Payments::Payments", "gateway", "Gateway::Gateway"),
        AddPart("Bookshop/Payments.sysml", "Payments::Payments", "checkout", "Checkout"),
    )


def test_a_piece_already_used_under_another_name_gets_none() -> None:
    given = _given(
        PAYMENTS,
        _PAYMENTS_DEFS,
        _FILES,
        [("Payments::Payments::cashier", "Payments::Checkout")],
    )

    assert pieces_scaffold(given) == (
        AddPart("Bookshop/Payments.sysml", "Payments::Payments", "gateway", "Gateway::Gateway"),
    )


def test_a_usage_deeper_than_the_definition_does_not_count() -> None:
    given = _given(
        PAYMENTS,
        _PAYMENTS_DEFS,
        _FILES,
        [("Payments::Payments::gateway::inner", "Gateway::Gateway")],
    )

    assert AddPart(
        "Bookshop/Payments.sysml", "Payments::Payments", "gateway", "Gateway::Gateway"
    ) in pieces_scaffold(given)


def test_the_root_gets_none() -> None:
    elements = (
        _def("Bookshop::Bookshop", "Bookshop.sysml"),
        _def("Payments::Payments", "Bookshop/Payments.sysml"),
    )

    assert (
        pieces_scaffold(_given(ROOT, elements, ("Bookshop.sysml", "Bookshop/Payments.sysml"))) == ()
    )


def test_a_part_with_no_pieces_gives_nothing() -> None:
    elements = (_def("Payments::Payments", "Bookshop/Payments.sysml"),)

    assert pieces_scaffold(_given(PAYMENTS, elements, ("Bookshop/Payments.sysml",))) == ()


def test_a_taken_name_gets_a_two() -> None:
    elements = (
        *_PAYMENTS_DEFS,
        ModelElement("Payments::Payments::checkout", "part", _FILES[0], None, None, (), ()),
    )

    edits = pieces_scaffold(_given(PAYMENTS, elements, _FILES))

    assert AddPart(_FILES[0], "Payments::Payments", "checkout2", "Checkout") in edits


def test_a_part_whose_definition_is_not_declared_gives_nothing() -> None:
    elements = (_def("Gateway::Gateway", "Bookshop/Payments/Gateway.sysml"),)

    assert pieces_scaffold(_given(PAYMENTS, elements, _FILES)) == ()
