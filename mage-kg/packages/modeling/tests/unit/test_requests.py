"""How a request from one part travels (up to the lowest part that holds both the asker and the
owner, down to the owner, and back to the asker), what each turn is told of it, and the requests
a turn may not make."""

from collections.abc import Mapping
from dataclasses import replace

import pytest
from mage_core.sysml import DirectedFeature, ElementKind, ModelElement, ModelFacts, Step
from mage_modeling.recipe import PartRef, ScaffoldInput
from mage_modeling.requests import (
    Asked,
    Direction,
    answer_refusal,
    asked_in,
    owner_of,
    reason_declined,
    render_carried,
    render_own,
    request_refusal,
    route,
)

# A model like the toy's when Payments (or Gateway) asks: Billing's `InvoicePort` has no
# `settled` yet, and `SettledAmount`, which Billing will declare to take the request up, is not
# declared either.
_ELEMENTS: tuple[tuple[str, ElementKind, str], ...] = (
    ("Mage", "package", "Mage.sysml"),
    ("Mage::Crossing", "other", "Mage.sysml"),
    ("Bookshop", "package", "Bookshop.sysml"),
    ("Bookshop::Bookshop", "part def", "Bookshop.sysml"),
    ("Billing", "package", "Bookshop/Billing.sysml"),
    ("Billing::Billing", "part def", "Bookshop/Billing.sysml"),
    ("Billing::InvoicePort", "port def", "Bookshop/Billing.sysml"),
    ("Billing::Invoice", "item def", "Bookshop/Billing.sysml"),
    ("Billing::IssueInvoice", "action def", "Bookshop/Billing.sysml"),
    ("Payments", "package", "Bookshop/Payments.sysml"),
    ("Payments::Payments", "part def", "Bookshop/Payments.sysml"),
    ("Payments::PaymentRequestsPort", "port def", "Bookshop/Payments.sysml"),
    ("Payments::ChargeOrder", "action def", "Bookshop/Payments.sysml"),
    ("Gateway", "package", "Bookshop/Payments/Gateway.sysml"),
    ("Gateway::Gateway", "part def", "Bookshop/Payments/Gateway.sysml"),
    ("Gateway::ChargePort", "port def", "Bookshop/Payments/Gateway.sysml"),
    ("Gateway::HandleCharge", "action def", "Bookshop/Payments/Gateway.sysml"),
    ("Requirements", "package", "Bookshop/Requirements.sysml"),
    ("Requirements::PaidOrderInvoiced", "requirement def", "Bookshop/Requirements.sysml"),
)
FACTS = ModelFacts(
    tuple(
        ModelElement(name, kind, document, "Documented.", None, (), ())
        for name, kind, document in _ELEMENTS
    ),
    frozenset(),
)

ROOT = "Bookshop"
PAYMENTS = "Bookshop/Payments"
BILLING = "Bookshop/Billing"
GATEWAY = "Bookshop/Payments/Gateway"

PAYMENTS_PART = PartRef(PAYMENTS, "Bookshop/Payments.sysml", is_root=False)

TOY_REQUEST: dict[str, object] = {
    "element": "Billing::InvoicePort",
    "direction": "in",
    "item": "settled",
    "item_type": "Billing::SettledAmount",
    "asked_by": "Payments::ChargeOrder",
}
"""The toy's request in its result, as `toy_derivation.settled_request` gives it."""


def asked(asker: str, *, answered: bool = False) -> Asked:
    return Asked(
        asker=asker,
        owner=BILLING,
        element="Billing::InvoicePort",
        direction="in",
        item="settled",
        item_type="Billing::SettledAmount",
        asked_by="Payments::ChargeOrder" if asker == PAYMENTS else "Gateway::HandleCharge",
        answered=answered,
    )


# --- the routing ---------------------------------------------------------------------------------


def test_a_request_beside_goes_up_from_the_asker() -> None:
    routing = route((asked(PAYMENTS),), PAYMENTS)
    assert routing.up == (asked(PAYMENTS),)
    assert routing.own == ()
    assert dict(routing.down) == {}


def test_a_request_beside_goes_down_to_the_owner_from_the_part_that_holds_both() -> None:
    routing = route((asked(PAYMENTS),), ROOT)
    assert dict(routing.down) == {"Billing": (asked(PAYMENTS),)}
    assert routing.own == ()
    assert routing.up == ()


