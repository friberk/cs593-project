"""Computed views are queries the real OpenSysML accepts and renders."""

import re
from collections.abc import AsyncIterator
from dataclasses import replace

import pytest
from mage_core.index.graph import CodeGraph
from mage_core.runs import DeriveRequest
from mage_core.specs import SpecOperator, SpecReading, SpecRun, TraceStep
from mage_core.sysml import ModelFacts, RenderedView, SysmlDocument, ViewNotRendered
from mage_core.testing.sysml import STEP_6_VIEWS, step_5
from mage_infra.sysml import OpenSysmlTool
from mage_infra.testing.toy_derivation import (
    BEHAVIOR_TURNS,
    REQUIREMENTS_TURNS,
    SPECIFICATION_TURNS,
    STRUCTURE_TURNS,
    TURNS,
    VERIFICATION_TURNS,
)
from mage_infra.testing.toy_model import held_in, the_toys_finished_model, the_toys_model
from mage_infra.testing.toy_specs import fill
from mage_modeling.checks import CheckInput, exact_checks
from mage_modeling.derivation.plan import Plan
from mage_modeling.library import MAGE_FILE, MAGE_SYSML
from mage_modeling.recipe import Pass
from mage_modeling.specs import PartSpec, SpecInputs
from mage_modeling.specs.checked import deadline_s, spec_parts
from mage_modeling.stages import RECIPE, STAGES
from mage_modeling.stages.verdicts import verdicts_documents
from mage_modeling.views import views_documents

VIEWS_HELD = held_in("views")
"""The duties the checks of the views pass hold, the one pass after which a model has views."""

STRUCTURE_AND_VIEWS_HELD = held_in("structure") | {"views"}
"""The duties a model as the structure pass leaves it holds, with the views written over it: it
owes nothing of the passes between (no action, case, requirement or cited document)."""

TOY_TESTS = frozenset({"tests/test_billing.py", "tests/test_payments.py"})
"""The toy's test files, which a requirement may be quoted from."""


@pytest.fixture
async def tool() -> AsyncIterator[OpenSysmlTool]:
    tool = await OpenSysmlTool.start()
    try:
        yield tool
    finally:
        await tool.close()


@pytest.mark.parametrize("behavior", [False, True], ids=["structure", "behavior"])
async def test_every_generated_toy_view_is_valid_and_renders_content(
    tool: OpenSysmlTool, *, behavior: bool
) -> None:
    # with behavior: the model as every agent pass leaves it, since the views pass, whose duties
    # the checks below hold, comes after the requirements pass that gives each way in a use case
    files = the_toys_finished_model() if behavior else the_toys_model()
    documents = tuple(SysmlDocument(p, s) for p, s in sorted(files.items()))
    generated = views_documents(await tool.facts(documents), documents)
    assert len(generated) == 1
    assert generated[0].path == "Bookshop/Views.sysml"
    combined = (*documents, *generated)
    assert await tool.check(combined) == ()
    facts = await tool.facts(combined)
    assert views_documents(facts, tuple(reversed(combined))) == generated
    views = {e.qualified_name for e in facts.elements if e.kind == "view"}
    assert {"BookshopViews::parts", "BookshopViews::context", "BookshopViews::interfaces"} <= views
    if behavior:
        assert "BookshopViews::actionsBilling" in views
    rendered = {name: await tool.render(combined, name) for name in sorted(views)}
    assert all(r.nodes or r.rows for r in rendered.values())
    parts = rendered["BookshopViews::parts"]
    assert parts.kind == "tree"
    assert {n.kind for n in parts.nodes} <= {"part", "part def"}
    assert "Payments::Payments::gateway" in {n.qualified_name for n in parts.nodes}
    if behavior:
        actions = rendered["BookshopViews::actionsBilling"]
        assert actions.kind == "action"
        assert actions.edges
    assert (
        exact_checks(
            CheckInput(
                problems=(),
                facts=facts,
                kept=frozenset(
                    {
                        "services/billing.py",
                        "services/payments/__init__.py",
                        "services/payments/api.py",
                        "services/payments/currency.py",
                        "services/payments/refunds.py",
                        "services/payments/gateway/__init__.py",
                        "services/payments/gateway/client.py",
                        "services/payments/gateway/errors.py",
                        "services/payments/gateway/retry.py",
                        *TOY_TESTS,
                        "docs/requirements.md",
                        "README.md",
                        "AGENTS.md",
                    }
                ),
                code=frozenset(),
                tests=TOY_TESTS,
                ids_before={},
                part=None,
                own_agent_pieces=frozenset(),
                model_files=frozenset(d.path for d in combined),
                rendered=rendered,
                held=VIEWS_HELD if behavior else STRUCTURE_AND_VIEWS_HELD,
            )
        )
        == ()
    )


