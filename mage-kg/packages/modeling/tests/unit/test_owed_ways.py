"""Every way in and every exit is owed at the behavior pass (`mtk-dq6.50`): a way into a part's
code with more than one path owes an action tied to it (`@Mage::WayIn`) or a reason
(`@Mage::NotAWayIn`), and each exit of a way in owes the step a guarded branch leads to
(`@Mage::Exit`) or a reason (`@Mage::ExitNotModelled`).

The facts are hand-built in the shape the real OpenSysML gives for the toy's `ChargeOrder`, whose
code (`charge_order`) raises on a decline (line 24) and otherwise returns the invoice (line 25)."""

from dataclasses import replace

from mage_core.index.graph import CodeGraph, GraphNode
from mage_core.sysml import (
    ExitLeftOut,
    ExitTie,
    ModelElement,
    ModelFacts,
    NotAWayIn,
    Perform,
    Step,
    Succession,
    SuccessionGuard,
    WayInTie,
)
from mage_modeling.checks import CheckInput, exact_checks
from mage_modeling.evidence import render_owed_exits
from mage_modeling.owed_ways import (
    PartWays,
    holds_ways,
    owed_files,
    owed_way_problems,
    part_ways,
    untied_ways,
)
from mage_modeling.specs.exits import Exit

FILE = "Bookshop/Payments.sysml"
PART = "Payments::Payments"
CHARGE = "Payments::ChargeOrder"
API = "services/payments/api.py"
WAY = (API, "charge_order")
RAISE = Exit(24, "throw", 'raise RuntimeError(f"payment declined: {result.reason}")')
RETURN = Exit(25, "return", "return billing.issue_invoice(order.order_id, amount, settle_in)")
WAYS = PartWays(PART, {WAY: (RAISE, RETURN)}, (WAY,))


def element(name: str, kind: str) -> ModelElement:
    return ModelElement(name, kind, FILE, None, None, (), ())  # type: ignore[arg-type]


def guarded(source: str, target: str, text: str) -> Succession:
    return Succession(
        CHARGE, source, target, True, SuccessionGuard(None, text.startswith("not "), text)
    )


FACTS = ModelFacts(
    elements=(
        element("Payments", "package"),
        element(PART, "part def"),
        element(CHARGE, "action def"),
    ),
    libraries=frozenset(),
    performs=(Perform(PART, f"{PART}::chargeOrder", CHARGE, ()),),
    steps=(
        Step(CHARGE, "takeOutcome", "accept", None, None),
        Step(CHARGE, "charged", "decide", None, None),
        Step(CHARGE, "askInvoice", "send", None, None),
        Step(CHARGE, "answer", "send", None, None),
    ),
    successions=(
        Succession(CHARGE, "takeOutcome", "charged", False),
        guarded("charged", "askInvoice", "takeOutcome.ok"),
        guarded("charged", "answer", "not takeOutcome.ok"),
        Succession(CHARGE, "askInvoice", "answer", False),
    ),
)
TIED = replace(
    FACTS,
    way_ins=(WayInTie(CHARGE, API, "charge_order"),),
    exit_ties=(
        ExitTie(CHARGE, 24, "answer", "charge_order"),
        ExitTie(CHARGE, 25, "askInvoice", "charge_order"),
    ),
)


def found(
    facts: ModelFacts, ways: PartWays = WAYS, part: str | None = None
) -> list[tuple[str, str, str]]:
    return [(p.code, p.where, p.message) for p in owed_way_problems(facts, (ways,), part)]


# --- ways in -------------------------------------------------------------------------------------


def test_a_way_in_no_action_is_tied_to_is_owed_at_its_part() -> None:
    ((code, where, message),) = found(FACTS)

    assert (code, where) == ("way-in-unmodelled", PART)
    assert message.startswith(
        f"The code graph shows a way into {PART}'s code that no action of its behavior is tied "
        f"to: `charge_order` in {API}, which leaves at line 24 (throw: "
        '`raise RuntimeError(f"payment declined: {result.reason}")`) and line 25 (return: '
        "`return billing.issue_invoice(order.order_id, amount, settle_in)`)."
    )
    assert f'@Mage::WayIn {{ path = "{API}"; symbol = "charge_order"; }}' in message
    assert f'@Mage::NotAWayIn {{ path = "{API}"; symbol = "charge_order"; reason = "' in message
    for line in (24, 25):  # what the action then owes, so that one repair is enough
        assert (
            f'`@Mage::Exit {{ line = {line}; symbol = "charge_order"; step = "<step>"; }}` or '
            f'`@Mage::ExitNotModelled {{ line = {line}; symbol = "charge_order"; '
            'reason = "<why>"; }` in the action'
        ) in message


