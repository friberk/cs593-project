"""A name declared twice in one namespace sends the agent back within its piece of work
(mtk-9pu).

OpenSysML only warns of such a name, and MAGE's edit cannot tell the two declarations apart, so a
model that had passed its turn failed later, in the run's `ids` task. The piece of work here runs
in a session of the scripted agent (`mage_infra.testing.acp_agent`) through MAGE's server and its
bridge, run by `SessionRunner` with the settings' defaults, held to the real `OpenSysmlTool` and
MAGE's exact checks on the bytes each submission took, on the toy repository, in a real checkout
of a `SqliteModelStore`."""

from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path

import pytest
from mage_core.agents import TurnRequest
from mage_core.repositories import RepositoryId, RepositoryNotFound
from mage_core.sysml import SysmlDocument
from mage_core.testing.clock import FakeClock
from mage_core.testing.modelstore import NOW
from mage_core.testing.sysml import Ids
from mage_infra.agents.permissions import permit
from mage_infra.agents.piece import RunnerSettings
from mage_infra.agents.runner import SessionRunner, steps_for
from mage_infra.agents.work import WorkRegistry
from mage_infra.modelstore import SqliteModelStore
from mage_infra.sysml import OpenSysmlTool
from mage_infra.testing import agent_script
from mage_infra.testing.acp_harness import served, sessions_of, the_profile, tools_for
from mage_infra.testing.agent_script import Script
from mage_infra.testing.toy_derivation import REVIEW
from mage_infra.testing.toy_repo import ToyIndex
from mage_modeling.checks import CheckInput, exact_checks, render
from mage_modeling.library import MAGE_FILE, MAGE_SYSML
from pydantic import BaseModel

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

REPO = "repo_a"
RUN = "run_1"
TURN = "system/@root/system.before.0"
MODEL = "Bookshop.sysml"

# `Bookshop.sysml` holds the package `Bookshop` (`package-misnamed`)
REPEATED = """\
package Bookshop {
    port def ChargePort { doc /* Takes a charge. */ }
    part def Payments {
        doc /* Takes payment for orders. */
        port charges : ChargePort;
        port charges : ChargePort;
    }
}
"""
RENAMED = REPEATED.replace(
    "        port charges : ChargePort;\n        port charges : ChargePort;\n",
    "        port charges : ChargePort;\n        port refunds : ChargePort;\n",
)
DECLARED_TWICE = "invalid Bookshop.sysml:6: Bookshop::Payments::charges is declared more than once"

SCRIPT: Script = {
    TURN: [
        [
            agent_script.write(MODEL, REPEATED),
            agent_script.submit({"answer": "done"}, expect=DECLARED_TWICE),
            agent_script.write(MODEL, RENAMED),
            agent_script.submit({"answer": "done"}),
        ]
    ],
    f"{TURN}{agent_script.REVIEW_KEY}": [REVIEW],
}
"""The piece writes the repeated name and submits, is answered with the problem, renames the
second port and submits again, and the review objects to nothing."""


class Answer(BaseModel):
    answer: str


def documents_of(folder: Path) -> list[SysmlDocument]:
    return [
        SysmlDocument(path.relative_to(folder).as_posix(), path.read_text())
        for path in sorted(folder.rglob("*.sysml"))
    ]


@pytest.fixture
async def sysml() -> AsyncIterator[OpenSysmlTool]:
    tool = await OpenSysmlTool.start()
    yield tool
    await tool.close()


@pytest.fixture
async def toy(tmp_path: Path, toy_index: ToyIndex) -> TurnRequest:
    """A piece of work of the whole model on the toy repository, in a real checkout of the
    model."""
    repo_root = tmp_path / "repos" / REPO
    repo_root.mkdir(parents=True)

    async def resolve_repo(repository_id: RepositoryId) -> Path:
        if repository_id != REPO:
            raise RepositoryNotFound(repository_id)
        return repo_root

    store = SqliteModelStore(
        repo_dir=resolve_repo,
        work_dir=lambda repository_id: tmp_path / "work" / repository_id,
        clock=FakeClock(NOW),
    )
    await store.begin_run(REPO, RUN, seed=[SysmlDocument(MAGE_FILE, MAGE_SYSML)])
    checkout = (await store.open_turn(REPO, RUN, TURN)).folder
    notes = tmp_path / "notes"
    notes.mkdir()
    return TurnRequest(
        thread_id=f"{RUN}/@root",
        message_id=TURN,
        message="Model the toy bookshop as one system.",
        instructions="You model the toy bookshop.",
        review_rules="- MAGE's exact checks report 0 problems.",
        result_type=Answer,
        checkout=checkout,
        writable=(f"/{MODEL}",),
        repository=toy_index.repository,
        kept=toy_index.kept,
        graph_file=toy_index.graph_file,
        notes_dir=notes,
        notes_file="AGENTS.md",
        notes_read=(),
        run_dir=tmp_path / "run",
    )


@asynccontextmanager
async def a_session_runner(root: Path, played: Script) -> AsyncGenerator[SessionRunner]:
    """A runner over the scripted agent playing `played`, with the settings' defaults and their
    steps; once the block is left, no process of the agent is left (`sessions_of`)."""
    registry, settings = WorkRegistry(), RunnerSettings(review="all")
    profile = replace(the_profile(root, played), review_mode="read-only")
    async with served(registry) as url, sessions_of(root, profile) as sessions:
        tools = tools_for(url)
        steps = steps_for(settings, sessions, registry, tools, permit, profile.review_mode)
        yield SessionRunner(sessions, registry, settings, tools=tools, permits=permit, steps=steps)


async def test_a_repeated_name_is_sent_back_and_the_fixed_model_takes_ids(
    toy: TurnRequest, sysml: OpenSysmlTool, tmp_path: Path
) -> None:
    async def checks(folder: Path) -> str:
        documents = documents_of(folder)
        problems = await sysml.check(documents)
        facts = None if problems else await sysml.facts(documents)
        # no code files to cover: the piece is held to OpenSysML's problems and the docs
        given = CheckInput(
            problems=problems,
            facts=facts,
            kept=toy.kept,
            code=frozenset(),
            ids_before={},
            part=None,
            own_agent_pieces=frozenset(),
            model_files=frozenset(document.path for document in documents),
        )
        return render(exact_checks(given))

    async with a_session_runner(tmp_path, SCRIPT) as runner:
        result = await runner.run_turn(toy, exact_checks=checks)

    assert result.ending == "satisfied"
    assert (toy.checkout / MODEL).read_text() == RENAMED
    documents = documents_of(toy.checkout)
    identified = await sysml.add_ids(documents, project_id=REPO, new_id=Ids())
    assert await sysml.check(identified) == ()
