"""The computed verdicts pass on the toy (plan "Taming the turns", group 4, g4.18; rulings R31).

The model is the toy's finished model, read by the real OpenSysML; the specifications are the toy's
`Fill` modules as an agent wrote them (`mage_infra.testing.toy_specs.fill`), each part's with a
reading of the operators its `Fill` defines and stand-in runs (a base that holds, and a scenario
that breaks one property), as the runner gives them (`SpecInputs`). What the pass writes is held to
the real OpenSysML and to the exact checks of the views pass, which hold every duty but none of the
toy's agent passes' script: a property no document states is kept in the model as a requirement
marked by `@Mage::Property`, which needs no `Source` because of the mark, while the
specifications are given; without them, or without the mark, it is `source-missing`.

The rules over the TLA+ files themselves (`specs.checked.spec_problems`: the ties, the runs, the
bounds) are the specification pass's, held there with the real checker and the code graph; the
readings, runs and graph here are stand-ins, so those problems are left out (`of_the_model`), and
`spec-missing`, a rule of the model, is kept.
"""

import json
import re
from dataclasses import replace
from pathlib import Path

import pytest
from mage_core.index.graph import CodeGraph
from mage_core.specs import SpecOperator, SpecReading, SpecRun, TraceStep
from mage_core.sysml import ModelFacts, SysmlDocument
from mage_infra.testing.toy_model import Toy, edited, the_toys_finished_model
from mage_infra.testing.toy_specs import fill
from mage_modeling.specs import PartSpec, SpecInputs
from mage_modeling.specs.checked import deadline_s, spec_parts
from mage_modeling.stages import RECIPE, STAGES
from mage_modeling.stages.verdicts import specification_findings, verdicts_documents
from mage_modeling.views import views_documents

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

SPECIFICATIONS_FILE = "Bookshop/Specifications.sysml"
GOLDEN = Path(__file__).parents[1] / "data" / "toy_Specifications.sysml"
"""What the pass writes for the toy's finished model and these specifications, read and checked
line by line when it was frozen."""
STUB = "---- MODULE {module}Fill ----\n====\n"

PARTS = (  # module, folder, its Fill as the agent left it, a scenario that breaks a property
    ("Billing", "Bookshop/Billing", fill("Billing"), None),
    ("Checkout", "Bookshop/Payments", fill("Checkout"), None),
    (
        "Gateway",
        "Bookshop/Payments/Gateway",
        fill("Gateway"),
        ("lostReply", "AtMostOneTakePerRequest"),
    ),
    ("Payments", "Bookshop/Payments", STUB.format(module="Payments"), None),
    ("Bookshop", "Bookshop", fill("Bookshop"), None),
)


def held_in(pass_name: str) -> frozenset[str]:
    held: set[str] = set()
    for one in RECIPE.passes:
        held.update(given for name in one.stages for given in STAGES[name].gives)
        if one.name == pass_name:
            return frozenset(held)
    raise AssertionError(f"no pass {pass_name}")


def a_run(config: str, violated: str | None = None) -> SpecRun:
    trace = (
        (TraceStep("Initial predicate", {"ledger": "<<0>>"}), TraceStep("HandleCharge_take", {}))
        if violated
        else ()
    )
    return SpecRun(
        config,
        "holds" if violated is None else "violated",
        violated,
        None if violated is None else "invariant",
        trace,
        {},
        42,
        30,
        4,
        0.5,
        "",
    )


def a_spec(
    module: str, folder: str, text: str, broken: tuple[str, str] | None, facts: ModelFacts
) -> PartSpec:
    operators = sorted(
        set(re.findall(r"^([A-Za-z_][A-Za-z0-9_]*)\s*(?:\(.*?\))?\s*==", text, re.M))
    )
    reading = SpecReading(
        module,
        (),
        (),
        (),
        tuple(SpecOperator(o, 0, 1, frozenset(), frozenset(), frozenset()) for o in operators),
    )
    files = (
        SysmlDocument(f"{folder}/{module}.tla", f"---- MODULE {module} ----\n====\n"),
        SysmlDocument(f"{folder}/{module}Fill.tla", text),
    )
    runs = [a_run(module)]
    if broken is not None:
        runs.append(a_run(f"{module}_{broken[0]}", broken[1]))
    ((part, _, _),) = spec_parts(files, facts)  # the part as the runner names it
    spec = PartSpec(part, module, files, reading, (), tuple(runs))
    return replace(spec, deadlines={r.config: deadline_s(spec, r.config) for r in runs})


