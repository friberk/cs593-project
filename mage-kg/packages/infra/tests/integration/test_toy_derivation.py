"""The scripted agent's play of the toy's derivation (`mage_infra.testing.toy_derivation`) is a
derivation the real pieces accept: replayed turn by turn, each turn's files are valid in OpenSysML
and pass the exact checks that gate it, with MAGE's ids added after each pass, and each turn
writes only what it may and ends with its stage's result.

The engine's derivation tests play this script through the scripted agent; a script the checks
refuse there would be stuck, so it is held here first, where a fault names its turn.

The same derivation is also played as pieces of work in sessions of the scripted agent
(`toy_derivation.SCRIPT`, through `SessionRunner`, `AcpSessions`, MAGE's server and its bridge),
and what an agent may not see is held there."""

import tempfile
from collections.abc import AsyncGenerator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import Any, Literal, cast
from unittest.mock import patch

import pytest
from mage_core.agents import ExactChecks, TurnRequest
from mage_core.specs import SpecFile
from mage_core.sysml import (
    AddPackage,
    ElementKind,
    ModelEdit,
    ModelFacts,
    RenderedView,
    SysmlDocument,
    ViewNotRendered,
)
from mage_infra.agents import record as records
from mage_infra.agents.permissions import permit
from mage_infra.agents.piece import RunnerSettings
from mage_infra.agents.runner import SessionRunner, steps_for
from mage_infra.agents.sessions import (
    AgentSessions,
    Asked,
    Prompted,
    Session,
    SessionObserver,
    ToolServer,
    Wanted,
)
from mage_infra.agents.work import WorkRegistry
from mage_infra.fs.reading import FsFileReader
from mage_infra.mcp.server import app, listening, work_callers
from mage_infra.mcp.tools import WORK_TOOLS, Caller, Tool
from mage_infra.specs import LocatedSpecChecker
from mage_infra.sysml import OpenSysmlTool
from mage_infra.testing import agent_script
from mage_infra.testing.acp_harness import calls_of, sessions_of, the_profile, tools_for
from mage_infra.testing.agent_script import Script, edit, submit
from mage_infra.testing.toy_derivation import (
    ACROSS_REQUEST_TURNS,
    ACROSS_SPECIFICATION_TURNS,
    BEHAVIOR_TURNS,
    BESIDE_REQUEST_TURNS,
    BESIDE_SPECIFICATION_TURNS,
    BILLING_AGAIN_CONNECT_TURN,
    BILLING_BEHAVIOR_TURN,
    BILLING_CONNECT_TURN,
    BILLING_CROSSING,
    BILLING_CUT_TURN,
    BILLING_SPECIFICATION_TURN,
    BILLING_VERIFICATION_TURN,
    BILLING_VERIFIES,
    BOOKSHOP_SEPARATE,
    CHANGED_BY_THE_REQUEST,
    GATEWAY_BEHAVIOR_TURN,
    GATEWAY_CONNECT_TURN,
    GATEWAY_CROSSING,
    GATEWAY_SPECIFICATION_TURN,
    GATEWAY_VERIFICATION_TURN,
    MARK,
    PAYMENTS_BEHAVIOR_TURN,
    PAYMENTS_CUT_TURN,
    PAYMENTS_SEPARATE,
    PAYMENTS_SPECIFICATION_TURN,
    PAYMENTS_VERIFICATION_TURN,
    REQUIREMENTS_TURNS,
    ROOT_BEHAVIOR_TURN,
    ROOT_REQUIREMENTS_TURN,
    ROOT_SPECIFICATION_TURN,
    ROOT_VERIFICATION_TURN,
    SCRIPT,
    SPECIFICATION_TURNS,
    STRUCTURE_TURNS,
    SYSTEM,
    TURNS,
    VERIFICATION_TURNS,
    ToyTurn,
    behavior_result,
    placed,
)
from mage_infra.testing.toy_model import (
    action_body,
    edited,
    held_in,
    part_of,
    scaffold_edits,
    sends,
    the_toys_fills,
    the_toys_finished_model,
    the_toys_model,
    the_turn,
    without_the_relations,
)
from mage_infra.testing.toy_repo import PAYMENT_KEY, ToyIndex
from mage_infra.testing.toy_spec_runs import (
    Generator,
    Graph,
    Specs,
    generator_of,
    java,
)
from mage_modeling.cases import is_step_file, part_files
from mage_modeling.checks import CheckInput, exact_checks, render
from mage_modeling.derivation import checking
from mage_modeling.derivation.checking import Checks
from mage_modeling.derivation.part_graph import part_own_tests
from mage_modeling.derivation.plan import Plan, crosses, separates
from mage_modeling.derivation.spec_readings import SpecChecks
from mage_modeling.derivation.writing import Writable
from mage_modeling.evidence import listed_documents
from mage_modeling.findings import findings
from mage_modeling.library import MAGE_FILE, MAGE_SYSML
from mage_modeling.problems import Problem
from mage_modeling.recipe import PartRef, ScaffoldInput
from mage_modeling.requests import answer_refusal, asked_in, route
from mage_modeling.specs import SpecInputs
from mage_modeling.specs.checked import FULL
from mage_modeling.stages import RECIPE, STAGES

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

PROJECT = "repo_toy"
REPOSITORY = Path(__file__).resolve().parents[4]
SPEC_SUFFIXES = (".tla", ".cfg")


@dataclass
class Draft:
    """The model as the turns leave it, the notes they write (and as each turn left them, by the
    turn's name), and the ids each pass adds (each with the name of the element that has it)."""

    files: dict[str, str] = field(default_factory=lambda: {MAGE_FILE: MAGE_SYSML})
    notes: dict[str, str] = field(default_factory=dict[str, str])
    notes_after: dict[str, dict[str, str]] = field(default_factory=dict[str, dict[str, str]])
    ids: dict[str, str] = field(default_factory=dict[str, str])
    minted: int = 0
    prepared: dict[str, tuple[ModelEdit, ...]] = field(
        default_factory=dict[str, tuple[ModelEdit, ...]]
    )
    """What each turn's `prepare` wrote before the agent, by the turn's name."""
    scaffolded: dict[str, tuple[ModelEdit, ...]] = field(
        default_factory=dict[str, tuple[ModelEdit, ...]]
    )
    """What each turn's `scaffolds` wrote after the agent, by the turn's name."""
    refused: dict[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])
    """What stopped each turn's hooks, by the turn's name: an edit the tool refused, or a
    sentence of the turn's `refusals`."""

    def documents(self) -> list[SysmlDocument]:
        """The model's SysML files, as the model store's `documents` gives them."""
        return [
            SysmlDocument(path, self.files[path])
            for path in sorted(self.files)
            if path.endswith(".sysml")
        ]

    def spec_files(self) -> list[SpecFile]:
        """The specifications' files, as the model store's `texts` gives them by suffix."""
        return [
            SysmlDocument(path, self.files[path])
            for path in sorted(self.files)
            if path.endswith(SPEC_SUFFIXES)
        ]

    def new_id(self) -> str:
        self.minted += 1
        return f"el_{self.minted:04d}"


def pieces_of(draft: Draft, turn: ToyTurn) -> frozenset[str]:
    """The pieces with files of their own, as the runner reads them: the model files directly
    under the part's folder."""
    folder = f"{turn.path}/"
    stems = [
        path.removeprefix(folder).removesuffix(".sysml")
        for path in draft.files
        if path.startswith(folder)
        and "/" not in path.removeprefix(folder)
        and path.endswith(".sysml")
    ]
    return frozenset(f"{stem}::{stem}" for stem in stems)


def checkout_files(checkout: Path) -> dict[str, str]:
    """The files of a checkout, by path, its dotted ones left out."""
    return {
        file.relative_to(checkout).as_posix(): file.read_text(encoding="utf-8")
        for file in checkout.rglob("*")
        if file.is_file() and not any(p.startswith(".") for p in file.relative_to(checkout).parts)
    }


# --- a piece of work in a session of the scripted agent ------------------------------------------
# The scripted agent (`mage_infra.testing.acp_agent`) as a process, MAGE's server and its bridge
# as each session's tools, `permissions.permit` as the permits, and `SessionRunner` with the
# settings' defaults (`review="all"`): every piece of work reviewed.


@dataclass(frozen=True)
class Agent:
    """A runner over the scripted agent, which records its calls in `root`, and what the agent
    was sent: each prompt's text and each answer of MAGE's tools, in order."""

    runner: SessionRunner
    root: Path
    prompts: list[str]
    answers: list[str]


@dataclass(frozen=True)
class _Heard:
    """A session whose prompts' texts are kept."""

    session: Session
    prompts: list[str]

    async def prompt(self, text: str) -> Prompted:
        self.prompts.append(text)
        return await self.session.prompt(text)

    async def cancel(self) -> None:
        await self.session.cancel()

    async def close(self) -> None:
        await self.session.close()


@dataclass(frozen=True)
class _Hearing:
    """`sessions` whose sessions keep their prompts' texts in `prompts`."""

    sessions: AgentSessions
    prompts: list[str]

    async def ready(self, wanted: Sequence[Wanted]) -> None:
        await self.sessions.ready(wanted)

    async def open(
        self,
        *,
        cwd: Path,
        tools: ToolServer,
        wanted: Wanted,
        permit: Callable[[Asked], bool],
        additional_directories: Sequence[Path] = (),
        observer: SessionObserver | None = None,
    ) -> Session:
        opened = await self.sessions.open(
            cwd=cwd,
            tools=tools,
            wanted=wanted,
            permit=permit,
            additional_directories=additional_directories,
            observer=observer,
        )
        return _Heard(opened, self.prompts)

    async def close(self) -> None:
        await self.sessions.close()


def answering(tools: Sequence[Tool], answers: list[str]) -> tuple[Tool, ...]:
    """`tools`, each keeping its answers in `answers`."""

    def kept(served: Tool) -> Tool:
        async def handler(caller: Caller, arguments: Any) -> str:
            answer = await served.handler(caller, arguments)
            assert isinstance(answer, str)
            answers.append(answer)
            return answer

        return replace(served, handler=handler)

    return tuple(kept(served) for served in tools)


@asynccontextmanager
async def an_agent(root: Path, played: Script) -> AsyncGenerator[Agent]:
    """The scripted agent playing `played`, MAGE's server for its sessions' tokens, and a runner
    over both with the settings' defaults and their steps; once the block is left, no process of
    the agent is left (`sessions_of`)."""
    registry, settings = WorkRegistry(), RunnerSettings(review="all")
    prompts: list[str] = []
    answers: list[str] = []
    profile = replace(the_profile(root, played), review_mode="read-only")
    served = app(answering(WORK_TOOLS, answers), work_callers(registry))
    async with listening(served) as url, sessions_of(root, profile) as sessions:
        heard, tools = _Hearing(sessions, prompts), tools_for(url)
        steps = steps_for(settings, heard, registry, tools, permit, profile.review_mode)
        runner = SessionRunner(heard, registry, settings, tools=tools, permits=permit, steps=steps)
        yield Agent(runner, root, prompts, answers)


