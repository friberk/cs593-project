"""The cfgs of a part's specification, written by code from what the module declares and what its
tags say (plan "Taming the turns", group 4, g4.11).

The inputs are built by hand: a `SpecReading` as the checker gives it for the toy's Billing, and
the few tag fields the cfgs read, as the tag reader (g4.8) will give them.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field

from mage_core.specs import SpecConfig, SpecOperator, SpecReading
from mage_modeling.specs.configs import BASE, bound_problems, config_kind, configs, negations


@dataclass(frozen=True)
class Tagged:
    text: str = ""
    line: int = 1


@dataclass(frozen=True)
class Outcome:
    outcome: str


@dataclass(frozen=True)
class Tags:
    requirement: Mapping[str, tuple[Tagged, ...]] = field(
        default_factory=dict[str, tuple[Tagged, ...]]
    )
    unstated: Mapping[str, tuple[Tagged, ...]] = field(
        default_factory=dict[str, tuple[Tagged, ...]]
    )
    assumptions: Mapping[str, str] = field(default_factory=dict[str, str])
    tests: tuple[Outcome, ...] = ()
    premise: Mapping[str, tuple[Tagged, ...]] = field(default_factory=dict[str, tuple[Tagged, ...]])
    not_expressible: Mapping[str, str] = field(default_factory=dict[str, str])


def op(
    name: str,
    *,
    writes: tuple[str, ...] = (),
    calls: tuple[str, ...] = (),
    level: int | None = None,
) -> SpecOperator:
    return SpecOperator(name, 0, 1, frozenset(), frozenset(writes), frozenset(calls), level)


def reading(*operators: SpecOperator, constants: tuple[str, ...] = ("Req", "IssueInvoiceInst")):
    return SpecReading("Billing", ("BillingFill",), constants, ("v",), operators)


BOUNDS = (op("Bound_Req"), op("Bound_IssueInvoiceInst"))
PROPS = (op("InvoicesHaveANumber"), op("InvoiceNumbersUnique"), op("AgentKeepsGenerated"))
TAGS = Tags(
    requirement={"InvoicesHaveANumber": (Tagged(),)},
    unstated={"InvoiceNumbersUnique": (Tagged(),)},
)


def by_name(made: tuple[SpecConfig, ...]) -> dict[str, str]:
    return {c.name: c.text for c in made}


def test_the_base_cfg_holds_every_constant_and_property() -> None:
    made = by_name(configs("Billing", reading(*BOUNDS, *PROPS), TAGS))

    assert made["Billing"] == (
        "SPECIFICATION Spec\n"
        "CONSTANTS\n"
        "    Req <- Bound_Req\n"
        "    IssueInvoiceInst <- Bound_IssueInvoiceInst\n"
        "INVARIANT InvoiceNumbersUnique\n"
        "INVARIANT InvoicesHaveANumber\n"
        "PROPERTY AgentKeepsGenerated\n"
        "CHECK_DEADLOCK FALSE\n"
    )


def test_a_property_that_writes_a_variable_is_a_property_and_not_an_invariant() -> None:
    steps = op("EveryStepKeeps", writes=("v",))
    wraps = op("Wrapped", calls=("EveryStepKeeps",))
    tags = Tags(requirement={"Wrapped": (Tagged(),), "EveryStepKeeps": (Tagged(),)})

    text = by_name(configs("Billing", reading(*BOUNDS, steps, wraps), tags))["Billing"]

    assert "PROPERTY EveryStepKeeps\nPROPERTY Wrapped\n" in text
    assert "INVARIANT" not in text


def test_a_property_the_checker_reads_as_temporal_is_a_property_though_it_primes_nothing() -> None:
    # a leaf's property stated again in a composition (`Gateway_P == Gateway!P`) names no
    # variable of its own module, and a liveness property (`<>Done`) primes none
    alias = op("Gateway_LedgerNeverShrinks", level=3)
    ever = op("EventuallyAnswered", level=3)
    state = op("Gateway_AtMostOneTakePerRequest", level=1)
    tags = Tags(unstated={n.name: (Tagged(),) for n in (alias, ever, state)})

    text = by_name(configs("Billing", reading(*BOUNDS, alias, ever, state), tags))["Billing"]

    assert "PROPERTY EventuallyAnswered\nPROPERTY Gateway_LedgerNeverShrinks\n" in text
    assert "INVARIANT Gateway_AtMostOneTakePerRequest\n" in text
    assert text.count("INVARIANT") == 1


def test_a_tag_on_an_operator_the_module_lacks_is_left_out() -> None:
    tags = Tags(requirement={"Ghost": (Tagged(),)})

    text = by_name(configs("Billing", reading(*BOUNDS), tags))["Billing"]

    assert "Ghost" not in text


def test_a_scenario_overrides_only_the_constants_its_fill_defines() -> None:
    more = op("Scenario_two_orders_IssueInvoiceInst")
    tags = Tags(
        requirement=TAGS.requirement,
        unstated=TAGS.unstated,
        assumptions={"two_orders": "two orders at once"},
    )

    made = by_name(configs("Billing", reading(*BOUNDS, *PROPS, more), tags))

    assert (
        "    Req <- Bound_Req\n    IssueInvoiceInst <- Scenario_two_orders_IssueInvoiceInst\n"
        in (made["Billing_two_orders"])
    )
    assert "Scenario" not in made["Billing"]


CHECKOUT = ("Req", "ChargeOrderInst", "RefundInst", "MaxRepeats")
CHECKOUT_BOUNDS = tuple(op(f"Bound_{c}") for c in CHECKOUT)


def test_a_scenario_that_raises_an_action_runs_no_instance_of_the_others() -> None:
    """Q1, part A: a scenario that sets an action's instances runs only what it raises; the
    other actions have none (`{}`), and a constant that is no action's instances keeps its bound."""
    raised = (op("Scenario_two_Req"), op("Scenario_two_ChargeOrderInst"))
    tags = Tags(assumptions={"two": "two orders at once"})

    text = by_name(
        configs("Checkout", reading(*CHECKOUT_BOUNDS, *raised, constants=CHECKOUT), tags)
    )

    assert text["Checkout_two"].startswith(
        "SPECIFICATION Spec\n"
        "CONSTANTS\n"
        "    Req <- Scenario_two_Req\n"
        "    ChargeOrderInst <- Scenario_two_ChargeOrderInst\n"
        "    RefundInst = {}\n"
        "    MaxRepeats <- Bound_MaxRepeats\n"
    )


