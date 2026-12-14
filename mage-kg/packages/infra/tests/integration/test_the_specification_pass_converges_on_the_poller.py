"""The specification pass converges (`mtk-dq6.49`), on the poller: a small part of the shape that
made a real run's specification pass not converge (a timer that polls a site, a counter, a
decision on an attribute, several ways in), read by the real OpenSysML and checked by the real
SANY and TLC (`mage_infra.testing.poller`)."""

import subprocess
from collections.abc import AsyncGenerator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path

import pytest
from mage_core.agents import Opened, TurnRequest
from mage_core.specs import SpecFile, SpecInvalid, SpecReading, SpecRun
from mage_core.sysml import ModelFacts, SysmlDocument
from mage_infra.agents import record as records
from mage_infra.agents.permissions import permit
from mage_infra.agents.piece import RunnerSettings
from mage_infra.agents.runner import SessionRunner, steps_for
from mage_infra.agents.work import WorkRegistry
from mage_infra.specs import TlcSpecChecker, default_jar
from mage_infra.sysml import OpenSysmlTool
from mage_infra.testing.acp_harness import served, sessions_of, the_profile, tools_for
from mage_infra.testing.agent_script import Script
from mage_infra.testing.poller import (
    BROKEN,
    MENDED,
    MET,
    NO_OUTCOME,
    POLLER,
    POLLER_FILL,
    POLLER_FOLDER,
    POLLER_MODEL,
    POLLER_TURN,
    index_poller_repo,
    script,
)
from mage_infra.testing.toy_repo import ToyIndex
from mage_infra.testing.toy_spec_runs import Graph, Specs, generator_of, turn_part
from mage_modeling.checks import CheckInput, exact_checks
from mage_modeling.derivation.names import SPEC_FILES
from mage_modeling.derivation.spec_readings import given_to_checker
from mage_modeling.problems import Problem
from mage_modeling.specs import PartSpec
from mage_modeling.specs.checked import FAST
from mage_modeling.specs.configs import configs
from mage_modeling.specs.generate import chained, generated_files
from mage_modeling.specs.opened import (
    OPENABLE,
    not_kept_specifications,
    open_statements,
    render_staged,
    stated_open,
)
from mage_modeling.specs.tags import read_tags
from mage_modeling.specs.verdicts import run_problems
from mage_modeling.stages.specification import SPECIFICATION

# graphify keeps one word-count index per process (`index_poller_repo`)
pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

REPOSITORY = Path(__file__).resolve().parents[4]
FILL = POLLER_FILL


def _checker(tmp_path: Path) -> TlcSpecChecker:
    found = subprocess.run(
        ["mise", "which", "java"], cwd=REPOSITORY, capture_output=True, text=True, check=False
    )
    if found.returncode != 0 or not default_jar().is_file():
        pytest.fail("Java for the TLA+ tools is missing: run `mise install` once")
    work = tmp_path / "work"
    work.mkdir()
    return TlcSpecChecker(Path(found.stdout.strip()), default_jar(), work)


async def poller_facts() -> ModelFacts:
    tool = await OpenSysmlTool.start()
    try:
        return await tool.facts([SysmlDocument(p, t) for p, t in sorted(POLLER_MODEL.items())])
    finally:
        await tool.close()


async def written(checker: TlcSpecChecker, facts: ModelFacts, fill: str | None) -> dict[str, str]:
    """The poller's specification files as code writes them around `fill` (None: the stub),
    completed with what the checker reads, as the runner completes them."""
    texts = {f.path: f.text for f in generated_files(POLLER, facts, [], {})}
    if fill is not None:
        texts[FILL] = fill
    for _ in range(3):
        files = [SysmlDocument(p, t) for p, t in sorted(texts.items())]
        modules = [f for f in files if f.path.endswith(".tla")]
        readings: dict[str, SpecReading] = {}
        for module in ("PollerState", "PollerFill", "Poller"):
            try:
                readings[module] = await checker.read(modules, module)
            except SpecInvalid:  # a module not readable yet is read on the next round
                continue
        for made in generated_files(POLLER, facts, files, readings):
            if made.path != FILL:
                texts[made.path] = made.text
    return texts


