"""A whole derivation of the toy repository in a real engine process (spec sections 9 to 11 and
14): every real adapter (DBOS flows, the SQLite model store, OpenSysML, the session runner over ACP,
MAGE's work tools at the engine's `/mcp` route and their bridge, the run files), with only the
coding agent replaced, by the scripted ACP agent playing `mage_infra.testing.toy_derivation`'s
script (`derive_harness.py`).

The successful derivations are made once for the module (`derived`), and each test reads what
they left: the toy is derived, derived again, and asked for once more while that second run
works. A failing agent and a cancel each get an engine of their own.
"""

import asyncio
import hashlib
import json
import subprocess
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from dbos import DBOSClient
from mage_core.runfiles import FrozenIndex
from mage_core.sysml import ModelFacts, RenderedView, SysmlDocument
from mage_engine.api.factory import application_version
from mage_engine.testing.client import LiveEngine, until
from mage_engine.testing.daemon import EngineLauncher
from mage_engine.testing.published import draft_files, files_at, versions
from mage_infra.agents import record as records
from mage_infra.fs.layout import RepoMageLayout, WorkLayout
from mage_infra.fs.reading import FsFileReader
from mage_infra.index.store import FsIndexStore
from mage_infra.jobs.dbos_runner import job_status
from mage_infra.runfiles.fs import FsRunFiles
from mage_infra.specs import LocatedSpecChecker
from mage_infra.sysml import OpenSysmlTool
from mage_infra.testing.acp_harness import agents_of, calls_of, end_all, left_after
from mage_infra.testing.agent_script import fail
from mage_infra.testing.derive_folder import (
    ANSWERS,
    HELD,
    first_prompts,
    held_at,
    lines,
    message_of,
    prompts,
    repeated,
    review_of,
    with_step,
)
from mage_infra.testing.toy_derivation import (
    BILLING_CUT_TURN,
    BILLING_VERIFICATION_TURN,
    GATEWAY_CUT_TURN,
    PAYMENTS_BEHAVIOR_TURN,
    PAYMENTS_CUT_TURN,
    ROOT_BEHAVIOR_TURN,
    ROOT_REQUIREMENTS_TURN,
    SCRIPT,
    SYSTEM,
    placed,
)
from mage_infra.testing.toy_repo import PAYMENT_KEY, write_toy_repo
from mage_modeling.cases import cited_files, reach_groups
from mage_modeling.checks import CheckInput, exact_checks, render
from mage_modeling.derivation.names import SPEC_FILES
from mage_modeling.derivation.part_graph import reach_of_tests
from mage_modeling.derivation.plan import Plan
from mage_modeling.derivation.spec_readings import SpecChecks
from mage_modeling.evidence import (
    BOUNDARY_TITLE,
    DOCUMENTS_TITLE,
    FOLDERS_TITLE,
    PIECES_TITLE,
    TESTS_TITLE,
    WAYS_IN_TITLE,
)
from mage_modeling.specs import SpecInputs
from mage_modeling.specs.checked import FULL
from mage_modeling.stages import RECIPE, STAGES
from sqlalchemy import URL

type Json = Any
type Deriving = Callable[..., LiveEngine]

VIEWS_FILE = "Bookshop/Views.sysml"

REPOSITORY = Path(__file__).parents[4]
"""The repository's root, where mise finds the Java the TLA+ checker runs."""

RUN_DEADLINE_S = 300.0
"""A whole derivation of the toy, twenty pieces of work with their reviews, on a loaded machine."""

RUNS = 3
"""The module's derivations in one engine, whose one agent plays the script once for each."""

PARTS = {
    "system/@root",
    "structure/Bookshop",
    "structure/Bookshop/Billing",
    "structure/Bookshop/Payments",
    "structure/Bookshop/Payments/Gateway",
    "structure/Bookshop/Billing#again1",
    "behavior/Bookshop",
    "behavior/Bookshop/Billing",
    "behavior/Bookshop/Payments",
    "behavior/Bookshop/Payments/Gateway",
    "verification/Bookshop",
    "verification/Bookshop/Billing",
    "verification/Bookshop/Payments",
    "verification/Bookshop/Payments/Gateway",
    "requirements/Bookshop",
    "specification/Bookshop",
    "specification/Bookshop/Billing",
    "specification/Bookshop/Payments",
    "specification/Bookshop/Payments/Gateway",
}
"""The part jobs of the toy's derivation: one per part and pass (the requirements pass's at the
root alone), and Billing done again."""