def specs_of(facts: ModelFacts) -> SpecInputs:
    return SpecInputs(tuple(a_spec(*part, facts) for part in PARTS), CodeGraph((), ()), {}, {})


async def toy_specs(toy: Toy) -> SpecInputs:
    """The toy's specifications, each part named as the runner names it from the model."""
    model = the_toys_finished_model()
    return specs_of(await toy.tool.facts([SysmlDocument(p, model[p]) for p in sorted(model)]))


async def attached(toy: Toy) -> dict[str, str]:
    """The toy's finished model with what the verdicts pass writes, then the views pass."""
    model = the_toys_finished_model()
    documents = [SysmlDocument(p, model[p]) for p in sorted(model)]
    facts = await toy.tool.facts(documents)
    specs = specs_of(facts)
    for written in verdicts_documents(facts, documents, specs):
        model[written.path] = written.text
    documents = [SysmlDocument(p, model[p]) for p in sorted(model) if p.endswith(".sysml")]
    facts = await toy.tool.facts(documents)
    for written in views_documents(facts, documents, specs):
        model[written.path] = written.text
    return model


def of_the_model(found: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """The problems of the model: every one but those of the TLA+ files' own rules, which lie in
    a `.tla` file or have a code of theirs."""
    return [
        (code, where)
        for code, where in found
        if not re.search(r"\.tla(:\d+)?$", where)
        and (not code.startswith("spec-") or code == "spec-missing")
    ]


def sysml_only(model: dict[str, str]) -> dict[str, str]:
    return {path: text for path, text in model.items() if path.endswith(".sysml")}


async def test_what_the_verdicts_pass_writes_passes_opensysml_and_the_checks_of_the_views_pass(
    toy: Toy,
) -> None:
    model = sysml_only(await attached(toy))

    found = await toy.problems(
        model, toy.graph, held=held_in("views"), specifications=await toy_specs(toy), views=True
    )

    assert of_the_model(found) == []


async def test_the_toy_s_finished_specification_gives_a_fixed_text(toy: Toy) -> None:
    assert (await attached(toy))[SPECIFICATIONS_FILE] == GOLDEN.read_text(encoding="utf-8")


async def test_a_case_for_action_has_a_subject_the_real_tool_accepts(toy: Toy) -> None:
    model = {
        path.replace("Billing", "Action"): text.replace("Billing", "Action")
        for path, text in the_toys_finished_model().items()
    }
    documents = tuple(SysmlDocument(path, text) for path, text in sorted(model.items()))
    facts = await toy.tool.facts(documents)
    spec = a_spec(
        "Action", "Bookshop/Action", fill("Billing").replace("Billing", "Action"), None, facts
    )
    specs = SpecInputs((spec,), CodeGraph((), ()), {}, {})

    written = verdicts_documents(facts, documents, specs)
    combined = (*documents, *(d for d in written if d.path.endswith(".sysml")))

    assert await toy.tool.check(combined) == ()
    names = {e.qualified_name for e in (await toy.tool.facts(combined)).elements}
    assert "BookshopSpecifications::ActionSpecification::action2" in names


async def test_without_the_specifications_a_marked_requirement_is_missing_its_source(
    toy: Toy,
) -> None:
    model = sysml_only(await attached(toy))

    found = await toy.problems(model, toy.graph, held=held_in("views"), views=True)

    assert ("source-missing", "BookshopSpecifications::BillingInvoiceNumbersUnique") in found


async def test_an_unmarked_requirement_no_document_states_is_refused(toy: Toy) -> None:
    model = sysml_only(await attached(toy))
    (mark,) = [
        line
        for line in model[SPECIFICATIONS_FILE].splitlines(keepends=True)
        if '@Mage::Property { module = "Billing"; operator = "InvoiceNumbersUnique";' in line
    ]
    unmarked = edited(model, SPECIFICATIONS_FILE, mark, "")

    found = await toy.problems(
        unmarked, toy.graph, held=held_in("views"), specifications=await toy_specs(toy), views=True
    )

    assert of_the_model(found) == [
        ("source-missing", "BookshopSpecifications::BillingInvoiceNumbersUnique")
    ]


async def test_every_way_in_of_the_toy_is_attached_to_a_specification(toy: Toy) -> None:
    text = (await attached(toy))[SPECIFICATIONS_FILE]

    for way in (
        "Billing::IssueInvoice",
        "Gateway::HandleCharge",
        "Payments::ChargeOrder, Payments::Refund",
    ):
        assert f"    @Mage::Specification about {way} {{" in text
    assert "@Mage::NotSpecified" not in text


async def test_the_violated_verdict_and_its_counterexample_are_written(toy: Toy) -> None:
    model = await attached(toy)

    assert (
        'result = "violated"; property = "AtMostOneTakePerRequest";' in model[SPECIFICATIONS_FILE]
    )
    assert "Bookshop/Payments/Gateway/Gateway.Gateway_lostReply.trace.json" in model
    assert "Bookshop/Specifications.trace.json" in model


async def test_the_findings_name_each_requirement_by_its_usage(toy: Toy) -> None:
    model = sysml_only(await attached(toy))
    documents = [SysmlDocument(p, model[p]) for p in sorted(model)]
    facts = await toy.tool.facts(documents)

    found = specification_findings(facts, documents, await toy_specs(toy))

    assert found.stated[("Billing", "InvoicesHaveANumber")] == (
        "BookshopRequirements::paidOrderIsInvoiced"
    )
    assert found.not_specified == ()
    assert [v.property for v in found.verdicts if v.result == "violated"] == [
        "AtMostOneTakePerRequest"
    ]


async def test_the_piece_modelled_in_place_is_keyed_by_its_definition_in_its_marks_and_trace(
    toy: Toy,
) -> None:
    model = await attached(toy)

    assert "Payments::Checkout" in [spec.part for spec in (await toy_specs(toy)).parts]
    assert "        subject checkout : Payments::Checkout;\n" in model[SPECIFICATIONS_FILE]
    assert "    @Mage::Verdict about CheckoutSpecification {" in model[SPECIFICATIONS_FILE]
    trace = model["Bookshop/Specifications.trace.json"]
    assert "spec:Checkout.DeclinedIsAnsweredNotDone" in {
        n["id"] for n in json.loads(trace)["nodes"]
    }
    assert "Checkout::Checkout" not in trace + model[SPECIFICATIONS_FILE]


def view_block(text: str, name: str) -> str:
    """The text of the view `name` in a views file, up to its closing line."""
    start = text.index(f"view {name} :")
    return text[start : text.index("\n    }\n", start)]


async def test_the_views_show_the_requirements_no_document_states_apart_from_the_stated(
    toy: Toy,
) -> None:
    text = (await attached(toy))["Bookshop/Views.sysml"]

    unstated = view_block(text, "unstatedRequirements")
    stated = view_block(text, "requirements")
    assert "expose BookshopSpecifications::BillingInvoiceNumbersUnique;" in unstated
    assert "BillingInvoiceNumbersUnique" not in stated
    assert "BookshopRequirements::PaidOrderIsInvoiced" in stated


async def test_given_no_specifications_every_requirement_shows_under_requirements(
    toy: Toy,
) -> None:
    """What the views stage would write if the runner gave it none: nothing is marked."""
    model = the_toys_finished_model()
    documents = [SysmlDocument(p, model[p]) for p in sorted(model)]
    facts = await toy.tool.facts(documents)
    for written in verdicts_documents(facts, documents, specs_of(facts)):
        model[written.path] = written.text
    documents = [SysmlDocument(p, model[p]) for p in sorted(model) if p.endswith(".sysml")]
    facts = await toy.tool.facts(documents)

    (written,) = views_documents(facts, documents, None)

    assert "unstatedRequirements" not in written.text
    assert "BillingInvoiceNumbersUnique" in view_block(written.text, "requirements")
