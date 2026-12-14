"""Changing the code graph changes what MAGE accepts of a specification (plan "Taming the turns",
group 4, g4.24: the proof of the graph's rules over the specifications, spec section 7).

The toy's finished model and its four specification turns' files (the agents' `Fill` modules, and
what code writes around them) are held to the graph's rules over a specification
(`spec-code-symbol`, `spec-crossing-unrelated`, `spec-boundary-unanswered`), with the real
OpenSysML reading the model, the real checker reading and running every module, and the real
run files folding the frozen graph.
Each test alters a copy of the frozen `graph.json`, or of a `Fill`, in the test: the toy repository
and its scripted derivation are untouched.

In the toy, Billing's ties name `issue_invoice` (`services/billing.py`), and Gateway's client is
built by Checkout (`charge_order` and `refund` call `CardProviderClient`), which Gateway's `Fill`
leaves out with two `@not-specified` statements. What the graph holds of the specification is
checked where it can change: the code a tie names, and the calls across a part's boundary that no
action cites.

The code a sender and a receiver across a joined port cite is held to the graph too
(`spec-crossing-unrelated`): with the relations between Checkout's `api.py` and `billing.py`
removed, the crossing `invoicing` is unrelated. (The model's own `connection-unbacked` for
`invoicing` lies in the model, not in the specification, and is left out of that test.) A
connection the structure pass kept with `@Mage::NotInGraph` and a reason (the code joins the two
out of the graph's sight) is not held to the graph: its crossings are taken on that reason, and
with an empty reason they are held as any other.
"""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
from mage_core.specs import SpecFile
from mage_core.sysml import ModelFacts, SysmlDocument
from mage_infra.testing.toy_derivation import SPECIFICATION_TURNS
from mage_infra.testing.toy_model import (
    Toy,
    held_in,
    part_of,
    the_toys_fills,
    the_toys_finished_model,
    the_turn,
    without_the_node,
)
from mage_infra.testing.toy_spec_runs import Graph, Specs, generator_of
from mage_modeling.specs import SpecInputs
from mage_modeling.specs.checked import part_tags
from mage_modeling.specs.holds import crossings

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

HELD = held_in("specification")
"""The duties that hold in the specification pass: its final checks hold the graph's rules."""

BILLING_FILL = "Bookshop/Billing/BillingFill.tla"
CHECKOUT_FILL = "Bookshop/Payments/CheckoutFill.tla"
GATEWAY_FILL = "Bookshop/Payments/Gateway/GatewayFill.tla"

API = "services/payments/api.py"
BILLING_CODE = "services/billing.py"

CHARGE_STATEMENT = (
    '\\* @not-specified charge_order CardProviderClient "Building the client only makes its '
    'RetryPolicy; the call that matters, charge, is specified."\n'
)
REFUND_STATEMENT = (
    '\\* @not-specified refund CardProviderClient "Building the client only makes its '
    'RetryPolicy; the call that matters, refund, is specified."\n'
)


@dataclass
class Draft:
    """The model's files by path, as `Specs` reads and writes them."""

    files: dict[str, str]

    def spec_files(self) -> list[SpecFile]:
        return [
            SysmlDocument(path, self.files[path])
            for path in sorted(self.files)
            if path.endswith((".tla", ".cfg"))
        ]


def sysml_only(model: Mapping[str, str]) -> dict[str, str]:
    return {path: text for path, text in model.items() if path.endswith(".sysml")}


def lines_of(text: str, wanted: str) -> list[int]:
    """The numbers of the lines of `text` that hold `wanted`."""
    return [n for n, line in enumerate(text.splitlines(), start=1) if wanted in line]


async def specified(
    toy: Toy,
    graph_file: Path,
    fills: Mapping[str, str] | None = None,
    model: Mapping[str, str] | None = None,
) -> tuple[SpecInputs, ModelFacts, Draft]:
    """What the exact checks are given of the toy's finished specification against `graph_file`,
    with `fills` in place of the agents' files of the same path and `model` in place of the toy's
    finished model: every turn's generated files written by code over them, then each module read
    and run by the real checker, as the runner gives the checks the specifications."""
    model = model or the_toys_finished_model()
    draft = Draft({**model, **the_toys_fills(), **(fills or {})})
    facts = await toy.tool.facts([SysmlDocument(p, model[p]) for p in sorted(sysml_only(model))])
    specs = Specs.of(Graph.of(replace(toy.index, graph_file=graph_file), toy.folder))
    for turn in SPECIFICATION_TURNS:
        generates = the_turn(turn).generates
        assert generates is not None
        await specs.complete(draft, part_of(turn), facts, generates)
    given = await specs.inputs(draft, facts, only=None, generator=generator_of("specification"))
    assert given is not None
    return given, facts, draft


async def accepted(
    toy: Toy,
    graph_file: Path | None = None,
    *,
    fills: Mapping[str, str] | None = None,
    model: Mapping[str, str] | None = None,
) -> list[tuple[str, str]]:
    """What the exact checks of the specification pass find of the toy's finished specification
    against `graph_file` (by default the toy's own)."""
    graph_file = graph_file or toy.graph
    given, _, draft = await specified(toy, graph_file, fills, model)
    return await toy.problems(sysml_only(draft.files), graph_file, held=HELD, specifications=given)