async def runs(
    checker: TlcSpecChecker, texts: Mapping[str, str], deadline: float = FAST.leaf
) -> dict[str, SpecRun]:
    """Every cfg of the poller, by name, checked by the real TLC under `deadline` (the fast
    profile's)."""
    modules: list[SpecFile] = [
        SysmlDocument(p, t) for p, t in sorted(texts.items()) if p.endswith(".tla")
    ]
    given = given_to_checker("Poller", FILL, modules)
    readings = {m: await checker.read(given, m) for m in ("PollerState", "PollerFill", "Poller")}
    reading = chained("Poller", readings)
    assert reading is not None
    return {
        config.name: await checker.check(given, "Poller", config, deadline_s=deadline)
        for config in configs("Poller", reading, read_tags(texts[FILL], FILL))
    }


async def base_run(checker: TlcSpecChecker, texts: Mapping[str, str]) -> SpecRun:
    """The poller's base cfg, checked by the real TLC under the fast profile's deadline."""
    return (await runs(checker, texts))["Poller"]


def with_outcome(stub: str, outcome: str) -> str:
    """The stub with a test's outcome added before its end: `outcome`, the tags and definitions."""
    head, _, _ = stub.rpartition("====")
    return f"{head}{outcome}\n====\n"


TEST_TAG = (
    "\\* @test switched tests/test_poller.py test_a_failing_build_switches_the_lamp_off "
    '"assert lamp.lit is False"\n'
)


async def test_mages_own_stub_is_a_fill_whose_base_holds(tmp_path: Path) -> None:
    """A step that sets a decision's attribute is stubbed so that TLC can run it: the attribute
    is chosen freely until the agent ties it to the code."""
    checker = _checker(tmp_path)

    run = await base_run(checker, await written(checker, await poller_facts(), None))

    assert (run.outcome, run.message) == ("holds", "")


async def test_the_base_bounds_are_codes_so_the_stubs_base_finishes_within_the_fast_deadline(
    tmp_path: Path,
) -> None:
    """Code bounds `Req` and each `<A>Inst` (one request, one instance): the base cfg of a part
    with four ways in finishes in the fast profile's deadline. With two requests, the bound the
    stub gave before `mtk-dq6.49`, it did not finish in 120 s (12,876,896 states)."""
    checker = _checker(tmp_path)
    texts = await written(checker, await poller_facts(), None)

    run = await base_run(checker, texts)

    assert 'Bound_Req == {"r1"}' in texts[f"{POLLER_FOLDER}/PollerState.tla"]
    assert "Bound_" not in texts[FILL]
    assert run.outcome == "holds"
    assert run.distinct < 20_000


async def test_an_outcome_stated_not_expressible_is_no_cfg(tmp_path: Path) -> None:
    """A test the Fill says the specification cannot express is checked by no cfg: before
    `mtk-dq6.49`, its constant outcome made a cfg TLC refused as an error."""
    checker = _checker(tmp_path)
    facts = await poller_facts()
    stub = (await written(checker, facts, None))[FILL]
    fill = with_outcome(
        stub,
        TEST_TAG + '\\* @not-expressible switched "the lamp is a device outside the part"\n'
        "Outcome_switched == TRUE",
    )

    made = await runs(checker, await written(checker, facts, fill))

    assert sorted(made) == ["Poller"]
    assert made["Poller"].outcome == "holds"


async def test_a_constant_outcome_gives_a_verdict_and_not_an_error(tmp_path: Path) -> None:
    """A constant outcome (which `spec-test-outcome-unasserted` reports) is reached at once, as
    a verdict: its negation reads the state, so TLC does not refuse it as a constant FALSE."""
    checker = _checker(tmp_path)
    facts = await poller_facts()
    stub = (await written(checker, facts, None))[FILL]
    fill = with_outcome(stub, TEST_TAG + "Outcome_switched == TRUE")

    made = await runs(checker, await written(checker, facts, fill))

    test = made["Poller_test_switched"]
    assert (test.outcome, test.violated) == ("violated", "NotOutcome_switched")