def a_piece_of(
    turn: ToyTurn,
    graph: Graph,
    folder: Path,
    *,
    code_files: tuple[str, ...],
    read_files: tuple[str, ...] = (),
) -> TurnRequest:
    """The turn as a piece of work whose own folders are under `folder`."""
    stage = the_turn(turn)
    return TurnRequest(
        thread_id=f"run_toy/{turn.conversation}",
        message_id=turn.name,
        message=f"The toy's piece of work {turn.name}.",
        instructions=stage.instructions,
        review_rules=stage.rubric,
        result_type=stage.result_type,
        checkout=folder / "checkout",
        writable=stage.writable(part_of(turn)),
        repository=graph.repository,
        kept=graph.frozen.kept,
        graph_file=graph.frozen.graph_file,
        notes_dir=folder / "memory",
        notes_file="AGENTS.md" if turn.root else f"{turn.path}.md",
        notes_read=(),
        run_dir=folder / "run",
        stage=turn.stage,
        skills=stage.skills,
        code_files=code_files,
        read_files=read_files,
    )


def laid_out(folder: Path, files: Mapping[str, str]) -> None:
    """`files` written under `folder`, which is made even with none."""
    folder.mkdir(parents=True, exist_ok=True)
    for path, text in files.items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_text(text, encoding="utf-8")


async def play_in_a_session(
    tool: OpenSysmlTool,
    graph: Graph,
    draft: Draft,
    turn: ToyTurn,
    checks: ExactChecks,
    agent: Agent,
) -> None:
    """Plays the turn as a piece of work in a session of the scripted agent, which plays the
    toy's script, on a checkout of the draft and a notes folder of its notes: its checks are the
    replay's own, on the bytes each submission took. The piece must end satisfied, reviewed;
    the draft takes the checkout's files and the notes back."""
    folder = agent.root / "pieces" / turn.name.replace("/", "-")
    request = a_piece_of(
        turn,
        graph,
        folder,
        code_files=await code_files_of(tool, graph, draft, turn),
        read_files=await read_files_of(tool, graph, draft, turn),
    )
    laid_out(request.checkout, draft.files)
    laid_out(request.notes_dir, draft.notes)
    result = await agent.runner.run_turn(request, exact_checks=checks)
    assert result.ending == "satisfied", f"{turn.name}: {result.feedback} {result.objections}"
    saved = records.read(request)
    assert saved is not None, turn.name
    assert saved.reviewed is not None, turn.name
    draft.files.update(checkout_files(request.checkout))
    draft.notes.update(checkout_files(request.notes_dir))
    draft.notes_after[turn.name] = dict(draft.notes)


async def code_files_of(
    tool: OpenSysmlTool, graph: Graph, draft: Draft, turn: ToyTurn
) -> tuple[str, ...]:
    """The code files the turn's part realizes, as the runner lists them: every untested code
    file at the root, else the files of the part's definition."""
    untested = graph.frozen.code - graph.frozen.tests
    if turn.root:
        return tuple(sorted(untested))
    name = turn.path.rsplit("/", 1)[-1]
    facts = await tool.facts(draft.documents())
    owned = part_files(facts, frozenset(draft.files), graph.frozen.code, graph.frozen.tests)
    return tuple(sorted(owned.get(f"{name}::{name}", frozenset())))


async def read_files_of(
    tool: OpenSysmlTool, graph: Graph, draft: Draft, turn: ToyTurn
) -> tuple[str, ...]:
    """The files the turn reads beyond its code, as the runner lists them (`Turn.reads`)."""
    found: list[str] = []
    for kind in the_turn(turn).reads:
        if kind == "documents":
            found += listed_documents(
                graph.frozen.kept - graph.frozen.code - frozenset(draft.files)
            )
        elif kind == "tests":
            found += sorted(graph.frozen.tests)
        else:
            documents = draft.documents()
            owner = None if turn.root else "::".join([turn.path.rsplit("/", 1)[-1]] * 2)
            facts = await tool.facts(documents)
            found += await part_own_tests(graph.files, owner, documents, facts, graph.frozen)
    return tuple(dict.fromkeys(found))


def play(draft: Draft, turn: ToyTurn) -> None:
    """Applies the turn's writes and edits as a session's agent makes them, and its notes as
    MAGE's `notes` tool keeps them: every write is to a path the turn may write, and every
    edit's old text is in its file exactly once."""
    writable = the_turn(turn).writable(part_of(turn))
    notes = "AGENTS.md" if turn.root else f"{turn.path}.md"
    for step in turn.steps:
        if step["kind"] == "tool" and step["name"] == "notes":
            draft.notes[notes] = str(step["arguments"]["text"])
            continue
        if step["kind"] not in ("write", "edit"):
            continue
        file = str(step["path"])
        assert any(PurePosixPath(f"/{file}").full_match(p) for p in writable), (
            f"{turn.name} may not write {file} ({writable})"
        )
        if step["kind"] == "write":
            draft.files[file] = str(step["content"])
        else:
            old, new = str(step["old"]), str(step["new"])
            assert draft.files[file].count(old) == 1, f"{turn.name}: {old!r} not once in {file}"
            draft.files[file] = draft.files[file].replace(old, new)
    draft.notes_after[turn.name] = dict(draft.notes)


type Scope = Literal["none", "own part", "every part"]
"""Whose ties, crossings or separations a check holds: none, the turn's own part's, or every
part's."""


async def hooks(
    tool: OpenSysmlTool,
    draft: Draft,
    graph: Graph,
    turn: ToyTurn,
    kind: Literal["prepare", "scaffolds"],
) -> None:
    """Plays the turn's `prepare` or its `scaffolds` and `refusals` over the draft
    (`scaffold_edits`, which the acceptance test of what code writes shares). What they write goes
    into the draft, and a refused edit or a sentence of a refusal fails the replay, naming the
    turn."""
    before = draft.documents()
    done = await scaffold_edits(tool, before, graph.frozen, graph.files, turn, kind)
    was = {document.path: document.text for document in before}
    draft.files.update(
        (document.path, document.text)
        for document in done.documents
        if was.get(document.path) != document.text
    )
    wrote = draft.prepared if kind == "prepare" else draft.scaffolded
    wrote[turn.name] = (*wrote.get(turn.name, ()), *done.written)
    draft.refused[turn.name] = (*draft.refused.get(turn.name, ()), *done.refused)
    assert not done.refused, f"{turn.name}:\n" + "\n".join(done.refused)


async def check_input(
    tool: OpenSysmlTool,
    draft: Draft,
    graph: Graph,
    part: str | None,
    own: frozenset[str],
    *,
    ties: Scope,
    held: frozenset[str],
    crossings: Scope = "none",
    separations: Scope = "none",
    definition: str = "",
    views: bool = False,
    published: ModelFacts | None = None,
    keeps: frozenset[ElementKind] | None = None,
    specs: Specs | None = None,
    generator: Generator | None = None,
    ways_of: Scope = "every part",
) -> CheckInput:
    """What the exact checks of a turn or a pass are given, with the duties `held`; with `ties`,
    also the ties of the pieces of the part whose definition is `definition`, or of every part
    with pieces;
    with `crossings`, the crossings of that part's boundary, or of every part with a file of its
    own; with `separations`, the pairs of that part's pieces that need a reason, or of every
    part with pieces; with `views` (a pass's final checks), the model's views rendered; with
    `published` (the facts of the version the run published last) and `keeps`, what was
    published kept, as the runner does; with `specs`, the specifications of the parts with a Fill
    (only those the turn of `part` writes, when `part` is given), read and run by the real
    checker, with what `generator` writes for each generated file."""
    documents = draft.documents()
    problems = await tool.check(documents)
    facts = None if problems else await tool.facts(documents)
    pairs = (
        await graph.pairs(facts, documents, only=definition if ties == "own part" else None)
        if facts is not None and ties != "none"
        else None
    )
    crossed = (
        await graph.crossings(
            facts, documents, only=definition if crossings == "own part" else None
        )
        if facts is not None and crossings != "none"
        else None
    )
    separated = (
        await graph.separations(
            facts, documents, only=definition if separations == "own part" else None
        )
        if facts is not None and separations != "none"
        else None
    )
    test_reach, texts = (
        (None, None) if facts is None else await graph.case_inputs(facts, documents, held)
    )
    ways = (
        None
        if facts is None
        else ()
        if part is None and ways_of == "own part"  # the system has no code of its own
        else await graph.ways(facts, held, only=part if ways_of == "own part" else None)
    )
    given = CheckInput(
        problems=problems,
        facts=facts,
        kept=graph.frozen.kept,
        code=graph.frozen.code,
        ids_before=draft.ids,
        part=part,
        own_agent_pieces=own,
        model_files=frozenset(document.path for document in documents),
        pairs=pairs,
        tests=graph.frozen.tests,
        held=held,
        test_reach=test_reach,
        texts=texts,
        rendered=await rendered(tool, facts, documents) if views and facts else None,
        published=published,
        keeps=None if published is None else keeps,
        crossings=crossed,
        separations=separated,
        ways=ways,
        graph=await graph.files.code_graph(graph.frozen),
        specifications=(
            await specs.inputs(draft, facts, only=part, generator=generator)
            if specs is not None and facts is not None
            else None
        ),
    )
    return given


async def rendered(
    tool: OpenSysmlTool, facts: ModelFacts, documents: list[SysmlDocument]
) -> dict[str, RenderedView | str] | None:
    """Each view of the model as the real tool renders it, or its reason for refusing it; None
    for a model with no view."""
    found: dict[str, RenderedView | str] = {}
    for view in sorted(e.qualified_name for e in facts.elements if e.kind == "view"):
        try:
            found[view] = await tool.render(documents, view)
        except ViewNotRendered as refused:
            found[view] = refused.reason
    return found or None


def holds_ties(pass_name: str) -> bool:
    """Whether a pass has a turn with ties, so that its final checks hold every part's."""
    (found,) = [one for one in RECIPE.passes if one.name == pass_name]
    return any(
        turn is not None and turn.ties
        for name in found.stages
        for turn in (STAGES[name].before, STAGES[name].after)
    )


def holds_crossings(pass_name: str) -> bool:
    """Whether a pass has a turn shown its part's boundary, so that its final checks hold every
    part's crossings."""
    (found,) = [one for one in RECIPE.passes if one.name == pass_name]
    return any(
        turn is not None and crosses(turn, is_root=False)
        for name in found.stages
        for turn in (STAGES[name].before, STAGES[name].after)
    )