async def test_the_toys_finished_specification_passes_the_graphs_rules(toy: Toy) -> None:
    assert await accepted(toy) == []


async def test_the_toys_specification_has_the_crossings_the_rule_judges(toy: Toy) -> None:
    given, facts, _ = await specified(toy, toy.graph)

    found = crossings(given, {spec.part: part_tags(spec) for spec in given.parts}, facts)

    assert {(c.sender[1], c.receiver[1], c.level) for c in found} >= {
        ("ChargeOrder_askInvoice", "IssueInvoice_takeRequest", "symbol")
    }


async def test_without_the_relations_between_checkout_and_billing_the_crossing_is_unrelated(
    toy: Toy,
) -> None:
    graph = toy.without_relations(API, BILLING_CODE)

    found = await accepted(toy, graph)

    asks = lines_of(the_toys_fills()[CHECKOUT_FILL], "@code ChargeOrder_askInvoice")
    answers = lines_of(the_toys_fills()[BILLING_FILL], "@code IssueInvoice_issue")
    assert [(code, where) for code, where in found if code.startswith("spec-")] == [
        ("spec-crossing-unrelated", f"{BILLING_FILL}:{answers[0]}"),
        ("spec-crossing-unrelated", f"{CHECKOUT_FILL}:{asks[0]}"),
    ]  # the request and the reply, each at its sender


INVOICING = "connection invoicing connect payments.invoices to billing.invoices;"
FRAMEWORK = "The framework hands Checkout its billing client; the index sees no call."


def invoicing_not_in_graph(reason: str) -> dict[str, str]:
    """The toy's finished model with its connection `invoicing` kept with `@Mage::NotInGraph`
    and `reason`."""
    model = the_toys_finished_model()
    (path,) = [path for path, text in model.items() if INVOICING in text]
    stated = (
        "connection invoicing connect payments.invoices to billing.invoices "
        f'{{ @Mage::NotInGraph {{ reason = "{reason}"; }} }}'
    )
    return {**model, path: model[path].replace(INVOICING, stated)}


async def test_a_connection_kept_with_a_reason_the_graph_does_not_see_is_not_held_to_it(
    toy: Toy,
) -> None:
    graph = toy.without_relations(API, BILLING_CODE)
    model = invoicing_not_in_graph(FRAMEWORK)

    assert await accepted(toy, graph, model=model) == []
    given, facts, _ = await specified(toy, graph, model=model)
    found = crossings(given, {spec.part: part_tags(spec) for spec in given.parts}, facts)
    assert ("ChargeOrder_askInvoice", "IssueInvoice_takeRequest", "none", FRAMEWORK) in {
        (c.sender[1], c.receiver[1], c.level, c.stated) for c in found
    }


async def test_with_the_reason_removed_the_connection_s_crossings_are_held_to_the_graph(
    toy: Toy,
) -> None:
    graph = toy.without_relations(API, BILLING_CODE)

    found = await accepted(toy, graph, model=invoicing_not_in_graph(""))

    asks = lines_of(the_toys_fills()[CHECKOUT_FILL], "@code ChargeOrder_askInvoice")
    answers = lines_of(the_toys_fills()[BILLING_FILL], "@code IssueInvoice_issue")
    assert [(code, where) for code, where in found if code.startswith("spec-")] == [
        ("spec-crossing-unrelated", f"{BILLING_FILL}:{answers[0]}"),
        ("spec-crossing-unrelated", f"{CHECKOUT_FILL}:{asks[0]}"),
    ]


async def test_without_the_node_issue_invoice_every_tie_to_it_has_no_symbol(toy: Toy) -> None:
    graph = without_the_node(
        toy.graph, toy.folder / "graph-without-issue-invoice.json", BILLING_CODE, "issue_invoice"
    )

    found = await accepted(toy, graph)

    ties = lines_of(the_toys_fills()[BILLING_FILL], f"{BILLING_CODE} issue_invoice ")
    assert ties
    assert [(code, where) for code, where in found if code == "spec-code-symbol"] == [
        ("spec-code-symbol", f"{BILLING_FILL}:{n}") for n in ties
    ]


def gateway_fill(statements: str) -> dict[str, str]:
    """Gateway's `Fill` with its two `@not-specified` statements replaced by `statements`."""
    return {
        GATEWAY_FILL: the_toys_fills()[GATEWAY_FILL].replace(
            CHARGE_STATEMENT + REFUND_STATEMENT, statements
        )
    }


async def test_without_gateways_not_specified_statements_the_constructor_calls_are_unanswered(
    toy: Toy,
) -> None:
    found = await accepted(toy, fills=gateway_fill(""))

    assert found == [("spec-boundary-unanswered", GATEWAY_FILL)] * 2


async def test_a_reason_for_each_statement_answers_the_calls_and_an_empty_one_does_not(
    toy: Toy,
) -> None:
    both = CHARGE_STATEMENT + REFUND_STATEMENT
    assert await accepted(toy, fills=gateway_fill(both)) == []

    empty = '\\* @not-specified refund CardProviderClient ""\n'
    found = await accepted(toy, fills=gateway_fill(CHARGE_STATEMENT + empty))

    assert found == [("spec-boundary-unanswered", GATEWAY_FILL)]