CASES = """\
package Shop {
    part def Shop { doc /* The shop. */ part payments : Payments; satisfy safe by payments; }
    part def Payments { doc /* Charges orders. */ attribute charges : ScalarValues::Integer; }
    requirement def Safe {
        doc /* An order is charged at most once. */
        subject p : Payments;
        require constraint { p.charges <= 1 }
    }
    requirement safe : Safe;
    verification def ChargeTwiceIsRefused {
        doc /* A duplicate charge is refused. */
        subject payments : Payments;
        objective { verify safe; }
    }
    use case def Pay {
        doc /* The customer pays. */
        subject shop : Shop;
        objective { doc /* The order is paid. */ }
    }
}
"""


async def test_requirements_and_cases_render_only_when_present(tool: OpenSysmlTool) -> None:
    documents = (SysmlDocument("Shop.sysml", CASES),)
    facts = await tool.facts(documents)
    assert facts.satisfactions
    assert any(c.verifies == ("Shop::Safe",) for c in facts.cases)
    combined = (*documents, *views_documents(facts, documents))
    assert await tool.check(combined) == ()
    facts = await tool.facts(combined)
    views = {e.qualified_name for e in facts.elements if e.kind == "view"}
    assert "ShopViews::interfaces" not in views
    assert not {"ShopViews::satisfaction", "ShopViews::verification"} & views
    assert {"ShopViews::requirements", "ShopViews::useCases"} <= views
    requirements = await tool.render(combined, "ShopViews::requirements")
    assert requirements.kind == "table"
    assert any("Shop::Safe" in cell for row in requirements.rows for cell in row)
    cases = await tool.render(combined, "ShopViews::useCases")
    assert cases.kind == "case"
    assert any(n.qualified_name == "Shop::Pay" for n in cases.nodes)
    rendered = {name: await tool.render(combined, name) for name in sorted(views)}
    problems = exact_checks(
        CheckInput(
            problems=(),
            facts=facts,
            kept=frozenset(),
            code=frozenset(),
            ids_before={},
            part=None,
            own_agent_pieces=frozenset(),
            model_files=frozenset(d.path for d in combined),
            rendered=rendered,
            held=VIEWS_HELD,
        )
    )
    # this small model keeps its requirement and cases in the system's own file, which step 5's
    # rules refuse; the test is of the views, so it holds the views' and the libraries' codes
    of_views = {"view-unrendered", "view-empty", "library-not-allowed", "invalid"}
    assert [problem for problem in problems if problem.code in of_views] == []


async def test_real_empty_and_refused_renderings_reach_the_view_checks(tool: OpenSysmlTool) -> None:
    documents = (
        SysmlDocument(
            "Shop.sysml",
            # the system's file holds `Shop` and `ShopContext` alone (`package-misnamed`)
            "package Shop { part def Shop { doc /* Sells. */ } }\npackage ShopContext {}\n",
        ),
        SysmlDocument(
            "Shop/Views.sysml",
            """\
package ShopViews {
    view empty { expose ShopContext::*; render Views::asTreeDiagram; }
    view refused { expose Shop::Shop; render Views::asTextualNotation; }
}
""",
        ),
    )
    facts = await tool.facts(documents)
    empty = await tool.render(documents, "ShopViews::empty")
    assert not empty.nodes
    assert not empty.rows
    assert empty.notices
    with pytest.raises(ViewNotRendered) as refused:
        await tool.render(documents, "ShopViews::refused")
    rendered: dict[str, RenderedView | str] = {
        "ShopViews::empty": empty,
        "ShopViews::refused": refused.value.reason,
    }
    found = exact_checks(
        CheckInput(
            problems=(),
            facts=facts,
            kept=frozenset(),
            code=frozenset(),
            ids_before={},
            part=None,
            own_agent_pieces=frozenset(),
            model_files=frozenset(d.path for d in documents),
            rendered=rendered,
            held=VIEWS_HELD,
        )
    )
    assert [(p.code, p.where) for p in found] == [
        ("view-empty", "ShopViews::empty"),
        ("view-unrendered", "ShopViews::refused"),
    ]
    assert refused.value.reason in found[1].message