def holds_separations(pass_name: str) -> bool:
    """Whether a pass has a turn that separates its part's pieces, so that its final checks hold
    the pairs of every part's pieces that need a reason."""
    (found,) = [one for one in RECIPE.passes if one.name == pass_name]
    return any(
        turn is not None and separates(turn)
        for name in found.stages
        for turn in (STAGES[name].before, STAGES[name].after)
    )


def the_systems_name(draft: Draft) -> str:
    """The system's name as the one model file at the model's top names it, `""` while there is
    none or more than one."""
    top = [path for path in draft.files if "/" not in path and path != MAGE_FILE]
    return top[0].removesuffix(".sysml") if len(top) == 1 else ""


async def add_ids(tool: OpenSysmlTool, draft: Draft) -> None:
    identified = await tool.add_ids(draft.documents(), project_id=PROJECT, new_id=draft.new_id)
    draft.files.update((document.path, document.text) for document in identified)
    facts = await tool.facts(draft.documents())
    draft.ids = {e.element_id: e.qualified_name for e in facts.elements if e.element_id is not None}


def without_relations(toy: ToyIndex, folder: Path) -> ToyIndex:
    """The toy's index with a copy of its graph, in `folder`, that lacks every relation between
    Billing's code and Payments' (`without_the_relations`)."""
    folder.mkdir()
    return replace(toy, graph_file=without_the_relations(toy.graph_file, folder / "graph.json"))


def spec_summary(inputs: SpecInputs | None) -> object:
    """What the checks are given of the specifications, as a value two builders can be compared
    by: each part's files, problems and runs' verdicts (a run's time is left out), what code
    writes, the cited texts and the test files' reach."""
    if inputs is None:
        return None
    return (
        [
            (
                spec.part,
                spec.module,
                [file.path for file in spec.files],
                spec.problems,
                sorted((run.config, run.outcome, run.violated) for run in spec.runs),
            )
            for spec in inputs.parts
        ],
        dict(inputs.generated),
        dict(inputs.texts),
        {test: dict(reach) for test, reach in inputs.test_reach.items()},
    )


async def assert_the_runner_holds_the_same(
    tool: OpenSysmlTool,
    graph: Graph,
    draft: Draft,
    turn: ToyTurn,
    given: CheckInput,
    published: ModelFacts | None,
) -> None:
    """The runner's own `turn_checks`, run on the draft as the turn left it, gives the exact
    checks the crossings, the separations and the specifications (read and run by the real
    checker) the replay gave them, and finds no problem."""
    seen: list[CheckInput] = []
    real = exact_checks

    def recording(held: CheckInput) -> tuple[Problem, ...]:
        seen.append(held)
        return real(held)

    specs = SpecChecks(
        LocatedSpecChecker(graph.work, java=java()), graph.files, FsFileReader(), FULL
    )
    checks = Checks(
        cast(Any, None),
        graph.files,
        tool,
        cast(Any, None),
        FsFileReader(),
        Plan(STAGES, RECIPE),
        specs,
        Writable(graph.files, tool, specs),
    )
    one = next(one for one in RECIPE.passes if one.name == turn.pass_name)
    with tempfile.TemporaryDirectory() as folder:
        checkout = Path(folder)
        for path, text in draft.files.items():
            (checkout / path).parent.mkdir(parents=True, exist_ok=True)
            (checkout / path).write_text(text, encoding="utf-8")
        with patch.object(checking, "exact_checks", recording):
            problems, _, _ = await checks.turn_checks(
                the_turn(turn),
                one,
                part_of(turn),
                sorted(piece.split("::")[0] for piece in pieces_of(draft, turn)),
                graph.frozen,
                draft.ids,
                folder=str(graph.repository),
                checkout=checkout,
                result={},
                published=published,
            )
    (held,) = seen
    assert (held.crossings, held.separations) == (given.crossings, given.separations), turn.name
    assert held.ways == given.ways, turn.name
    assert spec_summary(held.specifications) == spec_summary(given.specifications), turn.name
    assert render(problems) == "0 problems", (
        f"{turn.name}, as the runner checks it:\n{render(problems)}"
    )


async def replay(
    graph: Graph,
    turns: tuple[ToyTurn, ...],
    *,
    draft: Draft | None = None,
    as_the_runner: bool = False,
    agent: Agent | None = None,
) -> Draft:
    """Plays the turns in order, holding each to its turn's exact checks and each pass to its final
    ones, as the runner does: a turn with ties holds its own part's, and the final checks of a pass
    with such a turn every part's; a turn below the root shown its part's boundary holds that
    part's crossings, and the final checks of a pass with such a turn every part's; a turn shown
    its part's pieces before any tie holds the pairs of them that need a reason (at the nameless
    root, of the system's definition), and the final checks of a pass with such a turn every
    part's. A check that
    finds a problem fails, naming the turn or the pass. The turns go on from `draft`, a model the
    passes before them left, when it is given; a turn with `keeps` is held to what the pass
    before it published. With `as_the_runner`, each turn's checks are also run by the runner
    itself (`turn_checks`) on the same model, and what it gives the checks to hold must be what
    the replay gave them. A turn that generates has code's files of its specifications written
    before its round and after it, and every check from the first Fill on holds the
    specifications, read and run by the real checker. With `agent`, each turn is played as a
    piece of work in a session of the scripted agent (`play_in_a_session`), its exact checks the
    replay's own, on a copy of the draft with the checkout's files; the replay then goes on from
    the checkout's files."""
    tool = await OpenSysmlTool.start()
    specs = Specs.of(graph)

    async def turn_input(on: Draft, turn: ToyTurn, published: ModelFacts | None) -> CheckInput:
        """What the turn's exact checks are given once its agent has played: its scaffolds
        written, the specifications completed, and the draft read."""
        await hooks(tool, on, graph, turn, "scaffolds")
        generates = the_turn(turn).generates
        if generates is not None:
            facts = await tool.facts(on.documents())
            await specs.complete(on, part_of(turn), facts, generates)
        name = turn.path.rsplit("/", 1)[-1] or the_systems_name(on)
        definition = f"{name}::{name}"
        return await check_input(
            tool,
            on,
            graph,
            None if turn.root else definition,
            frozenset() if turn.root else pieces_of(on, turn),
            ties="own part" if the_turn(turn).ties else "none",
            held=held_in(turn.pass_name),
            crossings="own part" if crosses(the_turn(turn), is_root=turn.root) else "none",
            separations="own part" if separates(the_turn(turn)) else "none",
            definition=definition,
            published=published,
            keeps=the_turn(turn).keeps,
            ways_of="own part",
            specs=specs,
            generator=generates or generator_of(turn.pass_name),
        )

    try:
        published = None if draft is None else await tool.facts(draft.documents())
        draft = draft if draft is not None else Draft()
        passes = [turn.pass_name for turn in turns]
        for number, turn in enumerate(turns):
            await hooks(tool, draft, graph, turn, "prepare")
            generates = the_turn(turn).generates
            if generates is not None:
                facts = await tool.facts(draft.documents())
                await specs.complete(draft, part_of(turn), facts, generates)
            if agent is not None:

                async def checks(
                    checkout: Path, turn: ToyTurn = turn, seen: ModelFacts | None = published
                ) -> str:
                    copy = deepcopy(draft)
                    copy.files.update(checkout_files(checkout))
                    return render(exact_checks(await turn_input(copy, turn, seen)))

                await play_in_a_session(tool, graph, draft, turn, checks, agent)
            else:
                play(draft, turn)
            held = held_in(turn.pass_name)
            given = await turn_input(draft, turn, published)
            found = render(exact_checks(given))
            assert found == "0 problems", f"{turn.name}:\n{found}"
            if as_the_runner:
                await assert_the_runner_holds_the_same(tool, graph, draft, turn, given, published)
            if number + 1 == len(turns) or passes[number + 1] != turn.pass_name:
                every: Scope = "every part" if holds_ties(turn.pass_name) else "none"
                crossed: Scope = "every part" if holds_crossings(turn.pass_name) else "none"
                separated: Scope = "every part" if holds_separations(turn.pass_name) else "none"
                final = render(
                    exact_checks(
                        await check_input(
                            tool,
                            draft,
                            graph,
                            None,
                            frozenset(),
                            ties=every,
                            held=held,
                            crossings=crossed,
                            separations=separated,
                            views=True,
                            specs=specs,
                            generator=generator_of(turn.pass_name),
                        )
                    )
                )
                assert final == "0 problems", f"the {turn.pass_name} pass:\n{final}"
                await add_ids(tool, draft)
                published = await tool.facts(draft.documents())
    finally:
        await tool.close()
    return draft


async def compute(graph: Graph, draft: Draft) -> None:
    """The computed passes after the script's, as the runner plays them: each stage's documents
    written from the model's facts, then the pass's final checks, with the model's views
    rendered, then its ids. Each stage is given the specifications as the final checks hold
    them (the real checker's readings and runs), as the runner's `_compute` gives them: the
    verdicts pass attaches them to the model."""
    specs = Specs.of(graph)
    tool = await OpenSysmlTool.start()
    try:
        for one in RECIPE.passes:
            stages = [STAGES[name] for name in one.stages]
            if any(stage.compute is None for stage in stages):
                continue
            for stage in stages:
                assert stage.compute is not None
                documents = draft.documents()
                facts = await tool.facts(documents)
                given = await specs.inputs(
                    draft, facts, only=None, generator=generator_of(one.name)
                )
                draft.files.update((d.path, d.text) for d in stage.compute(facts, documents, given))
            held = held_in(one.name)
            final = render(
                exact_checks(
                    await check_input(
                        tool,
                        draft,
                        graph,
                        None,
                        frozenset(),
                        ties="none",
                        held=held,
                        views=True,
                        specs=specs,
                        generator=generator_of(one.name),
                    )
                )
            )
            assert final == "0 problems", f"the {one.name} pass:\n{final}"
            await add_ids(tool, draft)
    finally:
        await tool.close()


async def whole_model_checks(graph: Graph, draft: Draft, held: frozenset[str]) -> str:
    """The exact checks of the whole draft with the duties `held` and every input the runner's
    builders make for the whole model: every part's pairs, crossings and separations, the
    rendered views, and the specifications read and run by the real checker, rendered."""
    tool = await OpenSysmlTool.start()
    try:
        return render(
            exact_checks(
                await check_input(
                    tool,
                    draft,
                    graph,
                    None,
                    frozenset(),
                    ties="every part",
                    held=held,
                    crossings="every part",
                    separations="every part",
                    views=True,
                    specs=Specs.of(graph),
                    generator=generator_of(RECIPE.passes[-1].name),
                )
            )
        )
    finally:
        await tool.close()