def test_a_scenario_that_raises_no_action_keeps_every_action_at_its_bound() -> None:
    raised = (op("Scenario_two_Req"),)
    tags = Tags(assumptions={"two": "two requests"})

    text = by_name(
        configs("Checkout", reading(*CHECKOUT_BOUNDS, *raised, constants=CHECKOUT), tags)
    )

    assert "    ChargeOrderInst <- Bound_ChargeOrderInst\n" in text["Checkout_two"]
    assert "    RefundInst <- Bound_RefundInst\n" in text["Checkout_two"]


def test_the_base_test_and_premise_cfgs_keep_every_action_at_its_bound() -> None:
    raised = (op("Scenario_two_ChargeOrderInst"), op("TestBound_charged_ChargeOrderInst"))
    tags = Tags(
        requirement={"P": (Tagged(),)},
        assumptions={"two": "two orders at once"},
        tests=(Outcome("charged"),),
        premise={"P": (Tagged("TRUE"),)},
    )
    read = reading(*CHECKOUT_BOUNDS, *raised, op("P"), constants=CHECKOUT)

    made = by_name(configs("Checkout", read, tags))

    for name in ("Checkout", "Checkout_test_charged", "Checkout_premise_P"):
        assert "    RefundInst <- Bound_RefundInst\n" in made[name], name
        assert "= {}" not in made[name], name


def test_a_composition_scenario_runs_no_instance_of_the_leaves_actions_it_does_not_raise() -> None:
    constants = (
        "Req",
        "Billing_IssueInvoiceInst",
        "Checkout_ChargeOrderInst",
        "Checkout_RefundInst",
    )
    bounds = tuple(op(f"Bound_{c}") for c in constants)
    raised = (op("Scenario_two_Checkout_ChargeOrderInst"),)
    tags = Tags(assumptions={"two": "two orders at once"})

    text = by_name(configs("Bookshop", reading(*bounds, *raised, constants=constants), tags))

    assert (
        "    Billing_IssueInvoiceInst = {}\n"
        "    Checkout_ChargeOrderInst <- Scenario_two_Checkout_ChargeOrderInst\n"
        "    Checkout_RefundInst = {}\n"
    ) in text["Bookshop_two"]


def test_every_property_is_in_every_scenario_cfg() -> None:
    tags = Tags(
        requirement=TAGS.requirement,
        unstated=TAGS.unstated,
        assumptions={"a": "x", "b": "y"},
    )

    made = by_name(configs("Billing", reading(*BOUNDS, *PROPS), tags))

    for name in ("Billing", "Billing_a", "Billing_b"):
        for line in (
            "INVARIANT InvoiceNumbersUnique\n",
            "INVARIANT InvoicesHaveANumber\n",
            "PROPERTY AgentKeepsGenerated\n",
        ):
            assert line in made[name]