async def test_parts_with_the_same_name_get_distinct_renderable_views(tool: OpenSysmlTool) -> None:
    documents = (
        SysmlDocument(
            "Shop.sysml",
            """\
package Shop {
    part def Shop { doc /* Sells. */ part one : A::Worker; part two : B::Worker; }
}
""",
        ),
        SysmlDocument(
            "Shop/A.sysml",
            """\
package A {
    port def Api { doc /* Requests. */ }
    part def Worker { doc /* Works. */ port api : Api; }
}
""",
        ),
        SysmlDocument(
            "Shop/B.sysml",
            """\
package B {
    port def Api { doc /* Requests. */ }
    part def Worker { doc /* Works. */ port api : Api; }
}
""",
        ),
    )
    generated = views_documents(await tool.facts(documents), documents)
    combined = (*documents, *generated)
    assert await tool.check(combined) == ()
    for name, definition in (("insideA_Worker", "A::Worker"), ("insideB_Worker", "B::Worker")):
        rendered = await tool.render(combined, f"ShopViews::{name}")
        assert any(n.qualified_name == definition for n in rendered.nodes)


async def test_every_view_of_the_toys_finished_model_renders_with_content(
    tool: OpenSysmlTool,
) -> None:
    """The views pass over the model the toy's agent passes leave: the views of the requirements
    and the use cases are there and draw something, and the generator, run again over the model
    that holds its views, writes the same bytes."""
    documents = tuple(SysmlDocument(p, s) for p, s in sorted(the_toys_finished_model().items()))
    generated = views_documents(await tool.facts(documents), documents)
    combined = (*documents, *generated)
    assert await tool.check(combined) == ()
    facts = await tool.facts(combined)
    views = sorted(e.qualified_name for e in facts.elements if e.kind == "view")

    assert {"BookshopViews::requirements", "BookshopViews::useCases"} <= set(views)
    for view in views:
        rendered = await tool.render(combined, view)
        assert rendered.nodes or rendered.rows, view
    assert views_documents(facts, combined) == generated


async def test_the_contracts_copy_of_the_generated_views_is_what_the_generator_writes(
    tool: OpenSysmlTool,
) -> None:
    model = [document for document in step_5() if document.path != "Bookshop/Views.sysml"]

    generated = views_documents(await tool.facts(model), model)

    assert generated == (SysmlDocument("Bookshop/Views.sysml", STEP_6_VIEWS),)


MARKED = """\
package Shop {
    part def Shop { doc /* The shop. */ part payments : Payments; }
    part def Payments { doc /* Charges orders. */ attribute charges : ScalarValues::Integer; }
    requirement def Stated {
        doc /* An order is charged at most once. */
        subject p : Payments;
        require constraint { p.charges <= 1 }
    }
    requirement def Unstated {
        doc /* A refund follows a charge. */
        @Mage::Property { module = "Billing"; operator = "Once"; unstated = "No document."; }
        subject p : Payments;
        require constraint { p.charges >= 0 }
    }
    requirement stated : Stated;
    requirement unstated : Unstated;
}
"""


def _cells(view: RenderedView) -> set[str]:
    return {cell for row in view.rows for cell in row}


async def test_the_stated_and_the_unstated_requirements_render_apart(tool: OpenSysmlTool) -> None:
    documents = (SysmlDocument(MAGE_FILE, MAGE_SYSML), SysmlDocument("Shop.sysml", MARKED))
    facts = await tool.facts(documents)
    operator = SpecOperator("Once", 0, 1, frozenset(), frozenset(), frozenset())
    reading = SpecReading("Billing", (), (), (), (operator,))
    part = PartSpec("Shop::Payments", "Billing", (), reading, (), ())
    specs = SpecInputs((part,), CodeGraph((), ()), {}, {})

    combined = (*documents, *views_documents(facts, documents, specs))

    assert await tool.check(combined) == ()
    stated = await tool.render(combined, "ShopViews::requirements")
    unstated = await tool.render(combined, "ShopViews::unstatedRequirements")
    assert any("Shop::Stated" in cell for cell in _cells(stated))
    assert not any("Shop::Unstated" in cell for cell in _cells(stated))
    assert any("Shop::Unstated" in cell for cell in _cells(unstated))
    assert not any("Shop::Stated" in cell for cell in _cells(unstated))


_ALL_TOY_KEPT = frozenset(
    {
        "services/billing.py",
        "services/payments/__init__.py",
        "services/payments/api.py",
        "services/payments/currency.py",
        "services/payments/refunds.py",
        "services/payments/gateway/__init__.py",
        "services/payments/gateway/client.py",
        "services/payments/gateway/errors.py",
        "services/payments/gateway/retry.py",
        *TOY_TESTS,
        "docs/requirements.md",
        "README.md",
        "AGENTS.md",
    }
)


