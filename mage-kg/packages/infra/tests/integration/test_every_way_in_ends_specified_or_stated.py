"""After the specification pass, every way in a part performs ends in exactly one of two ways:
a specification of it is attached by the verdicts pass, or the verdicts pass states its part
`@Mage::NotSpecified` with a reason (the generator's, the agent's `@nothing`, or what the
specification pass left). The verdicts pass is computed and has no agent to send back, so it never
ends a run (`spec-missing`) for what a skip, a limit of the generator or an earlier pass left.

Each case is a model read by the real OpenSysML (the toy's finished model, the cut-down
spring-petclinic model of `petclinic_vets/`, and edits of them) and what the specification pass
left of it, played as the runner plays it: each turn MAGE generates nothing for is skipped
(`generates_nothing`), and the agent of every other turn wrote a Fill for each module code writes
(read whole), unless the case says it wrote `@nothing`, wrote none, or the module could not be
read. Then the verdicts pass writes its file, the model is read again, and the final checks of
the verdicts pass find no `spec-missing`.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from mage_core.index.graph import CodeGraph
from mage_core.specs import SpecReading
from mage_core.sysml import ModelFacts, SysmlDocument
from mage_infra.sysml import OpenSysmlTool
from mage_infra.testing.toy_model import (
    Model,
    edited,
    held_in,
    payments_performing,
    the_toys_finished_model,
)
from mage_modeling.cases import parts_of_their_own, system_of
from mage_modeling.checks import CheckInput, exact_checks
from mage_modeling.library import MAGE_FILE, MAGE_SYSML
from mage_modeling.specs import PartSpec, SpecInputs
from mage_modeling.specs.compose import leaves_under
from mage_modeling.specs.generate import (
    generates_nothing,
    not_specified,
    own_written,
    specified_here,
)
from mage_modeling.specs.layout import fill_path
from mage_modeling.specs.names import own_module, short_name
from mage_modeling.stages.verdicts import verdicts_documents

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

PETCLINIC = Path(__file__).parent / "petclinic_vets"
VETS_FILE = "PetClinic/VeterinarianCare.sysml"
PAYMENTS_FILE = "Bookshop/Payments.sysml"
NOT_ONE_ELEMENT = "reaches no single element of a port of the part"
TYPES_TWO = "types two pieces"

type Wrote = str  # "nothing", "none" or "unread"; a module not named is specified


def petclinic() -> Model:
    return {MAGE_FILE: MAGE_SYSML} | {
        path.relative_to(PETCLINIC).as_posix(): path.read_text()
        for path in PETCLINIC.rglob("*.sysml")
    }


def petclinic_with_a_repository_not_followed() -> Model:
    """VetRepository's `FindAllVets` answers with the query it took, which no out item of its
    port carries: its own actions are not followed, so VeterinarianCare's turn holds nothing MAGE
    writes and is skipped."""
    return edited(
        petclinic(),
        VETS_FILE,
        "action returnVets send new VetListResult via queries;",
        "action returnVets send query via queries;",
    )


def payments_audit_at_a_bound_port() -> Model:
    """H1's shape: Payments performs `Audit` at `paymentRequests`, which a `bind` joins to
    Checkout's too; its own actions are left out of every composition."""
    model = edited(
        the_toys_finished_model(),
        PAYMENTS_FILE,
        "    part def Checkout {\n",
        "    action def Audit {\n"
        "        doc /* Way in: an order to pay arriving at Payments itself. */\n"
        "        in port paymentRequests : PaymentRequestsPort;\n"
        "        action takeOrder accept order : OrderToPay via paymentRequests;\n"
        "        action answer send true via paymentRequests;\n"
        "        first start then takeOrder;\n"
        "        first takeOrder then answer;\n"
        "        first answer then takeOrder;\n"
        "    }\n\n"
        "    part def Checkout {\n",
    )
    return edited(
        model,
        PAYMENTS_FILE,
        "        bind checkout.paymentRequests = paymentRequests;\n",
        "        bind checkout.paymentRequests = paymentRequests;\n"
        "        perform action audit : Audit {\n"
        "            in port paymentRequests = Payments::paymentRequests;\n"
        "        }\n",
    )


@dataclass(frozen=True)
class Case:
    model: Callable[[], Model]
    specified: frozenset[str]  # the parts whose ways in end covered by a specification
    stated: Mapping[str, str]  # the parts stated not specified, with a phrase of the reason
    wrote: Mapping[str, Wrote] = field(default_factory=dict[str, Wrote])  # by module