# --- the poller's specification, as the flow gives it ---------------------------------------------
# Its checks are the exact checks over the real OpenSysML, SANY and TLC, and its statements of
# what it leaves open are the runner's own functions (`exact_checks`, `specs.opened`), called here
# as the flow's `_check_turn` and `_open_obligations` call them.

HELD = frozenset({"parts", "structure", "behavior", "specification"})
TURN = POLLER_TURN


@dataclass
class Draft:
    files: dict[str, str] = field(default_factory=dict[str, str])

    def spec_files(self) -> list[SpecFile]:
        return [
            SysmlDocument(p, t) for p, t in sorted(self.files.items()) if p.endswith(SPEC_FILES)
        ]

    def documents(self) -> list[SysmlDocument]:
        return [SysmlDocument(p, t) for p, t in sorted(self.files.items()) if p.endswith(".sysml")]


@dataclass
class Poller:
    """The poller's repository indexed, its checker, its facts and a checkout holding its model
    and the files code writes for its specification turn."""

    graph: Graph
    specs: Specs
    facts: ModelFacts
    checkout: Path

    def draft(self, folder: Path | None = None) -> Draft:
        """The files of `folder`, the checkout when none is given."""
        folder = folder or self.checkout
        files = {
            f.relative_to(folder).as_posix(): f.read_text(encoding="utf-8")
            for f in folder.rglob("*")
            if f.is_file()
        }
        return Draft(files)

    async def problems(self, folder: Path | None = None) -> tuple[Problem, ...]:
        draft = self.draft(folder)
        generator = generator_of("specification")
        given = CheckInput(
            problems=(),
            facts=self.facts,
            kept=self.graph.frozen.kept,
            code=self.graph.frozen.code,
            ids_before={},
            part=POLLER,
            own_agent_pieces=frozenset(),
            model_files=frozenset(d.path for d in draft.documents()),
            tests=self.graph.frozen.tests,
            held=HELD,
            specifications=await self.specs.inputs(
                draft, self.facts, only=POLLER, generator=generator
            ),
        )
        return exact_checks(given)

    async def checks(self, checkout: Path) -> str:
        assert checkout == self.checkout
        return render_staged(await self.problems())  # as the flow's `_check_turn` does

    async def submitted(self, folder: Path) -> str:
        """The checks of a submission, on the folder of the bytes a session's work took."""
        return render_staged(await self.problems(folder))

    async def open_obligations(self, checkout: Path, not_kept: tuple[str, ...] = ()) -> Opened:
        assert checkout == self.checkout
        owed = await self.problems()
        fill = SysmlDocument(FILL, (checkout / FILL).read_text(encoding="utf-8"))
        stated = open_statements(owed, (fill,), not_kept=not_kept)
        if stated is None:
            blocking = [p for p in owed if p.code not in OPENABLE]
            return Opened((), False, tuple(f"{p.code} {p.where}: {p.message}" for p in blocking))
        for file in stated:
            (checkout / file.path).write_text(file.text, encoding="utf-8")
        return Opened(tuple(f"{p.code} {p.where}" for p in owed), not await self.problems())


@pytest.fixture(scope="module")
def indexed(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, ToyIndex]:
    root = tmp_path_factory.mktemp("poller")
    return root, index_poller_repo(root)


@pytest.fixture
async def poller(indexed: tuple[Path, ToyIndex], tmp_path: Path) -> Poller:
    root, index = indexed
    graph = Graph.of(index, tmp_path / "run")
    specs = Specs.of(graph)
    draft = Draft(dict(POLLER_MODEL))
    facts = await poller_facts()
    generator = generator_of("specification")
    assert generator is not None
    await specs.complete(draft, turn_part(POLLER, facts), facts, generator)
    checkout = tmp_path / "checkout"
    for path, text in draft.files.items():
        (checkout / path).parent.mkdir(parents=True, exist_ok=True)
        (checkout / path).write_text(text, encoding="utf-8")
    del root
    return Poller(graph, specs, facts, checkout)


