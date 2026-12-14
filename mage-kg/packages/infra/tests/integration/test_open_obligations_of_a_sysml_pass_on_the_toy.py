"""A SysML pass's piece of work left with what its stage may leave open (`mtk-dq6.55`): a piece
of the toy's, in a session of the scripted agent (`mage_infra.testing.acp_agent`) through MAGE's
server and its bridge, run by `SessionRunner` with the settings' defaults, held to the exact checks
over the real OpenSysML on the bytes each submission took, its statement written as the flow's
`_open_obligations` writes it (`owed.record_text` beside the part's file) and dropped by the
checks as the flow's `_turn_checks` drops it (`owed.stated_places`).

- Verification: Billing's case cites no observation of its tests (`case-unobserved`).
- Behavior: Gateway's `HandleCharge` leaves one exit of `charge` unanswered (`exit-unanswered`),
  the code's ways read as the runner reads them (`ways_of_parts`).

A piece left with anything else as well is stuck, and nothing is stated open
(`test_work.py`)."""

from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
from mage_core.agents import Opened, TurnRequest
from mage_core.sysml import SysmlDocument
from mage_infra.agents.permissions import permit
from mage_infra.agents.piece import RunnerSettings
from mage_infra.agents.runner import SessionRunner, steps_for
from mage_infra.agents.work import STOPPED, WorkRegistry
from mage_infra.fs.reading import FsFileReader
from mage_infra.sysml import OpenSysmlTool
from mage_infra.testing import agent_script
from mage_infra.testing.acp_harness import served, sessions_of, the_profile, tools_for
from mage_infra.testing.agent_script import Script
from mage_infra.testing.toy_derivation import (
    BEHAVIOR_TURNS,
    STRUCTURE_TURNS,
    VERIFICATION_TURNS,
    ToyTurn,
)
from mage_infra.testing.toy_model import held_in, the_toys_model
from mage_infra.testing.toy_repo import ToyIndex
from mage_infra.testing.toy_spec_runs import Graph, turn_part
from mage_modeling.checks import CheckInput, exact_checks
from mage_modeling.derivation.part_graph import ways_of_parts
from mage_modeling.owed import (
    RECORD_SUFFIX,
    owed_codes,
    record_obligations,
    record_path,
    record_text,
    stated_places,
)
from mage_modeling.owed_ways import holds_ways
from mage_modeling.problems import Problem, render
from mage_modeling.stages import STAGES

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")


@dataclass(frozen=True)
class Case:
    """One turn of a SysML pass of the toy's, and how its agent leaves its file."""

    stage: str
    definition: str  # the part's definition
    part_path: str
    file: str  # the file the turn writes
    turns: tuple[ToyTurn, ...]  # what the model holds before the turn
    owing: Callable[[str], str]  # the file, left owing only what the stage may leave open
    broken: Callable[[str], str]  # the file, left with an OpenSysML error too
    code: str  # what the owing file is left with
    result: dict[str, object]

    @property
    def turn(self) -> str:
        return f"{self.stage}/{self.part_path}/{self.stage}.after.0"


def _without(*texts: str) -> Callable[[str], str]:
    def cut(file: str) -> str:
        lines = file.splitlines(keepends=True)
        return "".join(line for line in lines if not any(t in line for t in texts))

    return cut


VERIFICATION = Case(
    "verification",
    "Billing::Billing",
    "Bookshop/Billing",
    "Bookshop/BillingVerification.sysml",
    STRUCTURE_TURNS + BEHAVIOR_TURNS + VERIFICATION_TURNS,
    _without("@Mage::Source"),
    lambda f: _without("@Mage::Source")(f).replace(
        "subject billing : Billing::Billing;", "subject billing : ;"
    ),
    "case-unobserved BillingVerification::InvoiceNumbering: ",
    {"summary": "Billing's case."},
)
BEHAVIOR = Case(
    "behavior",
    "Gateway::Gateway",
    "Bookshop/Payments/Gateway",
    "Bookshop/Payments/Gateway.sysml",
    STRUCTURE_TURNS + BEHAVIOR_TURNS,
    _without("line = 31;"),
    lambda f: _without("line = 31;")(f).replace(
        "attribute ok : ScalarValues::Boolean;", "attribute ok : ;"
    ),
    "exit-unanswered Gateway::HandleCharge: ",
    {"summary": "Gateway's behavior.", "again": [], "requests": [], "declined": []},
)