FILES = [
    "Bookshop.sysml",
    "Bookshop/Billing.sysml",
    "Bookshop/BillingVerification.sysml",
    "Bookshop/Payments.sysml",
    "Bookshop/Payments/Gateway.sysml",
    "Bookshop/PaymentsVerification.sysml",
    "Bookshop/Requirements.sysml",
    "Bookshop/Specifications.sysml",
    "Bookshop/Views.sysml",
    "Mage.sysml",
]


@dataclass(frozen=True)
class Derived:
    """What the module's derivations left: the repository, each run and the model it left
    published, each run's part jobs, the toy's files before and after, and the folders."""

    folder: Path
    repository: Json
    runs: list[Json]
    models: list[Json]
    parts: list[dict[str, str]]
    toy_before: dict[str, tuple[str, int]]
    toy_after: dict[str, tuple[str, int]]
    answered_by_the_active_run: Json
    agents_left: list[int]  # the agent processes left once the engine had stopped

    @property
    def data(self) -> Path:
        return self.folder / "data"

    @property
    def work(self) -> WorkLayout:
        return WorkLayout(self.data / "work", self.repository["id"])

    @property
    def history(self) -> Path:
        return RepoMageLayout(self.folder / "toy").history

    @property
    def script(self) -> Path:
        return self.folder / "script"


def fingerprint(root: Path) -> dict[str, tuple[str, int]]:
    """Every path under `root` outside `.mage/`: its content hash and modification time."""
    found: dict[str, tuple[str, int]] = {}
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if ".mage" in rel.parts:
            continue
        content = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""
        found[str(rel)] = (content, path.lstat().st_mtime_ns)
    return found


async def part_states(data: Path, run_id: str) -> dict[str, str]:
    """The state of each part job of the run, as the engine's job runner reads it from DBOS."""
    url = URL.create("sqlite", database=str(data / "dbos.sqlite3"))
    client = DBOSClient(system_database_url=url.render_as_string(hide_password=False))
    try:
        children = await client.list_workflows_async(
            workflow_id_prefix=f"{run_id}/", load_input=False
        )
    finally:
        client.destroy()
    version = application_version()
    return {
        child.workflow_id.removeprefix(f"{run_id}/"): job_status(
            child, application_version=version
        ).state.value
        for child in children
    }


async def runs_of(engine: LiveEngine, repository_id: str) -> list[Json]:
    found: list[Json] = await engine.get("/api/runs", params={"repository_id": repository_id})
    return found


async def _derive(folder: Path, deriving: Deriving) -> Derived:
    toy = folder / "toy"
    write_toy_repo(toy)
    toy_before = fingerprint(toy)
    with EngineLauncher(folder) as launcher:
        script = folder / "script"
        engine = deriving(launcher, repeated(placed(SCRIPT, toy), RUNS), script)
        await engine.start()
        try:
            repository = await engine.add_indexed(toy)
            derive = f"/api/repositories/{repository['id']}/derive"
            model = f"/api/repositories/{repository['id']}/model"
            runs: list[Json] = []
            models: list[Json] = []

            first = await engine.post(derive)
            await engine.wait_for_run(first["id"], deadline_s=RUN_DEADLINE_S)
            runs.append(await engine.run(first["id"]))
            models.append(await engine.get(model))

            second = await engine.post(derive, json={"no_resume": True, "no_cache": True})
            waits = await engine.post(
                derive, json={"no_resume": True, "no_cache": True}
            )  # while the second works: one more when it ends
            await engine.wait_for_run(second["id"], deadline_s=RUN_DEADLINE_S)
            runs.append(await engine.run(second["id"]))

            async def third() -> Json | None:
                found = await runs_of(engine, repository["id"])
                return found[0] if len(found) == 3 and found[0]["finished_at"] else None

            try:
                runs.append(await until(third, "the run that waited", RUN_DEADLINE_S))
            except AssertionError:
                runs.append(None)  # it never started: its own test says so, and only it
            models.append(await engine.get(model))
            parts = [
                await part_states(folder / "data", run["id"]) if run is not None else {}
                for run in runs
            ]
        finally:
            await engine.stop()
    left = await left_after(agents_of(script))
    end_all(left)
    return Derived(
        folder, repository, runs, models, parts, toy_before, fingerprint(toy), waits, left
    )