def test_a_request_is_its_owners_own_at_the_owner() -> None:
    routing = route((asked(PAYMENTS),), BILLING)
    assert routing.own == (asked(PAYMENTS),)
    assert dict(routing.down) == {}
    assert routing.up == ()


def test_an_answered_request_beside_goes_back_down_to_the_asker() -> None:
    answer = asked(PAYMENTS, answered=True)
    assert dict(route((answer,), ROOT).down) == {"Payments": (answer,)}
    assert route((answer,), PAYMENTS).own == (answer,)


def test_an_answered_request_goes_up_from_the_owner() -> None:
    answer = asked(PAYMENTS, answered=True)
    assert route((answer,), BILLING).up == (answer,)


def test_an_answered_request_across_goes_down_through_the_askers_parent() -> None:
    answer = asked(GATEWAY, answered=True)
    assert dict(route((answer,), ROOT).down) == {"Payments": (answer,)}
    assert dict(route((answer,), PAYMENTS).down) == {"Gateway": (answer,)}
    assert route((answer,), GATEWAY).own == (answer,)


def test_a_request_across_goes_up_through_the_askers_parent() -> None:
    assert route((asked(GATEWAY),), PAYMENTS).up == (asked(GATEWAY),)


def test_a_request_to_the_askers_own_parent_is_own_at_the_parent() -> None:
    to_parent = Asked(
        asker=GATEWAY,
        owner=PAYMENTS,
        element="Payments::PaymentRequestsPort",
        direction="out",
        item="settled",
        item_type="Billing::SettledAmount",
        asked_by="Gateway::HandleCharge",
    )
    assert route((to_parent,), GATEWAY).up == (to_parent,)
    assert route((to_parent,), PAYMENTS).own == (to_parent,)


def test_a_path_that_only_starts_like_the_part_is_not_under_it() -> None:
    other = Asked(
        asker=PAYMENTS,
        owner="Bookshop/Billings",
        element="Billings::Port",
        direction="in",
        item="x",
        item_type="Billings::X",
        asked_by="Payments::ChargeOrder",
    )
    assert route((other,), BILLING).up == (other,)


def test_each_group_keeps_the_order_of_the_input() -> None:
    first, second = asked(PAYMENTS), asked(GATEWAY, answered=True)
    third = Asked(
        asker=GATEWAY,
        owner=BILLING,
        element="Billing::InvoicePort",
        direction="out",
        item="receipt",
        item_type="Billing::Invoice",
        asked_by="Gateway::HandleCharge",
    )
    assert route((third, second, first), ROOT).down == {
        "Billing": (third, first),
        "Payments": (second,),
    }


def test_done_marks_a_request_answered_and_keeps_the_rest() -> None:
    assert asked(PAYMENTS).done() == asked(PAYMENTS, answered=True)


def test_a_request_declined_is_answered_with_the_owners_reason() -> None:
    declined = asked(PAYMENTS).done(declined="Billing never learns the settled amount.")
    assert declined == replace(
        asked(PAYMENTS, answered=True), declined="Billing never learns the settled amount."
    )
    assert asked(PAYMENTS).declined == ""


def test_a_request_reads_back_from_its_json() -> None:
    declined = asked(PAYMENTS).done(declined="It is never settled.")
    for request in (asked(PAYMENTS), asked(GATEWAY, answered=True), declined):
        assert Asked.from_json(request.to_json()) == request


# --- the owner ---------------------------------------------------------------------------------


def test_the_owner_of_a_port_definition_is_the_part_whose_file_declares_it() -> None:
    assert owner_of("Billing::InvoicePort", FACTS) == BILLING
    assert owner_of("Gateway::ChargePort", FACTS) == GATEWAY
    assert owner_of("Bookshop::Bookshop", FACTS) == ROOT


def test_a_name_no_element_has_has_no_owner() -> None:
    assert owner_of("Billing::Nowhere", FACTS) is None


def test_an_element_of_a_step_file_or_of_mages_library_has_no_owner() -> None:
    assert owner_of("Requirements::PaidOrderInvoiced", FACTS) is None
    assert owner_of("Mage::Crossing", FACTS) is None


# --- what a turn is told -------------------------------------------------------------------------


def test_no_request_renders_nothing() -> None:
    assert render_own(()) == ""
    assert render_carried(()) == ""