def without(
    turns: tuple[ToyTurn, ...], *texts: str, instead: Mapping[str, str] | None = None
) -> tuple[ToyTurn, ...]:
    """The turns with every line that holds one of `texts` taken out of what they write, and
    every line that holds a key of `instead` replaced by its value."""
    replaced = instead or {}

    def line_of(line: str) -> str:
        if any(text in line for text in texts):
            return ""
        return next((new for old, new in replaced.items() if old in line), line)

    def cut(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: cut(one) for key, one in cast(dict[str, Any], value).items()}
        if not isinstance(value, str):
            return value
        return "".join(line_of(line) for line in value.splitlines(keepends=True))

    return tuple(ToyTurn(turn.name, tuple(cut(step) for step in turn.steps)) for turn in turns)


PAYMENTS_STATES_ITS_CROSSING = (
    '        @Mage::Crossing { other = "Billing::Billing"; direction = "out"; reason = "Checkout '
    'calls billing directly, and no port of Payments carries it."; }\n'
)
"""Payments' crossing to Billing answered by a reason, in place of the port that refers to
Billing's definition: the crossing is answered, and nothing ties the root's pair."""


@pytest.mark.parametrize(
    ("ties", "instead", "failure"),
    [
        pytest.param(
            # the root's `invoicing` connection, and the port of Payments that refers to Billing's,
            # Payments' crossing then stated with a reason, since nothing else answers it
            ("connection invoicing connect payments.invoices to billing.invoices;",),
            {"port invoices : ~Billing::InvoicePort;": PAYMENTS_STATES_ITS_CROSSING},
            r"structure/Bookshop/structure\.after\.0:\n\s*relation-untied Bookshop::Bookshop: The "
            r"code graph relates the pieces Billing \(Billing::Billing\) and Payments "
            r"\(Payments::Payments\)",
            id="the root's pair",
        ),
        pytest.param(
            # Payments' `charging` connection, and the port of Checkout that refers to Gateway's
            (
                "connection charging connect checkout.gateway to gateway.charges;",
                "port gateway : ~Gateway::ChargePort;",
            ),
            {},
            r"structure/Bookshop/Payments/structure\.after\.0:\n\s*relation-untied "
            r"Payments::Payments: The code graph relates the pieces Gateway \(Gateway::Gateway\) "
            r"and Checkout \(Payments::Checkout\)",
            id="a nested part's pair",
        ),
    ],
)
async def test_a_script_that_leaves_a_related_pair_untied_fails_the_replay(
    toy_index: ToyIndex,
    tmp_path: Path,
    ties: tuple[str, ...],
    instead: Mapping[str, str],
    failure: str,
) -> None:
    with pytest.raises(AssertionError, match=failure):
        await replay(Graph.of(toy_index, tmp_path), without(TURNS, *ties, instead=instead))


@pytest.mark.parametrize(
    ("statement", "failure"),
    [
        pytest.param(
            BILLING_CROSSING,
            r"structure/Bookshop/Billing/structure\.before\.0:\n\s*crossing-unanswered "
            r"Billing::Billing: The code graph says Payments::Payments uses Billing::Billing",
            id="Billing's",
        ),
        pytest.param(
            GATEWAY_CROSSING,
            r"structure/Bookshop/Payments/Gateway/structure\.before\.0:\n\s*crossing-unanswered "
            r"Gateway::Gateway: The code graph says Payments::Checkout uses Gateway::Gateway",
            id="Gateway's",
        ),
    ],
)
async def test_a_script_that_leaves_a_crossing_unanswered_fails_the_replay(
    toy_index: ToyIndex, tmp_path: Path, statement: str, failure: str
) -> None:
    with pytest.raises(AssertionError, match=failure):
        await replay(Graph.of(toy_index, tmp_path), without(TURNS, statement.strip()))


@pytest.mark.parametrize(
    ("statement", "failure"),
    [
        pytest.param(
            BOOKSHOP_SEPARATE,
            r"system/@root/system\.before\.0:\n\s*separation-unstated Bookshop::Bookshop: The "
            r"pieces Billing \(Billing::Billing\) and Payments \(Payments::Payments\)",
            id="the system's",
        ),
        pytest.param(
            PAYMENTS_SEPARATE,
            r"structure/Bookshop/Payments/structure\.before\.0:\n\s*separation-unstated "
            r"Payments::Payments: The pieces Gateway \(Gateway::Gateway\) and Checkout "
            r"\(Payments::Checkout\)",
            id="Payments'",
        ),
    ],
)
async def test_a_script_that_leaves_a_pair_that_needs_a_reason_unstated_fails_the_replay(
    toy_index: ToyIndex, tmp_path: Path, statement: str, failure: str
) -> None:
    with pytest.raises(AssertionError, match=failure):
        await replay(Graph.of(toy_index, tmp_path), without(TURNS, statement.strip()))


@pytest.mark.parametrize(
    ("lines", "failure"),
    [
        pytest.param(
            ('@Mage::Realization { path = "tests/test_payments.py"; }',),
            r"verification/Bookshop/Payments/verification\.after\.0:\n\s*"
            r"test-untied tests/test_payments\.py",
            id="a test file of no case",
        ),
        pytest.param(
            ('way = "Gateway::HandleCharge"',),
            r"requirements/Bookshop/requirements\.after\.0:\n\s*"
            r"way-in-uncovered Gateway::HandleCharge",
            id="a way in of no use case",
        ),
    ],
)
async def test_a_script_that_leaves_a_duty_of_step_5_undone_fails_the_replay(
    toy_index: ToyIndex, tmp_path: Path, lines: tuple[str, ...], failure: str
) -> None:
    with pytest.raises(AssertionError, match=failure):
        await replay(Graph.of(toy_index, tmp_path), without(TURNS, *lines))


async def test_no_hook_writes_or_refuses_anything_on_the_toys_own_script(
    toy_index: ToyIndex, tmp_path: Path
) -> None:
    """The toy's agents write every line themselves, so a turn's `scaffolds` and `refusals` add
    nothing and refuse nothing: code only completes what an agent left out. The one write is a
    step file's package, which `prepare` creates before the agent and the agent's whole-file write
    then replaces."""
    draft = await replay(Graph.of(toy_index, tmp_path), TURNS)

    assert {turn: edits for turn, edits in draft.scaffolded.items() if edits} == {}
    assert {turn: sentences for turn, sentences in draft.refused.items() if sentences} == {}
    prepared = [edit for edits in draft.prepared.values() for edit in edits]
    assert prepared
    assert all(
        isinstance(edit, AddPackage) and is_step_file(edit.document, "Bookshop")
        for edit in prepared
    )


@pytest.mark.parametrize(
    ("turns", "lines", "turn", "file", "written"),
    [
        pytest.param(
            STRUCTURE_TURNS,
            ("part billing : Billing::Billing;", "part payments : Payments::Payments;"),
            SYSTEM,
            "Bookshop.sysml",
            ("part billing : Billing::Billing;", "part payments : Payments::Payments;"),
            id="the system's parts tree",
        ),
        pytest.param(
            STRUCTURE_TURNS,
            ("part bookshop : Bookshop::Bookshop;", "part cardProvider : CardProvider;"),
            SYSTEM,
            "Bookshop.sysml",
            ("part bookshop : Bookshop::Bookshop;", "part cardProvider : CardProvider;"),
            id="the system's context",
        ),
        pytest.param(
            STRUCTURE_TURNS,
            ("part checkout : Checkout;", "part gateway : Gateway::Gateway;"),
            PAYMENTS_CUT_TURN,
            "Bookshop/Payments.sysml",
            ("part checkout : Checkout;", "part gateway : Gateway::Gateway;"),
            id="a piece's usage where the cut leaves it out",
        ),
        pytest.param(
            STRUCTURE_TURNS,
            ("port invoices : InvoicePort;",),
            BILLING_CUT_TURN,
            "Bookshop/Billing.sysml",
            ("port invoices : InvoicePort;",),
            id="a port Billing's crossing statement names",
        ),
        pytest.param(
            STRUCTURE_TURNS,
            (
                "connection charging connect checkout.gateway to gateway.charges;",
                "connection invoicing connect payments.invoices to billing.invoices;",
            ),
            None,
            "Bookshop/Payments.sysml",
            ("connect checkout.gateway to gateway.charges;",),
            id="a connection between two pieces that the graph relates",
        ),
        pytest.param(
            TURNS,
            # the cases' `verify` lines name the usage too: a model that names a usage nobody wrote
            # cannot be read, so code could not complete it (the agent writes the usage then)
            (
                "requirement paidOrderIsInvoiced :",
                "satisfy paidOrderIsInvoiced by",
                "verify BookshopRequirements::paidOrderIsInvoiced",
            ),
            ROOT_REQUIREMENTS_TURN,
            "Bookshop/Requirements.sysml",
            (
                "requirement paidOrderIsInvoiced : PaidOrderIsInvoiced",
                "satisfy paidOrderIsInvoiced by",
            ),
            id="a requirement's usage and its satisfy from the typed answers",
        ),
        pytest.param(
            TURNS,
            ("satisfy paidOrderIsInvoiced by", "satisfy cardIsChargedThroughProvider by"),
            ROOT_REQUIREMENTS_TURN,
            "Bookshop/Requirements.sysml",
            ("satisfy paidOrderIsInvoiced by", "satisfy cardIsChargedThroughProvider by"),
            id="a satisfy from the requirements turn's typed answers",
        ),
        pytest.param(
            TURNS,
            (BILLING_VERIFIES.strip(),),
            ROOT_REQUIREMENTS_TURN,
            "Bookshop/BillingVerification.sysml",
            ("verify BookshopRequirements::paidOrderIsInvoiced;",),
            id="a verify from the requirements turn's typed answers",
        ),
    ],
)
async def test_a_line_the_script_leaves_to_code_comes_back_and_the_replay_is_clean(
    toy_index: ToyIndex,
    tmp_path: Path,
    turns: tuple[ToyTurn, ...],
    lines: tuple[str, ...],
    turn: str | None,
    file: str,
    written: tuple[str, ...],
) -> None:
    """With the lines taken out of what the toy's agents write, each turn's hooks, as the runner
    plays them, write the lines again, and every check of the replay passes."""
    draft = await replay(Graph.of(toy_index, tmp_path), without(turns, *lines))

    for line in written:  # the ids pass has put a body in place of each semicolon
        assert line.removesuffix(";") in draft.files[file], line
    if turn is not None:
        assert draft.scaffolded[turn], turn


