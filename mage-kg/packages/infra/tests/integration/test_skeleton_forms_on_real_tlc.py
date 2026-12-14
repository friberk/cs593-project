"""What the behavior pass's step rules accept, the specification follows or says it does not
(rulings R30, point 4; repair 3, `mtk-p6m.90`).

`FORMS` holds one model for each kind of step (`Step.kind`) and for each form of an action the
step rules accept that the skeleton has to take care with. Each model is the toy's facts
(`mage_infra.testing.toy_specs.FACTS`) with that one form added. It passes the step rules
(`steps.step_problems`). Then either:
- the skeleton writes text the real SANY parses and the real TLC checks with every generated step
  taken and `AgentKeepsGenerated` holding on the stub; or
- the leaf is not specified, with a reason (`skeleton.not_followed`), and the run goes on.

A kind of step that has no form here fails `test_every_kind_of_step_has_a_form_here`, so a new
kind is one or the other before it lands. Needs Java from mise.
"""

import subprocess
from dataclasses import dataclass, replace
from pathlib import Path
from typing import get_args, get_type_hints

import pytest
from mage_core.specs import SpecConfig, SpecFile, SpecReading, SpecRun
from mage_core.sysml import (
    DirectedFeature,
    ModelElement,
    ModelFacts,
    Perform,
    Step,
    Succession,
    SuccessionGuard,
)
from mage_infra.specs import TlcSpecChecker, default_jar
from mage_infra.testing.toy_specs import (
    BILLING,
    CHARGE,
    CHECKOUT,
    FACTS,
    GATEWAY,
    ISSUE,
    PAYMENTS,
    PAYMENTS_FILE,
)
from mage_modeling.specs.compose import composed_files
from mage_modeling.specs.skeleton import leaf_files, not_followed
from mage_modeling.steps import step_problems

JAR = default_jar()
REPOSITORY = Path(__file__).resolve().parents[4]
BOOLEAN = "ScalarValues::Boolean"


def _java() -> Path:
    found = subprocess.run(
        ["mise", "which", "java"], cwd=REPOSITORY, capture_output=True, text=True, check=False
    )
    if found.returncode != 0 or not JAR.is_file():
        pytest.fail("Java for the TLA+ tools is missing: run `mise install` once")
    return Path(found.stdout.strip())


@pytest.fixture
def tlc(tmp_path: Path) -> TlcSpecChecker:
    return TlcSpecChecker(java=_java(), jar=JAR, work=tmp_path / "work")


def _short(qualified: str) -> str:
    return qualified.rsplit("::", 1)[-1]


def _then(action: str, source: str, target: str) -> Succession:
    return Succession(action, source, target, False)


def _when(
    action: str, source: str, target: str, reads: tuple[str, str] | None, text: str
) -> Succession:
    return Succession(
        action, source, target, True, SuccessionGuard(reads, text.startswith("not "), text)
    )


def _rerouted(
    facts: ModelFacts, action: str, source: str, target: str, *into: Succession
) -> tuple[Succession, ...]:
    found: list[Succession] = []
    for s in facts.successions:
        found += into if (s.action, s.source, s.target) == (action, source, target) else [s]
    return tuple(found)


def _between(facts: ModelFacts, action: str, source: str, target: str, step: Step) -> ModelFacts:
    """`step` put into `action` between `source` and `target`."""
    return replace(
        facts,
        steps=(*facts.steps, step),
        successions=_rerouted(
            facts,
            action,
            source,
            target,
            _then(action, source, step.name),
            _then(action, step.name, target),
        ),
    )


def _inout(facts: ModelFacts, definition: str, element: str) -> ModelFacts:
    return replace(
        facts,
        directed=tuple(
            replace(d, direction="inout") if (d.owner, d.name) == (definition, element) else d
            for d in facts.directed
        ),
    )


def _kind(kind: str) -> ModelFacts:
    return _between(FACTS, ISSUE, "takeRequest", "issue", Step(ISSUE, "inside", kind, None, None))  # pyright: ignore[reportArgumentType]


def _plain_first() -> ModelFacts:
    """`start` leads to a step with no body, then the first accept; the way back is to that step."""
    facts = _between(
        FACTS, ISSUE, "start", "takeRequest", Step(ISSUE, "prepare", "action", None, None)
    )
    back = tuple(
        _then(ISSUE, "issue", "prepare") if s == _then(ISSUE, "issue", "takeRequest") else s
        for s in facts.successions
    )
    return replace(facts, successions=back)


SETTLE = "Payments::Settle"