def test_a_reason_the_part_states_clears_a_way_in_and_an_empty_one_does_not() -> None:
    stated = replace(FACTS, not_ways_in=(NotAWayIn(PART, API, "charge_order", "a test hook"),))
    empty = replace(FACTS, not_ways_in=(NotAWayIn(PART, API, "charge_order", " "),))

    assert found(stated) == []
    assert [code for code, _, _ in found(empty)] == ["way-in-unmodelled"]


def test_a_way_in_with_one_exit_owes_nothing() -> None:
    one = PartWays(PART, {WAY: (RETURN,)}, (WAY,))
    assert found(FACTS, one) == []


def test_a_catch_is_no_exit_the_behavior_owes() -> None:
    catch = Exit(23, "catch", "except ProviderError:")
    with_catch = PartWays(PART, {WAY: (catch, RETURN)}, (WAY,))
    assert found(FACTS, with_catch) == []


def test_only_the_turn_s_own_part_is_held() -> None:
    assert found(FACTS, part="Billing::Billing") == []


# --- exits ---------------------------------------------------------------------------------------


def test_each_exit_answered_by_the_step_a_guarded_branch_leads_to_owes_nothing() -> None:
    assert found(TIED) == []


def test_an_exit_no_step_answers_is_owed_at_its_action() -> None:
    untied = replace(TIED, exit_ties=(ExitTie(CHARGE, 25, "askInvoice", "charge_order"),))

    ((code, where, message),) = found(untied)

    assert (code, where) == ("exit-unanswered", CHARGE)
    assert message.startswith(
        f"{CHARGE} is the way in `charge_order` in {API}, and no step of it answers line 24 "
        '(throw: `raise RuntimeError(f"payment declined: {result.reason}")`).'
    )
    assert '@Mage::Exit { line = 24; symbol = "charge_order"; step = "<step>"; }' in message
    assert (
        '@Mage::ExitNotModelled { line = 24; symbol = "charge_order"; reason = "<why>"; }'
        in message
    )


def test_an_exit_answered_by_a_step_no_guarded_branch_leads_to_is_owed() -> None:
    merged = replace(
        TIED,
        successions=tuple(
            replace(s, guarded=False, guard=None) if s.target == "answer" else s
            for s in TIED.successions
        ),
    )

    ((code, _, message),) = found(merged)

    assert code == "exit-unanswered"
    assert (
        "line 24 is answered by answer, which no guarded succession out of a decision leads to"
        in (message)
    )


def test_two_exits_answered_by_one_step_are_owed_as_one_path() -> None:
    one_step = replace(
        TIED,
        exit_ties=(
            ExitTie(CHARGE, 24, "answer", "charge_order"),
            ExitTie(CHARGE, 25, "answer", "charge_order"),
        ),
    )

    ((code, _, message),) = found(one_step)

    assert code == "exit-unanswered"
    assert "lines 24 and 25 are answered by one step, answer" in message


def test_two_exits_of_the_same_text_are_two_exits() -> None:
    twice = PartWays(
        PART,
        {WAY: (Exit(21, "return", "return form;"), Exit(30, "return", "return form;"))},
        (WAY,),
    )
    tied = replace(
        TIED,
        exit_ties=(
            ExitTie(CHARGE, 21, "answer", "charge_order"),
            ExitTie(CHARGE, 30, "askInvoice", "charge_order"),
        ),
    )
    merged = replace(TIED, exit_ties=(ExitTie(CHARGE, 21, "answer", "charge_order"),))

    assert found(tied, twice) == []
    assert "line 30 (return: `return form;`)" in found(merged, twice)[0][2]


def test_a_reason_clears_an_exit_and_an_empty_one_does_not() -> None:
    stated = replace(
        TIED,
        exit_ties=(ExitTie(CHARGE, 25, "askInvoice", "charge_order"),),
        exits_not_modelled=(
            ExitLeftOut(CHARGE, 24, "the decline is the caller's to answer", "charge_order"),
        ),
    )
    empty = replace(stated, exits_not_modelled=(ExitLeftOut(CHARGE, 24, "", "charge_order"),))

    assert found(stated) == []
    assert [code for code, _, _ in found(empty)] == ["exit-unanswered"]


def test_a_statement_that_names_no_exit_is_unneeded() -> None:
    stray = replace(
        TIED,
        exit_ties=(*TIED.exit_ties, ExitTie(CHARGE, 99, "answer", "charge_order")),
        exits_not_modelled=(ExitLeftOut(CHARGE, 7, "no reason needed", "charge_order"),),
        not_ways_in=(NotAWayIn(PART, API, "convert", "an internal helper"),),
    )

    unneeded = [
        (where, message) for code, where, message in found(stray) if code == "statement-unneeded"
    ]

    assert [where for where, _ in unneeded] == [CHARGE, CHARGE, PART]
    assert "line 99 is no exit of charge_order" in unneeded[0][1]