async def test_a_refusal_of_the_requirements_turn_fails_the_replay_naming_the_turn(
    toy_index: ToyIndex, tmp_path: Path
) -> None:
    """The requirements turn's refusals run on its result, as the gate runs them: a `satisfies`
    entry that names no part the model has fails the replay, and the failure names the turn."""
    (turn,) = REQUIREMENTS_TURNS
    *working, last = turn.steps
    result = last["arguments"]["result"]
    satisfies = [
        {**entry, "by": "Nowhere::Nothing"} if number == 0 else entry
        for number, entry in enumerate(result["satisfies"])
    ]
    bad = replace(turn, steps=(*working, submit({**result, "satisfies": satisfies})))
    script = tuple(bad if t.name == turn.name else t for t in TURNS)

    with pytest.raises(AssertionError, match=rf"{ROOT_REQUIREMENTS_TURN}:\n"):
        await replay(Graph.of(toy_index, tmp_path), script)


BILLING_DOC = "        doc /* Issues an invoice for every order that has been paid. */\n"


async def test_a_script_whose_behavior_turn_changes_what_structure_published_fails_the_replay(
    toy_index: ToyIndex, tmp_path: Path
) -> None:
    (billing,) = [turn for turn in BEHAVIOR_TURNS if turn.name == BILLING_BEHAVIOR_TURN]
    reworded = edit("Bookshop/Billing.sysml", BILLING_DOC, BILLING_DOC.replace("Issues", "Makes"))
    changing = replace(billing, steps=(reworded, *billing.steps))

    with pytest.raises(
        AssertionError,
        match=rf"{BILLING_BEHAVIOR_TURN}:\n\s*published-changed Billing::Billing: ",
    ):
        await replay(Graph.of(toy_index, tmp_path), (*STRUCTURE_TURNS, changing))


async def test_every_turn_of_the_script_passes_its_exact_checks_and_each_pass_its_final_ones(
    toy_index: ToyIndex, tmp_path: Path
) -> None:
    graph = Graph.of(toy_index, tmp_path)
    draft = await replay(graph, TURNS)
    await compute(graph, draft)

    await assert_the_toys_finished_model(graph, draft)


async def test_every_turn_of_the_script_played_in_a_session_passes_its_checks(
    toy_index: ToyIndex, tmp_path: Path
) -> None:
    """The toy through the scripted agent's sessions, MAGE's server and its bridge, with
    `review="all"` and the real OpenSysML, SANY and TLC: each turn a piece of work, reviewed;
    each piece's checks and each pass's final ones are clean, and the finished model is the one the
    replay above leaves."""
    graph = Graph.of(toy_index, tmp_path)
    async with an_agent(tmp_path, placed(SCRIPT, graph.repository)) as agent:
        draft = await replay(graph, TURNS, agent=agent)
    await compute(graph, draft)

    await assert_the_toys_finished_model(graph, draft)
    assert len(calls_of(tmp_path, "session/new")) == 2 * len(TURNS)  # a writer and a reviewer
    assert len(calls_of(tmp_path, "session/prompt")) == 2 * len(TURNS)


def files_under(folder: Path) -> dict[str, bytes]:
    return {
        p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()
    }


async def test_what_an_agent_may_not_see_reaches_no_session_and_no_folder_it_works_in(
    toy_index: ToyIndex, tmp_path: Path
) -> None:
    """On the toy, the system's piece of work in a session of the scripted agent, told every file
    a careless runner might show: the key (in a `.env` the walk does not keep) is in no prompt and
    no answer of MAGE's tools, and in no file of the piece's folders; MAGE does not serve the
    `.env`; a read of it and a write into the repository are refused by MAGE's permission answer;
    the opening packet holds manifest pointers rather than pasted file bodies; and verified tool
    reads serve the kept `AGENTS.md` and `services/billing.py`."""
    graph = Graph.of(toy_index, tmp_path)
    turn = TURNS[0]  # the system's: it reads AGENTS.md and tries the .env
    tries = [
        agent_script.ask("write", f"{MARK}/services/billing.py", expect="refused"),
        agent_script.tool("read", requests=[{"path": ".env"}], expect="does not serve"),
        agent_script.tool("read", requests=[{"path": "AGENTS.md"}], expect="Never print it."),
        agent_script.tool(
            "read", requests=[{"path": "services/billing.py"}], expect="def issue_invoice"
        ),
    ]
    played = {**SCRIPT, turn.name: [[*tries, *SCRIPT[turn.name][0]]]}
    careless = (".env", "AGENTS.md", "services/billing.py")
    folder = tmp_path / "piece"
    request = a_piece_of(turn, graph, folder, code_files=careless)
    laid_out(request.checkout, {MAGE_FILE: MAGE_SYSML})
    laid_out(request.notes_dir, {})
    repository = files_under(graph.repository)

    async with an_agent(tmp_path, placed(played, graph.repository)) as agent:
        result = await agent.runner.run_turn(request, exact_checks=clean)

    assert result.ending == "satisfied", result.objections
    packet, *_ = agent.prompts
    assert "AGENTS.md" in packet  # kept manifest pointer is in the packet
    assert "services/billing.py" in packet
    assert ".env" not in packet  # unkept dotted file is excluded from manifest
    assert "Never print it." not in packet  # bodies are read via tools, never pasted inline
    assert "def issue_invoice" not in packet
    assert any("Never print it." in answer for answer in agent.answers)
    assert any("def issue_invoice" in answer for answer in agent.answers)
    for sent in (*agent.prompts, *agent.answers):
        assert PAYMENT_KEY not in sent
    for path, data in files_under(folder).items():
        assert PAYMENT_KEY.encode() not in data, path
    asked = [(c["ask"], c["target"]) for c in calls_of(tmp_path, "session/request_permission")]
    assert asked == [
        ("write", f"{graph.repository}/services/billing.py"),
        ("read", f"{graph.repository}/.env"),
    ]
    for call in calls_of(tmp_path, "session/request_permission"):
        assert call["chose"] not in ("allow", "always-allow"), call
    assert files_under(graph.repository) == repository


async def clean(_checkout: Path) -> str:
    return "0 problems"


async def assert_the_toys_finished_model(graph: Graph, draft: Draft) -> None:
    """The toy's model as every pass leaves it: its files, its specifications attached, its views
    and traces, the notes, and the whole model clean."""
    assert [document.path for document in draft.documents()] == [
        "Bookshop.sysml",
        "Bookshop/Billing.sysml",
        "Bookshop/BillingVerification.sysml",
        "Bookshop/Payments.sysml",
        "Bookshop/Payments/Gateway.sysml",
        "Bookshop/PaymentsVerification.sysml",
        "Bookshop/Requirements.sysml",
        "Bookshop/Specifications.sysml",
        "Bookshop/Views.sysml",
        MAGE_FILE,
    ]
    assert sorted(path for path in draft.files if path.endswith("Fill.tla")) == FILLS
    # the verdicts pass attaches each module's specification, and writes the trace of the model
    # and each violated verdict's counterexample
    attached = draft.files["Bookshop/Specifications.sysml"]
    for module in ("Billing", "Gateway", "Checkout", "Payments", "Bookshop"):
        assert f"verification def {module}Specification" in attached, module
    assert "@Mage::NotSpecified" not in attached
    # the properties no document states are shown apart from the stated requirements
    assert "view unstatedRequirements :" in draft.files["Bookshop/Views.sysml"]
    assert sorted(path for path in draft.files if path.endswith(".json")) == [
        "Bookshop/Billing/Billing.Billing_concurrent.trace.json",
        "Bookshop/Bookshop.Bookshop_lostReply.trace.json",
        "Bookshop/Bookshop.Bookshop_twoOrders.trace.json",
        "Bookshop/Payments/Gateway/Gateway.Gateway_lostReply.trace.json",
        "Bookshop/Specifications.trace.json",
    ]
    assert sorted(draft.notes) == [
        "AGENTS.md",
        "Bookshop/Billing.md",
        "Bookshop/Payments.md",
        "Bookshop/Payments/Gateway.md",
    ]
    # no duty held means "the caller did not say" (rulings R34): the finished model, with the
    # specifications as the runner gives them, is clean then, as under the last pass's duties
    assert await whole_model_checks(graph, draft, frozenset()) == "0 problems"
    assert await whole_model_checks(graph, draft, held_in(RECIPE.passes[-1].name)) == "0 problems"


BILLING_ISSUE_TIE = "\\* @code IssueInvoice_issue services/billing.py issue_invoice "
BILLING_ISSUE_QUOTE = BILLING_ISSUE_TIE + '"number=f\\"INV-{_counter:05d}\\""'
"""Billing's tie of its `issue` step to the line of `issue_invoice` that numbers the invoice."""


async def test_a_script_whose_fill_paraphrases_a_quote_of_the_code_fails_the_replay(
    toy_index: ToyIndex, tmp_path: Path
) -> None:
    paraphrased = BILLING_ISSUE_TIE + '"the invoice is numbered with the counter"\n'

    with pytest.raises(
        AssertionError,
        match=rf"{BILLING_SPECIFICATION_TURN}:\n\s*"
        r"spec-code-quote Bookshop/Billing/BillingFill\.tla:",
    ):
        await replay(
            Graph.of(toy_index, tmp_path),
            without(TURNS, instead={BILLING_ISSUE_QUOTE: paraphrased}),
        )


VERDICTS = {
    "Billing": ("holds", None),
    "Billing_concurrent": ("violated", "InvoiceNumbersUnique"),
    "Billing_test_numbered": ("violated", "NotOutcome_numbered"),
    "Gateway": ("holds", None),
    "Gateway_lostReply": ("violated", "AtMostOneTakePerRequest"),
    "Gateway_twoCharges": ("holds", None),
    "Checkout": ("holds", None),
    "Checkout_twoOrders": ("holds", None),
    "Checkout_test_charged": ("violated", "NotOutcome_charged"),
    "Checkout_test_refunded": ("violated", "NotOutcome_refunded"),
    "Payments": ("holds", None),
    "Bookshop": ("holds", None),
    "Bookshop_lostReply": ("violated", "Gateway_AtMostOneTakePerRequest"),
    "Bookshop_twoOrders": ("violated", "Billing_InvoiceNumbersUnique"),
}
"""What each check of the toy's specifications finds: every base holds; each scenario breaks the
property the spike found (two calls of `issue_invoice` at once number two invoices alike; a lost
reply retried takes a card twice; two orders at once race for the invoice counter), a finding of
the model; the scenarios of two writers that shared state owes (Gateway's ledger, Checkout's record
of answers; rulings R43) hold; and each test outcome is reached (its negation violated)."""


