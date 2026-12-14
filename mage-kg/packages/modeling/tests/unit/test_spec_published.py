"""What the verdicts pass wrote into a published model, read back from the model's text: the
verdicts, with the scenario each stands for and the counterexample of a violated one, and the
parts the model states not specified."""

import json
from typing import Literal

from mage_core.specs import TraceStep
from mage_core.sysml import ModelElement, ModelFacts, NotSpecified, SysmlDocument
from mage_modeling.specs.published import not_specified_parts, published_verdicts

FILES = "Bookshop/Payments/Gateway/Gateway"
LOST = "one reply of the provider may be lost"


def statement(
    config: str, result: str, prop: str, states: int, trace: str = "", assumptions: str = ""
) -> str:
    return (
        f'    @Mage::Verdict about GatewaySpecification {{ config = "{FILES}{config}.cfg"; '
        f'result = "{result}"; property = "{prop}"; states = {states}; trace = "{trace}"; '
        f'assumptions = "{assumptions}"; }}\n'
    )


ATTACHMENT = (
    "package BookshopSpecifications {\n"
    "    verification def GatewaySpecification {\n"
    f'        @Mage::Specification {{ path = "{FILES}.tla"; module = "Gateway"; '
    f'config = "{FILES}.cfg"; }}\n'
    "        subject gateway : Gateway::Gateway;\n"
    "    }\n"
    + statement("", "holds", "OkMeansTaken", 42)
    + statement(
        "_lostReply",
        "violated",
        "AtMostOneTakePerRequest",
        17,
        f"{FILES}.Gateway_lostReply.trace.json",
        LOST,
    )
    + statement("_lostReply", "unchecked", "OkMeansTaken", 17, "", LOST)
    + "}\n"
)
COUNTEREXAMPLE = json.dumps(
    [
        {"action": "Initial predicate", "state": {"ledger": "{}"}},
        {"action": "Take", "state": {"ledger": "{r1}"}},
    ]
)
FILES_OF_THE_MODEL = (SysmlDocument(f"{FILES}.Gateway_lostReply.trace.json", COUNTEREXAMPLE),)


def element(name: str, kind: Literal["part def", "action def"]) -> ModelElement:
    return ModelElement(name, kind, "Bookshop/Billing.sysml", None, None, (), ())


def test_the_verdicts_are_read_back_with_their_part_scenario_and_counterexample() -> None:
    documents = (SysmlDocument("Bookshop/Specifications.sysml", ATTACHMENT),)

    holds, violated, unchecked = published_verdicts(documents, FILES_OF_THE_MODEL)

    assert (holds.part, holds.module, holds.config, holds.scenario) == (
        "Gateway::Gateway",
        "Gateway",
        "Gateway",
        "base",
    )
    assert (holds.property, holds.result, holds.states, holds.assumptions) == (
        "OkMeansTaken",
        "holds",
        42,
        (),
    )
    assert (violated.scenario, violated.result, violated.assumptions) == (
        "lostReply",
        "violated",
        (LOST,),
    )
    assert violated.trace == (
        TraceStep("Initial predicate", {"ledger": "{}"}),
        TraceStep("Take", {"ledger": "{r1}"}),
    )
    assert (unchecked.result, unchecked.trace) == ("unchecked", ())


def test_an_escaped_quote_in_a_statement_is_read_whole() -> None:
    text = ATTACHMENT.replace(LOST, r"a \"lost\" reply")
    documents = (SysmlDocument("Bookshop/Specifications.sysml", text),)

    found = published_verdicts(documents, FILES_OF_THE_MODEL)

    assert found[1].assumptions == ('a "lost" reply',)


def test_a_model_without_verdicts_gives_none() -> None:
    documents = (SysmlDocument("Bookshop/Bookshop.sysml", "package Bookshop {}\n"),)

    assert published_verdicts(documents, ()) == ()


def test_the_parts_the_model_states_not_specified_are_read_with_their_reasons() -> None:
    facts = ModelFacts(
        elements=(element("Billing::Billing", "part def"), element("Billing::issue", "action def")),
        libraries=frozenset(),
        not_specified=(
            NotSpecified(("Billing::Billing",), "its code is a script"),
            NotSpecified(("Billing::issue",), "a call across the boundary"),  # no part's
        ),
    )

    assert not_specified_parts(facts) == (("Billing::Billing", "its code is a script"),)
