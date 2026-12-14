"""The outside parts a use case's ways go through are its actors (`actor-missing`): a use case's
steps are followed from the ports their actions' performs bind, through binds and connections,
and through the pieces whose actions they reach, to the parts of the system's outside.

The facts are built by hand: performs are read by the real OpenSysML tool only, so the fake
gives none (`test_actors_of_the_ways_on_the_toy.py` holds the rule on the toy with the real tool).
"""

from dataclasses import replace

from mage_core.sysml import Bind, Case, ElementKind, Joining, ModelElement, ModelFacts, Perform
from mage_modeling.checks import CheckInput, exact_checks
from mage_modeling.problems import Problem
from mage_modeling.ways import way_problems

SYSTEM_FILE = "Bookshop.sysml"
PAYMENTS_FILE = "Bookshop/Payments.sysml"
REQUIREMENTS_FILE = "Bookshop/Requirements.sysml"
MODEL_FILES = frozenset({"Mage.sysml", SYSTEM_FILE, PAYMENTS_FILE, REQUIREMENTS_FILE})
HELD = frozenset({"verification", "requirements"})

USE_CASE = "BookshopRequirements::PayForAnOrder"
WAY_IN = "Payments::ChargeOrder"
PROVIDER = "BookshopContext::CardProvider"
REQUESTER = "BookshopContext::PaymentRequester"


def an_element(qualified_name: str, kind: ElementKind, document: str) -> ModelElement:
    return ModelElement(qualified_name, kind, document, "Documented.", None, (), ())


ELEMENTS = (
    an_element("Bookshop::Bookshop", "part def", SYSTEM_FILE),
    an_element("BookshopContext::BookshopContext", "part def", SYSTEM_FILE),
    an_element("BookshopContext::BookshopContext::bookshop", "part", SYSTEM_FILE),
    an_element(PROVIDER, "part def", SYSTEM_FILE),
    an_element(REQUESTER, "part def", SYSTEM_FILE),
    an_element("Payments::Payments", "part def", PAYMENTS_FILE),
    an_element("Payments::Gateway", "part def", PAYMENTS_FILE),
    an_element(WAY_IN, "action def", PAYMENTS_FILE),
    an_element("Payments::HandleCharge", "action def", PAYMENTS_FILE),
    an_element(USE_CASE, "use case def", REQUIREMENTS_FILE),
)
# the context's part usage typed by the system's definition: what makes the context's definition
# no outside part
CONTEXT_USAGE = ("BookshopContext::BookshopContext::bookshop", "Bookshop::Bookshop")


def a_use_case(*actors: str, steps: tuple[str, ...] = (WAY_IN,)) -> Case:
    return Case(
        USE_CASE,
        "use case",
        REQUIREMENTS_FILE,
        "Bookshop::Bookshop",
        tuple(sorted(actors)),
        (),
        steps,
        "The order is paid.",
    )


def a_bind(owner: str, one: str, other: str) -> Bind:
    return Bind(owner, SYSTEM_FILE, (one, other))


def a_connection(owner: str, name: str, one: str, other: str) -> Joining:
    return Joining(
        f"{owner}::{name}", "connection", SYSTEM_FILE, owner, (None, None), None, (one, other)
    )


TO_THE_PROVIDER = a_connection(
    "BookshopContext::BookshopContext",
    "carding",
    "Bookshop::Bookshop::cards",
    f"{PROVIDER}::cards",
)


def facts(
    *actors: str,
    performs: tuple[Perform, ...],
    binds: tuple[Bind, ...] = (),
    joinings: tuple[Joining, ...] = (),
    steps: tuple[str, ...] = (WAY_IN,),
) -> ModelFacts:
    return ModelFacts(
        elements=ELEMENTS,
        libraries=frozenset(),
        references=(CONTEXT_USAGE,),
        cases=(a_use_case(*actors, steps=steps),),
        performs=performs,
        binds=binds,
        joinings=joinings,
    )


def wheres(found: list[Problem]) -> list[tuple[str, str]]:
    return [(p.code, p.where) for p in found]