@pytest.fixture(scope="module")
def derived(tmp_path_factory: pytest.TempPathFactory, deriving: Deriving) -> Derived:
    return asyncio.run(_derive(tmp_path_factory.mktemp("derived"), deriving))


# --- one derivation -----------------------------------------------------------------------------


def test_the_toy_is_derived_into_eight_published_versions(derived: Derived) -> None:
    run, model = derived.runs[0], derived.models[0]
    assert run["status"] == "succeeded", run["error"]
    assert sorted(f["path"] for f in model["files"]) == FILES
    assert model["pass_name"] == "views"
    assert model["stale"] is False
    assert model["run_id"] == run["id"]
    assert all(
        "@IdentityMetadata::ElementId" in f["text"]
        for f in model["files"]
        if f["path"] not in ("Mage.sysml", VIEWS_FILE)  # a view gets no id of its own
    )
    assert [(r, p) for _, r, p in versions(derived.history)][-8:] == [
        (run["id"], "views"),
        (run["id"], "verdicts"),
        (run["id"], "specification"),
        (run["id"], "requirements"),
        (run["id"], "verification"),
        (run["id"], "behavior"),
        (run["id"], "structure"),
        (run["id"], "system"),
    ]


def java() -> Path:
    """The Java the real TLA+ checker runs, as an absolute path (a mise shim fails outside the
    repository), as the infra package's integration tests find it."""
    found = subprocess.run(
        ["mise", "which", "java"], cwd=REPOSITORY, capture_output=True, text=True, check=True
    )
    return Path(found.stdout.strip())


async def published_specifications(
    derived: Derived, run_files: FsRunFiles, facts: ModelFacts, frozen: FrozenIndex, work: Path
) -> SpecInputs | None:
    """The specifications of the published version, as the runner's final checks of its last
    pass give them: its `.tla` and `.cfg` files, read and run by the real checker, through the
    runner's own builder."""
    files = files_at(derived.history, derived.models[0]["version_id"], SPEC_FILES)
    checks = SpecChecks(LocatedSpecChecker(work, java=java()), run_files, FsFileReader(), FULL)
    return await checks.spec_inputs(
        [SysmlDocument(path, files[path]) for path in sorted(files)],
        facts,
        frozen,
        str(derived.folder / "toy"),
        generator=Plan(STAGES, RECIPE).generator(RECIPE.passes[-1]),
        within=None,
    )


async def test_the_published_model_is_valid_in_opensysml_and_passes_the_exact_checks(
    derived: Derived, tmp_path: Path
) -> None:
    run, model = derived.runs[0], derived.models[0]
    documents = [SysmlDocument(f["path"], f["text"]) for f in model["files"]]

    async def repo_dir(_repository_id: str) -> Path:
        return derived.folder / "toy"

    run_files = FsRunFiles(derived.data / "work", FsIndexStore(repo_dir), repo_dir=repo_dir)
    frozen = await run_files.freeze(derived.repository["id"], run["id"])
    tool = await OpenSysmlTool.start()
    try:
        problems = await tool.check(documents)
        facts = await tool.facts(documents)
        identified = await tool.add_ids(
            documents, project_id=derived.repository["id"], new_id=lambda: "el_new"
        )
        views = sorted(e.qualified_name for e in facts.elements if e.kind == "view")
        rendered: dict[str, RenderedView | str] = {
            view: await tool.render(documents, view) for view in views
        }
    finally:
        await tool.close()
    ids = {e.element_id: e.qualified_name for e in facts.elements if e.element_id is not None}
    specifications = await published_specifications(derived, run_files, facts, frozen, tmp_path)
    assert specifications is not None
    assert sorted(spec.module for spec in specifications.parts) == [
        "Billing",
        "Bookshop",
        "Checkout",
        "Gateway",
        "Payments",
    ]
    model_files = frozenset(d.path for d in documents)
    groups = reach_groups(facts, model_files, frozen.code, frozen.tests)
    reader = FsFileReader()
    found = exact_checks(
        CheckInput(
            problems,
            facts,
            frozen.kept,
            frozen.code,
            ids,
            None,
            frozenset(),
            model_files,
            tests=frozen.tests,
            # every duty the recipe's stages give, as the runner holds them in the last pass
            held=frozenset(given for stage in STAGES.values() for given in stage.gives),
            test_reach=await reach_of_tests(run_files, frozen, groups),
            texts={
                path: await reader.read_text(str(derived.folder / "toy"), path)
                for path in cited_files(facts, frozen.kept)
            },
            rendered=rendered,
            specifications=specifications,
        )
    )

    assert render(found) == "0 problems"
    assert list(identified) == documents  # every element MAGE identifies has its id
    # every view renders with content, the views of the requirements (stated and unstated) and
    # the use cases included
    assert {
        "BookshopViews::requirements",
        "BookshopViews::unstatedRequirements",
        "BookshopViews::useCases",
    } <= set(views)
    assert all(
        isinstance(view, RenderedView) and (view.nodes or view.rows) for view in rendered.values()
    )


