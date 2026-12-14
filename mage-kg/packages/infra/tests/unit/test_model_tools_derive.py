"""`derive` and `cancel` of the model tools over a `fake_app` world, called as the server calls
them, two at once: nothing is ever kept waiting behind a derivation by the tool."""

import asyncio
from collections.abc import AsyncGenerator

import pytest
from mage_core import usecases
from mage_core.modelstore import INCREMENTAL_MIN_WORKFLOW_REVISION, CheckpointMetadata
from mage_core.repositories import Repository
from mage_core.runs import DECLARED_STEPS, DeriveRequest, Run
from mage_core.testing.app import FakeApp, fake_app
from mage_core.testing.derive import Derivations, define_derivation
from mage_core.testing.drift import FakeDriftCheck
from mage_core.testing.sysml import DOCUMENTS
from mage_infra.mcp.model_tools import (
    DeriveArguments,
    RepositoryArguments,
    RunArguments,
    model_tools,
)
from mage_infra.mcp.tools import Caller

CALLER = Caller("model", None)


@pytest.fixture
async def world() -> AsyncGenerator[FakeApp]:
    async with fake_app() as running:
        yield running


async def derive(world: FakeApp, repository: Repository) -> str:
    (tool,) = [t for t in model_tools(lambda: world.ports) if t.name == "derive"]
    answer = await tool.handler(CALLER, RepositoryArguments(repository=repository.id))
    assert isinstance(answer, str)
    return answer


async def cancel(world: FakeApp, run: Run) -> str:
    (tool,) = [t for t in model_tools(lambda: world.ports) if t.name == "cancel"]
    answer = await tool.handler(CALLER, RunArguments(run=run.id))
    assert isinstance(answer, str)
    return answer


async def test_two_derives_at_once_start_one_run_and_the_other_names_it(world: FakeApp) -> None:
    repository = await world.index()
    await define_derivation(world, Derivations())

    answers = await asyncio.gather(derive(world, repository), derive(world, repository))

    (run,) = await usecases.list_runs(world.ports)
    started = [a for a in answers if a.startswith("Started run")]
    named = [a for a in answers if "is running" in a]
    assert len(started) == 1
    assert len(named) == 1
    assert run.id in started[0]
    assert run.id in named[0]
    assert world.ports.derive_waiting == {}


async def test_cancelling_after_two_derives_at_once_starts_no_other_run(world: FakeApp) -> None:
    repository = await world.index()
    await define_derivation(world, Derivations())
    await asyncio.gather(derive(world, repository), derive(world, repository))
    (run,) = await usecases.list_runs(world.ports)

    answer = await cancel(world, run)

    assert answer == f"Run {run.id} is cancelled."
    assert [r.id for r in await usecases.list_runs(world.ports)] == [run.id]


async def test_cancel_names_the_run_that_a_waiting_request_started(world: FakeApp) -> None:
    """A request made through the engine's API waits behind a run; cancelling that run starts it."""
    repository = await world.index()
    await define_derivation(world, Derivations())
    first = await usecases.start_derive(world.ports, repository.id)
    await usecases.start_derive(world.ports, repository.id)  # kept waiting by the API's use case
    assert world.ports.derive_waiting == {repository.id: DeriveRequest()}

    answer = await cancel(world, first)

    (started,) = [r for r in await usecases.list_runs(world.ports) if r.id != first.id]
    assert answer.startswith(f"Run {first.id} is cancelled.")
    assert f"Run {started.id} started in its place" in answer


async def test_derive_accepts_until_and_no_resume_options_and_names_active_target(
    world: FakeApp,
) -> None:
    repository = await world.index()
    await define_derivation(world, Derivations())
    (tool,) = [t for t in model_tools(lambda: world.ports) if t.name == "derive"]

    started = await tool.handler(
        CALLER,
        DeriveArguments(
            repository=repository.id,
            until="structure",
            include_views=False,
            no_resume=True,
            no_cache=True,
        ),
    )
    (active,) = await usecases.list_runs(world.ports)
    assert active.request == DeriveRequest(
        until="structure", include_views=False, no_resume=True, no_cache=True
    )
    assert [step.name for step in active.steps] == ["system", "structure"]
    assert isinstance(started, str)
    assert active.id in started

    busy = await tool.handler(CALLER, DeriveArguments(repository=repository.id, until="verdicts"))
    assert isinstance(busy, str)
    assert "is running" in busy
    assert "until structure" in busy
    assert world.ports.derive_waiting == {}


async def test_derive_drifted_returns_clean_no_drift_message_and_forwards_parts(
    world: FakeApp,
) -> None:
    repository = await world.index()
    index = await world.ports.indexes.get(repository.id)
    assert index is not None
    semantic = tuple(step for step in DECLARED_STEPS["derive"] if step != "views")
    checkpoint = CheckpointMetadata(
        last_semantic_stage=semantic[-1],
        completed_stages=semantic,
        code_version=index.version_label,
        digests_sha256="d" * 64,
        graph_sha256="g" * 64,
        workflow_revision=INCREMENTAL_MIN_WORKFLOW_REVISION,
        effective_policies={"review": "behavior-specification"},
    )
    await world.ports.models.begin_run(repository.id, "run_base", seed=DOCUMENTS)
    await world.ports.models.publish(
        repository.id,
        "run_base",
        "verdicts",
        code_version=index.version_label,
        checkpoint=checkpoint,
    )
    drift_check = world.ports.drift_check
    assert isinstance(drift_check, FakeDriftCheck)
    drift_check.drifted_parts = ()
    drift_check.requires_full = False

    (tool,) = [t for t in model_tools(lambda: world.ports) if t.name == "derive"]
    no_drift = await tool.handler(
        CALLER, DeriveArguments(repository=repository.id, scope="drifted")
    )
    assert isinstance(no_drift, str)
    assert "no drifted" in no_drift.lower()
    assert await usecases.list_runs(world.ports) == []

    await define_derivation(world, Derivations())
    started = await tool.handler(
        CALLER,
        DeriveArguments(repository=repository.id, scope="drifted", parts=["Payments::Payments"]),
    )
    assert isinstance(started, str)
    (active,) = await usecases.list_runs(world.ports)
    assert active.request == DeriveRequest(scope="drifted", parts=("Payments::Payments",))
    assert active.id in started