def test_a_request_for_the_owners_file_names_every_field_and_the_way_out() -> None:
    text = render_own((asked(PAYMENTS),))
    assert text == (
        "A request for your own file, from `Bookshop/Payments`: `Billing::InvoicePort` needs "
        "`in item settled : Billing::SettledAmount;`, for `Payments::ChargeOrder`. Make that "
        "change in your file, or decline it in your result's `declined` with a reason."
    )


def test_an_answered_request_tells_the_asker_to_use_it_or_decline_it() -> None:
    text = render_own((asked(PAYMENTS, answered=True),))
    assert text == (
        "Your request is answered: `Bookshop/Billing` has had its piece of work for "
        "`Billing::InvoicePort` (`in item settled : Billing::SettledAmount;`, for "
        "`Payments::ChargeOrder`). Use it in `Payments::ChargeOrder`, or decline it in your "
        "result's `declined` with a reason."
    )


def test_a_declined_request_tells_the_asker_the_owners_reason() -> None:
    reason = "Billing never learns the settled amount."
    text = render_own((asked(PAYMENTS).done(declined=reason),))
    assert text == (
        "Your request is declined: `Bookshop/Billing` did not add "
        "`in item settled : Billing::SettledAmount;` to `Billing::InvoicePort`, for "
        "`Payments::ChargeOrder`. Keep `Payments::ChargeOrder` written against what "
        "`Billing::InvoicePort` has. The reason it gave: Billing never learns the settled amount."
    )


def test_several_own_requests_render_one_paragraph_each() -> None:
    text = render_own((asked(PAYMENTS), asked(GATEWAY, answered=True)))
    first, second = text.split("\n\n")
    assert first.startswith("A request for your own file")
    assert second.startswith("Your request is answered")


def test_carried_requests_say_they_ask_nothing_of_the_part_and_name_every_field() -> None:
    text = render_carried((asked(GATEWAY), asked(PAYMENTS, answered=True)))
    head, *bullets = text.split("\n")
    # a request passes through a part on its way down to a piece or up to the part above
    assert head == (
        "MAGE carries these requests through your part. None asks anything of your own file:"
    )
    assert bullets == [
        "- from `Bookshop/Payments/Gateway` to `Bookshop/Billing`: `Billing::InvoicePort` needs "
        "`in item settled : Billing::SettledAmount;`, for `Gateway::HandleCharge`",
        "- the answer from `Bookshop/Billing` back to `Bookshop/Payments`: "
        "`Billing::InvoicePort` needs `in item settled : Billing::SettledAmount;`, for "
        "`Payments::ChargeOrder`",
    ]


# --- the requests a turn may not make -----------------------------------------------------------


def given(*requests: object, part: PartRef = PAYMENTS_PART) -> ScaffoldInput:
    return ScaffoldInput(
        part=part,
        facts=FACTS,
        documents=(),
        tests=frozenset(),
        own_tests=None,
        pairs=None,
        result={"summary": "Done.", "requests": list(requests)},
    )


def test_the_toys_request_is_not_refused() -> None:
    assert request_refusal(given(TOY_REQUEST)) == ()


def test_gateways_request_across_is_not_refused() -> None:
    gateway = PartRef(GATEWAY, "Bookshop/Payments/Gateway.sysml", is_root=False)
    request = {**TOY_REQUEST, "asked_by": "Gateway::HandleCharge"}
    assert request_refusal(given(request, part=gateway)) == ()


def test_a_result_with_no_requests_is_not_refused() -> None:
    plain = ScaffoldInput(
        part=PAYMENTS_PART,
        facts=FACTS,
        documents=(),
        tests=frozenset(),
        own_tests=None,
        pairs=None,
        result={"summary": "Done."},
    )
    assert request_refusal(plain) == ()


@pytest.mark.parametrize("field", ["element", "direction", "item", "item_type", "asked_by"])
def test_a_request_that_lacks_a_field_is_refused(field: str) -> None:
    request = {k: v for k, v in TOY_REQUEST.items() if k != field}
    (sentence,) = request_refusal(given(request))
    assert f"`{field}`" in sentence


def test_a_request_with_an_empty_field_is_refused() -> None:
    (sentence,) = request_refusal(given({**TOY_REQUEST, "item": ""}))
    assert "`item`" in sentence


def test_a_request_with_a_direction_other_than_in_or_out_is_refused() -> None:
    (sentence,) = request_refusal(given({**TOY_REQUEST, "direction": "inout"}))
    assert "`inout`" in sentence
    assert "`in` or `out`" in sentence