def test_each_part_job_has_a_state_and_all_succeeded(derived: Derived) -> None:
    run, parts = derived.runs[0], derived.parts[0]
    assert parts == dict.fromkeys(PARTS, "succeeded")
    assert [(s["name"], s["status"], s["done"], s["total"]) for s in run["steps"]] == [
        ("system", "succeeded", None, None),
        ("structure", "succeeded", 3, 3),
        ("behavior", "succeeded", 3, 3),
        ("verification", "succeeded", 3, 3),
        ("requirements", "succeeded", None, None),
        ("specification", "succeeded", 3, 3),
        ("verdicts", "succeeded", None, None),
        ("views", "succeeded", None, None),
    ]


def test_stopping_the_engine_leaves_no_agent_process(derived: Derived) -> None:
    assert agents_of(derived.script)  # the agent ran
    assert derived.agents_left == []


def test_nothing_was_written_into_the_repository(derived: Derived) -> None:
    assert derived.toy_after == derived.toy_before


def sent_to_the_agents(script: Path) -> str:
    """Everything the agents were sent: every prompt, and every answer of MAGE's work tools."""
    return "\n".join(
        [*(sent["text"] for sent in prompts(script)), *(a["text"] for a in lines(script / ANSWERS))]
    )


def test_nothing_the_walk_dropped_is_in_anything_the_agents_were_sent_or_the_run_kept(
    derived: Derived,
) -> None:
    """The walk alone decides what the agents see (ADR 0040). The toy's `.env` is sensitive: the
    key is not in what the agents were sent (their prompts and the answers of MAGE's tools), in the
    run's folder or in the notes. The kept `AGENTS.md` names the key without spelling it, the
    agents read it (the system's piece of work reads it and asks for `.env` as well, which is
    refused), and it reached them as written."""
    dropped = PAYMENT_KEY.encode()
    run_roots = [derived.work.run(run["id"]).root for run in derived.runs]
    in_runs = [
        (run, path)
        for run in run_roots
        if run.is_dir()
        for path in run.rglob("*")
        if path.is_file() and path.relative_to(run).parts[0] not in ("index", "overview")
    ]
    saved = [path for _, path in in_runs]
    notes = [p for p in (derived.work.root / "memory-snapshots").rglob("*") if p.is_file()]
    sent = sent_to_the_agents(derived.script).encode()

    pieces = first_prompts(derived.script)
    assert pieces  # every piece prompted kept its record, and the search reaches it
    assert {records.name_of(piece) for piece in pieces} <= {
        path.relative_to(run).as_posix() for run, path in in_runs
    }
    assert b"`PAYMENT_KEY`. Never print it." in sent  # the kept AGENTS.md reached them as written
    assert [path for path in [*saved, *notes] if dropped in path.read_bytes()] == []
    assert dropped not in sent


def test_each_runs_frozen_kept_list_lacks_what_the_walk_dropped_and_holds_what_it_kept(
    derived: Derived,
) -> None:
    """The key's absence from what the agents were sent holds because the walk dropped the file,
    not because a script never asked for it: what an agent can see is the run's frozen kept list."""
    frozen = [
        json.loads(path.read_text("utf-8"))
        for path in derived.work.root.glob("*/index/frozen.json")
    ]

    assert frozen  # a derivation freezes the index it runs on
    for facts in frozen:
        assert "AGENTS.md" in facts["kept"]
        assert "services/payments/api.py" in facts["kept"]
        assert ".env" not in facts["kept"]