# --- the ways of a part's code, from the graph ----------------------------------------------------

CODE = (
    '"""Takes payment for an order."""\n'
    "def charge_order(order):\n"
    "    result = charge(order)\n"
    "    if not result.ok:\n"
    "        raise RuntimeError(result.reason)\n"
    "    return invoice(order)\n"
    "\n"
    "def convert(amount):\n"
    "    return amount\n"
)


def test_the_ways_of_a_part_are_its_functions_exits_and_the_graph_s_ways_in() -> None:
    graph = CodeGraph(
        (
            GraphNode(
                "order",
                "charge_order()",
                "function",
                "python",
                API,
                2,
                end_line=6,
                exits=(
                    Exit(5, "throw", "raise RuntimeError(result.reason)"),
                    Exit(6, "return", "return invoice(order)"),
                ),
            ),
            GraphNode(
                "convert",
                "convert()",
                "function",
                "python",
                API,
                8,
                end_line=9,
                exits=(Exit(9, "return", "return amount"),),
            ),
        ),
        (),
    )

    ways = part_ways(graph, frozenset({API}), {API: CODE}, PART)

    assert ways.part == PART
    assert ways.exits[WAY] == (
        Exit(5, "throw", "raise RuntimeError(result.reason)"),
        Exit(6, "return", "return invoice(order)"),
    )
    assert ways.ways == ((API, "charge_order"), (API, "convert"))


# --- in the exact checks -------------------------------------------------------------------------


def checks(held: frozenset[str], ways: tuple[PartWays, ...] | None) -> list[str]:
    given = CheckInput(
        problems=(),
        facts=FACTS,
        kept=frozenset(),
        code=frozenset(),
        ids_before={},
        part=None,
        own_agent_pieces=frozenset(),
        model_files=frozenset({FILE}),
        held=held,
        ways=ways,
    )
    return [p.code for p in exact_checks(given)]


def test_the_exact_checks_hold_the_ways_from_the_behavior_duty_on() -> None:
    assert "way-in-unmodelled" in checks(frozenset({"structure", "behavior"}), (WAYS,))
    assert "way-in-unmodelled" not in checks(frozenset({"structure"}), (WAYS,))
    assert "way-in-unmodelled" not in checks(frozenset({"structure", "behavior"}), None)


# --- which code a part owes ways for -------------------------------------------------------------


def test_a_part_owes_the_ways_of_its_code_but_not_of_its_pieces_with_files_of_their_own() -> None:
    gateway = "Bookshop/Payments/Gateway.sysml"
    facts = ModelFacts(
        elements=(
            ModelElement(PART, "part def", FILE, None, None, ("services/payments/**",), ()),
            ModelElement(
                "Gateway::Gateway",
                "part def",
                gateway,
                None,
                None,
                ("services/payments/gw/**",),
                (),
            ),
        ),
        libraries=frozenset(),
    )
    code = frozenset({"services/payments/api.py", "services/payments/gw/client.py", "x.py"})

    assert owed_files(facts, PART, code) == frozenset({"services/payments/api.py"})
    assert owed_files(facts, "Gateway::Gateway", code) == frozenset(
        {"services/payments/gw/client.py"}
    )


def test_the_ways_are_held_from_the_behavior_duty_on() -> None:
    assert holds_ways(frozenset({"structure", "behavior"}))
    assert not holds_ways(frozenset({"structure"}))


# --- an action that is several ways in ----------------------------------------------------------

REFUND_WAY = (API, "refund")
TWO = PartWays(
    PART,
    {
        WAY: (RAISE, RETURN),
        REFUND_WAY: (Exit(40, "throw", "raise RefundRefused()"), Exit(41, "return", "return ok")),
    },
    (WAY, REFUND_WAY),
)
BOTH = replace(
    TIED,
    steps=(*TIED.steps, Step(CHARGE, "refuse", "send", None, None)),
    successions=(*TIED.successions, guarded("charged", "refuse", "refused")),
    way_ins=(WayInTie(CHARGE, API, "charge_order"), WayInTie(CHARGE, API, "refund")),
    exit_ties=(
        ExitTie(CHARGE, 24, "answer", "charge_order"),
        ExitTie(CHARGE, 25, "askInvoice", "charge_order"),
        ExitTie(CHARGE, 40, "refuse", "refund"),
    ),
    exits_not_modelled=(ExitLeftOut(CHARGE, 41, "answered as a charge is", "refund"),),
)