# A way bound straight up to the system and out to the provider

DIRECT_PERFORMS = (
    Perform(
        "Payments::Payments",
        "Payments::Payments::chargeOrder",
        WAY_IN,
        (("cards", "Payments::Payments::cards"), ("requests", "Payments::Payments::requests")),
    ),
)
DIRECT_BINDS = (
    a_bind("Bookshop::Bookshop", "Payments::Payments::cards", "Bookshop::Bookshop::cards"),
    a_bind("Bookshop::Bookshop", "Payments::Payments::requests", "Bookshop::Bookshop::requests"),
)


def direct(*actors: str) -> ModelFacts:
    return facts(*actors, performs=DIRECT_PERFORMS, binds=DIRECT_BINDS, joinings=(TO_THE_PROVIDER,))


def test_a_way_that_goes_out_to_an_outside_part_needs_it_as_an_actor():
    assert wheres(way_problems(direct(REQUESTER), MODEL_FILES, HELD)) == [
        ("actor-missing", USE_CASE)
    ]
    assert way_problems(direct(REQUESTER, PROVIDER), MODEL_FILES, HELD) == []


def test_the_message_names_the_way_the_outside_part_and_the_actor_to_add():
    (problem,) = way_problems(direct(REQUESTER), MODEL_FILES, HELD)

    assert WAY_IN in problem.message
    assert PROVIDER in problem.message
    assert f"`actor cardProvider : {PROVIDER};`" in problem.message


def test_an_actor_more_than_the_ways_reach_is_never_refused():
    many = facts(REQUESTER, PROVIDER, performs=DIRECT_PERFORMS, binds=DIRECT_BINDS)

    assert way_problems(many, MODEL_FILES, HELD) == []


def test_a_way_that_reaches_no_outside_part_needs_no_actor():
    # the same way, bound up to the system, with no connection in the context
    unconnected = facts(REQUESTER, performs=DIRECT_PERFORMS, binds=DIRECT_BINDS)

    assert way_problems(unconnected, MODEL_FILES, HELD) == []


def test_a_way_no_part_performs_reaches_nothing():
    unperformed = facts(REQUESTER, performs=(), binds=DIRECT_BINDS, joinings=(TO_THE_PROVIDER,))

    assert way_problems(unperformed, MODEL_FILES, HELD) == []


def test_not_checked_while_the_requirements_duty_does_not_hold():
    assert way_problems(direct(REQUESTER), MODEL_FILES, frozenset({"verification"})) == []


def test_not_checked_while_the_system_has_no_name():
    assert way_problems(direct(REQUESTER), frozenset({"Bookshop/Payments.sysml"}), HELD) == []


def test_the_exact_checks_hold_it():
    given = CheckInput(
        problems=(),
        facts=direct(REQUESTER),
        kept=frozenset(),
        code=frozenset(),
        ids_before={},
        part=None,
        own_agent_pieces=frozenset(),
        model_files=MODEL_FILES,
        held=HELD,
    )

    assert [p.where for p in exact_checks(given) if p.code == "actor-missing"] == [USE_CASE]


# A way that goes through a piece: Checkout's gateway port is connected to the gateway piece,
# whose action's other port is bound up to the system and connected to the provider

THROUGH_A_PIECE_PERFORMS = (
    Perform(
        "Payments::Checkout",
        "Payments::Checkout::chargeOrder",
        WAY_IN,
        (("gateway", "Payments::Checkout::gateway"),),
    ),
    Perform(
        "Payments::Gateway",
        "Payments::Gateway::handleCharge",
        "Payments::HandleCharge",
        (("charges", "Payments::Gateway::charges"), ("provider", "Payments::Gateway::provider")),
    ),
)
THROUGH_A_PIECE_JOININGS = (
    a_connection(
        "Payments::Payments",
        "charging",
        "Payments::Checkout::gateway",
        "Payments::Gateway::charges",
    ),
    TO_THE_PROVIDER,
)
THROUGH_A_PIECE_BINDS = (
    a_bind("Bookshop::Bookshop", "Payments::Gateway::provider", "Bookshop::Bookshop::cards"),
)