def test_the_system_turns_first_message_holds_the_folders(derived: Derived) -> None:
    """The graph's evidence for the system turn is in its message as the turn began (spec 5.1):
    the folders, with a pair of the toy's own folders (the payments code and its gateway)."""
    message = message_of(first_prompts(derived.script)[SYSTEM])

    assert FOLDERS_TITLE in message
    folders = message.split(FOLDERS_TITLE, 1)[1]
    assert "`services/payments` (4 files) and `services/payments/gateway` (4 files)" in folders


def test_a_cutting_turns_boundary_shows_no_test_file(derived: Derived) -> None:
    """Billing's test calls Billing, but a test file is no part's code: the boundary of the
    structure pass lists no test, which the verification pass alone is shown."""
    message = message_of(first_prompts(derived.script)[BILLING_CUT_TURN])

    boundary = message.split(BOUNDARY_TITLE, 1)[1]
    assert "- `Payments::Payments` uses your part" in boundary
    assert "tests/test_billing.py" not in message


def test_a_verification_turns_first_message_holds_its_parts_own_test_files(
    derived: Derived,
) -> None:
    message = message_of(first_prompts(derived.script)[BILLING_VERIFICATION_TURN])

    tests = message.split(TESTS_TITLE, 1)[1]
    assert "`tests/test_billing.py`:\n- It uses your part:" in tests
    assert "tests/test_payments.py" not in tests  # Payments' own


def test_the_requirements_turns_first_message_holds_the_ways_in_and_the_documents(
    derived: Derived,
) -> None:
    message = message_of(first_prompts(derived.script)[ROOT_REQUIREMENTS_TURN])

    ways_in, documents = message.split(WAYS_IN_TITLE, 1)[1].split(DOCUMENTS_TITLE, 1)
    assert "`Payments::ChargeOrder`" in ways_in
    assert "`BookshopContext::CardProvider`" in ways_in
    assert "- `docs/requirements.md`" in documents


def test_a_cutting_turns_first_message_holds_its_boundary(derived: Derived) -> None:
    """Payments' cutting turn is shown what crosses Payments' boundary: it uses Billing."""
    message = message_of(first_prompts(derived.script)[PAYMENTS_CUT_TURN])

    assert BOUNDARY_TITLE in message
    boundary = message.split(BOUNDARY_TITLE, 1)[1]
    assert "- Your part uses `Billing::Billing`" in boundary
    assert FOLDERS_TITLE not in message  # the folders are the system turn's evidence only


def test_a_behavior_turns_first_message_holds_its_boundary_and_its_pieces(
    derived: Derived,
) -> None:
    """Payments' behavior turn is shown what crosses its boundary and its pieces' pairs."""
    message = message_of(first_prompts(derived.script)[PAYMENTS_BEHAVIOR_TURN])

    assert BOUNDARY_TITLE in message
    assert PIECES_TITLE in message
    assert FOLDERS_TITLE not in message


def test_the_roots_behavior_message_has_no_boundary_section(derived: Derived) -> None:
    """The system has no boundary in the code: its turn is given its pieces alone."""
    message = message_of(first_prompts(derived.script)[ROOT_BEHAVIOR_TURN])

    assert BOUNDARY_TITLE not in message
    assert "it has no boundary in the code" in message
    assert PIECES_TITLE in message


# --- derivations one after another --------------------------------------------------------------


def test_a_second_derive_publishes_eight_more_versions_and_keeps_the_first_eight(
    derived: Derived,
) -> None:
    first, second = derived.runs[0], derived.runs[1]
    store = derived.history
    published = versions(store)
    passes = [
        "views",
        "verdicts",
        "specification",
        "requirements",
        "verification",
        "behavior",
        "structure",
        "system",
    ]
    assert second["status"] == "succeeded", second["error"]
    assert [(r, p) for _, r, p in published[-16:]] == [
        *((second["id"], name) for name in passes),
        *((first["id"], name) for name in passes),
    ]
    (first_system, _, _), (first_last, _, _) = published[-1], published[-8]
    assert first_last == derived.models[0]["version_id"]
    assert files_at(store, first_last) == {f["path"]: f["text"] for f in derived.models[0]["files"]}
    assert sorted(files_at(store, first_system)) == [
        "Bookshop.sysml",
        "Bookshop/Billing.sysml",
        "Bookshop/Payments.sysml",
        "Mage.sysml",
    ]
    # every derivation starts from nothing: the second's system pass did not keep the first's
    # pieces, and its elements have ids of their own
    second_system = published[-9][0]
    assert sorted(files_at(store, second_system)) == sorted(files_at(store, first_system))
    assert files_at(store, second_system) != files_at(store, first_system)
    # the views are computed from the model alone and carry no id: the same text, byte for byte
    second_last = published[-16][0]
    assert files_at(store, second_last)[VIEWS_FILE] == files_at(store, first_last)[VIEWS_FILE]