class Toy:
    """The toy's model as the passes before the case's turn leave it, on a checkout, with the
    exact checks of the turn and code's statement of what it leaves open."""

    def __init__(self, case: Case, graph: Graph, checkout: Path) -> None:
        self.case = case
        self.graph = graph
        self.checkout = checkout

    def documents(self, folder: Path | None = None) -> list[SysmlDocument]:
        """The files of `folder`, the checkout when none is given."""
        folder = folder or self.checkout
        return [
            SysmlDocument(f.relative_to(folder).as_posix(), f.read_text(encoding="utf-8"))
            for f in sorted(folder.rglob("*"))
            if f.is_file()
        ]

    async def problems(self, folder: Path | None = None) -> tuple[Problem, ...]:
        files = self.documents(folder)
        documents = [d for d in files if d.path.endswith(".sysml")]
        tool = await OpenSysmlTool.start()
        try:
            errors = await tool.check(documents)
            facts = None if errors else await tool.facts(documents)
        finally:
            await tool.close()
        held = held_in(self.case.stage)
        reach, texts = (
            (None, None) if facts is None else await self.graph.case_inputs(facts, documents, held)
        )
        ways = (
            await ways_of_parts(
                self.graph.files,
                FsFileReader(),
                facts,
                self.graph.frozen,
                str(self.graph.repository),
                (self.case.definition,),
            )
            if facts is not None and holds_ways(held)
            else None
        )
        return exact_checks(
            CheckInput(
                problems=errors,
                facts=facts,
                kept=self.graph.frozen.kept,
                code=self.graph.frozen.code,
                ids_before={},
                part=self.case.definition,
                own_agent_pieces=frozenset(),
                model_files=frozenset(d.path for d in documents),
                tests=self.graph.frozen.tests,
                held=held,
                test_reach=reach,
                texts=texts,
                documents=tuple(documents),
                ways=ways,
                stated_open=stated_places(
                    (d.path, d.text) for d in files if d.path.endswith(RECORD_SUFFIX)
                ),
                graph=await self.graph.files.code_graph(self.graph.frozen),
            )
        )

    async def submitted(self, folder: Path) -> str:
        """The checks of a submission, on the folder of the bytes a session's work took."""
        return render(await self.problems(folder))

    async def open_obligations(self, checkout: Path, not_kept: tuple[str, ...] = ()) -> Opened:
        """As the flow's `_open_obligations` states what a turn with no Fill left open."""
        assert checkout == self.checkout
        assert not not_kept
        owed = await self.problems()
        codes = owed_codes(self.case.stage)
        lines = tuple(f"{p.code} {p.where}: {p.message}" for p in owed)
        if any(p.code not in codes for p in owed):
            blocking = zip(owed, lines, strict=True)
            return Opened((), False, tuple(line for p, line in blocking if p.code not in codes))
        path = record_path(self.case.part_path, self.case.turn.rsplit("/", 1)[-1])
        (checkout / path).write_text(record_text(self.case.stage, owed), encoding="utf-8")
        return Opened(lines, not await self.problems())


@pytest.fixture(params=[VERIFICATION, BEHAVIOR], ids=["verification", "behavior"])
async def toy(request: pytest.FixtureRequest, toy_index: ToyIndex, tmp_path: Path) -> Toy:
    case: Case = request.param
    checkout = tmp_path / "checkout"
    for path, text in the_toys_model(case.turns).items():
        (checkout / path).parent.mkdir(parents=True, exist_ok=True)
        (checkout / path).write_text(text, encoding="utf-8")
    return Toy(case, Graph.of(toy_index, tmp_path / "run"), checkout)


async def a_turn(toy: Toy, tmp_path: Path) -> TurnRequest:
    case = toy.case
    stage = STAGES[case.stage].after
    assert stage is not None
    tool = await OpenSysmlTool.start()
    try:
        facts = await tool.facts([d for d in toy.documents() if d.path.endswith(".sysml")])
    finally:
        await tool.close()
    part = turn_part(case.definition, facts)
    return TurnRequest(
        thread_id=f"run_toy/{case.stage}/{case.part_path}",
        message_id=case.turn,
        message="Play the turn.",
        instructions=stage.instructions,
        review_rules=stage.rubric,
        result_type=stage.result_type,
        checkout=toy.checkout,
        writable=stage.writable(part),
        repository=toy.graph.repository,
        kept=toy.graph.frozen.kept,
        graph_file=toy.graph.frozen.graph_file,
        notes_dir=tmp_path / "memory",
        notes_file=f"{case.part_path}.md",
        notes_read=(),
        run_dir=tmp_path / "run_dir",
        stage=case.stage,
        open_obligations=toy.open_obligations,
        openable=owed_codes(case.stage),
    )


@asynccontextmanager
async def a_session_runner(root: Path, played: Script) -> AsyncGenerator[SessionRunner]:
    """A runner over the scripted agent playing `played`, which records its calls in `root`, with
    the settings' defaults and their steps; once the block is left, no process of the agent is
    left (`sessions_of`)."""
    registry, settings = WorkRegistry(), RunnerSettings(review="all")
    profile = replace(the_profile(root, played), review_mode="read-only")
    async with served(registry) as url, sessions_of(root, profile) as sessions:
        tools = tools_for(url)
        steps = steps_for(settings, sessions, registry, tools, permit, profile.review_mode)
        yield SessionRunner(sessions, registry, settings, tools=tools, permits=permit, steps=steps)


def owing(case: Case, file: str) -> Script:
    """The piece writes `file` and submits its result twice: MAGE answers the first with what it
    owes, and the second, owing the same, with no further repair."""
    result = case.result
    return {
        case.turn: [
            [
                agent_script.write(case.file, file),
                agent_script.submit(result, expect=case.code.split(" ", 1)[0]),
                agent_script.submit(result, expect=STOPPED),
            ]
        ]
    }


async def test_a_piece_left_only_owing_what_its_stage_may_leave_open_is_published_with_its_record(
    toy: Toy, tmp_path: Path
) -> None:
    case = toy.case
    file = case.owing((toy.checkout / case.file).read_text(encoding="utf-8"))
    request = await a_turn(toy, tmp_path)

    async with a_session_runner(tmp_path, owing(case, file)) as runner:
        result = await runner.run_turn(request, exact_checks=toy.submitted)

    assert result.ending == "unsatisfied"
    assert (toy.checkout / case.file).read_text(encoding="utf-8") == file  # it is published
    record = toy.checkout / record_path(case.part_path, case.turn.rsplit("/", 1)[-1])
    [stated] = record_obligations([(str(record.relative_to(toy.checkout)), record.read_text())])
    assert stated.startswith(case.code)
    assert await toy.problems() == ()