def test_a_test_outcome_cfg_asks_for_the_one_invariant_that_must_be_violated() -> None:
    tags = Tags(
        requirement=TAGS.requirement,
        tests=(Outcome("issues"), Outcome("issues"), Outcome("refuses")),
    )

    made = by_name(configs("Billing", reading(*BOUNDS, *PROPS), tags))

    assert made["Billing_test_issues"] == (
        "SPECIFICATION Spec\n"
        "CONSTANTS\n"
        "    Req <- Bound_Req\n"
        "    IssueInvoiceInst <- Bound_IssueInvoiceInst\n"
        "INVARIANT NotOutcome_issues\n"
        "CHECK_DEADLOCK FALSE\n"
    )
    assert "INVARIANT NotOutcome_refuses\n" in made["Billing_test_refuses"]


def test_a_premise_cfg_asks_for_the_premise_to_be_reached() -> None:
    tags = Tags(requirement=TAGS.requirement, premise={"InvoicesHaveANumber": (Tagged("Issued"),)})

    made = by_name(configs("Billing", reading(*BOUNDS, *PROPS), tags))

    assert (
        "INVARIANT NotPremise_InvoicesHaveANumber\n" in made["Billing_premise_InvoicesHaveANumber"]
    )
    assert "InvoicesHaveANumber\n" not in made["Billing_premise_InvoicesHaveANumber"].replace(
        "NotPremise_InvoicesHaveANumber\n", ""
    )


def test_the_negations_define_what_the_test_and_premise_cfgs_name() -> None:
    tags = Tags(
        tests=(Outcome("issues"),),
        premise={"InvoicesHaveANumber": (Tagged("Issued"),)},
    )

    assert negations(tags) == (
        "NotOutcome_issues == vars = vars /\\ ~Outcome_issues\n"
        "NotPremise_InvoicesHaveANumber == vars = vars /\\ ~(Issued)\n"
    )


def test_an_outcome_stated_not_expressible_has_no_cfg_and_no_negation() -> None:
    """`mtk-dq6.49`: a test the Fill says the specification cannot express is no claim of it, so
    nothing is checked of it; its outcome needs no operator (a constant one made a cfg TLC
    refuses as an error)."""
    tags = Tags(
        tests=(Outcome("issues"), Outcome("refuses")),
        not_expressible={"refuses": "the framework decides it", "issues": " "},
    )

    made = by_name(configs("Billing", reading(*BOUNDS, *PROPS), tags))

    assert sorted(made) == ["Billing", "Billing_test_issues"]
    assert negations(tags) == "NotOutcome_issues == vars = vars /\\ ~Outcome_issues\n"


def test_a_compound_premise_is_negated_whole() -> None:
    tags = Tags(premise={"Paid": (Tagged('state = "paid" /\\ invoices = {}'),)})

    assert negations(tags) == (
        'NotPremise_Paid == vars = vars /\\ ~(state = "paid" /\\ invoices = {})\n'
    )


def test_a_constant_with_no_bound_is_spec_bound_missing() -> None:
    read = reading(op("Bound_Req"), *PROPS)

    problems = bound_problems("Billing", read)

    assert [(p.code, p.where) for p in problems] == [
        ("spec-bound-missing", "Billing:IssueInvoiceInst")
    ]
    assert "Bound_IssueInvoiceInst" in problems[0].message


def test_every_bound_present_is_no_problem() -> None:
    assert bound_problems("Billing", reading(*BOUNDS)) == ()


def test_the_same_input_gives_the_same_text() -> None:
    read = reading(*BOUNDS, *PROPS)

    assert configs("Billing", read, TAGS) == configs("Billing", read, TAGS)


def test_a_cfg_name_says_its_kind_and_label() -> None:
    assert config_kind("Billing", "Billing") == ("base", BASE)
    assert config_kind("Billing", "Billing_two_orders") == ("scenario", "two_orders")
    assert config_kind("Billing", "Billing_test_issues") == ("test", "issues")
    assert config_kind("Billing", "Billing_premise_P") == ("premise", "P")


def test_a_test_outcome_sets_its_own_bound_in_its_cfg_and_the_base_keeps_codes() -> None:
    """`mtk-dq6.55`: an outcome that needs two records to tell apart is checked with two, as a
    scenario can be (`TestBound_<outcome>_<constant>`); the base and every other cfg keep code's
    bound."""
    tags = Tags(
        requirement=TAGS.requirement,
        tests=(Outcome("twoIssued"), Outcome("issues")),
        assumptions={"concurrent": "two calls"},
    )
    own = op("TestBound_twoIssued_Req")

    made = by_name(configs("Billing", reading(*BOUNDS, *PROPS, own), tags))

    assert "    Req <- TestBound_twoIssued_Req\n" in made["Billing_test_twoIssued"]
    assert "    IssueInvoiceInst <- Bound_IssueInvoiceInst\n" in made["Billing_test_twoIssued"]
    for other in ("Billing", "Billing_test_issues", "Billing_concurrent"):
        assert "    Req <- Bound_Req\n" in made[other], other