def _calls_first() -> ModelFacts:
    """An action that calls out through the conjugated gateway and is not called (`step-order`)."""
    return replace(
        FACTS,
        elements=(
            *FACTS.elements,
            ModelElement(SETTLE, "action def", PAYMENTS_FILE, None, None, (), ()),
        ),
        directed=(
            *FACTS.directed,
            DirectedFeature(SETTLE, "gateway", "in", "port", "Gateway::ChargePort", True),
        ),
        performs=(
            *FACTS.performs,
            Perform(
                CHECKOUT, f"{CHECKOUT}::settle", SETTLE, (("gateway", f"{CHECKOUT}::gateway"),)
            ),
        ),
        steps=(
            *FACTS.steps,
            Step(
                SETTLE, "askSettle", "send", f"{SETTLE}::gateway", None, sends="new Gateway::Charge"
            ),
            Step(SETTLE, "takeOutcome", "accept", f"{SETTLE}::gateway", BOOLEAN, "ok"),
        ),
        successions=(
            *FACTS.successions,
            _then(SETTLE, "start", "askSettle"),
            _then(SETTLE, "askSettle", "takeOutcome"),
            _then(SETTLE, "takeOutcome", "askSettle"),
        ),
    )


def _two_decisions() -> ModelFacts:
    return replace(
        FACTS,
        steps=(*FACTS.steps, Step(CHARGE, "large", "decide", None, None)),
        successions=_rerouted(
            FACTS,
            CHARGE,
            "charged",
            "askInvoice",
            _when(CHARGE, "charged", "large", ("takeOutcome", "ok"), "takeOutcome.ok"),
            _when(CHARGE, "large", "askInvoice", None, "takeOrder.order.total > 100"),
            _when(CHARGE, "large", "answer", None, "not takeOrder.order.total > 100"),
        ),
    )


def _merge() -> ModelFacts:
    ways_in = {(CHARGE, "charged", "answer"), (CHARGE, "takeInvoice", "answer")}
    return replace(
        FACTS,
        steps=(*FACTS.steps, Step(CHARGE, "joined", "merge", None, None)),
        successions=(
            *(s for s in FACTS.successions if (s.action, s.source, s.target) not in ways_in),
            _when(CHARGE, "charged", "joined", ("takeOutcome", "ok"), "not takeOutcome.ok"),
            _then(CHARGE, "takeInvoice", "joined"),
            _then(CHARGE, "joined", "answer"),
        ),
    )


def _two_items_of_one_port() -> ModelFacts:
    """ "Accept each as it is, one after the other": a second item of the port, same request."""
    extra = DirectedFeature(
        "Billing::InvoicePort", "extra", "in", "attribute", "ScalarValues::Integer"
    )
    more = Step(ISSUE, "takeMore", "accept", f"{ISSUE}::invoices", "ScalarValues::Integer", "extra")
    return _between(
        replace(FACTS, directed=(*FACTS.directed, extra)), ISSUE, "takeRequest", "issue", more
    )


def _two_accepts_of_one_element() -> ModelFacts:
    again = Step(
        CHARGE,
        "takeOrderAgain",
        "accept",
        f"{CHARGE}::paymentRequests",
        "Payments::OrderToPay",
        "order",
    )
    return _between(FACTS, CHARGE, "takeInvoice", "answer", again)


def _retry() -> ModelFacts:
    """A loop back over a later accept: a retryable outcome charges the card again."""
    return replace(
        FACTS,
        successions=(
            *FACTS.successions,
            _when(CHARGE, "takeOutcome", "askCharge", None, "retryable"),
        ),
    )


def _repeated_accept() -> ModelFacts:
    """A later accept that takes its item again while there is more."""
    facts = _two_items_of_one_port()
    return replace(
        facts, successions=(*facts.successions, _when(ISSUE, "takeMore", "takeMore", None, "more"))
    )


@dataclass(frozen=True)
class Form:
    leaf: str
    facts: ModelFacts
    followed: bool  # False: the leaf is not specified, with a reason