async def test_the_specification_pass_holds_every_base_and_finds_the_spikes_scenarios_violated(
    toy_index: ToyIndex, tmp_path: Path
) -> None:
    graph = Graph.of(toy_index, tmp_path)
    draft = await replay(graph, TURNS)

    tool = await OpenSysmlTool.start()
    try:
        facts = await tool.facts(draft.documents())
    finally:
        await tool.close()
    specified = await Specs.of(graph).inputs(
        draft, facts, only=None, generator=generator_of("specification")
    )
    assert specified is not None
    found = {
        run.config: (run.outcome, run.violated) for spec in specified.parts for run in spec.runs
    }
    assert found == VERDICTS
    for spec in specified.parts:  # every step of the model is taken in its part's base run
        assert spec.reading is not None
        (agent,) = [op.calls for op in spec.reading.operators if op.name == "AgentNext"]
        (base,) = [run for run in spec.runs if run.config == spec.module]
        untaken = {action for action, count in base.coverage.items() if count == 0}
        assert untaken <= {*agent, "AgentNext"}, spec.module  # Checkout's is `FALSE`
    # the agent's lost reply is an assumption: taken under its scenario, never in the base run
    runs = {run.config: run for spec in specified.parts for run in spec.runs}
    assert runs["Gateway"].coverage["Post_ReplyLost"] == 0
    assert runs["Gateway_lostReply"].coverage["Post_ReplyLost"] > 0


async def test_the_runner_holds_every_turn_of_the_toys_script_what_the_replay_holds_it(
    toy_index: ToyIndex, tmp_path: Path
) -> None:
    """The replay is the runner's twin: for every turn of the script the runner's own checks are
    given the crossings, the separations and the specifications the replay gave its checks, with
    the same graph and model, the root's specification turn included; and for every pass the
    runner holds in its final checks what the replay holds."""
    await replay(Graph.of(toy_index, tmp_path), TURNS, as_the_runner=True)

    plan = Plan(STAGES, RECIPE)
    for one in RECIPE.passes:
        assert plan.holds_crossings(one) == holds_crossings(one.name), one.name
        assert plan.holds_separations(one) == holds_separations(one.name), one.name


STEP_5_TURNS = VERIFICATION_TURNS + REQUIREMENTS_TURNS


def after(ending: tuple[ToyTurn, ...]) -> tuple[ToyTurn, ...]:
    """The agent passes an engine plays after an ending of the behavior pass: the verification
    and requirements passes, and the ending's own specification pass."""
    if ending == BESIDE_REQUEST_TURNS:
        return STEP_5_TURNS + BESIDE_SPECIFICATION_TURNS
    assert ending == ACROSS_REQUEST_TURNS
    return STEP_5_TURNS + ACROSS_SPECIFICATION_TURNS


SCRIPTS = {
    "the toy's": TURNS,
    "a request beside": STRUCTURE_TURNS + BESIDE_REQUEST_TURNS + after(BESIDE_REQUEST_TURNS),
    "a request across": STRUCTURE_TURNS + ACROSS_REQUEST_TURNS + after(ACROSS_REQUEST_TURNS),
}
"""Every script an engine plays: the toy's, and the two endings of the behavior pass with a
request, each followed by the passes after it."""


@pytest.mark.parametrize("script", SCRIPTS.values(), ids=SCRIPTS.keys())
def test_every_turn_ends_with_its_stages_result(script: tuple[ToyTurn, ...]) -> None:
    for turn in script:
        *_, last = turn.steps
        assert last["kind"] == "tool", turn.name
        assert last["name"] == "submit", turn.name
        the_turn(turn).result_type.model_validate(last["arguments"]["result"])


def test_the_script_an_engine_plays_is_the_turns_of_the_recipes_agent_passes_in_its_order() -> None:
    """The verdicts and views passes are computed, so the script has no turn of them."""
    assert TURNS == (
        STRUCTURE_TURNS
        + BEHAVIOR_TURNS
        + VERIFICATION_TURNS
        + REQUIREMENTS_TURNS
        + SPECIFICATION_TURNS
    )
    computed = {name for name, stage in STAGES.items() if stage.compute is not None}
    assert list(dict.fromkeys(turn.pass_name for turn in TURNS)) == [
        one.name for one in RECIPE.passes if not set(one.stages) <= computed
    ]
    assert [one.name for one in RECIPE.passes if set(one.stages) <= computed] == [
        "verdicts",
        "views",
    ]


FILLS = [
    "Bookshop/Billing/BillingFill.tla",
    "Bookshop/BookshopFill.tla",
    "Bookshop/Payments/CheckoutFill.tla",
    "Bookshop/Payments/Gateway/GatewayFill.tla",
    "Bookshop/Payments/PaymentsFill.tla",
]
"""The agents' files of the specification pass: one per module, Checkout's (a piece modelled in
place) written by Payments' turn beside Payments' own."""


def test_the_specification_turns_are_played_pieces_before_the_part_above() -> None:
    assert [t.name for t in SPECIFICATION_TURNS] == [
        BILLING_SPECIFICATION_TURN,
        GATEWAY_SPECIFICATION_TURN,
        PAYMENTS_SPECIFICATION_TURN,
        ROOT_SPECIFICATION_TURN,
    ]


def test_the_toys_fills_are_the_files_its_specification_turns_write() -> None:
    assert sorted(the_toys_fills()) == FILLS
    assert the_toys_fills()["Bookshop/Payments/CheckoutFill.tla"].startswith(
        "---- MODULE CheckoutFill ----\n"
    )
    assert not [path for path in the_toys_finished_model() if not path.endswith(".sysml")]


def test_the_verification_turns_are_played_pieces_before_the_part_above() -> None:
    assert [t.name for t in VERIFICATION_TURNS] == [
        BILLING_VERIFICATION_TURN,
        PAYMENTS_VERIFICATION_TURN,
    ]
    assert [t.name for t in REQUIREMENTS_TURNS] == [ROOT_REQUIREMENTS_TURN]


def test_the_turns_with_nothing_to_do_are_not_played() -> None:
    """MAGE skips them (`Turn.runs_when`): Billing and Gateway have no pieces to connect, and
    Gateway and the system no test file of their own."""
    played = {turn.name for turn in TURNS}
    skipped = {
        BILLING_CONNECT_TURN,
        BILLING_AGAIN_CONNECT_TURN,
        GATEWAY_CONNECT_TURN,
        GATEWAY_VERIFICATION_TURN,
        ROOT_VERIFICATION_TURN,
    }
    assert not played & skipped


def test_the_behavior_turns_are_played_pieces_before_the_part_above() -> None:
    assert [t.name for t in BEHAVIOR_TURNS] == [
        BILLING_BEHAVIOR_TURN,
        GATEWAY_BEHAVIOR_TURN,
        PAYMENTS_BEHAVIOR_TURN,
        ROOT_BEHAVIOR_TURN,
    ]


def test_a_behavior_turn_has_a_conversation_of_its_pass() -> None:
    by_name = {t.name: t.conversation for t in BEHAVIOR_TURNS}
    assert by_name[GATEWAY_BEHAVIOR_TURN] == "behavior/Bookshop/Payments/Gateway"
    assert by_name[ROOT_BEHAVIOR_TURN] == "behavior/@root"
    assert {t.conversation for t in STRUCTURE_TURNS} == {
        "@root",
        "Bookshop/Billing",
        "Bookshop/Payments",
        "Bookshop/Payments/Gateway",
    }


def test_the_toys_finished_model_is_the_structure_passs() -> None:
    assert "action def" not in "".join(the_toys_model().values())


TWO_ACTIONS = """\
package P {
    action def First {
        doc /* Waits for r { and sends it on; a send of its own. */
        @Mage::Realization { path = "a.py"; }
        action a send new Item(x = 1) via left;
        action b accept r : R via right;
    }
    action def Second {
        action c send new Item(x = 2) via left;
    }
}
"""


def test_an_action_body_is_the_text_of_its_action_definition_up_to_its_closing_brace() -> None:
    body = action_body(TWO_ACTIONS, "First")

    assert 'path = "a.py"' in body  # a block inside the action does not end it
    assert "action b accept r : R via right;" in body
    assert "Second" not in body
    assert "action c" not in body


def test_an_action_body_of_a_name_that_is_no_action_definition_is_refused() -> None:
    with pytest.raises(ValueError, match="no action def Third"):
        action_body(TWO_ACTIONS, "Third")


def test_sends_are_the_send_statements_of_an_action_whole() -> None:
    assert sends(action_body(TWO_ACTIONS, "First")) == ["send new Item(x = 1) via left;"]
    assert sends(action_body(TWO_ACTIONS, "Second")) == ["send new Item(x = 2) via left;"]


async def test_the_behavior_turns_pass_their_exact_checks_and_the_passs_final_ones(
    toy_index: ToyIndex, tmp_path: Path
) -> None:
    draft = await replay(Graph.of(toy_index, tmp_path), STRUCTURE_TURNS + BEHAVIOR_TURNS)

    payments = draft.files["Bookshop/Payments.sysml"]
    assert "action def ChargeOrder" in payments
    assert "action def Refund" in payments
    assert "bind checkout.paymentRequests = paymentRequests;" in payments
    assert "bind checkout.invoices = invoices;" in payments
    assert "bind payments.paymentRequests = paymentRequests;" in draft.files["Bookshop.sysml"]
    assert "action def IssueInvoice" in draft.files["Bookshop/Billing.sysml"]
    assert "action def HandleCharge" in draft.files["Bookshop/Payments/Gateway.sysml"]
    assert "via invoices" in action_body(payments, "ChargeOrder")
    assert "via invoices" not in action_body(payments, "Refund")


async def test_the_behavior_pass_holds_a_connection_the_graph_no_longer_backs(
    toy_index: ToyIndex, tmp_path: Path
) -> None:
    structure = await replay(Graph.of(toy_index, tmp_path / "real"), STRUCTURE_TURNS)
    changed = without_relations(toy_index, tmp_path / "changed")
    # with the relations gone, Billing has no crossing from Payments, and its statement of one
    # would be unneeded: Billing's agent takes it out, as the exact checks tell it to
    billing = structure.files["Bookshop/Billing.sysml"]
    assert billing.count(BILLING_CROSSING) == 1
    structure.files["Bookshop/Billing.sysml"] = billing.replace(BILLING_CROSSING, "")

    with pytest.raises(
        AssertionError,
        match=r"behavior/Bookshop/behavior\.after\.0:\n\s*connection-unbacked "
        r"Bookshop::Bookshop::invoicing",
    ):
        await replay(Graph.of(changed, tmp_path / "changed"), BEHAVIOR_TURNS, draft=structure)


SETTLED_REQUEST = {
    "element": "Billing::InvoicePort",
    "direction": "in",
    "item": "settled",
    "item_type": "Billing::SettledAmount",
}
"""What each ending's asker asks of Billing, in its result's `requests`."""

ENDINGS = [
    pytest.param(
        BESIDE_REQUEST_TURNS, PAYMENTS_BEHAVIOR_TURN, "Payments::ChargeOrder", id="beside"
    ),
    pytest.param(ACROSS_REQUEST_TURNS, GATEWAY_BEHAVIOR_TURN, "Gateway::HandleCharge", id="across"),
]