def test_a_request_for_an_element_no_parts_file_declares_is_refused() -> None:
    for element in ("Billing::Nowhere", "Requirements::PaidOrderInvoiced"):
        (sentence,) = request_refusal(given({**TOY_REQUEST, "element": element}))
        assert f"`{element}`" in sentence
        assert "no part's file declares" in sentence


def test_a_request_for_an_element_of_the_askers_own_file_is_refused() -> None:
    request = {**TOY_REQUEST, "element": "Payments::PaymentRequestsPort"}
    (sentence,) = request_refusal(given(request))
    assert "`Payments::PaymentRequestsPort`" in sentence
    assert "change it yourself: it is in your own file" in sentence


def test_a_request_for_an_element_that_is_no_port_definition_is_refused() -> None:
    (sentence,) = request_refusal(given({**TOY_REQUEST, "element": "Billing::Invoice"}))
    assert "`Billing::Invoice`" in sentence
    assert "no `port def`" in sentence
    assert "or take the request out of `requests`" in sentence  # the way out


def test_a_request_asked_by_no_action_definition_of_the_askers_file_is_refused() -> None:
    for asked_by in ("Payments::Payments", "Gateway::HandleCharge", "Payments::Nowhere"):
        (sentence,) = request_refusal(given({**TOY_REQUEST, "asked_by": asked_by}))
        assert f"`{asked_by}`" in sentence
        assert "no `action def` of your file `Bookshop/Payments.sysml`" in sentence


def test_a_request_for_an_item_type_no_element_declares_is_refused() -> None:
    (sentence,) = request_refusal(given({**TOY_REQUEST, "item_type": "Shipping::Parcel"}))
    assert "`Shipping::Parcel`" in sentence
    assert "no element of the model declares" in sentence


def test_an_item_type_declared_elsewhere_in_the_model_is_not_refused() -> None:
    assert request_refusal(given({**TOY_REQUEST, "item_type": "Gateway::ChargePort"})) == ()


def test_each_refused_request_gives_its_own_sentence() -> None:
    bad_item = {**TOY_REQUEST, "item_type": "Shipping::Parcel"}
    bad_owner = {**TOY_REQUEST, "element": "Billing::Nowhere"}
    sentences = request_refusal(given(TOY_REQUEST, bad_item, bad_owner))
    assert len(sentences) == 2
    assert "`Shipping::Parcel`" in sentences[0]
    assert "`Billing::Nowhere`" in sentences[1]


# --- what the runner carries ---------------------------------------------------------------------


def test_a_turns_requests_are_carried_from_its_part_to_the_owner_of_each_element() -> None:
    gateways = {**TOY_REQUEST, "element": "Gateway::ChargePort"}
    result = {"summary": "Done.", "requests": [TOY_REQUEST, gateways]}
    assert asked_in(result, PAYMENTS_PART, FACTS) == (
        asked(PAYMENTS),
        replace(asked(PAYMENTS), owner=GATEWAY, element="Gateway::ChargePort"),
    )


def test_a_result_with_no_requests_carries_none() -> None:
    assert asked_in({"summary": "Done."}, PAYMENTS_PART, FACTS) == ()
    assert asked_in({"summary": "Done.", "requests": []}, PAYMENTS_PART, FACTS) == ()


@pytest.mark.parametrize(
    "entry",
    [
        "Billing::InvoicePort",
        {k: v for k, v in TOY_REQUEST.items() if k != "item"},
        {**TOY_REQUEST, "direction": "both"},
        {**TOY_REQUEST, "element": "Billing::Nowhere"},
    ],
)
def test_a_request_mage_cannot_carry_is_named_with_its_refusal(entry: object) -> None:
    with pytest.raises(ValueError, match="request") as refused:
        asked_in({"summary": "Done.", "requests": [entry]}, PAYMENTS_PART, FACTS)
    assert str(refused.value) in request_refusal(given(entry))


def test_requests_that_are_not_a_list_cannot_be_carried() -> None:
    with pytest.raises(ValueError, match="`requests`"):
        asked_in({"summary": "Done.", "requests": TOY_REQUEST}, PAYMENTS_PART, FACTS)


def test_the_reason_a_request_was_declined_is_read_from_the_owners_result() -> None:
    reason = "Billing never learns the settled amount."
    result = {
        "summary": "Done.",
        "declined": [
            {"element": "Billing::InvoicePort", "item": "receipt", "reason": "Not this one."},
            {"element": "Billing::InvoicePort", "item": "settled", "reason": f" {reason} "},
        ],
    }
    assert reason_declined(asked(PAYMENTS), result) == reason