def _toy_specs(facts: ModelFacts) -> SpecInputs:
    parts_cfg = (
        ("Billing", "Bookshop/Billing", fill("Billing"), None),
        ("Checkout", "Bookshop/Payments", fill("Checkout"), None),
        (
            "Gateway",
            "Bookshop/Payments/Gateway",
            fill("Gateway"),
            ("lostReply", "AtMostOneTakePerRequest"),
        ),
        ("Payments", "Bookshop/Payments", "---- MODULE PaymentsFill ----\n====\n", None),
        ("Bookshop", "Bookshop", fill("Bookshop"), None),
    )
    built: list[PartSpec] = []
    for module, folder, text, broken in parts_cfg:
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
        trace = (
            (
                TraceStep("Initial predicate", {"ledger": "<<0>>"}),
                TraceStep("HandleCharge_take", {}),
            )
            if broken
            else ()
        )
        runs = [
            SpecRun(module, "holds", None, None, (), {}, 42, 30, 4, 0.5, ""),
        ]
        if broken is not None:
            runs.append(
                SpecRun(
                    f"{module}_{broken[0]}",
                    "violated",
                    broken[1],
                    "invariant",
                    trace,
                    {},
                    42,
                    30,
                    4,
                    0.5,
                    "",
                )
            )
        ((part, _, _),) = spec_parts(files, facts)
        spec = PartSpec(part, module, files, reading, (), tuple(runs))
        built.append(replace(spec, deadlines={r.config: deadline_s(spec, r.config) for r in runs}))
    return SpecInputs(tuple(built), CodeGraph((), ()), {}, {})


_STAGE_TURNS = {
    "system": TURNS[:1],
    "structure": STRUCTURE_TURNS,
    "behavior": STRUCTURE_TURNS + BEHAVIOR_TURNS,
    "verification": STRUCTURE_TURNS + BEHAVIOR_TURNS + VERIFICATION_TURNS,
    "requirements": (STRUCTURE_TURNS + BEHAVIOR_TURNS + VERIFICATION_TURNS + REQUIREMENTS_TURNS),
    "specification": (
        STRUCTURE_TURNS
        + BEHAVIOR_TURNS
        + VERIFICATION_TURNS
        + REQUIREMENTS_TURNS
        + SPECIFICATION_TURNS
    ),
    "verdicts": (
        STRUCTURE_TURNS
        + BEHAVIOR_TURNS
        + VERIFICATION_TURNS
        + REQUIREMENTS_TURNS
        + SPECIFICATION_TURNS
    ),
}


@pytest.mark.parametrize(
    "stage",
    [
        "system",
        "structure",
        "behavior",
        "verification",
        "requirements",
        "specification",
        "verdicts",
    ],
)
async def test_real_opensysml_renders_views_projection_after_every_semantic_stage(
    tool: OpenSysmlTool, stage: str
) -> None:
    model = the_toys_model(_STAGE_TURNS[stage])
    documents = tuple(SysmlDocument(path, text) for path, text in sorted(model.items()))
    facts = await tool.facts(documents)
    specs: SpecInputs | None = _toy_specs(facts) if stage in ("specification", "verdicts") else None
    if stage == "verdicts":
        assert specs is not None
        for written in verdicts_documents(facts, documents, specs):
            if written.path.endswith(".sysml"):
                model[written.path] = written.text
        documents = tuple(SysmlDocument(path, text) for path, text in sorted(model.items()))
        facts = await tool.facts(documents)

    generated = views_documents(facts, documents, specs)
    assert len(generated) == 1
    assert generated[0].path == "Bookshop/Views.sysml"

    combined = (*documents, *generated)
    assert await tool.check(combined) == ()
    combined_facts = await tool.facts(combined)
    assert views_documents(combined_facts, tuple(reversed(combined)), specs) == generated

    views = sorted(e.qualified_name for e in combined_facts.elements if e.kind == "view")
    assert "BookshopViews::parts" in views
    if stage == "verdicts":
        assert "BookshopViews::unstatedRequirements" in views
        assert "Bookshop/Specifications.sysml" in {d.path for d in combined}

    rendered = {view: await tool.render(combined, view) for view in views}
    assert all(r.nodes or r.rows for r in rendered.values())

    plan = Plan(STAGES, RECIPE).for_request(DeriveRequest(until=stage, include_views=True))
    held = plan.held(Pass(f"views@{stage}", ("views",), "root"))
    problems = exact_checks(
        CheckInput(
            problems=(),
            facts=combined_facts,
            kept=_ALL_TOY_KEPT,
            code=frozenset(),
            tests=TOY_TESTS,
            ids_before={},
            part=None,
            own_agent_pieces=frozenset(),
            model_files=frozenset(d.path for d in combined),
            rendered=rendered,
            held=held,
            specifications=specs,
        )
    )
    model_problems = [
        p
        for p in problems
        if not re.search(r"\.tla(:\d+)?$", p.where)
        and (not p.code.startswith("spec-") or p.code == "spec-missing")
    ]
    assert model_problems == []
