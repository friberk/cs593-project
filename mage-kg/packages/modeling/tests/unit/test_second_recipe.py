"""The runner with a second, made-up recipe: the proof that the order of the steps is not wired
in (spec section 9.1b). `alpha` has a turn before the pieces, and cuts; `omega` has only a turn
after them, and needs what `alpha` gives.
"""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from mage_core.agents import TurnRequest, TurnResult, Usage
from mage_core.jobs import JobDefinition
from mage_core.recorder import RunRecorder
from mage_core.repositories import Repository
from mage_core.runs import Run, RunStatus, RunStep, StepStatus
from mage_core.testing.agents import FakeAgentRunner, ScriptedTurn
from mage_core.testing.clock import FakeClock
from mage_core.testing.disk import FakeDisk
from mage_core.testing.events import FakeEventFeed, FakeRunEventLog
from mage_core.testing.ids import FakeIds
from mage_core.testing.index.excerpt import FakeFileReader
from mage_core.testing.jobs import FakeJobRunner
from mage_core.testing.modelstore import FakeModelStore
from mage_core.testing.repositories import FakeRepositoryStore
from mage_core.testing.runfiles import FakeRunFiles
from mage_core.testing.runs import FakeRunStore
from mage_core.testing.specs import FakeSpecChecker
from mage_core.testing.sysml import FakeSysmlTool
from mage_modeling import derivation
from mage_modeling.derivation.names import ROOT_FLOW
from mage_modeling.derivation.run import DerivePorts, derive_flows
from mage_modeling.evidence import PIECES_TITLE
from mage_modeling.recipe import EvidenceKind, PartRef, Pass, Recipe, Stage, Turn, TurnFacts
from pydantic import BaseModel

T0 = datetime(2026, 11, 17, 9, 0, tzinfo=UTC)
REPO = "repo_a"
RUN = "run_1"

ROOT = """\
package Root {
    part def Root {
        doc /* The whole of the made-up system. */
        part leaf : Leaf::Leaf;
    }
}
"""

LEAF = """\
package Leaf {
    part def Leaf {
        doc /* The one piece of the made-up system. */
    }
}
"""


class Done(BaseModel):
    summary: str


class MadeUp:
    """The two made-up stages, and what each turn was told."""

    def __init__(
        self, *, ties: bool = False, evidence: tuple[EvidenceKind, ...] | None = None
    ) -> None:
        self.told: dict[str, TurnFacts] = {}
        self.ties = ties  # whether omega's turn holds the ties of the pieces it joins
        # the evidence omega's turn is given; a turn with ties is given the pieces' by default
        self.evidence: tuple[EvidenceKind, ...] = (
            evidence if evidence is not None else (("pieces",) if ties else ())
        )

    def _message(self, kind: str, part: PartRef, facts: TurnFacts, instruction: str) -> str:
        self.told[f"{kind} at {part.path or 'the root'}"] = facts
        return f"{instruction}\n{kind} {part.path}"

    def stages(self) -> dict[str, Stage]:
        alpha = Stage(
            name="alpha",
            needs=frozenset(),
            gives=frozenset({"cut"}),
            before=Turn(
                instructions="Cut.",
                rubric="Cut well.",
                result_type=Done,
                writable=lambda part: (f"/{part.file}", f"/{part.path}/*.sysml"),
                message=lambda part, facts, instruction: self._message(
                    "alpha", part, facts, instruction
                ),
            ),
            after=None,
        )
        omega = Stage(
            name="omega",
            needs=frozenset({"cut"}),
            gives=frozenset({"joined"}),
            before=None,
            after=Turn(
                instructions="Join.",
                rubric="Join well.",
                result_type=Done,
                writable=lambda part: (f"/{part.file}",),
                message=lambda part, facts, instruction: self._message(
                    "omega", part, facts, instruction
                ),
                evidence=self.evidence,
                ties=self.ties,
            ),
        )
        return {"alpha": alpha, "omega": omega}


def made_up_turn(request: TurnRequest) -> ScriptedTurn:
    done = TurnResult("satisfied", {"summary": "Done."}, None, Usage(prompts=1))
    if request.message_id.endswith("/@root/alpha.before.0"):
        cut = (("Root.sysml", ROOT), ("Root/Leaf.sysml", LEAF))
        return ScriptedTurn(attempts=(cut,), result=done)
    return ScriptedTurn(result=done)