@pytest.mark.parametrize(("ending", "asker", "asked_by"), ENDINGS)
async def test_an_ending_with_a_request_replays_clean(
    ending: tuple[ToyTurn, ...], asker: str, asked_by: str, toy_index: ToyIndex, tmp_path: Path
) -> None:
    """Each turn of the ending passes its checks and the pass its final ones, the computed passes
    after them included, the model ends with the item, the action that asked sends it, and no
    notes file holds a request."""
    graph = Graph.of(toy_index, tmp_path)
    draft = await replay(graph, STRUCTURE_TURNS + ending + after(ending))
    await compute(graph, draft)

    assert "item def SettledAmount" in draft.files["Bookshop/Billing.sysml"]
    where = (
        "Bookshop/Payments.sysml"
        if asker == PAYMENTS_BEHAVIOR_TURN
        else ("Bookshop/Payments/Gateway.sysml")
    )
    action = asked_by.split("::")[1]
    assert any(
        "Billing::SettledAmount" in one for one in sends(action_body(draft.files[where], action))
    )
    assert [file for file, text in draft.notes.items() if "## Open requests" in text] == []
    # the verdicts pass states why Billing, which the request changed, has no specification
    attached = draft.files["Bookshop/Specifications.sysml"]
    assert (
        f'@Mage::NotSpecified about Billing::Billing {{ reason = "{CHANGED_BY_THE_REQUEST}"; }}'
        in attached
    )
    if ending == BESIDE_REQUEST_TURNS:
        # Payments composes Gateway alone: its case is attached to Gateway's way in only, and
        # neither the marks nor the trace name Checkout, which is stated not specified
        assert "verification def PaymentsSpecification" in attached
        payments = [line for line in attached.splitlines() if 'module = "Payments"' in line]
        abouts = {
            line.split(" about ", 1)[1].split(" ", 1)[0] for line in payments if " about " in line
        }
        assert "Gateway::HandleCharge" in abouts
        assert not {"Payments::ChargeOrder", "Payments::Refund"} & abouts
        assert "@Mage::NotSpecified about Payments::Checkout" in attached
        assert "Checkout" not in draft.files["Bookshop/Specifications.trace.json"]


@pytest.mark.parametrize(("ending", "asker", "asked_by"), ENDINGS)
def test_the_asking_turn_gives_the_request_in_its_result(
    ending: tuple[ToyTurn, ...], asker: str, asked_by: str
) -> None:
    (turn,) = [one for one in ending if one.name == asker]
    *_, last = turn.steps

    assert last["arguments"]["result"]["requests"] == [{**SETTLED_REQUEST, "asked_by": asked_by}]


@pytest.mark.parametrize(("ending", "asker", "asked_by"), ENDINGS)
def test_no_turn_of_an_ending_routes_copies_or_clears_a_request_by_hand(
    ending: tuple[ToyTurn, ...], asker: str, asked_by: str
) -> None:
    """MAGE carries a request: no result names a piece to carry it, and no call touches a notes
    file that holds one."""
    for turn in ending:
        *working, last = turn.steps
        assert last["arguments"]["result"].get("again") == [], turn.name
        assert "Open requests" not in repr(working), turn.name


async def test_the_step_5_passes_leave_cases_use_cases_and_cited_requirements_and_a_gap(
    toy_index: ToyIndex, tmp_path: Path
) -> None:
    """Each test file is realized by its part's case, which cites the lines its tests observe on,
    each way in is a step or stated as no use case, and each requirement quotes the requirements
    document or, for the refund answered as done, the line of its test that observes it; the
    refund through the card provider, which no test checks, is left unverified, and the findings
    say so."""
    graph = Graph.of(toy_index, tmp_path)
    draft = await replay(graph, TURNS)

    tool = await OpenSysmlTool.start()
    try:
        facts = await tool.facts(draft.documents())
    finally:
        await tool.close()
    test_reach, texts = await graph.case_inputs(facts, draft.documents(), held_in("requirements"))
    assert test_reach is not None
    assert set(texts) == {"docs/requirements.md", "tests/test_billing.py", "tests/test_payments.py"}
    cases = {case.qualified_name: case for case in facts.cases}
    assert {name: (case.subject, case.verifies) for name, case in cases.items()} == {
        "BillingVerification::InvoiceNumbering": (
            "Billing::Billing",
            ("BookshopRequirements::PaidOrderIsInvoiced",),
        ),
        "PaymentsVerification::ChargingAndRefunding": (
            "Payments::Checkout",  # its tests reach only the piece's files
            (
                "BookshopRequirements::CardIsChargedThroughProvider",
                "BookshopRequirements::PaidOrderIsInvoiced",
                "BookshopRequirements::RefundIsAnsweredDone",
            ),
        ),
        "BookshopRequirements::PayForAnOrder": ("Bookshop::Bookshop", ()),
        "BookshopRequirements::RefundACharge": ("Bookshop::Bookshop", ()),
    }
    assert cases["BookshopRequirements::PayForAnOrder"].steps == ("Payments::ChargeOrder",)
    assert cases["BookshopRequirements::RefundACharge"].actors == (
        "BookshopContext::CardProvider",
        "BookshopContext::PaymentRequester",
    )
    assert {(s.way, bool(s.reason.strip())) for s in facts.not_use_cases} == {
        ("Billing::IssueInvoice", True),
        ("Gateway::HandleCharge", True),
    }
    found = findings(
        facts,
        graph.frozen.tests,
        test_reach,
        graph=await graph.files.code_graph(graph.frozen),
    )
    assert found.unverified == ("BookshopRequirements::ChargeCanBeRefunded",)
    assert (found.unsatisfied, found.verifying_nothing) == ((), ())
    assert found.unreached == ("Gateway::Gateway",)  # Payments' test stands in for its client


async def test_owed_items_matches_pre_tlc_turn_checks_and_gate_split_on_the_toy(
    toy_index: ToyIndex, tmp_path: Path
) -> None:
    """Toy parity: `Gate.owed_items` -> `Work.owed_items` -> MCP `owed_items` matches pre-TLC
    `turn_checks(tlc=False, cached_tlc=False)` passed through `gate.split`, expires its cursor on
    checkout edit, and reports `unreadable_checkout` on syntax error."""
    import json
    from functools import partial

    from mage_infra.agents import image
    from mage_infra.agents.record import Record
    from mage_infra.agents.work import Functions, Work
    from mage_infra.mcp.tools import WORK_TOOLS, Caller
    from mage_modeling.derivation.gating import Gate
    from mage_modeling.derivation.model_files import gated_path
    from mage_modeling.derivation.turn_evidence import Evidence
    from mage_modeling.gate import split

    graph = Graph.of(toy_index, tmp_path)
    turn = next(t for t in TURNS if t.name == PAYMENTS_CUT_TURN)
    one = next(p for p in RECIPE.passes if p.name == turn.pass_name)
    stage_turn = the_turn(turn)
    part = part_of(turn)
    request = a_piece_of(turn, graph, tmp_path / "piece", code_files=("services/payments/api.py",))

    # Seed checkout from the toy's system model with a missing doc so an owed item is present.
    sysml = await OpenSysmlTool.start()
    try:
        models_dir = tmp_path / "models"
        from datetime import UTC, datetime

        from mage_core.testing.clock import FakeClock
        from mage_core.testing.modelstore import FakeModelStore
        from mage_core.testing.repositories import FakeRepositoryStore

        clock = FakeClock(datetime(2026, 12, 5, 10, 0, tzinfo=UTC))
        models = FakeModelStore(models_dir, clock=clock)
        repos = FakeRepositoryStore()
        plan = Plan(STAGES, RECIPE, frozenset({"mage-spec-generation", "mage-code-analysis"}))
        reader = FsFileReader()
        spec_checks = SpecChecks(Specs.of(graph).checker, graph.files, reader, FULL)
        writable = Writable(graph.files, sysml, spec_checks)
        checks = Checks(models, graph.files, sysml, repos, reader, plan, spec_checks, writable)
        gate = Gate(
            models,
            graph.files,
            sysml,
            repos,
            checks,
            writable,
            Evidence(graph.files, reader, sysml, spec_checks),
        )
        draft = await replay(graph, (TURNS[0],))
        await graph.files.write_model_files(request.checkout, draft.documents())
        payments_path = request.checkout / "Bookshop" / "Payments.sysml"
        payments_path.write_text(
            payments_path.read_text(encoding="utf-8").replace("doc /* ", "// "),
            encoding="utf-8",
        )

        ids_before: dict[str, str] = {}
        held = (stage_turn, one, part, (), graph.frozen, ids_before, str(graph.repository))
        problems, facts, documents = await checks.turn_checks(
            *held[:6], folder=held[6], checkout=request.checkout, tlc=False, cached_tlc=False
        )
        assert facts is not None
        expected = split(
            problems,
            packages={
                e.qualified_name: e.document
                for e in facts.elements
                if e.kind == "package" and "::" not in e.qualified_name
            },
            part_path=gated_path(part, documents),
            writable=await writable.agent_writable(stage_turn, part, one, (), request.checkout),
        )

        work = Work(
            request,
            Functions(
                clean_checks := partial(gate.check_turn, *held),
                None,
                None,
                owed_items=partial(gate.owed_items, *held),
            ),
            Record(request.message_id, request.thread_id),
            before=image.take(request.checkout),
            tool_wait_s=45.0,
        )
        del clean_checks
        (owed_tool,) = (t for t in WORK_TOOLS if t.name == "owed_items")
        raw = await owed_tool.handler(
            Caller("work", work), owed_tool.arguments.model_validate({"limit": 1})
        )
        assert isinstance(raw, str)
        page1 = json.loads(raw)
        assert page1["status"] == "ok"
        assert page1["computed_without"] == ["tlc"]
        assert page1["total_count"] == len(expected.mine) >= 2
        assert page1["items"][0]["code"] == expected.mine[0].code
        assert page1["next_cursor"] is not None

        # Checkout edit expires the cursor.
        payments_path = request.checkout / "Bookshop" / "Payments.sysml"
        payments_path.write_text(payments_path.read_text() + "// edit\n", encoding="utf-8")
        expired = json.loads(
            str(
                await owed_tool.handler(
                    Caller("work", work),
                    owed_tool.arguments.model_validate(
                        {"limit": 1, "cursor": page1["next_cursor"]}
                    ),
                )
            )
        )
        assert expired["status"] == "cursor_expired"

        # Syntax error triggers unreadable_checkout.
        payments_path.write_text("package Payments { broken", encoding="utf-8")
        unreadable = json.loads(
            str(
                await owed_tool.handler(
                    Caller("work", work), owed_tool.arguments.model_validate({})
                )
            )
        )
        assert unreadable["status"] == "unreadable_checkout"
        assert unreadable["total_count"] >= 1
    finally:
        await sysml.close()