def a_turn(poller: Poller, tmp_path: Path, *, opens: bool) -> TurnRequest:
    stage = SPECIFICATION.after
    assert stage is not None
    part = turn_part(POLLER, poller.facts)
    return TurnRequest(
        thread_id=f"run_poller/specification/{part.path}",
        message_id=TURN,
        message="Specify the poller.",
        instructions=stage.instructions,
        review_rules=stage.rubric,
        result_type=stage.result_type,
        checkout=poller.checkout,
        writable=stage.writable(part),
        repository=poller.graph.repository,
        kept=poller.graph.frozen.kept,
        graph_file=poller.graph.frozen.graph_file,
        notes_dir=tmp_path / "memory",
        notes_file=f"{part.path}.md",
        notes_read=(),
        run_dir=tmp_path / "run",
        code_files=tuple(sorted(poller.graph.frozen.code - poller.graph.frozen.tests)),
        open_obligations=poller.open_obligations if opens else None,
        puts_back=opens,  # as the flow gives a specification turn (`mtk-dq6.55`)
    )


TWO_SWITCHED = (
    TEST_TAG.replace("switched", "twoSwitched")
    + "Outcome_twoSwitched == Cardinality(ch_lamp_on \\cup ch_lamp_off) >= 2\n"
)
"""An outcome two records tell apart: two switches of the lamp, which one request cannot make
(each record names its request)."""


async def test_an_outcome_that_needs_two_records_is_admitted_with_its_own_bound(
    tmp_path: Path,
) -> None:
    """`mtk-dq6.55`: with code's one request, an outcome that needs two records is never
    reached (`spec-test-outcome-not-admitted`); with its own bound in its cfg alone, it is, and
    the base stays at one request."""
    checker = _checker(tmp_path)
    facts = await poller_facts()
    stub = (await written(checker, facts, None))[FILL]
    without = await runs(checker, await written(checker, facts, with_outcome(stub, TWO_SWITCHED)))
    own = TWO_SWITCHED + (
        'TestBound_twoSwitched_Req == {"r1", "r2"}\n'
        "TestBound_twoSwitched_ReportInst == {}\n"
        "TestBound_twoSwitched_ResetInst == {}\n"
        "TestBound_twoSwitched_ConfigureInst == {}\n"
    )
    made = await runs(checker, await written(checker, facts, with_outcome(stub, own)))

    assert without["Poller_test_twoSwitched"].outcome == "holds"  # never reached
    test = made["Poller_test_twoSwitched"]
    assert (test.outcome, test.violated) == ("violated", "NotOutcome_twoSwitched")
    assert made["Poller"].distinct == without["Poller"].distinct  # the base is code's


async def test_an_outcome_whose_own_cfg_does_not_finish_is_its_obligation_and_keeps_the_fill(
    tmp_path: Path,
) -> None:
    """`mtk-dq6.55`: two requests for one outcome, the other ways in left as they are, do not
    finish in the fast profile's deadline when the whole space must be explored. The base holds,
    so that is the outcome's own obligation (`spec-check-unfinished`, a code the specification
    may leave open, with the states reached and the bound it raises): stated open, the rest of
    the Fill stands, and its verdicts under that cfg read unchecked."""
    checker = _checker(tmp_path)
    facts = await poller_facts()
    stub = (await written(checker, facts, None))[FILL]
    # three switches, which two requests never make: TLC must explore the whole space of two
    # requests (12,876,896 states did not finish in 120 s), so it stops at the deadline
    three = TWO_SWITCHED.replace(">= 2", ">= 3")
    fill = with_outcome(stub, three + 'TestBound_twoSwitched_Req == {"r1", "r2"}\n')
    texts = await written(checker, facts, fill)
    made = await runs(checker, texts)
    modules = [SysmlDocument(p, t) for p, t in sorted(texts.items()) if p.endswith(".tla")]
    given = given_to_checker("Poller", FILL, modules)
    readings = {m: await checker.read(given, m) for m in ("PollerState", "PollerFill", "Poller")}
    spec = PartSpec(POLLER, "Poller", tuple(modules), chained("Poller", readings), (), ())
    spec = replace(spec, runs=tuple(made.values()))

    found = run_problems(spec, {}, deadline_s=FAST.leaf)

    assert made["Poller"].outcome == "holds"
    assert made["Poller_test_twoSwitched"].outcome == "incomplete"
    [problem] = found
    assert problem.code == "spec-check-unfinished"
    assert "deadline at " in problem.message
    assert "TestBound_twoSwitched_Req" in problem.message
    assert problem.code in OPENABLE
    opened = open_statements(found, (SysmlDocument(FILL, fill),))
    assert opened is not None
    [stated] = opened
    assert stated_open(found, (stated,)) == []


