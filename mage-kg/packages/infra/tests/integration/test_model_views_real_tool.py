"""The views of a published model, read and rendered by the real OpenSysML tool: the use cases'
answers are what the engine's routes serve, so this holds the fakes' answers to the real ones."""

import re
from collections.abc import AsyncIterator
from dataclasses import replace

import pytest
from mage_core.index.graph import CodeGraph
from mage_core.modelstore import views_projection_pass
from mage_core.specs import SpecOperator, SpecReading, SpecRun, TraceStep
from mage_core.sysml import ModelFacts, SysmlDocument, ViewNotRendered
from mage_core.testing.app import fake_app
from mage_core.testing.sysml import DOCUMENTS
from mage_core.usecases import AppPorts, model_view, model_views
from mage_infra.sysml import OpenSysmlTool
from mage_infra.testing.toy_derivation import (
    BEHAVIOR_TURNS,
    REQUIREMENTS_TURNS,
    SPECIFICATION_TURNS,
    STRUCTURE_TURNS,
    TURNS,
    VERIFICATION_TURNS,
)
from mage_infra.testing.toy_model import the_toys_model
from mage_infra.testing.toy_specs import fill
from mage_modeling.specs import PartSpec, SpecInputs
from mage_modeling.specs.checked import deadline_s, spec_parts
from mage_modeling.stages.verdicts import verdicts_documents
from mage_modeling.views import views_documents

VIEWS = SysmlDocument(
    "Views.sysml",
    "package BookshopViews {\n"
    "    view tree { expose Payments::**; render Views::asTreeDiagram; }\n"
    "    view table { expose Payments::Payments::*; render Views::asElementTable; }\n"
    "}\n",
)


@pytest.fixture
async def published() -> AsyncIterator[tuple[AppPorts, str]]:
    """The ports of a world whose SysML tool is the real one, and a repository with a published
    model of the bookshop and two views."""
    tool = await OpenSysmlTool.start()
    try:
        async with fake_app() as app:
            repository = await app.index()
            index = await app.ports.indexes.get(repository.id)
            assert index is not None
            await app.ports.models.begin_run(repository.id, "run_a", seed=(*DOCUMENTS, VIEWS))
            await app.ports.models.publish(
                repository.id,
                "run_a",
                "views",
                code_version=index.version_label,
            )
            yield replace(app.ports, sysml=tool), repository.id
    finally:
        await tool.close()


async def test_the_real_tool_lists_the_views_of_the_published_model(
    published: tuple[AppPorts, str],
) -> None:
    ports, repository_id = published

    assert await model_views(ports, repository_id) == (
        "BookshopViews::table",
        "BookshopViews::tree",
    )


async def test_the_real_tool_renders_a_view_whose_nodes_carry_their_realizations(
    published: tuple[AppPorts, str],
) -> None:
    ports, repository_id = published

    rendered = await model_view(ports, repository_id, "BookshopViews::tree")

    assert (rendered.view.name, rendered.view.kind) == ("BookshopViews::tree", "tree")
    assert rendered.realizations["Payments::Payments"] == ("services/payments/**",)


async def test_the_real_tool_refuses_a_name_that_is_no_view(
    published: tuple[AppPorts, str],
) -> None:
    ports, repository_id = published

    with pytest.raises(ViewNotRendered):
        await model_view(ports, repository_id, "Payments::Payments")


def _real_tool_toy_specs(facts: ModelFacts) -> SpecInputs:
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
        runs = [SpecRun(module, "holds", None, None, (), {}, 42, 30, 4, 0.5, "")]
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


@pytest.fixture
async def views_tool() -> AsyncIterator[OpenSysmlTool]:
    """One real OpenSysML tool shared across the parametrized stage projection checks."""
    tool = await OpenSysmlTool.start()
    try:
        yield tool
    finally:
        await tool.close()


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
async def test_the_real_tool_lists_and_renders_published_views_projection_across_all_semantic_stages(  # noqa: E501
    views_tool: OpenSysmlTool,
    stage: str,
) -> None:
    tool = views_tool
    async with fake_app() as app:
        repository = await app.index()
        index = await app.ports.indexes.get(repository.id)
        assert index is not None
        model = the_toys_model(_STAGE_TURNS[stage])
        documents = tuple(SysmlDocument(p, t) for p, t in sorted(model.items()))
        facts = await tool.facts(documents)
        specs: SpecInputs | None = (
            _real_tool_toy_specs(facts) if stage in ("specification", "verdicts") else None
        )
        if stage == "verdicts":
            assert specs is not None
            for written in verdicts_documents(facts, documents, specs):
                if written.path.endswith(".sysml"):
                    model[written.path] = written.text
            documents = tuple(SysmlDocument(p, t) for p, t in sorted(model.items()))
            facts = await tool.facts(documents)

        generated = views_documents(facts, documents, specs)
        await app.ports.models.begin_run(
            repository.id, f"run_{stage}", seed=(*documents, *generated)
        )
        await app.ports.models.publish(
            repository.id,
            f"run_{stage}",
            views_projection_pass(stage),
            code_version=index.version_label,
        )
        ports = replace(app.ports, sysml=tool)
        listed = await model_views(ports, repository.id)
        assert listed is not None
        assert "BookshopViews::parts" in listed
        if stage == "verdicts":
            assert "BookshopViews::unstatedRequirements" in listed
        for view_name in listed:
            rendered = await model_view(ports, repository.id, view_name)
            assert rendered.view.nodes or rendered.view.rows, (stage, view_name)
            if view_name == "BookshopViews::parts":
                assert {
                    "Bookshop::Bookshop",
                    "Bookshop::Bookshop::billing",
                    "Bookshop::Bookshop::payments",
                } <= rendered.realizations.keys()