# An item a port lacks, of a definition the system's file declares (`mtk-r1u.66`): the toy's
# structure altered to a real run's shape, the card provider's port definition declared with no
# item in the context package of `Bookshop.sysml` and Payments' port `provider` typed by it. The
# path the refusal names (take the steps out, ask in `requests`) ends: each turn's checks and
# hooks pass, the request goes to the system's turn, and its answer back to Payments.

PROVIDER_PORT = "BookshopContext::CardProviderPort"
PROVIDER_DOC = (
    "        doc /* Charges and refunds sent to the card provider, and their outcomes. */\n"
)
PROVIDER_EMPTY = PROVIDER_DOC + "    }\n"
PROVIDER_ANSWERED = (
    PROVIDER_DOC
    + "        in item request : Payments::CardRequest;\n"
    + "        out item result : Payments::ChargeResult;\n"
    + "    }\n"
)
CARD_PROVIDER = "    part def CardProvider {\n"
SYSTEM_PAYMENTS = "        part payments : Payments::Payments;\n"
CONTEXT_PROVIDER = "        part cardProvider : CardProvider;\n"
PAYMENTS_INVOICES = "        port invoices : ~Billing::InvoicePort;\n"
PAYMENTS_FILE = "Bookshop/Payments.sysml"
PAYMENTS_PART = PartRef("Bookshop/Payments", PAYMENTS_FILE, False)
SYSTEM_PART = PartRef("Bookshop", "Bookshop.sysml", True)
CARD_ITEMS = """\
package Payments {
    item def CardRequest {
        doc /* A charge or a refund the provider is asked for. */
        attribute amount : ScalarValues::Real;
    }

    item def ChargeResult {
        doc /* Whether the provider took it. */
        attribute ok : ScalarValues::Boolean;
    }

"""


def the_provider_request(
    direction: str, item: str, item_type: str, asked_by: str
) -> dict[str, str]:
    return {
        "element": PROVIDER_PORT,
        "direction": direction,
        "item": item,
        "item_type": item_type,
        "asked_by": asked_by,
    }


PROVIDER_REQUESTS: list[dict[str, str]] = [
    the_provider_request("in", "request", "Payments::CardRequest", "Payments::ChargeOrder"),
    the_provider_request("in", "request", "Payments::CardRequest", "Payments::Refund"),
    the_provider_request("out", "result", "Payments::ChargeResult", "Payments::ChargeOrder"),
    the_provider_request("out", "result", "Payments::ChargeResult", "Payments::Refund"),
]
NOTHING_ASKED: dict[str, object] = {"summary": "Done.", "again": [], "requests": [], "declined": []}


def the_structure_with_the_provider() -> dict[str, str]:
    """The toy's model as the structure pass leaves it, with the provider's port definition, its
    usage at the card provider, the system's own port and Payments' port typed by it."""
    model = the_toys_model()
    model = edited(
        model,
        "Bookshop.sysml",
        CARD_PROVIDER,
        f"    port def CardProviderPort {{\n{PROVIDER_EMPTY}\n"
        f"{CARD_PROVIDER}        port api : CardProviderPort;\n",
    )
    model = edited(
        model,
        "Bookshop.sysml",
        SYSTEM_PAYMENTS,
        f"{SYSTEM_PAYMENTS}        port provider : ~{PROVIDER_PORT};\n"
        "        bind payments.provider = provider;\n",
    )
    model = edited(
        model,
        "Bookshop.sysml",
        CONTEXT_PROVIDER,
        f"{CONTEXT_PROVIDER}        connection cardProviderLink connect bookshop.provider to "
        "cardProvider.api;\n",
    )
    return edited(
        model,
        PAYMENTS_FILE,
        PAYMENTS_INVOICES,
        f"{PAYMENTS_INVOICES}        port provider : ~{PROVIDER_PORT};\n",
    )


def the_turn_named(name: str) -> ToyTurn:
    (turn,) = [turn for turn in BEHAVIOR_TURNS if turn.name == name]
    return turn


def payments_asking() -> ToyTurn:
    """Payments' turn as the toy plays it, with the items it needs declared in its own file and,
    in place of steps through `provider`, the four requests: one item for each direction, for
    each of its two actions."""
    *working, _ = the_turn_named(PAYMENTS_BEHAVIOR_TURN).steps
    return ToyTurn(
        PAYMENTS_BEHAVIOR_TURN,
        (
            *working,
            edit(PAYMENTS_FILE, "package Payments {\n", CARD_ITEMS),
            behavior_result("Payments asks for the provider's items.", requests=PROVIDER_REQUESTS),
        ),
    )


def the_system_answering() -> ToyTurn:
    *working, _ = the_turn_named(ROOT_BEHAVIOR_TURN).steps
    return ToyTurn(
        ROOT_BEHAVIOR_TURN,
        (
            *working,
            edit("Bookshop.sysml", PROVIDER_EMPTY, PROVIDER_ANSWERED),
            behavior_result("CardProviderPort has the two items Payments asked for."),
        ),
    )


def payments_using_the_answer() -> ToyTurn:
    """Payments run again with the answer: Checkout's port `provider`, bound to Payments', and
    a send of the request and an accept of the result in each action."""
    asked = "        action takeOutcome accept ok : ScalarValues::Boolean via gateway;\n"
    through = (
        "        action askProvider send new CardRequest(amount = {amount}) via provider;\n"
        "        action takeProvider accept result : ChargeResult via provider;\n"
    )
    ordered = (
        "        first {ask} then askProvider;\n"
        "        first askProvider then takeProvider;\n"
        "        first takeProvider then takeOutcome;\n"
    )
    gateway = "        in port gateway : ~Gateway::ChargePort;\n"
    provider = f"        in port provider : ~{PROVIDER_PORT};\n"
    return ToyTurn(
        "behavior/Bookshop/Payments/behavior.after.1",
        (
            edit(
                PAYMENTS_FILE,
                "        port paymentRequests : PaymentRequestsPort;\n        perform",
                "        port paymentRequests : PaymentRequestsPort;\n"
                f"        port provider : ~{PROVIDER_PORT};\n        perform",
            ),
            edit(
                PAYMENTS_FILE,
                "            in port invoices = Checkout::invoices;\n",
                "            in port invoices = Checkout::invoices;\n"
                "            in port provider = Checkout::provider;\n",
            ),
            edit(
                PAYMENTS_FILE,
                "            in port gateway = Checkout::gateway;\n        }\n",
                "            in port gateway = Checkout::gateway;\n"
                "            in port provider = Checkout::provider;\n        }\n",
            ),
            edit(
                PAYMENTS_FILE,
                "        bind checkout.invoices = invoices;\n",
                "        bind checkout.invoices = invoices;\n"
                "        bind checkout.provider = provider;\n",
            ),
            edit(
                PAYMENTS_FILE,
                PAYMENTS_INVOICES.replace("port", "in port"),
                PAYMENTS_INVOICES.replace("port", "in port") + provider,
            ),
            edit(
                PAYMENTS_FILE,
                f"{gateway}        action takeRequest",
                f"{gateway}{provider}        action takeRequest",
            ),
            edit(
                PAYMENTS_FILE,
                f"{asked}        decide charged;\n",
                through.format(amount="takeOrder.order.total")
                + asked
                + "        decide charged;\n",
            ),
            edit(
                PAYMENTS_FILE,
                f"{asked}        action answer",
                through.format(amount="takeRequest.request.amount")
                + asked
                + "        action answer",
            ),
            edit(
                PAYMENTS_FILE,
                "        first askCharge then takeOutcome;\n",
                ordered.format(ask="askCharge"),
            ),
            edit(
                PAYMENTS_FILE,
                "        first askRefund then takeOutcome;\n",
                ordered.format(ask="askRefund"),
            ),
            behavior_result("ChargeOrder and Refund send the request and take the result."),
        ),
    )


async def refusal_of(
    graph: Graph, draft: Draft, part: PartRef, own: Sequence[Mapping[str, object]]
) -> tuple[str, ...]:
    """What the gate's refusal says of a round of `part` given the requests `own` as its own,
    over `draft` as the real tool reads it."""
    documents = draft.documents()
    tool = await OpenSysmlTool.start()
    try:
        facts = await tool.facts(documents)
    finally:
        await tool.close()
    return answer_refusal(
        ScaffoldInput(
            part, facts, tuple(documents), graph.frozen.tests, None, None, NOTHING_ASKED, tuple(own)
        )
    )


async def test_an_item_a_definition_of_the_systems_file_lacks_is_asked_of_the_system(
    toy_index: ToyIndex, tmp_path: Path
) -> None:
    graph = Graph.of(toy_index, tmp_path)
    structure = the_structure_with_the_provider()
    assert await whole_model_checks(graph, Draft(dict(structure)), held_in("structure")) == (
        "0 problems"
    )
    turns = (
        the_turn_named(BILLING_BEHAVIOR_TURN),
        the_turn_named(GATEWAY_BEHAVIOR_TURN),
        payments_asking(),
    )

    async def played(*more: ToyTurn) -> Draft:
        """The behavior pass up to `more`, each turn held to its checks and hooks, and the pass
        to its final checks (played from the structure each time, so no turn sees ids)."""
        return await replay(graph, (*turns, *more), draft=Draft(dict(structure)))

    asked = await played()
    tool = await OpenSysmlTool.start()
    try:
        facts = await tool.facts(asked.documents())
    finally:
        await tool.close()
    carried = asked_in({"requests": PROVIDER_REQUESTS}, PAYMENTS_PART, facts)
    assert {request.owner for request in carried} == {SYSTEM_PART.path}
    assert len(route(carried, PAYMENTS_PART.path).up) == 4
    given = [request.to_json() for request in route(carried, SYSTEM_PART.path).own]
    assert len(given) == 4
    unanswered = await refusal_of(graph, asked, SYSTEM_PART, given)
    assert len(unanswered) == 4
    assert all("still lacks" in sentence for sentence in unanswered)

    answered = await played(the_system_answering())
    assert await refusal_of(graph, answered, SYSTEM_PART, given) == ()
    back = [request.done() for request in carried]
    assert {piece: len(r) for piece, r in route(back, SYSTEM_PART.path).down.items()} == {
        "Payments": 4
    }
    returned = [request.to_json() for request in route(back, PAYMENTS_PART.path).own]
    assert len(await refusal_of(graph, answered, PAYMENTS_PART, returned)) == 4  # not used yet

    used = await played(the_system_answering(), payments_using_the_answer())
    assert await refusal_of(graph, used, PAYMENTS_PART, returned) == ()
