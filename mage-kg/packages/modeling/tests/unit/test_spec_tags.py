from mage_modeling.specs.tags import CodeTie, Tagged, read_tags
from mage_modeling.specs.tags import TestOutcome as Outcome

PATH = "Payments/PaymentsFill.tla"


def test_every_tag_of_the_grammar_is_read() -> None:
    text = "\n".join(
        [
            r"\* @model ChargeOrder_charge Payments::ChargeOrder::charge",
            r'\* @code ChargeOrder_charge services/payments.py charge "def charge(order)"',
            r"\* @files Module Payments/*.tla",
            r"\* @requirement Safe Payments::Requirements::NoDoubleCharge",
            r'\* @unstated Fast "no file states it"',
            r'\* @says Fast "A charge answers within a second."',
            r'\* @bound Bound_Req "two requests are enough"',
            r'\* @assumption Retry "the gateway fails once"',
            r"\* @premise Safe ChargeTaken",
            r'\* @test Paid tests/test_payments.py test_charge "assert pay(1)"',
            r'\* @not-a-test-outcome tests/test_helpers.py "helpers only"',
            r'\* @not-specified payments.py:charge gateway.py:post "the gateway is outside"',
            r'\* @nothing "no behavior of its own"',
        ]
    )
    tags = read_tags(text, PATH)
    assert tags.model == {"ChargeOrder_charge": (Tagged("Payments::ChargeOrder::charge", 1),)}
    assert tags.code == {
        "ChargeOrder_charge": (CodeTie("services/payments.py", "charge", "def charge(order)", 2),)
    }
    assert tags.files == {"Module": (Tagged("Payments/*.tla", 3),)}
    assert tags.requirement == {"Safe": (Tagged("Payments::Requirements::NoDoubleCharge", 4),)}
    assert tags.unstated == {"Fast": (Tagged("no file states it", 5),)}
    assert tags.says == {"Fast": (Tagged("A charge answers within a second.", 6),)}
    assert tags.bound == {"Bound_Req": (Tagged("two requests are enough", 7),)}
    assert tags.assumptions == {"Retry": "the gateway fails once"}
    assert tags.premise == {"Safe": (Tagged("ChargeTaken", 9),)}
    assert tags.tests == (
        Outcome("Paid", "tests/test_payments.py", "test_charge", "assert pay(1)", 10),
    )
    assert tags.not_a_test_outcome == {"tests/test_helpers.py": "helpers only"}
    assert tags.not_specified == (
        ("payments.py:charge", "gateway.py:post", "the gateway is outside"),
    )
    assert tags.nothing == "no behavior of its own"
    assert tags.unreadable == ()


def test_a_quote_unescapes_its_quotation_marks() -> None:
    tags = read_tags(r'\* @unstated P "says \"hi\" twice"', PATH)
    assert tags.unstated["P"][0].text == 'says "hi" twice'


def test_a_todo_code_tie_is_no_tie() -> None:
    tags = read_tags(r"\* @code ChargeOrder_charge TODO", PATH)
    assert tags.code == {}
    assert tags.unreadable == ()


def test_a_malformed_code_tag_is_unreadable_with_its_line() -> None:
    text = "MODULE x\n" + r"\* @code A services/payments.py charge no-quote"
    tags = read_tags(text, PATH)
    assert tags.code == {}
    assert tags.unreadable == ((2, r"\* @code A services/payments.py charge no-quote"),)


def test_two_ties_for_one_element_keep_their_order() -> None:
    text = "\n".join(
        [
            r'\* @code A b.py second "two"',
            r'\* @code A a.py first "one"',
        ]
    )
    tags = read_tags(text, PATH)
    assert tags.code["A"] == (
        CodeTie("b.py", "second", "two", 1),
        CodeTie("a.py", "first", "one", 2),
    )


def test_lines_that_are_no_tag_are_ignored() -> None:
    tags = read_tags("\\* a comment about @model\nFoo == TRUE\n", PATH)
    assert tags == read_tags("", PATH)


def test_two_tags_of_one_kind_for_an_element_are_both_kept() -> None:
    tags = read_tags("\\* @model A X::a\n\\* @model A X::b", PATH)
    assert tags.model == {"A": (Tagged("X::a", 1), Tagged("X::b", 2))}


def test_a_reason_a_part_states_no_property_of_a_requirement_is_read() -> None:
    tags = read_tags(r'\* @no-property Shop::invoiced "Billing never sees who paid."', PATH)
    assert tags.no_property == {"Shop::invoiced": "Billing never sees who paid."}
    assert tags.unreadable == ()


def test_the_tags_of_shared_state_are_read() -> None:
    text = "\n".join(
        [
            r"\* @shared counter InvoiceNumbersUnique",
            r'\* @no-invariant errors "A fault budget of the check."',
            r'\* @one-at-a-time ledger services/gateway.py charge "with lock:" "One lock."',
        ]
    )
    tags = read_tags(text, PATH)
    assert tags.shared == {"counter": (Tagged("InvoiceNumbersUnique", 1),)}
    assert tags.no_invariant == {"errors": "A fault budget of the check."}
    assert tags.one_at_a_time == {
        "ledger": (CodeTie("services/gateway.py", "charge", "with lock:", 3), "One lock.")
    }
    assert tags.unreadable == ()


def test_an_obligation_mage_stated_open_is_read_with_its_code_and_place() -> None:
    """`mtk-dq6.49`: what a specification turn still owed when it ended, stated by code."""
    tags = read_tags(
        '\\* @open spec-boundary-unanswered Lamp/Poller/PollerFill.tla:12 "a call left out"\n',
        "f",
    )
    assert tags.open == (
        ("spec-boundary-unanswered", "Lamp/Poller/PollerFill.tla:12", "a call left out"),
    )


def test_a_specification_mage_did_not_keep_is_read_with_why() -> None:
    """`mtk-dq6.55`: code's statement that the agent's specification was not kept."""
    tags = read_tags('\\* @not-kept "spec-invalid Shop/ShopFill.tla:8: Was expecting"\n', "f")
    assert tags.not_kept == ("spec-invalid Shop/ShopFill.tla:8: Was expecting",)