def test_a_request_declined_with_no_reason_or_not_at_all_has_no_reason() -> None:
    empty = {"element": "Billing::InvoicePort", "item": "settled", "reason": "  "}
    for result in ({"summary": "Done."}, {"summary": "Done.", "declined": [empty]}):
        assert reason_declined(asked(PAYMENTS), result) == ""


# --- a request's answer, held by code ------------------------------------------------------------

BILLING_PART = PartRef(BILLING, "Bookshop/Billing.sysml", is_root=False)
GATEWAY_PART = PartRef(GATEWAY, "Bookshop/Payments/Gateway.sysml", is_root=False)

SETTLED = DirectedFeature("Billing::InvoicePort", "settled", "in", "item", "Billing::SettledAmount")
"""Billing's answer: `in item settled : SettledAmount;` on its `InvoicePort`."""


def asks_billing(action: str, via: str, sends: str) -> tuple[Step, ...]:
    """An asking action's steps: it takes something in, and sends `sends` to billing."""
    return (
        Step(action, "take", "accept", f"{action}::requests", "Payments::OrderToPay", "order"),
        Step(action, "ask", "send", f"{action}::{via}", None, sends=sends),
    )


SENDS_SETTLED = asks_billing("Payments::ChargeOrder", "invoices", "new Billing::SettledAmount")
SENDS_TOTAL = asks_billing("Payments::ChargeOrder", "invoices", "take.order.total")


def answering(
    request: Asked,
    *,
    part: PartRef,
    directed: tuple[DirectedFeature, ...] = (SETTLED,),
    steps: tuple[Step, ...] = SENDS_SETTLED,
    declined: tuple[Mapping[str, str], ...] = (),
) -> ScaffoldInput:
    """The gate's input for a round that was given `request` as its own."""
    return ScaffoldInput(
        part=part,
        facts=replace(FACTS, directed=directed, steps=steps),
        documents=(),
        tests=frozenset(),
        own_tests=None,
        pairs=None,
        result={"summary": "Done.", "requests": [], "declined": list(declined)},
        own_requests=(request.to_json(),),
    )


def declining(reason: str) -> Mapping[str, str]:
    return {"element": "Billing::InvoicePort", "item": "settled", "reason": reason}


def test_the_owners_turn_that_adds_the_item_is_not_refused() -> None:
    assert answer_refusal(answering(asked(PAYMENTS), part=BILLING_PART)) == ()


def test_the_owners_turn_that_lacks_the_item_is_refused_with_the_way_out() -> None:
    (sentence,) = answer_refusal(answering(asked(PAYMENTS), part=BILLING_PART, directed=()))
    assert "`Bookshop/Payments`" in sentence
    assert "`Billing::InvoicePort` still lacks `in item settled : Billing::SettledAmount;`" in (
        sentence
    )
    assert "add it, or decline the request in `declined` with a reason" in sentence


@pytest.mark.parametrize(
    "feature",
    [
        replace(SETTLED, direction="out"),
        replace(SETTLED, type="Billing::Invoice"),
        replace(SETTLED, name="amount"),
        replace(SETTLED, owner="Billing::OtherPort"),
    ],
)
def test_an_item_of_another_direction_type_name_or_port_does_not_answer(
    feature: DirectedFeature,
) -> None:
    refused = answer_refusal(answering(asked(PAYMENTS), part=BILLING_PART, directed=(feature,)))
    assert len(refused) == 1


@pytest.mark.parametrize("direction", ["in", "out"])
def test_an_inout_item_answers_a_request_of_either_direction(direction: Direction) -> None:
    request = replace(asked(PAYMENTS), direction=direction)
    inout = replace(SETTLED, direction="inout")
    assert answer_refusal(answering(request, part=BILLING_PART, directed=(inout,))) == ()


def test_the_owners_turn_that_declines_with_a_reason_is_not_refused() -> None:
    given = answering(
        asked(PAYMENTS),
        part=BILLING_PART,
        directed=(),
        declined=(declining("Billing never learns the settled amount."),),
    )
    assert answer_refusal(given) == ()


def test_the_owners_turn_that_declines_with_an_empty_reason_is_refused() -> None:
    given = answering(asked(PAYMENTS), part=BILLING_PART, directed=(), declined=(declining("  "),))
    assert len(answer_refusal(given)) == 1