def through_a_piece(
    *actors: str, joinings: tuple[Joining, ...] = THROUGH_A_PIECE_JOININGS
) -> ModelFacts:
    return facts(
        *actors,
        performs=THROUGH_A_PIECE_PERFORMS,
        binds=THROUGH_A_PIECE_BINDS,
        joinings=joinings,
    )


def test_a_way_that_goes_through_a_pieces_action_out_to_an_outside_part_needs_it():
    assert wheres(way_problems(through_a_piece(REQUESTER), MODEL_FILES, HELD)) == [
        ("actor-missing", USE_CASE)
    ]
    assert way_problems(through_a_piece(REQUESTER, PROVIDER), MODEL_FILES, HELD) == []


def test_a_connection_is_followed_from_either_end():
    reversed_ = tuple(replace(j, ports=(j.ports[1], j.ports[0])) for j in THROUGH_A_PIECE_JOININGS)

    assert wheres(
        way_problems(through_a_piece(REQUESTER, joinings=reversed_), MODEL_FILES, HELD)
    ) == [("actor-missing", USE_CASE)]


def test_another_action_the_ways_part_performs_at_the_same_port_is_not_followed():
    # Checkout also audits at the port the way comes in at, and the audit goes out to an
    # auditor: the way itself reaches no auditor
    auditor = "BookshopContext::Auditor"
    performs = (
        Perform(
            "Payments::Payments",
            "Payments::Payments::chargeOrder",
            WAY_IN,
            (("requests", "Payments::Payments::requests"),),
        ),
        Perform(
            "Payments::Payments",
            "Payments::Payments::audit",
            "Payments::Audit",
            (
                ("audits", "Payments::Payments::audits"),
                ("requests", "Payments::Payments::requests"),
            ),
        ),
    )
    binds = (
        a_bind("Bookshop::Bookshop", "Payments::Payments::audits", "Bookshop::Bookshop::audits"),
    )
    joinings = (
        a_connection(
            "BookshopContext::BookshopContext",
            "auditing",
            "Bookshop::Bookshop::audits",
            f"{auditor}::audits",
        ),
    )
    given = replace(
        facts(REQUESTER, performs=performs, binds=binds, joinings=joinings),
        elements=(*ELEMENTS, an_element(auditor, "part def", SYSTEM_FILE)),
    )

    assert way_problems(given, MODEL_FILES, HELD) == []


def test_a_cycle_of_binds_ends():
    cycle = (
        *THROUGH_A_PIECE_BINDS,
        a_bind("Payments::Payments", "Payments::Gateway::provider", "Payments::Payments::cards"),
        a_bind("Bookshop::Bookshop", "Payments::Payments::cards", "Bookshop::Bookshop::cards"),
        a_bind("Payments::Payments", "Bookshop::Bookshop::cards", "Payments::Gateway::provider"),
    )
    given = facts(
        REQUESTER,
        performs=THROUGH_A_PIECE_PERFORMS,
        binds=cycle,
        joinings=THROUGH_A_PIECE_JOININGS,
    )

    assert wheres(way_problems(given, MODEL_FILES, HELD)) == [("actor-missing", USE_CASE)]


def test_each_outside_part_missing_is_one_problem_at_the_use_case():
    other = "BookshopContext::FraudChecker"
    joinings = (
        TO_THE_PROVIDER,
        a_connection(
            "BookshopContext::BookshopContext",
            "checking",
            "Bookshop::Bookshop::cards",
            f"{other}::cards",
        ),
    )
    given = replace(
        facts(REQUESTER, performs=DIRECT_PERFORMS, binds=DIRECT_BINDS, joinings=joinings),
        elements=(*ELEMENTS, an_element(other, "part def", SYSTEM_FILE)),
    )

    found = way_problems(given, MODEL_FILES, HELD)

    assert wheres(found) == [("actor-missing", USE_CASE), ("actor-missing", USE_CASE)]
    assert [other in p.message for p in found] == [False, True]