def test_an_action_may_be_several_ways_in_each_answered_by_its_own_exits() -> None:
    assert found(BOTH, TWO) == []


def test_each_way_in_an_action_ties_owes_its_own_exits() -> None:
    unanswered = replace(BOTH, exits_not_modelled=())

    ((code, where, message),) = found(unanswered, TWO)

    assert (code, where) == ("exit-unanswered", CHARGE)
    assert f"`refund` in {API}" in message
    assert "line 41 (return: `return ok`)" in message
    assert '@Mage::Exit { line = 41; symbol = "refund"; step = "<step>"; }' in message
    assert '@Mage::ExitNotModelled { line = 41; symbol = "refund"; reason = "<why>"; }' in message


def test_an_exit_that_names_no_way_in_is_said_not_ignored() -> None:
    unnamed = replace(
        BOTH,
        exit_ties=(*BOTH.exit_ties[:2], ExitTie(CHARGE, 40, "refuse")),
    )

    codes = [(code, message) for code, _, message in found(unnamed, TWO)]

    assert any(
        code == "statement-unread"
        and "@Mage::Exit { line = 40; } in Payments::ChargeOrder names no symbol" in message
        for code, message in codes
    )


def test_a_statement_code_cannot_read_is_a_problem_never_ignored() -> None:
    unread = replace(
        TIED,
        way_ins=(*TIED.way_ins, WayInTie(CHARGE, API, "")),
        exit_ties=(*TIED.exit_ties, ExitTie(CHARGE, None, "answer")),
    )

    messages = [message for code, _, message in found(unread) if code == "statement-unread"]

    assert len(messages) == 2
    assert any("gives no symbol" in m for m in messages)
    assert any("gives no line" in m for m in messages)


# --- what the behavior turn is shown -------------------------------------------------------------

RETRY = "services/payments/gateway/retry.py"
SHOWN = PartWays(
    PART,
    {
        WAY: (RAISE, RETURN),
        (RETRY, "run"): (
            Exit(12, "return", "return call()"),
            Exit(14, "catch", "except ProviderError as error:"),
            Exit(16, "throw", "raise"),
        ),
        (API, "convert"): (Exit(30, "return", "return amount"),),
        (API, "helper"): (Exit(40, "return", "return 1"), Exit(41, "return", "return 2")),
    },
    (WAY, (API, "convert"), (RETRY, "run")),
)


def test_the_behavior_turn_is_shown_which_ways_in_and_exits_it_owes() -> None:
    text = render_owed_exits(SHOWN)

    assert (
        f"- owed: `{API}` `charge_order`:\n"
        '  - owed: line 24, throw: `raise RuntimeError(f"payment declined: {result.reason}")`\n'
        "  - owed: line 25, return: "
        "`return billing.issue_invoice(order.order_id, amount, settle_in)`\n"
    ) in text
    assert (
        f"- owed: `{RETRY}` `run`:\n"
        "  - owed: line 12, return: `return call()`\n"
        "  - line 14, catch, not owed (its return or throw is): "
        "`except ProviderError as error:`\n"
        "  - owed: line 16, throw: `raise`"
    ) in text
    assert f"Ways in with one path out, which owe nothing: `{API}` `convert`." in text
    assert "helper" not in text  # no way in: nothing calls into the part through it


def test_a_catch_is_never_shown_as_owed() -> None:
    text = render_owed_exits(SHOWN)

    owed_exits = [line for line in text.splitlines() if line.startswith("  - owed: ")]
    assert len(owed_exits) == 4
    assert not [line for line in owed_exits if ", catch:" in line]


def test_a_part_with_no_way_in_is_told_so() -> None:
    assert render_owed_exits(PartWays(PART, {}, ())) == (
        "The code graph shows no way into your part's code."
    )


# --- a way in with one path out ---------------------------------------------------------------

ONE_PATH = PartWays(
    PART,
    {WAY: (RAISE, RETURN), (API, "refund"): (RETURN,), (API, "status"): (RETURN,)},
    (WAY, (API, "refund"), (API, "status")),
)


def test_a_way_in_with_one_path_that_no_action_is_tied_to_is_a_finding_not_a_problem() -> None:
    tied = replace(TIED, way_ins=(*TIED.way_ins, WayInTie(CHARGE, API, "status")))

    assert found(tied, ONE_PATH) == []
    assert untied_ways(tied, (ONE_PATH,)) == (f"{PART}: `refund` in {API}",)


def test_a_way_in_with_more_than_one_path_is_never_a_finding() -> None:
    assert untied_ways(FACTS, (ONE_PATH,)) == (
        f"{PART}: `refund` in {API}",
        f"{PART}: `status` in {API}",
    )