def test_a_request_made_while_a_derivation_runs_starts_one_more_when_it_ends(
    derived: Derived,
) -> None:
    second, third = derived.runs[1], derived.runs[2]
    assert derived.answered_by_the_active_run["id"] == second["id"]
    assert third is not None, "no run started for the request that waited"
    assert third["id"] not in (derived.runs[0]["id"], second["id"])
    assert third["status"] == "succeeded", third["error"]
    assert derived.models[1]["run_id"] == third["id"]
    assert derived.parts[2] == dict.fromkeys(PARTS, "succeeded")


# --- a derivation that stops --------------------------------------------------------------------


FAILED_PROMPT = (
    "The agent scripted answered a piece of work with an error (code -32603). Look at the "
    "engine's log for what it said, then start again."
)
"""What the run and the piece's record say of a prompt the agent answered with an error."""


def marker(folder: Path, name: str) -> Callable[[], Awaitable[bool]]:
    async def found() -> bool:
        return (folder / name).exists()

    return found


def session_cancelled(folder: Path) -> Callable[[], Awaitable[bool]]:
    async def found() -> bool:
        return calls_of(folder, "session/cancel") != []

    return found


async def test_a_failing_agent_ends_the_run_failed_and_keeps_its_draft_and_notes(
    tmp_path: Path, deriving: Deriving
) -> None:
    """The agent fails Gateway's piece of work after its first reads: the run ends failed and
    says why, the structure pass publishes nothing, and what the run did stays on disk, the
    piece's own record with the error among it."""
    toy, folder = tmp_path / "toy", tmp_path / "script"
    write_toy_repo(toy)
    script = with_step(placed(SCRIPT, toy), GATEWAY_CUT_TURN, 2, fail("ConnectionError"))
    with EngineLauncher(tmp_path) as launcher:
        engine = deriving(launcher, script, folder)
        await engine.start()
        try:
            repository = await engine.add_indexed(tmp_path / "toy")
            run = await engine.post(f"/api/repositories/{repository['id']}/derive")
            status = await engine.wait_for_run(run["id"], deadline_s=RUN_DEADLINE_S)
            ended = await engine.run(run["id"])
            model = await engine.get(f"/api/repositories/{repository['id']}/model")
        finally:
            await engine.stop()
    left = await left_after(agents_of(folder))
    end_all(left)  # whatever the test finds, no agent of its outlives it
    assert left == []
    run_work = WorkLayout(tmp_path / "data" / "work", repository["id"]).run(run["id"])
    history = RepoMageLayout(toy).history

    assert status == "failed"
    assert ended is not None
    assert ended["error"] == {"type": "agent-unavailable", "detail": FAILED_PROMPT}
    assert [(s["name"], s["status"]) for s in ended["steps"]] == [
        ("system", "succeeded"),
        ("structure", "failed"),
        ("behavior", "skipped"),
        ("verification", "skipped"),
        ("requirements", "skipped"),
        ("specification", "skipped"),
        ("verdicts", "skipped"),
        ("views", "skipped"),
    ]
    assert (model["run_id"], model["pass_name"]) == (run["id"], "system")
    assert [(r, p) for _, r, p in versions(history)] == [(run["id"], "system")]
    draft = draft_files(history, run["id"])
    assert "part def Checkout" in draft["Bookshop/Payments.sysml"]  # Payments' cut, merged
    assert "Bookshop/Payments/Gateway.sysml" in draft
    run_folder = run_work.root
    record = json.loads((run_folder / records.name_of(GATEWAY_CUT_TURN)).read_text("utf-8"))
    assert (record["result"], record["error"]) == (None, f"AgentUnavailable: {FAILED_PROMPT}")
    turns_dir = run_work.turns
    assert [p.name for p in turns_dir.iterdir() if "Gateway" in p.name]  # its checkout stays
    notes = [p.relative_to(run_work.memory).as_posix() for p in run_work.memory.rglob("*.md")]
    assert sorted(notes) == [
        "AGENTS.md",
        "Bookshop/Billing.md",
        "Bookshop/Payments.md",
    ]


