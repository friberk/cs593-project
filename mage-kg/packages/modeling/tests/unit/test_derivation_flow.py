"""The runner on the toy's shape: a system `Bookshop` with `Billing` and `Payments`, where
`Payments` cuts off `Gateway` and models `Checkout` in place.

Everything runs on fakes: the job runner, the agents (scripted per turn), the model store, the
SysML tool and the run files.
"""

import asyncio
import hashlib
import json
import logging
import posixpath
import re
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Any, Literal, cast

import pytest
from mage_core.agents import (
    AgentRateLimited,
    AgentUnavailable,
    CallSliceQuery,
    CheckoutText,
    CheckReport,
    EvidenceQuery,
    ExactChecks,
    GraphContextQuery,
    Opened,
    OwedItemsQuery,
    ResultRules,
    SpecVerdicts,
    StructuredExactChecks,
    TurnEnding,
    TurnRequest,
    TurnResult,
    Usage,
)
from mage_core.errors import ToolFailed
from mage_core.events import EventType
from mage_core.index.excerpt import VerifiedText
from mage_core.index.graph import CodeGraph, GraphNode, GraphRelation, NodeExit, NodeObservation
from mage_core.jobs import Flow, FlowBody, FlowContext, JobDefinition
from mage_core.json import JsonValue
from mage_core.modelstore import CheckpointMetadata, ModelVersion, ModelVersionId
from mage_core.recorder import RunRecorder
from mage_core.repositories import Repository
from mage_core.runfiles import (
    Crossing,
    FileNodes,
    FrozenIndex,
    PairRelations,
    RelationExample,
    TurnObjections,
)
from mage_core.runs import WORKFLOW_REVISION, DeriveRequest, Run, RunError, RunStatus, StepStatus
from mage_core.specs import (
    SpecChecker,
    SpecConfig,
    SpecFile,
    SpecInvalid,
    SpecLogContext,
    SpecProblem,
    SpecReading,
    SpecRun,
)
from mage_core.sysml import (
    UNCONVERTED,
    AddConnection,
    AddPackage,
    AddPart,
    AddPartDef,
    ModelEdit,
    ModelElement,
    ModelFacts,
    RenderedView,
    SysmlDocument,
    SysmlInvalid,
    SysmlProblem,
)
from mage_core.testing.agents import FakeAgentRunner, FileWrite, ScriptedTurn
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
from mage_modeling.checks import CheckInput, exact_checks
from mage_modeling.derivation import checking
from mage_modeling.derivation.names import ROOT_FLOW, SPEC_FILES
from mage_modeling.derivation.part_graph import part_crossings, part_separations
from mage_modeling.derivation.run import DerivePorts, derive_flows
from mage_modeling.evidence import (
    BOUNDARY_TITLE,
    DECLARED_TITLE,
    DOCUMENTS_TITLE,
    EXITS_TITLE,
    FOLDERS_TITLE,
    GENERATED_TITLE,
    GRADING_BELOW_THE_SYSTEM,
    GRADING_CAN_CHANGE_TITLE,
    GRADING_CHECKS_TITLE,
    GRADING_EVIDENCE_TITLE,
    GRADING_THE_SYSTEM,
    NEEDED_TITLE,
    NO_PART,
    OBSERVATIONS_TITLE,
    OWED_EXITS_TITLE,
    PIECES_TITLE,
    READ_FIRST,
    SHAPE_TITLE,
    SPECIFICATION_TITLE,
    TESTS_TITLE,
    WAYS_IN_TITLE,
    no_code,
    render_tests,
    titled,
    undeclared,
    unreadable,
)
from mage_modeling.owed import OWED_BY_STAGE, RECORD_SUFFIX, record_obligations
from mage_modeling.problems import Problem
from mage_modeling.recipe import (
    MAX_ROUNDS,
    EvidenceKind,
    GenerateInput,
    PartRef,
    Pass,
    ReadKind,
    Recipe,
    Refusal,
    RunsWhen,
    Scaffold,
    ScaffoldInput,
    Stage,
    TurnFacts,
)
from mage_modeling.recipe import Turn as StageTurn
from mage_modeling.scaffolds import lower_first
from mage_modeling.scaffolds.packages import verification_package as real_verification_package
from mage_modeling.scaffolds.requirements import requirement_usages
from mage_modeling.specs import SpecInputs
from mage_modeling.specs.checked import FAST, FULL, CheckDeadlines
from mage_modeling.specs.opened import OPENABLE
from mage_modeling.stages import RECIPE, STAGES
from mage_modeling.stages.results import SpecificationResult
from mage_modeling.ties import example_text, render_pairs
from mage_modeling.views import views_documents
from pydantic import BaseModel

STRUCTURE_RECIPE = Recipe(RECIPE.passes[:2])  # the system pass and the structure pass
# the skill folders the agent adapter vendors that the stages list, as the engine gives them
# (`packages/infra/tests/unit/test_specification_skills.py` holds them to the vendored folder)
SKILLS = frozenset({"mage-spec-generation", "mage-code-analysis"})

T0 = datetime(2026, 11, 17, 9, 0, tzinfo=UTC)
REPO = "repo_a"
RUN = "run_1"
CODE = frozenset(
    {"services/billing.py", "services/payments/api.py", "services/payments/gateway.py"}
)
KEPT = CODE | {"README.md"}
PAYMENTS_USES_BILLING = frozenset({("services/payments/api.py", "services/billing.py")})
MANIFEST: dict[str, JsonValue] = {"services/billing.py": "sha256:b1", "README.md": "sha256:r1"}

BOOKSHOP = """\
package Bookshop {
    part def Bookshop {
        doc /* Sells books online. */
        part billing : Billing::Billing;
        part payments : Payments::Payments;
    }
}
"""

BILLING = """\
package Billing {
    part def Billing {
        doc /* Bills each order. */
        @Mage::Realization { path = "services/billing.py"; }
    }
}
"""

PAYMENTS = """\
package Payments {
    part def Payments {
        doc /* Takes payment for orders. */
        @Mage::Realization { path = "services/payments/**"; }
    }
}
"""

GATEWAY = """\
package Gateway {
    part def Gateway {
        doc /* Talks to the payment provider. */
        @Mage::Realization { path = "services/payments/gateway.py"; }
    }
}
"""

PAYMENTS_REALIZATION = '        @Mage::Realization { path = "services/payments/**"; }\n'
CHECKOUT = """\
    part def Checkout {
        doc /* Takes the payment of one order. */
        @Mage::Realization { path = "services/payments/api.py"; }
    }
"""

type Turn = Callable[[TurnRequest], ScriptedTurn]


def satisfied(result: JsonValue) -> TurnResult:
    return TurnResult("satisfied", result, None, Usage(prompts=1))


def edited(request: TurnRequest, path: str, *replacements: tuple[str, str]) -> FileWrite:
    """The checkout's file at `path` with each `(old, new)` replaced once, so the ids MAGE added
    to it stay where they are."""
    text = (request.checkout / path).read_text(encoding="utf-8")
    for old, new in replacements:
        assert old in text, f"{old!r} is not in {path}"
        text = text.replace(old, new, 1)
    return path, text


def system_turn(request: TurnRequest) -> ScriptedTurn:
    writes = (
        ("Bookshop.sysml", BOOKSHOP),
        ("Bookshop/Billing.sysml", BILLING),
        ("Bookshop/Payments.sysml", PAYMENTS),
    )
    return ScriptedTurn(
        attempts=(writes,),
        result=satisfied({"summary": "The bookshop."}),
    )


def payments_cut(request: TurnRequest) -> ScriptedTurn:
    payments = edited(
        request,
        "Bookshop/Payments.sysml",
        ("package Payments {\n", "package Payments {\n" + CHECKOUT),
        (
            PAYMENTS_REALIZATION,
            PAYMENTS_REALIZATION
            + "        part checkout : Checkout;\n        part gateway : Gateway::Gateway;\n",
        ),
    )
    return ScriptedTurn(
        attempts=((payments, ("Bookshop/Payments/Gateway.sysml", GATEWAY)),),
        result=satisfied({"summary": "Cut off the gateway."}),
    )


def connected(*, again: JsonValue = None) -> Turn:
    return lambda request: ScriptedTurn(
        result=satisfied({"summary": "Connected.", "again": [] if again is None else again})
    )


def modelled_whole(request: TurnRequest) -> ScriptedTurn:
    return ScriptedTurn(result=satisfied({"summary": "Modelled whole."}))


def toy_turn(request: TurnRequest) -> ScriptedTurn:
    """What the toy's agents do in a turn nobody scripted otherwise."""
    pass_name, rest = request.message_id.split("/", 1)
    if pass_name == "system":
        return system_turn(request)
    if pass_name == "requirements":
        return ScriptedTurn(
            attempts=(
                (
                    (
                        "Bookshop/Requirements.sysml",
                        "package BookshopRequirements {\n"
                        '    @Mage::NoRequirements { path = "README.md"; '
                        'reason = "Overview only."; }\n'
                        "}\n",
                    ),
                ),
            ),
            result=satisfied({"summary": "Done.", "satisfies": [], "verifies": []}),
        )
    if rest.startswith("Bookshop/Payments/structure.before."):
        return payments_cut(request)
    if ".after." in rest:
        return connected()(request)
    return modelled_whole(request)


class EnteredAgents(FakeAgentRunner):
    """A `FakeAgentRunner` that also lists every turn the runner enters it with, run or not, and
    adds each entry to `calls` as `entered <message id>`."""

    def __init__(
        self,
        script: Callable[[TurnRequest], ScriptedTurn],
        calls: list[str],
        *,
        unavailable: str | None = None,
    ) -> None:
        super().__init__(script, unavailable=unavailable)
        self.calls = calls
        self.ignores_rules = False
        """Whether the agent gives its result as scripted whatever the request's `result_rules`
        say: a runner at fault, whose result only the flow's own checks then judge."""
        self.rules: dict[str, ResultRules | None] = {}
        """The `result_rules` each turn's request was handed, by its message id."""
        self.entered: list[str] = []
        self.checked: list[str] = []  # what the exact checks answered each time a turn ran them
        self.checked_by: dict[str, list[str]] = {}  # the same, by the turn's message id
        self.evidence: dict[str, list[str | None]] = {}
        """What `graph_evidence` answered as each entry of a turn began; None: none was given."""
        self.evidence_after: dict[str, list[str]] = {}
        """What `graph_evidence` answered each time a turn ran its exact checks, after the
        agent's writes: the tool as an agent calls it in the middle of its turn."""
        self.grades = False
        """Whether to ask the text for the grader after each run of a turn's exact checks: it runs
        the turn's checks and reads the model too, which tests that count those do not want."""
        self.graded_by: dict[str, list[str]] = {}
        """What the text for the grader answered each time a turn ran its exact checks, after the
        agent's writes, when `grades`: the checkout as the grader meets it."""
        self.current: str | None = None
        """The turn whose agent is running the exact checks as its tool; None otherwise."""
        self.checks_writes = False
        """Whether to run the checks after each write the runner hands a turn: they run the turn's
        checks and its scaffolds again, which tests that count those do not want."""
        self.written_by: dict[str, list[str]] = {}
        """What the checks after a write answered, each time the turn wrote, by its message id,
        when `checks_writes`."""
        self.opens = False
        """Whether a turn whose last checks are not clean asks code to state open what it owes
        (`TurnRequest.open_obligations`), as the session runner does after its repairs."""
        self.opened: dict[str, Opened] = {}
        """What code stated open of each turn that asked, by its message id, when `opens`."""
        self.not_kept: tuple[str, ...] = ()
        """What a turn that asks says was not kept of its files (`open_obligations`'s
        `not_kept`), as a turn whose files were put back says it."""

    async def run_turn(
        self,
        request: TurnRequest,
        *,
        exact_checks: ExactChecks,
        graph_evidence: CheckoutText | EvidenceQuery | None = None,
        review_facts: CheckoutText | None = None,
        spec_verdicts: SpecVerdicts | None = None,
        owed_items: OwedItemsQuery | None = None,
        graph_context: GraphContextQuery | None = None,
        call_slice: CallSliceQuery | None = None,
    ) -> TurnResult:
        self.entered.append(request.message_id)
        self.rules[request.message_id] = request.result_rules
        self.calls.append(f"entered {request.message_id}")
        answered = None if graph_evidence is None else await graph_evidence(request.checkout)
        self.evidence.setdefault(request.message_id, []).append(answered)

        agents = self

        async def _after_check(checkout: Path, answer: str) -> str:
            agents.checked.append(answer)
            agents.checked_by.setdefault(request.message_id, []).append(answer)
            if graph_evidence is not None:
                after = await graph_evidence(checkout)
                agents.evidence_after.setdefault(request.message_id, []).append(after)
            if agents.grades and review_facts is not None:
                graded = await review_facts(checkout)
                agents.graded_by.setdefault(request.message_id, []).append(graded)
            return answer

        async def recording(checkout: Path) -> str:
            agents.current = request.message_id
            try:
                answer = await exact_checks(checkout)
            finally:
                agents.current = None
            return await _after_check(checkout, answer)

        class _RecordingStructured:
            async def __call__(self, checkout: Path) -> str:
                return await recording(checkout)

            async def check_structured(self, checkout: Path) -> CheckReport:
                assert isinstance(exact_checks, StructuredExactChecks)
                agents.current = request.message_id
                try:
                    report = await exact_checks.check_structured(checkout)
                finally:
                    agents.current = None
                await _after_check(checkout, report.text)
                return report

        recorded_checks: ExactChecks = (
            _RecordingStructured() if isinstance(exact_checks, StructuredExactChecks) else recording
        )

        written = request.quick_checks

        async def recording_writes(checkout: Path) -> str:
            assert written is not None
            answer = await written(checkout)
            self.written_by.setdefault(request.message_id, []).append(answer)
            return answer

        given = replace(
            request,
            quick_checks=recording_writes if self.checks_writes and written else None,
            result_rules=None if self.ignores_rules else request.result_rules,
        )
        asked = len(self.asked)
        result = await super().run_turn(
            given,
            exact_checks=recorded_checks,
            graph_evidence=graph_evidence,
            review_facts=review_facts,
            spec_verdicts=spec_verdicts,
            owed_items=owed_items,
            graph_context=graph_context,
            call_slice=call_slice,
        )
        ran = len(self.asked) > asked  # a piece that had ended runs nothing, as a runner's does
        owed = self.checked_by.get(request.message_id, ["0 problems"])[-1]
        if (
            ran
            and self.opens
            and request.open_obligations is not None
            and not owed.startswith("0 ")
        ):
            opened = await request.open_obligations(request.checkout, not_kept=self.not_kept)
            self.opened[request.message_id] = opened
        return result


class RecordedModels(FakeModelStore):
    """A `FakeModelStore` that lists each `close_turn`: the turn, and whether that call merged."""

    def __init__(self, folder: Path, *, clock: FakeClock) -> None:
        super().__init__(folder, clock=clock)
        self.closed: list[tuple[str, bool]] = []
        self.written: list[str] = []  # the message of each `write`
        self.held_publish: str | None = None
        """A pass whose first `publish` is cut off only by a kill; `publishing` is set then."""
        self.publishing = asyncio.Event()
        self.held_close: str | None = None
        """A turn whose first `close_turn` is cut off only by a kill; `closing` is set then."""
        self.closing = asyncio.Event()

    async def write(
        self,
        repository_id: str,
        run_id: str,
        documents: Sequence[SysmlDocument],
        *,
        message: str,
    ) -> None:
        self.written.append(message)
        await super().write(repository_id, run_id, documents, message=message)

    async def publish(
        self,
        repository_id: str,
        run_id: str,
        pass_name: str,
        *,
        code_version: str,
        checkpoint: CheckpointMetadata | None = None,
        realizations: Mapping[str, JsonValue] | None = None,
    ) -> ModelVersion:
        if pass_name == self.held_publish:
            self.held_publish = None
            self.publishing.set()
            await asyncio.Event().wait()  # until the kill
        return await super().publish(
            repository_id,
            run_id,
            pass_name,
            code_version=code_version,
            checkpoint=checkpoint,
            realizations=realizations,
        )

    async def close_turn(self, repository_id: str, run_id: str, turn: str) -> bool:
        if turn == self.held_close:
            self.held_close = None
            self.closing.set()
            await asyncio.Event().wait()  # until the kill
        merged = await super().close_turn(repository_id, run_id, turn)
        self.closed.append((turn, merged))
        return merged

    def merges_of(self, turn: str) -> list[bool]:
        return [merged for closed, merged in self.closed if closed == turn]


RUNNING_TASK: ContextVar[str | None] = ContextVar("running_task", default=None)
"""The key of the flow task whose body is running, as `RecordedContext` sets it."""


class RecordedSysml(FakeSysmlTool):
    """A `FakeSysmlTool` that adds each `check` and `facts` it is asked for to `calls`, and each
    `render` as `render <view>`. Its `facts` refuse the model as invalid inside a task whose key
    ends with `unreadable_in`, when given."""

    def __init__(self, calls: list[str]) -> None:
        self.calls = calls
        self.unreadable_in: str | None = None
        self.tool_down_in: str | None = None
        """A task key: inside it, `check` raises `ToolFailed`, as a lost helper would."""
        self.given_invalid: list[str] = []
        """Each call that reads a model without catching `SysmlInvalid` (`add_ids`, `render`)
        and was given one `check` refuses: none, if the runner reaches them only past checks."""

    async def _note_invalid(self, call: str, documents: Sequence[SysmlDocument]) -> None:
        if await super().check(documents):
            self.given_invalid.append(call)

    async def render(self, documents: Sequence[SysmlDocument], view: str) -> RenderedView:
        self.calls.append(f"render {view}")
        await self._note_invalid("render", documents)
        return await super().render(documents, view)

    async def add_ids(
        self, documents: Sequence[SysmlDocument], *, project_id: str, new_id: Callable[[], str]
    ) -> tuple[SysmlDocument, ...]:
        await self._note_invalid("add_ids", documents)
        return await super().add_ids(documents, project_id=project_id, new_id=new_id)

    async def check(self, documents: Sequence[SysmlDocument]) -> tuple[SysmlProblem, ...]:
        self.calls.append("check")
        task = RUNNING_TASK.get()
        if self.tool_down_in is not None and task is not None and task.endswith(self.tool_down_in):
            raise ToolFailed("OpenSysML", "ConnectionError: the helper went away")
        return await super().check(documents)

    async def facts(self, documents: Sequence[SysmlDocument]) -> ModelFacts:
        self.calls.append("facts")
        task, unreadable = RUNNING_TASK.get(), self.unreadable_in
        if unreadable is not None and task is not None and task.endswith(unreadable):
            raise SysmlInvalid(())
        return await super().facts(documents)


class RecordedRunFiles(FakeRunFiles):
    """A `FakeRunFiles` that adds each `fresh_notes`, `model_files` and `relations` it is asked for
    to `calls`, and the `inside` of each `crossings` to `crossed`."""

    def __init__(self, calls: list[str], folder: Path, **index: Any) -> None:
        super().__init__(folder, **index)
        self.calls = calls
        self.crossed: list[frozenset[str]] = []
        self.written: list[tuple[str, ...]] = []
        """The paths of each `write_model_files` call, in order."""
        self.held_write: str | None = None
        """A model file whose first write is followed by a hold cut off only by a kill; `wrote`
        is set then."""
        self.wrote = asyncio.Event()

    async def write_model_files(self, folder: Path, documents: Sequence[SysmlDocument]) -> None:
        await super().write_model_files(folder, documents)
        self.written.append(tuple(document.path for document in documents))
        if self.held_write in {document.path for document in documents}:
            self.held_write = None
            self.wrote.set()
            await asyncio.Event().wait()  # until the kill

    async def fresh_notes(self, repository_id: str, run_id: str) -> Path:
        self.calls.append("fresh_notes")
        return await super().fresh_notes(repository_id, run_id)

    async def model_files(self, folder: Path) -> tuple[SysmlDocument, ...]:
        self.calls.append("model_files")
        return await super().model_files(folder)

    async def relations(
        self, frozen: FrozenIndex, groups: Mapping[str, frozenset[str]]
    ) -> tuple[PairRelations, ...]:
        self.calls.append("relations")
        return await super().relations(frozen, groups)

    async def crossings(
        self, frozen: FrozenIndex, inside: frozenset[str], outside: Mapping[str, frozenset[str]]
    ) -> tuple[Crossing, ...]:
        self.crossed.append(inside)
        return await super().crossings(frozen, inside, outside)


class RecordedReader:
    """A `FileReader` over the fake disk that lists each file it is asked to read."""

    def __init__(self, disk: FakeDisk) -> None:
        self._reader = FakeFileReader(disk)
        self.read: list[str] = []

    async def read_text(self, folder: str, relative_path: str) -> str:
        self.read.append(relative_path)
        return await self._reader.read_text(folder, relative_path)

    async def read_verified(
        self,
        folder: str,
        relative_path: str,
        digests: Mapping[str, str] | None,
    ) -> VerifiedText:
        self.read.append(relative_path)
        return await self._reader.read_verified(folder, relative_path, digests)


class RecordedContext:
    """A `FlowContext` that adds to `ran` the key of each task whose body ran, and to `kept` what
    each task gave. A task kept from before a restart does not run again, so it is not added
    twice."""

    def __init__(
        self,
        context: FlowContext,
        ran: list[str],
        kept: dict[str, JsonValue],
        ran_here: list[str] | None = None,
    ) -> None:
        self._context = context
        self._ran = ran
        self._kept = kept
        self._ran_here = ran_here  # the keys of this flow's own tasks, in its order

    @property
    def run_id(self) -> str:
        return self._context.run_id

    async def task(self, key: str, body: Callable[[], Awaitable[JsonValue]]) -> JsonValue:
        async def recorded() -> JsonValue:
            self._ran.append(key)
            if self._ran_here is not None:
                self._ran_here.append(key)
            running = RUNNING_TASK.set(key)
            try:
                return await body()
            finally:
                RUNNING_TASK.reset(running)

        self._kept[key] = result = await self._context.task(key, recorded)
        return result

    async def children(self, flow: str, calls: Sequence[tuple[str, JsonValue]]) -> list[JsonValue]:
        return await self._context.children(flow, calls)

    async def step_started(self, step: str) -> None:
        await self._context.step_started(step)

    async def step_progress(self, step: str, done: int, total: int | None) -> None:
        await self._context.step_progress(step, done, total)

    async def step_finished(self, step: str) -> None:
        await self._context.step_finished(step)


def opening_of(calls: list[str], message_id: str) -> list[str]:
    """What the runner asked the SysML tool and the run files for while it opened the turn or
    round `message_id`: from the notes folder, which only a turn's opening asks for, to the
    agent's entry."""
    entered = calls.index(f"entered {message_id}")
    opened = max(i for i, call in enumerate(calls[:entered]) if call == "fresh_notes")
    return calls[opened + 1 : entered]


BILLING_CODE = "services/billing.py"
PAYMENTS_CODE = "services/payments/api.py"
GATEWAY_CODE = "services/payments/gateway.py"
GATEWAY_REALIZATION = '        @Mage::Realization { path = "services/payments/gateway.py"; }\n'
PAYMENTS_USAGE = "        part payments : Payments::Payments;\n"


def crossing_statement(other: str, direction: str) -> str:
    return (
        f'        @Mage::Crossing {{ other = "{other}"; direction = "{direction}"; '
        'reason = "Nothing but calls pass, and they need no port of their own."; }\n'
    )


def separate_statement(one: str, other: str) -> str:
    return (
        f'        @Mage::Separate {{ one = "{one}"; other = "{other}"; '
        'reason = "Each does its own work and the other only calls it."; }\n'
    )


def stated(path: str, text: str, relations: Sequence[RelationExample]) -> str:
    """`text`, the write of the model file `path`, with the statements the graph's `relations` ask
    of it, each after the line that holds its place and unless it is there: Billing's and
    Payments' crossings of each other, Gateway's from Checkout, the system's pair of Billing and
    Payments and Payments' pair of Checkout and Gateway, which need a reason."""
    ends = {(one.source_file, one.target_file) for one in relations}
    payments_use_billing = (PAYMENTS_CODE, BILLING_CODE) in ends or (
        GATEWAY_CODE,
        BILLING_CODE,
    ) in ends  # the gateway is Payments' code too
    billing_uses_payments = (BILLING_CODE, PAYMENTS_CODE) in ends
    wanted: list[tuple[str, str, str]] = []  # the file, the line to follow, the statement
    if payments_use_billing or billing_uses_payments:
        wanted.append(("Bookshop.sysml", PAYMENTS_USAGE, separate_statement("Billing", "Payments")))
        billing = crossing_statement("Payments::Payments", "in" if payments_use_billing else "out")
        wanted.append((BILLING_FILE, BILLING_REALIZATION, billing))
        payments = crossing_statement("Billing::Billing", "out" if payments_use_billing else "in")
        wanted.append((PAYMENTS_FILE, PAYMENTS_REALIZATION, payments))
    if (PAYMENTS_CODE, GATEWAY_CODE) in ends:
        wanted.append((PAYMENTS_FILE, GATEWAY_USAGE, separate_statement("Checkout", "Gateway")))
        wanted.append(
            (
                GATEWAY_FILE_OF_PAYMENTS,
                GATEWAY_REALIZATION,
                crossing_statement("Payments::Checkout", "in"),
            )
        )
    if (GATEWAY_CODE, BILLING_CODE) in ends:  # Gateway's own crossing, a part of its own
        wanted.append(
            (
                GATEWAY_FILE_OF_PAYMENTS,
                GATEWAY_REALIZATION,
                crossing_statement("Billing::Billing", "out"),
            )
        )
    for file, after, statement in wanted:
        if path == file and after in text and statement not in text:
            text = text.replace(after, after + statement, 1)
    return text


class Derivation:
    """A repository, the fakes a derivation runs on, and the job runner running its flows."""

    def __init__(
        self,
        folder: Path,
        *,
        stages: Mapping[str, Stage] = STAGES,
        recipe: Recipe = STRUCTURE_RECIPE,
        uses: frozenset[tuple[str, str]] = PAYMENTS_USES_BILLING,
        relations: Iterable[RelationExample] = (),
        tests: frozenset[str] = frozenset(),
        specs: SpecChecker | None = None,
        states: bool = True,
        skills: frozenset[str] = SKILLS,
        deadlines: CheckDeadlines = FULL,
        unavailable: str | None = None,
        workflow_revision: int = WORKFLOW_REVISION,
        effective_policies: Mapping[str, JsonValue] | None = None,
        models: RecordedModels | None = None,
        files: RecordedRunFiles | None = None,
        disk: FakeDisk | None = None,
        ids: FakeIds | None = None,
    ) -> None:
        self.workflow_revision = workflow_revision
        self.effective_policies = effective_policies
        self._shared_models = models
        self._shared_files = files
        self.deadlines = deadlines
        """The profile of the checks' deadlines the flows are given."""
        self.skills = skills
        """The skill folders the adapter vendors, which `derive_flows` holds each turn's to."""
        self.states = states
        """Whether the agents' writes state what the graph's relations ask of the model
        (`_stating`): the crossings of Billing, Payments and Gateway, and the pairs that need a
        reason, so that the turns of a world that relates its parts hold what the turns before
        them wrote. A world that tests those rules says what it states itself, with `False`."""
        self.relations = tuple(relations)
        self.folder = folder
        self.specs = FakeSpecChecker() if specs is None else specs
        self.clock = FakeClock(T0)
        self.runs = FakeRunStore()
        self.events = FakeRunEventLog(FakeEventFeed())
        self.recorder = RunRecorder(self.runs, self.events, self.clock)
        self.jobs = FakeJobRunner(self.recorder)
        self.repositories = FakeRepositoryStore()
        self.turn_scripts: dict[str, Turn] = {}
        self.unscripted: Turn = toy_turn  # what the agent of a turn nobody scripted does
        self.requests: dict[str, TurnRequest] = {}
        self.calls: list[str] = []  # the agents' entries, and what the SysML tool and files did
        self.tasks_run: list[str] = []  # the key of each task whose body ran, in order
        self.tasks_by_flow: dict[str, list[str]] = {}  # the same, by the flow they ran in
        self.task_results: dict[str, JsonValue] = {}  # what each task gave, by its key
        self.agents = EnteredAgents(self._script, self.calls, unavailable=unavailable)
        self.models = (
            RecordedModels(folder / "turns", clock=self.clock)
            if self._shared_models is None
            else self._shared_models
        )
        self.sysml = RecordedSysml(self.calls)
        self.files = (
            RecordedRunFiles(
                self.calls,
                folder / "data",
                kept=KEPT | tests,
                code=CODE | tests,
                tests=tests,
                uses=uses,
                relations=self.relations,
                version_label="v1",
                manifest=MANIFEST,
            )
            if self._shared_files is None
            else self._shared_files
        )
        self.ids = FakeIds() if ids is None else ids
        self.disk = FakeDisk(self.clock) if disk is None else disk
        self.reader = RecordedReader(self.disk)
        self.stages = stages
        self.recipe = recipe
        self.run_id = RUN
        self.finished: list[str] = []  # each `on_finished` call, by repository
        self.finishing_fails = False

    async def _on_finished(self, repository_id: str) -> None:
        self.finished.append(repository_id)
        if self.finishing_fails:
            raise RuntimeError("the waiting request could not be started")

    async def start(self) -> None:
        if self.files.digests is None:
            repo = str(self.folder / "repo")
            digests: dict[str, str] = {}
            for rel in sorted(self.files.kept):
                full = posixpath.join(repo, rel)
                stat = self.disk.stat(full)
                if stat is not None and stat.kind == "file":
                    digests[rel] = hashlib.sha256(self.disk.read(full)).hexdigest()
                else:
                    self.disk.write(full, b"")
                    digests[rel] = hashlib.sha256(b"").hexdigest()
            self.files.digests = digests
        await self.repositories.add(Repository(REPO, "bookshop", str(self.folder / "repo"), T0))
        ports = DerivePorts(
            repositories=self.repositories,
            agents=self.agents,
            models=self.models,
            sysml=self.sysml,
            files=self.files,
            reader=self.reader,
            recorder=self.recorder,
            ids=self.ids,
            specs=self.specs,
        )
        for flow in derive_flows(
            ports,
            self.stages,
            self.recipe,
            on_finished=self._on_finished,
            skills=self.skills,
            deadlines=self.deadlines,
            workflow_revision=self.workflow_revision,
            effective_policies=self.effective_policies,
        ):
            await self.jobs.define_flow(Flow(flow.name, partial(self._recorded, flow.body)))
        await self.jobs.define(JobDefinition("derive", root=ROOT_FLOW))
        await self.jobs.start()

    async def _recorded(
        self, body: FlowBody, context: FlowContext, argument: JsonValue
    ) -> JsonValue:
        instance = argument.get("instance") if isinstance(argument, dict) else None
        here = self.tasks_by_flow.setdefault(
            instance if isinstance(instance, str) else ROOT_FLOW, []
        )
        return await body(
            RecordedContext(context, self.tasks_run, self.task_results, here), argument
        )

    def script(self, turn: str, what: Turn) -> None:
        self.turn_scripts[turn] = what

    @property
    def turns(self) -> list[str]:
        return self.agents.asked

    def new_run(self, run_id: str, *, request: DeriveRequest | None = None) -> Run:
        """The run `submit` queues: a run of the engine's kind, its steps one pending step for each
        pass of this recipe (a run declares all of `DECLARED_STEPS`, and cannot end while one is
        pending, so a recipe of other passes needs its own)."""
        effective = DeriveRequest() if request is None else request
        if self.recipe is RECIPE:
            return Run.new(run_id, REPO, "derive", T0, trigger="manual", request=effective)
        run = Run.new(run_id, REPO, "derive", T0, trigger="manual", request=effective)
        steps = tuple(replace(run.steps[0], name=each.name) for each in self.recipe.passes)
        return replace(run, steps=steps)

    async def submit(self, run_id: str = RUN, *, request: DeriveRequest | None = None) -> None:
        self.run_id = run_id
        await self.recorder.queued(self.new_run(run_id, request=request))
        argument: dict[str, JsonValue] = {"repository_id": REPO}
        if request is not None:
            argument["request"] = {
                "until": request.until,
                "include_views": request.include_views,
                "no_resume": request.no_resume,
                "no_cache": request.no_cache,
                "scope": request.scope,
                "parts": list(request.parts),
            }
        await self.jobs.submit(run_id, "derive", partition_key=REPO, argument=argument)

    async def wait(self) -> Run:
        await self.jobs.wait(self.run_id, timeout_s=10)
        run = await self.runs.get(self.run_id)
        assert run is not None
        return run

    async def run(self, run_id: str = RUN, *, request: DeriveRequest | None = None) -> Run:
        await self.submit(run_id, request=request)
        return await self.wait()

    async def run_until(self, turn: str, run_id: str = RUN) -> None:
        """Start a run and return once its agent is inside `turn`, held there until released."""
        self.agents.hold(turn)
        await self.submit(run_id)
        async with asyncio.timeout(10):
            await self.agents.held(turn)

    async def published(self) -> list[str]:
        return [
            str(event.payload["version_id"])
            for event in await self.events.after(0)
            if event.type is EventType.REPOSITORY_MODEL_CHANGED
        ]

    def _script(self, request: TurnRequest) -> ScriptedTurn:
        self.requests[request.message_id] = request
        turn = self.turn_scripts.get(request.message_id, self.unscripted)(request)
        return self._stating(turn) if self.states else turn

    def _stating(self, turn: ScriptedTurn) -> ScriptedTurn:
        """`turn` with each write of a model file also stating what the relations of the graph ask
        of that file (`stated`), where the write holds the place for it and has not stated it."""
        attempts = tuple(
            tuple((path, stated(path, text, self.relations)) for path, text in writes)
            for writes in turn.attempts
        )
        return replace(turn, attempts=attempts)


@pytest.fixture
async def derivation(tmp_path: Path) -> Derivation:
    world = Derivation(tmp_path)
    await world.start()
    return world


async def test_the_two_passes_publish_two_versions_in_order(derivation: Derivation) -> None:
    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert [(step.name, step.status) for step in run.steps] == [
        ("system", "succeeded"),
        ("structure", "succeeded"),
    ]
    assert await derivation.published() == ["version-1", "version-2"]
    latest = await derivation.models.current(REPO)
    assert latest is not None
    assert (latest.version.run_id, latest.version.pass_name) == (RUN, "structure")


async def test_the_whole_recipe_ends_its_run_with_each_of_its_eight_steps_succeeded(
    tmp_path: Path,
) -> None:
    derivation = Derivation(tmp_path, recipe=RECIPE)
    await derivation.start()

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert [(step.name, step.status) for step in run.steps] == [
        ("system", "succeeded"),
        ("structure", "succeeded"),
        ("behavior", "succeeded"),
        ("verification", "succeeded"),
        ("requirements", "succeeded"),
        ("specification", "succeeded"),
        ("verdicts", "succeeded"),
        ("views", "succeeded"),
    ]
    assert await derivation.published() == [f"version-{n}" for n in range(1, 9)]


async def test_the_names_dbos_records_for_a_derivation_are_kept(tmp_path: Path) -> None:
    """What DBOS records of a derivation by name (`mage_infra.jobs.dbos_runner`): the flows by
    their names, each child flow by its id, each task by its key and each step by its pass. A
    change of one is a change of `WORKFLOW_REVISION`, so moving the runner's code keeps them."""
    derivation = Derivation(tmp_path, recipe=RECIPE)
    await derivation.start()
    ports = DerivePorts(
        repositories=derivation.repositories,
        agents=derivation.agents,
        models=derivation.models,
        sysml=derivation.sysml,
        files=derivation.files,
        reader=derivation.reader,
        recorder=derivation.recorder,
        ids=derivation.ids,
        specs=derivation.specs,
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert [flow.name for flow in derive_flows(ports, STAGES, RECIPE)] == NAMED_FLOWS
    assert sorted(await derivation.jobs.child_states(RUN)) == NAMED_CHILDREN
    assert sorted(derivation.tasks_run) == NAMED_TASKS
    assert [step.name for step in run.steps] == NAMED_STEPS


async def test_each_flow_of_a_derivation_runs_its_tasks_in_the_order_dbos_kept(
    tmp_path: Path,
) -> None:
    """DBOS keeps a flow's task by its place in the body and checks it by its key, so a flow run
    again after a restart must make its calls in the same order: each flow's own tasks, in the
    order they ran (the root by `derive`, a part flow by its child id)."""
    derivation = Derivation(tmp_path, recipe=RECIPE)
    await derivation.start()

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.tasks_by_flow == ORDERED_TASKS


async def test_the_root_and_the_part_flows_share_what_the_checker_ran(tmp_path: Path) -> None:
    """One cache of the checker's readings and runs serves both flows of a derivation: the run a
    part's turn made (in a part flow) is the one the root's final checks and a computed pass
    after it (in the root flow) are given, and the checker is not asked again."""
    specify = Pass("specify", ("specify",), "every part", order="all at once")
    derivation = Derivation(
        tmp_path,
        stages={
            **STAGES,
            "specify": specify_stage(),
            "record": computed_stage("record", lambda facts, model, specs: ()),
        },
        recipe=Recipe((*STRUCTURE_RECIPE.passes, specify, Pass("record", ("record",), "root"))),
        relations=(TESTS_BILLING,),
        tests=frozenset({BILLING_TEST}),
        specs=CountedSpecs(),
    )
    await derivation.start()
    derivation.script(BILLING_SPEC, attempting(billing_spec()))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert counted(derivation).checks == ["Billing"]


ORDERED_TASKS: dict[str, list[str]] = {
    "behavior/Bookshop": [
        "behavior/Bookshop/behavior.look",
        "behavior/Bookshop/behavior.waves",
        "behavior/Bookshop/behavior.total.0",
        "behavior/Bookshop/behavior.after.0",
        "behavior/Bookshop/behavior.after.0/verify.0",
        "behavior/Bookshop/behavior.after.0/merge",
    ],
    "behavior/Bookshop/Billing": [
        "behavior/Bookshop/Billing/behavior.look",
        "behavior/Bookshop/Billing/behavior.waves",
        "behavior/Bookshop/Billing/behavior.after.0",
        "behavior/Bookshop/Billing/behavior.after.0/verify.0",
        "behavior/Bookshop/Billing/behavior.after.0/merge",
    ],
    "behavior/Bookshop/Payments": [
        "behavior/Bookshop/Payments/behavior.look",
        "behavior/Bookshop/Payments/behavior.waves",
        "behavior/Bookshop/Payments/behavior.after.0",
        "behavior/Bookshop/Payments/behavior.after.0/verify.0",
        "behavior/Bookshop/Payments/behavior.after.0/merge",
    ],
    "behavior/Bookshop/Payments/Gateway": [
        "behavior/Bookshop/Payments/Gateway/behavior.look",
        "behavior/Bookshop/Payments/Gateway/behavior.waves",
        "behavior/Bookshop/Payments/Gateway/behavior.after.0",
        "behavior/Bookshop/Payments/Gateway/behavior.after.0/verify.0",
        "behavior/Bookshop/Payments/Gateway/behavior.after.0/merge",
    ],
    "derive": [
        "ready",
        "freeze",
        "notes",
        "begin",
        "system/root",
        "system/checks.0",
        "system/ids",
        "system/publish",
        "structure/root",
        "structure/checks.0",
        "structure/ids",
        "structure/publish",
        "behavior/root",
        "behavior/checks.0",
        "behavior/ids",
        "behavior/publish",
        "verification/root",
        "verification/checks.0",
        "verification/ids",
        "verification/publish",
        "requirements/root",
        "requirements/checks.0",
        "requirements/ids",
        "requirements/publish",
        "specification/root",
        "specification/checks.0",
        "specification/ids",
        "specification/publish",
        "verdicts/compute",
        "verdicts/checks.0",
        "verdicts/ids",
        "verdicts/publish",
        "views/compute",
        "views/checks.0",
        "views/ids",
        "views/publish",
        "finished",
    ],
    "requirements/Bookshop": [
        "requirements/Bookshop/requirements.look",
        "requirements/Bookshop/requirements.waves",
        "requirements/Bookshop/requirements.after.0/needed",
        "requirements/Bookshop/requirements.after.0",
        "requirements/Bookshop/requirements.after.0/verify.0",
        "requirements/Bookshop/requirements.after.0/merge",
    ],
    "specification/Bookshop": [
        "specification/Bookshop/specification.look",
        "specification/Bookshop/specification.waves",
        "specification/Bookshop/specification.verdicts.wave.0",
        "specification/Bookshop/specification.total.0",
        "specification/Bookshop/specification.verdicts.wave.1",
        "specification/Bookshop/specification.total.1",
        "specification/Bookshop/specification.after.0/needed",
    ],
    "specification/Bookshop/Billing": [
        "specification/Bookshop/Billing/specification.look",
        "specification/Bookshop/Billing/specification.waves",
        "specification/Bookshop/Billing/specification.after.0/needed",
    ],
    "specification/Bookshop/Payments": [
        "specification/Bookshop/Payments/specification.look",
        "specification/Bookshop/Payments/specification.waves",
        "specification/Bookshop/Payments/specification.verdicts.wave.0",
        "specification/Bookshop/Payments/specification.after.0/needed",
    ],
    "specification/Bookshop/Payments/Gateway": [
        "specification/Bookshop/Payments/Gateway/specification.look",
        "specification/Bookshop/Payments/Gateway/specification.waves",
        "specification/Bookshop/Payments/Gateway/specification.after.0/needed",
    ],
    "structure/Bookshop": [
        "structure/Bookshop/structure.look",
        "structure/Bookshop/structure.waves",
        "structure/Bookshop/structure.total.0",
        "structure/Bookshop/structure.total.1",
        "structure/Bookshop/structure.after.0/needed",
        "structure/Bookshop/structure.after.0",
        "structure/Bookshop/structure.after.0/verify.0",
        "structure/Bookshop/structure.after.0/merge",
    ],
    "structure/Bookshop/Billing": [
        "structure/Bookshop/Billing/structure.look",
        "structure/Bookshop/Billing/structure.before.0",
        "structure/Bookshop/Billing/structure.before.0/verify.0",
        "structure/Bookshop/Billing/structure.before.0/merge",
        "structure/Bookshop/Billing/structure.waves",
        "structure/Bookshop/Billing/structure.after.0/needed",
    ],
    "structure/Bookshop/Payments": [
        "structure/Bookshop/Payments/structure.look",
        "structure/Bookshop/Payments/structure.before.0",
        "structure/Bookshop/Payments/structure.before.0/verify.0",
        "structure/Bookshop/Payments/structure.before.0/merge",
        "structure/Bookshop/Payments/structure.waves",
        "structure/Bookshop/Payments/structure.after.0/needed",
        "structure/Bookshop/Payments/structure.after.0",
        "structure/Bookshop/Payments/structure.after.0/verify.0",
        "structure/Bookshop/Payments/structure.after.0/merge",
    ],
    "structure/Bookshop/Payments/Gateway": [
        "structure/Bookshop/Payments/Gateway/structure.look",
        "structure/Bookshop/Payments/Gateway/structure.before.0",
        "structure/Bookshop/Payments/Gateway/structure.before.0/verify.0",
        "structure/Bookshop/Payments/Gateway/structure.before.0/merge",
        "structure/Bookshop/Payments/Gateway/structure.waves",
        "structure/Bookshop/Payments/Gateway/structure.after.0/needed",
    ],
    "system/@root": [
        "system/@root/system.look",
        "system/@root/system.before.0",
        "system/@root/system.before.0/verify.0",
        "system/@root/system.before.0/merge",
        "system/@root/system.waves",
    ],
    "verification/Bookshop": [
        "verification/Bookshop/verification.look",
        "verification/Bookshop/verification.waves",
        "verification/Bookshop/verification.total.0",
        "verification/Bookshop/verification.after.0/needed",
    ],
    "verification/Bookshop/Billing": [
        "verification/Bookshop/Billing/verification.look",
        "verification/Bookshop/Billing/verification.waves",
        "verification/Bookshop/Billing/verification.after.0/needed",
    ],
    "verification/Bookshop/Payments": [
        "verification/Bookshop/Payments/verification.look",
        "verification/Bookshop/Payments/verification.waves",
        "verification/Bookshop/Payments/verification.after.0/needed",
    ],
    "verification/Bookshop/Payments/Gateway": [
        "verification/Bookshop/Payments/Gateway/verification.look",
        "verification/Bookshop/Payments/Gateway/verification.waves",
        "verification/Bookshop/Payments/Gateway/verification.after.0/needed",
    ],
}
"""Each flow's own tasks in a run of the whole recipe in the harness, in the order they ran."""


NAMED_FLOWS = [
    "derive",
    "derive.part",
]
"""The flows a derivation defines, by name: the run and one part."""

NAMED_CHILDREN = [
    "behavior/Bookshop",
    "behavior/Bookshop/Billing",
    "behavior/Bookshop/Payments",
    "behavior/Bookshop/Payments/Gateway",
    "requirements/Bookshop",
    "specification/Bookshop",
    "specification/Bookshop/Billing",
    "specification/Bookshop/Payments",
    "specification/Bookshop/Payments/Gateway",
    "structure/Bookshop",
    "structure/Bookshop/Billing",
    "structure/Bookshop/Payments",
    "structure/Bookshop/Payments/Gateway",
    "system/@root",
    "verification/Bookshop",
    "verification/Bookshop/Billing",
    "verification/Bookshop/Payments",
    "verification/Bookshop/Payments/Gateway",
]
"""The child flows of a run of the whole recipe in the harness, by id."""

NAMED_TASKS = [
    "begin",
    "behavior/Bookshop/Billing/behavior.after.0",
    "behavior/Bookshop/Billing/behavior.after.0/merge",
    "behavior/Bookshop/Billing/behavior.after.0/verify.0",
    "behavior/Bookshop/Billing/behavior.look",
    "behavior/Bookshop/Billing/behavior.waves",
    "behavior/Bookshop/Payments/Gateway/behavior.after.0",
    "behavior/Bookshop/Payments/Gateway/behavior.after.0/merge",
    "behavior/Bookshop/Payments/Gateway/behavior.after.0/verify.0",
    "behavior/Bookshop/Payments/Gateway/behavior.look",
    "behavior/Bookshop/Payments/Gateway/behavior.waves",
    "behavior/Bookshop/Payments/behavior.after.0",
    "behavior/Bookshop/Payments/behavior.after.0/merge",
    "behavior/Bookshop/Payments/behavior.after.0/verify.0",
    "behavior/Bookshop/Payments/behavior.look",
    "behavior/Bookshop/Payments/behavior.waves",
    "behavior/Bookshop/behavior.after.0",
    "behavior/Bookshop/behavior.after.0/merge",
    "behavior/Bookshop/behavior.after.0/verify.0",
    "behavior/Bookshop/behavior.look",
    "behavior/Bookshop/behavior.total.0",
    "behavior/Bookshop/behavior.waves",
    "behavior/checks.0",
    "behavior/ids",
    "behavior/publish",
    "behavior/root",
    "finished",
    "freeze",
    "notes",
    "ready",
    "requirements/Bookshop/requirements.after.0",
    "requirements/Bookshop/requirements.after.0/merge",
    "requirements/Bookshop/requirements.after.0/needed",
    "requirements/Bookshop/requirements.after.0/verify.0",
    "requirements/Bookshop/requirements.look",
    "requirements/Bookshop/requirements.waves",
    "requirements/checks.0",
    "requirements/ids",
    "requirements/publish",
    "requirements/root",
    "specification/Bookshop/Billing/specification.after.0/needed",
    "specification/Bookshop/Billing/specification.look",
    "specification/Bookshop/Billing/specification.waves",
    "specification/Bookshop/Payments/Gateway/specification.after.0/needed",
    "specification/Bookshop/Payments/Gateway/specification.look",
    "specification/Bookshop/Payments/Gateway/specification.waves",
    "specification/Bookshop/Payments/specification.after.0/needed",
    "specification/Bookshop/Payments/specification.look",
    "specification/Bookshop/Payments/specification.verdicts.wave.0",
    "specification/Bookshop/Payments/specification.waves",
    "specification/Bookshop/specification.after.0/needed",
    "specification/Bookshop/specification.look",
    "specification/Bookshop/specification.total.0",
    "specification/Bookshop/specification.total.1",
    "specification/Bookshop/specification.verdicts.wave.0",
    "specification/Bookshop/specification.verdicts.wave.1",
    "specification/Bookshop/specification.waves",
    "specification/checks.0",
    "specification/ids",
    "specification/publish",
    "specification/root",
    "structure/Bookshop/Billing/structure.after.0/needed",
    "structure/Bookshop/Billing/structure.before.0",
    "structure/Bookshop/Billing/structure.before.0/merge",
    "structure/Bookshop/Billing/structure.before.0/verify.0",
    "structure/Bookshop/Billing/structure.look",
    "structure/Bookshop/Billing/structure.waves",
    "structure/Bookshop/Payments/Gateway/structure.after.0/needed",
    "structure/Bookshop/Payments/Gateway/structure.before.0",
    "structure/Bookshop/Payments/Gateway/structure.before.0/merge",
    "structure/Bookshop/Payments/Gateway/structure.before.0/verify.0",
    "structure/Bookshop/Payments/Gateway/structure.look",
    "structure/Bookshop/Payments/Gateway/structure.waves",
    "structure/Bookshop/Payments/structure.after.0",
    "structure/Bookshop/Payments/structure.after.0/merge",
    "structure/Bookshop/Payments/structure.after.0/needed",
    "structure/Bookshop/Payments/structure.after.0/verify.0",
    "structure/Bookshop/Payments/structure.before.0",
    "structure/Bookshop/Payments/structure.before.0/merge",
    "structure/Bookshop/Payments/structure.before.0/verify.0",
    "structure/Bookshop/Payments/structure.look",
    "structure/Bookshop/Payments/structure.waves",
    "structure/Bookshop/structure.after.0",
    "structure/Bookshop/structure.after.0/merge",
    "structure/Bookshop/structure.after.0/needed",
    "structure/Bookshop/structure.after.0/verify.0",
    "structure/Bookshop/structure.look",
    "structure/Bookshop/structure.total.0",
    "structure/Bookshop/structure.total.1",
    "structure/Bookshop/structure.waves",
    "structure/checks.0",
    "structure/ids",
    "structure/publish",
    "structure/root",
    "system/@root/system.before.0",
    "system/@root/system.before.0/merge",
    "system/@root/system.before.0/verify.0",
    "system/@root/system.look",
    "system/@root/system.waves",
    "system/checks.0",
    "system/ids",
    "system/publish",
    "system/root",
    "verdicts/checks.0",
    "verdicts/compute",
    "verdicts/ids",
    "verdicts/publish",
    "verification/Bookshop/Billing/verification.after.0/needed",
    "verification/Bookshop/Billing/verification.look",
    "verification/Bookshop/Billing/verification.waves",
    "verification/Bookshop/Payments/Gateway/verification.after.0/needed",
    "verification/Bookshop/Payments/Gateway/verification.look",
    "verification/Bookshop/Payments/Gateway/verification.waves",
    "verification/Bookshop/Payments/verification.after.0/needed",
    "verification/Bookshop/Payments/verification.look",
    "verification/Bookshop/Payments/verification.waves",
    "verification/Bookshop/verification.after.0/needed",
    "verification/Bookshop/verification.look",
    "verification/Bookshop/verification.total.0",
    "verification/Bookshop/verification.waves",
    "verification/checks.0",
    "verification/ids",
    "verification/publish",
    "verification/root",
    "views/checks.0",
    "views/compute",
    "views/ids",
    "views/publish",
]
"""The tasks of a run of the whole recipe in the harness, by key, sorted."""

NAMED_STEPS = [
    "system",
    "structure",
    "behavior",
    "verification",
    "requirements",
    "specification",
    "verdicts",
    "views",
]
"""The steps of a derivation, one for each pass."""


def test_the_harness_run_of_the_whole_recipe_is_the_run_the_engine_queues(tmp_path: Path) -> None:
    derivation = Derivation(tmp_path, recipe=RECIPE)

    queued = Run.new(RUN, REPO, "derive", T0, trigger="manual")

    assert derivation.new_run(RUN).steps == queued.steps


async def test_a_part_is_cut_its_piece_runs_and_the_part_is_resumed_to_connect(
    derivation: Derivation,
) -> None:
    await derivation.run()

    assert derivation.turns == [  # Billing and Gateway have no piece to connect
        "system/@root/system.before.0",
        "structure/Bookshop/Billing/structure.before.0",
        "structure/Bookshop/Payments/structure.before.0",
        "structure/Bookshop/Payments/Gateway/structure.before.0",
        "structure/Bookshop/Payments/structure.after.0",
        "structure/Bookshop/structure.after.0",
    ]


async def test_the_root_is_not_cut_again_in_the_structure_pass(derivation: Derivation) -> None:
    await derivation.run()

    assert "structure/Bookshop/structure.before.0" not in derivation.turns
    assert "structure/Bookshop/structure.after.0" in derivation.turns


async def test_the_system_turn_runs_once_at_the_root(derivation: Derivation) -> None:
    await derivation.run()

    assert [turn for turn in derivation.turns if turn.startswith("system/")] == [
        "system/@root/system.before.0"
    ]


async def test_a_piece_named_to_be_done_again_runs_again_on_its_own_conversation_and_the_part_is_resumed(  # noqa: E501
    derivation: Derivation,
) -> None:
    instruction = "Give the gateway a port for refunds."
    derivation.script(
        "structure/Bookshop/Payments/structure.after.0",
        connected(again=[{"piece": "Gateway", "instruction": instruction}]),
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    turns = derivation.turns
    connect = turns.index("structure/Bookshop/Payments/structure.after.0")
    assert turns[connect + 1 : connect + 4] == [
        "structure/Bookshop/Payments/Gateway/structure.before.1",
        "structure/Bookshop/Payments/structure.after.0#again1",
        "structure/Bookshop/structure.after.0",
    ]
    threads = derivation.agents.threads
    assert (
        threads["structure/Bookshop/Payments/Gateway/structure.before.1"]
        == (threads["structure/Bookshop/Payments/Gateway/structure.before.0"])
    )
    assert (
        threads["structure/Bookshop/Payments/structure.after.0#again1"]
        == (threads["structure/Bookshop/Payments/structure.after.0"])
    )
    redo = derivation.requests["structure/Bookshop/Payments/Gateway/structure.before.1"]
    assert redo.message.startswith(instruction)


# `again` carried across the rounds of a turn, and a wait held to it (plan-g3 3.17)

GATEWAY_AGAIN = "structure/Bookshop/Payments/Gateway/structure.before.1"
PAYMENTS_BACK = "structure/Bookshop/Payments/structure.after.0#again1"
WAIT = "waits for Gateway to add the port charges"
WAITING = (
    f'        @Mage::NotConnected {{ one = "Checkout"; other = "Gateway"; reason = "{WAIT}"; }}\n'
)


def waits_for_gateway(request: TurnRequest) -> FileWrite:
    return edited(request, PAYMENTS_FILE, (PAYMENTS_REALIZATION, PAYMENTS_REALIZATION + WAITING))


def ties_in_place_of_the_wait(request: TurnRequest) -> FileWrite:
    return edited(request, PAYMENTS_FILE, (WAITING, CHARGES))


async def test_a_piece_named_in_a_round_stays_named_in_the_rounds_after_it(tmp_path: Path) -> None:
    derivation = await ties_world(tmp_path)
    instruction = "Add a port for the charge."
    derivation.script(PAYMENTS_CONNECT, connected(again=one_again("Gateway", instruction)))
    # its pair untied, the turn gets a round, whose result names nothing in `again`
    derivation.script(f"{PAYMENTS_CONNECT}#verify1", making(ties_checkout_to_gateway))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.requests[GATEWAY_AGAIN].message.startswith(instruction)
    assert PAYMENTS_BACK in derivation.turns


async def test_the_pieces_carried_are_done_again_in_the_order_first_named_with_the_last_instruction(
    tmp_path: Path,
) -> None:
    derivation = await ties_world(tmp_path, relations=(CALLS_GATEWAY,))  # Billing, Payments: none
    noise = (
        '        @Mage::NotConnected { one = "Payments"; other = "Billing"; '
        'reason = "They share nothing."; }\n'
    )
    derivation.script(
        ROOT_CONNECT,
        making(
            lambda r: edited(r, "Bookshop.sysml", (BOOKSHOP_DOC, BOOKSHOP_DOC + noise)),
            again=one_again("Payments", "First ask."),
        ),
    )
    derivation.script(
        f"{ROOT_CONNECT}#verify1",
        making(
            lambda r: edited(r, "Bookshop.sysml", (noise, "")),
            again=[*one_again("Billing", "Check the invoice."), *one_again("Payments", "Second.")],
        ),
    )
    derivation.script("structure/Bookshop/Payments/structure.before.1", modelled_whole)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    payments_again = derivation.requests["structure/Bookshop/Payments/structure.before.1"].message
    assert payments_again.startswith("Second.")
    assert "First ask." not in payments_again
    assert derivation.requests["structure/Bookshop/Billing/structure.before.1"].message.startswith(
        "Check the invoice."
    )
    assert "with your instructions: Payments, Billing." in derivation.requests[ROOT_BACK].message


async def test_a_wait_passes_the_gate_while_its_piece_is_named(tmp_path: Path) -> None:
    derivation = await ties_world(tmp_path)
    derivation.script(
        PAYMENTS_CONNECT,
        making(waits_for_gateway, again=one_again("Gateway", "Add the port charges.")),
    )
    derivation.script(PAYMENTS_BACK, making(ties_in_place_of_the_wait))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert f"{PAYMENTS_CONNECT}#verify1" not in derivation.turns
    assert derivation.models.merges_of(PAYMENTS_CONNECT) == [True]
    assert WAIT not in await published_text(derivation, PAYMENTS_FILE)


async def test_a_wait_left_in_the_turn_brought_back_is_sent_back_as_unnamed(
    tmp_path: Path,
) -> None:
    derivation = await ties_world(tmp_path)
    derivation.script(
        PAYMENTS_CONNECT,
        making(waits_for_gateway, again=one_again("Gateway", "Add the port charges.")),
    )
    derivation.script(PAYMENTS_BACK, connected())  # Gateway has run, and the wait still stands
    derivation.script(f"{PAYMENTS_BACK}#verify1", making(ties_in_place_of_the_wait))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    round_ = derivation.requests[f"{PAYMENTS_BACK}#verify1"].message
    assert "wait-unnamed Payments::Payments: " in round_
    assert "because it waits for Gateway" in round_
    # the agent's own checks, which have no result to read, never hold the wait
    assert not [a for a in derivation.agents.checked if "wait-unnamed" in a]
    assert WAIT not in await published_text(derivation, PAYMENTS_FILE)


async def test_the_final_checks_send_back_a_wait_left_at_the_end_of_the_pass(
    tmp_path: Path,
) -> None:
    waiting = (
        '        @Mage::NotConnected { one = "Billing"; other = "Payments"; '
        'reason = "waits for Billing to add a port"; }\n'
    )
    derivation = Derivation(tmp_path, recipe=Recipe(RECIPE.passes[:1]))
    await derivation.start()

    def waiting_system_turn(request: TurnRequest) -> ScriptedTurn:
        (top, text), *rest = system_turn(request).attempts[0]
        writes = ((top, text.replace(BOOKSHOP_DOC, BOOKSHOP_DOC + waiting)), *rest)
        return ScriptedTurn(attempts=(writes,), result=system_turn(request).result)

    redo = "system/Bookshop/system.before.1"
    derivation.script(SYSTEM_TURN, waiting_system_turn)  # a system turn names nothing in `again`
    derivation.script(
        redo,
        making(lambda r: edited(r, "Bookshop.sysml", (waiting, "")), result={"summary": "Tied."}),
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert "wait-unnamed Bookshop::Bookshop: " in derivation.requests[redo].message


GHOST: list[JsonValue] = [{"piece": "Ghost", "instruction": "Fix the ghost."}]
"""A connecting piece's `again` naming a piece that does not exist."""


@pytest.mark.parametrize(
    "again",
    [GHOST, ["Gateway"], "Gateway", [{"piece": "Gateway"}]],
    ids=["ghost", "names", "text", "no instruction"],
)
async def test_a_piece_stuck_on_a_result_the_rules_refuse_is_corrected_in_a_round_and_publishes(
    derivation: Derivation, again: JsonValue
) -> None:
    """A piece whose result the rules refuse to the end (its work stopped, so it ends
    `unsatisfied` with it, as the runner ends it) is no runner's fault: before anything reads
    the result, the flow holds it to the same rules and sends the refusal back as a correction
    round, a new session with the piece's opening message; the round names real pieces only,
    and the piece merges."""
    derivation.script(PAYMENTS_CONNECT, connected(again=again))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    correction = f"{PAYMENTS_CONNECT}#verify1"
    assert [turn for turn in derivation.turns if turn.startswith(PAYMENTS_CONNECT)] == [
        PAYMENTS_CONNECT,
        correction,
    ]
    rules = derivation.agents.rules[PAYMENTS_CONNECT]
    assert rules is not None
    refusal = await rules(
        derivation.requests[correction].checkout, {"summary": "Connected.", "again": again}
    )
    assert refusal is not None
    assert refusal in sent_back(derivation.requests[correction].message)
    assert f"{PAYMENTS_CONNECT}/verify.0" not in derivation.tasks_run  # the result is not read
    assert not [turn for turn in derivation.turns if "Ghost" in turn]
    assert f"{PAYMENTS_CONNECT}/merge" in derivation.tasks_run
    assert await derivation.published() == ["version-1", "version-2"]


async def test_a_piece_whose_correction_round_repeats_the_refused_result_ends_the_run_stuck(
    derivation: Derivation,
) -> None:
    derivation.script(PAYMENTS_CONNECT, connected(again=GHOST))
    derivation.script(f"{PAYMENTS_CONNECT}#verify1", connected(again=GHOST))

    run = await derivation.run()

    assert run.status is RunStatus.FAILED
    assert run.error is not None
    assert run.error.type == "derive-turn-stuck"
    assert "made no progress" in run.error.detail
    assert "Ghost" in run.error.detail  # the refusal, by its own words
    assert "Gateway" in run.error.detail  # the pieces it could have named
    assert f"{PAYMENTS_CONNECT}#verify2" not in derivation.turns
    assert derivation.models.merges_of(PAYMENTS_CONNECT) == []
    assert await derivation.published() == ["version-1"]


async def test_a_turn_that_ends_failed_fails_the_run_with_the_feedback(
    derivation: Derivation,
) -> None:
    feedback = "The gateway's port is not typed by the provider's definition."
    derivation.script(
        "structure/Bookshop/Payments/structure.before.0",
        lambda request: ScriptedTurn(result=TurnResult("failed", None, feedback, Usage(prompts=4))),
    )

    run = await derivation.run()

    assert run.status is RunStatus.FAILED
    assert run.error == RunError("derive-stopped", feedback)
    assert "structure/Bookshop/Payments/Gateway/structure.before.0" not in derivation.turns
    assert await derivation.published() == ["version-1"]


async def test_a_turn_that_ends_without_feedback_says_which_turn_stopped(
    derivation: Derivation,
) -> None:
    derivation.script(
        "structure/Bookshop/Payments/structure.before.0",
        lambda request: ScriptedTurn(result=TurnResult("failed", None, None, Usage(prompts=4))),
    )

    run = await derivation.run()

    assert run.error is not None
    assert run.error.type == "derive-stopped"
    assert "structure/Bookshop/Payments/structure.before.0" in run.error.detail
    assert "failed" in run.error.detail


# The endings of a piece of work on a session, and the rules its result is held to (mtk-r1u.14)

UNAVAILABLE = "Sign in to the agent first."
UNCARRIED: dict[str, JsonValue] = {
    "element": "Nowhere::Port",
    "direction": "in",
    "item": "settled",
    "item_type": "Billing::SettledAmount",
    "asked_by": "Payments::Payments",
}


async def test_a_blocked_piece_of_work_fails_the_run_as_derive_blocked_and_merges_nothing(
    derivation: Derivation,
) -> None:
    reason = "The repository holds no file the gateway could be cut from."
    derivation.script(
        PAYMENTS_CUT,
        lambda request: ScriptedTurn(result=TurnResult("blocked", None, reason, Usage(prompts=1))),
    )

    run = await derivation.run()

    assert run.status is RunStatus.FAILED
    assert run.error == RunError("derive-blocked", reason)
    assert derivation.models.merges_of(PAYMENTS_CUT) == []
    assert await derivation.published() == ["version-1"]
    draft = await derivation.models.documents(REPO, RUN)
    assert "Bookshop/Payments.sysml" in {document.path for document in draft}  # the draft stays


async def test_an_agent_unavailable_in_a_piece_of_work_fails_the_run_as_agent_unavailable(
    derivation: Derivation,
) -> None:
    def unavailable(request: TurnRequest) -> ScriptedTurn:
        raise AgentUnavailable(UNAVAILABLE)

    derivation.script(PAYMENTS_CUT, unavailable)

    run = await derivation.run()

    assert run.status is RunStatus.FAILED
    assert run.error == RunError("agent-unavailable", UNAVAILABLE)
    assert derivation.models.merges_of(PAYMENTS_CUT) == []
    assert await derivation.published() == ["version-1"]


async def test_a_rate_limit_that_outlasts_mages_patience_fails_the_run_as_agent_rate_limited(
    derivation: Derivation,
) -> None:
    def limited(request: TurnRequest) -> ScriptedTurn:
        raise AgentRateLimited(1800.0)

    derivation.script(PAYMENTS_CUT, limited)

    run = await derivation.run()

    assert run.status is RunStatus.FAILED
    assert run.error is not None
    assert run.error.type == "agent-rate-limited"
    assert PAYMENTS_CUT in run.error.detail
    assert "1800 s" in run.error.detail
    assert derivation.models.merges_of(PAYMENTS_CUT) == []
    assert await derivation.published() == ["version-1"]


async def test_an_unavailable_agent_fails_the_run_before_any_pass(tmp_path: Path) -> None:
    derivation = Derivation(tmp_path, unavailable=UNAVAILABLE)
    await derivation.start()

    run = await derivation.run()

    assert run.status is RunStatus.FAILED
    assert run.error == RunError("agent-unavailable", UNAVAILABLE)
    assert derivation.tasks_run == ["ready", "finished"]  # nothing frozen, no notes, no draft
    assert derivation.turns == []
    assert [step.status for step in run.steps] == [StepStatus.SKIPPED, StepStatus.SKIPPED]
    assert await derivation.published() == []


async def test_the_agent_is_asked_once_whether_it_is_ready_as_the_runs_first_task(
    derivation: Derivation,
) -> None:
    await derivation.run_until(PAYMENTS_CUT)

    await derivation.jobs.restart(derivation.run_id)  # the kept task is not run again
    derivation.agents.release(PAYMENTS_CUT)
    run = await derivation.wait()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.tasks_run[:2] == ["ready", "freeze"]
    assert derivation.tasks_run.count("ready") == 1


async def rules_while_held(derivation: Derivation, turn: str) -> tuple[ResultRules, Path]:
    """The rules the flow handed the turn `turn`, and its checkout as the agent meets it: the run
    is held inside the turn until released."""
    await derivation.run_until(turn)
    rules = derivation.agents.rules[turn]
    assert rules is not None
    return rules, derivation.requests[turn].checkout


async def test_a_piece_named_to_do_again_with_no_file_is_refused_by_the_rules(
    derivation: Derivation,
) -> None:
    rules, checkout = await rules_while_held(derivation, PAYMENTS_CONNECT)

    ghost = await rules(checkout, {"summary": "Connected.", "again": one_again("Ghost", "Go.")})
    gateway = await rules(checkout, {"summary": "Connected.", "again": one_again("Gateway", "Go.")})

    assert ghost is not None
    assert "Ghost" in ghost
    assert "Gateway" in ghost  # the pieces it could have named
    assert gateway is None
    derivation.agents.release(PAYMENTS_CONNECT)
    assert (await derivation.wait()).status is RunStatus.SUCCEEDED


async def test_a_request_mage_cannot_carry_is_refused_by_the_rules(derivation: Derivation) -> None:
    rules, checkout = await rules_while_held(derivation, PAYMENTS_CONNECT)

    nowhere = await rules(checkout, {"summary": "Asked.", "again": [], "requests": [UNCARRIED]})
    # Billing's file in the checkout declares `Billing::Billing`: a request MAGE can carry
    billing = await rules(
        checkout,
        {
            "summary": "Asked.",
            "again": [],
            "requests": [{**UNCARRIED, "element": "Billing::Billing"}],
        },
    )

    assert nowhere is not None
    assert "`Nowhere::Port`, which no part's file declares" in nowhere
    assert billing is None
    derivation.agents.release(PAYMENTS_CONNECT)
    assert (await derivation.wait()).status is RunStatus.SUCCEEDED


@pytest.mark.parametrize(
    "again",
    [
        [],
        [{"piece": "Gateway", "instruction": "Add a port."}],
        "Gateway",
        ["Gateway"],
        [{"piece": "Gateway"}],
        [{"piece": "Ghost", "instruction": "Fix the ghost."}],
    ],
    ids=["none", "gateway", "text", "names", "no instruction", "ghost"],
)
@pytest.mark.parametrize(
    "requests",
    [[], [UNCARRIED], [{"element": "Billing::Billing"}]],
    ids=["none", "nowhere", "bare"],
)
async def test_the_rules_and_the_flows_own_check_are_one_function(
    derivation: Derivation, again: JsonValue, requests: JsonValue
) -> None:
    """A result the rules pass never fails the run as `derive-result-invalid`, and one they refuse
    does, with one of their reasons, when a runner at fault keeps it all the same."""
    result: JsonValue = {"summary": "Connected.", "again": again, "requests": requests}
    derivation.agents.ignores_rules = True
    derivation.script(PAYMENTS_CONNECT, lambda request: ScriptedTurn(result=satisfied(result)))
    rules, checkout = await rules_while_held(derivation, PAYMENTS_CONNECT)
    refusal = await rules(checkout, result)

    derivation.agents.release(PAYMENTS_CONNECT)
    run = await derivation.wait()

    invalid = run.error if run.error and run.error.type == "derive-result-invalid" else None
    assert (invalid is None) == (refusal is None)
    if invalid is not None:
        assert refusal is not None
        assert invalid.detail in refusal


# A turn whose result was still refused when it ended (ruling R38): it ends `unsatisfied`, and is
# gated, merged and published as a satisfied turn is; every refusal of every turn is kept with
# the run, in order, with how the turn ended

ROUNDS = 2
"""The results a refused turn of these tests gives."""

OBJECTIONS = tuple(
    f"Round {n}: the cut does not say why the codes differ." for n in range(1, ROUNDS + 1)
)
"""Why each of its results was refused; the most useful objection may come early."""


def refused(turn: Turn, ending: TurnEnding, objections: tuple[str, ...] = OBJECTIONS) -> Turn:
    """`turn` with the same writes and the same result, ended `ending` after its result was
    refused once for each of `objections`."""

    def play(request: TurnRequest) -> ScriptedTurn:
        scripted = turn(request)
        ended = TurnResult(
            ending,
            scripted.result.result,
            objections[-1],
            Usage(prompts=len(objections) + 1),
            objections=objections,
        )
        return replace(scripted, result=ended)

    return play


async def test_an_unsatisfied_turn_is_gated_merged_and_published_and_its_objections_kept(
    derivation: Derivation,
) -> None:
    derivation.script(PAYMENTS_CUT, refused(payments_cut, "unsatisfied"))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert f"{PAYMENTS_CUT}/verify.0" in derivation.tasks_run
    assert derivation.models.merges_of(PAYMENTS_CUT) == [True]
    assert "structure/Bookshop/Payments/Gateway/structure.before.0" in derivation.turns
    assert await derivation.published() == ["version-1", "version-2"]
    assert "part def Gateway" in await published_text(derivation, GATEWAY_FILE_OF_PAYMENTS)
    assert await derivation.files.objections(REPO, RUN) == {
        PAYMENTS_CUT: TurnObjections("unsatisfied", OBJECTIONS)
    }


async def test_a_turn_satisfied_after_refusals_keeps_them_too(derivation: Derivation) -> None:
    refusals = OBJECTIONS[: ROUNDS - 1]
    derivation.script(PAYMENTS_CUT, refused(payments_cut, "satisfied", refusals))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert await derivation.files.objections(REPO, RUN) == {
        PAYMENTS_CUT: TurnObjections("satisfied", refusals)
    }


async def test_a_turn_that_stops_the_run_keeps_its_objections(derivation: Derivation) -> None:
    derivation.script(PAYMENTS_CUT, refused(payments_cut, "failed"))

    run = await derivation.run()

    assert run.error == RunError("derive-stopped", OBJECTIONS[-1])
    assert await derivation.files.objections(REPO, RUN) == {
        PAYMENTS_CUT: TurnObjections("failed", OBJECTIONS)
    }


async def test_a_run_whose_graders_passed_every_turn_first_time_keeps_no_objection(
    derivation: Derivation,
) -> None:
    await derivation.run()

    assert await derivation.files.objections(REPO, RUN) == {}


async def test_an_unsatisfied_turn_with_a_problem_is_corrected_by_the_gate_as_a_satisfied_one(
    tmp_path: Path,
) -> None:
    """The turn's grader never passes, and its model leaves a pair untied: the gate sends it back
    as a correction round, a turn of its own (`#verify1`) with a fresh count of grader rounds
    (the agent port's contract holds that count), which ties the pair, its grader refusing it
    too; the turn then merges, and each round's objections are kept under its own name."""
    derivation = await ties_world(tmp_path)
    correction = f"{PAYMENTS_CONNECT}#verify1"
    later = tuple(f"Again, round {n}." for n in range(1, ROUNDS + 1))
    derivation.script(PAYMENTS_CONNECT, refused(connected(), "unsatisfied"))
    derivation.script(correction, refused(making(ties_checkout_to_gateway), "unsatisfied", later))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert [turn for turn in derivation.turns if turn.startswith(PAYMENTS_CONNECT)] == [
        PAYMENTS_CONNECT,
        correction,
    ]
    assert "relation-untied Payments::Payments: " in derivation.requests[correction].message
    assert derivation.models.merges_of(PAYMENTS_CONNECT) == [True]
    assert CHARGES in await published_text(derivation, PAYMENTS_FILE)
    assert await derivation.files.objections(REPO, RUN) == {
        PAYMENTS_CONNECT: TurnObjections("unsatisfied", OBJECTIONS),
        correction: TurnObjections("unsatisfied", later),
    }


# A turn's `prepare` and `scaffolds`: code writes into the turn's checkout before the agent and
# after it (plan "Taming the turns", task 3.3)

GATEWAY_USAGE = "        part gateway : Gateway::Gateway;\n"
GATEWAY_USED = "part gateway : Gateway::Gateway"  # as published, where ids follow it
BILLING_VERIFICATION = "Bookshop/BillingVerification.sysml"
GATEWAY_FILE_OF_PAYMENTS = "Bookshop/Payments/Gateway.sysml"


def definition_of(part: PartRef) -> str:
    name = part.path.rsplit("/", 1)[-1]
    return f"{name}::{name}"


def piece_usages(given: ScaffoldInput) -> tuple[ModelEdit, ...]:
    """A test scaffold: a usage of each piece with a file of its own that the part's definition
    lacks, named for the piece."""
    folder, definition = f"{given.part.path}/", definition_of(given.part)
    names = {element.qualified_name for element in given.facts.elements}
    pieces = [
        document.path.removeprefix(folder).removesuffix(".sysml")
        for document in given.documents
        if document.path.startswith(folder) and "/" not in document.path.removeprefix(folder)
    ]
    return tuple(
        AddPart(given.part.file, definition, lower_first(piece), f"{piece}::{piece}")
        for piece in pieces
        if f"{definition}::{lower_first(piece)}" not in names
    )


def verification_package(given: ScaffoldInput) -> tuple[ModelEdit, ...]:
    """A test `prepare`: the part's verification file, `<System>/<Part>Verification.sysml`, as an
    empty package. It always asks for it: the runner creates only a document the checkout lacks."""
    system, name = given.part.path.split("/", 1)[0], given.part.path.rsplit("/", 1)[-1]
    return (AddPackage(f"{system}/{name}Verification.sysml", f"{name}Verification"),)


def recording(seen: list[ScaffoldInput]) -> Scaffold:
    """A test scaffold that writes nothing and adds what it is given to `seen`."""

    def scaffold(given: ScaffoldInput) -> tuple[ModelEdit, ...]:
        seen.append(given)
        return ()

    return scaffold


def scaffolding(
    *,
    prepare: tuple[Scaffold, ...] = (),
    scaffolds: tuple[Scaffold, ...] = (),
    stages: Mapping[str, Stage] = STAGES,
) -> dict[str, Stage]:
    """`stages` with the structure stage's cutting turn given `prepare` and `scaffolds`."""
    structure = stages["structure"]
    assert structure.before is not None
    cut = replace(structure.before, prepare=prepare, scaffolds=scaffolds)
    return {**stages, "structure": replace(structure, before=cut)}


def cuts_without_the_usage(request: TurnRequest) -> ScriptedTurn:
    """Payments' cut, leaving out its usage of Gateway."""
    cut = payments_cut(request)
    (path, text), gateway = cut.attempts[0]
    assert GATEWAY_USAGE in text
    return ScriptedTurn(
        attempts=(((path, text.replace(GATEWAY_USAGE, "", 1)), gateway),), result=cut.result
    )


def listing(*skills: str, stages: Mapping[str, Stage] = STAGES) -> dict[str, Stage]:
    """`stages` with the system stage's turn listing `skills`."""
    system = stages["system"]
    assert system.before is not None
    turn = replace(system.before, skills=skills)
    return {**stages, "system": replace(system, before=turn)}


async def test_a_turn_that_lists_skills_hands_them_to_its_request(tmp_path: Path) -> None:
    derivation = Derivation(
        tmp_path,
        stages=listing("mage-spec-generation", "mage-code-analysis"),
        skills=frozenset({"mage-spec-generation", "mage-code-analysis"}),
    )
    await derivation.start()

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.requests[SYSTEM_TURN].skills == (
        "mage-spec-generation",
        "mage-code-analysis",
    )
    assert all(
        request.skills == () for turn, request in derivation.requests.items() if turn != SYSTEM_TURN
    )


async def test_a_turn_carries_the_code_files_its_part_realizes_on_its_request(
    derivation: Derivation,
) -> None:
    """What a direct turn is shown whole (ruling R41): the code files the turn's message lists."""
    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.requests[SYSTEM_TURN].code_files == tuple(sorted(CODE))
    assert derivation.requests[BILLING_CUT].code_files == ("services/billing.py",)


def reading(*reads: ReadKind, stages: Mapping[str, Stage] = STAGES) -> dict[str, Stage]:
    """`stages` with the system stage's turn reading `reads`."""
    system = stages["system"]
    assert system.before is not None
    return {**stages, "system": replace(system, before=replace(system.before, reads=reads))}


async def test_a_turn_carries_the_documents_and_test_files_it_reads_on_its_request(
    tmp_path: Path,
) -> None:
    """What a direct turn is shown of what its texts tell it to read (D2): the documents the
    evidence lists, then every test file."""
    derivation = Derivation(
        tmp_path, stages=reading("documents", "tests"), tests=frozenset({TEST_FILE})
    )
    await derivation.start()

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.requests[SYSTEM_TURN].read_files == ("README.md", TEST_FILE)
    assert derivation.requests[BILLING_CUT].read_files == ()  # its turn reads nothing more


async def test_a_run_whose_turn_lists_a_skill_nobody_vendors_fails_as_an_invalid_recipe(
    tmp_path: Path,
) -> None:
    derivation = Derivation(tmp_path, stages=listing("mage-spec-generation"), skills=frozenset())
    await derivation.start()

    run = await derivation.run()

    assert run.status is RunStatus.FAILED
    assert run.error is not None
    assert run.error.type == "recipe-invalid"
    assert "mage-spec-generation" in run.error.detail
    assert derivation.turns == []


async def scaffolding_world(folder: Path, stages: Mapping[str, Stage]) -> Derivation:
    derivation = Derivation(folder, stages=stages)
    await derivation.start()
    return derivation


async def test_what_a_scaffold_writes_after_the_agent_is_merged_with_the_turn(
    tmp_path: Path,
) -> None:
    derivation = await scaffolding_world(tmp_path, scaffolding(scaffolds=(piece_usages,)))
    derivation.script(PAYMENTS_CUT, cuts_without_the_usage)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert (await published_text(derivation, PAYMENTS_FILE)).count(GATEWAY_USED) == 1


async def test_a_scaffold_adds_nothing_the_agent_wrote_itself(tmp_path: Path) -> None:
    derivation = await scaffolding_world(tmp_path, scaffolding(scaffolds=(piece_usages,)))

    run = await derivation.run()  # the toy's cut writes the usage of Gateway itself

    assert run.status is RunStatus.SUCCEEDED
    assert (await published_text(derivation, PAYMENTS_FILE)).count(GATEWAY_USED) == 1


async def test_a_scaffold_sees_what_the_scaffold_before_it_wrote(tmp_path: Path) -> None:
    seen: list[ScaffoldInput] = []
    derivation = await scaffolding_world(
        tmp_path, scaffolding(scaffolds=(piece_usages, recording(seen)))
    )
    derivation.script(PAYMENTS_CUT, cuts_without_the_usage)

    await derivation.run()

    payments = [given for given in seen if given.part.path == "Bookshop/Payments"]
    # the agent's own checks (no result yet), the round's end and its gate (with the result)
    assert {given.result.get("summary") for given in payments} == {None, "Cut off the gateway."}
    for given in payments:
        assert "Payments::Payments::gateway" in {e.qualified_name for e in given.facts.elements}
        (document,) = [d for d in given.documents if d.path == PAYMENTS_FILE]
        assert GATEWAY_USAGE in document.text


async def test_what_prepare_creates_is_in_the_checkout_when_the_agent_starts(
    tmp_path: Path,
) -> None:
    derivation = await scaffolding_world(tmp_path, scaffolding(prepare=(verification_package,)))
    read: list[str] = []

    def reads_its_verification_file(request: TurnRequest) -> ScriptedTurn:
        read.append((request.checkout / BILLING_VERIFICATION).read_text(encoding="utf-8"))
        return modelled_whole(request)

    derivation.script(BILLING_CUT, reads_its_verification_file)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert read == ["package BillingVerification;\n"]
    assert BILLING_VERIFICATION in derivation.requests[BILLING_CUT].message  # a model file
    assert "package BillingVerification" in await published_text(derivation, BILLING_VERIFICATION)


async def test_a_file_prepare_would_create_that_the_checkout_has_is_left_byte_for_byte(
    tmp_path: Path,
) -> None:
    def into_billings_verification_file(given: ScaffoldInput) -> tuple[ModelEdit, ...]:
        # valid on the file as it is: only the runner's rule keeps prepare from writing it
        return (AddPartDef(BILLING_VERIFICATION, "BillingVerification", "Probe", "A probe."),)

    derivation = await scaffolding_world(
        tmp_path,
        scaffolding(prepare=(verification_package, into_billings_verification_file)),
    )
    agents_own = "// written by the system's agent\npackage BillingVerification;\n"

    def writes_billings_verification_file(request: TurnRequest) -> ScriptedTurn:
        turn = system_turn(request)
        writes = (*turn.attempts[0], (BILLING_VERIFICATION, agents_own))
        return ScriptedTurn(attempts=(writes,), result=turn.result)

    derivation.script(SYSTEM_TURN, writes_billings_verification_file)
    derivation.agents.hold(BILLING_CUT)
    await derivation.submit()
    async with asyncio.timeout(10):
        await derivation.agents.held(BILLING_CUT)

    checkout = derivation.requests[BILLING_CUT].checkout
    draft = {d.path: d.text for d in await derivation.models.documents(REPO, RUN)}
    at_the_start = (checkout / BILLING_VERIFICATION).read_text(encoding="utf-8")
    derivation.agents.release(BILLING_CUT)
    run = await derivation.wait()

    assert at_the_start == draft[BILLING_VERIFICATION]
    assert run.status is RunStatus.SUCCEEDED


async def test_a_model_with_errors_after_the_agent_is_not_scaffolded_and_the_turn_ends_as_before(
    tmp_path: Path,
) -> None:
    seen: list[ScaffoldInput] = []
    # Payments' rerun renames the port definition Billing's port conjugates: the error lies in
    # Billing's file, outside Payments, so the gate sets it aside and that cut merges
    derivation = await sibling_broken_world(
        tmp_path, scaffolding(scaffolds=(recording(seen),), stages=TIES)
    )
    rerun = "structure/Bookshop/Payments/structure.before.1"
    derivation.script("structure/Bookshop/structure.before.1", stop_here)  # the final checks'

    run = await derivation.run()

    assert run.error is not None
    assert run.error.type == "derive-stopped"  # where the final checks run the root again
    assert derivation.models.merges_of(rerun) == [True]
    payments = [given for given in seen if given.part.path == "Bookshop/Payments"]
    assert payments  # its first cut, before the rename, was scaffolded
    for given in payments:  # the rerun, which left the model broken, was not
        (own,) = [d for d in given.documents if d.path == PAYMENTS_FILE]
        assert "PaymentPort" in own.text


async def test_a_scaffold_edit_the_tool_refuses_is_a_problem_of_the_turn_and_writes_nothing(
    tmp_path: Path,
) -> None:
    seen: list[ScaffoldInput] = []
    mistyped = AddPart(PAYMENTS_FILE, "Payments::Payments", "gateway", "Gateway::Gatewy")

    def mistyped_usage(given: ScaffoldInput) -> tuple[ModelEdit, ...]:
        names = {element.qualified_name for element in given.facts.elements}
        if given.part.path != "Bookshop/Payments" or "Payments::Payments::gateway" in names:
            return ()
        return (mistyped,)

    derivation = await scaffolding_world(
        tmp_path, scaffolding(scaffolds=(mistyped_usage, recording(seen)))
    )
    correction = f"{PAYMENTS_CUT}#verify1"
    derivation.script(PAYMENTS_CUT, cuts_without_the_usage)
    derivation.script(
        correction,
        making(
            lambda r: edited(
                r, PAYMENTS_FILE, (PAYMENTS_REALIZATION, PAYMENTS_REALIZATION + GATEWAY_USAGE)
            ),
            result={"summary": "Wrote the usage myself."},
        ),
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    (first, *_) = derivation.agents.checked_by[PAYMENTS_CUT]
    assert (
        f"invalid {PAYMENTS_FILE}: MAGE's code adds the part usage `gateway : Gateway::Gatewy` in "
        "`Payments::Payments` when your work ends, and OpenSysML refuses it: "
    ) in first
    assert "rename the definition `Gateway::Gatewy`" in first
    assert "MAGE's generated name or reference" in first
    assert "Gatewy" in derivation.requests[correction].message  # the gate sent it back
    assert "Gatewy" not in await published_text(derivation, PAYMENTS_FILE)
    assert (await published_text(derivation, PAYMENTS_FILE)).count(GATEWAY_USED) == 1
    assert "Bookshop/Payments" in {given.part.path for given in seen}  # the next one ran


async def test_a_scaffold_that_reads_the_rounds_result_is_applied_at_the_gate_alone(
    tmp_path: Path,
) -> None:
    mistyped = AddPart(PAYMENTS_FILE, "Payments::Payments", "gateway", "Gateway::Gatewy")

    def from_the_result(given: ScaffoldInput) -> tuple[ModelEdit, ...]:
        names = {element.qualified_name for element in given.facts.elements}
        if given.result.get("summary") != "Cut off the gateway.":
            return ()  # the agent's own checks have no result yet
        if "Payments::Payments::gateway" in names:
            return ()
        return (mistyped,)

    derivation = await scaffolding_world(tmp_path, scaffolding(scaffolds=(from_the_result,)))
    correction = f"{PAYMENTS_CUT}#verify1"
    derivation.script(PAYMENTS_CUT, cuts_without_the_usage)
    derivation.script(
        correction,
        making(
            lambda r: edited(
                r, PAYMENTS_FILE, (PAYMENTS_REALIZATION, PAYMENTS_REALIZATION + GATEWAY_USAGE)
            ),
            result={"summary": "Wrote the usage myself."},
        ),
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert not [a for a in derivation.agents.checked_by[PAYMENTS_CUT] if "Gatewy" in a]
    assert "Gatewy" in derivation.requests[correction].message  # the gate, with the result
    assert (await published_text(derivation, PAYMENTS_FILE)).count(GATEWAY_USED) == 1


def with_the_checkout_connected_by_scaffold() -> dict[str, Stage]:
    """`TIES` with Payments' connecting turn given a scaffold that connects Checkout to Gateway."""

    def connects_checkout_to_gateway(given: ScaffoldInput) -> tuple[ModelEdit, ...]:
        names = {element.qualified_name for element in given.facts.elements}
        if given.part.path != "Bookshop/Payments" or "Payments::Payments::charges" in names:
            return ()
        return (
            AddConnection(PAYMENTS_FILE, "Payments::Payments", "charges", "checkout", "gateway"),
        )

    structure = TIES["structure"]
    assert structure.after is not None
    connect = replace(structure.after, scaffolds=(connects_checkout_to_gateway,))
    return {**TIES, "structure": replace(structure, after=connect)}


async def test_a_turns_own_checks_see_the_model_as_its_scaffolds_will_complete_it(
    tmp_path: Path,
) -> None:
    derivation = await ties_world(tmp_path, stages=with_the_checkout_connected_by_scaffold())
    derivation.script(PAYMENTS_CONNECT, connected())  # it ties nothing itself

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.agents.checked_by[PAYMENTS_CONNECT] == ["0 problems"]
    assert not [turn for turn in derivation.turns if turn.startswith(f"{PAYMENTS_CONNECT}#")]
    assert "connection charges connect checkout to gateway" in await published_text(
        derivation, PAYMENTS_FILE
    )


async def test_a_scaffold_adds_nothing_inside_a_piece_file_the_turn_created(
    tmp_path: Path,
) -> None:
    seen: list[ScaffoldInput] = []
    into_gateway = AddPartDef(GATEWAY_FILE_OF_PAYMENTS, "Gateway", "Extra", "An extra part.")

    def into_the_piece_and_its_own_file(given: ScaffoldInput) -> tuple[ModelEdit, ...]:
        if given.part.path != "Bookshop/Payments":
            return ()
        return (into_gateway, *piece_usages(given))

    derivation = await scaffolding_world(
        tmp_path, scaffolding(scaffolds=(into_the_piece_and_its_own_file, recording(seen)))
    )
    derivation.script(PAYMENTS_CUT, cuts_without_the_usage)  # it creates Gateway's file

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert "Extra" not in await published_text(derivation, GATEWAY_FILE_OF_PAYMENTS)
    assert (await published_text(derivation, PAYMENTS_FILE)).count(GATEWAY_USED) == 1
    payments = [given for given in seen if given.part.path == "Bookshop/Payments"]
    assert payments  # in its checks and at its round's end
    for given in payments:
        (gateway,) = [d for d in given.documents if d.path == GATEWAY_FILE_OF_PAYMENTS]
        assert "Extra" not in gateway.text


async def test_a_scaffold_changes_nothing_an_earlier_pass_published(tmp_path: Path) -> None:
    seen: list[ScaffoldInput] = []
    payer = AddPart(BILLING_FILE, "Billing::Billing", "payer", "Payments::Payments")

    def adds_a_payer_to_billing(given: ScaffoldInput) -> tuple[ModelEdit, ...]:
        names = {element.qualified_name for element in given.facts.elements}
        if given.part.path != "Bookshop/Billing" or "Billing::Billing::payer" in names:
            return ()
        return (payer,)

    derivation = await probe_world(tmp_path, scaffolds=(adds_a_payer_to_billing, recording(seen)))
    derivation.agents.hold(BILLING_PROBE)
    await derivation.submit()
    async with asyncio.timeout(10):
        await derivation.agents.held(BILLING_PROBE)
    structure = await derivation.models.current(REPO)
    assert structure is not None
    published = await FakeSysmlTool().facts(structure.documents)
    derivation.agents.release(BILLING_PROBE)
    run = await derivation.wait()

    assert run.status is RunStatus.SUCCEEDED
    billing = [given for given in seen if given.part.path == "Bookshop/Billing"]
    assert billing  # in its checks and at its round's end
    for given in [*billing]:
        assert set(published.elements) <= set(given.facts.elements)
        assert set(published.joinings) <= set(given.facts.joinings)
        assert "Billing::Billing::payer" in {e.qualified_name for e in given.facts.elements}
    probe = await derivation.models.current(REPO)
    assert probe is not None
    assert set(published.elements) <= set((await FakeSysmlTool().facts(probe.documents)).elements)


async def test_a_correction_round_of_a_turn_with_ties_is_scaffolded_with_its_own_result(
    tmp_path: Path,
) -> None:
    seen: list[ScaffoldInput] = []
    structure = TIES["structure"]
    assert structure.after is not None
    connect = replace(structure.after, scaffolds=(recording(seen),))
    derivation = await ties_world(
        tmp_path, stages={**TIES, "structure": replace(structure, after=connect)}
    )
    derivation.script(PAYMENTS_CONNECT, connected())  # its grader satisfied, the pair untied
    derivation.script(
        f"{PAYMENTS_CONNECT}#verify1",
        making(ties_checkout_to_gateway, result={"summary": "Tied.", "again": []}),
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    payments = [given for given in seen if given.part.path == "Bookshop/Payments"]
    ended = [given.result["summary"] for given in payments if given.result]
    assert ended == ["Connected.", "Connected.", "Tied.", "Tied."]  # each round's end, its gate
    (pairs,) = {given.pairs for given in payments}  # its own part's pairs, given with ties
    assert pairs is not None
    assert [one.part for one in pairs] == ["Payments::Payments"]
    assert {given.own_tests for given in payments} == {None}  # it has no `tests` evidence


async def test_a_run_killed_after_the_scaffolds_were_written_writes_nothing_twice(
    tmp_path: Path,
) -> None:
    derivation = await scaffolding_world(
        tmp_path, scaffolding(prepare=(verification_package,), scaffolds=(piece_usages,))
    )
    derivation.script(PAYMENTS_CUT, cuts_without_the_usage)
    derivation.files.held_write = PAYMENTS_FILE  # the scaffolds' write, inside the turn's task
    await derivation.submit()
    async with asyncio.timeout(10):
        await derivation.files.wrote.wait()

    await derivation.jobs.restart(derivation.run_id)
    run = await derivation.wait()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.agents.entered.count(PAYMENTS_CUT) == 2  # entered again, not run again
    assert derivation.agents.asked.count(PAYMENTS_CUT) == 1
    assert (await published_text(derivation, PAYMENTS_FILE)).count(GATEWAY_USED) == 1
    verification = await published_text(derivation, "Bookshop/PaymentsVerification.sysml")
    assert verification.count("package PaymentsVerification") == 1


async def test_a_scaffold_of_a_turn_given_the_tests_is_given_the_parts_own_test_files(
    tmp_path: Path,
) -> None:
    seen: list[ScaffoldInput] = []
    derivation = await probe_world(tmp_path, evidence=("tests",), scaffolds=(recording(seen),))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert {given.part.path: given.own_tests for given in seen} == {
        "Bookshop": frozenset({SEED_TEST}),  # at the root, those that reach no part
        "Bookshop/Billing": frozenset({BILLING_TEST}),
        "Bookshop/Payments": frozenset(),
        "Bookshop/Payments/Gateway": frozenset({GATEWAY_TEST}),
    }
    assert {given.pairs for given in seen} == {None}  # a turn without ties is given none
    assert {given.tests for given in seen} == {frozenset({BILLING_TEST, GATEWAY_TEST, SEED_TEST})}


# A turn's `refusals`: what code cannot write for the agent sends the turn back, with the gate's
# own problems (plan "Taming the turns", task 3.4)

FOUND = "MAGE found these in your work: fix each, then call `submit` again."
CUT_SAID = "Cut off the gateway."


def refusing(*refusals: Refusal, stages: Mapping[str, Stage] = STAGES) -> dict[str, Stage]:
    """`stages` with the structure stage's cutting turn given `refusals`."""
    structure = stages["structure"]
    assert structure.before is not None
    cut = replace(structure.before, refusals=refusals)
    return {**stages, "structure": replace(structure, before=cut)}


def refusing_the_summary(seen: list[ScaffoldInput], sentence: str) -> Refusal:
    """A test refusal that gives `sentence` for Payments' cut as long as its summary says
    `CUT_SAID`, and records what it is given."""

    def refusal(given: ScaffoldInput) -> tuple[str, ...]:
        seen.append(given)
        said = given.part.path == "Bookshop/Payments" and given.result.get("summary") == CUT_SAID
        return (sentence,) if said else ()

    return refusal


def recording_refusal(seen: list[ScaffoldInput]) -> Refusal:
    def refusal(given: ScaffoldInput) -> tuple[str, ...]:
        seen.append(given)
        return ()

    return refusal


def says_it_better(request: TurnRequest) -> ScriptedTurn:
    return ScriptedTurn(
        attempts=((),), result=satisfied({"summary": "Cut off the gateway for good."})
    )


async def test_a_turn_is_sent_back_once_for_a_refusal_and_merges_once_its_agent_clears_it(
    tmp_path: Path,
) -> None:
    seen: list[ScaffoldInput] = []
    sentence = "Your summary is too short: say what you cut."
    derivation = await scaffolding_world(tmp_path, refusing(refusing_the_summary(seen, sentence)))
    derivation.script(f"{PAYMENTS_CUT}#verify1", says_it_better)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert sent_back(derivation.requests[f"{PAYMENTS_CUT}#verify1"].message) == (
        f"{FOUND}\n\n- {sentence}"
    )
    assert f"{PAYMENTS_CUT}#verify2" not in derivation.turns
    assert derivation.models.merges_of(PAYMENTS_CUT) == [True]
    payments = [given for given in seen if given.part.path == "Bookshop/Payments"]
    assert [given.result.get("summary") for given in payments] == [
        CUT_SAID,
        "Cut off the gateway for good.",
    ]  # each gate hands the refusal the round's result


async def test_a_refusal_that_gives_nothing_changes_nothing(tmp_path: Path) -> None:
    seen: list[ScaffoldInput] = []
    derivation = await scaffolding_world(tmp_path, refusing(recording_refusal(seen)))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert seen  # it was asked
    assert not [turn for turn in derivation.turns if "#verify" in turn]


async def test_a_refusal_is_not_run_for_a_model_with_errors(tmp_path: Path) -> None:
    seen: list[ScaffoldInput] = []
    # as `test_a_model_with_errors_after_the_agent_is_not_scaffolded...`: Payments' rerun leaves an
    # error in Billing's file, which the gate sets aside, so the gate has no facts to give a refusal
    derivation = await sibling_broken_world(
        tmp_path, refusing(recording_refusal(seen), stages=TIES)
    )
    derivation.script("structure/Bookshop/structure.before.1", stop_here)  # the final checks'

    run = await derivation.run()

    assert run.error is not None
    assert derivation.models.merges_of("structure/Bookshop/Payments/structure.before.1") == [True]
    payments = [given for given in seen if given.part.path == "Bookshop/Payments"]
    assert payments  # its first cut, before the rename, was asked
    for given in payments:  # the rerun, which left the model broken, was not
        (own,) = [d for d in given.documents if d.path == PAYMENTS_FILE]
        assert "PaymentPort" in own.text


async def test_a_refusal_joins_the_gates_own_problems_in_one_message(tmp_path: Path) -> None:
    mistyped = AddPart(PAYMENTS_FILE, "Payments::Payments", "gateway", "Gateway::Gatewy")

    def mistyped_usage(given: ScaffoldInput) -> tuple[ModelEdit, ...]:
        names = {element.qualified_name for element in given.facts.elements}
        if given.part.path != "Bookshop/Payments" or "Payments::Payments::gateway" in names:
            return ()
        return (mistyped,)

    sentence = "Your summary is too short: say what you cut."
    stages = refusing(refusing_the_summary([], sentence))
    structure = stages["structure"]
    assert structure.before is not None
    stages = {
        **stages,
        "structure": replace(
            structure, before=replace(structure.before, scaffolds=(mistyped_usage,))
        ),
    }
    derivation = await scaffolding_world(tmp_path, stages)
    correction = f"{PAYMENTS_CUT}#verify1"
    derivation.script(PAYMENTS_CUT, cuts_without_the_usage)
    derivation.script(
        correction,
        making(
            lambda r: edited(
                r, PAYMENTS_FILE, (PAYMENTS_REALIZATION, PAYMENTS_REALIZATION + GATEWAY_USAGE)
            ),
            result={"summary": "Wrote the usage myself."},
        ),
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    message = derivation.requests[correction].message
    assert "Gatewy" in message  # the gate's own problem, first
    assert message.endswith(f"{FOUND}\n\n- {sentence}")
    assert message.index("Gatewy") < message.index(FOUND)


async def test_a_refusal_is_given_the_model_as_the_end_of_the_round_completes_it(
    tmp_path: Path,
) -> None:
    seen: list[ScaffoldInput] = []
    derivation = await scaffolding_world(
        tmp_path, scaffolding_and_refusing(piece_usages, recording_refusal(seen))
    )
    derivation.script(PAYMENTS_CUT, cuts_without_the_usage)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    payments = [given for given in seen if given.part.path == "Bookshop/Payments"]
    assert payments
    for given in payments:
        assert "Payments::Payments::gateway" in {e.qualified_name for e in given.facts.elements}


def scaffolding_and_refusing(scaffold: Scaffold, refusal: Refusal) -> dict[str, Stage]:
    structure = STAGES["structure"]
    assert structure.before is not None
    cut = replace(structure.before, scaffolds=(scaffold,), refusals=(refusal,))
    return {**STAGES, "structure": replace(structure, before=cut)}


async def test_a_tool_of_mages_failing_in_a_turn_ends_the_run_naming_the_tool(
    derivation: Derivation,
) -> None:
    def helper_gone(request: TurnRequest) -> ScriptedTurn:
        raise ToolFailed("OpenSysML", "ConnectionError: the helper went away")

    derivation.script("structure/Bookshop/Payments/structure.before.0", helper_gone)

    run = await derivation.run()

    assert run.error == RunError(
        "tool-failed",
        "OpenSysML, a tool of MAGE's, failed in the piece of work "
        "structure/Bookshop/Payments/structure.before.0: ConnectionError: the helper went away",
    )


async def test_a_tool_of_mages_failing_outside_every_turn_ends_the_run_naming_the_tool(
    derivation: Derivation,
) -> None:
    derivation.sysml.tool_down_in = "system/checks.0"

    run = await derivation.run()

    assert run.error == RunError(
        "tool-failed", "OpenSysML, a tool of MAGE's, failed: ConnectionError: the helper went away"
    )


async def test_an_error_neither_the_model_nor_a_tool_named_never_blames_the_agent(
    derivation: Derivation,
) -> None:
    def broken(request: TurnRequest) -> ScriptedTurn:
        raise KeyError("a name")

    derivation.script("structure/Bookshop/Payments/structure.before.0", broken)

    run = await derivation.run()

    assert run.error == RunError(
        "turn-failed",
        "The piece of work structure/Bookshop/Payments/structure.before.0 raised KeyError, "
        "which neither the model service nor a tool of MAGE's named.",
    )


async def test_a_piece_whose_put_back_fails_fails_the_run_naming_the_piece(
    derivation: Derivation, monkeypatch: pytest.MonkeyPatch
) -> None:
    failing = "structure/Bookshop/Payments/structure.before.0"
    enter = derivation.agents.enter

    async def entering(request: TurnRequest) -> bool:
        if request.message_id == failing:  # the checkout cannot be put back as it was
            raise PermissionError(13, "Permission denied")
        return await enter(request)

    monkeypatch.setattr(derivation.agents, "enter", entering)

    run = await derivation.run()

    assert run.error == RunError(
        "turn-failed",
        f"The piece of work {failing} raised PermissionError, which neither the model service "
        "nor a tool of MAGE's named.",
    )


async def test_two_turns_that_changed_one_file_end_the_run_as_a_stated_conflict(
    tmp_path: Path,
) -> None:
    derivation = Derivation(tmp_path, uses=frozenset())  # Billing and Payments side by side
    await derivation.start()
    billing, payments = (
        "structure/Bookshop/Billing/structure.before.0",
        "structure/Bookshop/Payments/structure.before.0",
    )

    def also_in_the_systems_file(turn: Turn, doc: str) -> Turn:
        def edit(request: TurnRequest) -> ScriptedTurn:
            scripted = turn(request)
            system = edited(request, "Bookshop.sysml", ("Sells books online.", doc))
            return ScriptedTurn(result=scripted.result, attempts=((*scripted.attempts[0], system),))

        return edit

    derivation.script(billing, also_in_the_systems_file(modelled_whole, "Bills books."))
    derivation.script(payments, also_in_the_systems_file(payments_cut, "Takes payment."))
    derivation.agents.hold(billing)
    derivation.agents.hold("structure/Bookshop/Payments/structure.after.0")
    await derivation.submit()
    async with asyncio.timeout(10):
        await derivation.agents.held(billing)
        await derivation.agents.held("structure/Bookshop/Payments/structure.after.0")

    derivation.agents.release(billing)  # Payments' cut has merged its edit of Bookshop.sysml
    run = await derivation.wait()

    assert run.status is RunStatus.FAILED
    assert run.error is not None
    assert run.error.type == "derive-conflict"
    assert billing in run.error.detail
    assert "Bookshop.sysml" in run.error.detail
    assert await derivation.published() == ["version-1"]


def with_a_typo(request: TurnRequest) -> ScriptedTurn:
    """The system turn, its grader satisfied though Billing's pattern matches no file."""
    scripted = system_turn(request)
    writes = tuple(
        (path, text.replace("services/billing.py", "services/biling.py"))
        for path, text in scripted.attempts[0]
    )
    return ScriptedTurn(result=scripted.result, attempts=(writes,))


async def ids_of(documents: tuple[SysmlDocument, ...]) -> dict[str, str]:
    facts = await FakeSysmlTool().facts(documents)
    return {e.qualified_name: e.element_id for e in facts.elements if e.element_id is not None}


async def test_ids_are_added_before_each_publish_and_kept_by_the_next_pass(
    derivation: Derivation,
) -> None:
    def rewrites_billing_then_puts_its_ids_back(request: TurnRequest) -> ScriptedTurn:
        as_it_was = (request.checkout / "Bookshop/Billing.sysml").read_text(encoding="utf-8")
        return ScriptedTurn(
            attempts=(
                (("Bookshop/Billing.sysml", BILLING),),
                (("Bookshop/Billing.sysml", as_it_was),),
            ),
            result=satisfied({"summary": "Modelled whole."}),
        )

    billing = "structure/Bookshop/Billing/structure.before.0"
    derivation.script(billing, rewrites_billing_then_puts_its_ids_back)
    derivation.agents.hold(billing)
    await derivation.submit()
    async with asyncio.timeout(10):
        await derivation.agents.held(billing)
    system = await derivation.models.current(REPO)
    assert system is not None
    derivation.agents.release(billing)
    await derivation.wait()

    structure = await derivation.models.current(REPO)
    assert structure is not None
    first, second = await ids_of(system.documents), await ids_of(structure.documents)
    assert {"Bookshop::Bookshop", "Billing::Billing", "Payments::Payments"} <= first.keys()
    assert second.items() >= first.items()  # every id of the first pass, on the same element
    assert {"Gateway::Gateway", "Payments::Checkout"} <= second.keys() - first.keys()
    assert all(
        f'projectId = "{REPO}";' in document.text
        for document in structure.documents
        if document.path != "Mage.sysml"
    )


async def test_a_second_derivation_does_not_see_the_first_ones_model_or_notes(
    derivation: Derivation,
) -> None:
    seen: dict[str, tuple[list[str], list[str]]] = {}
    notes_dirs: dict[str, Path] = {}

    def noting_system_turn(request: TurnRequest) -> ScriptedTurn:
        run_id = request.thread_id.split("/", 1)[0]
        model = sorted(
            p.relative_to(request.checkout).as_posix() for p in request.checkout.rglob("*")
        )
        notes = sorted(p.name for p in request.notes_dir.iterdir())
        seen[run_id] = (model, notes)
        notes_dirs[run_id] = request.notes_dir
        (request.notes_dir / "AGENTS.md").write_text(f"What {run_id} learnt.", encoding="utf-8")
        return system_turn(request)

    derivation.script("system/@root/system.before.0", noting_system_turn)
    first = await derivation.run("run_1")
    second = await derivation.run("run_2", request=DeriveRequest(no_resume=True, no_cache=True))

    assert (first.status, second.status) == (RunStatus.SUCCEEDED, RunStatus.SUCCEEDED)
    assert seen["run_2"] == (["Mage.sysml"], [])
    assert notes_dirs["run_1"] != notes_dirs["run_2"]
    assert (notes_dirs["run_1"] / "AGENTS.md").read_text() == "What run_1 learnt."
    assert (notes_dirs["run_2"] / "AGENTS.md").read_text() == "What run_2 learnt."
    assert not (notes_dirs["run_2"].parent / "memory.before-run_2").exists()
    assert await derivation.published() == ["version-1", "version-2", "version-3", "version-4"]


async def test_progress_counts_parts_done_and_total(derivation: Derivation) -> None:
    run = await derivation.run()

    progress = [
        (event.payload["done"], event.payload["total"])
        for event in await derivation.events.after(0)
        if event.type is EventType.STEP_PROGRESS and event.payload["step"] == "structure"
    ]
    # Billing's wave, then Payments' (in which Payments cut off Gateway, a part more to do)
    assert progress == [(1, 2), (3, 3)]
    structure = run.step("structure")
    assert (structure.done, structure.total) == (3, 3)


STEP_FILES = {
    "Bookshop/BillingVerification.sysml": "package BillingVerification { }\n",
    "Bookshop/Requirements.sysml": "package BookshopRequirements { }\n",
    "Bookshop/Views.sysml": "package BookshopViews { }\n",
}
"""The files of steps 5 and 6, in the system's folder beside its main parts' files."""


def system_with_the_step_files(request: TurnRequest) -> ScriptedTurn:
    (writes,) = system_turn(request).attempts
    return ScriptedTurn(
        attempts=((*writes, *STEP_FILES.items()),), result=system_turn(request).result
    )


async def test_the_files_of_steps_5_and_6_are_no_piece_of_the_system(tmp_path: Path) -> None:
    derivation = Derivation(tmp_path)
    derivation.script(SYSTEM_TURN, system_with_the_step_files)
    await derivation.start()

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED  # no `file-misplaced`, nor any other problem
    turns = {turn.split("/structure.", 1)[0] for turn in derivation.turns}
    assert turns == {
        "system/@root/system.before.0",
        "structure/Bookshop",
        "structure/Bookshop/Billing",
        "structure/Bookshop/Payments",
        "structure/Bookshop/Payments/Gateway",
    }
    structure = run.step("structure")
    assert (structure.done, structure.total) == (3, 3)


async def test_a_restart_in_the_middle_runs_no_finished_turn_again(
    derivation: Derivation,
) -> None:
    payments = "structure/Bookshop/Payments/structure.before.0"
    await derivation.run_until(payments)

    await derivation.jobs.restart(derivation.run_id)
    derivation.agents.release(payments)
    run = await derivation.wait()

    assert run.status is RunStatus.SUCCEEDED
    asked = derivation.agents.asked
    assert asked.count("system/@root/system.before.0") == 1
    assert asked.count("structure/Bookshop/Billing/structure.before.0") == 1
    assert "structure/Bookshop/Billing/structure.after.0" not in asked  # Billing has no piece
    assert asked.count(payments) == 2  # cut off inside the agent, so entered again
    assert await derivation.published() == ["version-1", "version-2"]


async def test_a_restart_inside_a_part_keeps_the_turns_it_finished(
    derivation: Derivation,
) -> None:
    connect = "structure/Bookshop/Payments/structure.after.0"
    await derivation.run_until(connect)  # Payments' cut, and Gateway, finished

    await derivation.jobs.restart(derivation.run_id)
    derivation.agents.release(connect)
    run = await derivation.wait()

    assert run.status is RunStatus.SUCCEEDED
    entered = derivation.agents.entered  # every entry into the agent port, run or not
    assert entered.count("structure/Bookshop/Payments/structure.before.0") == 1
    assert entered.count(connect) == 2
    assert derivation.agents.asked.count(connect) == 2
    assert await derivation.published() == ["version-1", "version-2"]


async def test_a_piece_entered_again_computes_its_request_on_the_files_it_started_from(
    derivation: Derivation,
) -> None:
    """A cutting piece cut off after its session wrote the file of a new piece and changed its
    part's patterns: entered again, its checkout is put back before anything of its request (the
    files code writes, the evidence, the pieces, the code files, the patterns) is computed, so
    its message names no piece the cut-off session made."""
    payments_cut = "structure/Bookshop/Payments/structure.before.0"
    await derivation.run_until(payments_cut)
    first = derivation.requests[payments_cut]
    (first.checkout / "Bookshop/Payments").mkdir()
    (first.checkout / "Bookshop/Payments/Gateway.sysml").write_text(GATEWAY)
    payments = first.checkout / "Bookshop/Payments.sysml"
    narrowed = '        @Mage::Realization { path = "services/payments/api.py"; }\n'
    payments.write_text(payments.read_text().replace(PAYMENTS_REALIZATION, narrowed))

    await derivation.jobs.restart(derivation.run_id)
    derivation.agents.release(payments_cut)
    run = await derivation.wait()

    again = derivation.requests[payments_cut]
    assert again is not first  # entered again
    assert again.message == first.message
    assert again.code_files == first.code_files
    assert again.writable == first.writable
    assert run.status is RunStatus.SUCCEEDED


async def test_a_piece_as_large_as_its_part_is_sent_back_by_the_parts_own_checks(
    derivation: Derivation,
) -> None:
    def hands_down_the_whole_part_first(request: TurnRequest) -> ScriptedTurn:
        cut = payments_cut(request)
        too_large = GATEWAY.replace("services/payments/gateway.py", "services/payments/**")
        payments, gateway = cut.attempts[0]
        return ScriptedTurn(
            result=cut.result,
            attempts=((payments, (gateway[0], too_large)), (gateway,)),
        )

    derivation.script(
        "structure/Bookshop/Payments/structure.before.0", hands_down_the_whole_part_first
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    latest = await derivation.models.current(REPO)
    assert latest is not None
    (gateway,) = [d for d in latest.documents if d.path == "Bookshop/Payments/Gateway.sysml"]
    assert 'path = "services/payments/gateway.py"' in gateway.text


async def test_a_part_cut_again_may_write_its_own_file_and_not_its_pieces_files(
    derivation: Derivation,
) -> None:
    derivation.script(
        "structure/Bookshop/structure.after.0",
        connected(again=[{"piece": "Payments", "instruction": "Say what Payments refunds."}]),
    )
    derivation.script("structure/Bookshop/Payments/structure.before.1", modelled_whole)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    first = derivation.requests["structure/Bookshop/Payments/structure.before.0"]
    again = derivation.requests["structure/Bookshop/Payments/structure.before.1"]
    assert first.writable == ("/Bookshop/Payments.sysml", "/Bookshop/Payments/*.sysml")
    assert again.writable == ("/Bookshop/Payments.sysml",)  # Gateway.sysml is Gateway's agent's
    assert again.message.startswith("Say what Payments refunds.")
    assert "structure/Bookshop/Payments/Gateway/structure.before.1" not in derivation.turns


def two_systems(request: TurnRequest) -> ScriptedTurn:
    scripted = system_turn(request)
    context = ("BookshopContext.sysml", "package BookshopContext { }\n")
    return ScriptedTurn(result=scripted.result, attempts=((*scripted.attempts[0], context),))


async def test_a_model_with_two_files_at_its_top_sends_the_system_turn_back(
    derivation: Derivation,
) -> None:
    derivation.script(SYSTEM_TURN, two_systems)
    derivation.script(f"{SYSTEM_TURN}#verify1", stop_here)

    run = await derivation.run()

    assert run.error is not None
    assert run.error.type == "derive-stopped"  # in its round, before any part is cut
    round_ = sent_back(derivation.requests[f"{SYSTEM_TURN}#verify1"].message)
    assert "MAGE cannot keep the result you gave" in round_  # the rules refused it
    assert "files at its top" in round_
    assert "BookshopContext.sysml" in round_
    assert await derivation.published() == []


def importing_at_two_tops(request: TurnRequest) -> ScriptedTurn:
    """The system turn with an import at the top of two files, at the first place of each: a
    model OpenSysML parses and cannot convert (the real run of 2026-11-30)."""
    scripted = system_turn(request)
    top = "private import ScalarValues::*;\n"
    writes = tuple(
        (path, top + text if path in ("Bookshop.sysml", BILLING_FILE) else text)
        for path, text in scripted.attempts[0]
    )
    return ScriptedTurn(result=scripted.result, attempts=(writes,))


async def test_a_model_the_tool_cannot_convert_sends_the_turn_back_and_never_ends_the_run(
    derivation: Derivation,
) -> None:
    derivation.script(SYSTEM_TURN, importing_at_two_tops)
    derivation.script(f"{SYSTEM_TURN}#verify1", stop_here)

    run = await derivation.run()

    assert run.error is not None
    assert run.error.type == "derive-stopped"  # in its round, not `turn-failed`
    round_ = derivation.requests[f"{SYSTEM_TURN}#verify1"].message
    assert (
        f"invalid {BILLING_FILE}:1: {UNCONVERTED}: cannot convert the declaration of @0" in round_
    )


async def test_the_gate_explains_a_reserved_name_even_without_readable_facts(
    derivation: Derivation,
) -> None:
    def reserved_system(request: TurnRequest) -> ScriptedTurn:
        scripted = system_turn(request)
        writes = tuple(
            (
                path,
                text.replace("part def Bookshop {", "part def Bookshop { part action : Missing;"),
            )
            for path, text in scripted.attempts[0]
        )
        return ScriptedTurn(result=scripted.result, attempts=(writes,))

    derivation.script(SYSTEM_TURN, reserved_system)
    derivation.script(f"{SYSTEM_TURN}#verify1", stop_here)

    run = await derivation.run()

    assert run.error is not None
    assert run.error.type == "derive-stopped"
    message = derivation.requests[f"{SYSTEM_TURN}#verify1"].message
    assert "identifier-reserved Bookshop.sysml:" in message
    assert "write `action2`" in message


async def test_ids_and_views_are_never_read_from_a_model_the_checks_refuse(
    derivation: Derivation,
) -> None:
    """`add_ids` and `render` catch no `SysmlInvalid`: the runner reaches them only with a model
    its checks passed, so invalid text written by a turn ends at the gate, never in them."""
    derivation.script(SYSTEM_TURN, importing_at_two_tops)
    derivation.script(f"{SYSTEM_TURN}#verify1", system_turn)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert f"{SYSTEM_TURN}#verify1" in derivation.turns
    assert derivation.sysml.given_invalid == []


async def test_a_turns_exact_checks_name_a_file_the_agent_left_at_the_models_top(
    derivation: Derivation,
) -> None:
    derivation.script(SYSTEM_TURN, two_systems)
    derivation.script(f"{SYSTEM_TURN}#verify1", stop_here)

    await derivation.run()

    (answer, *_) = derivation.agents.checked
    assert answer.startswith("file-misplaced BookshopContext.sysml: ")


async def test_the_gate_sends_a_file_outside_the_systems_folder_back_to_the_system_turn(
    derivation: Derivation,
) -> None:
    def outside(request: TurnRequest) -> ScriptedTurn:
        scripted = system_turn(request)
        orders = ("Orders/Orders.sysml", "package Orders { }\n")
        return ScriptedTurn(result=scripted.result, attempts=((*scripted.attempts[0], orders),))

    derivation.script(SYSTEM_TURN, outside)
    derivation.script(f"{SYSTEM_TURN}#verify1", stop_here)

    await derivation.run()

    message = derivation.requests[f"{SYSTEM_TURN}#verify1"].message
    assert "file-misplaced Orders/Orders.sysml" in message


async def test_a_summary_that_pastes_lines_of_its_file_gets_a_correction_round_and_then_merges(
    derivation: Derivation,
) -> None:
    def pasting(request: TurnRequest) -> ScriptedTurn:
        scripted = system_turn(request)
        pasted = "part billing : Billing::Billing;\npart payments : Payments::Payments;"
        return ScriptedTurn(attempts=scripted.attempts, result=satisfied({"summary": pasted}))

    def plain(request: TurnRequest) -> ScriptedTurn:
        return ScriptedTurn(result=system_turn(request).result)

    derivation.script(SYSTEM_TURN, pasting)
    derivation.script(f"{SYSTEM_TURN}#verify1", plain)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    round_ = derivation.requests[f"{SYSTEM_TURN}#verify1"].message
    assert "Your summary holds lines of Bookshop.sysml: say in a few sentences" in round_
    assert f"{SYSTEM_TURN}#verify2" not in derivation.turns
    assert SYSTEM_TURN in [turn for turn, _ in derivation.models.closed]


async def test_a_run_that_succeeds_says_once_that_it_finished(derivation: Derivation) -> None:
    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.finished == [REPO]


async def test_a_run_that_fails_says_once_that_it_finished(derivation: Derivation) -> None:
    derivation.script(
        "structure/Bookshop/Billing/structure.before.0",
        lambda request: ScriptedTurn(
            result=TurnResult("failed", None, "No doc.", Usage(prompts=2))
        ),
    )

    run = await derivation.run()

    assert run.status is RunStatus.FAILED
    assert derivation.finished == [REPO]


async def test_saying_that_it_finished_cannot_change_how_the_run_ended(
    derivation: Derivation,
) -> None:
    derivation.finishing_fails = True

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.finished == [REPO]


async def test_a_cancelled_run_is_left_to_its_canceller_to_say_that_it_ended(
    derivation: Derivation,
) -> None:
    # A cancel cuts the flows off (DBOS stops a cancelled workflow at its next step), so the flow
    # can make no durable call then: the cancel use case says that the run ended.
    await derivation.run_until("structure/Bookshop/Payments/structure.before.0")

    await derivation.recorder.cancelled(derivation.run_id)
    await derivation.jobs.cancel(derivation.run_id)
    run = await derivation.wait()

    assert run.status is RunStatus.CANCELLED
    assert derivation.finished == []


async def test_a_run_restarted_in_the_middle_says_once_that_it_finished(
    derivation: Derivation,
) -> None:
    payments = "structure/Bookshop/Payments/structure.before.0"
    await derivation.run_until(payments)

    await derivation.jobs.restart(derivation.run_id)
    derivation.agents.release(payments)
    run = await derivation.wait()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.finished == [REPO]


async def test_a_piece_that_uses_another_runs_after_it(tmp_path: Path) -> None:
    # Billing uses Payments here, so Payments, whose name sorts after Billing's, must finish first.
    derivation = Derivation(
        tmp_path, uses=frozenset({("services/billing.py", "services/payments/api.py")})
    )
    await derivation.start()

    await derivation.run()

    assert [turn for turn in derivation.turns if turn.startswith("structure/")] == [
        "structure/Bookshop/Payments/structure.before.0",
        "structure/Bookshop/Payments/Gateway/structure.before.0",
        "structure/Bookshop/Payments/structure.after.0",
        "structure/Bookshop/Billing/structure.before.0",
        "structure/Bookshop/structure.after.0",
    ]


async def test_a_pass_whose_pieces_run_all_at_once_does_not_wait_for_uses(tmp_path: Path) -> None:
    system, structure, *_ = RECIPE.passes
    derivation = Derivation(
        tmp_path,
        recipe=Recipe((system, replace(structure, order="all at once"))),
        uses=frozenset({("services/billing.py", "services/payments/api.py")}),
    )
    await derivation.start()
    billing, payments = (
        "structure/Bookshop/Billing/structure.before.0",
        "structure/Bookshop/Payments/structure.before.0",
    )
    derivation.agents.hold(billing)
    derivation.agents.hold(payments)

    await derivation.submit()
    async with asyncio.timeout(5):  # in waves, Billing would wait for Payments to finish
        await derivation.agents.held(billing)
        await derivation.agents.held(payments)
    derivation.agents.release(billing)
    derivation.agents.release(payments)

    assert (await derivation.wait()).status is RunStatus.SUCCEEDED


# Test files are no part's duty to cover: they leave the file lists, the pairs and the waves

TEST_FILE = "services/payments/test_api.py"
GATEWAY_FILE = "services/payments/gateway.py"
CHECKOUT_AND_ITS_TEST = CHECKOUT.replace("services/payments/api.py", "services/payments/*api.py")


async def test_the_system_turn_is_not_listed_a_test_file(tmp_path: Path) -> None:
    derivation = Derivation(tmp_path, tests=frozenset({TEST_FILE}))
    await derivation.start()

    await derivation.run()

    code_files = derivation.requests[SYSTEM_TURN].code_files
    assert "services/payments/api.py" in code_files
    assert TEST_FILE not in code_files
    assert TEST_FILE not in derivation.requests[SYSTEM_TURN].message


async def test_a_turn_after_the_systems_lists_the_notes_files_and_the_systems_lists_none(
    derivation: Derivation,
) -> None:
    def noting_system_turn(request: TurnRequest) -> ScriptedTurn:
        (request.notes_dir / "AGENTS.md").write_text("What the system learnt.", encoding="utf-8")
        return system_turn(request)

    derivation.script(SYSTEM_TURN, noting_system_turn)

    await derivation.run()

    notes_title = "The notes files agents have written, by name:\n"
    assert f"{notes_title}- none\n" in derivation.requests[SYSTEM_TURN].message
    assert f"{notes_title}- AGENTS.md\n" in derivation.requests[PAYMENTS_CUT].message


async def test_a_pieces_pattern_that_matches_a_test_file_gives_that_file_no_pair(
    tmp_path: Path,
) -> None:
    # Checkout's pattern matches api.py and the test file; only the test file relates to Gateway
    relation = RelationExample(TEST_FILE, "test_charge()", "calls", GATEWAY_FILE, "charge()")
    derivation = Derivation(
        tmp_path, stages=TIES, relations=(relation,), tests=frozenset({TEST_FILE})
    )
    await derivation.start()
    derivation.script(
        PAYMENTS_CUT,
        lambda request: ScriptedTurn(
            attempts=(
                (
                    edited(
                        request,
                        PAYMENTS_FILE,
                        ("package Payments {\n", "package Payments {\n" + CHECKOUT_AND_ITS_TEST),
                        (
                            PAYMENTS_REALIZATION,
                            PAYMENTS_REALIZATION + "        part checkout : Checkout;\n"
                            "        part gateway : Gateway::Gateway;\n",
                        ),
                    ),
                    ("Bookshop/Payments/Gateway.sysml", GATEWAY),
                ),
            ),
            result=satisfied({"summary": "Cut off the gateway."}),
        ),
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED  # no pair: no `relation-untied`, so no round
    given = derivation.requests[PAYMENTS_CONNECT].message.split(f"\n{PAIRS}\n", 1)[1]
    assert "Gateway and Checkout" not in given
    assert TEST_FILE not in given
    assert not [turn for turn in derivation.turns if "#verify" in turn]


async def test_the_wave_order_is_not_changed_by_a_test_files_uses(tmp_path: Path) -> None:
    # Billing's pattern also matches a test file, which uses Payments' code; Billing still need
    # not wait for Payments, so the two stand in one wave, as when nothing uses anything
    uses = frozenset({("services/billing_test.py", "services/payments/api.py")})
    derivation = Derivation(tmp_path, uses=uses, tests=frozenset({"services/billing_test.py"}))
    await derivation.start()
    derivation.script(
        SYSTEM_TURN,
        lambda request: ScriptedTurn(
            attempts=(
                (
                    ("Bookshop.sysml", BOOKSHOP),
                    ("Bookshop/Billing.sysml", BILLING.replace("billing.py", "billing*.py")),
                    ("Bookshop/Payments.sysml", PAYMENTS),
                ),
            ),
            result=satisfied({"summary": "The bookshop."}),
        ),
    )
    alone = Derivation(tmp_path / "alone", uses=frozenset())
    await alone.start()

    runs = [await derivation.run(), await alone.run()]

    assert [run.status for run in runs] == [RunStatus.SUCCEEDED, RunStatus.SUCCEEDED]
    structure = [turn for turn in derivation.turns if turn.startswith("structure/")]
    assert structure == [turn for turn in alone.turns if turn.startswith("structure/")]


VAULT = """\
package Vault {
    part def Vault {
        doc /* Keeps the cards on file. */
        @Mage::Realization { path = "services/payments/api.py"; }
    }
}
"""
LEDGER = """\
package Ledger {
    part def Ledger {
        doc /* Keeps the books. */
        @Mage::Realization { path = "services/payments/gateway.py"; }
    }
}
"""
VAULT_STATING_ITS_CROSSING = VAULT.replace(
    '        @Mage::Realization { path = "services/payments/api.py"; }\n',
    '        @Mage::Realization { path = "services/payments/api.py"; }\n'
    + crossing_statement("Billing::Billing", "out"),
)
BROKEN = "        part broken : Nowhere::Thing;\n"


async def test_pieces_of_a_model_that_cannot_be_read_run_side_by_side_and_the_run_goes_on(
    tmp_path: Path,
) -> None:
    # Payments is run again: it renames the port definition that Billing's port conjugates, so the
    # error lies in Billing's file, outside Payments, and the model cannot be read while the two
    # new pieces it cuts run. Vault uses Ledger: in waves, Ledger would run first
    derivation = Derivation(
        tmp_path,
        stages=TIES,
        relations=(CALLS_BILLING,),
        uses=BILLING_USES_PAYMENTS | {("services/payments/api.py", "services/payments/gateway.py")},
    )
    await derivation.start()
    with_ports(derivation)
    derivation.script(PAYMENTS_CONNECT, making(ties_checkout_to_gateway))

    def renames_and_cuts_two_more(request: TurnRequest) -> FileWrite:
        text = (request.checkout / PAYMENTS_FILE).read_text(encoding="utf-8")
        used = "        part checkout : Checkout;\n"
        assert used in text
        text = text.replace("PaymentPort", "Payment").replace(
            used,
            used + "        part vault : Vault::Vault;\n        part ledger : Ledger::Ledger;\n",
        )
        return PAYMENTS_FILE, text

    cuts_two_more_and_breaks_billing = making(
        renames_and_cuts_two_more,
        written("Bookshop/Payments/Vault.sysml", VAULT_STATING_ITS_CROSSING),
        written("Bookshop/Payments/Ledger.sysml", LEDGER),
        result=WHOLE,
    )

    derivation.script(ROOT_CONNECT, connected(again=one_again("Payments", RENAME_THE_PORT)))
    derivation.script(
        "structure/Bookshop/Payments/structure.before.1", cuts_two_more_and_breaks_billing
    )
    derivation.script(ROOT_BACK, connected(again=one_again("Billing", FOLLOW_THE_RENAME)))
    derivation.script(
        "structure/Bookshop/Billing/structure.before.2",
        making(renaming(BILLING_FILE, "PaymentPort", "Payment"), result=WHOLE),
    )
    ledger, vault = (
        "structure/Bookshop/Payments/Ledger/structure.before.0",
        "structure/Bookshop/Payments/Vault/structure.before.0",
    )
    derivation.agents.hold(ledger)
    derivation.agents.hold(vault)

    await derivation.submit()
    async with asyncio.timeout(5):
        await derivation.agents.held(ledger)
        await derivation.agents.held(vault)
    derivation.agents.release(ledger)
    derivation.agents.release(vault)
    run = await derivation.wait()

    assert run.status is RunStatus.SUCCEEDED
    # its patterns could not be read, so its turn was told of no code files rather than crash
    assert derivation.requests[vault].code_files == ()


# A connecting turn held to the code graph (the graph-first design, sections 6.2 and 6.5)

CALLS_BILLING = RelationExample(
    "services/payments/api.py", "charge_order()", "calls", "services/billing.py", "issue_invoice()"
)
CALLS_GATEWAY = RelationExample(
    "services/payments/api.py",
    "charge_order()",
    "calls",
    "services/payments/gateway.py",
    "charge()",
)
RELATIONS = (CALLS_BILLING, CALLS_GATEWAY)

SYSTEM_TURN = "system/@root/system.before.0"
PAYMENTS_CUT = "structure/Bookshop/Payments/structure.before.0"
PAYMENTS_CONNECT = "structure/Bookshop/Payments/structure.after.0"
ROOT_CONNECT = "structure/Bookshop/structure.after.0"
ROOT_BACK = f"{ROOT_CONNECT}#again1"  # the root's connecting turn, brought back after a redo
PAYMENTS_FILE = "Bookshop/Payments.sysml"
BILLING_FILE = "Bookshop/Billing.sysml"

RUN_AGAIN = (
    "This part was run again with this instruction; the piece of work before this one has "
    "seen it. Do what remains of it in this piece of work:"
)
PAIRS = "The pairs MAGE gave this turn:"


def showing_related(*, ties: bool) -> dict[str, Stage]:
    """Today's stages, their connecting turn holding the ties as `ties` says (and given the
    evidence of the pieces then, none otherwise), and its message ending with what MAGE gave it
    as the evidence (`TurnFacts.evidence`), under `PAIRS`."""
    structure = STAGES["structure"]
    connect = structure.after
    assert connect is not None

    def message(part: PartRef, facts: TurnFacts, instruction: str) -> str:
        return f"{connect.message(part, facts, instruction)}\n{PAIRS}\n{facts.evidence}"

    turn = replace(connect, ties=ties, evidence=("pieces",) if ties else (), message=message)
    return {**STAGES, "structure": replace(structure, after=turn)}


TIES = showing_related(ties=True)

BILLING_REALIZATION = '        @Mage::Realization { path = "services/billing.py"; }\n'
BILLINGS_PORT = "        port invoices : InvoicePort;\n"
INVOICE_PORT = """\
    port def InvoicePort {
        doc /* Invoices asked for. */
    }
"""
PAYMENTS_PORTS = (
    "        port invoices : ~Billing::InvoicePort;\n        port payments : PaymentPort;\n"
)
PAYMENT_PORT = """\
    port def PaymentPort {
        doc /* Payments asked for. */
    }
"""

BOOKSHOP_DOC = "        doc /* Sells books online. */\n"
PAYS = "        dependency pays from Payments::Payments to Billing::Billing;\n"
CHARGES = "        dependency charges from Checkout to Gateway::Gateway;\n"
CONNECTED: JsonValue = {"summary": "Connected.", "again": []}
WHOLE: JsonValue = {"summary": "Modelled whole."}
RENAME_THE_PORT = "Rename PaymentPort to Payment."
FOLLOW_THE_RENAME = "Payments renamed PaymentPort to Payment: conjugate Payments::Payment."


def one_again(piece: str, instruction: str) -> list[JsonValue]:
    """A connecting turn's `again`, naming one piece."""
    return [{"piece": piece, "instruction": instruction}]


def making(
    *edits: Callable[[TurnRequest], FileWrite],
    result: JsonValue | None = None,
    again: list[JsonValue] | None = None,
) -> Turn:
    """A turn whose agent makes `edits` and ends satisfied, with `result` or, by default, a
    connecting turn's result naming `again`."""
    ended: JsonValue = {"summary": "Connected.", "again": again or []} if result is None else result
    return lambda request: ScriptedTurn(
        attempts=(tuple(edit(request) for edit in edits),), result=satisfied(ended)
    )


def renaming(path: str, old: str, new: str) -> Callable[[TurnRequest], FileWrite]:
    """An edit of the working folder's file at `path` that renames every `old` in it to `new`."""

    def edit(request: TurnRequest) -> FileWrite:
        text = (request.checkout / path).read_text(encoding="utf-8")
        assert old in text, f"{old!r} is not in {path}"
        return path, text.replace(old, new)

    return edit


def ties_checkout_to_gateway(request: TurnRequest) -> FileWrite:
    return edited(request, PAYMENTS_FILE, (PAYMENTS_REALIZATION, PAYMENTS_REALIZATION + CHARGES))


def ties_payments_to_billing(request: TurnRequest) -> FileWrite:
    return edited(request, "Bookshop.sysml", (BOOKSHOP_DOC, BOOKSHOP_DOC + PAYS))


def stop_here(request: TurnRequest) -> ScriptedTurn:
    return ScriptedTurn(result=TurnResult("failed", None, "stop here", Usage(prompts=1)))


def billing_cut_with_its_port(request: TurnRequest) -> ScriptedTurn:
    """Billing's own cutting turn gives it the port that hands out invoices, with its definition:
    the main part's file the system turn creates holds only its package and part definition."""
    return _billing_cut(request, BILLINGS_PORT)


def billing_cut_conjugating_payments(request: TurnRequest) -> ScriptedTurn:
    """Billing's cutting turn when Payments' came first: its port also conjugates the port
    definition Payments gave, which it can see now."""
    return _billing_cut(
        request, BILLINGS_PORT + "        port payments : ~Payments::PaymentPort;\n"
    )


def _billing_cut(request: TurnRequest, ports: str) -> ScriptedTurn:
    port = edited(
        request,
        BILLING_FILE,
        ("package Billing {\n", "package Billing {\n" + INVOICE_PORT),
        (BILLING_REALIZATION, BILLING_REALIZATION + ports),
    )
    return ScriptedTurn(attempts=((port,),), result=satisfied(WHOLE))


def payments_cut_with_its_port(request: TurnRequest) -> ScriptedTurn:
    """Payments' cut with the port Payments has of its own and the piece usages (when Billing's
    turn has not come yet, nothing of Billing's can be used)."""
    return _payments_cut(request, "        port payments : PaymentPort;\n")


def payments_cut_conjugating_billing(request: TurnRequest) -> ScriptedTurn:
    """Payments' cut when Billing's came first: its ports also conjugate the port definition
    Billing gave."""
    return _payments_cut(request, PAYMENTS_PORTS)


def _payments_cut(request: TurnRequest, ports: str) -> ScriptedTurn:
    cut = payments_cut(request)
    ((path, text), gateway) = cut.attempts[0]
    ported_text = text.replace("package Payments {\n", "package Payments {\n" + PAYMENT_PORT, 1)
    ported_text = ported_text.replace(
        "        part checkout : Checkout;\n", ports + "        part checkout : Checkout;\n", 1
    )
    return ScriptedTurn(attempts=(((path, ported_text), gateway),), result=cut.result)


def with_ports(derivation: Derivation, *, payments_first: bool = True) -> None:
    """The parts' own cutting turns write their ports, and one of the two conjugates a port
    definition of the other, a reference that ties the pair: the one whose turn comes second
    (`payments_first`: Payments' definition is Billing's to conjugate, else Billing's is
    Payments')."""
    derivation.script(
        "structure/Bookshop/Billing/structure.before.0",
        billing_cut_conjugating_payments if payments_first else billing_cut_with_its_port,
    )
    derivation.script(
        PAYMENTS_CUT,
        payments_cut_with_its_port if payments_first else payments_cut_conjugating_billing,
    )


def gateway_conjugates_billing(derivation: Derivation) -> None:
    """Gateway's own cutting turn gives it a port that conjugates Billing's port definition: the
    piece file Payments' cut creates holds only its package and part definition."""
    path = "Bookshop/Payments/Gateway.sysml"
    realized = '        @Mage::Realization { path = "services/payments/gateway.py"; }\n'
    derivation.script(
        "structure/Bookshop/Payments/Gateway/structure.before.0",
        making(
            lambda r: edited(
                r, path, (realized, realized + "        port invoices : ~Billing::InvoicePort;\n")
            ),
            result=WHOLE,
        ),
    )


BILLING_USES_PAYMENTS = frozenset({("services/billing.py", "services/payments/api.py")})


async def ties_world(
    folder: Path,
    *,
    relations: Iterable[RelationExample] = RELATIONS,
    payments_first: bool = True,
    stages: Mapping[str, Stage] = TIES,
) -> Derivation:
    """The toy's shape with ports, its connecting turns holding the ties, and a graph that relates
    Payments to Billing and Checkout to Gateway. Payments' turns come first (Billing uses its
    code), and Billing's port conjugates Payments' port definition, a reference that ties those
    two; with `payments_first` false Billing's come first and Payments' port conjugates
    Billing's. Payments' connecting turn ties Checkout to Gateway with a dependency."""
    derivation = Derivation(
        folder,
        stages=stages,
        relations=relations,
        uses=BILLING_USES_PAYMENTS if payments_first else PAYMENTS_USES_BILLING,
    )
    await derivation.start()
    with_ports(derivation, payments_first=payments_first)
    derivation.script(PAYMENTS_CONNECT, making(ties_checkout_to_gateway))
    return derivation


def renames_and_unties(request: TurnRequest) -> FileWrite:
    """Payments' file with its port definition renamed and Checkout no longer tied to Gateway."""
    text = (request.checkout / PAYMENTS_FILE).read_text(encoding="utf-8")
    assert CHARGES in text
    return PAYMENTS_FILE, text.replace(CHARGES, "").replace("PaymentPort", "Payment")


async def sibling_broken_world(folder: Path, stages: Mapping[str, Stage] = TIES) -> Derivation:
    """The root's connecting turn has Payments rename the port definition that Billing's port
    conjugates, and Payments' rerun leaves Checkout and Gateway untied: the model cannot be read
    while Payments' connecting turn runs, since the error lies in Billing's file, outside Payments.
    The root's connecting turn, brought back, has Billing follow the rename."""
    derivation = await ties_world(folder, stages=stages)
    derivation.script(ROOT_CONNECT, connected(again=one_again("Payments", RENAME_THE_PORT)))
    derivation.script(
        "structure/Bookshop/Payments/structure.before.1",
        making(renames_and_unties, result=WHOLE),
    )
    derivation.script(
        "structure/Bookshop/Payments/structure.after.1",
        making(lambda r: edited(r, PAYMENTS_FILE, ("for orders.", "for each order."))),
    )
    derivation.script(ROOT_BACK, connected(again=one_again("Billing", FOLLOW_THE_RENAME)))
    derivation.script(
        "structure/Bookshop/Billing/structure.before.2",
        making(renaming(BILLING_FILE, "PaymentPort", "Payment"), result=WHOLE),
    )
    return derivation


async def payments_renamed_world(folder: Path) -> Derivation:
    """The root's connecting turn has Payments rename the port definition that Billing's port
    conjugates, so that turn, brought back, finds an error in Billing's file."""
    derivation = await ties_world(folder)
    derivation.script(ROOT_CONNECT, connected(again=one_again("Payments", RENAME_THE_PORT)))
    derivation.script(
        "structure/Bookshop/Payments/structure.before.1",
        making(renaming(PAYMENTS_FILE, "PaymentPort", "Payment"), result=WHOLE),
    )
    return derivation


async def published_text(derivation: Derivation, path: str) -> str:
    latest = await derivation.models.current(REPO)
    assert latest is not None
    (document,) = [document for document in latest.documents if document.path == path]
    return document.text


SENT_BACK = "MAGE sent this piece of work back when its last session ended:"


def sent_back(message: str) -> str:
    """What a correction round's message says sent the piece back, after its opening message."""
    _, found, rest = message.partition(f"\n\n{SENT_BACK}\n\n")
    assert found, "a correction round's message is its opening message, then what sent it back"
    return rest


def opening(message: str) -> str:
    """The first paragraph of what sent a correction round back: what it asks of the agent,
    before the problems."""
    return sent_back(message).split("\n", 1)[0]


async def test_a_turn_with_ties_is_given_the_pairs_in_its_facts_and_as_a_tool(
    tmp_path: Path,
) -> None:
    derivation = await ties_world(tmp_path)
    derivation.script(
        PAYMENTS_CONNECT,
        lambda request: ScriptedTurn(
            attempts=((), (ties_checkout_to_gateway(request),)), result=satisfied(CONNECTED)
        ),
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    given = derivation.requests[PAYMENTS_CONNECT].message.split(f"\n{PAIRS}\n", 1)[1]
    title, pairs = given.split("\n", 1)
    assert title == PIECES_TITLE
    assert pairs.startswith("Payments::Payments: the code graph relates these pairs of its pieces:")
    assert "\n- Gateway and Checkout: 1 relation (1 calls); not tied\n" in given
    assert (
        "\n  - services/payments/api.py charge_order() calls services/payments/gateway.py charge()"
        in given
    )
    assert derivation.agents.evidence[PAYMENTS_CONNECT] == [given]  # the tool, as the turn began
    first, *_, last = derivation.agents.checked_by[PAYMENTS_CONNECT]
    assert "relation-untied Payments::Payments: " in first
    assert last == "0 problems"


async def test_a_turn_without_ties_gets_neither(tmp_path: Path) -> None:
    derivation = Derivation(tmp_path, stages=showing_related(ties=False), relations=RELATIONS)
    await derivation.start()

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED  # with Checkout and Gateway, and the root's, untied
    assert derivation.requests[PAYMENTS_CONNECT].message.endswith(f"\n{PAIRS}\n")
    assert derivation.agents.evidence[PAYMENTS_CONNECT] == [None]
    assert not [answer for answer in derivation.agents.checked if "relation-untied" in answer]
    assert not [turn for turn in derivation.turns if "#verify" in turn]


async def test_a_turn_brought_back_after_pieces_were_done_again_gets_the_pairs_as_they_then_stand(
    tmp_path: Path,
) -> None:
    derivation = await ties_world(tmp_path)
    reason = "Gateway has no port for the charge yet: it is named in again."
    stated = (
        '        @Mage::NotConnected { one = "Checkout"; other = "Gateway"; '
        f'reason = "{reason}"; }}\n'
    )
    derivation.script(
        PAYMENTS_CONNECT,
        making(
            lambda r: edited(
                r, PAYMENTS_FILE, (PAYMENTS_REALIZATION, PAYMENTS_REALIZATION + stated)
            ),
            again=one_again("Gateway", "Add a port for the charge."),
        ),
    )
    derivation.script(
        f"{PAYMENTS_CONNECT}#again1",
        making(lambda r: edited(r, PAYMENTS_FILE, (stated, CHARGES))),
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    first = derivation.requests[PAYMENTS_CONNECT].message
    back = derivation.requests[f"{PAYMENTS_CONNECT}#again1"].message
    assert "\n- Gateway and Checkout: 1 relation (1 calls); not tied\n" in first
    assert (
        f"\n- Gateway and Checkout: 1 relation (1 calls); stated not connected: {reason}\n" in back
    )


PAYMENTS_CONNECT_AGAIN = "structure/Bookshop/Payments/structure.after.1"


async def test_a_connecting_turn_opens_when_the_model_cannot_be_read(tmp_path: Path) -> None:
    derivation = await sibling_broken_world(tmp_path)
    derivation.script(ROOT_BACK, stop_here)

    await derivation.run()

    unread = titled([(PIECES_TITLE, render_pairs(None, ()))])
    assert derivation.requests[PAYMENTS_CONNECT_AGAIN].message.endswith(f"\n{PAIRS}\n{unread}")
    assert derivation.agents.evidence[PAYMENTS_CONNECT_AGAIN] == [unread]


async def test_a_satisfied_turn_with_an_untied_pair_is_not_merged_and_gets_a_round_of_its_own(
    tmp_path: Path,
) -> None:
    derivation = await ties_world(tmp_path)
    correction = f"{PAYMENTS_CONNECT}#verify1"
    derivation.script(PAYMENTS_CONNECT, connected())  # its grader satisfied, the pair untied
    derivation.script(correction, making(ties_checkout_to_gateway))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert [turn for turn in derivation.turns if turn.startswith(PAYMENTS_CONNECT)] == [
        PAYMENTS_CONNECT,
        correction,
    ]
    assert "relation-untied Payments::Payments: " in derivation.requests[correction].message
    assert derivation.models.merges_of(PAYMENTS_CONNECT) == [True]  # once, with the round's tie
    assert CHARGES in await published_text(derivation, PAYMENTS_FILE)


async def test_a_satisfied_turn_with_a_statement_for_an_unrelated_pair_gets_a_round_and_merges(
    tmp_path: Path,
) -> None:
    derivation = await ties_world(tmp_path, relations=(CALLS_GATEWAY,))  # Billing, Payments: none
    noise = (
        '        @Mage::NotConnected { one = "Payments"; other = "Billing"; '
        'reason = "They share nothing."; }\n'
    )
    derivation.script(
        ROOT_CONNECT,
        making(lambda r: edited(r, "Bookshop.sysml", (BOOKSHOP_DOC, BOOKSHOP_DOC + noise))),
    )
    correction = f"{ROOT_CONNECT}#verify1"
    derivation.script(correction, making(lambda r: edited(r, "Bookshop.sysml", (noise, ""))))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert "statement-unneeded Bookshop::Bookshop: " in derivation.requests[correction].message
    assert len(derivation.models.merges_of(ROOT_CONNECT)) == 1  # after the round, not before
    assert "@Mage::NotConnected" not in await published_text(derivation, "Bookshop.sysml")


async def test_a_later_instruction_for_a_piece_replaces_the_earlier_one(
    tmp_path: Path,
) -> None:
    derivation = await ties_world(tmp_path)
    correction = f"{PAYMENTS_CONNECT}#verify1"
    gateway_again = "structure/Bookshop/Payments/Gateway/structure.before.1"
    derivation.script(PAYMENTS_CONNECT, connected(again=one_again("Gateway", "First ask.")))
    derivation.script(
        correction, making(ties_checkout_to_gateway, again=one_again("Gateway", "Second ask."))
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    # the runner carries `again`, so the round is not asked to name the piece again
    assert "replaces your last one" not in derivation.requests[correction].message
    assert derivation.requests[gateway_again].message.startswith("Second ask.")
    assert "First ask." not in derivation.requests[gateway_again].message


async def test_a_connection_the_graph_does_not_back_gets_a_round_too(tmp_path: Path) -> None:
    derivation = await ties_world(tmp_path, relations=(CALLS_GATEWAY,))  # Billing, Payments: none
    # from the port that uses (`~Payments::PaymentPort`) to the port that offers
    paying = "        connection paying connect billing.payments to payments.payments;\n"
    backed = paying.replace(
        ";\n",
        " {\n"
        '            @Mage::NotInGraph { reason = "The framework wires the two."; }\n'
        "        }\n",
    )
    derivation.script(
        ROOT_CONNECT,
        making(lambda r: edited(r, "Bookshop.sysml", (BOOKSHOP_DOC, BOOKSHOP_DOC + paying))),
    )
    derivation.script(
        f"{ROOT_CONNECT}#verify1",
        making(lambda r: edited(r, "Bookshop.sysml", (paying, backed))),
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    correction = derivation.requests[f"{ROOT_CONNECT}#verify1"].message
    assert "connection-unbacked Bookshop::Bookshop::paying: " in correction
    assert derivation.models.merges_of(ROOT_CONNECT) == [True]
    assert "@Mage::NotInGraph" in await published_text(derivation, "Bookshop.sysml")


async def test_a_correction_round_has_its_own_message_id_and_the_turns_checkout(
    tmp_path: Path,
) -> None:
    derivation = await ties_world(tmp_path)
    correction = f"{PAYMENTS_CONNECT}#verify1"
    derivation.script(PAYMENTS_CONNECT, connected())
    derivation.script(correction, making(ties_checkout_to_gateway))

    await derivation.run()

    turn, round_ = derivation.requests[PAYMENTS_CONNECT], derivation.requests[correction]
    assert round_.message_id == correction != turn.message_id
    assert round_.checkout == turn.checkout
    assert round_.thread_id == turn.thread_id
    assert round_.writable == turn.writable
    assert None not in derivation.agents.evidence[PAYMENTS_CONNECT]
    assert None not in derivation.agents.evidence[correction]


async def test_an_error_in_the_turns_own_file_goes_back_to_the_same_agent(tmp_path: Path) -> None:
    derivation = await ties_world(tmp_path)
    correction = f"{PAYMENTS_CONNECT}#verify1"
    derivation.script(
        PAYMENTS_CONNECT,
        making(
            lambda r: edited(
                r, PAYMENTS_FILE, (PAYMENTS_REALIZATION, PAYMENTS_REALIZATION + CHARGES + BROKEN)
            )
        ),
    )
    derivation.script(correction, making(lambda r: edited(r, PAYMENTS_FILE, (BROKEN, ""))))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    round_ = derivation.requests[correction]
    assert sent_back(round_.message).startswith(GATED)
    assert "invalid Bookshop/Payments.sysml:" in round_.message
    assert round_.thread_id == derivation.requests[PAYMENTS_CONNECT].thread_id
    assert derivation.models.merges_of(PAYMENTS_CONNECT) == [True]


async def test_a_correction_round_opens_on_an_unreadable_model_as_its_piece_opened(
    tmp_path: Path,
) -> None:
    derivation = await ties_world(tmp_path)
    correction = f"{PAYMENTS_CONNECT}#verify1"
    derivation.script(
        PAYMENTS_CONNECT,
        making(
            lambda r: edited(
                r, PAYMENTS_FILE, (PAYMENTS_REALIZATION, PAYMENTS_REALIZATION + CHARGES + BROKEN)
            )
        ),
    )
    derivation.script(correction, making(lambda r: edited(r, PAYMENTS_FILE, (BROKEN, ""))))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert "check" in opening_of(derivation.calls, PAYMENTS_CONNECT)  # for the pairs it is given
    # a new session, given the piece's opening message over the model as it stands, unreadable
    # as it is, then the problems (design section 6)
    assert "check" in opening_of(derivation.calls, correction)
    message = derivation.requests[correction].message
    assert message.startswith("Connect your part's pieces")
    assert sent_back(message).startswith("Your work ended")


async def test_an_error_in_a_pieces_file_with_nothing_in_again_goes_back(tmp_path: Path) -> None:
    derivation = await payments_renamed_world(tmp_path)  # brought back, it names nothing again
    derivation.script(f"{ROOT_BACK}#verify1", stop_here)

    await derivation.run()

    round_ = derivation.requests[f"{ROOT_BACK}#verify1"].message
    assert "your piece Billing" in opening(round_)
    assert "`again`" in opening(round_)
    assert "invalid Bookshop/Billing.sysml:" in round_
    assert ROOT_BACK not in [turn for turn, _ in derivation.models.closed]


async def test_an_error_in_a_pieces_file_with_the_piece_in_again_follows_the_redo_path(
    tmp_path: Path,
) -> None:
    derivation = await payments_renamed_world(tmp_path)
    derivation.script(ROOT_BACK, connected(again=one_again("Billing", FOLLOW_THE_RENAME)))
    billing_again = "structure/Bookshop/Billing/structure.before.2"
    derivation.script(
        billing_again, making(renaming(BILLING_FILE, "PaymentPort", "Payment"), result=WHOLE)
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert f"{ROOT_BACK}#verify1" not in derivation.turns
    assert derivation.requests[billing_again].message.startswith(FOLLOW_THE_RENAME)
    assert f"{ROOT_CONNECT}#again2" in derivation.turns  # brought back again, and verified
    assert derivation.models.merges_of(f"{ROOT_CONNECT}#again2") == [False]  # it changed nothing


async def test_an_error_in_one_pieces_file_with_another_piece_in_again_goes_back(
    tmp_path: Path,
) -> None:
    derivation = await payments_renamed_world(tmp_path)  # the error is in Billing's file
    derivation.script(ROOT_BACK, connected(again=one_again("Payments", "Check your ports.")))
    derivation.script(f"{ROOT_BACK}#verify1", stop_here)

    await derivation.run()

    asked = opening(derivation.requests[f"{ROOT_BACK}#verify1"].message)
    assert "your piece Billing" in asked
    assert "Payments" not in asked
    assert ROOT_BACK not in [turn for turn, _ in derivation.models.closed]  # not merged
    assert "structure/Bookshop/Payments/structure.before.2" not in derivation.turns


async def test_an_error_below_a_piece_belongs_to_that_direct_child(tmp_path: Path) -> None:
    # Gateway's port conjugates Billing's port definition, which Billing renames: seen from the
    # root, the error in `Bookshop/Payments/Gateway.sysml` is Payments' to have fixed
    derivation = await ties_world(tmp_path, payments_first=False)
    gateway_conjugates_billing(derivation)
    derivation.script(ROOT_CONNECT, connected(again=one_again("Billing", "Rename InvoicePort.")))
    derivation.script(
        "structure/Bookshop/Billing/structure.before.1",
        making(renaming(BILLING_FILE, "InvoicePort", "Invoices"), result=WHOLE),
    )
    fix = "Have Gateway conjugate Billing::Invoices."
    derivation.script(ROOT_BACK, connected(again=one_again("Payments", fix)))
    derivation.script("structure/Bookshop/Payments/structure.before.2", stop_here)

    await derivation.run()

    assert f"{ROOT_BACK}#verify1" not in derivation.turns
    assert ROOT_BACK in [turn for turn, _ in derivation.models.closed]
    payments_again = derivation.requests["structure/Bookshop/Payments/structure.before.2"]
    assert payments_again.message.startswith(fix)


async def test_an_error_only_outside_the_part_merges_and_the_final_checks_hold_the_pair(
    tmp_path: Path,
) -> None:
    derivation = await sibling_broken_world(tmp_path)
    derivation.script("structure/Bookshop/structure.before.1", stop_here)

    run = await derivation.run()

    assert run.status is RunStatus.FAILED  # stopped where the root is run again
    assert f"{PAYMENTS_CONNECT_AGAIN}#verify1" not in derivation.turns
    assert derivation.models.merges_of(PAYMENTS_CONNECT_AGAIN) == [True]  # merged, unverified
    root_again = derivation.requests["structure/Bookshop/structure.before.1"].message
    assert "relation-untied Payments::Payments: " in root_again  # once Billing was repaired
    assert await derivation.published() == ["version-1"]  # the untied pair was not published


async def test_a_final_check_problem_of_a_nested_part_is_routed_down_to_its_own_connecting_turn(
    tmp_path: Path,
) -> None:
    derivation = await sibling_broken_world(tmp_path)
    root_again = "structure/Bookshop/structure.after.1"
    payments_cut_again = "structure/Bookshop/Payments/structure.before.1.1"
    payments_connect_again = "structure/Bookshop/Payments/structure.after.1.1"

    def finding_in(message: str) -> str:
        (finding,) = [
            line
            for line in message.splitlines()
            if line.startswith("relation-untied Payments::Payments: ")
        ]
        return finding

    def passes_the_finding_down(request: TurnRequest) -> ScriptedTurn:
        instruction = f"The final checks found this in your part: {finding_in(request.message)}"
        result: JsonValue = {
            "summary": "Asked Payments.",
            "again": one_again("Payments", instruction),
        }
        return ScriptedTurn(result=satisfied(result))

    derivation.script(root_again, passes_the_finding_down)
    derivation.script(payments_cut_again, modelled_whole)
    derivation.script(payments_connect_again, making(ties_checkout_to_gateway))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    # MAGE handed the root's connecting turn the part and the exact finding, marked as the
    # instruction the root was run again with
    root_message = derivation.requests[root_again].message
    assert root_message.startswith(
        f"{RUN_AGAIN}\nMAGE's exact checks over the whole model found these problems"
    )
    finding = finding_in(root_message)
    instruction = f"The final checks found this in your part: {finding}"
    assert derivation.requests[payments_cut_again].message.startswith(f"{instruction}\n")
    connect = derivation.requests[payments_connect_again].message
    assert connect.startswith(f"{RUN_AGAIN}\n{instruction}\n")
    # Payments' connecting turn, run again, was verified before it was merged
    ran = derivation.tasks_run
    verified = ran.index(f"{payments_connect_again}/verify.0")
    assert (
        ran.index(payments_connect_again) < verified < ran.index(f"{payments_connect_again}/merge")
    )
    assert derivation.models.merges_of(payments_connect_again) == [True]
    assert CHARGES in await published_text(derivation, PAYMENTS_FILE)


async def test_a_part_run_again_is_given_its_instruction_in_its_connecting_turn_too(
    derivation: Derivation,
) -> None:
    instruction = "Say what Payments refunds."
    derivation.script(ROOT_CONNECT, connected(again=one_again("Payments", instruction)))
    derivation.script("structure/Bookshop/Payments/structure.before.1", modelled_whole)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    cut = derivation.requests["structure/Bookshop/Payments/structure.before.1"].message
    connect = derivation.requests["structure/Bookshop/Payments/structure.after.1"].message
    assert cut.startswith(f"{instruction}\n")
    assert connect.startswith(f"{RUN_AGAIN}\n{instruction}\n")
    assert not derivation.requests[PAYMENTS_CONNECT].message.startswith(RUN_AGAIN)


async def test_the_final_checks_of_a_pass_without_ties_hold_no_pairs(tmp_path: Path) -> None:
    # the system pass leaves Billing and Payments untied; only the structure pass ties them
    derivation = Derivation(tmp_path, stages=TIES, relations=(CALLS_BILLING,))
    await derivation.start()
    derivation.script(
        ROOT_CONNECT,
        lambda request: ScriptedTurn(
            attempts=((), (ties_payments_to_billing(request),)), result=satisfied(CONNECTED)
        ),
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert "system/Bookshop/system.before.1" not in derivation.turns
    assert "relation-untied Bookshop::Bookshop: " in derivation.agents.checked_by[ROOT_CONNECT][0]


async def test_a_kill_inside_a_correction_round_resumes_it_and_merges_once(tmp_path: Path) -> None:
    derivation = await ties_world(tmp_path)
    correction = f"{PAYMENTS_CONNECT}#verify1"
    derivation.script(PAYMENTS_CONNECT, connected())
    derivation.script(correction, making(ties_checkout_to_gateway))
    await derivation.run_until(correction)

    await derivation.jobs.restart(derivation.run_id)
    derivation.agents.release(correction)
    run = await derivation.wait()

    assert run.status is RunStatus.SUCCEEDED
    entered = derivation.agents.entered
    assert entered.count(PAYMENTS_CONNECT) == 1  # its satisfied result is kept, not the round's
    assert entered.count(correction) == 2  # cut off inside the agent, so entered again
    assert None not in derivation.agents.evidence[correction]  # the tool on every entry
    assert derivation.models.merges_of(PAYMENTS_CONNECT) == [True]
    assert CHARGES in await published_text(derivation, PAYMENTS_FILE)


STRAY = "item def Gateway { doc /* A stray definition. */ }\n"


def leaves_a_stray_package(request: TurnRequest) -> FileWrite:
    """Billing's file as its cut writes it, with its port, and a stray definition after it, at the
    root: a top-level package of another name would be `package-misnamed` at Billing's own turn."""
    ((path, text),) = billing_cut_with_its_port(request).attempts[0]
    return path, text + STRAY


async def test_a_name_repeated_in_a_siblings_file_reaches_the_turn_that_can_ask_for_both_files(
    tmp_path: Path,
) -> None:
    # Billing's cut leaves a stray `item def Gateway` in its file; once Payments cuts off Gateway,
    # OpenSysML reports the repeat in Gateway's file, first declared in Billing's
    derivation = await ties_world(tmp_path, payments_first=False)
    derivation.script(
        "structure/Bookshop/Billing/structure.before.0",
        making(leaves_a_stray_package, result=WHOLE),
    )
    remove = "Remove the stray `item def Gateway` from your file."
    derivation.script(f"{ROOT_CONNECT}#verify1", connected(again=one_again("Billing", remove)))
    billing_again = "structure/Bookshop/Billing/structure.before.1"
    derivation.script(
        billing_again, making(lambda r: edited(r, BILLING_FILE, (STRAY, "")), result=WHOLE)
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    gateway_connect = "structure/Bookshop/Payments/Gateway/structure.after.0"
    assert f"{gateway_connect}#verify1" not in derivation.turns  # merged: it can end neither file
    assert gateway_connect in [turn for turn, _ in derivation.models.closed]
    assert f"{PAYMENTS_CONNECT}#verify1" not in derivation.turns  # Billing's file is outside it
    round_ = derivation.requests[f"{ROOT_CONNECT}#verify1"].message
    assert "your pieces Billing and Payments" in opening(round_)
    assert (
        "invalid Bookshop/Payments/Gateway.sysml:1: Gateway is declared more than once in its "
        f"namespace (first at {BILLING_FILE}:"
    ) in round_
    assert derivation.requests[billing_again].message.startswith(remove)
    assert "item def Gateway" not in await published_text(derivation, BILLING_FILE)


# The evidence a turn asks for (the design of 2026-11-24, sections 5.1 to 5.4)

GIVEN = "The evidence MAGE gave this turn:"
CALLED = "services/payments/api.py charge_order() calls services/billing.py issue_invoice()"
CHARGED = "services/payments/api.py charge_order() calls services/payments/gateway.py charge()"
FOLDERS = (
    "The code graph has 2 relations between two code files, 1 of them between files of two "
    "different folders.\n"
    "The pairs of folders, the most related first:\n"
    "- `services` (1 file) and `services/payments` (2 files): 1 relation (1 calls)\n"
    f"  - {CALLED}"
)
NO_PIECES = (
    "Your part has no pieces now, so there is no pair of pieces to compare. If you cut it into "
    "pieces, call `evidence` again to see how the code graph relates them."
)
NO_TOP = (
    "The model has no system file at its top yet, so its main parts cannot be listed: call "
    "`evidence` again after you have written the system's file. Until then there is "
    "nothing in this section to answer."
)
NO_CODE = "Your part's patterns match no code file that has graph nodes"
BILLING_CUT = "structure/Bookshop/Billing/structure.before.0"
NOWHERE = '        @Mage::Realization { path = "services/nowhere/**"; }\n'


def reads_for(evidence: tuple[EvidenceKind, ...]) -> tuple[ReadKind, ...]:
    """What a turn given `evidence` reads, as `check_recipe` holds it to: the files it lists."""
    found: list[ReadKind] = []
    for kind in evidence:
        if kind == "documents":
            found.append("documents")
        elif kind in ("tests", "specification"):
            found.append("own tests")
    return tuple(dict.fromkeys(found))


def shown(turn: StageTurn, evidence: tuple[EvidenceKind, ...]) -> StageTurn:
    """`turn` given `evidence`, its message ending with what MAGE gave it, under `GIVEN`."""

    def message(part: PartRef, facts: TurnFacts, instruction: str) -> str:
        return f"{turn.message(part, facts, instruction)}\n{GIVEN}\n{facts.evidence}"

    return replace(turn, evidence=evidence, message=message, reads=reads_for(evidence))


def giving(
    *,
    system: tuple[EvidenceKind, ...] = (),
    cut: tuple[EvidenceKind, ...] = (),
    connect: tuple[EvidenceKind, ...] = (),
) -> dict[str, Stage]:
    """Today's stages, the system turn given `system`, the cutting turn `cut` and the connecting
    turn, without ties, `connect`."""
    system_stage, structure = STAGES["system"], STAGES["structure"]
    assert system_stage.before is not None
    assert structure.before is not None
    assert structure.after is not None
    return {
        "system": replace(system_stage, before=shown(system_stage.before, system)),
        "structure": replace(
            structure,
            before=shown(structure.before, cut),
            after=replace(shown(structure.after, connect), ties=False),
        ),
    }


async def giving_world(
    folder: Path, stages: Mapping[str, Stage], *, states: bool = True
) -> Derivation:
    derivation = Derivation(folder, stages=stages, relations=RELATIONS, states=states)
    await derivation.start()
    return derivation


def given(derivation: Derivation, message_id: str) -> str:
    """What MAGE gave the turn `message_id` as its evidence as it began."""
    return derivation.requests[message_id].message.split(f"\n{GIVEN}\n", 1)[1]


def writing_then_stopping(*edits: Callable[[TurnRequest], FileWrite]) -> Turn:
    """A turn whose agent makes `edits`, runs its checks, and stops the run."""
    return lambda request: ScriptedTurn(
        attempts=(tuple(edit(request) for edit in edits),),
        result=TurnResult("failed", None, "stop here", Usage(prompts=1)),
    )


def without_the_usage(name: str) -> Callable[[TurnRequest], FileWrite]:
    """The system's file without its part usage `name`, as ids make it (a usage with a body)."""

    def edit(request: TurnRequest) -> FileWrite:
        text = (request.checkout / "Bookshop.sysml").read_text(encoding="utf-8")
        shortened = re.sub(rf"        part {name} : [^\n]*\{{\n[^\n]*\n        \}}\n", "", text)
        assert shortened != text, f"no part usage {name} in the system's file"
        return "Bookshop.sysml", shortened

    return edit


def written(path: str, text: str) -> Callable[[TurnRequest], FileWrite]:
    return lambda request: (path, text)


def cuts_out_checkout_alone(request: TurnRequest) -> FileWrite:
    return edited(
        request,
        PAYMENTS_FILE,
        ("package Payments {\n", "package Payments {\n" + CHECKOUT),
        (PAYMENTS_REALIZATION, PAYMENTS_REALIZATION + "        part checkout : Checkout;\n"),
    )


async def test_a_root_turn_with_folders_is_given_them_before_it_wrote_anything(
    tmp_path: Path,
) -> None:
    derivation = await giving_world(tmp_path, giving(system=("folders",)))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert given(derivation, SYSTEM_TURN) == titled([(FOLDERS_TITLE, FOLDERS)])
    assert derivation.agents.evidence[SYSTEM_TURN] == [given(derivation, SYSTEM_TURN)]


USES_INVOICE = "what it uses: issue_invoice() (services/billing.py)"
LEFT_OUT = "Test files are left out: every relation here is between code files that are no tests."
IN_STATEMENTS = (
    '@Mage::Crossing { other = "Payments::Payments"; direction = "in"; through = "...";'
    ' definition = "..."; }, or @Mage::Crossing { other = "Payments::Payments"; direction = "in";'
    ' reason = "..."; }'
)


STATED_BY_THE_WORLD = "Nothing but calls pass, and they need no port of their own."


async def test_a_turn_with_boundary_is_given_its_siblings_by_direction(tmp_path: Path) -> None:
    derivation = await giving_world(tmp_path, giving(cut=("boundary",)))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert (
        given(derivation, PAYMENTS_CUT) == THE_CUT_OF_PAYMENTS_SHOWS
    )  # the world states its crossing
    assert given(derivation, BILLING_CUT).startswith(
        f"{BOUNDARY_TITLE}\n{LEFT_OUT}\n- `Payments::Payments` uses your part: 1 relation "
        "(1 calls); "
    )


async def test_a_turn_whose_crossing_nothing_answers_is_shown_the_statements_to_write(
    tmp_path: Path,
) -> None:
    derivation = await giving_world(tmp_path, giving(cut=("boundary",)), states=False)

    await derivation.run()  # the gate sends Billing back for the crossing it leaves unanswered

    assert given(derivation, BILLING_CUT) == (
        f"{BOUNDARY_TITLE}\n{LEFT_OUT}\n- `Payments::Payments` uses your part: 1 relation "
        f"(1 calls); not answered: {IN_STATEMENTS}\n  - {CALLED}\n  - {USES_INVOICE}"
    )


BILLING_NO_PORT = (
    "- `Billing::Billing`: no port yet. A port of yours that uses it waits: give it a port "
    "definition of your own for now; a reference to one of its declarations is left out."
)

THE_CUT_OF_PAYMENTS_SHOWS = (
    f"{BOUNDARY_TITLE}\n{LEFT_OUT}\n- Your part uses `Billing::Billing`: 1 relation "
    f'(1 calls); answered by your stated reason: "{STATED_BY_THE_WORLD}"\n  - {CALLED}\n'
    f"  - {USES_INVOICE}\n  - {READ_FIRST} `services/payments/api.py`, `services/billing.py`"
    f"\n\n{DECLARED_TITLE}\n{BILLING_NO_PORT}"
)


async def test_a_cutting_turn_is_shown_the_ports_of_the_parts_it_uses(tmp_path: Path) -> None:
    derivation = await giving_world(tmp_path, giving(cut=("boundary",)))
    derivation.script("structure/Bookshop/Billing/structure.before.0", billing_cut_with_its_port)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert given(derivation, PAYMENTS_CUT).endswith(
        f"\n\n{DECLARED_TITLE}\n- `Billing::Billing`: its ports `invoices` (`Billing::InvoicePort`)"
    )


IN_THE_GATEWAY = (
    "  - its code lies in your piece `Gateway::Gateway`, which has an agent of its own: the port "
    "on your part def is yours to write now, and its `bind` comes in your connecting work"
)
GATEWAY_CALLS_BILLING = RelationExample(
    GATEWAY_FILE, "charge()", "calls", "services/billing.py", "issue_invoice()"
)


async def test_a_cutting_turn_is_told_where_a_crossing_lies_when_it_is_all_in_one_of_its_pieces(
    tmp_path: Path,
) -> None:
    derivation = Derivation(
        tmp_path,
        stages=giving(cut=("boundary",)),
        relations=(CALLS_GATEWAY, GATEWAY_CALLS_BILLING),  # only the gateway calls Billing
    )
    await derivation.start()
    # Gateway's port conjugates Billing's, which answers both ends of what crosses between them
    derivation.script(BILLING_CUT, billing_cut_with_its_port)
    gateway_conjugates_billing(derivation)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert IN_THE_GATEWAY not in given(derivation, PAYMENTS_CUT)  # no piece is cut yet
    (after,) = derivation.agents.evidence_after[PAYMENTS_CUT]  # once the cut is written
    assert f"\n{IN_THE_GATEWAY}\n" in after
    assert after.count(DECLARED_TITLE) == 1


async def test_a_crossing_the_part_makes_as_well_as_its_piece_is_not_said_to_lie_in_the_piece(
    tmp_path: Path,
) -> None:
    """The part's own file calls Billing too, so the answer is the part's (mtk-p6m.66)."""
    derivation = Derivation(
        tmp_path,
        stages=giving(cut=("boundary",)),
        relations=(*RELATIONS, GATEWAY_CALLS_BILLING),
    )
    await derivation.start()

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    (after,) = derivation.agents.evidence_after[PAYMENTS_CUT]
    assert "its code lies in your piece" not in after
    assert "; answered by your stated reason:" in after  # the part's own answer stays its


async def test_a_cutting_turn_whose_pieces_cross_nothing_is_told_of_no_piece(
    tmp_path: Path,
) -> None:
    derivation = await giving_world(tmp_path, giving(cut=("boundary",)))

    await derivation.run()

    (after,) = derivation.agents.evidence_after[PAYMENTS_CUT]
    assert DECLARED_TITLE in after
    assert "its code lies in your piece" not in after
    assert DECLARED_TITLE not in given(derivation, BILLING_CUT)  # Billing only is used


async def test_a_turn_with_pieces_and_no_ties_sees_its_pairs_without_how_they_are_tied(
    tmp_path: Path,
) -> None:
    derivation = await giving_world(tmp_path, giving(connect=("pieces",)))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert given(derivation, PAYMENTS_CONNECT) == (
        f"{PIECES_TITLE}\n"
        "Payments::Payments: the code graph relates these pairs of its pieces:\n"
        "- Gateway and Checkout: 1 relation (1 calls)\n"
        f"  - {CHARGED}\n"
        "The code graph has 1 relation between your part's code files, each counted once: 0 "
        "inside a piece, 1 between pieces, and 0 with an end in a file no piece holds.\n"
        "This is no score: one piece would hold every relation. What matters is that you can say "
        "why the two pieces of a heavily related pair are separate pieces.\n"
        "Each related pair is one that your part will have to tie, or state as not connected, "
        "once its pieces are modelled.\n"
        f"{NEEDED_TITLE}\n"
        "- Gateway and Checkout: stated: Each does its own work and the other only calls it.\n"
        f"  - {READ_FIRST} `services/payments/api.py`, `services/payments/gateway.py`"
    )


def cuts_and_says_why_the_pieces_are_separate(request: TurnRequest) -> tuple[FileWrite, ...]:
    payments = edited(
        request,
        PAYMENTS_FILE,
        ("package Payments {\n", "package Payments {\n" + CHECKOUT),
        (
            PAYMENTS_REALIZATION,
            PAYMENTS_REALIZATION + "        part checkout : Checkout;\n"
            "        part gateway : Gateway::Gateway;\n"
            '        @Mage::Separate { one = "Gateway"; other = "Checkout"; reason = "The '
            'gateway talks to the processor, the checkout takes the order."; }\n',
        ),
    )
    return payments, ("Bookshop/Payments/Gateway.sysml", GATEWAY)


async def test_a_cutting_turn_is_shown_the_reason_it_stated_for_a_pair_that_needs_one(
    tmp_path: Path,
) -> None:
    derivation = Derivation(
        tmp_path, stages=giving(cut=("pieces",)), relations=(CALLS_GATEWAY,), states=False
    )  # the world states nothing, so the reason shown is the cutting agent's own
    await derivation.start()
    derivation.script(
        PAYMENTS_CUT,
        lambda request: ScriptedTurn(
            attempts=(cuts_and_says_why_the_pieces_are_separate(request),),
            result=TurnResult("failed", None, "stop here", Usage(prompts=1)),
        ),
    )

    await derivation.run()

    (after,) = derivation.agents.evidence_after[PAYMENTS_CUT]
    assert (
        f"\n{NEEDED_TITLE}\n- Gateway and Checkout: stated: The gateway talks to the processor, "
        "the checkout takes the order.\n"
    ) in after


async def test_the_tool_answers_for_the_checkout_as_it_is_now(tmp_path: Path) -> None:
    derivation = await giving_world(tmp_path, giving(cut=("pieces",)))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert given(derivation, PAYMENTS_CUT) == f"{PIECES_TITLE}\n{NO_PIECES}"
    (after,) = derivation.agents.evidence_after[PAYMENTS_CUT]  # once the cut is written
    assert f"\n- Gateway and Checkout: 1 relation (1 calls)\n  - {CHARGED}\n" in after


async def test_a_cut_into_one_piece_is_not_told_it_has_no_pieces(tmp_path: Path) -> None:
    derivation = await giving_world(tmp_path, giving(cut=("pieces",)))
    derivation.script(PAYMENTS_CUT, writing_then_stopping(cuts_out_checkout_alone))

    await derivation.run()

    (after,) = derivation.agents.evidence_after[PAYMENTS_CUT]
    assert after == (
        f"{PIECES_TITLE}\n"
        "The code graph has 1 relation between your part's code files, each counted once: 0 "
        "inside a piece, 0 between pieces, and 1 with an end in a file no piece holds.\n"
        "Your part has one piece, so there is no pair of pieces to compare."
    )


async def test_evidence_of_an_unreadable_model_still_shows_the_folders(tmp_path: Path) -> None:
    derivation = await giving_world(tmp_path, giving(system=("folders", "pieces")))
    broken = BOOKSHOP.replace(BOOKSHOP_DOC, BOOKSHOP_DOC + BROKEN)
    derivation.script(SYSTEM_TURN, writing_then_stopping(written("Bookshop.sysml", broken)))

    run = await derivation.run()

    assert run.error is not None
    assert run.error.type == "derive-stopped"  # the turn's own ending: the tool raised nothing
    assert derivation.agents.evidence_after[SYSTEM_TURN] == [
        titled([(FOLDERS_TITLE, FOLDERS), (PIECES_TITLE, unreadable("pieces"))])
    ]


# The shape of the code graph over a part's code (the evidence of the kind "shape")

NODES = (
    FileNodes("services/billing.py", (("function", 1),), (1,)),
    FileNodes("services/payments/api.py", (("function", 2), ("class", 1)), (1,)),
    FileNodes("services/payments/gateway.py", (("symbol", 2), ("function", 1)), (1,)),
)
ROOT_SHAPE = (
    "Your part's code (the repository's, at the system): 3 files, with 1 class, 4 functions and "
    "2 other symbols.\n"
    "The most related files, by their relations to other files of it:\n"
    "- `services/payments/api.py`: 2 relations\n"
    "- `services/billing.py`: 1 relation\n"
    "- `services/payments/gateway.py`: 1 relation\n"
    "graphify's communities over these files:\n"
    "- community 1: 3 files of your part: `services/billing.py`, `services/payments/api.py`, "
    "`services/payments/gateway.py`\n"
    "Files that use each other round in a cycle: none."
)
PAYMENTS_SHAPE = (
    "Your part's code (the repository's, at the system): 2 files, with 1 class, 3 functions and "
    "2 other symbols.\n"
    "The most related files, by their relations to other files of it:\n"
    "- `services/payments/api.py`: 1 relation\n"
    "- `services/payments/gateway.py`: 1 relation\n"
    "graphify's communities over these files:\n"
    "- community 1: 2 files of your part and 1 file beyond your part: "
    "`services/payments/api.py`, `services/payments/gateway.py`\n"
    "Files that use each other round in a cycle: none."
)


async def shaped_world(
    folder: Path, stages: Mapping[str, Stage], *, nodes: Sequence[FileNodes] = NODES
) -> Derivation:
    derivation = Derivation(folder, stages=stages, relations=RELATIONS)
    derivation.files.file_nodes = tuple(nodes)
    await derivation.start()
    return derivation


async def test_the_system_turn_is_given_the_shape_between_the_folders_and_the_pieces(
    tmp_path: Path,
) -> None:
    derivation = await shaped_world(tmp_path, giving(system=("folders", "shape", "pieces")))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    text = given(derivation, SYSTEM_TURN)
    assert text.index(FOLDERS_TITLE) < text.index(SHAPE_TITLE) < text.index(PIECES_TITLE)
    assert f"{SHAPE_TITLE}\n{ROOT_SHAPE}\n\n{PIECES_TITLE}" in text


async def test_a_cutting_turn_is_given_the_shape_of_its_own_code_between_boundary_and_pieces(
    tmp_path: Path,
) -> None:
    derivation = await shaped_world(tmp_path, giving(cut=("boundary", "shape", "pieces")))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    text = given(derivation, PAYMENTS_CUT)
    assert text.index(BOUNDARY_TITLE) < text.index(SHAPE_TITLE) < text.index(PIECES_TITLE)
    assert f"{SHAPE_TITLE}\n{PAYMENTS_SHAPE}\n\n{PIECES_TITLE}" in text


async def test_the_shape_leaves_the_test_files_out_of_the_part_and_of_what_lies_beyond_it(
    tmp_path: Path,
) -> None:
    test = FileNodes("tests/test_billing.py", (("function", 5),), (1,))
    derivation = Derivation(
        tmp_path,
        stages=giving(cut=("shape",)),
        relations=RELATIONS,
        tests=frozenset({"tests/test_billing.py"}),
    )
    derivation.files.file_nodes = (*NODES, test)
    await derivation.start()

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert given(derivation, PAYMENTS_CUT) == f"{SHAPE_TITLE}\n{PAYMENTS_SHAPE}"


async def test_the_shape_of_a_part_waits_for_a_readable_model(tmp_path: Path) -> None:
    derivation = await shaped_world(tmp_path, giving(cut=("shape",)))
    derivation.script(PAYMENTS_CUT, writing_then_stopping(breaking_payments))

    await derivation.run()

    assert derivation.agents.evidence_after[PAYMENTS_CUT] == [
        f"{SHAPE_TITLE}\n{unreadable('shape')}"
    ]


async def test_the_shape_at_the_root_needs_only_the_graph(tmp_path: Path) -> None:
    derivation = await shaped_world(tmp_path, giving(system=("shape",)))
    broken = BOOKSHOP.replace(BOOKSHOP_DOC, BOOKSHOP_DOC + BROKEN)
    derivation.script(SYSTEM_TURN, writing_then_stopping(written("Bookshop.sysml", broken)))

    await derivation.run()

    assert derivation.agents.evidence_after[SYSTEM_TURN] == [f"{SHAPE_TITLE}\n{ROOT_SHAPE}"]


async def test_the_shape_of_a_part_whose_patterns_match_no_code_says_so(tmp_path: Path) -> None:
    derivation = await shaped_world(tmp_path, giving(cut=("shape",)))
    derivation.script(PAYMENTS_CUT, writing_then_stopping(matching_nowhere))

    await derivation.run()

    assert derivation.agents.evidence_after[PAYMENTS_CUT] == [f"{SHAPE_TITLE}\n{no_code('shape')}"]


async def test_the_boundary_of_an_unreadable_model_cannot_be_listed(tmp_path: Path) -> None:
    derivation = await giving_world(tmp_path, giving(cut=("boundary", "pieces")))
    derivation.script(
        PAYMENTS_CUT,
        writing_then_stopping(
            lambda r: edited(
                r, PAYMENTS_FILE, (PAYMENTS_REALIZATION, PAYMENTS_REALIZATION + BROKEN)
            )
        ),
    )

    run = await derivation.run()

    assert run.error is not None
    assert run.error.type == "derive-stopped"
    assert derivation.agents.evidence_after[PAYMENTS_CUT] == [
        titled([(BOUNDARY_TITLE, unreadable("boundary")), (PIECES_TITLE, unreadable("pieces"))])
    ]


async def test_evidence_with_two_files_at_the_top_says_so_and_does_not_fail_the_run(
    tmp_path: Path,
) -> None:
    derivation = await giving_world(tmp_path, giving(system=("folders", "pieces")))
    derivation.script(
        SYSTEM_TURN,
        writing_then_stopping(
            written("Bookshop.sysml", BOOKSHOP),
            written(BILLING_FILE, BILLING),
            written(PAYMENTS_FILE, PAYMENTS),
            written("Shop.sysml", "package Shop { }\n"),
        ),
    )

    run = await derivation.run()

    assert run.error is not None
    assert run.error.type == "derive-stopped"  # not `derive-result-invalid` from the tool
    (after,) = derivation.agents.evidence_after[SYSTEM_TURN]
    assert after == titled(
        [
            (FOLDERS_TITLE, FOLDERS),
            (
                PIECES_TITLE,
                "The model has 2 files at its top, `Bookshop.sysml` and `Shop.sysml`, so its "
                "main parts cannot be listed yet: a model has one file at its top, the system's "
                "own, and every other file of the model lies in its folder. Until then there "
                "is nothing in this section to answer.",
            ),
        ]
    )


async def test_a_system_whose_file_does_not_declare_it_is_told_so(tmp_path: Path) -> None:
    derivation = await giving_world(tmp_path, giving(system=("pieces",)))
    shop = "package Shop {\n    part def Shop {\n        doc /* Sells books. */\n    }\n}\n"
    derivation.script(SYSTEM_TURN, writing_then_stopping(written("Bookshop.sysml", shop)))

    await derivation.run()

    assert derivation.agents.evidence_after[SYSTEM_TURN] == [
        f"{PIECES_TITLE}\nYour pieces cannot be listed until `Bookshop.sysml` declares your "
        "part's definition, `Bookshop::Bookshop`. Until then there is nothing in this section to "
        "answer."
    ]


async def test_a_part_whose_file_no_longer_declares_it_is_told_so(tmp_path: Path) -> None:
    derivation = await giving_world(tmp_path, giving(cut=("boundary", "pieces")))
    derivation.script(
        SYSTEM_TURN,
        making(
            written("Bookshop.sysml", BOOKSHOP),
            written(BILLING_FILE, BILLING),
            written(PAYMENTS_FILE, PAYMENTS),
            result={"summary": "The bookshop."},
        ),
    )
    derivation.script(
        PAYMENTS_CUT,
        # the system's file loses its usage of Payments with the rename, so the model stays
        # readable (a system turn that left a main part unused would be sent back)
        writing_then_stopping(
            without_the_usage("payments"),
            lambda r: edited(r, PAYMENTS_FILE, ("part def Payments {", "part def Payment {")),
        ),
    )

    await derivation.run()

    assert derivation.agents.evidence_after[PAYMENTS_CUT] == [
        titled(
            [
                (BOUNDARY_TITLE, undeclared("boundary", "Payments::Payments", PAYMENTS_FILE)),
                (PIECES_TITLE, undeclared("pieces", "Payments::Payments", PAYMENTS_FILE)),
            ]
        )
    ]


async def test_the_root_has_no_boundary_section(tmp_path: Path) -> None:
    derivation = await giving_world(tmp_path, giving(system=("boundary", "pieces")))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert given(derivation, SYSTEM_TURN) == f"{PIECES_TITLE}\n{NO_TOP}"  # no system yet
    (after,) = derivation.agents.evidence_after[SYSTEM_TURN]
    assert after.startswith(
        f"{PIECES_TITLE}\nBookshop::Bookshop: the code graph relates these pairs of its pieces:\n"
        "- Billing and Payments: 1 relation (1 calls)\n"
    )
    assert BOUNDARY_TITLE not in after


async def test_every_turn_with_evidence_is_handed_the_tool_and_one_without_is_not(
    tmp_path: Path,
) -> None:
    derivation = await giving_world(tmp_path, giving(system=("folders",), cut=("boundary",)))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    handed = derivation.agents.graph_evidence
    assert handed[SYSTEM_TURN] is not None
    assert handed[PAYMENTS_CUT] is not None
    assert handed[PAYMENTS_CONNECT] is None


async def test_a_turn_with_ties_still_gets_todays_text(tmp_path: Path) -> None:
    derivation = await ties_world(tmp_path)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.requests[PAYMENTS_CONNECT].message.split(f"\n{PAIRS}\n", 1)[1] == (
        f"{PIECES_TITLE}\n"
        "Payments::Payments: the code graph relates these pairs of its pieces:\n"
        "- Gateway and Checkout: 1 relation (1 calls); not tied\n"
        f"  - {CHARGED}\n"
        "Connections the graph does not back: none.\n"
        "\n"
        "The ports of your pieces:\n"
        "- `Gateway::Gateway`: no port\n"
        "- `Payments::Checkout`: no port"
    )


async def test_a_connecting_turn_is_shown_its_pieces_ports_in_its_message_and_its_tool(
    tmp_path: Path,
) -> None:
    derivation = await ties_world(tmp_path, payments_first=False)
    gateway_conjugates_billing(derivation)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    ports = (
        "The ports of your pieces:\n"
        "- `Gateway::Gateway`: `invoices : ~Billing::InvoicePort`\n"
        "- `Payments::Checkout`: no port"
    )
    assert derivation.requests[PAYMENTS_CONNECT].message.endswith(f"\n\n{ports}")
    assert all(
        text.endswith(f"\n\n{ports}") for text in derivation.agents.evidence_after[PAYMENTS_CONNECT]
    )


async def test_a_cutting_turn_is_not_shown_its_pieces_ports(tmp_path: Path) -> None:
    derivation = await giving_world(tmp_path, giving(cut=("pieces",)))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert "The ports of your pieces:" not in derivation.requests[PAYMENTS_CUT].message
    assert all(
        "The ports of your pieces:" not in text
        for text in derivation.agents.evidence_after[PAYMENTS_CUT]
    )


# Fix round 1: what the evidence must not say falsely

API = """\
    part def Api {
        doc /* Takes the order. */
        @Mage::Realization { path = "services/payments/api.py"; }
    }
"""
CHECKOUT_IN_BILLING = CHECKOUT.replace("services/payments/api.py", "services/billing.py")


def cuts_with_a_piece_reaching_into_billing(request: TurnRequest) -> tuple[FileWrite, ...]:
    """Payments cut into Gateway (a file of its own), and Api and Checkout in place, where
    Checkout's pattern matches `services/billing.py`, outside Payments."""
    payments = edited(
        request,
        PAYMENTS_FILE,
        ("package Payments {\n", "package Payments {\n" + API + CHECKOUT_IN_BILLING),
        (
            PAYMENTS_REALIZATION,
            PAYMENTS_REALIZATION + "        part api : Api;\n        part checkout : Checkout;\n"
            "        part gateway : Gateway::Gateway;\n",
        ),
    )
    return payments, ("Bookshop/Payments/Gateway.sysml", GATEWAY)


def matching_nowhere(request: TurnRequest) -> FileWrite:
    return edited(request, PAYMENTS_FILE, (PAYMENTS_REALIZATION, NOWHERE))


def breaking_billing(request: TurnRequest) -> FileWrite:
    return edited(request, BILLING_FILE, (BILLING_REALIZATION, BILLING_REALIZATION + BROKEN))


def breaking_payments(request: TurnRequest) -> FileWrite:
    return edited(request, PAYMENTS_FILE, (PAYMENTS_REALIZATION, PAYMENTS_REALIZATION + BROKEN))


async def test_the_pairs_and_totals_of_a_piece_reaching_outside_its_part_are_over_the_parts_files(
    tmp_path: Path,
) -> None:
    derivation = await giving_world(tmp_path, giving(cut=("pieces",)))
    derivation.script(
        PAYMENTS_CUT,
        lambda request: ScriptedTurn(
            attempts=(cuts_with_a_piece_reaching_into_billing(request),),
            result=TurnResult("failed", None, "stop here", Usage(prompts=1)),
        ),
    )

    await derivation.run()

    (after,) = derivation.agents.evidence_after[PAYMENTS_CUT]
    assert after == (
        f"{PIECES_TITLE}\n"
        "Payments::Payments: the code graph relates these pairs of its pieces:\n"
        "- Gateway and Api: 1 relation (1 calls)\n"
        f"  - {CHARGED}\n"
        "The code graph has 1 relation between your part's code files, each counted once: 0 "
        "inside a piece, 1 between pieces, and 0 with an end in a file no piece holds.\n"
        "This is no score: one piece would hold every relation. What matters is that you can say "
        "why the two pieces of a heavily related pair are separate pieces.\n"
        "Each related pair is one that your part will have to tie, or state as not connected, "
        "once its pieces are modelled.\n"
        "The patterns of the piece `Payments::Checkout` match code files outside your part: "
        "those files are left out here.\n"
        f"{NEEDED_TITLE}\n"
        "- Gateway and Api: not stated\n"
        f"  - {READ_FIRST} `services/payments/api.py`, `services/payments/gateway.py`"
    )


async def test_the_boundary_of_a_part_whose_patterns_match_no_code_says_so(
    tmp_path: Path,
) -> None:
    derivation = await giving_world(tmp_path, giving(cut=("boundary",)))
    derivation.script(PAYMENTS_CUT, writing_then_stopping(matching_nowhere))

    await derivation.run()

    assert derivation.agents.evidence_after[PAYMENTS_CUT] == [
        f"{BOUNDARY_TITLE}\n{NO_CODE}, so the code graph says nothing about its boundary. "
        "There is nothing in this section to answer."
    ]


async def test_a_parts_turn_given_the_folders_sees_the_folders_of_its_own_code(
    tmp_path: Path,
) -> None:
    derivation = await giving_world(tmp_path, giving(cut=("folders",)))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert given(derivation, PAYMENTS_CUT) == (
        f"{FOLDERS_TITLE}\nThe code graph has 1 relation between two code files, none of them "
        "between files of two different folders."
    )


async def test_the_folders_of_a_part_wait_for_a_readable_model(tmp_path: Path) -> None:
    derivation = await giving_world(tmp_path, giving(cut=("folders",)))
    derivation.script(PAYMENTS_CUT, writing_then_stopping(breaking_payments))

    await derivation.run()

    assert derivation.agents.evidence_after[PAYMENTS_CUT] == [
        f"{FOLDERS_TITLE}\nYour part's code files cannot be told until the model can be read "
        "(OpenSysML reports errors in it), so their folders cannot be shown. Until then there is "
        "nothing in this section to answer."
    ]


async def test_the_folders_of_a_part_whose_patterns_match_no_code_say_so(tmp_path: Path) -> None:
    derivation = await giving_world(tmp_path, giving(cut=("folders",)))
    derivation.script(PAYMENTS_CUT, writing_then_stopping(matching_nowhere))

    await derivation.run()

    assert derivation.agents.evidence_after[PAYMENTS_CUT] == [
        f"{FOLDERS_TITLE}\n{NO_CODE}, so the code graph says nothing about its folders. "
        "There is nothing in this section to answer."
    ]


async def test_a_root_with_files_below_but_none_at_its_top_has_no_main_parts_yet(
    tmp_path: Path,
) -> None:
    derivation = await giving_world(tmp_path, giving(system=("pieces",)))
    derivation.script(SYSTEM_TURN, writing_then_stopping(written(BILLING_FILE, BILLING)))

    await derivation.run()

    assert derivation.agents.evidence_after[SYSTEM_TURN] == [f"{PIECES_TITLE}\n{NO_TOP}"]


# A behavior turn held as a connecting turn is (the behavior pass, spec sections 6.1 and 6.3)

BEHAVIOR_ROOT = "behavior/Bookshop/behavior.after.0"
BILLING_BEHAVIOR = "behavior/Bookshop/Billing/behavior.after"
PAYMENTS_BEHAVIOR = "behavior/Bookshop/Payments/behavior.after"
# from the port that uses (`~Payments::PaymentPort`) to the port that offers
EXTRA_CONNECTION = "        connection extra connect billing.payments to payments.payments;\n"
EXTRA_CONNECTION_BACKED = EXTRA_CONNECTION.replace(
    ";\n",
    ' {\n            @Mage::NotInGraph { reason = "The framework wires the two."; }\n        }\n',
)


async def behavior_world(
    folder: Path, *, relations: Iterable[RelationExample] = (CALLS_GATEWAY,)
) -> Derivation:
    """The toy's shape with ports (as `ties_world` has them: Payments' turns first, Billing's port
    conjugating Payments'), run through the three passes. The graph relates Checkout to Gateway
    (Payments' connecting turn ties them) and, unless `relations` says otherwise, does not relate
    Payments to Billing."""
    derivation = Derivation(folder, recipe=RECIPE, relations=relations, uses=BILLING_USES_PAYMENTS)
    await derivation.start()
    with_ports(derivation)
    derivation.script(PAYMENTS_CONNECT, making(ties_checkout_to_gateway))
    return derivation


async def test_a_behavior_turn_that_connects_unrelated_pieces_is_sent_back_and_not_merged(
    tmp_path: Path,
) -> None:
    derivation = await behavior_world(tmp_path)
    derivation.script(
        BEHAVIOR_ROOT,
        making(
            lambda r: edited(r, "Bookshop.sysml", (BOOKSHOP_DOC, BOOKSHOP_DOC + EXTRA_CONNECTION))
        ),
    )
    correction = f"{BEHAVIOR_ROOT}#verify1"
    derivation.script(
        correction,
        making(lambda r: edited(r, "Bookshop.sysml", (EXTRA_CONNECTION, EXTRA_CONNECTION_BACKED))),
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert (
        "connection-unbacked Bookshop::Bookshop::extra: " in derivation.requests[correction].message
    )
    ran = derivation.tasks_run
    assert (
        ran.index(f"{BEHAVIOR_ROOT}/verify.0")
        < ran.index(correction)
        < ran.index(f"{BEHAVIOR_ROOT}/merge")
    )
    assert ran.count(f"{BEHAVIOR_ROOT}/merge") == 1
    assert derivation.models.merges_of(BEHAVIOR_ROOT) == [True]  # once, after the round
    assert "@Mage::NotInGraph" in await published_text(derivation, "Bookshop.sysml")


async def test_a_behavior_turn_that_names_a_piece_in_again_runs_that_pieces_turn_again(
    tmp_path: Path,
) -> None:
    derivation = Derivation(tmp_path, recipe=RECIPE)
    await derivation.start()
    instruction = "Say what Billing does when an order is paid."
    derivation.script(BEHAVIOR_ROOT, connected(again=one_again("Billing", instruction)))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    ran = derivation.tasks_run
    # the two pieces run at once, so only what the runner promises is asserted: the pieces before
    # their part, and the piece done again between the part's first turn and its second
    first_round = max(ran.index(f"{BILLING_BEHAVIOR}.0"), ran.index(f"{PAYMENTS_BEHAVIOR}.0"))
    assert first_round < ran.index(BEHAVIOR_ROOT)
    assert ran.index(BEHAVIOR_ROOT) < ran.index(f"{BILLING_BEHAVIOR}.1")
    assert ran.index(f"{BILLING_BEHAVIOR}.1") < ran.index(f"{BEHAVIOR_ROOT}#again1")
    assert not any(key.startswith(f"{PAYMENTS_BEHAVIOR}.1") for key in ran)  # not named: not again
    assert derivation.requests[f"{BILLING_BEHAVIOR}.1"].message.startswith(instruction)


async def test_a_part_run_again_with_an_instruction_keeps_the_results_of_its_own_pieces(
    tmp_path: Path,
) -> None:
    derivation = Derivation(tmp_path, recipe=RECIPE)  # Payments has the piece Gateway
    await derivation.start()
    gateway = "behavior/Bookshop/Payments/Gateway/behavior.after"
    derivation.script(
        BEHAVIOR_ROOT, connected(again=one_again("Payments", "Say what Payments refunds."))
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    ran = derivation.tasks_run
    assert f"{PAYMENTS_BEHAVIOR}.1" in ran  # Payments' own turn ran again
    assert [key for key in ran if key.startswith(gateway)] == [  # its piece's turn did not
        f"{gateway}.0",
        f"{gateway}.0/verify.0",
        f"{gateway}.0/merge",
    ]


async def test_a_behavior_turn_has_a_conversation_of_its_own_pass(tmp_path: Path) -> None:
    derivation = Derivation(tmp_path, recipe=RECIPE)
    await derivation.start()

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    threads = derivation.agents.threads
    assert threads[f"{PAYMENTS_BEHAVIOR}.0"] == f"{RUN}/behavior/Bookshop/Payments"
    assert threads[BEHAVIOR_ROOT] == f"{RUN}/behavior/@root"
    assert threads[f"{PAYMENTS_BEHAVIOR}.0"] != threads[PAYMENTS_CONNECT]  # not structure's


# Requests carried by the runner (plan-g3 3.16): a turn's `requests` reach the turn of the part
# that owns each element, and come back to the asker, in again-rounds the runner names

REQUESTS_RECIPE = Recipe(RECIPE.passes[:3])  # the system, structure and behavior passes
GATEWAY_BEHAVIOR = "behavior/Bookshop/Payments/Gateway/behavior.after"
PAYMENTS_ASKS = f"{PAYMENTS_BEHAVIOR}.0"
GATEWAY_ASKS = f"{GATEWAY_BEHAVIOR}.0"
BILLING_ANSWERS = f"{BILLING_BEHAVIOR}.1"  # Billing, run again with the request
ROOT_AGAIN = f"{BEHAVIOR_ROOT}#again1"  # the root, once Billing has answered
PAYMENTS_CUT_SHOWN = f"{PAYMENTS_BEHAVIOR}.2"  # Payments, run again with the answer
GATEWAY_ANSWERED = f"{GATEWAY_BEHAVIOR}.2.1"  # Gateway, run again inside Payments' round
PAYMENTS_DONE = f"{PAYMENTS_CUT_SHOWN}#again1"
ROOT_DONE = f"{BEHAVIOR_ROOT}#again2"
GATEWAYS_FILE = "Bookshop/Payments/Gateway.sysml"
SETTLED: dict[str, JsonValue] = {
    "element": "Billing::InvoicePort",
    "direction": "in",
    "item": "settled",
    "item_type": "Billing::SettledAmount",
    "asked_by": "Payments::ChargeOrder",
}
SETTLED_FOR_GATEWAY: dict[str, JsonValue] = {**SETTLED, "asked_by": "Gateway::HandleCharge"}
CARRIED = "MAGE carries these requests through your part. None asks anything of your own file:"
CHARGE_ORDER = "    action def ChargeOrder {\n        doc /* Charges an order. */\n    }\n"
HANDLE_CHARGE = "    action def HandleCharge {\n        doc /* Handles a charge. */\n    }\n"
NOT_SETTLED = "Billing never learns the settled amount."


def asking(path: str, action: str, request: JsonValue) -> Turn:
    """A behavior turn whose agent writes the action `action` in its part's file `path`, has its
    part perform it, and asks for `request`."""
    part = PurePosixPath(path).stem
    package = f"package {part} {{\n"
    # Payments models its piece Checkout in place, and only a part with no pieces performs
    performer = "Checkout" if part == "Payments" else part
    definition = f"    part def {performer} {{\n"
    way = action.split("action def ", 1)[1].split(" ", 1)[0]
    performed = f"        perform action {way[:1].lower() + way[1:]} : {way};\n"
    return making(
        lambda r: edited(
            r, path, (package, package + action), (definition, definition + performed)
        ),
        result={"summary": "Asked.", "again": [], "requests": [request]},
    )


class KeepingContext(RecordedContext):
    """A `RecordedContext` that also keeps each task's body as the runner handed it over, by
    key."""

    def __init__(
        self,
        context: FlowContext,
        ran: list[str],
        kept: dict[str, JsonValue],
        handed: dict[str, Callable[[], object]],
    ) -> None:
        super().__init__(context, ran, kept)
        self._handed = handed

    async def task(self, key: str, body: Callable[[], Awaitable[JsonValue]]) -> JsonValue:
        self._handed[key] = body
        return await super().task(key, body)


class KeptTasks(Derivation):
    """A derivation that also keeps what each task was handed (`handed`): for a seam no behavior
    shows yet."""

    def __init__(self, folder: Path, **world: Any) -> None:
        super().__init__(folder, **world)
        self.handed: dict[str, Callable[[], object]] = {}

    async def _recorded(
        self, body: FlowBody, context: FlowContext, argument: JsonValue
    ) -> JsonValue:
        return await body(
            KeepingContext(context, self.tasks_run, self.task_results, self.handed), argument
        )


def adding_the_item(item: str, item_type: str) -> Turn:
    """Billing's turn for a request: `InvoicePort` takes in the item, whose definition Billing
    declares, and its result asks nothing more. It keeps what an earlier answer wrote."""
    head = "    port def InvoicePort {\n"

    def edit(request: TurnRequest) -> FileWrite:
        return edited(
            request,
            BILLING_FILE,
            (head, f"    item def {item_type};\n\n{head}        in item {item} : {item_type};\n"),
        )

    return making(edit, result={"summary": "Added the item.", "again": []})


async def requests_world(folder: Path, *, kind: type[Derivation] = Derivation) -> Derivation:
    """The toy's shape with ports (Billing's `InvoicePort` among them, as `behavior_world` has
    them), through the behavior pass."""
    derivation = kind(
        folder, recipe=REQUESTS_RECIPE, relations=(CALLS_GATEWAY,), uses=BILLING_USES_PAYMENTS
    )
    await derivation.start()
    with_ports(derivation)
    derivation.script(PAYMENTS_CONNECT, making(ties_checkout_to_gateway))
    derivation.script(BILLING_ANSWERS, adding_the_item("settled", "SettledAmount"))
    return derivation


async def beside_world(folder: Path) -> Derivation:
    """Payments asks Billing, the part beside it, for the item `settled`."""
    derivation = await requests_world(folder)
    derivation.script(PAYMENTS_ASKS, asking(PAYMENTS_FILE, CHARGE_ORDER, SETTLED))
    return derivation


async def across_world(folder: Path) -> Derivation:
    """Gateway, a piece of Payments, asks Billing, across two branches, for the item `settled`."""
    derivation = await requests_world(folder)
    derivation.script(GATEWAY_ASKS, asking(GATEWAYS_FILE, HANDLE_CHARGE, SETTLED_FOR_GATEWAY))
    return derivation


def after_the_roots_first_turn(derivation: Derivation) -> list[str]:
    """The turns from the root's first behavior turn on: the pieces' first round runs at once,
    and from there on the turns run one after another."""
    turns = derivation.turns
    return turns[turns.index(BEHAVIOR_ROOT) :]


async def test_a_request_beside_is_carried_to_its_owner_and_its_answer_back_to_the_asker(
    tmp_path: Path,
) -> None:
    derivation = await beside_world(tmp_path)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert after_the_roots_first_turn(derivation) == [
        BEHAVIOR_ROOT,
        BILLING_ANSWERS,
        ROOT_AGAIN,
        PAYMENTS_CUT_SHOWN,
        ROOT_DONE,
    ]
    sent = {turn: request.message for turn, request in derivation.requests.items()}
    assert CARRIED in sent[BEHAVIOR_ROOT]
    assert (
        "- from `Bookshop/Payments` to `Bookshop/Billing`: `Billing::InvoicePort` needs "
        "`in item settled : Billing::SettledAmount;`, for `Payments::ChargeOrder`"
    ) in sent[BEHAVIOR_ROOT]
    assert sent[BILLING_ANSWERS].startswith(
        "A request for your own file, from `Bookshop/Payments`: `Billing::InvoicePort` needs "
        "`in item settled : Billing::SettledAmount;`"
    )
    assert (
        "MAGE ran these pieces again to carry requests through them: Billing." in (sent[ROOT_AGAIN])
    )
    assert "The pieces you named" not in sent[ROOT_AGAIN]  # the root named none
    assert sent[PAYMENTS_CUT_SHOWN].startswith(
        "Your request is answered: `Bookshop/Billing` has had its piece of work for "
        "`Billing::InvoicePort`"
    )


async def test_a_request_for_a_definition_of_the_systems_file_is_answered_by_the_root(
    tmp_path: Path,
) -> None:
    """`mtk-r1u.66`: the path the refusal names ends when the definition is the system's: the
    root's turn is given the request as its own, and Payments runs again with the answer."""
    derivation = await requests_world(tmp_path)
    head = "package Bookshop {\n"
    port = "    port def ProviderPort {\n        doc /* The card provider's side. */\n"
    derivation.script(
        ROOT_CONNECT,
        making(
            lambda r: edited(r, "Bookshop.sysml", (head, f"{head}{port}    }}\n\n")),
            result=CONNECTED,
        ),
    )
    asked: dict[str, JsonValue] = {
        "element": "Bookshop::ProviderPort",
        "direction": "out",
        "item": "result",
        "item_type": "Bookshop::Result",
        "asked_by": "Payments::ChargeOrder",
    }
    derivation.script(PAYMENTS_ASKS, asking(PAYMENTS_FILE, CHARGE_ORDER, asked))
    derivation.script(
        BEHAVIOR_ROOT,
        making(
            lambda r: edited(
                r,
                "Bookshop.sysml",
                (port, f"    item def Result;\n\n{port}        out item result : Result;\n"),
            ),
            result={"summary": "Added the item.", "again": []},
        ),
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    answered = f"{PAYMENTS_BEHAVIOR}.1"
    assert after_the_roots_first_turn(derivation) == [
        BEHAVIOR_ROOT,
        answered,
        f"{BEHAVIOR_ROOT}#again1",
    ]
    sent = {turn: request.message for turn, request in derivation.requests.items()}
    assert sent[BEHAVIOR_ROOT].startswith(
        "A request for your own file, from `Bookshop/Payments`: `Bookshop::ProviderPort` needs "
        "`out item result : Bookshop::Result;`"
    )
    assert sent[answered].startswith(
        "Your request is answered: `Bookshop` has had its piece of work for "
        "`Bookshop::ProviderPort`"
    )


async def test_only_a_turn_whose_result_asks_has_a_requests_task(tmp_path: Path) -> None:
    derivation = await beside_world(tmp_path)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    asked = [key for key in derivation.tasks_run if key.endswith("/requests")]
    assert asked == [f"{PAYMENTS_ASKS}/requests"]


async def test_a_request_across_two_branches_passes_through_the_askers_parent_both_ways(
    tmp_path: Path,
) -> None:
    derivation = await across_world(tmp_path)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert after_the_roots_first_turn(derivation) == [
        BEHAVIOR_ROOT,
        BILLING_ANSWERS,
        ROOT_AGAIN,
        PAYMENTS_CUT_SHOWN,
        GATEWAY_ANSWERED,
        PAYMENTS_DONE,
        ROOT_DONE,
    ]
    sent = {turn: request.message for turn, request in derivation.requests.items()}
    up = "- from `Bookshop/Payments/Gateway` to `Bookshop/Billing`: `Billing::InvoicePort`"
    assert CARRIED in sent[PAYMENTS_ASKS]
    assert up in sent[PAYMENTS_ASKS]
    assert up in sent[BEHAVIOR_ROOT]
    down = "- the answer from `Bookshop/Billing` back to `Bookshop/Payments/Gateway`: "
    assert CARRIED in sent[PAYMENTS_CUT_SHOWN]
    assert down in sent[PAYMENTS_CUT_SHOWN]
    assert sent[GATEWAY_ANSWERED].startswith("Your request is answered: `Bookshop/Billing`")
    assert "for `Gateway::HandleCharge`" in sent[GATEWAY_ANSWERED]
    assert (
        "MAGE ran these pieces again to carry requests through them: Gateway."
        in (sent[PAYMENTS_DONE])
    )


async def test_a_request_a_piece_makes_when_run_again_goes_up_once(tmp_path: Path) -> None:
    derivation = await across_world(tmp_path)
    receipt: JsonValue = {**SETTLED_FOR_GATEWAY, "item": "receipt", "item_type": "Billing::Receipt"}
    derivation.script(
        GATEWAY_ANSWERED,
        making(result={"summary": "Asked again.", "again": [], "requests": [receipt]}),
    )
    derivation.script(f"{BILLING_BEHAVIOR}.3", adding_the_item("receipt", "Receipt"))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert after_the_roots_first_turn(derivation)[-8:] == [
        PAYMENTS_DONE,
        ROOT_DONE,
        f"{BILLING_BEHAVIOR}.3",
        f"{BEHAVIOR_ROOT}#again3",
        f"{PAYMENTS_BEHAVIOR}.4",
        f"{GATEWAY_BEHAVIOR}.4.1",
        f"{PAYMENTS_BEHAVIOR}.4#again1",
        f"{BEHAVIOR_ROOT}#again4",
    ]
    asked_again = derivation.requests[f"{BILLING_BEHAVIOR}.3"].message
    assert asked_again.count("A request for your own file") == 1
    assert "`in item receipt : Billing::Receipt;`" in asked_again


async def test_a_part_run_again_does_not_carry_its_pieces_first_requests_again(
    tmp_path: Path,
) -> None:
    derivation = await across_world(tmp_path)  # Payments runs again; Gateway's first round asked

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert [turn for turn in derivation.turns if turn.startswith(BILLING_BEHAVIOR)] == [
        f"{BILLING_BEHAVIOR}.0",
        BILLING_ANSWERS,
    ]
    assert derivation.tasks_run.count(f"{GATEWAY_ASKS}/requests") == 1


async def test_a_declined_request_goes_back_to_its_asker_with_the_owners_reason(
    tmp_path: Path,
) -> None:
    derivation = await beside_world(tmp_path)
    declined: JsonValue = {
        "element": "Billing::InvoicePort",
        "item": "settled",
        "reason": NOT_SETTLED,
    }
    derivation.script(
        BILLING_ANSWERS,
        making(result={"summary": "Declined.", "again": [], "declined": [declined]}),
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert after_the_roots_first_turn(derivation) == [
        BEHAVIOR_ROOT,
        BILLING_ANSWERS,
        ROOT_AGAIN,
        PAYMENTS_CUT_SHOWN,
        ROOT_DONE,
    ]
    assert f"{BILLING_ANSWERS}#verify1" not in derivation.turns  # a reason is an answer
    told = derivation.requests[PAYMENTS_CUT_SHOWN].message
    assert told.startswith("Your request is declined: `Bookshop/Billing` did not add")
    assert f"The reason it gave: {NOT_SETTLED}" in told


async def test_an_owner_is_sent_back_once_for_an_answer_it_did_not_write_then_passes(
    tmp_path: Path,
) -> None:
    derivation = await beside_world(tmp_path)
    derivation.script(BILLING_ANSWERS, making(result={"summary": "Looked.", "again": []}))
    derivation.script(f"{BILLING_ANSWERS}#verify1", adding_the_item("settled", "SettledAmount"))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert [turn for turn in derivation.turns if turn.startswith(f"{BILLING_BEHAVIOR}.1")] == [
        BILLING_ANSWERS,
        f"{BILLING_ANSWERS}#verify1",
    ]
    message = sent_back(derivation.requests[f"{BILLING_ANSWERS}#verify1"].message)
    assert message.startswith("MAGE found these in your work: fix each, then call `submit` again.")
    assert (
        "`Billing::InvoicePort` still lacks `in item settled : Billing::SettledAmount;`" in message
    )
    assert "decline the request in `declined` with a reason" in message
    assert derivation.models.merges_of(BILLING_ANSWERS) == [True]
    assert PAYMENTS_CUT_SHOWN in derivation.turns  # the asker was told only after the owner passed


async def test_a_run_killed_after_a_request_was_read_carries_it_the_same_way_once_restarted(
    tmp_path: Path,
) -> None:
    derivation = await beside_world(tmp_path)
    await derivation.run_until(BILLING_ANSWERS)  # Payments' request read, and carried to Billing

    await derivation.jobs.restart(derivation.run_id)
    derivation.agents.release(BILLING_ANSWERS)
    run = await derivation.wait()

    assert run.status is RunStatus.SUCCEEDED
    assert list(dict.fromkeys(after_the_roots_first_turn(derivation))) == [
        BEHAVIOR_ROOT,
        BILLING_ANSWERS,  # cut off inside the agent, so asked again
        ROOT_AGAIN,
        PAYMENTS_CUT_SHOWN,
        ROOT_DONE,
    ]
    assert derivation.tasks_run.count(f"{PAYMENTS_ASKS}/requests") == 1
    assert derivation.requests[BILLING_ANSWERS].message.startswith("A request for your own file")


async def test_a_request_for_an_element_no_parts_file_declares_is_sent_back_not_failed(
    tmp_path: Path,
) -> None:
    # `asked_in` would end the run as `derive-result-invalid`; the rules refuse it first
    derivation = await requests_world(tmp_path)
    nowhere: JsonValue = {**SETTLED, "element": "Billing::Nowhere"}
    derivation.script(PAYMENTS_ASKS, asking(PAYMENTS_FILE, CHARGE_ORDER, nowhere))
    derivation.script(
        f"{PAYMENTS_ASKS}#verify1",
        making(result={"summary": "Took it out.", "again": [], "requests": []}),
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    message = sent_back(derivation.requests[f"{PAYMENTS_ASKS}#verify1"].message)
    assert message.startswith("Your work ended, and MAGE cannot keep the result you gave: ")
    assert "`Billing::Nowhere`, which no part's file declares" in message
    assert "name the port definition of another part's file that lacks the item" in message


async def test_a_result_with_requests_whose_model_does_not_read_is_told_what_does_not_read(
    tmp_path: Path,
) -> None:
    """`mtk-r1u.66`: the reading problems are the answer, as for a result that asks nothing; the
    requests are held once the model reads."""
    derivation = await requests_world(tmp_path)
    asks = asking(PAYMENTS_FILE, CHARGE_ORDER, SETTLED)

    def asking_over_an_unreadable_model(request: TurnRequest) -> ScriptedTurn:
        scripted = asks(request)
        ((path, text),) = scripted.attempts[0]
        broken = text.replace(PAYMENTS_REALIZATION, PAYMENTS_REALIZATION + BROKEN, 1)
        assert broken != text
        return replace(scripted, attempts=(((path, broken),),))

    derivation.script(PAYMENTS_ASKS, asking_over_an_unreadable_model)
    derivation.script(
        f"{PAYMENTS_ASKS}#verify1",
        making(
            lambda r: edited(r, PAYMENTS_FILE, (BROKEN, "")),
            result={"summary": "Read again.", "again": [], "requests": [SETTLED]},
        ),
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    message = sent_back(derivation.requests[f"{PAYMENTS_ASKS}#verify1"].message)
    assert message.startswith(GATED)
    assert "invalid Bookshop/Payments.sysml:" in message
    assert "could not read the model" not in message
    assert BILLING_ANSWERS in derivation.turns  # the request, once the model reads, is carried


async def test_a_request_for_the_askers_own_file_is_sent_back_to_the_asker_before_it_merges(
    tmp_path: Path,
) -> None:
    derivation = await requests_world(tmp_path)
    own_file: JsonValue = {**SETTLED, "element": "Payments::PaymentPort"}
    derivation.script(PAYMENTS_ASKS, asking(PAYMENTS_FILE, CHARGE_ORDER, own_file))
    derivation.script(
        f"{PAYMENTS_ASKS}#verify1",
        making(result={"summary": "Changed it myself.", "again": [], "requests": []}),
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    payments = [turn for turn in derivation.turns if turn.startswith(PAYMENTS_BEHAVIOR)]
    assert payments == [PAYMENTS_ASKS, f"{PAYMENTS_ASKS}#verify1"]  # no `#again` turn follows
    message = sent_back(derivation.requests[f"{PAYMENTS_ASKS}#verify1"].message)
    assert message.startswith("MAGE found these in your work: fix each, then call `submit` again.")
    assert "change it yourself: it is in your own file" in message
    assert "take the request out of `requests`" in message
    assert derivation.models.merges_of(PAYMENTS_ASKS) == [True]
    assert after_the_roots_first_turn(derivation) == [BEHAVIOR_ROOT]  # nothing reaches the root


async def test_the_gate_of_a_turn_is_handed_the_requests_that_are_its_own(tmp_path: Path) -> None:
    # for the refusals of the round (`ScaffoldInput.own_requests`)
    derivation = await requests_world(tmp_path, kind=KeptTasks)
    assert isinstance(derivation, KeptTasks)
    derivation.script(PAYMENTS_ASKS, asking(PAYMENTS_FILE, CHARGE_ORDER, SETTLED))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    gates = {
        turn: derivation.handed[f"{turn}/verify.0"]
        for turn in (BILLING_ANSWERS, PAYMENTS_CUT_SHOWN, BEHAVIOR_ROOT)
    }
    assert all(isinstance(gate, partial) for gate in gates.values())
    handed = {
        turn: cast(partial[object], gate).keywords["own_requests"] for turn, gate in gates.items()
    }
    asked = {
        **SETTLED,
        "asker": "Bookshop/Payments",
        "owner": "Bookshop/Billing",
        "answered": False,
        "declined": "",
    }
    assert handed[BILLING_ANSWERS] == ({**asked},)
    assert handed[PAYMENTS_CUT_SHOWN] == ({**asked, "answered": True},)
    assert handed[BEHAVIOR_ROOT] == ()  # it only carries the request through


async def test_a_refusal_of_the_gate_is_given_the_requests_that_are_its_own(
    tmp_path: Path,
) -> None:
    seen: list[ScaffoldInput] = []
    behavior = STAGES["behavior"]
    assert behavior.after is not None
    stages = {
        **STAGES,
        "behavior": replace(
            behavior, after=replace(behavior.after, refusals=(recording_refusal(seen),))
        ),
    }
    derivation = Derivation(
        tmp_path,
        recipe=REQUESTS_RECIPE,
        stages=stages,
        relations=(CALLS_GATEWAY,),
        uses=BILLING_USES_PAYMENTS,
    )
    await derivation.start()
    with_ports(derivation)
    derivation.script(PAYMENTS_CONNECT, making(ties_checkout_to_gateway))
    derivation.script(PAYMENTS_ASKS, asking(PAYMENTS_FILE, CHARGE_ORDER, SETTLED))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    billing = [given for given in seen if given.part.path == "Bookshop/Billing"]
    owned = [given.own_requests for given in billing if given.own_requests]
    assert owned  # Billing's turn for the request, in its gate
    assert owned[0][0]["element"] == "Billing::InvoicePort"
    assert owned[0][0]["asker"] == "Bookshop/Payments"


# What earlier passes published is kept (a turn with `keeps`)

BILLING_DOC = "        doc /* Bills each order. */\n"
BILLING_REWORDED = "        doc /* Bills each order, and refunds it. */\n"


def rewording_billing_back_then_not(request: TurnRequest) -> ScriptedTurn:
    """A turn that gives Billing its first doc again, then, its checks not clean, leaves the doc
    as it found it."""
    text = (request.checkout / BILLING_FILE).read_text(encoding="utf-8")
    assert BILLING_REWORDED in text
    reworded = text.replace(BILLING_REWORDED, BILLING_DOC, 1)
    return ScriptedTurn(
        attempts=(((BILLING_FILE, reworded),), ((BILLING_FILE, text),)),
        result=satisfied({"summary": "Done.", "again": []}),
    )


async def test_a_behavior_turns_checks_hold_what_was_published_and_a_structure_turns_do_not(
    tmp_path: Path,
) -> None:
    derivation = Derivation(tmp_path, recipe=RECIPE)
    await derivation.start()
    derivation.script(
        BILLING_CUT,
        making(lambda r: edited(r, BILLING_FILE, (BILLING_DOC, BILLING_REWORDED)), result=WHOLE),
    )
    derivation.script(f"{BILLING_BEHAVIOR}.0", rewording_billing_back_then_not)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    # the structure pass changes what the system pass published, and is not held to it
    assert derivation.agents.checked_by[BILLING_CUT] == ["0 problems"]
    reworded, restored = derivation.agents.checked_by[f"{BILLING_BEHAVIOR}.0"]
    assert reworded.startswith("published-changed Billing::Billing: ")
    assert restored == "0 problems"


async def test_the_grader_of_a_turn_that_keeps_what_was_published_is_told_what_is_fixed(
    tmp_path: Path,
) -> None:
    derivation = Derivation(tmp_path, recipe=RECIPE)
    await derivation.start()
    derivation.agents.grades = True
    derivation.script(
        BILLING_CUT,
        making(lambda r: edited(r, BILLING_FILE, (BILLING_DOC, BILLING_REWORDED)), result=WHOLE),
    )
    derivation.script(f"{BILLING_BEHAVIOR}.0", rewording_billing_back_then_not)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    graded = derivation.agents.graded_by[f"{BILLING_BEHAVIOR}.0"][-1]
    assert f"{GRADING_CAN_CHANGE_TITLE}\nThe agent may write: `/{BILLING_FILE}`.\n" in graded
    assert (
        "What the run's last published version holds is fixed for this piece of work: the "
        "agent may add "
        "beside it, and the exact checks refuse any change to it (`published-changed`). The files "
        f"the agent may write that hold it: `/{BILLING_FILE}`."
    ) in graded
    # a structure turn may change what the system pass published: nothing is fixed for it
    (cut,) = derivation.agents.graded_by[BILLING_CUT]
    assert GRADING_CAN_CHANGE_TITLE in cut
    assert "is fixed for this piece of work" not in cut


async def test_the_grader_is_told_whether_the_turn_is_the_systems(tmp_path: Path) -> None:
    # a part's turn below the system is never graded for the system's ports or their callers:
    # those are the system's turn's (the real runs of 2026-11-30, PetClinic's OwnerCare)
    derivation = Derivation(tmp_path, recipe=RECIPE)
    await derivation.start()
    derivation.agents.grades = True

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    billing = derivation.agents.graded_by[f"{BILLING_BEHAVIOR}.0"][-1]
    root = derivation.agents.graded_by[BEHAVIOR_ROOT][-1]
    assert GRADING_BELOW_THE_SYSTEM in billing
    assert GRADING_THE_SYSTEM not in billing
    assert GRADING_THE_SYSTEM in root
    assert GRADING_BELOW_THE_SYSTEM not in root


# A computed pass: no agent, a task that writes what its stages compute (spec section 5)

VIEWS_FILE = "Bookshop/Views.sysml"
VIEWS = "package BookshopViews { }\n"
type Compute = Callable[
    [ModelFacts, Sequence[SysmlDocument], SpecInputs | None], Sequence[SysmlDocument]
]


def writing(*documents: SysmlDocument) -> Compute:
    return lambda facts, model, specs: documents


def computed_stage(name: str, compute: Compute) -> Stage:
    return Stage(name, frozenset(), frozenset({name}), before=None, after=None, compute=compute)


async def computed_world(folder: Path, *stages: Stage) -> Derivation:
    """The system pass, then a pass `views` at the root of the computed `stages`."""
    recipe = Recipe(
        (RECIPE.passes[0], Pass("views", tuple(stage.name for stage in stages), "root"))
    )
    derivation = Derivation(
        folder, stages={**STAGES, **{stage.name: stage for stage in stages}}, recipe=recipe
    )
    await derivation.start()
    return derivation


async def test_an_agent_pass_and_a_computed_pass_publish_a_version_each(tmp_path: Path) -> None:
    views = computed_stage("views", writing(SysmlDocument(VIEWS_FILE, VIEWS)))
    derivation = await computed_world(tmp_path, views)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert [(step.name, step.status) for step in run.steps] == [
        ("system", "succeeded"),
        ("views", "succeeded"),
    ]
    assert await derivation.published() == ["version-1", "version-2"]
    latest = await derivation.models.current(REPO)
    assert latest is not None
    assert latest.version.pass_name == "views"
    assert "package BookshopViews {" in await published_text(derivation, VIEWS_FILE)  # with ids
    assert "Compute the views pass" in derivation.models.written


async def test_a_computed_pass_runs_no_agent_turn_and_no_part(tmp_path: Path) -> None:
    views = computed_stage("views", writing(SysmlDocument(VIEWS_FILE, VIEWS)))
    derivation = await computed_world(tmp_path, views)

    await derivation.run()

    assert [turn for turn in derivation.agents.entered if turn.startswith("views/")] == []
    children = await derivation.jobs.child_states(derivation.run_id)
    assert [child for child in children if child.startswith(f"{RUN}/views/")] == []
    assert [key for key in derivation.tasks_run if key.startswith("views/")] == [
        "views/compute",
        "views/checks.0",
        "views/ids",
        "views/publish",
    ]


async def test_each_computed_stage_sees_what_the_one_before_wrote(tmp_path: Path) -> None:
    seen: list[tuple[frozenset[str], frozenset[str]]] = []

    def after_views(
        facts: ModelFacts, model: Sequence[SysmlDocument], specs: SpecInputs | None
    ) -> Sequence[SysmlDocument]:
        names = frozenset(element.qualified_name for element in facts.elements)
        seen.append((frozenset(document.path for document in model), names))
        return ()

    derivation = await computed_world(
        tmp_path,
        computed_stage("views", writing(SysmlDocument(VIEWS_FILE, VIEWS))),
        computed_stage("more", after_views),
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    ((paths, names),) = seen
    assert VIEWS_FILE in paths
    assert "BookshopViews" in names


@pytest.mark.parametrize(
    ("document", "code"),
    [
        (SysmlDocument(VIEWS_FILE, "package BookshopViews {\n"), "invalid"),  # facts unreadable
        (SysmlDocument("Shelves.sysml", "package Shelves { }\n"), "file-misplaced"),
    ],
)
async def test_a_computed_document_with_a_problem_fails_the_run_and_publishes_nothing_for_its_pass(
    tmp_path: Path, document: SysmlDocument, code: str
) -> None:
    derivation = await computed_world(tmp_path, computed_stage("views", writing(document)))

    run = await derivation.run()

    assert run.status is RunStatus.FAILED
    assert run.error is not None
    assert run.error.type == "derive-computed-invalid"
    assert f"{code} " in run.error.detail
    assert await derivation.published() == ["version-1"]
    draft = await derivation.models.documents(REPO, RUN)
    assert document in draft  # the draft stays


async def test_a_computed_stage_after_one_that_left_the_model_unreadable_is_not_run(
    tmp_path: Path,
) -> None:
    after: list[Sequence[SysmlDocument]] = []
    broken = SysmlDocument(VIEWS_FILE, "package BookshopViews {\n")

    def later(
        facts: ModelFacts, model: Sequence[SysmlDocument], specs: SpecInputs | None
    ) -> Sequence[SysmlDocument]:
        after.append(model)
        return ()

    derivation = await computed_world(
        tmp_path, computed_stage("views", writing(broken)), computed_stage("more", later)
    )

    run = await derivation.run()

    assert run.error is not None
    assert run.error.type == "derive-computed-invalid"
    assert "invalid " in run.error.detail
    assert after == []
    assert broken in await derivation.models.documents(REPO, RUN)  # what it computed is written


async def test_a_run_killed_after_its_compute_task_writes_and_publishes_once(
    tmp_path: Path,
) -> None:
    views = computed_stage("views", writing(SysmlDocument(VIEWS_FILE, VIEWS)))
    derivation = await computed_world(tmp_path, views)
    derivation.models.held_publish = "views"
    await derivation.submit()
    async with asyncio.timeout(10):
        await derivation.models.publishing.wait()

    await derivation.jobs.restart(derivation.run_id)
    run = await derivation.wait()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.tasks_run.count("views/compute") == 1
    assert derivation.models.written.count("Compute the views pass") == 1
    assert await derivation.published() == ["version-1", "version-2"]


async def test_exact_checks_leave_frozen_test_files_out_of_coverage(tmp_path: Path) -> None:
    derivation = Derivation(tmp_path)
    test_files = frozenset({"tests/test_billing.py", "services/payments/test_api.py"})
    derivation.files.kept = KEPT | test_files
    derivation.files.code = CODE | test_files
    derivation.files.tests = test_files
    derivation.script(
        "system/Bookshop/system.before.1",
        lambda _: ScriptedTurn(
            result=TurnResult("failed", None, "unexpected redo", Usage(prompts=1))
        ),
    )
    await derivation.start()

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.agents.checked_by["system/@root/system.before.0"] == ["0 problems"]
    assert derivation.agents.checked_by["structure/Bookshop/Payments/structure.before.0"] == [
        "0 problems"
    ]


# The rules and the evidence of step 5, through the runner (requirements and views design, 4.2
# to 4.5). No stage of step 5 exists yet: a made-up stage `probe` stands for one.

BILLING_TEST = "tests/test_billing.py"
SEED_TEST = "tests/test_seed.py"  # it reaches no part
TESTS_BILLING = RelationExample(
    BILLING_TEST, "test_issue_invoice()", "calls", "services/billing.py", "issue_invoice()"
)
GATEWAY_TEST = "tests/test_gateway.py"  # Payments holds its code too, through Gateway
TESTS_GATEWAY = RelationExample(
    GATEWAY_TEST, "test_charge()", "calls", "services/payments/gateway.py", "charge()"
)
BILLING_PROBE = "probe/Bookshop/Billing/probe.after.0"
PAYMENTS_PROBE = "probe/Bookshop/Payments/probe.after.0"
GATEWAY_PROBE = "probe/Bookshop/Payments/Gateway/probe.after.0"
ROOT_PROBE = "probe/Bookshop/probe.after.0"
VERIFICATION_FILE = "Bookshop/BillingVerification.sysml"
REQUIREMENTS_FILE = "Bookshop/Requirements.sysml"
README_TEXT = "# The bookshop\n\nAn order is\n  charged once.\n"
BILLING_TEST_TEXT = (
    "def test_issue_invoice() -> None:\n"
    '    invoice = issue_invoice("ord-1")\n'
    "    assert invoice.number\n"
)
BILLING_CASE = """\
package BillingVerification {
    verification def InvoiceIsIssued {
        doc /* An invoice is issued for each order. */
        @Mage::Realization { path = "tests/test_billing.py"; }
        @Mage::Source { path = "tests/test_billing.py"; quote = "assert invoice.number"; }
        subject billing : Billing::Billing;
    }
}
"""
CASE_OF_PAYMENTS = BILLING_CASE.replace(
    "billing : Billing::Billing", "payments : Payments::Payments"
)


def requirements(*cited: tuple[str, str, str]) -> str:
    """`Bookshop/Requirements.sysml` with one requirement definition for each `(name, path,
    quote)`, and its one usage beside it (`requirement-usage-missing`)."""
    defined = "".join(
        f"    requirement def {name} {{\n"
        "        doc /* The system shall charge an order once. */\n"
        f'        @Mage::Source {{ path = "{path}"; quote = "{quote}"; }}\n'
        "    }\n"
        f"    requirement {name[:1].lower()}{name[1:]} : {name};\n"
        for name, path, quote in cited
    )
    return f"package BookshopRequirements {{\n{defined}}}\n"


class Probed(BaseModel):
    summary: str


def probe_stage(
    evidence: tuple[EvidenceKind, ...],
    gives: frozenset[str],
    runs_when: RunsWhen = "always",
    scaffolds: tuple[Scaffold, ...] = (),
    prepare: tuple[Scaffold, ...] = (),
    *,
    root_only: bool = False,
) -> Stage:
    def writable(part: PartRef) -> tuple[str, ...]:
        if root_only:
            return (f"/{part.path}/Requirements.sysml",)
        return (f"/{part.path}Verification.sysml", f"/{part.path}/*.sysml")

    turn = StageTurn(
        instructions="Probe the part.",
        rubric="Probe it well.",
        result_type=Probed,
        writable=writable,
        message=lambda part, facts, instruction: f"Probe {part.path}.\n{GIVEN}\n{facts.evidence}",
        evidence=evidence,
        reads=reads_for(evidence),
        runs_when=runs_when,
        scaffolds=scaffolds,
        prepare=prepare,
    )
    return Stage("probe", frozenset({"structure"}), gives, before=None, after=turn)


async def probe_world(
    folder: Path,
    *,
    evidence: tuple[EvidenceKind, ...] = (),
    gives: frozenset[str] = frozenset(),
    system: Turn = system_turn,
    runs_when: RunsWhen = "always",
    behavior: bool = False,
    scaffolds: tuple[Scaffold, ...] = (),
    prepare: tuple[Scaffold, ...] = (),
    scope: Literal["root", "every part"] = "every part",
) -> Derivation:
    """The toy's shape with Billing's test file, Gateway's, one that reaches no part, and a
    README, then a pass `probe` over every part, all at once, whose stage gives `gives` and
    whose turns, given `evidence`, run when `runs_when` says and with `scaffolds`, write nothing
    unless scripted."""
    probe = Pass(
        "probe",
        ("probe",),
        scope,
        order="all at once",
        share_conversation=False,
    )
    derivation = Derivation(
        folder,
        stages={
            **STAGES,
            "probe": probe_stage(
                evidence, gives, runs_when, scaffolds, prepare, root_only=scope == "root"
            ),
        },
        recipe=Recipe(
            (*STRUCTURE_RECIPE.passes, *((RECIPE.passes[2],) if behavior else ()), probe)
        ),
        relations=(TESTS_BILLING, TESTS_GATEWAY),
    )
    tests = frozenset({BILLING_TEST, GATEWAY_TEST, SEED_TEST})
    derivation.files.kept = KEPT | tests
    derivation.files.code = CODE | tests
    derivation.files.tests = tests
    derivation.files.graph = CodeGraph(
        (
            GraphNode(
                "billing_test_file",
                "test_billing.py",
                "file",
                "python",
                BILLING_TEST,
                1,
                observations=(NodeObservation(3, "assert", "assert invoice.number"),),
            ),
        ),
        (),
    )
    derivation.disk.write(str(folder / "repo" / "README.md"), README_TEXT.encode())
    derivation.disk.write(str(folder / "repo" / BILLING_TEST), BILLING_TEST_TEXT.encode())
    derivation.script(SYSTEM_TURN, system)
    await derivation.start()
    return derivation


REASON = "It checks nothing the model states."


async def test_a_part_with_test_files_of_its_own_starts_in_its_verification_package(
    tmp_path: Path,
) -> None:
    derivation = await probe_world(
        tmp_path, evidence=("tests",), prepare=(real_verification_package,)
    )
    held: dict[str, dict[str, str]] = {}

    def reads_its_checkout(turn: str) -> Turn:
        def read(request: TurnRequest) -> ScriptedTurn:
            held[turn] = {
                path: (request.checkout / path).read_text(encoding="utf-8")
                for path in (
                    "Bookshop/BillingVerification.sysml",
                    "Bookshop/PaymentsVerification.sysml",
                    "Bookshop/BookshopVerification.sysml",
                )
                if (request.checkout / path).exists()
            }
            return ScriptedTurn(result=satisfied({"summary": "Looked."}))

        return read

    for turn in (BILLING_PROBE, PAYMENTS_PROBE, ROOT_PROBE):
        derivation.script(turn, reads_its_checkout(turn))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    billing = "Bookshop/BillingVerification.sysml"
    assert held[BILLING_PROBE][billing] == "package BillingVerification;\n"
    assert "Bookshop/PaymentsVerification.sysml" not in held[PAYMENTS_PROBE]  # it owns no test
    assert held[ROOT_PROBE]["Bookshop/BookshopVerification.sysml"] == (
        "package BookshopVerification;\n"
    )


def system_turn_stating_the_other_tests(request: TurnRequest) -> ScriptedTurn:
    """The system turn, and a statement for each test file but Billing's, so that a pass that
    holds the verification duty asks no case of them."""
    statements = (
        "package OtherVerification {\n"
        + "".join(
            f'    @Mage::NotVerifying {{ path = "{path}"; reason = "{REASON}"; }}\n'
            for path in (GATEWAY_TEST, SEED_TEST)
        )
        + "}\n"
    )
    turn = system_turn(request)
    return ScriptedTurn(
        attempts=((*turn.attempts[0], ("Bookshop/OtherVerification.sysml", statements)),),
        result=turn.result,
    )


def attempting(*attempts: tuple[FileWrite, ...]) -> Turn:
    """A turn that makes each attempt in turn until its checks are clean, and ends satisfied."""
    return lambda request: ScriptedTurn(attempts=attempts, result=satisfied({"summary": "Done."}))


async def test_the_duties_a_pass_holds_are_what_its_stages_and_those_before_it_give(
    tmp_path: Path,
) -> None:
    derivation = await probe_world(tmp_path, gives=frozenset({"verification"}))
    derivation.script(BILLING_PROBE, stop_here)

    run = await derivation.run()

    assert run.error is not None
    assert run.error.type == "derive-stopped"
    (checked,) = derivation.agents.checked_by[BILLING_PROBE]
    assert f"test-untied {BILLING_TEST}: " in checked
    assert SEED_TEST not in checked  # the root's, since it reaches no part
    # the structure pass, before the duty, held no test file to a case
    assert derivation.agents.checked_by["structure/Bookshop/Billing/structure.before.0"] == [
        "0 problems"
    ]


async def test_a_verification_case_is_held_to_its_test_files_relations_in_the_graph(
    tmp_path: Path,
) -> None:
    derivation = await probe_world(
        tmp_path, gives=frozenset({"verification"}), system=system_turn_stating_the_other_tests
    )
    derivation.script(
        BILLING_PROBE,
        attempting(((VERIFICATION_FILE, CASE_OF_PAYMENTS),), ((VERIFICATION_FILE, BILLING_CASE),)),
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    unbacked, backed = derivation.agents.checked_by[BILLING_PROBE]
    assert (
        "verification-unbacked BillingVerification::InvoiceIsIssued: The code graph has no "
        f"relation between {BILLING_TEST}"
    ) in unbacked
    # Payments is no subject a case of Billing may have, and the test reaches Billing
    assert "subject-not-reached-most BillingVerification::InvoiceIsIssued: " in unbacked
    assert backed == "0 problems"


async def test_a_case_is_held_to_a_line_its_test_file_observes_on(tmp_path: Path) -> None:
    derivation = await probe_world(
        tmp_path, gives=frozenset({"verification"}), system=system_turn_stating_the_other_tests
    )
    named = BILLING_CASE.replace('quote = "assert invoice.number"', 'quote = "test_issue_invoice"')
    derivation.script(
        BILLING_PROBE,
        attempting(((VERIFICATION_FILE, named),), ((VERIFICATION_FILE, BILLING_CASE),)),
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    unobserved, observed = derivation.agents.checked_by[BILLING_PROBE]
    assert unobserved.startswith("quote-unobserved BillingVerification::InvoiceIsIssued: ")
    assert "line 3: `assert invoice.number`" in unobserved
    assert observed == "0 problems"
    assert BILLING_TEST in derivation.reader.read


async def test_the_reach_of_test_files_is_not_read_without_a_case_or_the_duty(
    tmp_path: Path,
) -> None:
    derivation = await probe_world(tmp_path)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    tests = {BILLING_TEST, GATEWAY_TEST, SEED_TEST}
    assert [inside for inside in derivation.files.crossed if inside & tests] == []


async def test_a_quote_is_held_to_the_text_of_the_kept_file_it_cites(tmp_path: Path) -> None:
    derivation = await probe_world(tmp_path, gives=frozenset({"requirements"}), scope="root")
    wrong = requirements(("ChargedOnce", "README.md", "An order is charged twice."))
    right = requirements(("ChargedOnce", "README.md", "An order is charged once."))
    derivation.script(
        ROOT_PROBE, attempting(((REQUIREMENTS_FILE, wrong),), ((REQUIREMENTS_FILE, right),))
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    not_found, found = derivation.agents.checked_by[ROOT_PROBE]
    assert not_found.startswith("quote-not-found BookshopRequirements::ChargedOnce: ")
    assert found == "0 problems"
    assert set(derivation.reader.read) == {"README.md"}


async def test_a_requirement_left_without_its_usage_for_code_is_no_problem_of_the_agents_check(
    tmp_path: Path,
) -> None:
    """Bug `mtk-p6m.112`: the agent's own checks see the usage the requirements turn's scaffold
    will write, so `requirement-usage-missing` is not shown for a definition code can complete."""
    derivation = await probe_world(
        tmp_path, gives=frozenset({"requirements"}), scaffolds=(requirement_usages,), scope="root"
    )
    cited = requirements(("ChargedOnce", "README.md", "An order is charged once."))
    usage = "    requirement chargedOnce : ChargedOnce;\n"
    assert usage in cited
    derivation.script(ROOT_PROBE, attempting(((REQUIREMENTS_FILE, cited.replace(usage, "")),)))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.agents.checked_by[ROOT_PROBE] == ["0 problems"]
    assert f"{ROOT_PROBE}#verify1" not in derivation.turns
    published = await published_text(derivation, REQUIREMENTS_FILE)
    assert "requirement chargedOnce : ChargedOnce" in published


async def test_only_a_kept_cited_file_is_read_and_one_that_cannot_be_read_gives_no_text(
    tmp_path: Path,
) -> None:
    derivation = await probe_world(tmp_path)
    derivation.files.kept = derivation.files.kept | {"docs/gone.md"}  # kept, and not on the disk
    cited = requirements(("Secret", ".env", "PAYMENT_KEY"), ("Gone", "docs/gone.md", "Gone."))
    derivation.script(ROOT_PROBE, writing_then_stopping(written(REQUIREMENTS_FILE, cited)))

    run = await derivation.run()

    assert run.status is RunStatus.FAILED
    assert run.error is not None
    assert run.error.type == "source-unavailable"
    assert derivation.reader.read == ["docs/gone.md"]  # never `.env`, which the walk did not keep


BILLING_TESTED = (
    f"`{BILLING_TEST}`:\n- It uses your part: 1 relation (1 calls)\n"
    f"  - {BILLING_TEST} test_issue_invoice() calls services/billing.py issue_invoice()"
)
BILLING_OBSERVED = (
    f"What `{BILLING_TEST}` observes, the only lines a claim of it may rest on:\n"
    "- outside every test:\n"  # this world's graph gives the test no line
    "  - line 3 (assert): `assert invoice.number`"
)


async def test_a_turn_given_the_observations_sees_every_test_file_that_can_be_read(
    tmp_path: Path,
) -> None:
    derivation = await probe_world(tmp_path, evidence=("observations",), scope="root")

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert given(derivation, ROOT_PROBE) == titled(
        [
            (
                OBSERVATIONS_TITLE,
                f"`{BILLING_TEST}`:\n- outside every test:\n"
                "  - line 3 (assert): `assert invoice.number`",
            )
        ]
    )


async def test_a_turn_given_the_tests_sees_its_parts_own_and_the_root_those_that_reach_no_part(
    tmp_path: Path,
) -> None:
    derivation = await probe_world(tmp_path, evidence=("tests",))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    # Each test file in the graph shows its observations (or that it observes nothing MAGE reads).
    assert given(derivation, BILLING_PROBE) == titled(
        [(TESTS_TITLE, f"{BILLING_TESTED}\n{BILLING_OBSERVED}")]
    )
    # the deeper part owns the test of its file; the part above it, holding nothing more that
    # the test reaches, is not listed as reached too
    assert given(derivation, GATEWAY_PROBE) == titled(
        [
            (
                TESTS_TITLE,
                f"`{GATEWAY_TEST}`:\n- It uses your part: 1 relation (1 calls)\n"
                f"  - {GATEWAY_TEST} test_charge() calls services/payments/gateway.py charge()\n"
                f"`{GATEWAY_TEST}` observes nothing MAGE reads (no assertion, mock verification "
                "or expected exception): a case of it rests on nothing, so state that it "
                "verifies nothing.",
            )
        ]
    )
    none_of_its_own = render_tests("Payments::Payments", [])
    assert given(derivation, PAYMENTS_PROBE) == titled([(TESTS_TITLE, none_of_its_own)])
    assert given(derivation, ROOT_PROBE) == titled(
        [
            (
                TESTS_TITLE,
                f"`{SEED_TEST}`: the code graph relates it to no code file, test files aside.\n"
                f"`{SEED_TEST}` observes nothing MAGE reads (no assertion, mock verification "
                "or expected exception): a case of it rests on nothing, so state that it "
                "verifies nothing.",
            )
        ]
    )


async def test_the_folders_the_boundary_and_the_pieces_leave_the_test_files_out(
    tmp_path: Path,
) -> None:
    """A test file is no part's duty to cover: the system and structure turns are shown no
    folder of tests and no test that uses their part, and only the `tests` kind shows them."""
    derivation = await probe_world(tmp_path)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    (system,) = derivation.agents.evidence_after[SYSTEM_TURN]  # once it wrote the system
    (boundary,) = derivation.agents.evidence[BILLING_CUT]
    assert boundary is not None
    assert FOLDERS_TITLE in system
    assert "tests" not in system  # no folder of tests, and no test in an example
    assert "The code graph has no relation between your part's code files." in system  # totals
    assert BOUNDARY_TITLE in boundary
    assert "tests" not in boundary  # Billing's test is not code in no part that uses Billing
    assert "no relation between your part's code and the rest of the code." in boundary


async def test_a_gate_of_a_repository_removed_meanwhile_ends_the_run_as_cancelled(
    tmp_path: Path,
) -> None:
    derivation = Derivation(tmp_path)
    await derivation.start()
    await derivation.run_until(SYSTEM_TURN)

    await derivation.repositories.remove(REPO)  # as the engine does, with its runs
    derivation.agents.release(SYSTEM_TURN)
    await derivation.jobs.wait(derivation.run_id, timeout_s=10)

    # its files, read where the checks run: the gate's, before the final checks
    assert f"{SYSTEM_TURN}/verify.0" in derivation.tasks_run
    assert f"{SYSTEM_TURN}/merge" not in derivation.tasks_run
    assert "system/publish" not in derivation.tasks_run
    assert await derivation.published() == []
    run = await derivation.runs.get(derivation.run_id)
    assert run is not None
    assert run.error is None  # cancelled, not failed: whoever removed it says that it ended


async def test_the_tests_of_a_part_whose_file_no_longer_declares_it_wait_for_it(
    tmp_path: Path,
) -> None:
    derivation = await probe_world(tmp_path, evidence=("tests",))
    derivation.script(
        BILLING_PROBE,
        # the system's file loses its usage of Billing with the rename, so the model stays readable
        writing_then_stopping(
            without_the_usage("billing"),
            lambda r: edited(r, BILLING_FILE, ("part def Billing {", "part def Bill {")),
        ),
    )

    await derivation.run()

    assert derivation.agents.evidence_after[BILLING_PROBE] == [
        titled([(TESTS_TITLE, undeclared("tests", "Billing::Billing", BILLING_FILE))])
    ]


SEED_SCRIPT = "scripts/seed.py"
SEEDS = RelationExample(SEED_TEST, "test_seed()", "calls", SEED_SCRIPT, "seed()")
BOOKSHOP_LEAVING_THE_SCRIPTS = BOOKSHOP.replace(
    BOOKSHOP_DOC, BOOKSHOP_DOC + '        @Mage::Unassigned { path = "scripts/**"; }\n'
)


def system_leaving_the_scripts(request: TurnRequest) -> ScriptedTurn:
    writes = (
        ("Bookshop.sysml", BOOKSHOP_LEAVING_THE_SCRIPTS),
        (BILLING_FILE, BILLING),
        (PAYMENTS_FILE, PAYMENTS),
    )
    return ScriptedTurn(attempts=(writes,), result=system_turn(request).result)


async def test_the_roots_test_file_shows_what_it_reaches_in_the_code_no_part_holds(
    tmp_path: Path,
) -> None:
    derivation = await probe_world(tmp_path, evidence=("tests",), system=system_leaving_the_scripts)
    derivation.files.kept = derivation.files.kept | {SEED_SCRIPT}
    derivation.files.code = derivation.files.code | {SEED_SCRIPT}
    derivation.files.file_relations = (*derivation.files.file_relations, SEEDS)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert given(derivation, ROOT_PROBE) == titled(
        [
            (
                TESTS_TITLE,
                f"`{SEED_TEST}`:\n- It uses code in no part: 1 relation (1 calls)\n"
                f"  - {example_text(SEEDS)}\n"
                f"`{SEED_TEST}` observes nothing MAGE reads (no assertion, mock verification "
                "or expected exception): a case of it rests on nothing, so state that it "
                "verifies nothing.",
            )
        ]
    )


BOOKSHOP_WITH_ITS_OUTSIDE = (
    BOOKSHOP + "\npackage BookshopContext {\n    part def Customer {\n"
    "        doc /* Buys books. */\n    }\n}\n"
)
BILLINGS_WAY_IN = (
    "    action def IssueInvoice {\n        doc /* Issues the invoice of an order. */\n    }\n"
)


BILLING_PERFORMS = "        perform action issueInvoice : IssueInvoice;\n"


def system_with_its_outside(request: TurnRequest) -> ScriptedTurn:
    writes = (
        ("Bookshop.sysml", BOOKSHOP_WITH_ITS_OUTSIDE),
        (BILLING_FILE, BILLING),
        (PAYMENTS_FILE, PAYMENTS),
    )
    return ScriptedTurn(attempts=(writes,), result=system_turn(request).result)


def billing_adds_its_way_in(derivation: Derivation) -> None:
    """Billing's own behavior turn adds the action definition a way in is, and performs it: a
    main part's file the system turn creates holds only its package and part definition, and a way
    in is the behavior pass's to write."""
    derivation.script(
        f"{BILLING_BEHAVIOR}.0",
        making(
            lambda r: edited(
                r,
                BILLING_FILE,
                ("package Billing {\n", f"package Billing {{\n{BILLINGS_WAY_IN}"),
                ("    part def Billing {\n", f"    part def Billing {{\n{BILLING_PERFORMS}"),
            ),
            result={"summary": "Billing has one way in."},
        ),
    )


def billing_adds_its_way_in_and_leaves_the_perform_to_code(derivation: Derivation) -> None:
    """Billing's behavior turn writes the action definition of its way in and no `perform`."""
    derivation.script(
        f"{BILLING_BEHAVIOR}.0",
        making(
            lambda r: edited(
                r,
                BILLING_FILE,
                ("package Billing {\n", f"package Billing {{\n{BILLINGS_WAY_IN}"),
            ),
            result={"summary": "Billing has one way in."},
        ),
    )


async def test_an_action_definition_whose_perform_is_left_to_code_is_performed_and_not_sent_back(
    tmp_path: Path,
) -> None:
    derivation = Derivation(tmp_path, recipe=Recipe((*STRUCTURE_RECIPE.passes, RECIPE.passes[2])))
    derivation.script(SYSTEM_TURN, system_with_its_outside)
    billing_adds_its_way_in_and_leaves_the_perform_to_code(derivation)
    await derivation.start()

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert f"{BILLING_BEHAVIOR}.0#verify1" not in derivation.requests  # no `action-unperformed`
    assert BILLING_PERFORMS in await published_text(derivation, BILLING_FILE)


async def test_a_turn_given_the_ways_in_sees_each_action_definition_and_the_outside(
    tmp_path: Path,
) -> None:
    derivation = await probe_world(
        tmp_path, evidence=("ways in",), system=system_with_its_outside, behavior=True
    )
    billing_adds_its_way_in(derivation)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert given(derivation, ROOT_PROBE) == titled(
        [
            (
                WAYS_IN_TITLE,
                "The model's ways in, under the part whose file declares each:\n"
                "- `Billing::Billing`:\n"
                "  - `Billing::IssueInvoice`: Issues the invoice of an order.\n"
                "The definitions that may type an actor, declared in `Bookshop.sysml`, the "
                "system's own file:\n"
                "- `BookshopContext::Customer`: Buys books.",
            )
        ]
    )


async def test_a_turn_given_the_documents_sees_the_kept_files_that_are_not_code(
    tmp_path: Path,
) -> None:
    derivation = await probe_world(tmp_path, evidence=("documents",))
    derivation.files.kept = derivation.files.kept | {
        ".gitignore",
        "LICENSE.txt",
        "pyproject.toml",
        "requirements.txt",
        "static/logo.png",
    }

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert given(derivation, BILLING_PROBE) == titled([(DOCUMENTS_TITLE, "- `README.md`")])


async def test_the_evidence_of_step_5_on_an_unreadable_model_still_gives_a_text(
    tmp_path: Path,
) -> None:
    derivation = await probe_world(tmp_path, evidence=("tests", "ways in", "documents"))
    billing = '        @Mage::Realization { path = "services/billing.py"; }\n'
    derivation.script(
        BILLING_PROBE,
        writing_then_stopping(lambda r: edited(r, BILLING_FILE, (billing, billing + BROKEN))),
    )

    run = await derivation.run()

    assert run.error is not None
    assert run.error.type == "derive-stopped"  # the turn's own ending: the tool raised nothing
    assert derivation.agents.evidence_after[BILLING_PROBE] == [
        titled(
            [
                (TESTS_TITLE, unreadable("tests")),
                (WAYS_IN_TITLE, unreadable("ways in")),
                (DOCUMENTS_TITLE, "- `README.md`"),
            ]
        )
    ]


SPECIFIED = CodeGraph(
    (
        GraphNode("billing", "billing.py", "file", "python", "services/billing.py", None),
        GraphNode(
            "issue",
            "issue_invoice()",
            "function",
            "python",
            "services/billing.py",
            8,
            end_line=11,
            exits=(
                NodeExit(10, "throw", 'raise ValueError("nothing to invoice")'),
                NodeExit(11, "return", "return Invoice()"),
            ),
        ),
        GraphNode("api", "api.py", "file", "python", "services/payments/api.py", None),
        GraphNode(
            "order",
            "charge_order()",
            "function",
            "python",
            "services/payments/api.py",
            17,
            end_line=25,
        ),
    ),
    (GraphRelation("order", "issue", "calls"),),
)


async def test_a_turn_given_the_specification_sees_its_parts_code_calls_and_own_tests(
    tmp_path: Path,
) -> None:
    derivation = await probe_world(tmp_path, evidence=("specification",))
    derivation.files.graph = SPECIFIED

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    text = given(derivation, BILLING_PROBE)
    assert text.startswith(f"{SPECIFICATION_TITLE}\nYour part is `Billing::Billing`.\n")
    assert "- `services/billing.py`:" not in text
    assert (
        "- `charge_order` (services/payments/api.py) calls `issue_invoice` (services/billing.py)\n"
    ) in text
    assert f"- `{BILLING_TEST}`: reaches `Billing::Billing` (1 relation)" in text
    assert "- none yet: nothing of the part has been checked" in text
    assert derivation.agents.evidence[BILLING_PROBE] == [text]  # the tool says the same


BILLING_TEXT = (
    '"""Issues invoices."""\n'
    "_counter = 0\n"
    "\n"
    "\n"
    "class Invoice:\n"
    "    number: str\n"
    "\n"
    "def issue_invoice(order_id, amount, currency):\n"
    "    if amount <= 0:\n"
    '        raise ValueError("nothing to invoice")\n'
    "    return Invoice()\n"
)


async def test_a_turn_given_the_exits_sees_each_way_into_its_part_and_where_it_leaves(
    tmp_path: Path,
) -> None:
    derivation = await probe_world(tmp_path, evidence=("exits",))
    derivation.files.graph = SPECIFIED
    derivation.disk.write(str(tmp_path / "repo" / "services/billing.py"), BILLING_TEXT.encode())
    assert derivation.files.digests is not None
    derivation.files.digests = {
        **derivation.files.digests,
        "services/billing.py": hashlib.sha256(BILLING_TEXT.encode()).hexdigest(),
    }

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    text = given(derivation, BILLING_PROBE)
    assert text.startswith(f"{EXITS_TITLE}\nEach way into your part's code")
    assert (
        "- `services/billing.py` `issue_invoice` (line 8):\n"
        '  - line 10, throw: `raise ValueError("nothing to invoice")`\n'
        "  - line 11, return: `return Invoice()`"
    ) in text


async def test_a_behavior_turn_is_shown_the_ways_in_and_exits_it_owes(tmp_path: Path) -> None:
    derivation = await probe_world(tmp_path, evidence=("owed exits",))
    derivation.files.graph = SPECIFIED
    derivation.disk.write(str(tmp_path / "repo" / "services/billing.py"), BILLING_TEXT.encode())
    assert derivation.files.digests is not None
    derivation.files.digests = {
        **derivation.files.digests,
        "services/billing.py": hashlib.sha256(BILLING_TEXT.encode()).hexdigest(),
    }

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    text = given(derivation, BILLING_PROBE)
    assert text.startswith(f"{OWED_EXITS_TITLE}\nEach way into your part's code")
    assert (
        "- owed: `services/billing.py` `issue_invoice`:\n"
        '  - owed: line 10, throw: `raise ValueError("nothing to invoice")`\n'
        "  - owed: line 11, return: `return Invoice()`"
    ) in text


async def test_the_owed_exits_of_a_part_wait_for_a_readable_model(tmp_path: Path) -> None:
    derivation = await probe_world(tmp_path, evidence=("owed exits",))
    derivation.script(BILLING_PROBE, writing_then_stopping(breaking_billing))

    await derivation.run()

    assert derivation.agents.evidence_after[BILLING_PROBE] == [
        f"{OWED_EXITS_TITLE}\n{unreadable('owed exits')}"
    ]


async def test_a_way_in_with_two_paths_is_owed_from_the_behavior_duty_on(tmp_path: Path) -> None:
    """Billing's `issue_invoice`, which Payments calls, raises or returns: the turn that writes no
    action tied to it is sent back for it, and stays stuck while it writes nothing."""
    derivation = await probe_world(tmp_path, gives=frozenset({"behavior"}))
    derivation.files.graph = SPECIFIED
    derivation.disk.write(str(tmp_path / "repo" / "services/billing.py"), BILLING_TEXT.encode())
    assert derivation.files.digests is not None
    derivation.files.digests = {
        **derivation.files.digests,
        "services/billing.py": hashlib.sha256(BILLING_TEXT.encode()).hexdigest(),
    }

    run = await derivation.run()

    assert run.status is RunStatus.FAILED
    assert run.error is not None
    assert "way-in-unmodelled Billing::Billing: " in run.error.detail
    assert "`issue_invoice` in services/billing.py, which leaves at line 10" in run.error.detail


async def test_no_way_in_is_owed_before_the_behavior_duty(tmp_path: Path) -> None:
    derivation = await probe_world(tmp_path)
    derivation.files.graph = SPECIFIED
    derivation.disk.write(str(tmp_path / "repo" / "services/billing.py"), BILLING_TEXT.encode())
    assert derivation.files.digests is not None
    derivation.files.digests = {
        **derivation.files.digests,
        "services/billing.py": hashlib.sha256(BILLING_TEXT.encode()).hexdigest(),
    }

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED


async def test_the_exits_of_a_part_wait_for_a_readable_model(tmp_path: Path) -> None:
    derivation = await probe_world(tmp_path, evidence=("exits",))
    derivation.disk.write(str(tmp_path / "repo" / "services/billing.py"), BILLING_TEXT.encode())
    assert derivation.files.digests is not None
    derivation.files.digests = {
        **derivation.files.digests,
        "services/billing.py": hashlib.sha256(BILLING_TEXT.encode()).hexdigest(),
    }
    derivation.script(BILLING_PROBE, writing_then_stopping(breaking_billing))

    await derivation.run()

    assert derivation.agents.evidence_after[BILLING_PROBE] == [
        f"{EXITS_TITLE}\n{unreadable('exits')}"
    ]


async def test_the_root_is_given_no_specification_for_it_has_no_part_of_code(
    tmp_path: Path,
) -> None:
    derivation = await probe_world(tmp_path, evidence=("specification",))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert given(derivation, ROOT_PROBE) == ""


async def test_the_specification_of_a_part_whose_file_no_longer_declares_it_waits_for_it(
    tmp_path: Path,
) -> None:
    derivation = await probe_world(tmp_path, evidence=("specification",))
    derivation.script(
        BILLING_PROBE,
        # the system's file loses its usage of Billing with the rename, so the model stays readable
        writing_then_stopping(
            without_the_usage("billing"),
            lambda r: edited(r, BILLING_FILE, ("part def Billing {", "part def Bill {")),
        ),
    )

    await derivation.run()

    assert derivation.agents.evidence_after[BILLING_PROBE] == [
        titled(
            [(SPECIFICATION_TITLE, undeclared("specification", "Billing::Billing", BILLING_FILE))]
        )
    ]


async def test_the_specification_on_an_unreadable_model_still_gives_a_text(tmp_path: Path) -> None:
    derivation = await probe_world(tmp_path, evidence=("specification",))
    billing = '        @Mage::Realization { path = "services/billing.py"; }\n'
    derivation.script(
        BILLING_PROBE,
        writing_then_stopping(lambda r: edited(r, BILLING_FILE, (billing, billing + BROKEN))),
    )

    await derivation.run()

    assert derivation.agents.evidence_after[BILLING_PROBE] == [
        titled([(SPECIFICATION_TITLE, unreadable("specification"))])
    ]


# --- the specifications checked by the runner (plan g4.14b) ---------------------------------------

BILLING_SPEC_PATH = "specify/Bookshop/Billing/specify.after"
BILLING_SPEC = f"{BILLING_SPEC_PATH}.0"
ROOT_SPEC = "specify/Bookshop/specify.after.0"
ROOT_SPEC_AGAIN = "specify/Bookshop/specify.after.1"  # the root's turn the final checks start
BILLING_FILL = "Bookshop/Billing/BillingFill.tla"
BILLING_RUN = "Bookshop/Billing/Billing.tla"
BILLING_STATE = "Bookshop/Billing/BillingState.tla"
BILLING_STATE_TEXT = "---- MODULE BillingState ----\n====\n"
BILLING_RUN_TEXT = """\
---- MODULE Billing ----
EXTENDS BillingFill
\\* @model Billing Billing::Billing
\\* @model IssueInvoice_issue Billing::Billing
IssueInvoice_issue == TRUE
ModelNext == IssueInvoice_issue
====
"""
BILLING_FILL_TEXT = """\
---- MODULE BillingFill ----
EXTENDS BillingState
\\* @model InvoiceOnce Billing::Billing
\\* @unstated InvoiceOnce "No document says an order is invoiced once."
\\* @says InvoiceOnce "An order is invoiced once."
agentVars == <<>>
AgentInit == TRUE
AgentNext == FALSE
InvoiceOnce == TRUE
====
"""
UNREACHED = "\\* the generated step is never taken\n"
"""A line that makes the stand-in checker leave Billing's generated step untaken."""


def billing_spec(fill: str = BILLING_FILL_TEXT) -> tuple[FileWrite, ...]:
    return (
        (BILLING_STATE, BILLING_STATE_TEXT),
        (BILLING_RUN, BILLING_RUN_TEXT),
        (BILLING_FILL, fill),
    )


def a_run(
    config: str = "Billing",
    outcome: Literal["holds", "violated", "incomplete", "error"] = "holds",
    *,
    violated: str | None = None,
    coverage: Mapping[str, int] | None = None,
) -> SpecRun:
    return SpecRun(
        config,
        outcome,
        violated,
        None if violated is None else "invariant",
        (),
        {"IssueInvoice_issue": 1} if coverage is None else coverage,
        2,
        2,
        1,
        0.1,
        "",
    )


class CountedSpecs(FakeSpecChecker):
    """A `FakeSpecChecker` that lists each module it reads and each configuration it checks, and
    answers by what the files hold: a run for any check whose files hold a fragment, a refusal for
    any read whose files hold one; or raises `missing` on every call, as the engine's checker does
    when Java or the jar cannot be found."""

    def __init__(self) -> None:
        super().__init__()
        self.reads: list[str] = []
        self.checks: list[str] = []
        self.deadlines: dict[str, float] = {}  # the deadline each cfg's check was given
        self.checked_files: list[dict[str, str]] = []  # the files each check was given, by path
        self.runs_when: list[tuple[str, SpecRun]] = []
        self.refused_when: list[tuple[str, tuple[SpecProblem, ...]]] = []
        self.missing: ToolFailed | None = None
        self._checking = False  # the fake's `check` reads the module itself: that read is no read

    async def read(self, files: Sequence[SpecFile], module: str) -> SpecReading:
        if not self._checking:
            self.reads.append(module)
        if self.missing is not None:
            raise self.missing
        for fragment, problems in self.refused_when:
            if any(fragment in file.text for file in files):
                raise SpecInvalid(problems)
        return await super().read(files, module)

    async def check(
        self,
        files: Sequence[SpecFile],
        module: str,
        config: SpecConfig,
        *,
        deadline_s: float,
        log_context: SpecLogContext | None = None,
    ) -> SpecRun:
        self.checks.append(config.name)
        self.deadlines[config.name] = deadline_s
        self.checked_files.append({file.path: file.text for file in files})
        if self.missing is not None:
            raise self.missing
        for fragment, run in self.runs_when:
            if run.config == config.name and any(fragment in file.text for file in files):
                return run
        self._checking = True
        try:
            return await super().check(
                files, module, config, deadline_s=deadline_s, log_context=log_context
            )
        finally:
            self._checking = False


def billings_generated(given: GenerateInput) -> tuple[SpecFile, ...]:
    """What code writes for Billing's specification: its state and its run module."""
    if given.part.path != "Bookshop/Billing":
        return ()
    return (
        SysmlDocument(BILLING_STATE, BILLING_STATE_TEXT),
        SysmlDocument(BILLING_RUN, BILLING_RUN_TEXT),
    )


def specify_stage(
    *,
    evidence: tuple[EvidenceKind, ...] = (),
    fill_writable: bool = True,
    generates: Callable[[GenerateInput], tuple[SpecFile, ...]] | None = billings_generated,
    pattern: str | None = None,
    result_type: type[BaseModel] = Probed,
    runs_when: RunsWhen = "always",
    gives: frozenset[str] = frozenset(),
    reads: tuple[ReadKind, ...] | None = None,
) -> Stage:
    """A stand-in for the specification stage: a turn after the pieces at every part that may
    write its part's Fill (unless `fill_writable` is false), given `evidence`; with `pattern`, it
    may write the files that pattern matches (`{path}` is the part's) instead. Its result is
    `result_type`; it runs when `runs_when` says, and the stage gives `gives`."""

    def writable(part: PartRef) -> tuple[str, ...]:
        if pattern is not None:
            return (pattern.format(path=part.path),)
        own = (f"/{part.path}Verification.sysml",)
        return (
            (*own, f"/{part.path}/{part.path.rsplit('/', 1)[-1]}Fill.tla") if fill_writable else own
        )

    turn = StageTurn(
        instructions="Specify the part.",
        rubric="Specify it well.",
        result_type=result_type,
        writable=writable,
        message=lambda part, facts, instruction: (
            f"Specify {part.path}.\n{instruction}\n{GIVEN}\n{facts.evidence}"
        ),
        evidence=evidence,
        generates=generates,
        runs_when=runs_when,
        reads=reads_for(evidence) if reads is None else reads,
    )
    return Stage("specify", frozenset({"structure"}), gives, before=None, after=turn)


async def specify_world(
    folder: Path,
    *,
    evidence: tuple[EvidenceKind, ...] = (),
    fill_writable: bool = True,
    generates: Callable[[GenerateInput], tuple[SpecFile, ...]] | None = billings_generated,
    graph: CodeGraph | None = None,
    pattern: str | None = None,
    result_type: type[BaseModel] = Probed,
    runs_when: RunsWhen = "always",
    gives: frozenset[str] = frozenset(),
    specs: CountedSpecs | None = None,
    deadlines: CheckDeadlines = FULL,
    reads: tuple[ReadKind, ...] | None = None,
) -> Derivation:
    """The toy's shape with Billing's test file, then a pass `specify` over every part, all at
    once, in which only the scripted turns write anything; its checker is `specs` (by default a
    new `CountedSpecs`)."""
    specify = Pass("specify", ("specify",), "every part", order="all at once")
    stage = specify_stage(
        evidence=evidence,
        fill_writable=fill_writable,
        generates=generates,
        pattern=pattern,
        result_type=result_type,
        runs_when=runs_when,
        gives=gives,
        reads=reads,
    )
    derivation = Derivation(
        folder,
        stages={**STAGES, "specify": stage},
        recipe=Recipe((*STRUCTURE_RECIPE.passes, specify)),
        relations=(TESTS_BILLING,),
        tests=frozenset({BILLING_TEST}),
        specs=CountedSpecs() if specs is None else specs,
        deadlines=deadlines,
    )
    if graph is not None:
        derivation.files.graph = graph
    await derivation.start()
    return derivation


def counted(derivation: Derivation) -> CountedSpecs:
    assert isinstance(derivation.specs, CountedSpecs)
    return derivation.specs


async def test_a_model_with_no_specification_starts_no_checker(derivation: Derivation) -> None:
    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.agents.checked_by["structure/Bookshop/Billing/structure.before.0"] == [
        "0 problems"
    ]


async def test_a_turn_whose_run_leaves_a_step_unreached_is_sent_back_with_it(
    tmp_path: Path,
) -> None:
    derivation = await specify_world(tmp_path)
    counted(derivation).runs_when.append((UNREACHED, a_run(coverage={"IssueInvoice_issue": 0})))
    derivation.script(BILLING_SPEC, attempting(billing_spec(BILLING_FILL_TEXT + UNREACHED)))
    derivation.script(f"{BILLING_SPEC}#verify1", attempting(billing_spec()))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    (checked,) = derivation.agents.checked_by[BILLING_SPEC]
    assert checked.startswith(f"spec-step-unreached {BILLING_FILL}: {BILLING_RUN}:5: the action ")
    back = derivation.requests[f"{BILLING_SPEC}#verify1"].message
    assert f"spec-step-unreached {BILLING_FILL}: " in back
    assert derivation.agents.checked_by[f"{BILLING_SPEC}#verify1"] == ["0 problems"]
    assert derivation.models.merges_of(BILLING_SPEC) == [True]


async def test_a_specification_turn_ends_with_what_it_owes_stated_open_and_merges(
    tmp_path: Path,
) -> None:
    """`mtk-dq6.49`: code states open, in the turn's Fill, what a valid specification still
    owes; the gate then merges the turn, never sending it back, and the Fill keeps the
    statement."""
    derivation = await specify_world(tmp_path)
    derivation.agents.opens = True
    counted(derivation).runs_when.append((UNREACHED, a_run(coverage={"IssueInvoice_issue": 0})))
    derivation.script(BILLING_SPEC, attempting(billing_spec(BILLING_FILL_TEXT + UNREACHED)))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    opened = derivation.agents.opened[BILLING_SPEC]
    assert opened.ends
    [stated] = opened.stated
    assert stated.startswith(f"spec-step-unreached {BILLING_FILL}: {BILLING_RUN}:5: the action ")
    assert f"{BILLING_SPEC}#verify1" not in derivation.turns
    fill = (await merged_specs(derivation))[BILLING_FILL]
    assert f"\\* @open spec-step-unreached {BILLING_FILL} " in fill


async def test_code_states_nothing_open_while_the_specification_does_not_read(
    tmp_path: Path,
) -> None:
    derivation = await specify_world(tmp_path)
    derivation.agents.opens = True
    broken = BILLING_FILL_TEXT.replace("AgentNext == FALSE", "AgentNext == ")
    error = SpecProblem(BILLING_FILL, 8, "Was expecting an expression")
    counted(derivation).refused_when.append(("AgentNext == \n", (error,)))
    derivation.script(BILLING_SPEC, attempting(billing_spec(broken)))
    derivation.script(f"{BILLING_SPEC}#verify1", attempting(billing_spec()))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.agents.opened[BILLING_SPEC] == Opened(
        (), False, blocking=(f"spec-invalid {BILLING_FILL}:8: Was expecting an expression",)
    )
    assert f"{BILLING_SPEC}#verify1" in derivation.turns


async def test_a_specification_turn_is_told_which_codes_it_may_leave_open(tmp_path: Path) -> None:
    """`mtk-dq6.55`: the runner reads them in its checks' text, to tell a valid turn's."""
    derivation = await specify_world(tmp_path)
    derivation.script(BILLING_SPEC, attempting(billing_spec()))

    await derivation.run()

    assert derivation.requests[BILLING_SPEC].openable == OPENABLE
    assert derivation.requests[BILLING_CUT].openable == frozenset()


async def test_a_specification_turn_that_cannot_end_fails_the_run_naming_the_part_and_problem(
    tmp_path: Path,
) -> None:
    """`mtk-dq6.55`: a turn whose files, its own and those before it, keep a problem that may not
    be stated open is never published: the run fails, and its error names the part, the problem
    and the tool's own message."""
    derivation = await specify_world(tmp_path)
    derivation.agents.opens = True
    broken = BILLING_FILL_TEXT.replace("AgentNext == FALSE", "AgentNext == ")
    error = SpecProblem(BILLING_FILL, 8, "Was expecting an expression")
    counted(derivation).refused_when.append(("AgentNext == \n", (error,)))
    for turn in (BILLING_SPEC, *(f"{BILLING_SPEC}#verify{n}" for n in range(1, 6))):
        derivation.script(turn, attempting(billing_spec(broken)))

    run = await derivation.run()

    assert run.status is RunStatus.FAILED
    assert run.error is not None
    assert run.error.type == "derive-turn-stuck"
    assert "Bookshop/Billing" in run.error.detail
    assert f"spec-invalid {BILLING_FILL}:8: Was expecting an expression" in run.error.detail
    assert "specify" not in [p.split(":")[0] for p in await derivation.published()]
    assert [s.status for s in run.steps if s.name == "specify"] != [StepStatus.SUCCEEDED]


async def test_files_put_back_say_first_that_the_agents_were_not_kept(tmp_path: Path) -> None:
    """`mtk-dq6.55`: told what kept the agent's files from being kept, code states it in the
    Fill put back, before what it owes; the run goes on, and the Fill says so."""
    derivation = await specify_world(tmp_path)
    derivation.agents.opens = True
    derivation.agents.not_kept = ("spec-invalid Fill:8: Was expecting an expression",)
    counted(derivation).runs_when.append((UNREACHED, a_run(coverage={"IssueInvoice_issue": 0})))
    derivation.script(BILLING_SPEC, attempting(billing_spec(BILLING_FILL_TEXT + UNREACHED)))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    fill = (await merged_specs(derivation))[BILLING_FILL]
    assert fill.index('\\* @not-kept "spec-invalid Fill:8: Was expecting an expression"') < (
        fill.index("\\* @open spec-step-unreached")
    )


async def test_a_violated_property_is_no_problem_of_the_turn(tmp_path: Path) -> None:
    derivation = await specify_world(tmp_path)
    counted(derivation).runs_when.append(
        ("InvoiceOnce", a_run(outcome="violated", violated="InvoiceOnce"))
    )
    derivation.script(BILLING_SPEC, attempting(billing_spec()))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.agents.checked_by[BILLING_SPEC] == ["0 problems"]
    assert f"{BILLING_SPEC}#verify1" not in derivation.turns


async def test_a_module_the_checker_cannot_read_sends_the_turn_back_with_its_line(
    tmp_path: Path,
) -> None:
    derivation = await specify_world(tmp_path)
    broken = BILLING_FILL_TEXT.replace("AgentNext == FALSE", "AgentNext == ")
    error = SpecProblem(BILLING_FILL, 8, "Was expecting an expression")
    counted(derivation).refused_when.append(("AgentNext == \n", (error,)))
    derivation.script(BILLING_SPEC, attempting(billing_spec(broken)))
    derivation.script(f"{BILLING_SPEC}#verify1", attempting(billing_spec()))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.agents.checked_by[BILLING_SPEC] == [
        f"spec-invalid {BILLING_FILL}:8: Was expecting an expression"
    ]
    assert (
        f"spec-invalid {BILLING_FILL}:8: " in derivation.requests[f"{BILLING_SPEC}#verify1"].message
    )


async def test_while_a_specification_is_not_checked_to_its_end_what_it_owes_waits(
    tmp_path: Path,
) -> None:
    """Obligations in stages (`mtk-dq6.49`): the turn is shown what keeps its specification from
    being checked, and what it owes besides only as a count, until it is."""
    graph = CodeGraph(
        (GraphNode("billing", "billing.py", "file", "python", "services/billing.py", None),), ()
    )
    derivation = await specify_world(tmp_path, graph=graph)
    slow = "\\* a base that does not finish\n"
    counted(derivation).runs_when.append((slow, a_run(outcome="incomplete")))
    derivation.script(
        BILLING_SPEC,
        lambda request: ScriptedTurn(
            attempts=(billing_spec(BILLING_FILL_TEXT + slow),),
            result=TurnResult("failed", None, "stop here", Usage(prompts=1)),
        ),
    )

    await derivation.run()

    [checked] = derivation.agents.checked_by[BILLING_SPEC]
    assert checked.startswith(f"spec-check-incomplete {BILLING_FILL}: ")
    assert checked.endswith(
        "MAGE holds back 1 obligations of the specification until it is valid "
        "(spec-test-outcome-missing): it shows them then."
    )


async def test_the_checks_after_a_write_read_the_modules_and_never_run_tlc(
    tmp_path: Path,
) -> None:
    """Item 5 of S1: a write's result carries the turn's checks with SANY's reading of the
    modules and no TLC run, which stays with `run_exact_checks` and the gate."""
    derivation = await specify_world(tmp_path)
    derivation.agents.checks_writes = True
    counted(derivation).runs_when.append((UNREACHED, a_run(coverage={"IssueInvoice_issue": 0})))
    derivation.script(BILLING_SPEC, attempting(billing_spec(BILLING_FILL_TEXT + UNREACHED)))
    derivation.script(f"{BILLING_SPEC}#verify1", attempting(billing_spec()))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    # one check after each of its three writes (state, run, Fill): no run, so nothing unreached
    assert derivation.agents.written_by[BILLING_SPEC] == ["0 problems"] * 3
    (checked,) = derivation.agents.checked_by[BILLING_SPEC]
    assert checked.startswith(f"spec-step-unreached {BILLING_FILL}: ")  # TLC, in its own tool


async def test_the_checks_after_a_write_hold_what_sany_refuses(tmp_path: Path) -> None:
    derivation = await specify_world(tmp_path)
    derivation.agents.checks_writes = True
    broken = BILLING_FILL_TEXT.replace("AgentNext == FALSE", "AgentNext == ")
    error = SpecProblem(BILLING_FILL, 8, "Was expecting an expression")
    counted(derivation).refused_when.append(("AgentNext == \n", (error,)))
    derivation.script(BILLING_SPEC, attempting(billing_spec(broken)))
    derivation.script(f"{BILLING_SPEC}#verify1", attempting(billing_spec()))

    await derivation.run()

    # after the Fill, its last write, SANY's refusal is in the write's result
    assert derivation.agents.written_by[BILLING_SPEC][-1] == (
        f"spec-invalid {BILLING_FILL}:8: Was expecting an expression"
    )


async def test_the_final_checks_hold_every_parts_specification(tmp_path: Path) -> None:
    derivation = await specify_world(tmp_path, fill_writable=False)
    counted(derivation).runs_when.append((UNREACHED, a_run(coverage={"IssueInvoice_issue": 0})))
    derivation.script(BILLING_SPEC, attempting(billing_spec(BILLING_FILL_TEXT + UNREACHED)))
    derivation.script(ROOT_SPEC_AGAIN, attempting(billing_spec()))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    # Billing's turn may not write its Fill here, so its gate set the problem aside
    assert derivation.models.merges_of(BILLING_SPEC) == [True]
    instruction = derivation.requests[ROOT_SPEC_AGAIN].message
    assert f"spec-step-unreached {BILLING_FILL}: " in instruction


async def test_a_problem_the_root_finds_in_a_piece_s_fill_reaches_the_piece_s_turn(
    tmp_path: Path,
) -> None:
    """A specification problem that first shows at the root (as a crossing between two leaves
    with files of their own does) lies in a Fill the root may not write. The root's result names
    the piece in `again`, as the gate asks it to, and the piece's own turn clears it; the final
    checks never send it back to the root, which could not."""
    derivation = await specify_world(tmp_path, fill_writable=False, result_type=SpecificationResult)
    counted(derivation).runs_when.append((UNREACHED, a_run(coverage={"IssueInvoice_issue": 0})))
    derivation.script(BILLING_SPEC, attempting(billing_spec(BILLING_FILL_TEXT + UNREACHED)))
    fix = "Take IssueInvoice_issue in a run: remove what leaves it untaken."
    derivation.script(
        f"{ROOT_SPEC}#verify1",
        lambda request: ScriptedTurn(
            result=satisfied({"summary": "Named Billing.", "again": one_again("Billing", fix)})
        ),
    )
    derivation.script(f"{BILLING_SPEC_PATH}.1", attempting(billing_spec()))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    asked = derivation.requests[f"{ROOT_SPEC}#verify1"].message
    assert f"spec-step-unreached {BILLING_FILL}: " in asked
    assert "name it in `again`" in asked
    assert derivation.requests[f"{BILLING_SPEC_PATH}.1"].message.startswith(
        "Specify Bookshop/Billing."
    )
    assert fix in derivation.requests[f"{BILLING_SPEC_PATH}.1"].message
    assert ROOT_SPEC_AGAIN not in derivation.turns


TWO_SCENARIOS = (
    '\\* @assumption alpha "One request at a time."\n\\* @assumption beta "Two requests at once."\n'
)


class LastFirstSpecs(CountedSpecs):
    """Checks the base cfg only once the last scenario's check has ended (or a deadline has
    passed, which `waited_out` records): checked one after another, the base would wait for a
    check that has not started."""

    def __init__(self) -> None:
        super().__init__()
        self.beta_done = asyncio.Event()
        self.waited_out = False
        self.held = False
        self.started: list[str] = []  # each check's cfg, as it starts

    async def check(
        self,
        files: Sequence[SpecFile],
        module: str,
        config: SpecConfig,
        *,
        deadline_s: float,
        log_context: SpecLogContext | None = None,
    ) -> SpecRun:
        self.started.append(config.name)
        if config.name == "Billing" and not self.held:
            self.held = True
            try:
                await asyncio.wait_for(self.beta_done.wait(), timeout=2.0)
            except TimeoutError:
                self.waited_out = True
        try:
            return await super().check(
                files, module, config, deadline_s=deadline_s, log_context=log_context
            )
        finally:
            if config.name == "Billing_beta":
                self.beta_done.set()


async def test_a_parts_cfgs_are_checked_at_once_and_each_run_answers_its_own_cfg(
    tmp_path: Path,
) -> None:
    checker = LastFirstSpecs()
    checker.runs_when.append(("beta", a_run("Billing_beta", "error")))
    derivation = await specify_world(tmp_path, specs=checker)
    with_both = BILLING_FILL_TEXT.replace("agentVars", TWO_SCENARIOS + "agentVars", 1)
    with_alpha = BILLING_FILL_TEXT.replace(
        "agentVars", TWO_SCENARIOS[: TWO_SCENARIOS.index("\\* @assumption beta")] + "agentVars", 1
    )
    derivation.script(BILLING_SPEC, attempting(billing_spec(with_both)))
    derivation.script(f"{BILLING_SPEC}#verify1", attempting(billing_spec(with_alpha)))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert not checker.waited_out  # the base waited for the last scenario, which ran meanwhile
    assert checker.started[:3] == ["Billing", "Billing_alpha", "Billing_beta"]  # in cfg order
    (first, *_) = derivation.agents.checked_by[BILLING_SPEC]
    assert "Billing_beta" in first
    assert "Billing_alpha" not in first
    assert derivation.agents.checked_by[f"{BILLING_SPEC}#verify1"] == ["0 problems"]


def a_base_and_a_scenario_in_error(checker: CountedSpecs) -> None:
    """While the Fill has the two scenarios, the base cfg and the scenario `alpha` end in an
    evaluation error."""
    checker.runs_when.append(("@assumption alpha", a_run("Billing", "error")))
    checker.runs_when.append(("@assumption alpha", a_run("Billing_alpha", "error")))


async def test_during_a_turn_a_base_cfg_that_does_not_hold_stops_the_parts_other_cfgs(
    tmp_path: Path,
) -> None:
    """The agent's own checks (`run_exact_checks`): the base cfg ends in an error, so the
    scenarios are not checked in that round, and the agent is told so."""
    derivation = await specify_world(tmp_path)
    a_base_and_a_scenario_in_error(counted(derivation))
    with_both = BILLING_FILL_TEXT.replace("agentVars", TWO_SCENARIOS + "agentVars", 1)
    derivation.script(BILLING_SPEC, attempting(billing_spec(with_both)))
    derivation.script(f"{BILLING_SPEC}#verify1", attempting(billing_spec()))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    (own, *_) = derivation.agents.checked_by[BILLING_SPEC]
    assert "check of Billing)" in own
    assert "check of Billing_alpha" not in own
    assert "spec-not-yet-checked" in own
    assert "Billing_alpha" in own
    assert "Billing_beta" in own


async def test_the_gate_checks_every_cfg_whatever_the_base_says(tmp_path: Path) -> None:
    """The turn's gate (`_verify`): every cfg is checked, so the round's message holds the
    scenario's error too, and nothing is left unchecked."""
    derivation = await specify_world(tmp_path)
    a_base_and_a_scenario_in_error(counted(derivation))
    with_both = BILLING_FILL_TEXT.replace("agentVars", TWO_SCENARIOS + "agentVars", 1)
    derivation.script(BILLING_SPEC, attempting(billing_spec(with_both)))
    derivation.script(f"{BILLING_SPEC}#verify1", attempting(billing_spec()))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    back = derivation.requests[f"{BILLING_SPEC}#verify1"].message
    assert "check of Billing)" in back
    assert "check of Billing_alpha)" in back
    assert "spec-not-yet-checked" not in back


async def test_a_module_sany_refuses_is_checked_under_no_cfg(tmp_path: Path) -> None:
    derivation = await specify_world(tmp_path)
    broken = BILLING_FILL_TEXT.replace("AgentNext == FALSE", "AgentNext == ")
    error = SpecProblem(BILLING_FILL, 8, "Was expecting an expression")
    counted(derivation).refused_when.append(("AgentNext == \n", (error,)))
    derivation.script(BILLING_SPEC, attempting(billing_spec(broken)))
    derivation.script(f"{BILLING_SPEC}#verify1", attempting(billing_spec()))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert counted(derivation).checks == ["Billing"]  # the fixed module's only, never the broken


async def test_under_the_fast_profile_each_cfg_is_given_its_profiles_deadline(
    tmp_path: Path,
) -> None:
    derivation = await specify_world(tmp_path, deadlines=FAST)
    with_test = BILLING_FILL_TEXT.replace(
        "agentVars",
        f'\\* @test numbered {BILLING_TEST} test_issue "assert"\nagentVars',
        1,
    )
    derivation.script(BILLING_SPEC, attempting(billing_spec(with_test)))

    await derivation.run()

    assert counted(derivation).deadlines == {"Billing": 20.0, "Billing_test_numbered": 10.0}


async def test_the_agents_checks_and_the_gate_run_the_checker_once_for_the_same_files(
    tmp_path: Path,
) -> None:
    derivation = await specify_world(tmp_path)
    derivation.script(BILLING_SPEC, attempting(billing_spec()))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.agents.checked_by[BILLING_SPEC] == ["0 problems"]  # then the gate's
    checker = counted(derivation)
    assert checker.checks == ["Billing"]
    assert sorted(checker.reads) == ["Billing", "BillingFill", "BillingState"]


async def test_a_generated_file_the_agent_changed_is_checked_as_code_writes_it(
    tmp_path: Path,
) -> None:
    derivation = await specify_world(tmp_path)
    changed = BILLING_RUN_TEXT.replace("ModelNext == IssueInvoice_issue", "ModelNext == FALSE")
    derivation.script(BILLING_SPEC, attempting(((BILLING_RUN, changed), *billing_spec()[::2])))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.agents.checked_by[BILLING_SPEC] == ["0 problems"]
    (given,) = counted(derivation).checked_files
    assert given[BILLING_RUN] == BILLING_RUN_TEXT  # the checker never saw the agent's text
    # and the round's end wrote code's text back, which is what the turn merged
    assert (await merged_specs(derivation))[BILLING_RUN] == BILLING_RUN_TEXT


async def test_a_test_file_of_a_specified_part_is_counted_against_the_specified_parts(
    tmp_path: Path,
) -> None:
    graph = CodeGraph(
        (GraphNode("billing", "billing.py", "file", "python", "services/billing.py", None),), ()
    )
    derivation = await specify_world(tmp_path, graph=graph)
    derivation.script(
        BILLING_SPEC,
        lambda request: ScriptedTurn(
            attempts=(billing_spec(),),
            result=TurnResult("failed", None, "stop here", Usage(prompts=1)),
        ),
    )

    await derivation.run()

    (checked,) = derivation.agents.checked_by[BILLING_SPEC]
    assert (
        f"spec-test-outcome-missing {BILLING_FILL}: The test file {BILLING_TEST} is the part's"
    ) in checked


async def test_a_checker_that_cannot_be_found_fails_the_derivation_with_what_is_missing(
    tmp_path: Path,
) -> None:
    derivation = await specify_world(tmp_path)
    missing = "No Java was found: run `mise install`, or set MAGE_JAVA."
    counted(derivation).missing = ToolFailed("TLA+ tools", missing)
    derivation.script(BILLING_SPEC, attempting(billing_spec()))

    run = await derivation.run()

    assert run.status is RunStatus.FAILED
    assert run.error == RunError(
        "tool-failed",
        f"TLA+ tools, a tool of MAGE's, failed in the piece of work {BILLING_SPEC}: {missing}",
    )


async def test_the_evidence_shows_the_verdicts_of_the_runs_the_checks_made_and_runs_none(
    tmp_path: Path,
) -> None:
    derivation = await specify_world(tmp_path, evidence=("specification",))
    counted(derivation).runs_when.append(
        ("InvoiceOnce", a_run(outcome="violated", violated="InvoiceOnce"))
    )
    derivation.script(BILLING_SPEC, attempting(billing_spec()))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert "- none yet: nothing of the part has been checked" in given(derivation, BILLING_SPEC)
    (after,) = derivation.agents.evidence_after[BILLING_SPEC]
    assert "- InvoiceOnce: violated (base)\n" in f"{after}\n"
    assert counted(derivation).checks == ["Billing"]  # the evidence ran no check of its own


# --- the generated files written by the runner (plan g4.14a) -----------------------------------

BILLING_STUB = """\
---- MODULE BillingFill ----
EXTENDS BillingState
agentVars == <<>>
AgentInit == TRUE
AgentNext == FALSE
====
"""
SCENARIO = "\\* @scenario "
BILLING_FAST = "Bookshop/Billing/Billing_fast.cfg"


def writing_billing(given: GenerateInput) -> tuple[SpecFile, ...]:
    """What code writes for Billing, as the real generator does: its state and its run module (the
    run module holds a negation for each scenario the agent's Fill names), the stub only while
    the Fill is absent, and one configuration for each scenario once the module has been read."""
    if given.part.path != "Bookshop/Billing":
        return ()
    texts = {file.path: file.text for file in given.files}
    fill = texts.get(BILLING_FILL)
    scenarios = [
        line.removeprefix(SCENARIO)
        for line in (fill or "").splitlines()
        if line.startswith(SCENARIO)
    ]
    run = BILLING_RUN_TEXT.replace(
        "====\n", "".join(f"\\* NOT {name}\n" for name in scenarios) + "====\n"
    )
    made = [SysmlDocument(BILLING_STATE, BILLING_STATE_TEXT), SysmlDocument(BILLING_RUN, run)]
    if fill is None:
        made.append(SysmlDocument(BILLING_FILL, BILLING_STUB))
    if "Billing" in given.readings:
        made.extend(
            SysmlDocument(
                f"Bookshop/Billing/Billing_{name}.cfg", f"SPECIFICATION Spec\n\\* {name}\n"
            )
            for name in scenarios
        )
    return tuple(made)


async def merged_specs(derivation: Derivation) -> dict[str, str]:
    """The specification files the run's draft holds, by path."""
    files = await derivation.models.texts(REPO, derivation.run_id, suffixes=SPEC_FILES)
    return {file.path: file.text for file in files}


async def test_a_turn_that_generates_finds_its_files_in_the_checkout_before_its_agent_starts(
    tmp_path: Path,
) -> None:
    derivation = await specify_world(tmp_path, generates=writing_billing)
    found: dict[str, str | None] = {}

    def looking(request: TurnRequest) -> ScriptedTurn:
        for path in (BILLING_STATE, BILLING_RUN, BILLING_FILL):
            file = request.checkout / path
            found[path] = file.read_text() if file.exists() else None
        return ScriptedTurn(result=satisfied({"summary": "Done."}))

    derivation.script(BILLING_SPEC, looking)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert found == {
        BILLING_STATE: BILLING_STATE_TEXT,
        BILLING_RUN: BILLING_RUN_TEXT,
        BILLING_FILL: BILLING_STUB,
    }


async def test_a_stub_the_agent_changed_is_kept_when_the_round_ends(tmp_path: Path) -> None:
    derivation = await specify_world(tmp_path, generates=writing_billing)
    derivation.script(BILLING_SPEC, attempting(((BILLING_FILL, BILLING_FILL_TEXT),)))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert (await merged_specs(derivation))[BILLING_FILL] == BILLING_FILL_TEXT


async def test_the_configurations_follow_a_fill_changed_in_the_round(tmp_path: Path) -> None:
    derivation = await specify_world(tmp_path, generates=writing_billing)
    named = f"{BILLING_FILL_TEXT.removesuffix('====\n')}{SCENARIO}fast\n====\n"
    seen: list[bool] = []

    def writing(request: TurnRequest) -> ScriptedTurn:
        seen.append((request.checkout / BILLING_FAST).exists())
        return ScriptedTurn(
            attempts=(((BILLING_FILL, named),),), result=satisfied({"summary": "."})
        )

    derivation.script(BILLING_SPEC, writing)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert seen == [False]  # no scenario was named before the agent
    merged = await merged_specs(derivation)
    assert merged[BILLING_FAST] == "SPECIFICATION Spec\n\\* fast\n"
    assert "\\* NOT fast\n" in merged[BILLING_RUN]


async def test_the_agents_own_checks_see_the_generated_files_as_its_fill_will_have_them_written(
    tmp_path: Path,
) -> None:
    derivation = await specify_world(tmp_path, generates=writing_billing)
    named = f"{BILLING_FILL_TEXT.removesuffix('====\n')}{SCENARIO}fast\n====\n"
    derivation.script(BILLING_SPEC, attempting(((BILLING_FILL, named),)))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.agents.checked_by[BILLING_SPEC] == ["0 problems"]
    first = counted(derivation).checked_files[0]
    assert (
        "\\* NOT fast\n" in first[BILLING_RUN]
    )  # in the agent's own check, before the round's end
    assert BILLING_FAST not in first  # a configuration is never given to the checker


async def test_the_files_of_a_turn_are_writable_one_by_one_and_never_the_generated_ones(
    tmp_path: Path,
) -> None:
    derivation = await specify_world(tmp_path, generates=writing_billing, pattern="/{path}/*.tla")
    derivation.script(BILLING_SPEC, attempting(((BILLING_FILL, BILLING_FILL_TEXT),)))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    # the pattern matches the state, the run module and the Fill; only the Fill is the agent's
    assert derivation.requests[BILLING_SPEC].writable == (f"/{BILLING_FILL}",)
    assert derivation.models.merges_of(BILLING_SPEC) == [True]


async def test_a_run_killed_after_the_generated_files_were_written_writes_nothing_twice(
    tmp_path: Path,
) -> None:
    derivation = await specify_world(tmp_path, generates=writing_billing)
    derivation.script(BILLING_SPEC, attempting(((BILLING_FILL, BILLING_FILL_TEXT),)))
    derivation.files.held_write = BILLING_STATE  # the generated files' write, before the agent
    await derivation.submit()
    async with asyncio.timeout(10):
        await derivation.files.wrote.wait()

    await derivation.jobs.restart(derivation.run_id)
    run = await derivation.wait()

    assert run.status is RunStatus.SUCCEEDED
    paths = [path for call in derivation.files.written for path in call if path.endswith(".tla")]
    assert sorted(paths) == [BILLING_RUN, BILLING_FILL, BILLING_STATE]  # each once
    assert derivation.agents.asked.count(BILLING_SPEC) == 1


NOTHING_FOR_BILLING = (
    "MAGE generates no module for the part Bookshop/Billing, so no agent is asked for its "
    "specification: Billing::Billing is not specified: it performs no action and has no pieces."
)


async def test_a_specification_turn_mage_generates_nothing_for_runs_no_agent(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    derivation = await specify_world(
        tmp_path, generates=lambda given: (), runs_when="MAGE generates a module"
    )
    caplog.set_level(logging.INFO, logger="mage_modeling.derivation.turns")

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert not [turn for turn in derivation.agents.entered if turn.startswith("specify/")]
    assert derivation.task_results[f"{BILLING_SPEC}/needed"] == NOTHING_FOR_BILLING
    assert f"The turn {BILLING_SPEC} is skipped: {NOTHING_FOR_BILLING}" in caplog.messages
    assert f"{BILLING_SPEC}/merge" not in derivation.tasks_run


async def test_a_fill_for_a_module_mage_does_not_generate_sends_the_turn_back_to_delete_it(
    tmp_path: Path,
) -> None:
    derivation = await specify_world(
        tmp_path, generates=lambda given: (), gives=frozenset({"specification"})
    )
    derivation.script(BILLING_SPEC, attempting(((BILLING_FILL, BILLING_FILL_TEXT),)))
    derivation.script(f"{BILLING_SPEC}#verify1", deleting_the_fill)

    run = await derivation.run()

    assert run.error is None, run.error.detail if run.error else ""
    (checked,) = derivation.agents.checked_by[BILLING_SPEC]
    assert checked.startswith(
        f"spec-fill-not-generated {BILLING_FILL}: MAGE generates no module for Billing::Billing"
    )
    back = derivation.requests[f"{BILLING_SPEC}#verify1"].message
    assert f"spec-fill-not-generated {BILLING_FILL}: " in back  # its own file, so its to clear
    assert BILLING_FILL not in await merged_specs(derivation)


SHOWN_GENERATED = GENERATED_TITLE


def pointer(path: str, text: str, role: str) -> str:
    """A generated file as the evidence shows it: a checkout pointer with line count and role."""
    lines = len(text.splitlines())
    unit = "line" if lines == 1 else "lines"
    return f"- `/{path}` ({lines} {unit}; {role})"


async def test_the_worker_is_shown_the_modules_mage_generates_as_the_checker_is_given_them(
    tmp_path: Path,
) -> None:
    derivation = await specify_world(
        tmp_path, generates=writing_billing, evidence=("specification",)
    )
    named = f"{BILLING_FILL_TEXT.removesuffix('====\n')}{SCENARIO}fast\n====\n"
    derivation.script(BILLING_SPEC, attempting(((BILLING_FILL, named),)))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    (checked,) = counted(derivation).checked_files
    opening = given(derivation, BILLING_SPEC)
    assert SHOWN_GENERATED in opening
    assert pointer(BILLING_STATE, checked[BILLING_STATE], "generated state module") in opening
    assert pointer(BILLING_RUN, BILLING_RUN_TEXT, "generated run module") in opening
    assert "````" not in opening  # no inline generated module bodies pasted
    (after,) = derivation.agents.evidence_after[BILLING_SPEC]  # the tool, after the Fill changed
    assert pointer(BILLING_RUN, checked[BILLING_RUN], "generated run module") in after
    assert "\\* NOT fast\n" in checked[BILLING_RUN]
    assert pointer(BILLING_FAST, "SPECIFICATION Spec\n\\* fast\n", "scenario cfg") in after
    assert "````" not in after
    assert f"/{BILLING_FILL}" not in after  # the Fill is the agent's, never shown as MAGE's


async def test_the_grader_is_shown_the_modules_mage_generates_as_the_checker_is_given_them(
    tmp_path: Path,
) -> None:
    derivation = await specify_world(
        tmp_path, generates=writing_billing, evidence=("specification",)
    )
    derivation.agents.grades = True
    named = f"{BILLING_FILL_TEXT.removesuffix('====\n')}{SCENARIO}fast\n====\n"
    derivation.script(BILLING_SPEC, attempting(((BILLING_FILL, named),)))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    (checked,) = counted(derivation).checked_files
    (graded,) = derivation.agents.graded_by[BILLING_SPEC]
    assert graded.count(SHOWN_GENERATED) == 1
    assert pointer(BILLING_STATE, checked[BILLING_STATE], "generated state module") in graded
    assert pointer(BILLING_RUN, checked[BILLING_RUN], "generated run module") in graded
    assert "````" not in graded


async def test_a_specification_turn_with_nothing_generated_is_told_so_and_its_grader_too(
    tmp_path: Path,
) -> None:
    derivation = await specify_world(
        tmp_path, generates=lambda given: (), evidence=("specification",)
    )
    derivation.agents.grades = True
    derivation.script(BILLING_SPEC, attempting(()))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    nothing = f"{GENERATED_TITLE}\nMAGE generates no module for this piece of work."
    assert nothing in given(derivation, BILLING_SPEC)
    (graded,) = derivation.agents.graded_by[BILLING_SPEC]
    assert nothing in graded


async def test_a_turn_that_generates_nothing_hands_the_grader_no_module_of_mages(
    derivation: Derivation,
) -> None:
    derivation.agents.grades = True

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert all(
        GENERATED_TITLE not in text
        for texts in derivation.agents.graded_by.values()
        for text in texts
    )


STUB_ONLY = "AgentNext == FALSE\n===="
"""A fragment of the stub that no Fill of the script holds: the stand-in checker leaves Billing's
generated step untaken for it, as the real one does a stub's (its guards say nothing)."""
NOTHING_FILL = (
    "---- MODULE BillingFill ----\nEXTENDS BillingState\n"
    '\\* @nothing "Billing only hands an invoice back: nothing to check step by step."\n'
    "agentVars == <<>>\nAgentInit == TRUE\nAgentNext == FALSE\n\n====\n"
)


def deleting_the_fill(request: TurnRequest) -> ScriptedTurn:
    """The agent deletes the stub MAGE wrote and ends its turn with no Fill."""
    (request.checkout / BILLING_FILL).unlink()
    return ScriptedTurn(result=satisfied({"summary": "Nothing to write."}))


def keeping_the_stub(request: TurnRequest) -> ScriptedTurn:
    """The agent writes nothing: the stub MAGE wrote is all its Fill holds."""
    return ScriptedTurn(result=satisfied({"summary": "Nothing to write."}))


async def ends_with_no_fill(
    tmp_path: Path, first: Callable[[TurnRequest], ScriptedTurn]
) -> Derivation:
    derivation = await specify_world(
        tmp_path, generates=writing_billing, pattern="/{path}/*Fill.tla"
    )
    derivation.agents.grades = True
    counted(derivation).runs_when.append((STUB_ONLY, a_run(coverage={"IssueInvoice_issue": 0})))
    derivation.script(BILLING_SPEC, first)
    derivation.script(f"{BILLING_SPEC}#verify1", attempting(((BILLING_FILL, BILLING_FILL_TEXT),)))
    return derivation


@pytest.mark.parametrize(
    "first",
    [
        pytest.param(deleting_the_fill, id="the stub deleted"),
        pytest.param(keeping_the_stub, id="the stub kept"),
    ],
)
async def test_a_turn_that_ends_with_no_fill_of_its_own_is_sent_back_for_it(
    tmp_path: Path, first: Callable[[TurnRequest], ScriptedTurn]
) -> None:
    derivation = await ends_with_no_fill(tmp_path, first)

    run = await derivation.run()

    assert run.error is None, run.error.detail if run.error else ""
    (graded, *_) = derivation.agents.graded_by[BILLING_SPEC]
    mine = graded.split("In files you may not write", 1)[0]
    assert f"spec-step-unreached {BILLING_FILL}: " in mine  # the grader's split is the gate's
    back = derivation.requests[f"{BILLING_SPEC}#verify1"].message
    assert f"spec-step-unreached {BILLING_FILL}: " in back
    assert (await merged_specs(derivation))[BILLING_FILL] == BILLING_FILL_TEXT


async def test_a_fill_that_says_nothing_with_a_reason_ends_the_turn(tmp_path: Path) -> None:
    derivation = await ends_with_no_fill(tmp_path, attempting(((BILLING_FILL, NOTHING_FILL),)))

    run = await derivation.run()

    assert run.error is None, run.error.detail if run.error else ""
    assert derivation.agents.checked_by[BILLING_SPEC] == ["0 problems"]
    assert f"{BILLING_SPEC}#verify1" not in derivation.turns
    assert (await merged_specs(derivation))[BILLING_FILL] == NOTHING_FILL


BILLING_LEDGER = "Bookshop/Billing/Ledger.tla"


def writing_billing_and_a_ledger(given: GenerateInput) -> tuple[SpecFile, ...]:
    """`writing_billing`, and a module of no Fill's that code writes beside Billing's, as it
    writes a piece's modules in its part's folder: a problem in it lies in it, not in a Fill."""
    made = writing_billing(given)
    if not made:
        return ()
    return (*made, SysmlDocument(BILLING_LEDGER, "---- MODULE Ledger ----\n====\n"))


async def test_the_grader_is_handed_a_problem_in_a_generated_file_as_set_aside_as_the_gate_is(
    tmp_path: Path,
) -> None:
    derivation = await specify_world(
        tmp_path, generates=writing_billing_and_a_ledger, pattern="/{path}/*.tla"
    )
    derivation.agents.grades = True
    breaking = "\\* breaks the ledger\n"
    error = SpecProblem(BILLING_LEDGER, 1, "Unknown operator")
    counted(derivation).refused_when.append((breaking, (error,)))
    derivation.script(
        BILLING_SPEC,
        lambda request: ScriptedTurn(
            attempts=(((BILLING_FILL, BILLING_FILL_TEXT + breaking),),),
            result=TurnResult("failed", None, "stop here", Usage(prompts=1)),
        ),
    )

    await derivation.run()

    # the pattern reaches the ledger, which code writes: the gate sets its problem aside
    (graded,) = derivation.agents.graded_by[BILLING_SPEC]
    assert graded.startswith(
        f"{GRADING_CHECKS_TITLE}\nIn your files:\n0 problems\n"
        "In files you may not write (set aside: the agent that owns each answers for it):\n"
        f"spec-invalid {BILLING_LEDGER}:1: Unknown operator"
    ), graded


CHECKOUT_FOLDER = "Bookshop/Payments"
PAYMENTS_SPEC = "specify/Bookshop/Payments/specify.after.0"


def checkouts_texts() -> tuple[FileWrite, ...]:
    """Checkout's three specification files: a module with nothing generated to tie but itself."""
    return (
        (f"{CHECKOUT_FOLDER}/CheckoutState.tla", "---- MODULE CheckoutState ----\n====\n"),
        (
            f"{CHECKOUT_FOLDER}/Checkout.tla",
            "---- MODULE Checkout ----\nEXTENDS CheckoutFill\n"
            "\\* @model Checkout Payments::Checkout\n====\n",
        ),
        (
            f"{CHECKOUT_FOLDER}/CheckoutFill.tla",
            "---- MODULE CheckoutFill ----\nEXTENDS CheckoutState\n"
            "agentVars == <<>>\nAgentInit == TRUE\nAgentNext == FALSE\n====\n",
        ),
    )


def paymentss_generated(given: GenerateInput) -> tuple[SpecFile, ...]:
    """What code writes in Payments' turn for Checkout, the piece Payments models in place: its
    modules lie in Payments' own folder, beside Payments' files."""
    if given.part.path != "Bookshop/Payments":
        return ()
    return tuple(SysmlDocument(path, text) for path, text in checkouts_texts()[:2])


async def test_a_piece_modelled_in_place_is_checked_in_its_parts_own_turn(tmp_path: Path) -> None:
    derivation = await specify_world(
        tmp_path, generates=paymentss_generated, pattern="/{path}/*Fill.tla"
    )
    _, _, fill = checkouts_texts()
    counted(derivation).runs_when.append(("never ends", a_run("Checkout", "incomplete")))
    slow = (fill[0], fill[1] + "\\* never ends\n")
    derivation.script(PAYMENTS_SPEC, attempting((slow,)))
    derivation.script(f"{PAYMENTS_SPEC}#verify1", attempting((fill,)))

    run = await derivation.run()

    assert run.error is None, run.error.detail if run.error else ""
    (checked, *_) = derivation.agents.checked_by[PAYMENTS_SPEC]
    assert checked.startswith(f"spec-check-incomplete {CHECKOUT_FOLDER}/CheckoutFill.tla")
    assert derivation.models.merges_of(PAYMENTS_SPEC) == [True]


def checkout_beside_a_leaf_not_followed(given: GenerateInput) -> tuple[SpecFile, ...]:
    """What code writes in Payments' turn when its second leaf is not followed: the files of
    Checkout, the leaf that is, and none for the other."""
    return paymentss_generated(given)


async def test_the_leaf_that_is_followed_gets_its_files_written_beside_one_that_is_not(
    tmp_path: Path,
) -> None:
    derivation = await specify_world(
        tmp_path, generates=checkout_beside_a_leaf_not_followed, pattern="/{path}/*Fill.tla"
    )
    derivation.script(PAYMENTS_SPEC, attempting((checkouts_texts()[2],)))

    run = await derivation.run()

    assert run.error is None, run.error.detail if run.error else ""
    merged = await merged_specs(derivation)
    assert f"{CHECKOUT_FOLDER}/Checkout.tla" in merged
    assert f"{CHECKOUT_FOLDER}/CheckoutState.tla" in merged
    assert not any("Cart" in path for path in merged)


# --- the computed verdicts pass (plan g4.18) -----------------------------------------------------


async def test_a_computed_stage_is_given_the_specifications_the_checks_hold(
    tmp_path: Path,
) -> None:
    given: list[SpecInputs | None] = []

    def recording(
        facts: ModelFacts, model: Sequence[SysmlDocument], specs: SpecInputs | None
    ) -> Sequence[SysmlDocument]:
        given.append(specs)
        return ()

    specify = Pass("specify", ("specify",), "every part", order="all at once")
    derivation = Derivation(
        tmp_path,
        stages={
            **STAGES,
            "specify": specify_stage(),
            "record": computed_stage("record", recording),
        },
        recipe=Recipe((*STRUCTURE_RECIPE.passes, specify, Pass("record", ("record",), "root"))),
        relations=(TESTS_BILLING,),
        tests=frozenset({BILLING_TEST}),
        specs=CountedSpecs(),
    )
    await derivation.start()
    derivation.script(BILLING_SPEC, attempting(billing_spec()))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    (specs,) = given
    assert specs is not None
    assert [(part.module, [r.config for r in part.runs]) for part in specs.parts] == [
        ("Billing", ["Billing"])
    ]
    assert counted(derivation).checks == ["Billing"]  # the run the turn's checks made, kept


async def test_a_computed_stage_after_a_pass_that_specifies_is_given_specifications_with_no_fill(
    tmp_path: Path,
) -> None:
    """Given and empty: no part has a Fill. Before any pass that specifies, none is given."""
    given: list[SpecInputs | None] = []

    def recording(
        facts: ModelFacts, model: Sequence[SysmlDocument], specs: SpecInputs | None
    ) -> Sequence[SysmlDocument]:
        given.append(specs)
        return ()

    specify = Pass("specify", ("specify",), "every part", order="all at once")
    derivation = Derivation(
        tmp_path,
        stages={
            **STAGES,
            "specify": specify_stage(),
            "record": computed_stage("record", recording),
        },
        recipe=Recipe((*STRUCTURE_RECIPE.passes, specify, Pass("record", ("record",), "root"))),
        specs=CountedSpecs(),
    )
    await derivation.start()

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    (specs,) = given
    assert specs is not None
    assert specs.parts == ()
    assert counted(derivation).checks == []  # nothing to read or run


async def test_a_computed_stage_before_any_pass_that_specifies_is_given_no_specifications(
    tmp_path: Path,
) -> None:
    given: list[SpecInputs | None] = []

    def recording(
        facts: ModelFacts, model: Sequence[SysmlDocument], specs: SpecInputs | None
    ) -> Sequence[SysmlDocument]:
        given.append(specs)
        return ()

    derivation = await computed_world(tmp_path, computed_stage("views", recording))

    await derivation.run()

    assert given == [None]


async def test_the_real_views_stage_after_a_pass_that_specifies_is_given_the_specifications(
    tmp_path: Path,
) -> None:
    """The views pass's compute is `views_documents`; the runner gives it the specifications
    (so a mark counts), as for any computed stage from the specification pass on."""
    given: list[SpecInputs | None] = []

    def recording(
        facts: ModelFacts, model: Sequence[SysmlDocument], specs: SpecInputs | None
    ) -> Sequence[SysmlDocument]:
        given.append(specs)
        return views_documents(facts, model, specs)

    specify = Pass("specify", ("specify",), "every part", order="all at once")
    derivation = Derivation(
        tmp_path,
        stages={
            **STAGES,
            "specify": specify_stage(),
            "views": replace(STAGES["views"], needs=frozenset(), compute=recording),
        },
        recipe=Recipe((*STRUCTURE_RECIPE.passes, specify, Pass("views", ("views",), "root"))),
        specs=CountedSpecs(),
    )
    await derivation.start()

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED, run.error
    (specs,) = given
    assert specs is not None


async def test_a_way_in_the_specification_pass_never_saw_is_stated_not_ended_on(
    tmp_path: Path,
) -> None:
    """A computed pass has no agent to send back, so the verdicts pass states, with a reason,
    every way in the specification pass left with no specification: here a stand-in stage of the
    verdicts pass writes a way in that the specification pass never saw, and the final checks
    find no `spec-missing` of it (the run fails for the stand-in's other faults)."""
    performing = BILLING.replace("package Billing {\n", f"package Billing {{\n{BILLINGS_WAY_IN}")
    performing = performing.replace(
        "    part def Billing {\n", f"    part def Billing {{\n{BILLING_PERFORMS}"
    )
    perform = computed_stage("perform", writing(SysmlDocument(BILLING_FILE, performing)))
    specifies = replace(specify_stage(), gives=frozenset({"specification"}))
    specify = Pass("specify", ("specify",), "every part", order="all at once")
    derivation = Derivation(
        tmp_path,
        stages={**STAGES, "specify": specifies, "perform": perform},
        recipe=Recipe(
            (
                *STRUCTURE_RECIPE.passes,
                specify,
                Pass("verdicts", ("perform", "verdicts"), "root"),
            )
        ),
        specs=CountedSpecs(),
    )
    await derivation.start()

    run = await derivation.run()

    assert run.status is RunStatus.FAILED
    assert run.error is not None
    assert run.error.type == "derive-computed-invalid"
    assert "spec-missing" not in run.error.detail


# --- the views of the model in the final checks --------------------------------------------------

EMPTY_VIEW = """\
package BookshopViews {
    package Nothing { }
    view empty : StandardViewDefinitions::GeneralView {
        expose BookshopViews::Nothing::*;
        render Views::asTreeDiagram;
    }
}
"""
REFUSED_VIEW = """\
package BookshopViews {
    view refused : StandardViewDefinitions::GeneralView {
        expose Bookshop::Bookshop;
        render Views::asTextualNotation;
    }
}
"""


def renders(derivation: Derivation) -> list[str]:
    return [call for call in derivation.calls if call.startswith("render ")]


async def test_the_final_checks_render_each_view_of_the_model_and_a_model_without_none(
    tmp_path: Path,
) -> None:
    derivation = await computed_world(tmp_path, computed_stage("views", views_documents))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    # the system pass's model holds no view, so only the views pass's final checks render; the
    # system turn's scaffold wrote `BookshopContext`, so the context has views of its own
    assert renders(derivation) == [
        "render BookshopViews::context",
        "render BookshopViews::insideBookshop",
        "render BookshopViews::insideBookshopContext",
        "render BookshopViews::parts",
    ]
    assert "view parts" in await published_text(derivation, VIEWS_FILE)


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        (EMPTY_VIEW, "view-empty BookshopViews::empty"),
        (REFUSED_VIEW, "view-unrendered BookshopViews::refused"),
    ],
    ids=["empty", "refused"],
)
async def test_a_view_the_final_checks_cannot_draw_fails_its_computed_pass(
    tmp_path: Path, text: str, problem: str
) -> None:
    views = computed_stage("views", writing(SysmlDocument(VIEWS_FILE, text)))
    derivation = await computed_world(tmp_path, views)

    run = await derivation.run()

    assert run.status is RunStatus.FAILED
    assert run.error is not None
    assert run.error.type == "derive-computed-invalid"
    assert problem in run.error.detail
    assert await derivation.published() == ["version-1"]


async def test_a_view_in_an_agent_pass_is_rendered_by_its_final_checks_and_goes_back(
    tmp_path: Path,
) -> None:
    derivation = await probe_world(tmp_path, gives=frozenset({"views"}))
    fixed = EMPTY_VIEW.replace("BookshopViews::Nothing::*", "Bookshop::Bookshop")
    correction = "probe/Bookshop/probe.after.1"
    derivation.script(ROOT_PROBE, attempting(((VIEWS_FILE, EMPTY_VIEW),)))
    derivation.script(correction, attempting(((VIEWS_FILE, fixed),)))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert correction in derivation.requests  # the final checks sent the root back
    assert "render BookshopViews::empty" in renders(derivation)


# Every turn is gated: MAGE's own checks decide whether a turn merges (plan g1.8b)

GATED = (
    "Your work ended, and MAGE's exact checks found these problems in your own files. Fix each of "
    "them, then call `submit` again."
)
REPLACES = "Your new result replaces your last one"
GATEWAY_MODEL = "Bookshop/Payments/Gateway.sysml"
GATEWAY_UNDOCUMENTED = GATEWAY.replace("        doc /* Talks to the payment provider. */\n", "")
CUT: JsonValue = {"summary": "Cut off the gateway."}
REQUIREMENTS_TURN = "requirements/Bookshop/requirements.after.0"
NOT_A_USE_CASE = (
    "package BookshopRequirements {\n"
    '    @Mage::NotAUseCase { way = "Billing::IssueInvoice"; '
    'reason = "Only Payments calls it."; }\n'
    "}\n"
)


def cuts_off_an_undocumented_gateway(request: TurnRequest) -> ScriptedTurn:
    cut = payments_cut(request)
    payments, (path, _) = cut.attempts[0]
    return ScriptedTurn(attempts=((payments, (path, GATEWAY_UNDOCUMENTED)),), result=cut.result)


async def test_a_turn_left_only_with_its_stages_obligations_merges_with_them_stated_open(
    derivation: Derivation, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`mtk-dq6.55`: a stage joins the set of what may be left open with one line (here a
    stand-in code, `doc-missing`, for the structure stage); code states what the turn left in a
    record of the model beside the part's file, the checks drop it, and the turn merges with no
    round; the turn is not one that is put back."""
    monkeypatch.setitem(OWED_BY_STAGE, "structure", frozenset({"doc-missing"}))
    derivation.agents.opens = True
    derivation.script(PAYMENTS_CUT, cuts_off_an_undocumented_gateway)

    run = await derivation.run()

    assert run.error is None, (run.error, derivation.turns)
    assert run.status is RunStatus.SUCCEEDED
    assert f"{PAYMENTS_CUT}#verify1" not in derivation.turns
    request = derivation.requests[PAYMENTS_CUT]
    assert request.openable == frozenset({"doc-missing"})
    assert not request.puts_back
    opened = derivation.agents.opened[PAYMENTS_CUT]
    assert opened.ends
    [stated] = opened.stated
    assert stated.startswith("doc-missing Gateway::Gateway: ")
    records = await derivation.models.texts(REPO, derivation.run_id, suffixes=(RECORD_SUFFIX,))
    assert [(r.path, record_obligations([(r.path, r.text)])) for r in records] == [
        ("Bookshop/Payments.structure.before.0.open.json", (stated,))
    ]


async def test_a_record_of_what_was_left_open_rides_through_every_later_pass_and_the_views(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`mtk-dq6.55`: the record is a file of the model, published with it: the behavior,
    verification and requirements passes (with `published-changed`, the ids and the kept checks)
    and the computed views pass all run with it there, and the last version still holds it."""
    monkeypatch.setitem(OWED_BY_STAGE, "structure", frozenset({"doc-missing"}))
    derivation = Derivation(tmp_path, recipe=RECIPE)
    await derivation.start()
    derivation.agents.opens = True
    derivation.script(PAYMENTS_CUT, cuts_off_an_undocumented_gateway)

    run = await derivation.run()

    assert run.error is None, run.error
    assert [s.name for s in run.steps if s.status == "succeeded"] == [p.name for p in RECIPE.passes]
    latest = await derivation.models.current(REPO)
    assert latest is not None
    assert "Bookshop/Payments.structure.before.0.open.json" in {f.path for f in latest.texts}


def cuts_off_an_undocumented_gateway_without_the_usage(request: TurnRequest) -> ScriptedTurn:
    """Payments' cut, leaving out its usage of Gateway (which a scaffold adds after it), with
    Gateway undocumented."""
    cut = cuts_without_the_usage(request)
    payments, (path, _) = cut.attempts[0]
    return ScriptedTurn(attempts=((payments, (path, GATEWAY_UNDOCUMENTED)),), result=cut.result)


async def test_a_finished_piece_entered_again_keeps_what_code_stated_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A piece that ended with an obligation stated open, cut off after its agent ended and
    before its task was kept (in the scaffolds' write), is entered again: its result is kept, no
    session runs, and the record of what code stated open stays, so it merges with no round."""
    monkeypatch.setitem(OWED_BY_STAGE, "structure", frozenset({"doc-missing"}))
    derivation = await scaffolding_world(tmp_path, scaffolding(scaffolds=(piece_usages,)))
    derivation.agents.opens = True
    derivation.script(PAYMENTS_CUT, cuts_off_an_undocumented_gateway_without_the_usage)
    derivation.files.held_write = PAYMENTS_FILE  # the scaffolds' write, inside the turn's task
    await derivation.submit()
    async with asyncio.timeout(10):
        await derivation.files.wrote.wait()

    await derivation.jobs.restart(derivation.run_id)
    run = await derivation.wait()

    assert run.error is None, (run.error, derivation.turns)
    assert run.status is RunStatus.SUCCEEDED
    assert derivation.agents.entered.count(PAYMENTS_CUT) == 2  # entered again, not run again
    assert derivation.agents.asked.count(PAYMENTS_CUT) == 1
    assert f"{PAYMENTS_CUT}#verify1" not in derivation.turns
    [stated] = derivation.agents.opened[PAYMENTS_CUT].stated
    records = await derivation.models.texts(REPO, derivation.run_id, suffixes=(RECORD_SUFFIX,))
    assert [(r.path, record_obligations([(r.path, r.text)])) for r in records] == [
        ("Bookshop/Payments.structure.before.0.open.json", (stated,))
    ]


async def test_a_turn_left_with_more_than_its_stages_obligations_states_nothing_open(
    derivation: Derivation, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(OWED_BY_STAGE, "structure", frozenset({"pattern-matches-nothing"}))
    derivation.agents.opens = True
    correction = f"{PAYMENTS_CUT}#verify1"
    derivation.script(PAYMENTS_CUT, cuts_off_an_undocumented_gateway)
    derivation.script(correction, making(written(GATEWAY_MODEL, GATEWAY), result=CUT))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    opened = derivation.agents.opened[PAYMENTS_CUT]
    assert not opened.ends
    assert opened.blocking[0].startswith("doc-missing Gateway::Gateway: ")
    assert correction in derivation.turns  # today's path: the gate's round


async def test_a_cutting_turn_that_leaves_a_problem_in_its_own_files_gets_a_round_and_merges_clean(
    derivation: Derivation,
) -> None:
    correction = f"{PAYMENTS_CUT}#verify1"
    derivation.script(PAYMENTS_CUT, cuts_off_an_undocumented_gateway)  # its grader satisfied
    derivation.script(correction, making(written(GATEWAY_MODEL, GATEWAY), result=CUT))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert [turn for turn in derivation.turns if turn.startswith(PAYMENTS_CUT)] == [
        PAYMENTS_CUT,
        correction,
    ]
    turn, round_ = derivation.requests[PAYMENTS_CUT], derivation.requests[correction]
    (checked,) = derivation.agents.checked_by[PAYMENTS_CUT]  # what its own tool answered
    assert checked.startswith("doc-missing Gateway::Gateway: ")
    assert sent_back(round_.message) == f"{GATED}\n\n{checked}"  # the gate saw the same
    assert REPLACES not in round_.message  # a cut's result names no piece to do again
    assert (round_.thread_id, round_.checkout) == (turn.thread_id, turn.checkout)
    # the piece file the turn itself created stays its own to write in the round
    assert (
        round_.writable
        == turn.writable
        == ("/Bookshop/Payments.sysml", "/Bookshop/Payments/*.sysml")
    )
    assert derivation.models.merges_of(PAYMENTS_CUT) == [True]
    assert "Talks to the payment provider." in await published_text(derivation, GATEWAY_MODEL)


async def test_a_system_turn_that_leaves_a_problem_gets_a_round_before_the_final_checks(
    derivation: Derivation,
) -> None:
    correction = f"{SYSTEM_TURN}#verify1"
    derivation.script(SYSTEM_TURN, with_a_typo)  # its grader satisfied though a pattern is wrong
    derivation.script(
        correction,
        making(
            lambda r: edited(r, BILLING_FILE, ("services/biling.py", "services/billing.py")),
            result={"summary": "Fixed the pattern."},
        ),
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.turns[:2] == [SYSTEM_TURN, correction]
    threads = derivation.agents.threads
    assert threads[correction] == threads[SYSTEM_TURN]
    message = sent_back(derivation.requests[correction].message)
    assert message.startswith(GATED)
    assert "pattern-matches-nothing Billing::Billing" in message
    assert "system/Bookshop/system.before.1" not in derivation.turns  # the final checks are clean
    assert derivation.models.merges_of(SYSTEM_TURN) == [True]
    assert await derivation.published() == ["version-1", "version-2"]


EXTRA_PORT = "    port def ExtraPort {\n        doc /* An extra port. */\n"


def with_a_port_carrying(
    element_id: Callable[[TurnRequest], str],
) -> Callable[[TurnRequest], FileWrite]:
    """An edit of Billing's file that adds a port definition with the `ElementId` that
    `element_id` gives."""

    def edit(request: TurnRequest) -> FileWrite:
        annotation = f'        @IdentityMetadata::ElementId {{ id = "{element_id(request)}"; }}\n'
        return edited(
            request,
            BILLING_FILE,
            ("package Billing {\n", "package Billing {\n" + EXTRA_PORT + annotation + "    }\n"),
        )

    return edit


def billings_id(request: TurnRequest) -> str:
    """The `ElementId` MAGE gave `Billing::Billing` after the system pass."""
    text = (request.checkout / BILLING_FILE).read_text(encoding="utf-8")
    found = re.search(r'part def Billing \{.*?ElementId \{ id = "([^"]+)"', text, re.DOTALL)
    assert found is not None, "Billing has no id after the system pass"
    return found.group(1)


def without_the_extra_port(request: TurnRequest) -> FileWrite:
    text = (request.checkout / BILLING_FILE).read_text(encoding="utf-8")
    start = text.index(EXTRA_PORT)
    return BILLING_FILE, text[:start] + text[text.index("    }\n", start) + len("    }\n") :]


async def test_a_turn_that_writes_an_id_gets_a_round_and_merges_once_it_is_taken_out(
    derivation: Derivation,
) -> None:
    correction = f"{BILLING_CUT}#verify1"
    derivation.script(
        BILLING_CUT, making(with_a_port_carrying(lambda request: "made-up"), result=WHOLE)
    )
    derivation.script(correction, making(without_the_extra_port, result=WHOLE))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    message = derivation.requests[correction].message
    assert "id-written made-up: " in message
    assert "Billing::ExtraPort" in message
    assert f"{BILLING_CUT}#verify2" not in derivation.turns  # the second round was clean
    assert derivation.models.merges_of(BILLING_CUT) == [False]  # taken out, it changed nothing
    assert "ExtraPort" not in await published_text(derivation, BILLING_FILE)


async def test_a_turn_that_puts_an_id_of_the_run_on_a_second_element_gets_a_round_for_it(
    derivation: Derivation,
) -> None:
    correction = f"{BILLING_CUT}#verify1"
    derivation.script(BILLING_CUT, making(with_a_port_carrying(billings_id), result=WHOLE))
    derivation.script(correction, making(without_the_extra_port, result=WHOLE))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    message = derivation.requests[correction].message
    assert "id-moved " in message
    assert "Billing::Billing" in message
    assert "id-written" not in message
    assert "ExtraPort" not in await published_text(derivation, BILLING_FILE)


async def test_a_verification_turn_whose_problem_lies_in_another_parts_file_merges_with_no_round(
    tmp_path: Path,
) -> None:
    derivation = await probe_world(tmp_path)
    root_again = "probe/Bookshop/probe.after.1"  # the root, run again by the final checks
    derivation.script(
        BILLING_PROBE,
        making(written(VERIFICATION_FILE, "package Payments { }\n"), result={"summary": "Done."}),
    )
    derivation.script(root_again, stop_here)

    await derivation.run()

    (checked,) = derivation.agents.checked_by[BILLING_PROBE]
    assert checked.startswith(
        f"invalid {PAYMENTS_FILE}:1: Payments is declared more than once in its namespace"
    )
    assert f"{BILLING_PROBE}#verify1" not in derivation.turns
    assert derivation.models.merges_of(BILLING_PROBE) == [True]
    assert root_again in derivation.turns  # the final checks hold it, and send the root back


async def requirements_world(folder: Path) -> Derivation:
    """The structure and behavior passes, then the real requirements stage at the root, where
    Billing has a way in that no use case covers."""
    requirements = replace(STAGES["requirements"], needs=frozenset({"structure"}))
    derivation = Derivation(
        folder,
        stages={**STAGES, "requirements": requirements},
        recipe=Recipe(
            (
                *STRUCTURE_RECIPE.passes,
                RECIPE.passes[2],
                Pass("requirements", ("requirements",), "root", share_conversation=False),
            )
        ),
    )
    derivation.files.kept = CODE
    derivation.script(SYSTEM_TURN, system_with_its_outside)
    billing_adds_its_way_in(derivation)
    await derivation.start()
    return derivation


async def test_a_requirements_turn_is_sent_back_for_a_way_in_that_lies_in_a_parts_file(
    tmp_path: Path,
) -> None:
    derivation = await requirements_world(tmp_path)
    correction = f"{REQUIREMENTS_TURN}#verify1"
    derivation.script(REQUIREMENTS_TURN, making(result={"summary": "No use case yet."}))
    derivation.script(
        correction,
        making(written(REQUIREMENTS_FILE, NOT_A_USE_CASE), result={"summary": "Stated."}),
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert "way-in-uncovered Billing::IssueInvoice: " in derivation.requests[correction].message
    assert derivation.models.merges_of(REQUIREMENTS_TURN) == [True]


async def test_a_turn_entered_again_after_a_kill_between_its_gate_and_its_merge_merges_once(
    derivation: Derivation,
) -> None:
    derivation.models.held_close = PAYMENTS_CUT
    await derivation.submit()
    async with asyncio.timeout(10):
        await derivation.models.closing.wait()

    await derivation.jobs.restart(derivation.run_id)
    run = await derivation.wait()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.agents.entered.count(PAYMENTS_CUT) == 1  # nothing is asked again
    assert derivation.tasks_run.count(f"{PAYMENTS_CUT}/verify.0") == 1
    assert derivation.tasks_run.count(f"{PAYMENTS_CUT}/merge") == 2  # cut off, then again
    assert derivation.models.merges_of(PAYMENTS_CUT) == [True]


async def test_every_turn_of_a_run_is_asked_gated_and_merged_as_three_tasks(
    tmp_path: Path,
) -> None:
    derivation = Derivation(tmp_path, recipe=RECIPE)
    await derivation.start()

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert len(derivation.turns) > 8  # every agent pass has turns
    for turn in derivation.turns:
        tasks = [
            key
            for key in derivation.tasks_run
            if (key == turn or key.startswith(f"{turn}/")) and key != f"{turn}/needed"
        ]
        assert tasks == [turn, f"{turn}/verify.0", f"{turn}/merge"]


# A part's crossings, for the exact checks (`part_crossings`).

_CROSSING_ELEMENTS = (
    ("Bookshop::Bookshop", "Bookshop.sysml", ()),
    ("Billing::Billing", "Bookshop/Billing.sysml", ("services/billing.py",)),
    ("Payments::Payments", "Bookshop/Payments.sysml", ("services/payments/**",)),
    ("Payments::Checkout", "Bookshop/Payments.sysml", ("services/payments/*.py",)),
    ("Gateway::Gateway", "Bookshop/Payments/Gateway.sysml", ("services/payments/gateway/**",)),
)
_CROSSING_FILES = frozenset({document for _, document, _ in _CROSSING_ELEMENTS})


def _crossing_facts(*, billing: tuple[str, ...] = ("services/billing.py",)) -> ModelFacts:
    return ModelFacts(
        tuple(
            ModelElement(
                name,
                "part def",
                document,
                "Documented.",
                None,
                billing if name == "Billing::Billing" else patterns,
                (),
            )
            for name, document, patterns in _CROSSING_ELEMENTS
        ),
        frozenset(),
    )


def _crossing_files(tmp_path: Path) -> tuple[FakeRunFiles, FrozenIndex]:
    def relation(source: str, kind: str, target: str) -> RelationExample:
        return RelationExample(source, "s()", kind, target, "t()")

    code = {
        "services/billing.py",
        "services/payments/api.py",
        "services/payments/gateway/client.py",
        "main.py",
        "tests/test_payments.py",
    }
    digests = {p: hashlib.sha256(b"").hexdigest() for p in sorted(code)}
    files = FakeRunFiles(
        tmp_path,
        code=code,
        kept=code,
        tests={"tests/test_payments.py"},
        relations=(
            relation("services/payments/api.py", "calls", "services/billing.py"),
            relation("services/payments/gateway/client.py", "inherits", "services/billing.py"),
            relation("main.py", "calls", "services/payments/api.py"),
            relation("tests/test_payments.py", "calls", "services/payments/api.py"),
            relation("tests/test_payments.py", "calls", "services/billing.py"),
        ),
        digests=digests,
    )
    frozen = FrozenIndex(
        "v1",
        frozenset(code),
        frozenset(code),
        tmp_path / "graph.json",
        tmp_path / "report.md",
        {},
        frozenset({"tests/test_payments.py"}),
        digests=digests,
    )
    return files, frozen


async def test_part_crossings_gives_each_parts_crossings_and_its_own_agent_pieces_files(
    tmp_path: Path,
) -> None:
    files, frozen = _crossing_files(tmp_path)

    found = await part_crossings(files, _crossing_facts(), _CROSSING_FILES, frozen, only=None)

    assert [(p.part, p.path) for p in found] == [
        ("Billing::Billing", "Bookshop/Billing"),
        ("Gateway::Gateway", "Bookshop/Payments/Gateway"),
        ("Payments::Payments", "Bookshop/Payments"),
    ]
    billing, gateway, payments = found
    assert [(c.other, c.outward) for c in payments.crossings] == [
        ("Billing::Billing", True),
        (NO_PART, False),
    ]
    assert payments.crossings[0].counts == (("calls", 1), ("inherits", 1))
    assert payments.own_agent == {
        "Gateway::Gateway": frozenset({"services/payments/gateway/client.py"})
    }
    assert [(c.other, c.outward) for c in billing.crossings] == [("Payments::Payments", False)]
    assert billing.own_agent == {}
    assert [(c.other, c.outward) for c in gateway.crossings] == [("Billing::Billing", True)]


async def test_part_crossings_gives_only_the_part_named(tmp_path: Path) -> None:
    files, frozen = _crossing_files(tmp_path)

    found = await part_crossings(
        files, _crossing_facts(), _CROSSING_FILES, frozen, only="Billing::Billing"
    )

    assert [p.part for p in found] == ["Billing::Billing"]


async def test_a_part_whose_patterns_match_no_code_has_no_crossing(tmp_path: Path) -> None:
    files, frozen = _crossing_files(tmp_path)
    facts = _crossing_facts(billing=("services/billing/**",))

    (billing,) = await part_crossings(
        files, facts, _CROSSING_FILES, frozen, only="Billing::Billing"
    )

    assert billing.crossings == ()


async def test_a_test_file_is_in_no_group_of_a_parts_crossings(tmp_path: Path) -> None:
    files, frozen = _crossing_files(tmp_path)

    found = await part_crossings(files, _crossing_facts(), _CROSSING_FILES, frozen, only=None)

    every_file = {
        file
        for part in found
        for crossing in part.crossings
        for example in crossing.examples
        for file in (example.source_file, example.target_file)
    }
    assert "tests/test_payments.py" not in every_file


def a_system_with_pieces() -> tuple[ModelFacts, frozenset[str]]:
    """Bookshop (Payments, Billing); Payments (Checkout in its file, Gateway in one of its own)."""
    files = {
        "Bookshop::Bookshop": ("Bookshop.sysml", ()),
        "Billing::Billing": ("Bookshop/Billing.sysml", ("services/billing.py",)),
        "Payments::Payments": ("Bookshop/Payments.sysml", ("services/payments/**",)),
        "Payments::Checkout": ("Bookshop/Payments.sysml", ("services/payments/api.py",)),
        "Gateway::Gateway": (
            "Bookshop/Payments/Gateway.sysml",
            ("services/payments/gateway.py",),
        ),
    }
    elements = tuple(
        ModelElement(name, "part def", document, "Documented.", None, patterns, ())
        for name, (document, patterns) in files.items()
    )
    paths = frozenset(document for document, _ in files.values())
    return ModelFacts(elements, frozenset()), paths


async def separations_needed(
    tmp_path: Path, *, only: str | None = None
) -> dict[str, tuple[tuple[str, str], ...]]:
    facts, paths = a_system_with_pieces()
    calls = (
        RelationExample(
            "services/payments/api.py", "charge()", "calls", "services/payments/gateway.py", "pay()"
        ),
        RelationExample(
            "services/payments/api.py", "charge()", "calls", "services/billing.py", "invoice()"
        ),
    )
    files = FakeRunFiles(
        tmp_path,
        code=CODE,
        relations=calls,
        digests={p: hashlib.sha256(b"").hexdigest() for p in sorted(CODE)},
    )
    frozen = await files.freeze(REPO, RUN)
    found = await part_separations(files, facts, paths, frozen, only=only)
    return {given.part.part: given.needed for given in found}


async def test_the_pairs_needing_a_reason_are_over_the_systems_code_and_a_parts_own(
    tmp_path: Path,
) -> None:
    assert await separations_needed(tmp_path) == {
        "Bookshop::Bookshop": (("Billing::Billing", "Payments::Payments"),),
        "Payments::Payments": (("Gateway::Gateway", "Payments::Checkout"),),
    }


async def test_the_pairs_that_need_a_reason_can_be_asked_for_one_part(tmp_path: Path) -> None:
    assert await separations_needed(tmp_path, only="Payments::Payments") == {
        "Payments::Payments": (("Gateway::Gateway", "Payments::Checkout"),)
    }


# A turn with nothing to do is skipped (plan g2, T15)

BILLING_CONNECT = "structure/Bookshop/Billing/structure.after.0"
GATEWAY_CUT = "structure/Bookshop/Payments/Gateway/structure.before.0"
GATEWAY_CONNECT = "structure/Bookshop/Payments/Gateway/structure.after.0"
GATEWAY_IN_PLACE = """\
    part def Gateway {
        doc /* Talks to the payment provider. */
        @Mage::Realization { path = "services/payments/gateway.py"; }
    }
"""
NOTHING_TO_CONNECT = "The part Bookshop/Billing has no pieces, so there is nothing to connect."
NO_TESTS_OF_ITS_OWN = "The part Bookshop/Payments has no test file of its own."
NO_TESTS_OF_THE_SYSTEMS = "The system Bookshop has no test file that reaches no part."
NOTHING_TO_COVER = (
    "The model has no action definition and the repository no document, so there is nothing to "
    "cover."
)


def payments_cut_in_place(request: TurnRequest) -> ScriptedTurn:
    """Payments' cut with both its pieces modelled in place, in its own file."""
    payments = edited(
        request,
        PAYMENTS_FILE,
        ("package Payments {\n", "package Payments {\n" + CHECKOUT + GATEWAY_IN_PLACE),
        (
            PAYMENTS_REALIZATION,
            PAYMENTS_REALIZATION
            + "        part checkout : Checkout;\n        part gateway : Gateway;\n",
        ),
    )
    return ScriptedTurn(attempts=((payments,),), result=satisfied({"summary": "Cut in place."}))


def probes_asked(derivation: Derivation) -> set[str]:
    return {turn for turn in derivation.turns if turn.startswith("probe/")}


def without_the_seed_test(derivation: Derivation) -> None:
    """The probe world with no test file that reaches no part."""
    tests = frozenset({BILLING_TEST, GATEWAY_TEST})
    derivation.files.kept = KEPT | tests
    derivation.files.code = CODE | tests
    derivation.files.tests = tests


def without_a_document(derivation: Derivation) -> None:
    """The probe world with no kept file that is neither code nor the model's."""
    derivation.files.kept = derivation.files.code


async def test_a_part_modelled_whole_is_never_asked_to_connect_and_its_flow_ends_with_its_cut(
    derivation: Derivation,
) -> None:
    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    for cut, connect in ((BILLING_CUT, BILLING_CONNECT), (GATEWAY_CUT, GATEWAY_CONNECT)):
        assert connect not in derivation.agents.entered
        assert len(derivation.models.merges_of(cut)) == 1  # the flow's last merge is its cut's
        assert derivation.models.merges_of(connect) == []
        assert f"{connect}/needed" in derivation.tasks_run
        assert f"{connect}/verify.0" not in derivation.tasks_run
        assert f"{connect}/merge" not in derivation.tasks_run
    assert PAYMENTS_CONNECT in derivation.turns  # Gateway is a piece of its own
    assert derivation.task_results[f"{ROOT_CONNECT}/needed"] == ""  # the root always connects
    assert ROOT_CONNECT in derivation.turns


async def test_a_part_with_its_pieces_in_place_is_asked_to_connect(
    derivation: Derivation,
) -> None:
    derivation.script(PAYMENTS_CUT, payments_cut_in_place)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert PAYMENTS_CONNECT in derivation.turns
    assert not [turn for turn in derivation.turns if "/Payments/Gateway/" in turn]


async def test_a_skipped_turn_is_logged_with_why_it_has_nothing_to_do(
    derivation: Derivation, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="mage_modeling.derivation.turns")

    await derivation.run()

    assert derivation.task_results[f"{BILLING_CONNECT}/needed"] == NOTHING_TO_CONNECT
    assert f"The turn {BILLING_CONNECT} is skipped: {NOTHING_TO_CONNECT}" in caplog.messages


async def test_a_flow_resumed_after_a_kill_does_not_ask_a_skipped_turn(
    derivation: Derivation,
) -> None:
    await derivation.run_until(ROOT_CONNECT)  # every piece's flow ended, Billing's skip with it
    assert derivation.tasks_run.count(f"{BILLING_CONNECT}/needed") == 1

    await derivation.jobs.restart(derivation.run_id)
    derivation.agents.release(ROOT_CONNECT)
    run = await derivation.wait()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.tasks_run.count(f"{BILLING_CONNECT}/needed") == 1
    assert BILLING_CONNECT not in derivation.agents.entered


async def test_a_part_with_no_test_file_of_its_own_is_never_asked_for_its_cases(
    tmp_path: Path,
) -> None:
    derivation = await probe_world(tmp_path, runs_when="the part has test files")

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert probes_asked(derivation) == {BILLING_PROBE, GATEWAY_PROBE, ROOT_PROBE}
    assert derivation.task_results[f"{PAYMENTS_PROBE}/needed"] == NO_TESTS_OF_ITS_OWN


async def test_the_system_with_no_test_file_that_reaches_no_part_is_never_asked_for_its_cases(
    tmp_path: Path,
) -> None:
    derivation = await probe_world(tmp_path, runs_when="the part has test files")
    without_the_seed_test(derivation)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert probes_asked(derivation) == {BILLING_PROBE, GATEWAY_PROBE}
    assert derivation.task_results[f"{ROOT_PROBE}/needed"] == NO_TESTS_OF_THE_SYSTEMS


async def test_a_model_with_no_way_in_and_no_document_is_never_asked_to_cover_them(
    tmp_path: Path,
) -> None:
    derivation = await probe_world(tmp_path, runs_when="the model has ways in or documents")
    without_a_document(derivation)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert probes_asked(derivation) == set()
    assert derivation.task_results[f"{ROOT_PROBE}/needed"] == NOTHING_TO_COVER


async def test_a_model_with_no_way_in_and_only_non_document_kept_files_is_skipped(
    tmp_path: Path,
) -> None:
    derivation = await probe_world(tmp_path, runs_when="the model has ways in or documents")
    without_a_document(derivation)
    derivation.files.kept = derivation.files.kept | {
        ".gitignore",
        "LICENSE.txt",
        "requirements.txt",
        "build.xml",
        "favicon.png",
    }

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert probes_asked(derivation) == set()
    assert derivation.task_results[f"{ROOT_PROBE}/needed"] == NOTHING_TO_COVER


async def test_one_action_definition_is_a_way_in_to_cover(tmp_path: Path) -> None:
    derivation = await probe_world(
        tmp_path,
        runs_when="the model has ways in or documents",
        system=system_with_its_outside,
        behavior=True,
    )
    billing_adds_its_way_in(derivation)
    without_a_document(derivation)

    await derivation.run()

    assert ROOT_PROBE in probes_asked(derivation)


async def test_one_document_is_something_to_cover(tmp_path: Path) -> None:
    derivation = await probe_world(tmp_path, runs_when="the model has ways in or documents")

    await derivation.run()

    assert ROOT_PROBE in probes_asked(derivation)  # README.md


async def test_a_turn_whose_model_cannot_be_read_is_never_skipped(tmp_path: Path) -> None:
    derivation = await probe_world(tmp_path, runs_when="the model has ways in or documents")
    without_a_document(derivation)
    derivation.sysml.unreadable_in = "/needed"

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert ROOT_PROBE in probes_asked(derivation)
    assert BILLING_CONNECT in derivation.turns  # the structure pass's, read the same way


# A turn sent an instruction is never skipped, and no loop of the runner is endless (mtk-p6m.92)

ROOT_PROBE_AGAIN = "probe/Bookshop/probe.after.1"  # the root's turn, run again by the final checks
NOT_VERIFYING_ANY = (
    "package OtherVerification {\n"
    + "".join(
        f'    @Mage::NotVerifying {{ path = "{path}"; reason = "{REASON}"; }}\n'
        for path in (BILLING_TEST, GATEWAY_TEST, SEED_TEST)
    )
    + "}\n"
)


def message_of(found: JsonValue) -> str:
    """The message of a check's kept task result (the final checks' or a turn's gate)."""
    assert isinstance(found, dict)
    message = found["message"]
    assert isinstance(message, str)
    return message


async def test_a_turn_that_would_be_skipped_runs_when_the_final_checks_send_it_their_problems(
    tmp_path: Path,
) -> None:
    derivation = await probe_world(
        tmp_path,
        gives=frozenset({"verification"}),
        runs_when="the model has ways in or documents",
    )
    without_a_document(derivation)  # so every probe turn has nothing to cover, and is skipped
    derivation.script(
        ROOT_PROBE_AGAIN,
        attempting((("Bookshop/OtherVerification.sysml", NOT_VERIFYING_ANY),)),
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.task_results[f"{ROOT_PROBE}/needed"] == NOTHING_TO_COVER  # not sent one
    assert f"{ROOT_PROBE_AGAIN}/needed" not in derivation.tasks_run
    assert probes_asked(derivation) == {ROOT_PROBE_AGAIN}
    checks = message_of(derivation.task_results["probe/checks.0"])
    assert "test-untied (3 problems" in checks  # one block for the code (S1)
    assert f"\n  {SEED_TEST}" in checks
    assert message_of(derivation.task_results["probe/checks.1"]) == ""


async def test_a_turn_told_only_what_the_turn_before_it_has_seen_is_still_skipped(
    derivation: Derivation,
) -> None:
    """Billing, run again with an instruction, is cut again with it; its connecting turn is told
    it as seen, which is no instruction of its own, and Billing still has no pieces."""
    derivation.script(ROOT_CONNECT, connected(again=one_again("Billing", "Say what it bills.")))
    derivation.script("structure/Bookshop/Billing/structure.before.1", modelled_whole)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert "structure/Bookshop/Billing/structure.before.1" in derivation.turns
    billing_again = "structure/Bookshop/Billing/structure.after.1"
    assert derivation.task_results[f"{billing_again}/needed"] == NOTHING_TO_CONNECT
    assert billing_again not in derivation.agents.entered


def doing_nothing(result: JsonValue) -> Turn:
    """A turn whose agent writes nothing and ends satisfied with `result`."""
    return lambda request: ScriptedTurn(result=satisfied(result))


def the_system_pass(folder: Path) -> Derivation:
    return Derivation(folder, recipe=Recipe(RECIPE.passes[:1]))


def but_for(prefix: str, turn: Turn) -> Turn:
    """`turn` for every turn or round whose name starts with `prefix`; the toy's agents else."""
    return lambda request: (turn if request.message_id.startswith(prefix) else toy_turn)(request)


BILLING_TYPO = ("services/billing.py", "services/biling.py")
PAYMENTS_TYPO = ("services/payments/**", "services/paymens/**")


def system_with(*typos: tuple[str, str]) -> Turn:
    """The system turn with each `(right, wrong)` of `typos` in its files, its grader satisfied."""

    def play(request: TurnRequest) -> ScriptedTurn:
        scripted = system_turn(request)
        writes: list[FileWrite] = []
        for path, text in scripted.attempts[0]:
            for right, wrong in typos:
                text = text.replace(right, wrong)
            writes.append((path, text))
        return ScriptedTurn(result=scripted.result, attempts=(tuple(writes),))

    return play


def system_rounds_fixing_the_typo_in(fixed: int | None, derivation: Derivation) -> None:
    """The system turn with Billing's pattern matching no file, and every correction round
    leaving Billing's pattern matching no file with a typo of its own, so that no round ends with
    the problems of any earlier round (ruling R42), but round `fixed`, which writes the system
    right."""
    derivation.script(SYSTEM_TURN, with_a_typo)
    for n in range(1, MAX_ROUNDS + 1):
        typo = ("services/billing.py", f"services/billing{n}.py")
        derivation.script(f"{SYSTEM_TURN}#verify{n}", system_with(typo))
    if fixed is not None:
        derivation.script(f"{SYSTEM_TURN}#verify{fixed}", system_turn)


async def test_a_turn_whose_problem_no_round_clears_fails_the_run_saying_which_and_why(
    tmp_path: Path,
) -> None:
    derivation = the_system_pass(tmp_path)
    await derivation.start()
    system_rounds_fixing_the_typo_in(None, derivation)

    run = await derivation.run()

    assert run.status is RunStatus.FAILED
    assert run.error is not None
    assert run.error.type == "derive-turn-stuck"
    assert SYSTEM_TURN in run.error.detail
    assert f"{MAX_ROUNDS} times" in run.error.detail
    assert "pattern-matches-nothing Billing::Billing: " in run.error.detail
    assert f"{SYSTEM_TURN}#verify{MAX_ROUNDS}" in derivation.turns
    assert f"{SYSTEM_TURN}#verify{MAX_ROUNDS + 1}" not in derivation.turns
    assert f"{SYSTEM_TURN}/merge" not in derivation.tasks_run


async def test_a_turn_whose_last_round_before_the_guard_clears_its_problem_merges(
    tmp_path: Path,
) -> None:
    derivation = the_system_pass(tmp_path)
    await derivation.start()
    system_rounds_fixing_the_typo_in(MAX_ROUNDS, derivation)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.models.merges_of(SYSTEM_TURN) == [True]


async def test_a_correction_round_that_changes_nothing_stops_the_run_after_it(
    tmp_path: Path,
) -> None:
    """Ruling R42: a correction round that ends with exactly the problems of the round before it
    made no progress, and the turn's corrections end there, long before `MAX_ROUNDS`."""
    derivation = the_system_pass(tmp_path)
    await derivation.start()
    derivation.script(SYSTEM_TURN, with_a_typo)
    derivation.unscripted = but_for(f"{SYSTEM_TURN}#verify", doing_nothing({"summary": "Same."}))

    run = await derivation.run()

    assert run.status is RunStatus.FAILED
    assert run.error is not None
    assert run.error.type == "derive-turn-stuck"
    assert SYSTEM_TURN in run.error.detail
    assert "made no progress" in run.error.detail
    assert "pattern-matches-nothing Billing::Billing: " in run.error.detail
    assert f"{SYSTEM_TURN}#verify1" in derivation.turns
    assert f"{SYSTEM_TURN}#verify2" not in derivation.turns
    assert f"{SYSTEM_TURN}/merge" not in derivation.tasks_run


async def test_a_correction_round_that_clears_one_of_two_problems_goes_on(tmp_path: Path) -> None:
    derivation = the_system_pass(tmp_path)
    await derivation.start()
    derivation.script(SYSTEM_TURN, system_with(BILLING_TYPO, PAYMENTS_TYPO))
    derivation.script(f"{SYSTEM_TURN}#verify1", system_with(PAYMENTS_TYPO))
    derivation.script(f"{SYSTEM_TURN}#verify2", system_turn)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert f"{SYSTEM_TURN}#verify2" in derivation.turns
    assert derivation.models.merges_of(SYSTEM_TURN) == [True]


async def test_a_correction_round_is_given_the_pieces_opening_message_then_the_problems(
    tmp_path: Path,
) -> None:
    """A correction round is a new session (design section 6): it is given the whole packet,
    whose message is the piece's opening message, as the checkout stands now, and then the
    problems that sent the piece back."""
    derivation = the_system_pass(tmp_path)
    await derivation.start()
    derivation.script(SYSTEM_TURN, with_a_typo)
    derivation.script(f"{SYSTEM_TURN}#verify1", system_turn)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    task = "Write the system, its outside and its main parts, from the repository."
    opening = derivation.requests[SYSTEM_TURN].message
    correction = derivation.requests[f"{SYSTEM_TURN}#verify1"].message
    assert task in opening
    assert correction.startswith(opening[: opening.index(task) + len(task)])
    assert sent_back(correction).startswith(GATED)
    assert "pattern-matches-nothing Billing::Billing: " in sent_back(correction)


async def test_a_correction_round_that_ends_as_an_earlier_round_ended_stops_the_run_after_it(
    tmp_path: Path,
) -> None:
    """Ruling R42 against every earlier round of the piece, not only the one before: problems
    that alternate, Billing's, then Payments', then Billing's again, made no progress by the
    third round, and the rounds end there, long before `MAX_ROUNDS`."""
    derivation = the_system_pass(tmp_path)
    await derivation.start()
    derivation.script(SYSTEM_TURN, system_with(BILLING_TYPO))
    derivation.script(f"{SYSTEM_TURN}#verify1", system_with(PAYMENTS_TYPO))
    derivation.script(f"{SYSTEM_TURN}#verify2", system_with(BILLING_TYPO))

    run = await derivation.run()

    assert run.status is RunStatus.FAILED
    assert run.error is not None
    assert run.error.type == "derive-turn-stuck"
    assert "made no progress" in run.error.detail
    assert "pattern-matches-nothing Billing::Billing: " in run.error.detail
    assert f"{SYSTEM_TURN}#verify2" in derivation.turns
    assert f"{SYSTEM_TURN}#verify3" not in derivation.turns
    assert f"{SYSTEM_TURN}/merge" not in derivation.tasks_run


def payments_naming_gateway_again_in_other_words(derivation: Derivation) -> None:
    """Payments' connecting turn naming Gateway to do again in its first turn and each time it
    is brought back, with an instruction worded otherwise each time (as a real run's agent words
    it), while its checks find what they found before."""

    def naming(request: TurnRequest) -> ScriptedTurn:
        said = f"Give the gateway a port for refunds ({request.message_id})."
        return connected(again=one_again("Gateway", said))(request)

    derivation.script(PAYMENTS_CONNECT, naming)
    derivation.unscripted = but_for(f"{PAYMENTS_CONNECT}#again", naming)


GATEWAY_REDO = "structure/Bookshop/Payments/Gateway/structure.before"


async def test_a_part_whose_pieces_done_again_make_no_progress_fails_the_run_after_one_redo(
    derivation: Derivation,
) -> None:
    """Ruling R42 over the rounds of a part and its pieces: Payments' turn brought back ends as
    its first ended (the same problems, Gateway named again, no request left), however it words
    its instruction, so the rounds end there, long before `MAX_ROUNDS`."""
    payments_naming_gateway_again_in_other_words(derivation)

    run = await derivation.run()

    assert run.status is RunStatus.FAILED
    assert run.error is not None
    assert run.error.type == "derive-pieces-stuck"
    assert run.error.detail.startswith(
        "The part Bookshop/Payments had its pieces done again in the structure pass, and its "
        "work ended as it had ended before: MAGE's checks found the same problems, it named the "
        "same pieces to do again, and the same requests were left to carry. Doing them again "
        "made no progress, so the run stopped."
    )
    assert (
        "Still named to do again:\n- Gateway: Give the gateway a port for refunds "
        f"({PAYMENTS_CONNECT}#again1)." in run.error.detail
    )
    assert f"{GATEWAY_REDO}.1" in derivation.turns
    assert f"{PAYMENTS_CONNECT}#again1" in derivation.turns
    assert f"{GATEWAY_REDO}.2" not in derivation.turns
    assert await derivation.published() == ["version-1"]  # the system pass's, kept


async def test_rounds_compared_after_a_restart_compare_the_same(derivation: Derivation) -> None:
    """The rounds are compared by kept task results alone: a run killed inside the turn brought
    back, and started again, stops where it would have stopped."""
    payments_naming_gateway_again_in_other_words(derivation)
    await derivation.run_until(f"{PAYMENTS_CONNECT}#again1")

    await derivation.jobs.restart(derivation.run_id)
    derivation.agents.release(f"{PAYMENTS_CONNECT}#again1")
    run = await derivation.wait()

    assert run.status is RunStatus.FAILED
    assert run.error is not None
    assert run.error.type == "derive-pieces-stuck"
    assert "made no progress" in run.error.detail
    assert f"{GATEWAY_REDO}.2" not in derivation.turns


WAITING_FOR_BILLING = (
    '        @Mage::NotConnected { one = "Billing"; other = "Payments"; '
    'reason = "waits for Billing to add a port"; }\n'
)


def waiting_system_turn(request: TurnRequest) -> ScriptedTurn:
    """The system turn, leaving a wait for a piece in the system's file: a system turn names
    nothing in `again`, so only the final checks hold it."""
    (top, text), *rest = system_turn(request).attempts[0]
    writes = ((top, text.replace(BOOKSHOP_DOC, BOOKSHOP_DOC + WAITING_FOR_BILLING)), *rest)
    return ScriptedTurn(attempts=(writes,), result=system_turn(request).result)


WAITS_FOR_BILLING = "waits for Billing to add a port"
WAITS_FOR_PAYMENTS = "waits for Payments to add a port"


def waiting_for_the_other(request: TurnRequest) -> FileWrite:
    """The system's file with its wait turned to the other piece: the final checks then find a
    wait again, but not the one they found before (ruling R42)."""
    text = (request.checkout / "Bookshop.sysml").read_text(encoding="utf-8")
    if WAITS_FOR_BILLING in text:
        return "Bookshop.sysml", text.replace(WAITS_FOR_BILLING, WAITS_FOR_PAYMENTS)
    return "Bookshop.sysml", text.replace(WAITS_FOR_PAYMENTS, WAITS_FOR_BILLING)


def without_the_wait(request: TurnRequest) -> FileWrite:
    """The system's file with its wait taken out, whichever piece it waits for."""
    text = (request.checkout / "Bookshop.sysml").read_text(encoding="utf-8")
    kept = [line for line in text.splitlines(keepends=True) if "add a port" not in line]
    assert len(kept) == len(text.splitlines(keepends=True)) - 1, "one wait in the file"
    return "Bookshop.sysml", "".join(kept)


A_WAIT_FOR_A_PORT = re.compile(r"waits for \w+ to add a port")


def waiting_for_a_piece_of_its_round(request: TurnRequest) -> FileWrite:
    """The system's file with its wait turned to a piece named for the root's round (`Part<k>`
    in round `k`), so that the final checks find a wait each time, never one they found before."""
    round_ = request.message_id.rsplit(".", 1)[1].split("#", 1)[0]
    text = (request.checkout / "Bookshop.sysml").read_text(encoding="utf-8")
    return "Bookshop.sysml", A_WAIT_FOR_A_PORT.sub(
        f"waits for Part{round_} to add a port", text, count=1
    )


def root_redos_clearing_the_wait_in(cleared: int | None, derivation: Derivation) -> None:
    """The system turn leaving the wait, and every root run again for the final checks turning
    the wait to a piece of its own round, so that each finds other problems than every round
    before it, but the one of round `cleared`, which takes the wait out."""
    derivation.script(SYSTEM_TURN, waiting_system_turn)
    derivation.unscripted = but_for(
        "system/Bookshop/", making(waiting_for_a_piece_of_its_round, result={"summary": "Turned."})
    )
    if cleared is not None:
        unwaited = making(without_the_wait, result={"summary": "Tied."})
        derivation.script(f"system/Bookshop/system.before.{cleared}", unwaited)


async def test_final_checks_whose_problem_no_root_round_clears_fail_the_run_saying_which_and_why(
    tmp_path: Path,
) -> None:
    derivation = the_system_pass(tmp_path)
    await derivation.start()
    root_redos_clearing_the_wait_in(None, derivation)

    run = await derivation.run()

    assert run.status is RunStatus.FAILED
    assert run.error is not None
    assert run.error.type == "derive-final-checks-stuck"
    assert "the system pass" in run.error.detail
    assert f"{MAX_ROUNDS} times" in run.error.detail
    assert "wait-unnamed Bookshop::Bookshop: " in run.error.detail
    assert f"system/checks.{MAX_ROUNDS}" in derivation.tasks_run
    assert f"system/root.{MAX_ROUNDS + 1}" not in derivation.tasks_run
    assert await derivation.published() == []


async def test_a_root_run_again_that_leaves_the_final_checks_as_they_were_stops_the_run(
    tmp_path: Path,
) -> None:
    """Ruling R42 at the final checks: a root run again whose final checks find exactly what
    they found before made no progress, and the pass's redos end there."""
    derivation = the_system_pass(tmp_path)
    await derivation.start()
    derivation.script(SYSTEM_TURN, waiting_system_turn)
    derivation.unscripted = but_for("system/Bookshop/", doing_nothing({"summary": "Same."}))

    run = await derivation.run()

    assert run.status is RunStatus.FAILED
    assert run.error is not None
    assert run.error.type == "derive-final-checks-stuck"
    assert "made no progress" in run.error.detail
    assert "wait-unnamed Bookshop::Bookshop: " in run.error.detail
    assert "system/checks.1" in derivation.tasks_run
    assert "system/root.2" not in derivation.tasks_run
    assert await derivation.published() == []


async def test_final_checks_that_come_back_to_what_an_earlier_round_found_stop_the_run(
    tmp_path: Path,
) -> None:
    """Ruling R42 at the final checks against every earlier round, not only the one before: a
    wait turned from Billing to Payments and back finds, at the second root run again, what the
    first final checks found, and the pass's redos end there."""
    derivation = the_system_pass(tmp_path)
    await derivation.start()
    derivation.script(SYSTEM_TURN, waiting_system_turn)
    derivation.unscripted = but_for(
        "system/Bookshop/", making(waiting_for_the_other, result={"summary": "Turned."})
    )

    run = await derivation.run()

    assert run.status is RunStatus.FAILED
    assert run.error is not None
    assert run.error.type == "derive-final-checks-stuck"
    assert "made no progress" in run.error.detail
    assert "because it waits for Billing" in run.error.detail
    assert "system/checks.2" in derivation.tasks_run
    assert "system/root.3" not in derivation.tasks_run


async def test_final_checks_cleared_in_the_last_root_round_before_the_guard_publish(
    tmp_path: Path,
) -> None:
    derivation = the_system_pass(tmp_path)
    await derivation.start()
    root_redos_clearing_the_wait_in(MAX_ROUNDS, derivation)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert await derivation.published() == ["version-1"]


async def test_a_part_whose_requests_never_settle_fails_the_run_naming_them(
    tmp_path: Path,
) -> None:
    """Payments asks Billing for the same item again each time its answer comes back."""
    derivation = await beside_world(tmp_path)
    asking_again = doing_nothing({"summary": "Asked.", "again": [], "requests": [SETTLED]})
    derivation.unscripted = but_for(f"{PAYMENTS_BEHAVIOR}.", asking_again)

    run = await derivation.run()

    assert run.status is RunStatus.FAILED
    assert run.error is not None
    assert run.error.type == "derive-pieces-stuck"
    assert "The part Bookshop had its pieces done again" in run.error.detail
    assert "made no progress" in run.error.detail
    assert (
        "Requests still to be carried:\n- from `Bookshop/Payments` to `Bookshop/Billing`: "
        "`Billing::InvoicePort` needs `settled`, for `Payments::ChargeOrder`"
    ) in run.error.detail


def payments_asking_anew_each_round_until(cleared: int | None, derivation: Derivation) -> None:
    """Payments asks Billing for another item each time it is run again (`settled<k>` in round
    `k`), so that each round of Bookshop's carries other requests than every round before it,
    but in round `cleared`, where it asks nothing; Billing, run again, declines what it is
    asked."""

    def anew(request: TurnRequest) -> ScriptedTurn:
        round_ = request.message_id.removeprefix(f"{PAYMENTS_BEHAVIOR}.").split("#", 1)[0]
        if cleared is not None and round_ == str(cleared):
            return doing_nothing({"summary": "Asked nothing.", "again": [], "requests": []})(
                request
            )
        item = {**SETTLED, "item": f"settled{round_}"}
        return doing_nothing({"summary": "Asked.", "again": [], "requests": [item]})(request)

    def declining(request: TurnRequest) -> ScriptedTurn:
        declined: list[JsonValue] = [
            {"element": "Billing::InvoicePort", "item": item, "reason": NOT_SETTLED}
            for item in sorted(set(re.findall(r"item (settled\d+) :", request.message)))
        ]
        result: JsonValue = {"summary": "Declined.", "again": [], "declined": declined}
        return doing_nothing(result)(request)

    payments = but_for(f"{PAYMENTS_BEHAVIOR}.", anew)
    derivation.unscripted = lambda request: (
        declining if request.message_id.startswith(f"{BILLING_BEHAVIOR}.") else payments
    )(request)


async def test_a_part_whose_rounds_each_carry_other_requests_fails_only_at_the_guard(
    tmp_path: Path,
) -> None:
    derivation = await beside_world(tmp_path)
    payments_asking_anew_each_round_until(None, derivation)

    run = await derivation.run()

    assert run.status is RunStatus.FAILED
    assert run.error is not None
    assert run.error.type == "derive-pieces-stuck"
    assert run.error.detail.startswith(
        f"The part Bookshop had its pieces done again {MAX_ROUNDS} times in the behavior pass"
    )
    assert f"`Billing::InvoicePort` needs `settled{MAX_ROUNDS}`" in run.error.detail


async def test_a_part_whose_requests_settle_in_the_last_round_before_the_guard_goes_on(
    tmp_path: Path,
) -> None:
    derivation = await beside_world(tmp_path)
    payments_asking_anew_each_round_until(MAX_ROUNDS, derivation)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED


# --- the crossings and the pairs that need a reason, held by the turns and passes that have them -

PAYMENTS_CROSSING = (
    '        @Mage::Crossing { other = "Billing::Billing"; direction = "out"; '
    'reason = "Payments asks Billing for an invoice once an order is paid."; }\n'
)
BILLING_CROSSING = (
    '        @Mage::Crossing { other = "Payments::Payments"; direction = "in"; '
    'reason = "Billing is asked for an invoice once an order is paid."; }\n'
)
BOOKSHOP_SEPARATE = (
    '        @Mage::Separate { one = "Billing"; other = "Payments"; '
    'reason = "Billing numbers invoices; Payments charges cards."; }\n'
)


def stating_payments_crossing(request: TurnRequest) -> FileWrite:
    return edited(
        request, PAYMENTS_FILE, (PAYMENTS_REALIZATION, PAYMENTS_REALIZATION + PAYMENTS_CROSSING)
    )


def payments_cut_stating_its_crossing(request: TurnRequest) -> ScriptedTurn:
    cut = payments_cut(request)
    ((path, text), gateway) = cut.attempts[0]
    stated = text.replace(PAYMENTS_REALIZATION, PAYMENTS_REALIZATION + PAYMENTS_CROSSING, 1)
    return ScriptedTurn(attempts=(((path, stated), gateway),), result=cut.result)


def stating_billings_crossing(request: TurnRequest) -> ScriptedTurn:
    stated = edited(
        request, BILLING_FILE, (BILLING_REALIZATION, BILLING_REALIZATION + BILLING_CROSSING)
    )
    return ScriptedTurn(attempts=((stated,),), result=satisfied(WHOLE))


def system_turn_stating_its_separation(request: TurnRequest) -> ScriptedTurn:
    (top, text), *rest = system_turn(request).attempts[0]
    stated = text.replace(PAYMENTS_USAGE, PAYMENTS_USAGE + BOOKSHOP_SEPARATE, 1)
    return ScriptedTurn(attempts=(((top, stated), *rest),), result=system_turn(request).result)


async def crossing_world(folder: Path, stages: Mapping[str, Stage]) -> Derivation:
    """Payments calls Billing, and Billing's turn states its crossing as the toy's does."""
    derivation = Derivation(folder, stages=stages, relations=(CALLS_BILLING,), states=False)
    await derivation.start()
    derivation.script(BILLING_CUT, stating_billings_crossing)
    return derivation


async def test_a_cutting_turn_that_leaves_a_crossing_unanswered_is_held_by_its_exact_checks(
    tmp_path: Path,
) -> None:
    derivation = await crossing_world(tmp_path, giving(cut=("boundary",)))
    derivation.script(f"{PAYMENTS_CUT}#verify1", making(stating_payments_crossing, result=WHOLE))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    first, *_ = derivation.agents.checked_by[PAYMENTS_CUT]
    assert "crossing-unanswered Payments::Payments: " in first
    assert f"{PAYMENTS_CUT}#verify1" in derivation.turns  # the gate sent it back
    assert PAYMENTS_CROSSING in await published_text(derivation, PAYMENTS_FILE)


async def test_the_same_cutting_turn_with_its_statement_passes_at_once(tmp_path: Path) -> None:
    derivation = await crossing_world(tmp_path, giving(cut=("boundary",)))
    derivation.script(PAYMENTS_CUT, payments_cut_stating_its_crossing)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.agents.checked_by[PAYMENTS_CUT] == ["0 problems"]
    assert f"{PAYMENTS_CUT}#verify1" not in derivation.turns


async def test_a_connecting_turn_does_not_hold_crossings_but_the_passs_final_checks_do(
    tmp_path: Path,
) -> None:
    derivation = await crossing_world(tmp_path, giving(cut=("boundary",)))
    derivation.script(PAYMENTS_CUT, payments_cut_stating_its_crossing)
    derivation.script(
        PAYMENTS_CONNECT,
        making(lambda r: edited(r, PAYMENTS_FILE, (PAYMENTS_CROSSING, ""))),
    )

    run = await derivation.run()

    assert derivation.agents.checked_by[PAYMENTS_CONNECT] == ["0 problems"]  # not held there
    assert run.status is RunStatus.FAILED  # held by the structure pass's final checks
    assert run.error is not None
    assert run.error.type == "derive-final-checks-stuck"
    assert "crossing-unanswered Payments::Payments: " in run.error.detail


async def test_a_pass_with_no_turn_shown_a_boundary_holds_no_crossing(tmp_path: Path) -> None:
    derivation = await crossing_world(tmp_path, giving())  # Payments states nothing

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert not [answer for answer in derivation.agents.checked if "crossing-" in answer]


async def test_the_system_turn_without_a_needed_separate_is_held_by_its_exact_checks(
    tmp_path: Path,
) -> None:
    derivation = Derivation(
        tmp_path, stages=giving(system=("pieces",)), relations=(CALLS_BILLING,), states=False
    )
    await derivation.start()
    derivation.script(
        f"{SYSTEM_TURN}#verify1",
        making(
            lambda r: edited(
                r, "Bookshop.sysml", (PAYMENTS_USAGE, PAYMENTS_USAGE + BOOKSHOP_SEPARATE)
            ),
            result={"summary": "The bookshop."},
        ),
    )

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    first, *_ = derivation.agents.checked_by[SYSTEM_TURN]
    assert "separation-unstated Bookshop::Bookshop: " in first
    assert f"{SYSTEM_TURN}#verify1" in derivation.turns


async def test_the_same_system_turn_with_its_separate_passes_at_once(tmp_path: Path) -> None:
    derivation = Derivation(
        tmp_path, stages=giving(system=("pieces",)), relations=(CALLS_BILLING,), states=False
    )
    await derivation.start()
    derivation.script(SYSTEM_TURN, system_turn_stating_its_separation)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.agents.checked_by[SYSTEM_TURN] == ["0 problems"]


@dataclass(frozen=True)
class Held:
    """What one run of the exact checks was given to hold: the turn whose agent called it (None:
    the gate or the final checks), the part, and the parts whose crossings and separations."""

    turn: str | None
    part: str | None
    crossings: tuple[str, ...] | None
    separations: tuple[str, ...] | None


def recorded_checks(derivation: Derivation, monkeypatch: pytest.MonkeyPatch) -> list[Held]:
    """Every run of the exact checks in the derivation, as `Held`."""
    held: list[Held] = []
    real = exact_checks

    def recording(given: CheckInput) -> tuple[Problem, ...]:
        held.append(
            Held(
                derivation.agents.current,
                given.part,
                None if given.crossings is None else tuple(c.part for c in given.crossings),
                None
                if given.separations is None
                else tuple(s.part.part for s in given.separations),
            )
        )
        return real(given)

    monkeypatch.setattr(checking, "exact_checks", recording)
    return held


async def test_each_kind_of_turn_and_pass_holds_what_its_evidence_and_ties_say(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    derivation = Derivation(tmp_path, recipe=RECIPE)
    await derivation.start()
    held = recorded_checks(derivation, monkeypatch)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED

    def of(turn: str) -> Held:
        return [one for one in held if one.turn == turn][-1]

    system = of(SYSTEM_TURN)  # the part has no name yet: the system's definition
    assert (system.crossings, system.separations) == (None, ("Bookshop::Bookshop",))
    cut = of(PAYMENTS_CUT)  # shown its boundary and its pieces, no ties
    assert (cut.crossings, cut.separations) == (("Payments::Payments",), ("Payments::Payments",))
    nothing_to_cut = of(BILLING_CUT)  # a part with no pieces has no pair to give a reason for
    assert (nothing_to_cut.crossings, nothing_to_cut.separations) == (("Billing::Billing",), ())
    for connecting in (PAYMENTS_CONNECT, ROOT_CONNECT):  # shown the pieces, with ties
        one = of(connecting)
        assert (one.crossings, one.separations) == (None, None)
    behavior = of("behavior/Bookshop/Payments/behavior.after.0")  # boundary and ties
    assert (behavior.crossings, behavior.separations) == (("Payments::Payments",), None)
    root_behavior = of("behavior/Bookshop/behavior.after.0")  # the root has no boundary
    assert (root_behavior.crossings, root_behavior.separations) == (None, None)
    ways_in = of("requirements/Bookshop/requirements.after.0")  # neither boundary nor pieces
    assert (ways_in.crossings, ways_in.separations) == (None, None)
    unattended = [one for one in held if one.turn is None and one.part is None]
    every_crossing = [one for one in unattended if one.crossings and len(one.crossings) > 1]
    assert len(every_crossing) == 2  # the final checks of the structure and the behavior passes
    every_separation = [one for one in unattended if one.separations and len(one.separations) > 1]
    assert len(every_separation) == 1  # the structure pass's: Bookshop's and Payments' pieces
    system_only = ("Bookshop::Bookshop",)
    # the system turn's gate, and the system pass's final checks, where only the root has pieces
    assert len([one for one in unattended if one.separations == system_only]) == 2


# The grader is handed the problems and the evidence, as the gate reads them (plan g2 T20)

CLEAN_FOR_THE_GRADER = f"{GRADING_CHECKS_TITLE}\nIn your files:\n0 problems"


async def test_the_grader_is_handed_a_problem_in_the_turns_own_file_as_the_agents(
    derivation: Derivation,
) -> None:
    derivation.agents.grades = True
    correction = f"{PAYMENTS_CUT}#verify1"
    derivation.script(PAYMENTS_CUT, cuts_off_an_undocumented_gateway)
    derivation.script(correction, making(written(GATEWAY_MODEL, GATEWAY), result=CUT))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    (graded,) = derivation.agents.graded_by[PAYMENTS_CUT]
    assert graded.startswith(
        f"{GRADING_CHECKS_TITLE}\nIn your files:\ndoc-missing Gateway::Gateway: "
    )
    assert "may not write" not in graded
    (mended,) = derivation.agents.graded_by[correction]
    assert mended.startswith(CLEAN_FOR_THE_GRADER)  # its next grader is handed the model as it is


async def test_the_grader_is_handed_a_problem_in_a_file_the_turn_may_not_write_as_set_aside(
    tmp_path: Path,
) -> None:
    derivation = await probe_world(tmp_path)
    derivation.agents.grades = True
    derivation.script(
        BILLING_PROBE,
        making(written(VERIFICATION_FILE, "package Payments { }\n"), result={"summary": "Done."}),
    )
    derivation.script("probe/Bookshop/probe.after.1", stop_here)

    await derivation.run()

    (graded,) = derivation.agents.graded_by[BILLING_PROBE]
    assert graded.startswith(
        f"{GRADING_CHECKS_TITLE}\nIn your files:\n0 problems\n"
        "In files you may not write (set aside: the agent that owns each answers for it):\n"
        f"invalid {PAYMENTS_FILE}:1: Payments is declared more than once"
    )


async def test_the_grader_is_told_the_gates_duty_problem_is_the_agents_though_it_lies_elsewhere(
    tmp_path: Path,
) -> None:
    derivation = await requirements_world(tmp_path)
    derivation.agents.grades = True
    correction = f"{REQUIREMENTS_TURN}#verify1"
    derivation.script(REQUIREMENTS_TURN, making(result={"summary": "No use case yet."}))
    derivation.script(
        correction,
        making(written(REQUIREMENTS_FILE, NOT_A_USE_CASE), result={"summary": "Stated."}),
    )

    await derivation.run()

    (graded,) = derivation.agents.graded_by[REQUIREMENTS_TURN]
    assert "In your files:\nway-in-uncovered Billing::IssueInvoice: " in graded
    assert "may not write" not in graded  # the gate sends the turn back for it
    assert "way-in-uncovered Billing::IssueInvoice: " in derivation.requests[correction].message


async def test_the_grader_is_handed_the_model_as_the_turns_scaffolds_complete_it(
    tmp_path: Path,
) -> None:
    derivation = await ties_world(tmp_path, stages=with_the_checkout_connected_by_scaffold())
    derivation.agents.grades = True
    derivation.script(PAYMENTS_CONNECT, connected())  # it ties nothing itself

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    (graded,) = derivation.agents.graded_by[PAYMENTS_CONNECT]
    assert graded.startswith(f"{CLEAN_FOR_THE_GRADER}\n\n")  # the pair is untied on disk, not here


async def test_the_grader_is_handed_the_evidence_a_turn_has_and_none_for_a_turn_without(
    tmp_path: Path,
) -> None:
    derivation = await giving_world(tmp_path, giving(system=("folders",), cut=("boundary",)))
    derivation.agents.grades = True

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    evidence = derivation.agents.evidence_after
    for turn in (SYSTEM_TURN, PAYMENTS_CUT):
        graded = derivation.agents.graded_by[turn]
        assert len(graded) == len(evidence[turn])
        for text, tool in zip(graded, evidence[turn], strict=True):
            assert text.startswith(f"{GRADING_CHECKS_TITLE}\nIn your files:\n")
            assert text.endswith(f"\n\n{GRADING_EVIDENCE_TITLE}\n{tool}")  # the tool's own
    (connect,) = derivation.agents.graded_by[PAYMENTS_CONNECT]
    assert connect.startswith(f"{CLEAN_FOR_THE_GRADER}\n\n{GRADING_CAN_CHANGE_TITLE}\n")
    assert GRADING_EVIDENCE_TITLE not in connect


async def test_a_turn_that_reads_its_own_tests_carries_its_parts_test_files(tmp_path: Path) -> None:
    """A verification or specification turn's own test files, which `code_files` never holds
    (test files are left out of a part's code): on its request, for a direct turn (D2)."""
    derivation = await specify_world(tmp_path, reads=("own tests",))
    derivation.script(BILLING_SPEC, attempting(billing_spec()))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert derivation.requests[BILLING_SPEC].read_files == (BILLING_TEST,)
    assert BILLING_TEST not in derivation.requests[BILLING_SPEC].code_files
    gateway = next(k for k in derivation.requests if k.startswith("specify/Bookshop/Payments/Gate"))
    assert derivation.requests[gateway].read_files == ()  # no test file of its own


async def test_specification_waves_persist_callee_verdicts_into_caller_evidence(
    tmp_path: Path,
) -> None:
    """When a specification pass runs in waves, each wave persists merged callee verdict
    summaries so caller parts in later waves see them even if in-memory caches are cleared."""
    from mage_modeling.derivation.spec_evidence import CALLEE_VERDICT_SUFFIX

    specify = Pass("specify", ("specify",), "every part", order="waves")
    stage = specify_stage(evidence=("specification",), generates=billings_generated)
    derivation = Derivation(
        tmp_path,
        stages={**STAGES, "specify": stage},
        recipe=Recipe((*STRUCTURE_RECIPE.passes, specify)),
        uses=PAYMENTS_USES_BILLING,
        specs=CountedSpecs(),
    )
    derivation.files.graph = SPECIFIED
    await derivation.start()
    clean_fill = BILLING_FILL_TEXT.replace(
        "====",
        '\\* @not-specified charge_order issue_invoice "Caller boundary handled separately."\n====',
    )
    derivation.script(BILLING_SPEC, attempting(billing_spec(clean_fill)))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert "specify/Bookshop/specify.verdicts.wave.0" in derivation.tasks_run
    run_dir = await derivation.files.run_dir(REPO, derivation.run_id)
    persisted = await derivation.files.texts(run_dir, (CALLEE_VERDICT_SUFFIX,))
    assert len(persisted) == 1
    assert "Billing.callee-verdict.json" in persisted[0].path

    payments_evidence = derivation.agents.evidence["specify/Bookshop/Payments/specify.after.0"][0]
    assert payments_evidence is not None
    assert "Billing::Billing" in payments_evidence
    assert "verdict_status: verified" in payments_evidence
    assert "InvoiceOnce" in payments_evidence


async def test_specification_waves_report_unavailable_when_wave_cache_is_evicted_before_persist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If an earlier wave's checker runs are missing from SpecChecks when the wave-boundary task
    runs (e.g. kill/restart or cache eviction), the persisted summary records `unavailable` and
    never reports `unchecked` or `verified`."""
    from mage_modeling.derivation.spec_evidence import CALLEE_VERDICT_SUFFIX, parse_callee_summary
    from mage_modeling.derivation.spec_readings import SpecChecks

    orig_spec_inputs = SpecChecks.spec_inputs

    async def evicting_spec_inputs(self: Any, *args: Any, **kwargs: Any) -> Any:
        if kwargs.get("run") is False and kwargs.get("within") == "Bookshop/Billing":
            self._runs.clear()
            self._readings.clear()
        return await orig_spec_inputs(self, *args, **kwargs)

    monkeypatch.setattr(SpecChecks, "spec_inputs", evicting_spec_inputs)

    specify = Pass("specify", ("specify",), "every part", order="waves")
    stage = specify_stage(evidence=("specification",), generates=billings_generated)
    derivation = Derivation(
        tmp_path,
        stages={**STAGES, "specify": stage},
        recipe=Recipe((*STRUCTURE_RECIPE.passes, specify)),
        uses=PAYMENTS_USES_BILLING,
        specs=CountedSpecs(),
    )
    derivation.files.graph = SPECIFIED
    await derivation.start()
    clean_fill = BILLING_FILL_TEXT.replace(
        "====",
        '\\* @not-specified charge_order issue_invoice "Caller boundary handled separately."\n====',
    )
    derivation.script(BILLING_SPEC, attempting(billing_spec(clean_fill)))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    run_dir = await derivation.files.run_dir(REPO, derivation.run_id)
    persisted = await derivation.files.texts(run_dir, (CALLEE_VERDICT_SUFFIX,))
    assert len(persisted) == 1
    parsed = parse_callee_summary(persisted[0].text)
    assert parsed is not None
    assert parsed.verdict_status == "unavailable"

    payments_evidence = derivation.agents.evidence["specify/Bookshop/Payments/specify.after.0"][0]
    assert payments_evidence is not None
    assert "verdict_status: unavailable" in payments_evidence
    callee_section = payments_evidence.split("Merged callee specifications")[1]
    assert "unchecked" not in callee_section
    assert "verified" not in callee_section


async def test_specification_waves_survive_cache_clear_between_wave_persist_and_caller(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When SpecChecks caches are cleared between Wave 0 persistence and Wave 1 caller evidence
    (simulating an engine restart), the caller still receives Wave 0's persisted `verified`
    summary."""
    from mage_modeling.derivation.spec_readings import SpecChecks

    orig_spec_inputs = SpecChecks.spec_inputs

    async def restart_before_caller(self: Any, *args: Any, **kwargs: Any) -> Any:
        if kwargs.get("run") is False and kwargs.get("within") == "Bookshop/Payments":
            self._runs.clear()
            self._readings.clear()
        return await orig_spec_inputs(self, *args, **kwargs)

    monkeypatch.setattr(SpecChecks, "spec_inputs", restart_before_caller)

    specify = Pass("specify", ("specify",), "every part", order="waves")
    stage = specify_stage(evidence=("specification",), generates=billings_generated)
    derivation = Derivation(
        tmp_path,
        stages={**STAGES, "specify": stage},
        recipe=Recipe((*STRUCTURE_RECIPE.passes, specify)),
        uses=PAYMENTS_USES_BILLING,
        specs=CountedSpecs(),
    )
    derivation.files.graph = SPECIFIED
    await derivation.start()
    clean_fill = BILLING_FILL_TEXT.replace(
        "====",
        '\\* @not-specified charge_order issue_invoice "Caller boundary handled separately."\n====',
    )
    derivation.script(BILLING_SPEC, attempting(billing_spec(clean_fill)))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    payments_evidence = derivation.agents.evidence["specify/Bookshop/Payments/specify.after.0"][0]
    assert payments_evidence is not None
    assert "Billing::Billing" in payments_evidence
    assert "verdict_status: verified" in payments_evidence
    assert "InvoiceOnce" in payments_evidence


async def test_asker_passes_owed_items_query_into_run_turn(tmp_path: Path) -> None:
    derivation = Derivation(tmp_path, stages=STAGES, recipe=Recipe(RECIPE.passes[:1]))
    await derivation.start()

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    system_id = derivation.agents.asked[0]
    owed_query = derivation.agents.owed_items[system_id]
    assert owed_query is not None
    checkout = (await derivation.models.open_turn(REPO, derivation.run_id, system_id)).folder
    rendered = await owed_query(checkout)
    parsed = json.loads(rendered)
    assert parsed["status"] == "ok"
    assert parsed["computed_without"] == ["tlc"]


async def test_asker_records_structured_evidence_caps_on_turn_request(tmp_path: Path) -> None:
    from mage_modeling.evidence import MAX_FOLDER_PAIRS

    rels = tuple(
        RelationExample(
            f"services/payments/f{i:02d}/a.py",
            "a()",
            "calls",
            f"services/payments/g{i:02d}/b.py",
            "b()",
        )
        for i in range(MAX_FOLDER_PAIRS + 2)
    )
    code = frozenset(file for r in rels for file in (r.source_file, r.target_file))
    derivation = Derivation(
        tmp_path,
        stages=STAGES,
        recipe=Recipe(RECIPE.passes[:1]),
        relations=rels,
    )
    derivation.files = RecordedRunFiles(
        derivation.calls,
        tmp_path / "data",
        kept=KEPT | code,
        code=CODE | code,
        relations=rels,
        version_label="v1",
        manifest=MANIFEST,
    )
    await derivation.start()

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    system_id = derivation.agents.asked[0]
    assert dict(derivation.requests[system_id].evidence_caps) == {
        "MAX_FOLDER_PAIRS": 1,
        "MAX_SHAPE_FILES": 1,
    }


async def test_asker_sets_work_limit_kind_fallback_inventory_and_spec_verdicts(
    tmp_path: Path,
) -> None:
    derivation = await specify_world(
        tmp_path, generates=writing_billing, evidence=("specification",)
    )
    derivation.files.kept = derivation.files.kept | {
        "config/application.yaml",
        "pom.xml",
        "assets/logo.png",
    }
    derivation.script(BILLING_SPEC, attempting(((BILLING_FILL, BILLING_FILL_TEXT),)))

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    system_req = derivation.requests[SYSTEM_TURN]
    assert system_req.work_limit_kind == "standard"
    assert derivation.agents.spec_verdicts[SYSTEM_TURN] is None
    assert "config/application.yaml" in system_req.other_kept_files
    assert "pom.xml" in system_req.other_kept_files
    assert "assets/logo.png" not in system_req.other_kept_files
    assert system_req.other_kept_total == len(system_req.other_kept_files)

    spec_req = derivation.requests[BILLING_SPEC]
    assert spec_req.work_limit_kind == "specification"
    verdict_provider = derivation.agents.spec_verdicts[BILLING_SPEC]
    assert verdict_provider is not None
    checkout = (await derivation.models.open_turn(REPO, derivation.run_id, BILLING_SPEC)).folder
    verdicts = await verdict_provider(checkout)
    assert isinstance(verdicts, tuple)


async def test_turn_pointers_reach_check_and_gate_and_never_final_checks(
    tmp_path: Path,
) -> None:
    from mage_modeling.derivation.checking import Checks
    from mage_modeling.derivation.gating import Gate
    from mage_modeling.derivation.names import PartCall
    from mage_modeling.derivation.plan import Plan
    from mage_modeling.derivation.reads import ids_before, repository_folder
    from mage_modeling.derivation.spec_readings import SpecChecks
    from mage_modeling.derivation.turn_evidence import Evidence
    from mage_modeling.derivation.writing import Writable

    derivation = await specify_world(tmp_path)
    derivation.script(BILLING_SPEC, attempting(billing_spec()))
    run = await derivation.run()
    assert run.status is RunStatus.SUCCEEDED
    counted(derivation).runs_when.append((UNREACHED, a_run(coverage={"IssueInvoice_issue": 0})))

    spec_stage = derivation.stages["specify"]
    assert spec_stage.after is not None
    pointed_turn = replace(
        spec_stage.after,
        skills=("mage-spec-generation",),
        pointers=(("spec-step-unreached", "mage-spec-generation/references/properties.md"),),
    )
    stages = {
        **derivation.stages,
        "specify": replace(spec_stage, after=pointed_turn),
    }
    plan = Plan(stages, derivation.recipe, frozenset(derivation.skills) | {"mage-spec-generation"})
    spec_checks = SpecChecks(derivation.specs, derivation.files, derivation.reader, FAST)
    writable = Writable(derivation.files, derivation.sysml, spec_checks)
    evidence = Evidence(derivation.files, derivation.reader, derivation.sysml, spec_checks)
    checks = Checks(
        derivation.models,
        derivation.files,
        derivation.sysml,
        derivation.repositories,
        derivation.reader,
        plan,
        spec_checks,
        writable,
    )
    gate = Gate(
        derivation.models,
        derivation.files,
        derivation.sysml,
        derivation.repositories,
        checks,
        writable,
        evidence,
    )

    one = Pass("specify", ("specify",), "every part", order="all at once")
    part = PartRef("Bookshop/Billing", "Bookshop/Billing.sysml", is_root=False)
    frozen = await derivation.files.freeze(REPO, derivation.run_id)
    turn_name = "pointed-check"
    checkout = (await derivation.models.open_turn(REPO, derivation.run_id, turn_name)).folder
    # Inject UNREACHED into BillingFill.tla so `spec-step-unreached` fires deterministically.
    fill_path = checkout / BILLING_FILL
    fill_path.write_text(
        fill_path.read_text(encoding="utf-8").replace(
            "AgentNext == FALSE\n", f"AgentNext == FALSE\n{UNREACHED}"
        ),
        encoding="utf-8",
    )

    checked_text = await gate.check_turn(
        pointed_turn,
        one,
        part,
        (),
        frozen,
        await ids_before(derivation.models, derivation.sysml, REPO, derivation.run_id),
        folder=await repository_folder(derivation.repositories, REPO, derivation.run_id),
        checkout=checkout,
    )
    assert "spec-step-unreached" in checked_text
    assert "  Reference: mage-spec-generation/references/properties.md" in checked_text

    call = PartCall(
        repository_id=REPO,
        pass_name="specify",
        instance="Bookshop/Billing",
        path="Bookshop/Billing.sysml",
        instruction="Specify",
        label=turn_name,
    )
    verified = await gate.verify(
        call,
        derivation.run_id,
        one,
        pointed_turn,
        part,
        (),
        turn_name,
        again=[],
        result={"summary": "ok", "again": []},
    )
    gate_msg = checking.message(verified)
    assert "spec-step-unreached" in gate_msg
    assert "  Reference: mage-spec-generation/references/properties.md" in gate_msg

    # Merge the unreached BillingFill.tla into the draft so `final_checks` produces the same
    # code and proves `final_checks` never emits `Reference:` lines.
    await derivation.models.close_turn(REPO, derivation.run_id, turn_name)
    final = await checks.final_checks(REPO, derivation.run_id, one)
    final_msg = checking.message(final)
    assert "spec-step-unreached" in final_msg
    assert "Reference:" not in final_msg


# --- Task 3.5: bounded normalized loop detection across all 3 stop checks ----------------------


def _shifting_invalid_system(line_offset: int, *, duplicate: bool = False) -> Turn:
    def play(request: TurnRequest) -> ScriptedTurn:
        scripted = system_turn(request)
        padding = "\n" * line_offset
        if duplicate:
            # Two coordinate-identical import-visibility problems on adjacent lines (`[p, p]`)
            extra = "        import ScalarValues::*;\n        import ScalarValues::*;\n"
            marker = BOOKSHOP_DOC
        else:
            extra = "    part dup : Billing::Billing;\n    part dup : Billing::Billing;\n"
            marker = BOOKSHOP_DOC
        writes = tuple(
            (
                path,
                padding + text.replace(marker, marker + extra, 1)
                if path == "Bookshop.sysml"
                else text,
            )
            for path, text in scripted.attempts[0]
        )
        return ScriptedTurn(result=scripted.result, attempts=(writes,))

    return play


async def test_turn_stuck_stops_after_3_consecutive_line_moving_rounds_with_derive_turn_stuck(
    tmp_path: Path,
) -> None:
    derivation = the_system_pass(tmp_path)
    await derivation.start()
    derivation.script(SYSTEM_TURN, _shifting_invalid_system(0))
    derivation.script(f"{SYSTEM_TURN}#verify1", _shifting_invalid_system(2))
    derivation.script(f"{SYSTEM_TURN}#verify2", _shifting_invalid_system(5))
    derivation.script(f"{SYSTEM_TURN}#verify3", system_turn)

    run = await derivation.run()

    assert run.status is RunStatus.FAILED
    assert run.error is not None
    assert run.error.type == "derive-turn-stuck"
    assert "made no progress" in run.error.detail
    assert f"{SYSTEM_TURN}#verify2" in derivation.turns
    assert f"{SYSTEM_TURN}#verify3" not in derivation.turns


async def test_turn_deduplicating_two_identical_problems_resets_progress_and_succeeds(
    tmp_path: Path,
) -> None:
    def one_import_missing_visibility(request: TurnRequest) -> ScriptedTurn:
        scripted = system_turn(request)
        writes = tuple(
            (
                path,
                text.replace(BOOKSHOP_DOC, BOOKSHOP_DOC + "        import ScalarValues::*;\n", 1)
                if path == "Bookshop.sysml"
                else text,
            )
            for path, text in scripted.attempts[0]
        )
        return ScriptedTurn(result=scripted.result, attempts=(writes,))

    derivation = the_system_pass(tmp_path)
    await derivation.start()
    # [p, p] -> [p] (round 1) -> [p] (round 2, shifted line) -> fixed (round 3)
    derivation.script(SYSTEM_TURN, _shifting_invalid_system(0, duplicate=True))
    derivation.script(f"{SYSTEM_TURN}#verify1", one_import_missing_visibility)
    derivation.script(
        f"{SYSTEM_TURN}#verify2",
        lambda req: ScriptedTurn(
            result=system_turn(req).result,
            attempts=(
                tuple(
                    (path, "\n\n" + text) if path == "Bookshop.sysml" else (path, text)
                    for path, text in one_import_missing_visibility(req).attempts[0]
                ),
            ),
        ),
    )
    derivation.script(f"{SYSTEM_TURN}#verify3", system_turn)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert f"{SYSTEM_TURN}#verify3" in derivation.turns


async def test_turn_with_port1_port2_port3_progression_is_not_masked_as_loop(
    tmp_path: Path,
) -> None:
    def with_port_typo(port_name: str) -> Turn:
        return system_with(("Billing::Billing", port_name))

    derivation = the_system_pass(tmp_path)
    await derivation.start()
    derivation.script(SYSTEM_TURN, with_port_typo("Billing::Port1"))
    derivation.script(f"{SYSTEM_TURN}#verify1", with_port_typo("Billing::Port2"))
    derivation.script(f"{SYSTEM_TURN}#verify2", with_port_typo("Billing::Port3"))
    derivation.script(f"{SYSTEM_TURN}#verify3", system_turn)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert f"{SYSTEM_TURN}#verify3" in derivation.turns


async def test_turn_refusal_with_moving_line_numbers_stops_at_3_with_derive_turn_stuck(
    tmp_path: Path,
) -> None:
    derivation = the_system_pass(tmp_path)
    stage = derivation.stages["system"]
    assert stage.before is not None

    counter = {"n": 0}

    def moving_refusal(_given: object) -> tuple[str, ...]:
        counter["n"] += 1
        return (f"Repeated fault at line {counter['n']}: fix your result.",)

    derivation.stages = {
        **derivation.stages,
        "system": replace(stage, before=replace(stage.before, refusals=(moving_refusal,))),
    }
    await derivation.start()
    derivation.unscripted = but_for(
        SYSTEM_TURN,
        lambda req: ScriptedTurn(
            result=TurnResult("unsatisfied", {"summary": "Still wrong."}, None, Usage(prompts=1)),
            attempts=system_turn(req).attempts,
        ),
    )

    run = await derivation.run()

    assert run.status is RunStatus.FAILED
    assert run.error is not None
    assert run.error.type == "derive-turn-stuck"
    assert f"{SYSTEM_TURN}#verify2" in derivation.turns
    assert f"{SYSTEM_TURN}#verify3" not in derivation.turns


def _round_marker(documents: Sequence[SysmlDocument], filename: str) -> str | None:
    for doc in documents:
        if doc.path.endswith(filename):
            for line in doc.text.splitlines():
                if line.startswith("// marker:"):
                    return line.removeprefix("// marker:").strip()
    return None


async def test_pieces_stuck_stops_after_3_consecutive_line_moving_set_aside_problems(
    derivation: Derivation, monkeypatch: pytest.MonkeyPatch
) -> None:
    def payments_marking_line(request: TurnRequest) -> ScriptedTurn:
        round_idx = (
            1
            if "#" not in request.message_id
            else int(request.message_id.rsplit("again", 1)[1]) + 1
        )
        msg = f"Fix gateway ({request.message_id})."
        base = connected(again=one_again("Gateway", msg))(request)
        writes = (
            (
                "Bookshop/Payments.sysml",
                (request.checkout / "Bookshop/Payments.sysml")
                .read_text(encoding="utf-8")
                .split("\n// marker:", 1)[0]
                + f"\n// marker:line:{round_idx}\n",
            ),
        )
        return ScriptedTurn(result=base.result, attempts=(writes,))

    derivation.script(PAYMENTS_CONNECT, payments_marking_line)
    derivation.unscripted = but_for(f"{PAYMENTS_CONNECT}#again", payments_marking_line)
    real = exact_checks

    def wrapped(given: CheckInput) -> tuple[Problem, ...]:
        found = real(given)
        if given.part == "Payments::Payments" and given.pairs is not None and not found:
            marker = _round_marker(given.documents, "Payments.sysml")
            if marker is not None and marker.startswith("line:"):
                line = int(marker.removeprefix("line:"))
                return (
                    Problem(
                        "invalid",
                        f"Bookshop/Payments/Gateway.sysml:{line}",
                        f"unresolved reference at line {line}",
                    ),
                )
        return found

    monkeypatch.setattr(checking, "exact_checks", wrapped)

    run = await derivation.run()

    assert run.status is RunStatus.FAILED
    assert run.error is not None
    assert run.error.type == "derive-pieces-stuck"
    assert "made no progress" in run.error.detail
    assert f"{GATEWAY_REDO}.2" in derivation.turns
    assert f"{PAYMENTS_CONNECT}#again2" in derivation.turns
    assert f"{GATEWAY_REDO}.3" not in derivation.turns


async def test_pieces_stuck_normalized_replay_after_restart_stops_at_same_round(
    derivation: Derivation, monkeypatch: pytest.MonkeyPatch
) -> None:
    def payments_marking_line(request: TurnRequest) -> ScriptedTurn:
        round_idx = (
            1
            if "#" not in request.message_id
            else int(request.message_id.rsplit("again", 1)[1]) + 1
        )
        msg = f"Fix gateway ({request.message_id})."
        base = connected(again=one_again("Gateway", msg))(request)
        writes = (
            (
                "Bookshop/Payments.sysml",
                (request.checkout / "Bookshop/Payments.sysml")
                .read_text(encoding="utf-8")
                .split("\n// marker:", 1)[0]
                + f"\n// marker:line:{round_idx}\n",
            ),
        )
        return ScriptedTurn(result=base.result, attempts=(writes,))

    derivation.script(PAYMENTS_CONNECT, payments_marking_line)
    derivation.unscripted = but_for(f"{PAYMENTS_CONNECT}#again", payments_marking_line)
    real = exact_checks

    def wrapped(given: CheckInput) -> tuple[Problem, ...]:
        found = real(given)
        if given.part == "Payments::Payments" and given.pairs is not None and not found:
            marker = _round_marker(given.documents, "Payments.sysml")
            if marker is not None and marker.startswith("line:"):
                line = int(marker.removeprefix("line:"))
                return (
                    Problem(
                        "invalid",
                        f"Bookshop/Payments/Gateway.sysml:{line}",
                        f"unresolved reference at line {line}",
                    ),
                )
        return found

    monkeypatch.setattr(checking, "exact_checks", wrapped)
    await derivation.run_until(f"{PAYMENTS_CONNECT}#again2")

    await derivation.jobs.restart(derivation.run_id)
    derivation.agents.release(f"{PAYMENTS_CONNECT}#again2")
    run = await derivation.wait()

    assert run.status is RunStatus.FAILED
    assert run.error is not None
    assert run.error.type == "derive-pieces-stuck"
    assert "made no progress" in run.error.detail
    assert f"{GATEWAY_REDO}.3" not in derivation.turns


async def test_pieces_deduplicating_set_aside_problems_and_port1_port2_port3_succeed(
    derivation: Derivation, monkeypatch: pytest.MonkeyPatch
) -> None:
    def naming_by_round(request: TurnRequest) -> ScriptedTurn:
        idx = 0 if "#" not in request.message_id else int(request.message_id.rsplit("again", 1)[1])
        again = [] if idx >= 5 else one_again("Gateway", f"Fix gateway ({request.message_id}).")
        base = connected(again=again)(request)
        writes = (
            (
                "Bookshop/Payments.sysml",
                (request.checkout / "Bookshop/Payments.sysml")
                .read_text(encoding="utf-8")
                .split("\n// marker:", 1)[0]
                + f"\n// marker:step:{idx}\n",
            ),
        )
        return ScriptedTurn(result=base.result, attempts=(writes,))

    derivation.script(PAYMENTS_CONNECT, naming_by_round)
    derivation.unscripted = but_for(f"{PAYMENTS_CONNECT}#again", naming_by_round)
    real = exact_checks

    def wrapped(given: CheckInput) -> tuple[Problem, ...]:
        found = real(given)
        if given.part == "Payments::Payments" and given.pairs is not None and not found:
            marker = _round_marker(given.documents, "Payments.sysml")
            if marker == "step:0":
                p = Problem("invalid", "Bookshop/Payments/Gateway.sysml:1", "bad at line 1")
                return (p, p)
            if marker == "step:1":
                return (Problem("invalid", "Bookshop/Payments/Gateway.sysml:5", "bad at line 5"),)
            if marker == "step:2":
                return (Problem("doc-missing", "Gateway::Port1", "Port1 doc missing"),)
            if marker == "step:3":
                return (Problem("doc-missing", "Gateway::Port2", "Port2 doc missing"),)
            if marker == "step:4":
                return (Problem("doc-missing", "Gateway::Port3", "Port3 doc missing"),)
        return found

    monkeypatch.setattr(checking, "exact_checks", wrapped)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert f"{PAYMENTS_CONNECT}#again5" in derivation.turns


async def test_pieces_standing_preserves_named_pieces_and_carried_requests_over_normalized(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    derivation = await beside_world(tmp_path)
    real = exact_checks

    def root_behavior(request: TurnRequest) -> ScriptedTurn:
        idx = 0 if "#" not in request.message_id else int(request.message_id.rsplit("again", 1)[1])
        if idx >= 4:
            again: list[JsonValue] = []
        elif idx >= 2:
            again = [
                *one_again("Billing", f"Check Billing ({idx})."),
                *one_again("Payments", f"Check Payments ({idx})."),
            ]
        else:
            again = one_again("Billing", f"Check Billing ({idx}).")
        base = connected(again=again)(request)
        writes = (
            (
                "Bookshop.sysml",
                (request.checkout / "Bookshop.sysml")
                .read_text(encoding="utf-8")
                .split("\n// marker:", 1)[0]
                + f"\n// marker:root:{idx}\n",
            ),
        )
        return ScriptedTurn(result=base.result, attempts=(writes,))

    def wrapped(given: CheckInput) -> tuple[Problem, ...]:
        found = real(given)
        if given.part is None and given.writable == ("/Bookshop.sysml",) and not found:
            marker = _round_marker(given.documents, "Bookshop.sysml")
            if marker is not None and marker.startswith("root:"):
                idx = int(marker.removeprefix("root:"))
                if idx < 4:
                    line = idx + 1
                    return (
                        Problem(
                            "invalid",
                            f"Bookshop/Billing.sysml:{line}",
                            f"note at line {line}",
                        ),
                    )
        return found

    # Bookshop carries SETTLED on round 0, answered SETTLED on round 1, settled2 on round 2
    # (request & named pieces changed!), then clears on round 4 -> must NOT stop prematurely!
    def payments_script(request: TurnRequest) -> ScriptedTurn:
        round_num = int(request.message_id.removeprefix(f"{PAYMENTS_BEHAVIOR}.").split("#", 1)[0])
        if round_num >= 4:
            return doing_nothing({"summary": "Done.", "again": [], "requests": []})(request)
        if round_num == 2:
            item = {**SETTLED, "item": "settled2"}
            return doing_nothing({"summary": "Asked 2.", "again": [], "requests": [item]})(request)
        return doing_nothing({"summary": "Asked 1.", "again": [], "requests": [SETTLED]})(request)

    def billing_script(request: TurnRequest) -> ScriptedTurn:
        declined: list[JsonValue] = [
            {"element": "Billing::InvoicePort", "item": item, "reason": NOT_SETTLED}
            for item in sorted(set(re.findall(r"item (settled\d*) :", request.message)))
        ]
        return doing_nothing({"summary": "Declined.", "again": [], "declined": declined})(request)

    derivation.script(BEHAVIOR_ROOT, root_behavior)
    payments = but_for(f"{PAYMENTS_BEHAVIOR}.", payments_script)
    derivation.unscripted = lambda req: (
        root_behavior
        if req.message_id.startswith(f"{BEHAVIOR_ROOT}#again")
        else billing_script
        if req.message_id.startswith(f"{BILLING_BEHAVIOR}.")
        else payments
    )(req)
    monkeypatch.setattr(checking, "exact_checks", wrapped)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert f"{BEHAVIOR_ROOT}#again4" in derivation.turns


async def test_final_checks_stop_after_3_consecutive_line_moving_rounds_with_derive_final_checks_stuck(  # noqa: E501
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    derivation = the_system_pass(tmp_path)
    await derivation.start()

    def marked_system(request: TurnRequest) -> ScriptedTurn:
        round_idx = int(request.message_id.rsplit(".", 1)[1].split("#", 1)[0])
        base = system_turn(request)
        if round_idx == 0:
            writes = tuple(
                (path, text + "\n// marker:final:0\n") if path == "Bookshop.sysml" else (path, text)
                for path, text in base.attempts[0]
            )
            return ScriptedTurn(result=base.result, attempts=(writes,))
        writes = (
            (
                "Bookshop.sysml",
                (request.checkout / "Bookshop.sysml")
                .read_text(encoding="utf-8")
                .split("\n// marker:", 1)[0]
                + f"\n// marker:final:{round_idx}\n",
            ),
        )
        return ScriptedTurn(result=base.result, attempts=(writes,))

    derivation.script(SYSTEM_TURN, marked_system)
    derivation.unscripted = but_for("system/Bookshop/", marked_system)
    real = exact_checks

    def wrapped(given: CheckInput) -> tuple[Problem, ...]:
        found = real(given)
        if given.part is None and given.writable is None and not found:
            marker = _round_marker(given.documents, "Bookshop.sysml")
            if marker is not None and marker.startswith("final:"):
                line = int(marker.removeprefix("final:")) + 1
                return (
                    Problem("invalid", f"Bookshop.sysml:{line}", f"syntax issue at line {line}"),
                )
        return found

    monkeypatch.setattr(checking, "exact_checks", wrapped)

    run = await derivation.run()

    assert run.status is RunStatus.FAILED
    assert run.error is not None
    assert run.error.type == "derive-final-checks-stuck"
    assert "made no progress" in run.error.detail
    assert "system/checks.2" in derivation.tasks_run
    assert "system/root.3" not in derivation.tasks_run


async def test_final_checks_deduplicating_and_port_progression_succeed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    derivation = the_system_pass(tmp_path)
    await derivation.start()

    def marked_system(request: TurnRequest) -> ScriptedTurn:
        round_idx = int(request.message_id.rsplit(".", 1)[1].split("#", 1)[0])
        base = system_turn(request)
        if round_idx == 0:
            writes = tuple(
                (path, text + "\n// marker:final:0\n") if path == "Bookshop.sysml" else (path, text)
                for path, text in base.attempts[0]
            )
            return ScriptedTurn(result=base.result, attempts=(writes,))
        writes = (
            (
                "Bookshop.sysml",
                (request.checkout / "Bookshop.sysml")
                .read_text(encoding="utf-8")
                .split("\n// marker:", 1)[0]
                + f"\n// marker:final:{round_idx}\n",
            ),
        )
        return ScriptedTurn(result=base.result, attempts=(writes,))

    derivation.script(SYSTEM_TURN, marked_system)
    derivation.unscripted = but_for("system/Bookshop/", marked_system)
    real = exact_checks

    def wrapped(given: CheckInput) -> tuple[Problem, ...]:
        found = real(given)
        if given.part is None and given.writable is None and not found:
            marker = _round_marker(given.documents, "Bookshop.sysml")
            if marker == "final:0":
                p = Problem("invalid", "Bookshop.sysml:1", "syntax issue at line 1")
                return (p, p)
            if marker == "final:1":
                return (Problem("invalid", "Bookshop.sysml:4", "syntax issue at line 4"),)
            if marker == "final:2":
                return (Problem("doc-missing", "Bookshop::Port1", "Port1 missing doc"),)
            if marker == "final:3":
                return (Problem("doc-missing", "Bookshop::Port2", "Port2 missing doc"),)
            if marker == "final:4":
                return (Problem("doc-missing", "Bookshop::Port3", "Port3 missing doc"),)
        return found

    monkeypatch.setattr(checking, "exact_checks", wrapped)

    run = await derivation.run()

    assert run.status is RunStatus.SUCCEEDED
    assert "system/checks.5" in derivation.tasks_run


# --- Task 3.10: truncated recipe, PartCall/RootCall DeriveRequest & seed_version -----------------


async def test_root_call_and_part_call_round_trip_derive_request_and_seed_version() -> None:
    from mage_core.modelstore import ModelVersionId
    from mage_core.runs import DeriveRequest
    from mage_modeling.derivation import names
    from mage_modeling.derivation.names import PartCall
    from mage_modeling.requests import Asked

    request = DeriveRequest(
        until="structure",
        include_views=True,
        no_resume=True,
        no_cache=True,
    )
    root_call = names.RootCall(REPO, request)
    assert names.RootCall.from_json(root_call.to_json()) == root_call
    assert names.RootCall.from_json({"repository_id": REPO}) == names.RootCall(
        REPO, DeriveRequest()
    )

    asked = (
        Asked(
            "Bookshop/Payments",
            "Bookshop/Billing",
            "Billing::InvoicePort",
            "in",
            "amount",
            "ScalarValues::Real",
            "Payments::ChargeOrder",
        ),
    )
    part_call = PartCall(
        repository_id=REPO,
        pass_name="structure",
        instance="structure/Bookshop/Payments",
        path="Bookshop/Payments",
        instruction="Connect pieces.",
        label="0",
        requests=asked,
        request=request,
        seed_version=ModelVersionId("ver_seed_1"),
    )
    assert PartCall.from_json(part_call.to_json()) == part_call

    legacy_payload: dict[str, JsonValue] = {
        "repository_id": REPO,
        "pass": "structure",
        "instance": "structure/Bookshop/Payments",
        "path": "Bookshop/Payments",
        "instruction": "",
        "label": "0",
        "requests": [],
    }
    assert PartCall.from_json(legacy_payload) == PartCall(
        repository_id=REPO,
        pass_name="structure",
        instance="structure/Bookshop/Payments",
        path="Bookshop/Payments",
        instruction="",
        label="0",
        requests=(),
        request=DeriveRequest(),
        seed_version=None,
    )


def test_truncated_recipe_and_plan_preserve_full_eight_steps_and_single_views_append() -> None:
    from mage_core.runs import DECLARED_STEPS, DeriveRequest
    from mage_modeling.derivation import plan as plan_module
    from mage_modeling.derivation.plan import Plan
    from mage_modeling.recipe import check_recipe
    from mage_modeling.stages.specification import SPECIFICATION

    base = Plan(STAGES, RECIPE, SKILLS)

    full = base.for_request(DeriveRequest())
    assert tuple(p.name for p in full.recipe.passes) == DECLARED_STEPS["derive"]
    assert len(full.recipe.passes) == 8
    assert "views@views" not in [p.name for p in full.recipe.passes]

    semantic_only = base.for_request(DeriveRequest(until="views", include_views=False))
    assert tuple(p.name for p in semantic_only.recipe.passes) == DECLARED_STEPS["derive"][:-1]

    expected_duties: list[tuple[str, frozenset[str], bool]] = [
        ("system", frozenset({"parts"}), False),
        ("structure", frozenset({"parts", "structure"}), False),
        ("behavior", frozenset({"parts", "structure", "behavior"}), False),
        ("verification", frozenset({"parts", "structure", "behavior", "verification"}), False),
        (
            "requirements",
            frozenset({"parts", "structure", "behavior", "verification", "requirements"}),
            False,
        ),
        (
            "specification",
            frozenset(
                {
                    "parts",
                    "structure",
                    "behavior",
                    "verification",
                    "requirements",
                    "specification",
                }
            ),
            True,
        ),
        (
            "verdicts",
            frozenset(
                {
                    "parts",
                    "structure",
                    "behavior",
                    "verification",
                    "requirements",
                    "specification",
                    "verdicts",
                }
            ),
            True,
        ),
    ]
    seen_passes: list[str] = []
    for until, expected_held, expects_generator in expected_duties:
        seen_passes.append(until)
        no_views = plan_module.truncated_recipe(
            RECIPE, DeriveRequest(until=until, include_views=False)
        )
        assert tuple(p.name for p in no_views.passes) == tuple(seen_passes)
        check_recipe(no_views, STAGES, SKILLS)

        with_views = base.for_request(DeriveRequest(until=until, include_views=True))
        expected_names = (*seen_passes, f"views@{until}")
        assert tuple(p.name for p in with_views.recipe.passes) == expected_names
        assert [p.name for p in with_views.recipe.passes].count(f"views@{until}") == 1
        check_recipe(with_views.recipe, STAGES, SKILLS)

        views_pass = with_views.pass_named(f"views@{until}")
        assert views_pass == Pass(f"views@{until}", ("views",), "root")
        assert with_views.held(views_pass) == expected_held | {"views"}
        expected_gen = SPECIFICATION.after.generates if expects_generator else None  # type: ignore[union-attr]
        assert with_views.generator(views_pass) is expected_gen


async def test_last_published_ids_before_and_published_facts_thread_seed_version(
    tmp_path: Path,
) -> None:
    from mage_core.modelstore import views_projection_pass
    from mage_modeling.derivation.reads import ids_before, last_published, published_facts
    from mage_modeling.library import MAGE_FILE, MAGE_SYSML
    from mage_modeling.stages import BEHAVIOR, STRUCTURE

    clock = FakeClock(T0)
    models = FakeModelStore(tmp_path / "models", clock=clock)
    sysml = FakeSysmlTool()
    id_sys = '@IdentityMetadata::ElementId { id = "el-sys"; }'
    id_bill = '@IdentityMetadata::ElementId { id = "el-bill"; }'
    id_pay = '@IdentityMetadata::ElementId { id = "el-pay"; }'
    proj = f'@IdentityMetadata::ProjectRef {{ projectId = "{REPO}"; }}'
    billing_doc = (
        "package Billing {\n"
        f"    {proj}\n"
        f"    part def Billing {{\n        {id_bill}\n"
        "        doc /* Bills. */\n"
        '        @Mage::Realization { path = "services/billing.py"; }\n'
        "    }\n}\n"
    )
    payments_doc = (
        "package Payments {\n"
        f"    {proj}\n"
        f"    part def Payments {{\n        {id_pay}\n"
        "        doc /* Pays. */\n"
        '        @Mage::Realization { path = "services/payments/**"; }\n'
        "    }\n}\n"
    )
    struct_docs = [
        SysmlDocument(MAGE_FILE, MAGE_SYSML),
        SysmlDocument(
            "Bookshop.sysml",
            "package Bookshop {\n"
            f"    {proj}\n"
            f"    part def Bookshop {{\n        {id_sys}\n"
            "        doc /* Sells. */\n"
            "        part billing : Billing::Billing;\n"
            "        part payments : Payments::Payments;\n"
            "    }\n}\n",
        ),
        SysmlDocument("Bookshop/Billing.sysml", billing_doc),
        SysmlDocument("Bookshop/Payments.sysml", payments_doc),
    ]
    await models.begin_run(REPO, "run_0", seed=struct_docs)
    v_struct = await models.publish(REPO, "run_0", "structure", code_version="v1")
    await models.write(
        REPO,
        "run_0",
        [SysmlDocument("Bookshop/Views.sysml", "package BookshopViews { }\n")],
        message="views",
    )
    await models.publish(REPO, "run_0", views_projection_pass("structure"), code_version="v1")
    await models.begin_run_from(REPO, "run_1", v_struct.id)

    # Without seed_version, run_0's publication is still rejected.
    assert await last_published(models, sysml, REPO, "run_1") is None
    assert await ids_before(models, sysml, REPO, "run_1") == {}
    assert BEHAVIOR.after is not None
    assert await published_facts(models, sysml, REPO, "run_1", BEHAVIOR.after) is None

    # With seed_version, run_1 reads v_struct (never views@structure) until run_1 publishes.
    seeded_facts = await last_published(models, sysml, REPO, "run_1", seed_version=v_struct.id)
    assert seeded_facts is not None
    seeded_ids = await ids_before(models, sysml, REPO, "run_1", seed_version=v_struct.id)
    assert seeded_ids == {
        "el-sys": "Bookshop::Bookshop",
        "el-bill": "Billing::Billing",
        "el-pay": "Payments::Payments",
    }
    kept_facts = await published_facts(
        models, sysml, REPO, "run_1", BEHAVIOR.after, seed_version=v_struct.id
    )
    assert kept_facts == seeded_facts
    assert STRUCTURE.before is not None
    assert (
        await published_facts(
            models, sysml, REPO, "run_1", STRUCTURE.before, seed_version=v_struct.id
        )
        is None
    )

    # Once run_1 publishes its own pass, last_published switches to run_1's own publication.
    id_act = '@IdentityMetadata::ElementId { id = "el-act"; }'
    await models.write(
        REPO,
        "run_1",
        [
            SysmlDocument(
                "Bookshop/Billing.sysml",
                "package Billing {\n"
                f"    {proj}\n"
                f"    action def Issue {{ {id_act} doc /* Issues. */ }}\n"
                f"    part def Billing {{\n        {id_bill}\n"
                "        doc /* Bills. */\n"
                '        @Mage::Realization { path = "services/billing.py"; }\n'
                "    }\n}\n",
            )
        ],
        message="behavior",
    )
    await models.publish(REPO, "run_1", "behavior", code_version="v1")
    run1_ids = await ids_before(models, sysml, REPO, "run_1", seed_version=v_struct.id)
    assert run1_ids["el-act"] == "Billing::Issue"
    assert run1_ids["el-bill"] == "Billing::Billing"


async def test_last_published_reads_own_run_even_when_another_run_publishes_newer_current(
    tmp_path: Path,
) -> None:
    from mage_modeling.derivation.reads import last_published
    from mage_modeling.library import MAGE_FILE, MAGE_SYSML

    clock = FakeClock(T0)
    models = FakeModelStore(tmp_path / "models", clock=clock)
    sysml = FakeSysmlTool()
    proj = f'@IdentityMetadata::ProjectRef {{ projectId = "{REPO}"; }}'
    billing_doc = SysmlDocument(
        "Bookshop/Billing.sysml",
        f"package Billing {{\n    {proj}\n    part def Billing {{ doc /* Bills. */ }}\n}}\n",
    )
    other_doc = SysmlDocument(
        "Bookshop/Payments.sysml",
        f"package Payments {{\n    {proj}\n    part def Payments {{ doc /* Pays. */ }}\n}}\n",
    )

    await models.begin_run(REPO, "run_1", seed=[SysmlDocument(MAGE_FILE, MAGE_SYSML), billing_doc])
    await models.publish(REPO, "run_1", "system", code_version="v1")
    await models.begin_run(
        REPO, "run_other", seed=[SysmlDocument(MAGE_FILE, MAGE_SYSML), other_doc]
    )
    await models.publish(REPO, "run_other", "system", code_version="v2")

    facts = await last_published(models, sysml, REPO, "run_1")
    assert facts is not None
    assert "Billing::Billing" in {element.qualified_name for element in facts.elements}
    assert "Payments::Payments" not in {element.qualified_name for element in facts.elements}


async def test_checks_final_checks_on_views_projection_validates_only_executed_passes_with_seed(
    tmp_path: Path,
) -> None:
    from mage_core.runs import DeriveRequest
    from mage_modeling.derivation.checking import Checks
    from mage_modeling.derivation.plan import Plan
    from mage_modeling.derivation.spec_readings import SpecChecks
    from mage_modeling.derivation.writing import Writable
    from mage_modeling.library import MAGE_FILE, MAGE_SYSML

    derivation = Derivation(tmp_path, recipe=RECIPE)
    await derivation.start()
    assert derivation.files.digests is not None

    id_sys = '@IdentityMetadata::ElementId { id = "el-sys"; }'
    id_bill = '@IdentityMetadata::ElementId { id = "el-bill"; }'
    id_pay = '@IdentityMetadata::ElementId { id = "el-pay"; }'
    proj = f'@IdentityMetadata::ProjectRef {{ projectId = "{REPO}"; }}'
    struct_docs = [
        SysmlDocument(MAGE_FILE, MAGE_SYSML),
        SysmlDocument(
            "Bookshop.sysml",
            "package Bookshop {\n"
            f"    {proj}\n"
            f"    part def Bookshop {{\n        {id_sys}\n"
            "        doc /* Sells. */\n"
            "        part billing : Billing::Billing;\n"
            "        part payments : Payments::Payments;\n"
            "    }\n}\n",
        ),
        SysmlDocument(
            "Bookshop/Billing.sysml",
            "package Billing {\n"
            f"    {proj}\n"
            f"    part def Billing {{\n        {id_bill}\n"
            "        doc /* Bills. */\n"
            '        @Mage::Realization { path = "services/billing.py"; }\n'
            "    }\n}\n",
        ),
        SysmlDocument(
            "Bookshop/Payments.sysml",
            "package Payments {\n"
            f"    {proj}\n"
            f"    part def Payments {{\n        {id_pay}\n"
            "        doc /* Pays. */\n"
            '        @Mage::Realization { path = "services/payments/**"; }\n'
            "    }\n}\n",
        ),
    ]
    await derivation.models.begin_run(REPO, "run_0", seed=struct_docs)
    v_struct = await derivation.models.publish(REPO, "run_0", "structure", code_version="v1")

    await derivation.models.begin_run_from(REPO, "run_1", v_struct.id)
    draft_docs = await derivation.models.documents(REPO, "run_1")
    facts = await derivation.sysml.facts(draft_docs)
    generated = views_documents(facts, draft_docs)
    await derivation.models.write(REPO, "run_1", generated, message="Compute views@structure")

    request = DeriveRequest(until="structure", include_views=True)
    plan = Plan(STAGES, RECIPE, SKILLS).for_request(request)
    spec_checks = SpecChecks(derivation.specs, derivation.files, derivation.reader, FULL)
    writable = Writable(derivation.files, derivation.sysml, spec_checks)
    checks = Checks(
        derivation.models,
        derivation.files,
        derivation.sysml,
        derivation.repositories,
        derivation.reader,
        plan,
        spec_checks,
        writable,
    )
    views_pass = plan.pass_named("views@structure")

    checked = await checks.final_checks(REPO, "run_1", views_pass, seed_version=v_struct.id)
    assert checking.message(checked) == ""

    # Removing a seeded element ID triggers `id-removed` against `seed_version`.
    without_pay_id = SysmlDocument(
        "Bookshop/Payments.sysml",
        "package Payments {\n"
        f"    {proj}\n"
        "    part def Payments {\n"
        '        doc /* Pays. */\n        @Mage::Realization { path = "services/payments/**"; }\n'
        "    }\n}\n",
    )
    await derivation.models.write(REPO, "run_1", [without_pay_id], message="drop id")
    broken = await checks.final_checks(REPO, "run_1", views_pass, seed_version=v_struct.id)
    assert "id-removed el-pay" in checking.message(broken)


async def test_part_flow_propagates_request_and_seed_version_and_checks_keeps_against_seed(
    tmp_path: Path,
) -> None:
    from mage_core.runs import DeriveRequest
    from mage_modeling.derivation.asking import Asker
    from mage_modeling.derivation.checking import Checks
    from mage_modeling.derivation.gating import Gate
    from mage_modeling.derivation.names import PART_FLOW, PartCall
    from mage_modeling.derivation.parts import PartFlow
    from mage_modeling.derivation.plan import Plan
    from mage_modeling.derivation.spec_readings import SpecChecks
    from mage_modeling.derivation.turn_evidence import Evidence
    from mage_modeling.derivation.turns import TurnRunner
    from mage_modeling.derivation.writing import Writable
    from mage_modeling.library import MAGE_FILE, MAGE_SYSML

    derivation = Derivation(tmp_path, recipe=RECIPE)
    await derivation.start()

    id_sys = '@IdentityMetadata::ElementId { id = "el-sys"; }'
    id_bill = '@IdentityMetadata::ElementId { id = "el-bill"; }'
    id_pay = '@IdentityMetadata::ElementId { id = "el-pay"; }'
    proj = f'@IdentityMetadata::ProjectRef {{ projectId = "{REPO}"; }}'
    struct_docs = [
        SysmlDocument(MAGE_FILE, MAGE_SYSML),
        SysmlDocument(
            "Bookshop.sysml",
            "package Bookshop {\n"
            f"    {proj}\n"
            f"    part def Bookshop {{\n        {id_sys}\n"
            "        doc /* Sells books online. */\n"
            "        part billing : Billing::Billing;\n"
            "        part payments : Payments::Payments;\n"
            "    }\n}\n",
        ),
        SysmlDocument(
            "Bookshop/Billing.sysml",
            "package Billing {\n"
            f"    {proj}\n"
            f"    part def Billing {{\n        {id_bill}\n"
            f"{BILLING_REWORDED}"
            '        @Mage::Realization { path = "services/billing.py"; }\n'
            "    }\n}\n",
        ),
        SysmlDocument(
            "Bookshop/Payments.sysml",
            "package Payments {\n"
            f"    {proj}\n"
            f"    part def Payments {{\n        {id_pay}\n"
            "        doc /* Takes payment for orders. */\n"
            '        @Mage::Realization { path = "services/payments/**"; }\n'
            "    }\n}\n",
        ),
    ]
    await derivation.models.begin_run(REPO, "run_0", seed=struct_docs)
    v_struct = await derivation.models.publish(REPO, "run_0", "structure", code_version="v1")
    await derivation.models.begin_run_from(REPO, "run_1", v_struct.id)

    request = DeriveRequest(until="behavior", include_views=True)
    # Build pipeline from the FULL 8-step recipe so PartFlow / TurnRunner / Asker / Gate must
    # derive the truncated plan from `call.request`.
    plan = Plan(STAGES, RECIPE, SKILLS)
    spec_checks = SpecChecks(derivation.specs, derivation.files, derivation.reader, FULL)
    writable = Writable(derivation.files, derivation.sysml, spec_checks)
    evidence = Evidence(derivation.files, derivation.reader, derivation.sysml, spec_checks)
    checks = Checks(
        derivation.models,
        derivation.files,
        derivation.sysml,
        derivation.repositories,
        derivation.reader,
        plan,
        spec_checks,
        writable,
    )
    gate = Gate(
        derivation.models,
        derivation.files,
        derivation.sysml,
        derivation.repositories,
        checks,
        writable,
        evidence,
    )
    asker = Asker(
        derivation.agents,
        derivation.models,
        derivation.files,
        derivation.sysml,
        derivation.repositories,
        spec_checks,
        writable,
        evidence,
        gate,
    )
    turns = TurnRunner(derivation.models, derivation.files, derivation.sysml, asker, gate)
    part_flow = PartFlow(derivation.models, derivation.files, derivation.sysml, plan, turns)

    seen_calls: list[PartCall] = []

    async def handle_part(context: FlowContext, argument: JsonValue) -> JsonValue:
        seen_calls.append(PartCall.from_json(argument))
        return await part_flow.part(context, argument)

    await derivation.jobs.define_flow(Flow("test.part.behavior", part_flow.part))
    # Replace PART_FLOW behavior with recording handler over FakeJobRunner for a standalone run.
    jobs = FakeJobRunner(derivation.recorder)
    await jobs.define_flow(Flow(PART_FLOW, handle_part))

    async def root_body(context: FlowContext, argument: JsonValue) -> JsonValue:
        call = PartCall(
            REPO,
            "behavior",
            "behavior/Bookshop",
            None,
            "",
            "0",
            request=request,
            seed_version=v_struct.id,
        )
        return (await context.children(PART_FLOW, [(call.instance, call.to_json())]))[0]

    await jobs.define_flow(Flow("derive.test", root_body))
    await jobs.define(JobDefinition("derive.test", root="derive.test"))
    await jobs.start()
    try:
        run_rec = Run.new("run_1", REPO, "derive", T0, trigger="manual", request=request)
        await derivation.recorder.queued(run_rec)
        derivation.script(f"{BILLING_BEHAVIOR}.0", rewording_billing_back_then_not)

        await jobs.submit(
            "run_1", "derive.test", partition_key=REPO, argument={"repository_id": REPO}
        )
        await jobs.wait("run_1", timeout_s=10)
    finally:
        await jobs.stop()

    # All child PartCalls received the propagated DeriveRequest and seed_version.
    assert len(seen_calls) == 3  # Bookshop, Billing, Payments
    assert all(c.request == request and c.seed_version == v_struct.id for c in seen_calls)
    # Billing's behavior turn checks `keeps` against `v_struct` and rejects changes until restored.
    reworded, restored = derivation.agents.checked_by[f"{BILLING_BEHAVIOR}.0"]
    assert reworded.startswith("published-changed Billing::Billing: ")
    assert restored == "0 problems"


async def test_root_flow_until_structure_publishes_checkpoint_and_views_projection(
    tmp_path: Path,
) -> None:
    derivation = Derivation(tmp_path, stages=STAGES, recipe=RECIPE, states=True)
    await derivation.start()
    try:
        run = await derivation.run(
            "run_1", request=DeriveRequest(until="structure", include_views=True)
        )
    finally:
        await derivation.jobs.stop()

    assert run.status is RunStatus.SUCCEEDED
    assert [step.name for step in run.steps] == ["system", "structure", "views@structure"]
    versions = await derivation.models.list_versions(REPO, include_projections=True)
    assert [v.pass_name for v in reversed(versions)] == ["system", "structure", "views@structure"]
    semantic = await derivation.models.list_versions(REPO, include_projections=False)
    assert [v.pass_name for v in reversed(semantic)] == ["system", "structure"]
    struct_cp = semantic[0].checkpoint
    assert struct_cp is not None
    assert struct_cp.last_semantic_stage == "structure"
    assert struct_cp.completed_stages == ("system", "structure")
    assert struct_cp.code_version == "v1"
    assert struct_cp.workflow_revision == WORKFLOW_REVISION
    assert versions[0].checkpoint is None  # projection has no semantic checkpoint
    # Notes were snapshotted at publication time for the semantic version.
    seeded = await derivation.files.seed_notes(REPO, "run_probe", semantic[0].id)
    assert seeded.is_dir()


async def test_root_flow_resumes_from_verified_checkpoint_and_skips_inherited_steps(
    tmp_path: Path,
) -> None:
    derivation = Derivation(
        tmp_path,
        stages=STAGES,
        recipe=RECIPE,
        states=True,
        effective_policies={"review": "behavior-specification"},
    )
    await derivation.start()
    try:
        r1 = await derivation.run(
            "run_1", request=DeriveRequest(until="structure", include_views=True)
        )
        assert r1.status is RunStatus.SUCCEEDED
        v_struct = (await derivation.models.list_versions(REPO, include_projections=False))[0]
        asked_before = len(derivation.turns)

        r2 = await derivation.run(
            "run_2", request=DeriveRequest(until="behavior", include_views=True)
        )
    finally:
        await derivation.jobs.stop()

    assert r2.status is RunStatus.SUCCEEDED
    assert r2.step("system").inherited is True
    assert r2.step("system").seed_version == v_struct.id
    assert r2.step("structure").inherited is True
    assert r2.step("structure").seed_version == v_struct.id
    assert r2.step("behavior").inherited is False
    assert r2.step("behavior").seed_version is None
    new_turns = derivation.turns[asked_before:]
    assert new_turns
    assert all(turn.startswith("behavior/") for turn in new_turns)
    versions = await derivation.models.list_versions(REPO, include_projections=True)
    run2_passes = [v.pass_name for v in reversed(versions) if v.run_id == "run_2"]
    assert run2_passes == ["behavior", "views@behavior"]


async def test_root_flow_early_until_after_full_run_selects_earlier_semantic_seed(
    tmp_path: Path,
) -> None:
    derivation = Derivation(tmp_path, stages=STAGES, recipe=RECIPE, states=True)
    await derivation.start()
    try:
        assert (
            await derivation.run(
                "run_1", request=DeriveRequest(until="structure", include_views=True)
            )
        ).status is RunStatus.SUCCEEDED
        v_struct = (await derivation.models.list_versions(REPO, include_projections=False))[0]
        assert (
            await derivation.run("run_2", request=DeriveRequest(until="views", include_views=True))
        ).status is RunStatus.SUCCEEDED

        # Running `--until structure` later must pick `v_struct`, not `verdicts`.
        r3 = await derivation.run(
            "run_3", request=DeriveRequest(until="structure", include_views=True)
        )
    finally:
        await derivation.jobs.stop()

    assert r3.status is RunStatus.SUCCEEDED
    assert r3.step("structure").inherited is True
    assert r3.step("structure").seed_version == v_struct.id


@pytest.mark.parametrize(
    "tamper",
    [
        "no_resume",
        "missing_kept_digest",
        "changed_bytes_same_label",
        "changed_graph_sha",
        "changed_workflow_revision",
        "changed_review_policy",
        "changed_spec_checks",
        "changed_inherited_stage_effort",
        "missing_checkpoint_metadata",
    ],
)
async def test_root_flow_refuses_mismatched_checkpoint_and_falls_back_cold(
    tmp_path: Path, tamper: str
) -> None:
    d1 = Derivation(
        tmp_path / "run1",
        stages=STAGES,
        recipe=RECIPE,
        states=True,
        effective_policies={
            "review": "all",
            "stage_effort": {"system": "low", "structure": "medium", "behavior": "low"},
        },
    )
    await d1.start()
    try:
        r1 = await d1.run("run_1", request=DeriveRequest(until="structure", include_views=True))
        assert r1.status is RunStatus.SUCCEEDED
        v_struct = (await d1.models.list_versions(REPO, include_projections=False))[0]
        published_struct = await d1.models.published(REPO, v_struct.id)
        assert published_struct is not None
    finally:
        await d1.jobs.stop()

    if tamper == "missing_checkpoint_metadata":
        d2 = Derivation(
            tmp_path / "run2",
            stages=STAGES,
            recipe=RECIPE,
            states=True,
            effective_policies={
                "review": "all",
                "stage_effort": {"structure": "medium", "behavior": "high"},
            },
        )
        await d2.start()
        try:
            await d2.models.begin_run(REPO, "run_legacy", seed=published_struct.documents)
            await d2.models.publish(
                REPO, "run_legacy", "structure", code_version="v1", checkpoint=None
            )
            r2 = await d2.run("run_2", request=DeriveRequest(until="behavior", include_views=True))
        finally:
            await d2.jobs.stop()
    else:
        d2 = Derivation(
            d1.folder,
            stages=STAGES,
            recipe=RECIPE,
            states=True,
            deadlines=FAST if tamper == "changed_spec_checks" else FULL,
            workflow_revision=(
                WORKFLOW_REVISION + 1
                if tamper == "changed_workflow_revision"
                else WORKFLOW_REVISION
            ),
            effective_policies={
                "review": "off" if tamper == "changed_review_policy" else "all",
                "stage_effort": {
                    "system": "high" if tamper == "changed_inherited_stage_effort" else "low",
                    "structure": "medium",
                    "behavior": "high",
                },
            },
            models=d1.models,
            files=d1.files,
            disk=d1.disk,
            ids=d1.ids,
        )
        await d2.start()
        try:
            if tamper == "missing_kept_digest":
                assert d2.files.digests is not None
                d2.files.digests = {k: v for k, v in d2.files.digests.items() if k != "README.md"}
            elif tamper == "changed_bytes_same_label":
                assert d2.files.digests is not None
                d2.disk.write(posixpath.join(str(d1.folder / "repo"), "README.md"), b"# altered\n")
                d2.files.digests = {
                    **d2.files.digests,
                    "README.md": hashlib.sha256(b"# altered\n").hexdigest(),
                }
            elif tamper == "changed_graph_sha":
                d2.files.graph_text = d2.files.graph_text + "\n"

            r2 = await d2.run(
                "run_2",
                request=DeriveRequest(
                    until="behavior", include_views=True, no_resume=(tamper == "no_resume")
                ),
            )
        finally:
            await d2.jobs.stop()

    assert r2.status is RunStatus.SUCCEEDED, r2.error
    assert all(not step.inherited and step.seed_version is None for step in r2.steps)
    assert any(turn.startswith("system/") for turn in d2.turns)
    assert any(turn.startswith("structure/") for turn in d2.turns)


async def test_root_flow_allows_stage_effort_override_on_future_non_inherited_stage(
    tmp_path: Path,
) -> None:
    d = Derivation(
        tmp_path,
        stages=STAGES,
        recipe=RECIPE,
        states=True,
        effective_policies={
            "review": "behavior-specification",
            "stage_effort": {"structure": "medium"},
        },
    )
    await d.start()
    try:
        r1 = await d.run("run_1", request=DeriveRequest(until="structure", include_views=True))
        assert r1.status is RunStatus.SUCCEEDED
    finally:
        await d.jobs.stop()

    # Override ONLY `behavior` effort (`structure` remains `"medium"`).
    d2 = Derivation(
        d.folder,
        stages=STAGES,
        recipe=RECIPE,
        states=True,
        effective_policies={
            "review": "behavior-specification",
            "stage_effort": {"structure": "medium", "behavior": "high"},
        },
        models=d.models,
        files=d.files,
        disk=d.disk,
        ids=d.ids,
    )
    await d2.start()
    try:
        r2 = await d2.run("run_2", request=DeriveRequest(until="behavior", include_views=True))
    finally:
        await d2.jobs.stop()

    assert r2.status is RunStatus.SUCCEEDED, r2.error
    assert r2.step("system").inherited is True
    assert r2.step("structure").inherited is True
    assert r2.step("behavior").inherited is False

    # Override `structure` effort while leaving `system` unchanged: inherits `system` and re-runs
    # `structure` + `behavior`.
    d3 = Derivation(
        d.folder,
        stages=STAGES,
        recipe=RECIPE,
        states=True,
        effective_policies={
            "review": "behavior-specification",
            "stage_effort": {"structure": "high", "behavior": "high"},
        },
        models=d.models,
        files=d.files,
        disk=d.disk,
        ids=d.ids,
    )
    await d3.start()
    try:
        r3 = await d3.run("run_3", request=DeriveRequest(until="behavior", include_views=True))
    finally:
        await d3.jobs.stop()

    assert r3.status is RunStatus.SUCCEEDED, r3.error
    assert r3.step("system").inherited is True
    assert r3.step("structure").inherited is False
    assert r3.step("behavior").inherited is False


async def test_root_flow_fully_inherited_until_without_views_publishes_clean_seed_on_main(
    tmp_path: Path,
) -> None:
    derivation = Derivation(tmp_path, stages=STAGES, recipe=RECIPE, states=True)
    await derivation.start()
    try:
        full = await derivation.run(
            "run_full", request=DeriveRequest(until="views", include_views=True)
        )
        assert full.status is RunStatus.SUCCEEDED
        v_struct = next(
            v
            for v in await derivation.models.list_versions(REPO, include_projections=False)
            if v.pass_name == "structure"
        )
        asked_before = len(derivation.turns)

        r2 = await derivation.run(
            "run_struct_no_views",
            request=DeriveRequest(until="structure", include_views=False),
        )
        head = (await derivation.models.list_versions(REPO, include_projections=True))[0]
        latest = await derivation.models.published(REPO, head.id)
    finally:
        await derivation.jobs.stop()

    assert r2.status is RunStatus.SUCCEEDED
    assert latest is not None
    assert r2.step("system").inherited is True
    assert r2.step("structure").inherited is True
    assert r2.step("structure").seed_version == v_struct.id
    assert len(derivation.turns) == asked_before
    assert head.run_id == "run_struct_no_views"
    assert head.pass_name == "structure"
    assert head.checkpoint is not None
    assert head.checkpoint.last_semantic_stage == "structure"
    doc_paths = {d.path for d in latest.documents}
    assert not any(p.endswith("Views.sysml") for p in doc_paths)
    assert not any("Specifications" in p or "Requirements" in p for p in doc_paths)
    realizations = derivation.models.realizations(REPO)
    assert realizations is not None
    assert realizations["version_id"] == str(head.id)
    assert "Billing::Billing" in cast(dict[str, object], realizations["parts"])


async def test_root_flow_publish_computes_and_forwards_realizations_from_facts(
    tmp_path: Path,
) -> None:
    derivation = Derivation(tmp_path, stages=STAGES, recipe=STRUCTURE_RECIPE, states=True)
    await derivation.start()
    try:
        run = await derivation.run("run_1")
    finally:
        await derivation.jobs.stop()

    assert run.status is RunStatus.SUCCEEDED
    current = await derivation.models.current(REPO)
    assert current is not None
    realizations = derivation.models.realizations(REPO)
    assert realizations is not None
    assert realizations["version_id"] == str(current.version.id)
    parts = cast(dict[str, dict[str, object]], realizations["parts"])
    assert parts["Billing::Billing"]["patterns"] == ["services/billing.py"]
    assert parts["Payments::Payments"]["patterns"] == ["services/payments/**"]
    assert parts["Payments::Checkout"]["patterns"] == ["services/payments/api.py"]
    assert parts["Gateway::Gateway"]["patterns"] == ["services/payments/gateway.py"]


def _reuse_derivation(
    base: Derivation,
    *,
    recipe: Recipe | None = None,
    relations: Iterable[RelationExample] = (),
) -> Derivation:
    return Derivation(
        base.folder,
        stages=base.stages,
        recipe=base.recipe if recipe is None else recipe,
        relations=relations if relations else base.relations,
        specs=base.specs,
        states=base.states,
        skills=base.skills,
        deadlines=base.deadlines,
        workflow_revision=base.workflow_revision,
        effective_policies=base.effective_policies,
        models=base.models,
        files=base.files,
        disk=base.disk,
        ids=base.ids,
    )


def _digest_of(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def test_derive_request_json_round_trip_scope_and_parts_with_defaults() -> None:
    from mage_modeling.derivation.names import derive_request_from_json, derive_request_to_json

    encoded = derive_request_to_json(
        DeriveRequest(scope="drifted", parts=("Payments::Payments", "Bookshop::Bookshop"))
    )
    assert encoded["scope"] == "drifted"  # type: ignore[index]
    assert encoded["parts"] == ["Payments::Payments", "Bookshop::Bookshop"]  # type: ignore[index]

    decoded = derive_request_from_json(encoded)
    assert decoded == DeriveRequest(
        scope="drifted", parts=("Payments::Payments", "Bookshop::Bookshop")
    )

    legacy = derive_request_from_json(
        {"until": "behavior", "include_views": False, "no_resume": True, "no_cache": True}
    )
    assert legacy == DeriveRequest(
        until="behavior",
        include_views=False,
        no_resume=True,
        no_cache=True,
        scope="full",
        parts=(),
    )


async def test_incremental_drifted_ignores_checkpoint_digest_mismatch_unlike_until_resume(
    tmp_path: Path,
) -> None:
    d1 = Derivation(tmp_path, recipe=RECIPE, states=True)
    await d1.start()
    try:
        r1 = await d1.run("run_1")
        assert r1.status is RunStatus.SUCCEEDED, r1.error
    finally:
        await d1.jobs.stop()

    v1_verdicts = next(
        v
        for v in await d1.models.list_versions(REPO, include_projections=False)
        if v.pass_name == "verdicts"
    )
    assert d1.files.digests is not None
    d1.files.digests = {**d1.files.digests, PAYMENTS_CODE: _digest_of("edited payments v2")}

    # `--until` resume refuses the baseline when digests changed; `scope="drifted"` selects it!
    d2 = _reuse_derivation(d1)
    await d2.start()
    try:
        r2 = await d2.run("run_2", request=DeriveRequest(scope="drifted"))
    finally:
        await d2.jobs.stop()

    assert r2.status is RunStatus.SUCCEEDED, r2.error
    assert r2.step("system").inherited is True
    assert r2.step("system").seed_version == v1_verdicts.id
    assert not any(t.startswith("system/") for t in d2.turns)


async def test_incremental_drifted_run_runs_cone_only_and_checkpoints_verdicts_only(
    tmp_path: Path,
) -> None:
    d1 = Derivation(tmp_path, recipe=RECIPE, states=True)
    d1.disk.write(str(tmp_path / "repo" / PAYMENTS_CODE), b"def charge_order():\n    return 1\n")
    d1.disk.write(
        str(tmp_path / "repo" / "services" / "payments" / "refunds.py"),
        b"def refund():\n    return True\n",
    )
    d1.files.code = d1.files.code | {"services/payments/refunds.py"}
    d1.files.kept = d1.files.kept | {"services/payments/refunds.py"}

    def payments_cut_with_refunds(request: TurnRequest) -> ScriptedTurn:
        payments = edited(
            request,
            "Bookshop/Payments.sysml",
            (
                "package Payments {\n",
                "package Payments {\n"
                "    part def Checkout {\n"
                "        doc /* Takes the payment of one order. */\n"
                '        @Mage::Realization { path = "services/payments/api.py"; }\n'
                '        @Mage::Realization { path = "services/payments/refunds.py"; }\n'
                "    }\n",
            ),
            (
                PAYMENTS_REALIZATION,
                PAYMENTS_REALIZATION
                + "        part checkout : Checkout;\n        part gateway : Gateway::Gateway;\n",
            ),
        )
        return ScriptedTurn(
            attempts=((payments, ("Bookshop/Payments/Gateway.sysml", GATEWAY)),),
            result=satisfied({"summary": "Cut off the gateway."}),
        )

    d1.script("structure/Bookshop/Payments/structure.before.0", payments_cut_with_refunds)
    await d1.start()
    try:
        r1 = await d1.run("run_1")
        assert r1.status is RunStatus.SUCCEEDED, r1.error
    finally:
        await d1.jobs.stop()

    v1_verdicts = next(
        v
        for v in await d1.models.list_versions(REPO, include_projections=False)
        if v.pass_name == "verdicts"
    )
    assert d1.files.digests is not None
    # Remove `services/payments/refunds.py` while keeping `api.py` (`Checkout` stays intact;
    # conformance emits `pattern-matches-nothing` on `Payments::Checkout` -> Payments + Bookshop).
    d1.files.code = d1.files.code - {"services/payments/refunds.py"}
    d1.files.kept = d1.files.kept - {"services/payments/refunds.py"}
    d1.files.digests = {
        k: v for k, v in d1.files.digests.items() if k != "services/payments/refunds.py"
    }

    d2 = _reuse_derivation(d1)
    structure_prompts: dict[str, str] = {}

    def payments_structure_refresh(request: TurnRequest) -> ScriptedTurn:
        structure_prompts[request.message_id] = request.message
        doc = edited(
            request,
            "Bookshop/Payments.sysml",
            ('        @Mage::Realization { path = "services/payments/refunds.py"; }\n', ""),
        )
        return ScriptedTurn(
            attempts=((doc,),),
            result=satisfied({"summary": "Removed deleted refunds realization."}),
        )

    d2.script("structure/Bookshop/Payments/structure.before.0", payments_structure_refresh)
    await d2.start()
    try:
        r2 = await d2.run("run_2", request=DeriveRequest(scope="drifted"))
        run2_versions = [
            v
            for v in await d2.models.list_versions(REPO, include_projections=True)
            if v.run_id == "run_2"
        ]
    finally:
        await d2.jobs.stop()

    assert r2.status is RunStatus.SUCCEEDED, r2.error
    assert r2.step("system").inherited is True
    assert r2.step("system").seed_version == v1_verdicts.id
    assert r2.step("structure").inherited is False
    assert r2.step("behavior").inherited is False
    assert r2.step("specification").inherited is False
    assert r2.step("verdicts").inherited is False

    # Unaffected parts Billing & Gateway must NOT open any agent turns in cone passes!
    assert not any(
        "/Bookshop/Billing/" in t or "/Bookshop/Payments/Gateway/" in t for t in d2.turns
    )
    # Payments and its cone Bookshop ran across cone passes.
    assert any(t.startswith("structure/Bookshop/Payments/") for t in d2.turns)
    assert any(t.startswith("structure/Bookshop/structure.after.") for t in d2.turns)
    assert not any(t.startswith("structure/Bookshop/structure.before.") for t in d2.turns)
    assert "refresh" in structure_prompts["structure/Bookshop/Payments/structure.before.0"].lower()
    assert any(t.startswith("behavior/Bookshop/Payments/") for t in d2.turns)
    assert "specification/Bookshop/Payments/specification.after.0/needed" in d2.tasks_run
    assert not any(
        "/Bookshop/Billing/" in k or "/Bookshop/Payments/Gateway/" in k for k in d2.tasks_run
    )
    assert any(t.startswith("requirements/Bookshop/") for t in d2.turns)

    # CheckpointMetadata ONLY on `verdicts` (None on every earlier pass and on `views`).
    by_pass = {v.pass_name: v for v in run2_versions}
    for pass_name in (
        "structure",
        "behavior",
        "verification",
        "requirements",
        "specification",
        "views",
    ):
        if pass_name in by_pass:
            assert by_pass[pass_name].checkpoint is None, pass_name
    verdicts_v2 = by_pass["verdicts"]
    assert verdicts_v2.checkpoint is not None
    assert tuple(verdicts_v2.checkpoint.completed_stages) == tuple(
        p.name for p in RECIPE.passes if p.name != "views"
    )
    assert "scope" not in verdicts_v2.checkpoint.effective_policies
    assert "invalidated" not in verdicts_v2.checkpoint.effective_policies
    assert "seed_version" not in verdicts_v2.checkpoint.effective_policies

    # Subsequent drifted run advances baseline cleanly to `verdicts_v2`.
    d3 = _reuse_derivation(d2)
    d3.script("structure/Bookshop/Payments/structure.before.0", modelled_whole)
    await d3.start()
    try:
        r3 = await d3.run(
            "run_3", request=DeriveRequest(scope="drifted", parts=("Payments::Payments",))
        )
    finally:
        await d3.jobs.stop()
    assert r3.status is RunStatus.SUCCEEDED, r3.error
    assert r3.step("system").seed_version == verdicts_v2.id


async def test_incremental_test_only_drift_keeps_canonical_checkpoint_order(tmp_path: Path) -> None:
    tests = frozenset({"tests/test_billing.py", "tests/test_payments.py"})
    relations = (
        RelationExample("tests/test_billing.py", "test_b()", "calls", BILLING_CODE, "issue()"),
        RelationExample("tests/test_payments.py", "test_p()", "calls", PAYMENTS_CODE, "charge()"),
    )
    d1 = Derivation(tmp_path, recipe=RECIPE, tests=tests, relations=relations, states=True)
    d1.disk.write(
        str(tmp_path / "repo" / "tests" / "test_billing.py"),
        b"def test_b():\n    assert True\n",
    )
    d1.disk.write(
        str(tmp_path / "repo" / "tests" / "test_payments.py"),
        b"def test_p():\n    assert 1 == 1\n",
    )

    def billing_ver_v1(request: TurnRequest) -> ScriptedTurn:
        doc = (
            "Bookshop/BillingVerification.sysml",
            "package BillingVerification {\n"
            "    verification def InvoiceCheck {\n"
            "        doc /* Checks billing. */\n"
            '        @Mage::Realization { path = "tests/test_billing.py"; }\n'
            '        @Mage::Source { path = "tests/test_billing.py"; quote = "assert True"; }\n'
            "        subject billing : Billing::Billing;\n"
            "    }\n}\n",
        )
        return ScriptedTurn(
            attempts=((doc,),),
            result=satisfied({"summary": "Billing verification."}),
        )

    def payments_ver_v1(request: TurnRequest) -> ScriptedTurn:
        doc = (
            "Bookshop/PaymentsVerification.sysml",
            "package PaymentsVerification {\n"
            "    verification def PaymentCheck {\n"
            "        doc /* Checks payments. */\n"
            '        @Mage::Realization { path = "tests/test_payments.py"; }\n'
            '        @Mage::Source { path = "tests/test_payments.py"; quote = "assert 1 == 1"; }\n'
            "        subject checkout : Payments::Checkout;\n"
            "    }\n}\n",
        )
        return ScriptedTurn(
            attempts=((doc,),),
            result=satisfied({"summary": "Payments verification."}),
        )

    d1.script("verification/Bookshop/Billing/verification.after.0", billing_ver_v1)
    d1.script("verification/Bookshop/Payments/verification.after.0", payments_ver_v1)
    await d1.start()
    try:
        r1 = await d1.run("run_1")
        assert r1.status is RunStatus.SUCCEEDED, r1.error
    finally:
        await d1.jobs.stop()

    assert d1.files.digests is not None
    extra_test = "tests/test_payments_refund.py"
    extra_code = "def test_refund_extra():\n    assert True\n"
    d1.disk.write(str(tmp_path / "repo" / extra_test), extra_code.encode())
    d1.files.tests = d1.files.tests | {extra_test}
    d1.files.code = d1.files.code | {extra_test}
    d1.files.kept = d1.files.kept | {extra_test}
    d1.files.digests = {**d1.files.digests, extra_test: _digest_of(extra_code)}
    extra_relations = (
        *relations,
        RelationExample(extra_test, "test_refund_extra()", "calls", PAYMENTS_CODE, "charge()"),
    )
    d1.files.file_relations = extra_relations

    def payments_ver_v2(request: TurnRequest) -> ScriptedTurn:
        doc = edited(
            request,
            "Bookshop/PaymentsVerification.sysml",
            (
                '        @Mage::Realization { path = "tests/test_payments.py"; }\n',
                '        @Mage::Realization { path = "tests/test_payments.py"; }\n'
                '        @Mage::Realization { path = "tests/test_payments_refund.py"; }\n',
            ),
        )
        return ScriptedTurn(
            attempts=((doc,),),
            result=satisfied({"summary": "Updated Payments verification."}),
        )

    d2 = _reuse_derivation(d1, relations=extra_relations)
    d2.script("verification/Bookshop/Payments/verification.after.0", payments_ver_v2)
    await d2.start()
    try:
        r2 = await d2.run("run_2", request=DeriveRequest(scope="drifted"))
        run2_versions = [
            v
            for v in await d2.models.list_versions(REPO, include_projections=False)
            if v.run_id == "run_2"
        ]
    finally:
        await d2.jobs.stop()

    assert r2.status is RunStatus.SUCCEEDED, r2.error
    for name in ("system", "structure", "behavior", "specification"):
        assert r2.step(name).inherited is True, name
    assert r2.step("verification").inherited is False
    assert r2.step("requirements").inherited is False
    assert r2.step("verdicts").inherited is False
    assert any(t.startswith("verification/Bookshop/Payments/") for t in d2.turns)
    assert not any(t.startswith("verification/Bookshop/Billing/") for t in d2.turns)

    verdicts_v2 = next(v for v in run2_versions if v.pass_name == "verdicts")
    assert verdicts_v2.checkpoint is not None
    assert tuple(verdicts_v2.checkpoint.completed_stages) == tuple(
        p.name for p in RECIPE.passes if p.name != "views"
    )

    # Next incremental run must recognise `verdicts_v2` as valid baseline!
    d3 = _reuse_derivation(d2)
    d3.script("structure/Bookshop/Payments/structure.before.0", modelled_whole)
    await d3.start()
    try:
        r3 = await d3.run(
            "run_3", request=DeriveRequest(scope="drifted", parts=("Payments::Payments",))
        )
    finally:
        await d3.jobs.stop()
    assert r3.status is RunStatus.SUCCEEDED, r3.error
    assert r3.step("system").seed_version == verdicts_v2.id


async def test_incremental_fallback_to_full_on_unassigned_new_code(tmp_path: Path) -> None:
    d1 = Derivation(tmp_path, recipe=RECIPE, states=True)
    await d1.start()
    try:
        r1 = await d1.run("run_1")
        assert r1.status is RunStatus.SUCCEEDED, r1.error
    finally:
        await d1.jobs.stop()

    assert d1.files.digests is not None
    d1.disk.write(str(tmp_path / "repo" / "services" / "brand_new.py"), b"def x():\n    return 0\n")
    d1.files.code = d1.files.code | {"services/brand_new.py"}
    d1.files.kept = d1.files.kept | {"services/brand_new.py"}
    d1.files.digests = {**d1.files.digests, "services/brand_new.py": _digest_of("new service")}

    def system_with_unassigned(request: TurnRequest) -> ScriptedTurn:
        bookshop = BOOKSHOP.replace(
            "    part def Bookshop {",
            '    part def Bookshop {\n        @Mage::Unassigned { path = "services/brand_new.py"; }',  # noqa: E501
        )
        return ScriptedTurn(
            attempts=(
                (
                    ("Bookshop.sysml", bookshop),
                    ("Bookshop/Billing.sysml", BILLING),
                    ("Bookshop/Payments.sysml", PAYMENTS),
                ),
            ),
            result=satisfied({"summary": "Bookshop with unassigned file."}),
        )

    d2 = _reuse_derivation(d1)
    d2.script("system/@root/system.before.0", system_with_unassigned)
    await d2.start()
    try:
        r2 = await d2.run("run_2", request=DeriveRequest(scope="drifted"))
        run2_versions = [
            v
            for v in await d2.models.list_versions(REPO, include_projections=False)
            if v.run_id == "run_2"
        ]
    finally:
        await d2.jobs.stop()

    assert r2.status is RunStatus.SUCCEEDED, r2.error
    assert all(not step.inherited and step.seed_version is None for step in r2.steps)
    assert any(t.startswith("system/") for t in d2.turns)
    # Full fallback restores normal checkpoint metadata per semantic stage.
    assert any(v.pass_name == "structure" and v.checkpoint is not None for v in run2_versions)


async def test_incremental_in_flow_empty_cone_publishes_no_redundant_version(
    tmp_path: Path,
) -> None:
    d1 = Derivation(tmp_path, recipe=RECIPE, states=True)
    await d1.start()
    try:
        r1 = await d1.run("run_1")
        assert r1.status is RunStatus.SUCCEEDED, r1.error
        versions_before = await d1.models.list_versions(REPO, include_projections=True)
    finally:
        await d1.jobs.stop()

    # Drift cleared before durable cone task runs: empty cone + zero findings -> no new version.
    d2 = _reuse_derivation(d1)
    await d2.start()
    try:
        r2 = await d2.run("run_2", request=DeriveRequest(scope="drifted"))
        versions_after = await d2.models.list_versions(REPO, include_projections=True)
    finally:
        await d2.jobs.stop()

    assert r2.status is RunStatus.SUCCEEDED, r2.error
    assert all(step.inherited is True for step in r2.steps)
    assert d2.turns == []
    assert [v.id for v in versions_after] == [v.id for v in versions_before]


async def test_incremental_behavior_adr0048_pull_extends_invalidation(tmp_path: Path) -> None:
    clean_stages = {
        **STAGES,
        "verdicts": replace(
            STAGES["verdicts"],
            compute=writing(
                SysmlDocument(
                    "Bookshop/Specifications.sysml",
                    "package BookshopSpecifications {}\n",
                )
            ),
        ),
    }
    d1 = Derivation(
        tmp_path,
        stages=clean_stages,
        recipe=RECIPE,
        relations=(CALLS_GATEWAY,),
        uses=BILLING_USES_PAYMENTS,
        states=True,
    )
    await d1.start()
    with_ports(d1)
    d1.script(PAYMENTS_CONNECT, making(ties_checkout_to_gateway))
    try:
        r1 = await d1.run("run_1")
        assert r1.status is RunStatus.SUCCEEDED, r1.error
    finally:
        await d1.jobs.stop()

    def payments_not_specified(request: TurnRequest) -> ScriptedTurn:
        doc = edited(
            request,
            "Bookshop/Payments.sysml",
            (
                "    part def Checkout {\n",
                "    part def Checkout {\n"
                '        @Mage::NotSpecified { reason = "ADR 0048 test."; }\n',
            ),
        )
        return ScriptedTurn(
            attempts=((doc,),),
            result=satisfied({"summary": "Marked not specified.", "again": []}),
        )

    def req_with_charge_order(request: TurnRequest) -> ScriptedTurn:
        doc = (
            "Bookshop/Requirements.sysml",
            "package BookshopRequirements {\n"
            '    @Mage::NoRequirements { path = "README.md"; reason = "Overview only."; }\n'
            '    @Mage::NotAUseCase { way = "Payments::ChargeOrder"; '
            'reason = "Internal way in."; }\n'
            "}\n",
        )
        return ScriptedTurn(
            attempts=((doc,),),
            result=satisfied({"summary": "Done.", "satisfies": [], "verifies": []}),
        )

    d2 = Derivation(
        d1.folder,
        stages=clean_stages,
        recipe=d1.recipe,
        relations=d1.relations,
        specs=d1.specs,
        states=d1.states,
        skills=d1.skills,
        deadlines=d1.deadlines,
        workflow_revision=d1.workflow_revision,
        effective_policies=d1.effective_policies,
        models=d1.models,
        files=d1.files,
        disk=d1.disk,
        ids=d1.ids,
    )
    d2.script("structure/Bookshop/Payments/structure.before.0", modelled_whole)
    d2.script(PAYMENTS_CONNECT, modelled_whole)
    d2.script(
        "behavior/Bookshop/Payments/behavior.after.0",
        asking(PAYMENTS_FILE, CHARGE_ORDER, SETTLED),
    )
    d2.script(BILLING_ANSWERS, adding_the_item("settled", "SettledAmount"))
    d2.script("requirements/Bookshop/requirements.after.0", req_with_charge_order)
    d2.script("specification/Bookshop/Payments/specification.after.0", payments_not_specified)
    await d2.start()
    try:
        r2 = await d2.run(
            "run_2", request=DeriveRequest(scope="drifted", parts=("Payments::Payments",))
        )
    finally:
        await d2.jobs.stop()

    assert r2.status is RunStatus.SUCCEEDED, r2.error
    assert BILLING_ANSWERS in d2.turns


async def test_incremental_requirements_only_finding_runs_requirements_through_views(
    tmp_path: Path,
) -> None:
    d1 = Derivation(tmp_path, recipe=RECIPE, states=True)
    await d1.start()
    try:
        r1 = await d1.run("run_1")
        assert r1.status is RunStatus.SUCCEEDED, r1.error
    finally:
        await d1.jobs.stop()

    # Remove `README.md` from `kept` so `Requirements.sysml`'s `@Mage::NoRequirements` becomes
    # a requirements-only conformance finding (`plan.is_empty` True, `report.findings` non-empty).
    assert d1.files.digests is not None
    d1.files.kept = d1.files.kept - {"README.md"}
    d1.files.digests = {k: v for k, v in d1.files.digests.items() if k != "README.md"}

    def req_clean(request: TurnRequest) -> ScriptedTurn:
        doc = (
            "Bookshop/Requirements.sysml",
            "package BookshopRequirements {\n}\n",
        )
        return ScriptedTurn(
            attempts=((doc,),),
            result=satisfied(
                {"summary": "Removed stale README note.", "satisfies": [], "verifies": []}
            ),
        )

    d2 = _reuse_derivation(d1)
    d2.script("requirements/Bookshop/requirements.after.0", req_clean)
    d2.script("requirements/Bookshop/requirements.after.1", req_clean)
    await d2.start()
    try:
        r2 = await d2.run("run_2", request=DeriveRequest(scope="drifted"))
    finally:
        await d2.jobs.stop()

    assert r2.status is RunStatus.SUCCEEDED, r2.error
    for name in ("system", "structure", "behavior", "verification", "specification"):
        assert r2.step(name).inherited is True, name
    for name in ("requirements", "verdicts", "views"):
        assert r2.step(name).inherited is False, name
    assert any(t.startswith("requirements/Bookshop/") for t in d2.turns)


async def test_incremental_final_checks_round_trip_bypasses_part_filter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    d1 = Derivation(tmp_path, recipe=RECIPE, states=True)
    await d1.start()
    try:
        r1 = await d1.run("run_1")
        assert r1.status is RunStatus.SUCCEEDED, r1.error
    finally:
        await d1.jobs.stop()

    # Simulate final_checks reporting one problem on round 0 that dispatches root repair into
    # preserved `Billing` (`structure.after.1` -> `again: ["Billing"]`).
    real_final_checks = checking.Checks.final_checks
    final_calls = 0

    async def scripted_final_checks(
        self: checking.Checks,
        repository_id: str,
        run_id: str,
        one: Pass,
        *,
        seed_version: ModelVersionId | None = None,
    ) -> JsonValue:
        nonlocal final_calls
        if one.name == "structure" and final_calls == 0:
            final_calls += 1
            problem = Problem("doc-missing", "Billing::Billing", "Repair needed in Billing.")
            return checking.found(
                "1 problem in Billing::Billing (Bookshop/Billing.sysml): repair needed.",
                (problem,),
            )
        return await real_final_checks(self, repository_id, run_id, one, seed_version=seed_version)

    monkeypatch.setattr(checking.Checks, "final_checks", scripted_final_checks)

    def root_repairs_billing_on_round1(request: TurnRequest) -> ScriptedTurn:
        return ScriptedTurn(
            result=satisfied(
                {
                    "summary": "Repair Billing from final checks.",
                    "again": [{"piece": "Billing", "instruction": "Fix Billing finding."}],
                }
            )
        )

    def root_accepts_round1(request: TurnRequest) -> ScriptedTurn:
        return connected()(request)

    def billing_repaired(request: TurnRequest) -> ScriptedTurn:
        doc = edited(
            request,
            "Bookshop/Billing.sysml",
            ("doc /* Bills each order. */\n", "doc /* Bills each order (repaired). */\n"),
        )
        return ScriptedTurn(
            attempts=((doc,),),
            result=satisfied({"summary": "Repaired.", "again": []}),
        )

    d2 = _reuse_derivation(d1)
    d2.script("structure/Bookshop/Payments/structure.before.0", modelled_whole)
    d2.script("structure/Bookshop/structure.after.1", root_repairs_billing_on_round1)
    d2.script("structure/Bookshop/structure.after.1#again1", root_accepts_round1)
    d2.script("structure/Bookshop/Billing/structure.before.1.1", billing_repaired)
    d2.script("structure/Bookshop/Billing/structure.after.1.1", connected())
    await d2.start()
    try:
        r2 = await d2.run(
            "run_2", request=DeriveRequest(scope="drifted", parts=("Payments::Payments",))
        )
    finally:
        await d2.jobs.stop()

    assert r2.status is RunStatus.SUCCEEDED, r2.error
    assert "structure/Bookshop/structure.after.1" in d2.turns
    assert "structure/Bookshop/Billing/structure.before.1.1" in d2.turns


async def test_incremental_specification_persists_preserved_callee_verdicts(
    tmp_path: Path,
) -> None:
    from mage_modeling.derivation.spec_evidence import CALLEE_VERDICT_SUFFIX

    specs = CountedSpecs()
    specs.runs_when.append((BILLING_FILL_TEXT, a_run()))
    spec_stage = specify_stage(evidence=("specification",), generates=billings_generated)
    custom_stages = {
        **STAGES,
        "specification": spec_stage,
        "verdicts": replace(
            STAGES["verdicts"],
            needs=frozenset(),
            compute=writing(
                SysmlDocument(
                    "Bookshop/Specifications.sysml",
                    "package BookshopSpecifications {}\n",
                )
            ),
        ),
    }

    def write_other_spec(request: TurnRequest) -> ScriptedTurn:
        return ScriptedTurn(result=satisfied({"summary": "Nothing else."}))

    d1 = Derivation(
        tmp_path,
        stages=custom_stages,
        recipe=RECIPE,
        uses=PAYMENTS_USES_BILLING,
        specs=specs,
        states=True,
    )
    d1.script(
        "specification/Bookshop/Billing/specification.after.0",
        attempting(billing_spec(BILLING_FILL_TEXT)),
    )
    d1.script("specification/Bookshop/Payments/specification.after.0", write_other_spec)
    d1.script("specification/Bookshop/Payments/Gateway/specification.after.0", write_other_spec)
    d1.script("specification/Bookshop/specification.after.0", write_other_spec)
    await d1.start()
    try:
        r1 = await d1.run("run_1")
        assert r1.status is RunStatus.SUCCEEDED, r1.error
    finally:
        await d1.jobs.stop()

    d2 = Derivation(
        d1.folder,
        stages=custom_stages,
        recipe=RECIPE,
        uses=PAYMENTS_USES_BILLING,
        specs=specs,
        states=True,
        models=d1.models,
        files=d1.files,
        disk=d1.disk,
        ids=d1.ids,
    )
    d2.script("structure/Bookshop/Payments/structure.before.0", modelled_whole)
    d2.script("specification/Bookshop/Payments/specification.after.0", write_other_spec)
    d2.script("specification/Bookshop/specification.after.0", write_other_spec)
    await d2.start()
    try:
        r2 = await d2.run(
            "run_2", request=DeriveRequest(scope="drifted", parts=("Payments::Payments",))
        )
        run_dir = await d2.files.run_dir(REPO, "run_2")
        persisted = await d2.files.texts(run_dir, (CALLEE_VERDICT_SUFFIX,))
    finally:
        await d2.jobs.stop()

    assert r2.status is RunStatus.SUCCEEDED, r2.error
    assert not any("/Bookshop/Billing/" in t for t in d2.turns)
    assert any(t.startswith("specification/Bookshop/Payments/") for t in d2.turns)
    assert "specification/Bookshop/specification.verdicts.wave.0" in d2.tasks_run
    assert any("Billing.callee-verdict.json" in doc.path for doc in persisted)
    evidences = d2.agents.evidence["specification/Bookshop/Payments/specification.after.0"]
    payments_evidence = evidences[0]
    assert payments_evidence is not None
    assert "Billing::Billing" in payments_evidence


async def test_incremental_adr0048_pull_is_wrapped_in_durable_task_and_replays_without_live_io(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import mage_modeling.derivation.parts as parts_mod
    from mage_modeling.derivation.invalidation import extend_invalidation_for_requests

    clean_stages = {
        **STAGES,
        "verdicts": replace(
            STAGES["verdicts"],
            compute=writing(
                SysmlDocument(
                    "Bookshop/Specifications.sysml",
                    "package BookshopSpecifications {}\n",
                )
            ),
        ),
    }
    d1 = Derivation(
        tmp_path,
        stages=clean_stages,
        recipe=RECIPE,
        relations=(CALLS_GATEWAY,),
        uses=BILLING_USES_PAYMENTS,
        states=True,
    )
    await d1.start()
    with_ports(d1)
    d1.script(PAYMENTS_CONNECT, making(ties_checkout_to_gateway))
    try:
        r1 = await d1.run("run_1")
        assert r1.status is RunStatus.SUCCEEDED, r1.error
    finally:
        await d1.jobs.stop()

    extend_calls = 0
    original_extend = extend_invalidation_for_requests

    def counted_extend(*args: Any, **kwargs: Any) -> Any:
        nonlocal extend_calls
        extend_calls += 1
        return original_extend(*args, **kwargs)

    monkeypatch.setattr(parts_mod, "extend_invalidation_for_requests", counted_extend)

    def payments_not_specified(request: TurnRequest) -> ScriptedTurn:
        doc = edited(
            request,
            "Bookshop/Payments.sysml",
            (
                "    part def Checkout {\n",
                "    part def Checkout {\n"
                '        @Mage::NotSpecified { reason = "ADR 0048 replay."; }\n',
            ),
        )
        return ScriptedTurn(
            attempts=((doc,),),
            result=satisfied({"summary": "Marked not specified.", "again": []}),
        )

    def req_with_charge_order(request: TurnRequest) -> ScriptedTurn:
        doc = (
            "Bookshop/Requirements.sysml",
            "package BookshopRequirements {\n"
            '    @Mage::NoRequirements { path = "README.md"; reason = "Overview only."; }\n'
            '    @Mage::NotAUseCase { way = "Payments::ChargeOrder"; '
            'reason = "Internal way in."; }\n'
            "}\n",
        )
        return ScriptedTurn(
            attempts=((doc,),),
            result=satisfied({"summary": "Done.", "satisfies": [], "verifies": []}),
        )

    d2 = _reuse_derivation(d1)
    d2.stages = clean_stages
    d2.script("structure/Bookshop/Payments/structure.before.0", modelled_whole)
    d2.script(PAYMENTS_CONNECT, modelled_whole)
    d2.script(
        "behavior/Bookshop/Payments/behavior.after.0",
        asking(PAYMENTS_FILE, CHARGE_ORDER, SETTLED),
    )
    d2.script(BILLING_ANSWERS, adding_the_item("settled", "SettledAmount"))
    d2.script("requirements/Bookshop/requirements.after.0", req_with_charge_order)
    d2.script("specification/Bookshop/Payments/specification.after.0", payments_not_specified)
    await d2.start()
    try:
        d2.agents.hold(BILLING_ANSWERS)
        await d2.submit(
            "run_2", request=DeriveRequest(scope="drifted", parts=("Payments::Payments",))
        )
        async with asyncio.timeout(10):
            await d2.agents.held(BILLING_ANSWERS)

        assert "behavior/Bookshop/behavior.after.0/pull.1" in d2.tasks_run
        assert extend_calls == 1

        # Crash/replay after pull.1 must NOT execute extend_invalidation_for_requests or IO again
        d2.agents.hold(BILLING_ANSWERS)
        await d2.jobs.restart("run_2")
        async with asyncio.timeout(10):
            await d2.agents.held(BILLING_ANSWERS)
        assert extend_calls == 1

        d2.agents.release(BILLING_ANSWERS)
        r2 = await d2.wait()
    finally:
        await d2.jobs.stop()

    assert r2.status is RunStatus.SUCCEEDED, r2.error
    assert d2.tasks_run.count("behavior/Bookshop/behavior.after.0/pull.1") == 1


async def test_filter_seeded_later_problems_rejects_newly_authored_later_problems(
    tmp_path: Path,
) -> None:
    from mage_core.sysml import SysmlTool
    from mage_modeling.derivation.checking import Checks
    from mage_modeling.derivation.plan import Plan
    from mage_modeling.derivation.spec_readings import SpecChecks
    from mage_modeling.derivation.writing import Writable
    from mage_modeling.library import MAGE_FILE, MAGE_SYSML

    class _LibSysml:
        def __init__(self, inner: SysmlTool) -> None:
            self._inner = inner

        def __getattr__(self, name: str) -> Any:
            return getattr(self._inner, name)

        async def facts(self, documents: Sequence[SysmlDocument]) -> ModelFacts:
            base = await self._inner.facts(documents)
            extra = {imp.imported.split("::", 1)[0] for imp in base.imports if imp.library}
            return replace(base, libraries=base.libraries | extra)

    derivation = Derivation(tmp_path, recipe=RECIPE, states=True)
    await derivation.start()
    try:
        sysml = cast("SysmlTool", _LibSysml(derivation.sysml))
        proj = f'@IdentityMetadata::ProjectRef {{ projectId = "{REPO}"; }}'
        id_book = '@IdentityMetadata::ElementId { id = "el-book"; }'
        id_bill = '@IdentityMetadata::ElementId { id = "el-bill"; }'
        id_act = '@IdentityMetadata::ElementId { id = "el-act"; }'
        id_pay = '@IdentityMetadata::ElementId { id = "el-pay"; }'
        id_ver = '@IdentityMetadata::ElementId { id = "el-ver"; }'
        id_req = '@IdentityMetadata::ElementId { id = "el-req"; }'
        seed_docs = [
            SysmlDocument(MAGE_FILE, MAGE_SYSML),
            SysmlDocument("Actions.sysml", "library package Actions {}\n"),
            SysmlDocument("VerificationCases.sysml", "library package VerificationCases {}\n"),
            SysmlDocument(
                "Bookshop.sysml",
                "package Bookshop {\n"
                f"    {proj}\n"
                f"    part def Bookshop {{\n        {id_book}\n"
                "        doc /* Sells books online. */\n"
                "        part billing : Billing::Billing;\n"
                "        part payments : Payments::Payments;\n"
                "    }\n}\n",
            ),
            SysmlDocument(
                "Bookshop/Billing.sysml",
                "package Billing {\n"
                f"    {proj}\n"
                "    private import Actions::*;\n"
                f"    part def Billing {{\n        {id_bill}\n"
                "        doc /* Bills. */\n"
                '        @Mage::Realization { path = "services/billing.py"; }\n'
                "    }\n"
                f"    action def ExistingAction {{\n        {id_act}\n        doc /* Seeded. */\n"
                "    }\n"
                "}\n",
            ),
            SysmlDocument(
                "Bookshop/Payments.sysml",
                "package Payments {\n"
                f"    {proj}\n"
                f"    part def Payments {{\n        {id_pay}\n"
                "        doc /* Pays. */\n"
                '        @Mage::Realization { path = "services/payments/**"; }\n'
                "    }\n}\n",
            ),
            SysmlDocument(
                "Bookshop/BillingVerification.sysml",
                "package BillingVerification {\n"
                f"    {proj}\n"
                f"    verification def ExistingVer {{\n        {id_ver}\n"
                "        doc /* Seeded verification. */\n"
                '        @Mage::Realization { path = "README.md"; }\n'
                '        @Mage::Source { path = "README.md"; quote = "Bookshop"; }\n'
                "        subject billing : Billing::Billing;\n"
                "        objective {\n            doc /* Seeded early objective. */\n        }\n"
                "    }\n}\n",
            ),
            SysmlDocument(
                "Bookshop/Requirements.sysml",
                "package BookshopRequirements {\n"
                f"    {proj}\n"
                '    @Mage::NoRequirements { path = "README.md"; reason = "Overview."; }\n'
                f"    requirement def ExistingReq {{\n        {id_req}\n"
                "        doc /* Seeded req. */\n"
                '        @Mage::Source { path = "README.md"; quote = "Bookshop"; }\n'
                "    }\n}\n",
            ),
            SysmlDocument(
                "Bookshop/Specifications.sysml",
                "package BookshopSpecifications {\n"
                f"    {proj}\n"
                "    private import VerificationCases::*;\n"
                "}\n",
            ),
        ]
        await derivation.models.begin_run(REPO, "run_0", seed=seed_docs)
        v_seed = await derivation.models.publish(REPO, "run_0", "verdicts", code_version="v1")

        await derivation.models.begin_run_from(REPO, "run_1", v_seed.id)
        await derivation.files.freeze(REPO, "run_1")
        plan = Plan(STAGES, RECIPE, SKILLS)
        spec_checks = SpecChecks(derivation.specs, derivation.files, derivation.reader, FULL)
        writable = Writable(derivation.files, sysml, spec_checks)
        checks = Checks(
            derivation.models,
            derivation.files,
            sysml,
            derivation.repositories,
            derivation.reader,
            plan,
            spec_checks,
            writable,
        ).with_invalidated(
            {
                "structure": ("Payments::Payments",),
                "behavior": ("Payments::Payments",),
                "verification": ("Payments::Payments",),
                "specification": ("Payments::Payments",),
            }
        )
        structure_pass = plan.pass_named("structure")

        # 1. Unchanged seeded later-pass elements/libraries stay suppressed in structure pass.
        clean = await checks.final_checks(REPO, "run_1", structure_pass, seed_version=v_seed.id)
        clean_msg = checking.message(clean)
        for code in ("kind-not-allowed", "library-not-allowed", "verification-early"):
            assert code not in clean_msg

        # 2. Newly authored forbidden kind/library/verification-early/later-file edits fail loudly.
        await derivation.models.write(
            REPO,
            "run_1",
            [
                SysmlDocument(
                    "Bookshop/Payments.sysml",
                    "package Payments {\n"
                    f"    {proj}\n"
                    "    private import Actions::*;\n"
                    f"    part def Payments {{\n        {id_pay}\n"
                    "        doc /* Pays. */\n"
                    '        @Mage::Realization { path = "services/payments/**"; }\n'
                    "    }\n"
                    "    action def NewlyAuthoredEarlyAction {\n        doc /* Early! */\n    }\n"
                    "}\n",
                ),
                SysmlDocument(
                    "Bookshop/BillingVerification.sysml",
                    "package BillingVerification {\n"
                    f"    {proj}\n"
                    f"    verification def ExistingVer {{\n        {id_ver}\n"
                    "        doc /* Seeded verification. */\n"
                    '        @Mage::Realization { path = "README.md"; }\n'
                    '        @Mage::Source { path = "README.md"; quote = "Bookshop"; }\n'
                    "        subject billing : Billing::Billing;\n"
                    "        objective {\n"
                    "            doc /* Modified early objective! */\n"
                    "        }\n"
                    "    }\n}\n",
                ),
                SysmlDocument(
                    "Bookshop/Requirements.sysml",
                    "package BookshopRequirements {\n"
                    f"    {proj}\n"
                    '    @Mage::NoRequirements { path = "README.md"; reason = "Overview."; }\n'
                    f"    requirement def ExistingReq {{\n        {id_req}\n"
                    "        doc /* Seeded req. */\n"
                    '        @Mage::Source { path = "README.md"; quote = "Bookshop"; }\n'
                    "    }\n"
                    "    requirement def NewlyAddedReq {\n"
                    "        doc /* Edited early req! */\n"
                    '        @Mage::Source { path = "README.md"; quote = "Bookshop"; }\n'
                    "    }\n}\n",
                ),
            ],
            message="author forbidden early elements and libraries",
        )
        broken = await checks.final_checks(REPO, "run_1", structure_pass, seed_version=v_seed.id)
        broken_msg = checking.message(broken)
        assert "kind-not-allowed" in broken_msg
        kind_section = broken_msg.split("kind-not-allowed", 1)[1].split("\n\n", 1)[0]
        assert "Payments::NewlyAuthoredEarlyAction:" in kind_section
        assert "BookshopRequirements::NewlyAddedReq:" in kind_section
        assert "Billing::ExistingAction" not in kind_section
        assert "library-not-allowed Actions:" in broken_msg
        assert "verification-early BillingVerification::ExistingVer:" in broken_msg
        assert "library-not-allowed VerificationCases" not in broken_msg
    finally:
        await derivation.jobs.stop()


async def test_incremental_behavior_protects_structure_and_requirements_protects_root(
    tmp_path: Path,
) -> None:
    d1 = Derivation(tmp_path, recipe=RECIPE, states=True)
    await d1.start()
    try:
        r1 = await d1.run("run_1")
        assert r1.status is RunStatus.SUCCEEDED, r1.error
    finally:
        await d1.jobs.stop()

    d2 = _reuse_derivation(d1)
    d2.script(
        "structure/Bookshop/Payments/structure.before.0",
        making(
            lambda r: edited(
                r,
                "Bookshop/Payments.sysml",
                ("Takes payment for orders.", "Takes payment v2."),
            ),
            result=WHOLE,
        ),
    )

    def behavior_mutates_structure(request: TurnRequest) -> ScriptedTurn:
        doc = edited(
            request,
            "Bookshop/Payments.sysml",
            ("Takes payment v2.", "Illegally overwritten in behavior!"),
        )
        return ScriptedTurn(
            attempts=((doc,),),
            result=satisfied({"summary": "Attempted structure mutation."}),
        )

    def req_mutates_root(request: TurnRequest) -> ScriptedTurn:
        root_hack = edited(
            request,
            "Bookshop.sysml",
            ("Sells books online.", "Illegally overwritten in requirements!"),
        )
        return ScriptedTurn(
            attempts=((root_hack,),),
            result=satisfied(
                {"summary": "Attempted root mutation.", "satisfies": [], "verifies": []}
            ),
        )

    d2.script("behavior/Bookshop/Payments/behavior.after.0", behavior_mutates_structure)
    d2.script(
        "behavior/Bookshop/Payments/behavior.after.0#verify1",
        making(
            lambda r: edited(
                r,
                "Bookshop/Payments.sysml",
                ("Illegally overwritten in behavior!", "Takes payment v2."),
            ),
            result=WHOLE,
        ),
    )
    d2.script("requirements/Bookshop/requirements.after.0", req_mutates_root)
    d2.script(
        "requirements/Bookshop/requirements.after.0#verify1",
        making(
            lambda r: edited(
                r,
                "Bookshop.sysml",
                ("Illegally overwritten in requirements!", "Sells books online."),
            ),
            result={"summary": "Kept root untouched.", "satisfies": [], "verifies": []},
        ),
    )
    await d2.start()
    try:
        r2 = await d2.run(
            "run_2", request=DeriveRequest(scope="drifted", parts=("Payments::Payments",))
        )
    finally:
        await d2.jobs.stop()

    assert r2.status is RunStatus.SUCCEEDED, r2.error
    beh_msg = d2.requests["behavior/Bookshop/Payments/behavior.after.0#verify1"].message
    req_msg = d2.requests["requirements/Bookshop/requirements.after.0#verify1"].message
    assert "published-changed" in beh_msg
    assert "published-changed" in req_msg


async def test_incremental_adr0048_pull_propagates_to_verification_and_specification(
    tmp_path: Path,
) -> None:
    tests = frozenset({"tests/test_billing.py", "tests/test_payments.py"})
    relations = (
        CALLS_GATEWAY,
        RelationExample("tests/test_billing.py", "test_b()", "calls", BILLING_CODE, "issue()"),
        RelationExample("tests/test_payments.py", "test_p()", "calls", PAYMENTS_CODE, "charge()"),
    )
    clean_stages = {
        **STAGES,
        "verdicts": replace(
            STAGES["verdicts"],
            compute=writing(
                SysmlDocument(
                    "Bookshop/Specifications.sysml",
                    "package BookshopSpecifications {}\n",
                )
            ),
        ),
    }
    d1 = Derivation(
        tmp_path,
        stages=clean_stages,
        recipe=RECIPE,
        tests=tests,
        relations=relations,
        uses=BILLING_USES_PAYMENTS,
        states=True,
    )
    d1.disk.write(
        str(tmp_path / "repo" / "tests" / "test_billing.py"),
        b"def test_b():\n    assert True\n",
    )
    d1.disk.write(
        str(tmp_path / "repo" / "tests" / "test_payments.py"),
        b"def test_p():\n    assert True\n",
    )
    await d1.start()
    with_ports(d1)
    d1.script(PAYMENTS_CONNECT, making(ties_checkout_to_gateway))

    def ver_doc(pkg: str, ver_file: str, test_file: str, subject: str) -> Turn:
        def build(request: TurnRequest) -> ScriptedTurn:
            doc = (
                ver_file,
                f"package {pkg} {{\n"
                f"    verification def Check {{\n"
                f"        doc /* Checks {subject}. */\n"
                f'        @Mage::Realization {{ path = "{test_file}"; }}\n'
                f'        @Mage::Source {{ path = "{test_file}"; quote = "assert True"; }}\n'
                f"        subject part_ : {subject};\n"
                f"    }}\n}}\n",
            )
            return ScriptedTurn(attempts=((doc,),), result=satisfied({"summary": "Verified."}))

        return build

    billing_ver = ver_doc(
        "BillingVerification",
        "Bookshop/BillingVerification.sysml",
        "tests/test_billing.py",
        "Billing::Billing",
    )
    payments_ver = ver_doc(
        "PaymentsVerification",
        "Bookshop/PaymentsVerification.sysml",
        "tests/test_payments.py",
        "Payments::Checkout",
    )
    d1.script("verification/Bookshop/Billing/verification.after.0", billing_ver)
    d1.script("verification/Bookshop/Payments/verification.after.0", payments_ver)
    try:
        r1 = await d1.run("run_1")
        assert r1.status is RunStatus.SUCCEEDED, r1.error
    finally:
        await d1.jobs.stop()

    # Clear uses before run_2 so Billing is NOT in Payments's initial code cone (`structure` skips
    # Billing). Payments's behavior pulls Billing via ADR 0048, which MUST invalidate Billing in
    # `behavior`, `verification`, AND `specification`.
    def req_with_charge_order(request: TurnRequest) -> ScriptedTurn:
        doc = (
            "Bookshop/Requirements.sysml",
            "package BookshopRequirements {\n"
            '    @Mage::NoRequirements { path = "README.md"; reason = "Overview only."; }\n'
            '    @Mage::NotAUseCase { way = "Payments::ChargeOrder"; reason = "Internal way."; }\n'
            "}\n",
        )
        return ScriptedTurn(
            attempts=((doc,),),
            result=satisfied({"summary": "Done.", "satisfies": [], "verifies": []}),
        )

    def payments_not_specified(request: TurnRequest) -> ScriptedTurn:
        doc = edited(
            request,
            "Bookshop/Payments.sysml",
            (
                "    part def Checkout {\n",
                "    part def Checkout {\n"
                '        @Mage::NotSpecified { reason = "ADR 0048 prop."; }\n',
            ),
        )
        return ScriptedTurn(
            attempts=((doc,),),
            result=satisfied({"summary": "Marked not specified.", "again": []}),
        )

    d1.files.file_uses = frozenset()
    d2 = _reuse_derivation(d1, relations=relations)
    d2.stages = clean_stages
    d2.script("structure/Bookshop/Payments/structure.before.0", modelled_whole)
    d2.script(PAYMENTS_CONNECT, modelled_whole)
    d2.script(
        "behavior/Bookshop/Payments/behavior.after.0",
        asking(PAYMENTS_FILE, CHARGE_ORDER, SETTLED),
    )
    d2.script(BILLING_ANSWERS, adding_the_item("settled", "SettledAmount"))
    d2.script("verification/Bookshop/Billing/verification.after.0", billing_ver)
    d2.script("verification/Bookshop/Payments/verification.after.0", payments_ver)
    d2.script("specification/Bookshop/Payments/specification.after.0", payments_not_specified)
    d2.script("requirements/Bookshop/requirements.after.0", req_with_charge_order)
    await d2.start()
    try:
        r2 = await d2.run(
            "run_2", request=DeriveRequest(scope="drifted", parts=("Payments::Payments",))
        )
    finally:
        await d2.jobs.stop()

    assert r2.status is RunStatus.SUCCEEDED, r2.error
    assert "structure/Bookshop/Billing/structure.before.0" not in d2.turns
    assert BILLING_ANSWERS in d2.turns
    assert "verification/Bookshop/Billing/verification.after.0" in d2.turns
    assert "specification/Bookshop/Billing/specification.after.0/needed" in d2.tasks_run


async def test_incremental_nested_test_only_drift_runs_child_and_skips_wrapper_parents(
    tmp_path: Path,
) -> None:
    tests = frozenset({"tests/test_billing.py", "tests/test_payments.py", "tests/test_gateway.py"})
    relations = (
        RelationExample("tests/test_billing.py", "test_b()", "calls", BILLING_CODE, "issue()"),
        RelationExample("tests/test_payments.py", "test_p()", "calls", PAYMENTS_CODE, "charge()"),
        RelationExample("tests/test_gateway.py", "test_g()", "calls", GATEWAY_CODE, "call_gw()"),
    )
    d1 = Derivation(tmp_path, recipe=RECIPE, tests=tests, relations=relations, states=True)
    d1.disk.write(
        str(tmp_path / "repo" / "tests" / "test_billing.py"),
        b"def test_b():\n    assert True\n",
    )
    d1.disk.write(
        str(tmp_path / "repo" / "tests" / "test_payments.py"),
        b"def test_p():\n    assert True\n",
    )
    d1.disk.write(
        str(tmp_path / "repo" / "tests" / "test_gateway.py"),
        b"def test_g():\n    assert True\n",
    )

    def ver_turn(pkg: str, ver_file: str, test_file: str, subject: str) -> Turn:
        def build(request: TurnRequest) -> ScriptedTurn:
            doc = (
                ver_file,
                f"package {pkg} {{\n"
                f"    verification def Check {{\n"
                f"        doc /* Checks {subject}. */\n"
                f'        @Mage::Realization {{ path = "{test_file}"; }}\n'
                f'        @Mage::Source {{ path = "{test_file}"; quote = "assert True"; }}\n'
                f"        subject part_ : {subject};\n"
                f"    }}\n}}\n",
            )
            return ScriptedTurn(
                attempts=((doc,),),
                result=satisfied({"summary": "Verified."}),
            )

        return build

    d1.script(
        "verification/Bookshop/Billing/verification.after.0",
        ver_turn(
            "BillingVerification",
            "Bookshop/BillingVerification.sysml",
            "tests/test_billing.py",
            "Billing::Billing",
        ),
    )
    d1.script(
        "verification/Bookshop/Payments/verification.after.0",
        ver_turn(
            "PaymentsVerification",
            "Bookshop/PaymentsVerification.sysml",
            "tests/test_payments.py",
            "Payments::Checkout",
        ),
    )
    d1.script(
        "verification/Bookshop/Payments/Gateway/verification.after.0",
        ver_turn(
            "GatewayVerification",
            "Bookshop/GatewayVerification.sysml",
            "tests/test_gateway.py",
            "Gateway::Gateway",
        ),
    )
    await d1.start()
    try:
        r1 = await d1.run("run_1")
        assert r1.status is RunStatus.SUCCEEDED, r1.error
    finally:
        await d1.jobs.stop()

    assert d1.files.digests is not None
    extra_gw_test = "tests/test_gateway_retry.py"
    extra_gw_code = "def test_gw_retry():\n    assert True\n"
    d1.disk.write(str(tmp_path / "repo" / extra_gw_test), extra_gw_code.encode())
    d1.files.tests = d1.files.tests | {extra_gw_test}
    d1.files.code = d1.files.code | {extra_gw_test}
    d1.files.kept = d1.files.kept | {extra_gw_test}
    d1.files.digests = {**d1.files.digests, extra_gw_test: _digest_of(extra_gw_code)}
    extra_relations = (
        *relations,
        RelationExample(extra_gw_test, "test_gw_retry()", "calls", GATEWAY_CODE, "call_gw()"),
    )
    d1.files.file_relations = extra_relations

    def gateway_ver_v2(request: TurnRequest) -> ScriptedTurn:
        doc = edited(
            request,
            "Bookshop/GatewayVerification.sysml",
            (
                '        @Mage::Realization { path = "tests/test_gateway.py"; }\n',
                '        @Mage::Realization { path = "tests/test_gateway.py"; }\n'
                '        @Mage::Realization { path = "tests/test_gateway_retry.py"; }\n',
            ),
        )
        return ScriptedTurn(
            attempts=((doc,),),
            result=satisfied({"summary": "Updated Gateway verification."}),
        )

    d2 = _reuse_derivation(d1, relations=extra_relations)
    d2.script("verification/Bookshop/Payments/Gateway/verification.after.0", gateway_ver_v2)
    await d2.start()
    try:
        r2 = await d2.run("run_2", request=DeriveRequest(scope="drifted"))
    finally:
        await d2.jobs.stop()

    assert r2.status is RunStatus.SUCCEEDED, r2.error
    for name in ("system", "structure", "behavior", "specification"):
        assert r2.step(name).inherited is True, name
    assert "verification/Bookshop/Payments/Gateway/verification.after.0" in d2.turns
    assert "verification/Bookshop/Payments/verification.after.0" not in d2.turns
    assert "verification/Bookshop/Billing/verification.after.0" not in d2.turns
    assert "verification/Bookshop/verification.after.0" not in d2.turns