def test_the_askers_action_that_sends_the_item_type_is_not_refused() -> None:
    assert answer_refusal(answering(asked(PAYMENTS, answered=True), part=PAYMENTS_PART)) == ()


def test_an_action_that_sends_the_item_type_through_another_port_is_not_refused() -> None:
    # Gateway sends it through its own `charges`, not through an `InvoicePort`.
    steps = asks_billing("Gateway::HandleCharge", "charges", "new Billing::SettledAmount")
    given = answering(asked(GATEWAY, answered=True), part=GATEWAY_PART, steps=steps)
    assert answer_refusal(given) == ()


def test_an_action_that_accepts_the_item_type_is_not_refused() -> None:
    steps = (
        Step(
            "Payments::ChargeOrder",
            "take",
            "accept",
            "Payments::ChargeOrder::invoices",
            "Billing::SettledAmount",
            "settled",
        ),
    )
    given = answering(asked(PAYMENTS, answered=True), part=PAYMENTS_PART, steps=steps)
    assert answer_refusal(given) == ()


@pytest.mark.parametrize("sends", ["settled", "take.settled"])
def test_an_action_that_sends_on_an_accepted_item_of_the_type_is_not_refused(sends: str) -> None:
    steps = (
        Step(
            "Payments::ChargeOrder",
            "take",
            "accept",
            "Payments::ChargeOrder::requests",
            "Billing::SettledAmount",
            "settled",
        ),
        Step(
            "Payments::ChargeOrder",
            "ask",
            "send",
            "Payments::ChargeOrder::invoices",
            None,
            sends=sends,
        ),
    )
    given = answering(asked(PAYMENTS, answered=True), part=PAYMENTS_PART, steps=steps)
    assert answer_refusal(given) == ()


def test_the_askers_action_that_still_sends_the_total_is_refused_with_the_way_out() -> None:
    given = answering(asked(PAYMENTS, answered=True), part=PAYMENTS_PART, steps=SENDS_TOTAL)
    (sentence,) = answer_refusal(given)
    assert "`Billing::InvoicePort`" in sentence
    assert "your action `Payments::ChargeOrder` does not yet accept or send " in sentence
    assert "`Billing::SettledAmount`" in sentence
    assert "use it, or decline it in `declined` with a reason" in sentence


def test_another_actions_use_of_the_item_type_does_not_count() -> None:
    steps = (
        *SENDS_TOTAL,
        *asks_billing("Payments::Refund", "invoices", "new Billing::SettledAmount"),
    )
    given = answering(asked(PAYMENTS, answered=True), part=PAYMENTS_PART, steps=steps)
    assert len(answer_refusal(given)) == 1


def test_the_asker_that_declines_the_answer_with_a_reason_is_not_refused() -> None:
    given = answering(
        asked(PAYMENTS, answered=True),
        part=PAYMENTS_PART,
        steps=SENDS_TOTAL,
        declined=(declining("ChargeOrder hands billing the order's total; it settles nothing."),),
    )
    assert answer_refusal(given) == ()


def test_a_request_the_owner_declined_is_not_held_to_its_use() -> None:
    declined = asked(PAYMENTS).done(declined="Billing never learns the settled amount.")
    given = answering(declined, part=PAYMENTS_PART, directed=(), steps=SENDS_TOTAL)
    assert answer_refusal(given) == ()


def test_an_action_whose_steps_were_not_read_is_not_held_to_its_use() -> None:
    # The fake SysML tool reads no steps (only the real one does): a missing fact, not a wrong one.
    given = answering(asked(PAYMENTS, answered=True), part=PAYMENTS_PART, steps=())
    assert answer_refusal(given) == ()


def test_a_round_with_no_requests_of_its_own_is_not_refused() -> None:
    given = replace(answering(asked(PAYMENTS), part=BILLING_PART, directed=()), own_requests=())
    assert answer_refusal(given) == ()


def test_each_own_request_left_unanswered_gives_its_own_sentence() -> None:
    other = replace(asked(GATEWAY), asked_by="Gateway::HandleCharge")
    given = replace(
        answering(asked(PAYMENTS), part=BILLING_PART, directed=()),
        own_requests=(asked(PAYMENTS).to_json(), other.to_json()),
    )
    sentences = answer_refusal(given)
    assert len(sentences) == 2
    assert "`Bookshop/Payments`" in sentences[0]
    assert "`Bookshop/Payments/Gateway`" in sentences[1]