async def test_cancelling_in_the_middle_stops_every_part_job_and_publishes_nothing_more(
    tmp_path: Path, deriving: Deriving
) -> None:
    """Cancelled while Gateway's piece of work is held in its agent, inside four nested jobs:
    every job of the run stops, the piece's session is cancelled, the run is recorded cancelled,
    the draft stays, and the next engine resumes none of it."""
    toy, folder, data = tmp_path / "toy", tmp_path / "script", tmp_path / "data"
    write_toy_repo(toy)
    script = held_at(placed(SCRIPT, toy), GATEWAY_CUT_TURN, 2, folder)
    with EngineLauncher(tmp_path) as launcher:
        engine = deriving(launcher, script, folder)
        await engine.start()
        try:
            repository = await engine.add_indexed(toy)
            model_route = f"/api/repositories/{repository['id']}/model"
            run = await engine.post(f"/api/repositories/{repository['id']}/derive")
            await until(marker(folder, HELD), "Gateway's piece of work to be held", RUN_DEADLINE_S)
            running = await part_states(data, run["id"])
            cancelled = await engine.post(f"/api/runs/{run['id']}/cancel")
            await until(session_cancelled(folder), "the held piece's session to be cancelled")
            stopped = await part_states(data, run["id"])
            model = await engine.get(model_route)

            await engine.restart()
            ended = await engine.run(run["id"])
            after_restart = await part_states(data, run["id"])
            model_after_restart = await engine.get(model_route)
        finally:
            await engine.stop()
    left = await left_after(agents_of(folder))
    end_all(left)  # whatever the test finds, no agent of its outlives it
    assert left == []
    history = RepoMageLayout(toy).history

    assert running == {
        "system/@root": "succeeded",
        "structure/Bookshop": "running",
        "structure/Bookshop/Billing": "succeeded",
        "structure/Bookshop/Payments": "running",
        "structure/Bookshop/Payments/Gateway": "running",
    }
    assert cancelled["status"] == "cancelled"
    assert (
        stopped
        == after_restart
        == {
            "system/@root": "succeeded",
            "structure/Bookshop": "cancelled",
            "structure/Bookshop/Billing": "succeeded",
            "structure/Bookshop/Payments": "cancelled",
            "structure/Bookshop/Payments/Gateway": "cancelled",
        }
    )
    assert ended is not None
    assert ended["status"] == "cancelled"
    assert model == model_after_restart
    assert (model["run_id"], model["pass_name"]) == (run["id"], "system")
    assert [(r, p) for _, r, p in versions(history)] == [(run["id"], "system")]
    assert "Bookshop/Payments/Gateway.sysml" in draft_files(history, run["id"])


async def test_the_engine_reviews_only_behavior_and_specification_pieces_by_default(
    tmp_path: Path, deriving: Deriving
) -> None:
    """With `MAGE_REVIEW` unset (`EngineSettings.review` default `"behavior-specification"`), the
    real engine runs reviews only on `behavior` and `specification` pieces and skips `system`,
    `structure`, `verification`, and `requirements`."""
    toy, folder = tmp_path / "toy", tmp_path / "script"
    write_toy_repo(toy)
    with EngineLauncher(tmp_path) as launcher:
        engine = deriving(launcher, placed(SCRIPT, toy), folder, review=None)
        await engine.start()
        try:
            repository = await engine.add_indexed(toy)
            run = await engine.post(f"/api/repositories/{repository['id']}/derive")
            status = await engine.wait_for_run(run["id"], deadline_s=RUN_DEADLINE_S)
            ended = await engine.run(run["id"])
        finally:
            await engine.stop()
    left = await left_after(agents_of(folder))
    end_all(left)
    assert left == []
    assert status == "succeeded", ended
    reviewed = {piece for sent in prompts(folder) if (piece := review_of(sent["text"])) is not None}
    expected = {
        turn_id
        for turn_id in SCRIPT
        if not turn_id.endswith("#review") and turn_id.startswith(("behavior/", "specification/"))
    }
    assert reviewed == expected