FORMS: dict[str, Form] = {
    # one for each kind of step
    "accept": Form(BILLING, FACTS, True),
    "send": Form(BILLING, FACTS, True),
    "decide": Form(CHECKOUT, FACTS, True),
    "merge": Form(CHECKOUT, _merge(), True),
    "action": Form(BILLING, _kind("action"), True),
    "fork": Form(BILLING, _kind("fork"), False),
    "join": Form(BILLING, _kind("join"), False),
    "other": Form(BILLING, _kind("other"), False),
    # the forms of an action a skeleton has to take care with
    "a step with no body before the first accept": Form(BILLING, _plain_first(), True),
    "a send right after start": Form(CHECKOUT, _calls_first(), True),
    "an inout element accepted": Form(
        BILLING, _inout(FACTS, "Billing::InvoicePort", "amount"), True
    ),
    "an inout element sent": Form(CHECKOUT, _inout(FACTS, "Billing::InvoicePort", "amount"), True),
    "a decision right after a decision": Form(CHECKOUT, _two_decisions(), True),
    "two items of one port, one after the other": Form(BILLING, _two_items_of_one_port(), True),
    "two accepts of one element in a run": Form(CHECKOUT, _two_accepts_of_one_element(), True),
    "a loop back over a later accept": Form(CHECKOUT, _retry(), True),
    "a later accept that repeats itself": Form(BILLING, _repeated_accept(), True),
}


def test_every_kind_of_step_has_a_form_here() -> None:
    kinds = set(get_args(get_type_hints(Step)["kind"]))
    assert kinds <= set(FORMS), (
        f"follow or not-specify these kinds, and add them: {kinds - set(FORMS)}"
    )


def _constants(state: str) -> list[str]:
    line = next(line for line in state.splitlines() if line.startswith("CONSTANTS "))
    return line.removeprefix("CONSTANTS ").split(", ")


async def _base_run(tlc: TlcSpecChecker, leaf: str, facts: ModelFacts) -> SpecRun:
    files = leaf_files(leaf, facts)
    config = SpecConfig(
        _short(leaf),
        "SPECIFICATION Spec\nCONSTANTS\n"
        + "".join(f"    {c} <- Bound_{c}\n" for c in _constants(files.state.text))
        + "PROPERTY AgentKeepsGenerated\n",
    )
    return await tlc.check(
        (files.state, files.stub, files.run), _short(leaf), config, deadline_s=120
    )


def _steps(facts: ModelFacts, leaf: str) -> set[str]:
    actions = {p.action for p in facts.performs if p.performer == leaf}
    return {
        f"{_short(s.action)}_{s.name}"
        for s in facts.steps
        if s.action in actions and s.kind in ("accept", "send", "action")
    }


@pytest.mark.parametrize("name", sorted(FORMS))
async def test_a_form_the_step_rules_accept_is_followed_with_every_step_taken_or_not_specified(
    tlc: TlcSpecChecker, name: str
) -> None:
    form = FORMS[name]
    assert step_problems(form.facts) == [], "the step rules accept the form"
    reasons = not_followed(form.leaf, form.facts)
    if not form.followed:
        assert reasons, "the leaf is said not specified"
        assert all("not specified" in r.reason for r in reasons), reasons
        return
    assert reasons == ()
    run = await _base_run(tlc, form.leaf, form.facts)
    assert run.outcome == "holds", run.message
    steps = _steps(form.facts, form.leaf)
    assert steps <= set(run.coverage), run.coverage
    assert sorted(s for s in steps if run.coverage[s] == 0) == [], run.coverage


async def test_an_inout_element_joined_by_a_connection_carries_each_way_to_its_end(
    tlc: TlcSpecChecker,
) -> None:
    # Gateway answers `ok` on its way out, and Checkout takes it on its way in: only the shared
    # channel to Checkout carries it, so Checkout's accept is taken only if the two are joined so
    facts = _inout(FACTS, "Gateway::ChargePort", "ok")
    files: list[SpecFile] = []
    readings: dict[str, SpecReading] = {}
    constants = ["Req"]
    for leaf in (CHECKOUT, GATEWAY):
        name = _short(leaf)
        generated = leaf_files(leaf, facts)
        these = (generated.state, generated.stub, generated.run)
        files += these
        for module in (f"{name}State", f"{name}Fill", name):
            readings[module] = await tlc.read(these, module)
        constants += [f"{name}_{c}" for c in _constants(generated.state.text) if c != "Req"]
    composed = composed_files(PAYMENTS, facts, readings, {})
    config = SpecConfig(
        "Payments",
        "SPECIFICATION Spec\nCONSTANTS\n"
        + "".join(f"    {c} <- Bound_{c}\n" for c in constants)
        + "PROPERTY AgentKeepsGenerated\n",
    )
    every = (*files, composed.system, composed.stub, composed.run)
    run = await tlc.check(every, "Payments", config, deadline_s=300)
    assert run.outcome == "holds", run.message
    assert run.coverage["Checkout_ChargeOrder_takeOutcome"] > 0, run.coverage
    assert run.coverage["Gateway_HandleCharge_answer"] > 0, run.coverage