TOY_LEAVES = frozenset({"Billing::Billing", "Gateway::Gateway", "Payments::Checkout"})
CASES = {
    # a part with a file of its own, a leaf modelled in its parent's file (Checkout), and parts
    # with pieces composed from them: every way in is specified
    "the toy, every module specified": Case(the_toys_finished_model, TOY_LEAVES, {}),
    "a @nothing leaf": Case(
        the_toys_finished_model,
        TOY_LEAVES - {"Billing::Billing"},
        {"Billing::Billing": "only issues numbers"},
        {"Billing": "nothing"},
    ),
    "a part with pieces that performs, with a performing piece": Case(
        lambda: payments_performing(the_toys_finished_model()),
        frozenset({"Billing::Billing", "Gateway::Gateway", "Payments::Payments"}),
        {},
    ),
    "a part with pieces whose own actions take a port bound to a piece": Case(
        payments_audit_at_a_bound_port,
        TOY_LEAVES,
        {"Payments::Payments": "is bound to Payments::Checkout::paymentRequests too"},
    ),
    # spring-petclinic, cut down: VetRepository (a part with pieces that performs, no performing
    # piece) and VetController (one whose composition is not followed), both modelled in place
    "a part with pieces modelled in place that performs, without a performing piece": Case(
        petclinic,
        frozenset({"VeterinarianCare::VetRepository"}),
        {"VeterinarianCare::VetController": TYPES_TWO},
    ),
    "a part with pieces that performs, whose specification is not written": Case(
        petclinic,
        frozenset(),
        {
            "VeterinarianCare::VetRepository": "no specification of it was written",
            "VeterinarianCare::VetController": TYPES_TWO,
        },
        {"VetRepository": "none", "VetRepositoryOwn": "none"},
    ),
    "a part's own module that could not be read": Case(
        petclinic,
        frozenset(),
        {
            "VeterinarianCare::VetRepository": "VetRepositoryOwn could not be read",
            "VeterinarianCare::VetController": TYPES_TWO,
        },
        {"VetRepositoryOwn": "unread"},
    ),
    "a part's own module the agent says @nothing of": Case(
        petclinic,
        frozenset(),
        {
            # the generator's word for a composition every module under it says @nothing of
            "VeterinarianCare::VetRepository": "none of its pieces is specified",
            "VeterinarianCare::VetController": TYPES_TWO,
        },
        {"VetRepositoryOwn": "nothing"},
    ),
    "a turn MAGE generates nothing for, skipped": Case(
        petclinic_with_a_repository_not_followed,
        frozenset(),
        {
            "VeterinarianCare::VetRepository": NOT_ONE_ELEMENT,
            "VeterinarianCare::VetController": NOT_ONE_ELEMENT,
        },
    ),
}


def documents_of(model: Model) -> list[SysmlDocument]:
    return [SysmlDocument(path, model[path]) for path in sorted(model)]


async def facts_of(tool: OpenSysmlTool, documents: list[SysmlDocument]) -> ModelFacts:
    assert await tool.check(documents) == (), "the model is valid SysML"
    return await tool.facts(documents)


def modules_written(facts: ModelFacts, model: Model) -> list[tuple[str, str]]:
    """Each `(definition, module)` code writes in the turns that run: every turn of a part with a
    file of its own, and the system's, but those MAGE generates nothing for."""
    system = system_of(model)
    root = f"{system}::{system}"
    parts = {e.qualified_name for e in facts.elements if e.kind == "part def"}
    turns = (*parts_of_their_own(facts), *((root,) if root in parts else ()))
    performers = {p.performer for p in facts.performs}
    found: list[tuple[str, str]] = []
    for turn in turns:
        if generates_nothing(turn, facts):
            continue
        unwritten = {r.where for r in not_specified(turn, facts)}
        for here in specified_here(turn, facts):
            if here in unwritten:
                continue
            leaves = leaves_under(here, facts)
            if leaves == (here,):
                found.append((here, short_name(here)))
                continue
            owns = here in own_written(here, facts)
            if owns or performers & set(leaves):
                found.append((here, short_name(here)))
            if owns:
                found.append((here, own_module(here)))
    return found


def specifications(facts: ModelFacts, model: Model, wrote: Mapping[str, Wrote]) -> SpecInputs:
    documents = {e.qualified_name: e.document for e in facts.elements if e.kind == "part def"}
    parts: list[PartSpec] = []
    for definition, module in modules_written(facts, model):
        what = wrote.get(module, "specified")
        if what == "none":
            continue
        body = '\\* @nothing "it only issues numbers"\n' if what == "nothing" else ""
        path = fill_path(documents[definition], module)
        fill = SysmlDocument(path, f"---- MODULE {module}Fill ----\n{body}====\n")
        reading = None if what == "unread" else SpecReading(module, (), (), (), ())
        parts.append(PartSpec(definition, module, (fill,), reading, (), ()))
    return SpecInputs(tuple(parts), CodeGraph((), ()), {}, {})


@pytest.fixture
async def tool():
    started = await OpenSysmlTool.start()
    try:
        yield started
    finally:
        await started.close()


@pytest.mark.parametrize("name", list(CASES))
async def test_every_way_in_ends_specified_or_stated(tool: OpenSysmlTool, name: str) -> None:
    case = CASES[name]
    model = case.model()
    documents = documents_of(model)
    facts = await facts_of(tool, documents)
    specs = specifications(facts, model, case.wrote)

    written = verdicts_documents(facts, documents, specs)
    after = [*documents, *(d for d in written if d.path.endswith(".sysml"))]
    read = await facts_of(tool, after)

    problems = exact_checks(
        CheckInput(
            problems=(),
            facts=read,
            kept=frozenset(),
            code=frozenset(),
            ids_before={},
            part=None,
            own_agent_pieces=frozenset(),
            model_files=frozenset(d.path for d in after),
            held=held_in("verdicts"),
            specifications=specs,
        )
    )
    assert [p.where for p in problems if p.code == "spec-missing"] == []
    covered = {way for mark in read.specifications for way in mark.about}
    stated = {part: s.reason for s in read.not_specified for part in s.about}
    performed = {(p.performer, p.action) for p in read.performs if p.action}
    for performer, way in performed:  # exactly one of the two
        assert (way in covered) != (performer in stated), (performer, way)
    assert {p for p, way in performed if way in covered} == case.specified
    assert {p for p, _ in performed if p in stated} == set(case.stated)
    for part, phrase in case.stated.items():
        assert phrase in stated[part], part