# --- the piece of work in a session ends with what it owes stated open --------------------------
# The poller's specification as a piece of work in a session of the scripted agent
# (`mage_infra.testing.acp_agent`, playing `poller.script`), through MAGE's server and its bridge,
# run by `SessionRunner` with the settings' defaults; its checks are the exact checks over the
# real OpenSysML, SANY and TLC, on the bytes each submission took.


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


def a_piece(poller: Poller, tmp_path: Path) -> TurnRequest:
    """The poller's specification as the flow gives it: what its stage may leave open, stated
    open by code, and never explored."""
    return replace(a_turn(poller, tmp_path, opens=True), stage="specification", openable=OPENABLE)


async def test_in_a_session_the_piece_submitted_unchanged_ends_with_what_it_owes_stated_open(
    poller: Poller, tmp_path: Path
) -> None:
    """The stub, submitted as code wrote it and again as it is, owes the same twice: no further
    repair is taken, and code states open what it owes."""
    owed = await poller.problems()

    async with a_session_runner(tmp_path, script((), ())) as runner:
        result = await runner.run_turn(a_piece(poller, tmp_path), exact_checks=poller.submitted)

    assert (result.ending, result.usage.prompts) == ("unsatisfied", 1)
    assert await poller.problems() == ()
    fill = (poller.checkout / FILL).read_text(encoding="utf-8")
    assert fill.count("\\* @open ") == len(owed)
    assert {p.code for p in owed} == {
        "spec-decision-unset",
        "spec-test-outcome-missing",
        "spec-tie-missing",
    }


async def test_in_a_session_a_fill_that_does_not_read_is_put_back_and_the_piece_still_ends(
    poller: Poller, tmp_path: Path
) -> None:
    stub = (poller.checkout / FILL).read_text(encoding="utf-8")
    request = a_piece(poller, tmp_path)

    async with a_session_runner(tmp_path, script((BROKEN,), ())) as runner:
        result = await runner.run_turn(request, exact_checks=poller.submitted)

    assert result.ending == "unsatisfied"
    assert result.feedback is not None
    assert "as they were before it" in result.feedback
    assert await poller.problems() == ()
    fill = (poller.checkout / FILL).read_text(encoding="utf-8")
    assert "AgentNext == FALSE" in fill
    [(part, reason)] = not_kept_specifications((SysmlDocument(FILL, fill),))
    assert part == POLLER
    assert reason.startswith(f"spec-invalid {FILL}:")
    record = records.read(request)
    assert record is not None
    assert record.not_kept == {FILL: stub.replace("AgentNext == FALSE", "AgentNext == ")}


async def test_in_a_session_a_piece_valid_only_at_its_last_repair_gets_a_repair_for_what_it_owes(
    poller: Poller, tmp_path: Path
) -> None:
    """Unreadable first, then the stub (owing 26), the piece is shown what it owes whole once,
    and its repair meets one of them (the test file's outcome): the rest is stated open."""
    async with a_session_runner(tmp_path, script((BROKEN,), (MENDED,), (MET,))) as runner:
        result = await runner.run_turn(a_piece(poller, tmp_path), exact_checks=poller.submitted)

    assert (result.ending, result.usage.prompts) == ("unsatisfied", 1)
    fill = (poller.checkout / FILL).read_text(encoding="utf-8")
    assert NO_OUTCOME in fill
    assert fill.count("\\* @open ") == 25