class MadeUpDerivation:
    """A derivation of a made-up system with `recipe`, on fakes."""

    def __init__(
        self,
        folder: Path,
        recipe: Recipe,
        *,
        ties: bool = False,
        evidence: tuple[EvidenceKind, ...] | None = None,
    ) -> None:
        self.made_up = MadeUp(ties=ties, evidence=evidence)
        self.runs = FakeRunStore()
        self.recorder = RunRecorder(self.runs, FakeRunEventLog(FakeEventFeed()), FakeClock(T0))
        self.jobs = FakeJobRunner(self.recorder)
        self.repositories = FakeRepositoryStore()
        self.agents = FakeAgentRunner(made_up_turn)
        self.files = FakeRunFiles(folder / "data", digests={})
        self.folder = folder
        self.ports = DerivePorts(
            repositories=self.repositories,
            agents=self.agents,
            models=FakeModelStore(folder / "turns", clock=FakeClock(T0)),
            sysml=FakeSysmlTool(),
            files=self.files,
            reader=FakeFileReader(FakeDisk(FakeClock(T0))),
            recorder=self.recorder,
            ids=FakeIds(),
            specs=FakeSpecChecker(),
        )
        self.recipe = recipe

    async def run(self) -> Run:
        await self.repositories.add(Repository(REPO, "made-up", str(self.folder / "repo"), T0))
        for one in derive_flows(self.ports, self.made_up.stages(), self.recipe):
            await self.jobs.define_flow(one)
        await self.jobs.define(JobDefinition("derive", root=ROOT_FLOW))
        await self.recorder.queued(self._queued())
        await self.jobs.submit(RUN, "derive", partition_key=REPO, argument={"repository_id": REPO})
        async with asyncio.timeout(10):
            await self.jobs.wait(RUN, timeout_s=10)
        run = await self.runs.get(RUN)
        assert run is not None
        return run

    def threads_of(self, turn: str) -> str:
        return self.agents.threads[turn]

    def _queued(self) -> Run:
        """A derivation's run whose declared steps are this recipe's passes (`derive` runs
        declare today's recipe's: a made-up recipe has steps of its own)."""
        queued = Run.new(RUN, REPO, "derive", T0, trigger="manual")
        steps = tuple(
            RunStep(one.name, StepStatus.PENDING, None, None, None, None, None)
            for one in self.recipe.passes
        )
        return replace(queued, steps=steps)


ONE_PASS = Recipe((Pass("both", ("alpha", "omega"), "every part"),))


async def test_two_stages_at_one_part_in_one_go_share_the_parts_conversation(
    tmp_path: Path,
) -> None:
    derivation = MadeUpDerivation(tmp_path, ONE_PASS)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    # the root has no name until alpha's turn writes its file, and is the same part throughout
    assert derivation.agents.asked == [
        "both/@root/alpha.before.0",
        "both/Root/Leaf/alpha.before.0",
        "both/Root/Leaf/omega.after.0",
        "both/Root/omega.after.0",
    ]
    assert derivation.threads_of("both/@root/alpha.before.0") == derivation.threads_of(
        "both/Root/omega.after.0"
    )
    assert derivation.threads_of("both/Root/Leaf/alpha.before.0") == derivation.threads_of(
        "both/Root/Leaf/omega.after.0"
    )


async def test_a_stage_with_only_a_turn_after_its_pieces_takes_the_pieces_from_the_model(
    tmp_path: Path,
) -> None:
    derivation = MadeUpDerivation(tmp_path, ONE_PASS)

    await derivation.run()

    # omega cuts nothing: the root's pieces are what alpha's turn left in the model
    assert derivation.made_up.told["omega at Root"].pieces == ("Leaf",)
    assert derivation.made_up.told["omega at Root/Leaf"].pieces == ()


async def test_a_recipe_whose_order_breaks_a_stages_needs_is_refused_before_any_agent_runs(
    tmp_path: Path,
) -> None:
    derivation = MadeUpDerivation(
        tmp_path, Recipe((Pass("both", ("omega", "alpha"), "every part"),))
    )

    run = await derivation.run()

    assert run.status is RunStatus.FAILED
    assert run.error is not None
    assert run.error.type == "recipe-invalid"
    assert "omega needs cut" in run.error.detail
    assert derivation.agents.asked == []
    assert derivation.files.frozen_runs == {}  # refused before the index was frozen


async def test_a_made_up_turn_that_holds_ties_is_given_the_pairs_whatever_its_stage_is_called(
    tmp_path: Path,
) -> None:
    derivation = MadeUpDerivation(tmp_path, ONE_PASS, ties=True)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    # Leaf has no code files, so the root's one piece is in no pair
    assert derivation.made_up.told["omega at Root"].evidence.startswith(
        f"{PIECES_TITLE}\nRoot::Root: the code graph relates no pair of its pieces."
    )
    assert derivation.agents.graph_evidence["both/Root/omega.after.0"] is not None
    assert derivation.agents.graph_evidence["both/@root/alpha.before.0"] is None
    assert derivation.made_up.told["alpha at the root"].evidence == ""


async def test_a_turn_with_ties_and_no_pieces_evidence_is_refused(tmp_path: Path) -> None:
    derivation = MadeUpDerivation(tmp_path, ONE_PASS, ties=True, evidence=())

    run = await derivation.run()

    assert run.status is RunStatus.FAILED
    assert run.error is not None
    assert run.error.type == "recipe-invalid"
    assert "omega" in run.error.detail
    assert derivation.agents.asked == []


def test_the_runner_module_names_no_stage() -> None:
    source = "".join(  # every module of the runner
        path.read_text(encoding="utf-8")
        for path in sorted(Path(derivation.__file__).parent.glob("*.py"))
    )

    assert '"system"' not in source
    assert '"structure"' not in source
    assert "stages.system" not in source
    assert "mage_modeling.stages" not in source  # nor imports the real stages at all


async def test_a_pass_that_does_not_share_the_conversation_gives_each_part_one_of_its_own(
    tmp_path: Path,
) -> None:
    recipe = Recipe(
        (
            Pass("cut", ("alpha",), "every part"),
            Pass("join", ("omega",), "every part", share_conversation=False),
        )
    )
    derivation = MadeUpDerivation(tmp_path, recipe)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.threads_of("cut/@root/alpha.before.0") == f"{RUN}/@root"
    assert derivation.threads_of("cut/Root/Leaf/alpha.before.0") == f"{RUN}/Root/Leaf"
    assert derivation.threads_of("join/Root/omega.after.0") == f"{RUN}/join/@root"
    assert derivation.threads_of("join/Root/Leaf/omega.after.0") == f"{RUN}/join/Root/Leaf"
