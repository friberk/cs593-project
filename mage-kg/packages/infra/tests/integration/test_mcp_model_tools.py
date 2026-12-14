"""The model tools of the MCP server, driven by the MCP SDK's own client on 127.0.0.1: each tool
over a `fake_app` world holding the toy's finished model, read by the real OpenSysML tool. A token
of the `model` audience lists and calls them; a work token lists none."""

import asyncio
import hashlib
import json
import re
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx2
import mcp_types as types
import pytest
from mage_core import usecases
from mage_core.index.model import Index, IndexCounts, IndexDiagnostics, VersionLabel
from mage_core.modelstore import INCREMENTAL_MIN_WORKFLOW_REVISION, CheckpointMetadata
from mage_core.repositories import Repository
from mage_core.runs import DECLARED_STEPS, DeriveRequest, RunStatus
from mage_core.sysml import SysmlDocument, SysmlTool
from mage_core.testing.app import WAIT_S, FakeApp, fake_app
from mage_core.testing.derive import Derivations, define_derivation
from mage_core.testing.drift import FakeDriftCheck
from mage_core.testing.sysml import DOCUMENTS
from mage_core.usecases import AppPorts
from mage_indexing.graphify_adapter import GRAPH_FILE, REPORT_FILE, build_index
from mage_infra.fs.layout import RepoMageLayout, ensure_mage_gitignore
from mage_infra.index.graph_store import JsonGraphStore
from mage_infra.index.store import FsIndexStore
from mage_infra.mcp.model_tools import ANSWER_LIMIT, model_listing, model_tools
from mage_infra.mcp.names import MODEL_TOOL_NAMES
from mage_infra.mcp.schemas import (
    InspectCodeOutput,
    InspectModelOutput,
    SearchOutput,
    TraceOutput,
)
from mage_infra.mcp.server import app, listening
from mage_infra.mcp.tools import Caller
from mage_infra.runfiles.fs import DIGESTS_FILE, FsRunFiles
from mage_infra.sysml import OpenSysmlTool
from mage_infra.testing.toy_model import the_toys_finished_model
from mage_infra.testing.toy_repo import write_toy_repo
from mage_modeling.specs.trace import Trace, TraceEdge, TraceNode, trace_json
from mage_modeling.views import views_documents
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

GOLDEN = Path(__file__).parents[1] / "data" / "toy_Specifications.sysml"
MODEL = "model-token"
WORK = "work-token"
TOOLS = set(MODEL_TOOL_NAMES)


@pytest.fixture
async def sysml() -> AsyncGenerator[OpenSysmlTool]:
    tool = await OpenSysmlTool.start()
    try:
        yield tool
    finally:
        await tool.close()


@pytest.fixture
async def world() -> AsyncGenerator[FakeApp]:
    async with fake_app() as running:
        yield running


@pytest.fixture
async def repository(world: FakeApp) -> Repository:
    return await world.index()


async def publish_the_toy(
    world: FakeApp, repository: Repository, sysml: OpenSysmlTool, *, older: bool = False
) -> None:
    """What a derivation leaves: the toy's finished model and the views the code computes from it,
    published as the run `run_a`'s last pass."""
    index = await world.ports.indexes.get(repository.id)
    assert index is not None
    documents = [SysmlDocument(path, text) for path, text in the_toys_finished_model().items()]
    views = views_documents(await sysml.facts(documents), documents)
    await world.ports.models.begin_run(repository.id, "run_a", seed=[*documents, *views])
    await world.ports.models.publish(
        repository.id,
        "run_a",
        "views",
        code_version="an-older-index" if older else index.version_label,
    )


GATEWAY = "Bookshop/Payments/Gateway/Gateway"
BILLING_FILL = "Bookshop/Billing/BillingFill.tla"
OPEN_RECORD = "Bookshop/Billing.behavior.after.1.open.json"
EMPTY_CONFIG = "Bookshop/Billing/Billing.cfg"
EXIT_RECORD = {
    "stage": "behavior",
    "open": [
        {
            "code": "exit-unanswered",
            "where": "Billing::IssueInvoice",
            "message": "the exit that declines has no branch",
        }
    ],
}
SPECIFICATION_FILES = {
    f"{GATEWAY}.Gateway_lostReply.trace.json": json.dumps(
        [
            {"action": "Initial predicate", "state": {"ledger": "{}"}},
            {"action": "HandleCharge_take", "state": {"ledger": "{r1}"}},
            {"action": "HandleCharge_retry", "state": {"ledger": "{r1, r1}"}},
        ]
    ),
    BILLING_FILL: (
        "---- MODULE BillingFill ----\n"
        "\\* @model BillingFill Billing::Billing\n"
        '\\* @not-kept "a check ran past its deadline"\n'
        '\\* @open spec-tie-missing Bookshop/Billing/BillingFill.tla "an action has no tie"\n'
        '\\* @exit-not-modelled services/billing.py issue_invoice "return None" "no event"\n'
        "====\n"
    ),
    OPEN_RECORD: json.dumps(EXIT_RECORD),
    EMPTY_CONFIG: "",
}


async def publish_the_toy_with_its_specifications(
    world: FakeApp, repository: Repository, sysml: OpenSysmlTool
) -> None:
    """The toy's model and what the specification and verdicts passes leave in a published
    version: the verdicts of the golden attachment (one violated, two not checked to the end),
    a part stated not specified, a Fill that states an obligation open and an exit not modelled,
    and a record of an obligation the behavior pass left open."""
    index = await world.ports.indexes.get(repository.id)
    assert index is not None
    attachment = GOLDEN.read_text(encoding="utf-8").rstrip().removesuffix("}")
    attachment += (
        '    @Mage::NotSpecified about Payments::Checkout { reason = "its code is a script"; }\n}\n'
    )
    documents = [SysmlDocument(path, text) for path, text in the_toys_finished_model().items()]
    documents.append(SysmlDocument("Bookshop/Specifications.sysml", attachment))
    files = [SysmlDocument(path, text) for path, text in SPECIFICATION_FILES.items()]
    await world.ports.models.begin_run(repository.id, "run_a", seed=[*documents, *files])
    await world.ports.models.publish(
        repository.id,
        "run_a",
        "verdicts",
        code_version=index.version_label,
    )


@asynccontextmanager
async def served(
    world: FakeApp, sysml: SysmlTool, *, limit: int = ANSWER_LIMIT
) -> AsyncGenerator[str]:
    ports: Callable[[], AppPorts] = lambda: replace(world.ports, sysml=sysml)  # noqa: E731
    callers = {MODEL: Caller("model", None), WORK: Caller("work", None)}
    async with listening(app(model_tools(ports, limit=limit), callers.get)) as url:
        yield url


@asynccontextmanager
async def connected(url: str, token: str = MODEL) -> AsyncGenerator[Client]:
    headers = {"Authorization": f"Bearer {token}"}
    async with (
        httpx2.AsyncClient(headers=headers, timeout=httpx2.Timeout(30.0)) as http,
        Client(streamable_http_client(url, http_client=http)) as client,
    ):
        yield client


def text_of(result: types.CallToolResult) -> str:
    (content,) = result.content
    assert isinstance(content, types.TextContent)
    return content.text


async def ask(client: Client, tool: str, **arguments: Any) -> str:
    result = await client.call_tool(tool, arguments)
    assert not result.is_error, text_of(result)
    return text_of(result)


async def test_a_model_token_lists_the_model_tools_and_a_work_token_none(
    world: FakeApp, sysml: OpenSysmlTool
) -> None:
    async with served(world, sysml) as url:
        async with connected(url) as client:
            listed = (await client.list_tools()).tools
        async with connected(url, WORK) as client:
            refused = await client.call_tool("repositories", {})
            assert (await client.list_tools()).tools == []

    assert {tool.name for tool in listed} == TOOLS
    assert refused.is_error
    assert "Unknown tool" in text_of(refused)
    words = " ".join(f"{tool.name} {tool.description}" for tool in listed).lower()
    assert not re.search(r"\b(turn|grader|direct)\b", words)


async def test_the_bridges_own_listing_is_the_engines_listing(
    world: FakeApp, sysml: OpenSysmlTool
) -> None:
    async with served(world, sysml) as url, connected(url) as client:
        engines = (await client.list_tools()).tools

    ours = model_listing()
    assert [
        (t.name, t.description, t.input_schema, t.output_schema, t.annotations) for t in ours
    ] == [(t.name, t.description, t.input_schema, t.output_schema, t.annotations) for t in engines]


async def test_repositories_lists_each_with_its_index_and_its_model(
    world: FakeApp, repository: Repository, sysml: OpenSysmlTool
) -> None:
    async with served(world, sysml) as url, connected(url) as client:
        before = await ask(client, "repositories")
        await publish_the_toy(world, repository, sysml)
        after = await ask(client, "repositories")

    assert repository.id in before
    assert repository.name in before
    assert "no model yet" in before
    assert repository.id in after
    assert "matches the code" in after
    assert "no model yet" not in after


async def test_a_model_answer_starts_with_its_version_and_whether_it_is_older_than_the_code(
    world: FakeApp, repository: Repository, sysml: OpenSysmlTool
) -> None:
    await publish_the_toy(world, repository, sysml)
    async with served(world, sysml) as url, connected(url) as client:
        current = await ask(client, "model", repository=repository.id)

    assert current.splitlines()[0].startswith("Model version ")
    assert "matches the code" in current.splitlines()[0]
    assert "older than the code" not in current


async def test_a_model_older_than_the_code_says_so_first(
    world: FakeApp, repository: Repository, sysml: OpenSysmlTool
) -> None:
    await publish_the_toy(world, repository, sysml, older=True)
    async with served(world, sysml) as url, connected(url) as client:
        answers = [
            await ask(client, "model", repository=repository.id),
            await ask(client, "views", repository=repository.id),
            await ask(client, "findings", repository=repository.id),
            await ask(client, "touches", repository=repository.id, paths=["services/billing.py"]),
            await ask(client, "view", repository=repository.id, name="BookshopViews::parts"),
        ]

    for answer in answers:
        assert "older than the code" in answer.splitlines()[0]


async def test_model_lists_the_files_then_gives_their_text_and_one_file_on_request(
    world: FakeApp, repository: Repository, sysml: OpenSysmlTool
) -> None:
    await publish_the_toy(world, repository, sysml)
    async with served(world, sysml) as url, connected(url) as client:
        whole = await ask(client, "model", repository=repository.id)
        one = await ask(client, "model", repository=repository.id, file="Bookshop/Billing.sysml")

    assert "Bookshop/Billing.sysml" in whole
    assert "Bookshop/Requirements.sysml" in whole
    assert "part def Billing" in whole
    assert "part def Billing" in one
    assert "part def Payments" not in one


async def test_a_file_the_model_does_not_have_is_answered_with_the_files_it_has(
    world: FakeApp, repository: Repository, sysml: OpenSysmlTool
) -> None:
    await publish_the_toy(world, repository, sysml)
    async with served(world, sysml) as url, connected(url) as client:
        answer = await ask(client, "model", repository=repository.id, file="../../etc/passwd")

    assert "has no file" in answer
    assert "Bookshop/Billing.sysml" in answer
    assert "root:" not in answer


async def test_an_answer_over_the_limit_is_cut_with_a_last_line_saying_how_to_ask_for_the_rest(
    world: FakeApp, repository: Repository, sysml: OpenSysmlTool
) -> None:
    await publish_the_toy(world, repository, sysml)
    async with served(world, sysml, limit=1500) as url, connected(url) as client:
        cut = await ask(client, "model", repository=repository.id)
        short = await ask(
            client, "model", repository=repository.id, file="Bookshop/BillingVerification.sysml"
        )

    assert len(cut.splitlines()[-1]) < 200
    assert "`file=`" in cut.splitlines()[-1]
    assert len(cut) < 1500 + 200
    assert "`file=`" not in short


async def ask_with_limit(world: FakeApp, sysml: SysmlTool, repository: str, limit: int) -> str:
    async with served(world, sysml, limit=limit) as url, connected(url) as client:
        return await ask(client, "findings", repository=repository)


def _entries_of(answer: str, title: str) -> list[str]:
    """The lines after `title` up to the next list's title (a line that is no entry)."""
    block: list[str] = []
    lines = iter(answer.splitlines())
    for line in lines:
        if line == title:
            break
    for line in lines:
        if line.startswith("- ") or "left out" in line:
            block.append(line)
        else:
            break
    return block


def numbered(answer: str) -> dict[int, str]:
    """The numbered lines of a part of a file, as `model` shows them."""
    found: dict[int, str] = {}
    for line in answer.splitlines():
        match = re.fullmatch(r"(\d+)\t(.*)", line)
        if match:
            found[int(match[1])] = match[2]
    return found


async def test_a_model_file_over_the_limit_is_read_whole_in_the_parts_the_answers_name(
    world: FakeApp, repository: Repository, sysml: OpenSysmlTool
) -> None:
    await publish_the_toy(world, repository, sysml)
    path = "Bookshop/Billing.sysml"
    published = await world.ports.models.current(repository.id)
    assert published is not None
    lines = next(d.text for d in published.documents if d.path == path).splitlines()
    async with served(world, sysml, limit=500) as url, connected(url) as client:
        read: dict[int, str] = {}
        answer = await ask(client, "model", repository=repository.id, file=path)
        parts = 1
        while (more := re.search(r"`first=(\d+)`", answer)) is not None:
            assert len(answer) < 500 + 250
            read |= numbered(answer)
            answer = await ask(
                client, "model", repository=repository.id, file=path, first=int(more[1])
            )
            parts += 1
        read |= numbered(answer)

    assert parts > 1
    assert [read[n] for n in sorted(read)] == lines
    assert sorted(read) == list(range(1, len(lines) + 1))


async def test_a_cut_model_file_says_how_many_lines_it_has_and_how_to_ask_for_the_next_part(
    world: FakeApp, repository: Repository, sysml: OpenSysmlTool
) -> None:
    await publish_the_toy(world, repository, sysml)
    async with served(world, sysml, limit=500) as url, connected(url) as client:
        cut = await ask(client, "model", repository=repository.id, file="Bookshop/Billing.sysml")

    last = cut.splitlines()[-1]
    shown = max(numbered(cut))
    assert re.search(r"has \d+ lines", last)
    assert f"`first={shown + 1}`" in last
    assert "`file=`" in last


async def test_a_single_line_over_the_limit_says_it_was_cut_and_how_long_it_is(
    world: FakeApp, repository: Repository, sysml: OpenSysmlTool
) -> None:
    index = await world.ports.indexes.get(repository.id)
    assert index is not None
    long_line = "x" * 1_234
    await world.ports.models.begin_run(
        repository.id,
        "run_a",
        seed=[
            *(SysmlDocument(path, text) for path, text in the_toys_finished_model().items()),
            SysmlDocument("Bookshop/Long.cfg", f"short\n{long_line}\nafter\n"),
        ],
    )
    await world.ports.models.publish(
        repository.id,
        "run_a",
        "views",
        code_version=index.version_label,
    )
    async with served(world, sysml, limit=500) as url, connected(url) as client:
        answer = await ask(
            client, "model", repository=repository.id, file="Bookshop/Long.cfg", first=2, last=2
        )

    assert long_line not in answer
    assert "line 2 is 1234 characters long and was cut" in answer


async def test_a_model_file_is_read_from_its_first_line_to_its_last(
    world: FakeApp, repository: Repository, sysml: OpenSysmlTool
) -> None:
    await publish_the_toy(world, repository, sysml)
    async with served(world, sysml) as url, connected(url) as client:
        all_of_it = await ask(
            client, "model", repository=repository.id, file="Bookshop/Billing.sysml"
        )
        part = await ask(
            client,
            "model",
            repository=repository.id,
            file="Bookshop/Billing.sysml",
            first=2,
            last=4,
        )
        past = await ask(
            client, "model", repository=repository.id, file="Bookshop/Billing.sysml", first=9999
        )

    assert sorted(numbered(part)) == [2, 3, 4]
    assert numbered(part)[3] == numbered(all_of_it)[3]
    assert "no line 9999" in past
    assert f"has {max(numbered(all_of_it))} lines" in past


async def test_a_repository_with_no_model_is_told_so_by_every_tool(
    world: FakeApp, repository: Repository, sysml: OpenSysmlTool
) -> None:
    async with served(world, sysml) as url, connected(url) as client:
        answers = [
            await ask(client, "model", repository=repository.id),
            await ask(client, "views", repository=repository.id),
            await ask(client, "view", repository=repository.id, name="BookshopViews::parts"),
            await ask(client, "findings", repository=repository.id),
            await ask(client, "touches", repository=repository.id, paths=["a.py"]),
        ]
        unknown = await ask(client, "model", repository="repo_nope")

    for answer in answers:
        assert "No model is published" in answer
        assert "`derive`" in answer
    assert unknown == "MAGE knows no repository repo_nope."


async def test_views_lists_the_views_and_view_gives_one_as_data(
    world: FakeApp, repository: Repository, sysml: OpenSysmlTool
) -> None:
    await publish_the_toy(world, repository, sysml)
    async with served(world, sysml) as url, connected(url) as client:
        names = await ask(client, "views", repository=repository.id)
        view = await ask(client, "view", repository=repository.id, name="BookshopViews::parts")
        missing = await ask(client, "view", repository=repository.id, name="BookshopViews::nope")

    assert "BookshopViews::parts" in names
    assert "BookshopViews::requirements" in names
    assert "Bookshop::Bookshop::billing" in view
    assert "BookshopViews::nope" in missing
    assert "BookshopViews::parts" in missing  # the views it has


async def test_findings_word_what_the_model_leaves_unverified(
    world: FakeApp, repository: Repository, sysml: OpenSysmlTool
) -> None:
    await publish_the_toy(world, repository, sysml)
    async with served(world, sysml) as url, connected(url) as client:
        answer = await ask(client, "findings", repository=repository.id)

    assert "Requirements nothing satisfies: none." in answer
    assert "Requirements no verification case verifies (1):" in answer
    assert "- BookshopRequirements::ChargeCanBeRefunded" in answer


async def test_findings_do_not_claim_what_only_the_code_graph_can_tell(
    world: FakeApp, repository: Repository, sysml: OpenSysmlTool
) -> None:
    await publish_the_toy(world, repository, sysml)
    async with served(world, sysml) as url, connected(url) as client:
        answer = await ask(client, "findings", repository=repository.id)

    assert "Parts no test file reaches" not in answer
    assert "not told here" in answer


async def test_an_empty_model_file_is_said_to_be_empty(
    world: FakeApp, repository: Repository, sysml: OpenSysmlTool
) -> None:
    await publish_the_toy_with_its_specifications(world, repository, sysml)
    async with served(world, sysml) as url, connected(url) as client:
        answer = await ask(client, "model", repository=repository.id, file=EMPTY_CONFIG)

    assert answer.splitlines()[1:] == [f"{EMPTY_CONFIG} is empty."]


async def test_findings_list_the_violated_properties_with_the_actions_of_the_counterexample(
    world: FakeApp, repository: Repository, sysml: OpenSysmlTool
) -> None:
    await publish_the_toy_with_its_specifications(world, repository, sysml)
    async with served(world, sysml) as url, connected(url) as client:
        answer = await ask(client, "findings", repository=repository.id)

    assert "Properties the specifications violate (1):" in answer
    violated = next(line for line in answer.splitlines() if "AtMostOneTakePerRequest" in line)
    assert "Gateway::Gateway" in violated
    assert "scenario lostReply (one reply of the provider may be lost)" in violated
    assert "states no requirement (unstated)" in violated
    assert "actions: HandleCharge_take, HandleCharge_retry" in violated
    assert "Properties not checked to the end (2):" in answer


async def test_findings_list_the_specifications_not_kept_the_leaves_not_specified_and_the_exits(
    world: FakeApp, repository: Repository, sysml: OpenSysmlTool
) -> None:
    await publish_the_toy_with_its_specifications(world, repository, sysml)
    async with served(world, sysml) as url, connected(url) as client:
        answer = await ask(client, "findings", repository=repository.id)

    assert "Specifications MAGE did not keep (1):" in answer
    assert "- Billing::Billing: its specification is MAGE's stub" in answer
    assert "a check ran past its deadline" in answer
    assert "Leaves not specified (1):" in answer
    assert "- Payments::Checkout: its code is a script" in answer
    assert "Exits of ways in the specifications do not model (1):" in answer
    assert "services/billing.py issue_invoice `return None`: no event" in answer


async def test_findings_list_the_obligations_left_open_by_a_fill_and_by_a_record(
    world: FakeApp, repository: Repository, sysml: OpenSysmlTool
) -> None:
    await publish_the_toy_with_its_specifications(world, repository, sysml)
    async with served(world, sysml) as url, connected(url) as client:
        answer = await ask(client, "findings", repository=repository.id)

    assert "Obligations left open, as stated when each piece of work ended (2):" in answer
    assert "- spec-tie-missing Bookshop/Billing/BillingFill.tla: an action has no tie" in answer
    assert "- exit-unanswered Billing::IssueInvoice: the exit that declines has no branch" in answer


async def test_findings_name_each_list_they_cannot_compute_with_why_and_list_no_false_none(
    world: FakeApp, repository: Repository, sysml: OpenSysmlTool
) -> None:
    await publish_the_toy_with_its_specifications(world, repository, sysml)
    async with served(world, sysml) as url, connected(url) as client:
        answer = await ask(client, "findings", repository=repository.id)

    not_told = answer.splitlines()[1]  # right after the version line
    assert "not told here" in not_told
    for list_it_cannot_compute in (
        "the parts no test file reaches",
        "the ways in with one path out that no action is tied to",
        "the cases backed by a reading",
        "the claims that rest on no observation",
    ):
        assert list_it_cannot_compute in not_told
    assert "code graph" in not_told
    for title in ("Parts no test file reaches", "Ways in with one path out"):
        assert title not in answer


async def test_a_cut_findings_answer_still_says_what_it_does_not_tell_and_what_it_left_out(
    world: FakeApp, repository: Repository, sysml: OpenSysmlTool
) -> None:
    await publish_the_toy_with_its_specifications(world, repository, sysml)
    async with served(world, sysml) as url, connected(url) as client:
        whole = await ask(client, "findings", repository=repository.id)
        cut = await ask_with_limit(world, sysml, repository.id, 900)

    assert len(cut) < len(whole)
    assert "not told here" in cut.splitlines()[1]  # right after the version line
    assert cut.splitlines()[1] == whole.splitlines()[1]
    lists = re.findall(r"^(.+) \((\d+)\):$", cut, flags=re.MULTILINE)
    assert [title for title, _ in lists] == [
        title for title, _ in re.findall(r"^(.+) \((\d+)\):$", whole, flags=re.MULTILINE)
    ]  # every list still has its title
    left_out = 0
    for title, count in lists:
        block = _entries_of(cut, f"{title} ({count}):")
        entries = [line for line in block if line.startswith("- ")]
        said = [line for line in block if "left out" in line]
        if len(entries) < int(count):
            (note,) = said
            assert note.startswith(f"{int(count) - len(entries)} entries left out")
            left_out += 1
        else:
            assert said == []
    assert left_out > 0


async def test_model_shows_the_specification_files_and_the_records_of_what_was_left_open(
    world: FakeApp, repository: Repository, sysml: OpenSysmlTool
) -> None:
    await publish_the_toy_with_its_specifications(world, repository, sysml)
    async with served(world, sysml) as url, connected(url) as client:
        whole = await ask(client, "model", repository=repository.id)
        fill = await ask(client, "model", repository=repository.id, file=BILLING_FILL)
        record = await ask(client, "model", repository=repository.id, file=OPEN_RECORD)
        trace = await ask(
            client,
            "model",
            repository=repository.id,
            file=f"{GATEWAY}.Gateway_lostReply.trace.json",
        )

    for path in (BILLING_FILL, OPEN_RECORD, f"{GATEWAY}.Gateway_lostReply.trace.json"):
        assert f"- {path}" in whole
    assert "MODULE BillingFill" in fill
    assert "exit-unanswered" in record
    assert "HandleCharge_retry" in trace


async def test_touches_answers_the_elements_that_realize_each_path(
    world: FakeApp, repository: Repository, sysml: OpenSysmlTool
) -> None:
    await publish_the_toy(world, repository, sysml)
    async with served(world, sysml) as url, connected(url) as client:
        answer = await ask(
            client,
            "touches",
            repository=repository.id,
            paths=["services/billing.py", "docs/nothing.md"],
        )

    billing = [line for line in answer.splitlines() if line.startswith("services/billing.py")]
    assert any(
        "Billing::Billing" in line
        and "BookshopRequirements::PaidOrderIsInvoiced" in line
        and "BillingVerification::InvoiceNumbering" in line
        for line in billing
    )
    nothing = next(line for line in answer.splitlines() if line.startswith("docs/nothing.md"))
    assert "no element of the model realizes it" in nothing


async def test_derive_answers_a_run_id_at_once_and_run_tells_its_state_pass_by_pass(
    world: FakeApp, repository: Repository
) -> None:
    held = Derivations()
    await define_derivation(world, held)
    async with served(world, world.ports.sysml) as url, connected(url) as client:
        started = await ask(client, "derive", repository=repository.id)
        (run_id,) = [run.id for run in await usecases.list_runs(world.ports)]
        await held.until_entered(run_id)
        state = await ask(client, "run", run=run_id)

    assert run_id in started
    assert state.splitlines()[0] == f"Run {run_id} of {repository.id}: running."
    assert "system: " in state
    assert "views: pending" in state


async def test_derive_for_a_repository_with_a_derivation_running_answers_that_one_and_starts_none(
    world: FakeApp, repository: Repository
) -> None:
    held = Derivations()
    await define_derivation(world, held)
    async with served(world, world.ports.sysml) as url, connected(url) as client:
        first = await ask(client, "derive", repository=repository.id)
        (run_id,) = [run.id for run in await usecases.list_runs(world.ports)]
        await held.until_entered(run_id)
        second = await ask(client, "derive", repository=repository.id)
        assert "is running" in second
        assert run_id in second
        assert run_id in first

        held.release(run_id)
        async with asyncio.timeout(WAIT_S):
            # a state to poll, not an event: ask until it holds, within the deadline
            while (await ask(client, "run", run=run_id)).splitlines()[0].endswith("running."):  # noqa: ASYNC110
                await asyncio.sleep(0)

    assert [run.id for run in await usecases.list_runs(world.ports)] == [run_id]
    assert world.ports.derive_waiting == {}

    # Calling derive with an explicit target passes DeriveRequest and reflects active until.
    held2 = Derivations()
    await define_derivation(world, held2)
    async with served(world, world.ports.sysml) as url, connected(url) as client:
        partial = await ask(client, "derive", repository=repository.id, until="structure")
        runs_after = await usecases.list_runs(world.ports)
        run2 = runs_after[0]
        assert run2.request.until == "structure"
        assert [step.name for step in run2.steps] == ["system", "structure", "views@structure"]
        assert run2.id in partial
        await held2.until_entered(run2.id)
        while_running = await ask(client, "derive", repository=repository.id, until="verdicts")
        assert "until structure" in while_running
        assert "is running" in while_running
        held2.release(run2.id)
        async with asyncio.timeout(WAIT_S):
            while (await ask(client, "run", run=run2.id)).splitlines()[0].endswith("running."):  # noqa: ASYNC110
                await asyncio.sleep(0)


async def test_derive_of_a_repository_that_cannot_be_derived_says_why(
    world: FakeApp, repository: Repository
) -> None:
    async with served(world, world.ports.sysml) as url, connected(url) as client:
        unknown = await ask(client, "derive", repository="repo_nope")
        no_index = await ask(client, "derive", repository=(await world.store("/work/plain")).id)

    assert unknown == "MAGE knows no repository repo_nope."
    assert "has no index yet" in no_index
    assert await usecases.list_runs(world.ports) == []


async def test_cancel_stops_a_running_run_and_says_so(
    world: FakeApp, repository: Repository
) -> None:
    held = Derivations()
    await define_derivation(world, held)
    async with served(world, world.ports.sysml) as url, connected(url) as client:
        await ask(client, "derive", repository=repository.id)
        (run_id,) = [run.id for run in await usecases.list_runs(world.ports)]
        await held.until_entered(run_id)
        done = await ask(client, "cancel", run=run_id)
        again = await ask(client, "cancel", run=run_id)
        unknown = await ask(client, "cancel", run="run_nope")

    stopped = await world.ports.runs.get(run_id)
    assert stopped is not None
    assert stopped.status is RunStatus.CANCELLED
    assert done == f"Run {run_id} is cancelled."
    assert "already ended" in again
    assert unknown == "MAGE knows no run run_nope."


async def test_run_of_an_unknown_run_says_so(world: FakeApp, sysml: OpenSysmlTool) -> None:
    async with served(world, sysml) as url, connected(url) as client:
        answer = await ask(client, "run", run="run_nope")

    assert answer == "MAGE knows no run run_nope."


async def test_arguments_the_tool_does_not_have_are_refused(
    world: FakeApp, repository: Repository, sysml: OpenSysmlTool
) -> None:
    async with served(world, sysml) as url, connected(url) as client:
        refused = await client.call_tool(
            "model", {"repository": repository.id, "path": "/etc/passwd"}
        )

    assert refused.is_error
    assert "/etc/passwd" not in text_of(refused)


async def _setup_real_toy_app(
    world: FakeApp,
    tmp_path: Path,
    sysml: OpenSysmlTool,
    *,
    freeze: bool = True,
    with_trace: bool = True,
) -> tuple[Repository, AppPorts, Path, Path]:
    repo_root = tmp_path / "toy_repo"
    write_toy_repo(repo_root)
    work_root = tmp_path / "data" / "work"
    repo = Repository("repo_toy", "toy", str(repo_root), datetime.now(UTC))
    await world.ports.repositories.add(repo)

    mage_layout = RepoMageLayout(repo_root)
    mage_layout.root.mkdir(exist_ok=True)
    ensure_mage_gitignore(mage_layout.root)
    index_dir = mage_layout.index
    index_dir.mkdir(exist_ok=True)
    report = build_index(repo_root, index_dir, on_phase=lambda _phase: None)

    async def repo_dir(_repository_id: str) -> Path:
        return repo_root

    idx_store = FsIndexStore(repo_dir)
    graph_store = JsonGraphStore()
    runfiles = FsRunFiles(work_root, idx_store, repo_dir=repo_dir)
    digests_sha = hashlib.sha256((index_dir / DIGESTS_FILE).read_bytes()).hexdigest()
    await idx_store.put(
        Index(
            repository_id=repo.id,
            version_label=VersionLabel(report.version_label),
            graphify_version=report.graphify_version,
            indexed_at=datetime.now(UTC),
            counts=IndexCounts(
                files=len(report.walk.kept),
                code_files=len(report.walk.code),
                nodes=report.nodes,
                relations=report.relations,
                relations_dropped=report.relations_dropped,
                rationale_stripped=report.rationale_stripped,
                failed_sources=report.failed_sources,
                skipped_sources=report.skipped_sources,
            ),
            diagnostics=IndexDiagnostics(
                unclassified=report.walk.unclassified,
                sensitive=report.walk.sensitive,
                ignored=report.walk.ignored,
                pruned_dirs=report.walk.pruned_dirs,
                walk_errors=report.walk.walk_errors,
            ),
            kept=report.walk.kept,
            report_sha256=hashlib.sha256((index_dir / REPORT_FILE).read_bytes()).hexdigest(),
            manifest_sha256=report.manifest_sha256,
            digests_sha256=digests_sha,
            graph_sha256=report.graph_sha256,
        )
    )
    await graph_store.load(
        repo.id,
        VersionLabel(report.version_label),
        index_dir / GRAPH_FILE,
        expected_sha256=report.graph_sha256,
    )

    documents = [SysmlDocument(path, text) for path, text in the_toys_finished_model().items()]
    extra_docs: list[SysmlDocument] = []
    if with_trace:
        documents.append(SysmlDocument("Bookshop/Specifications.sysml", GOLDEN.read_text("utf-8")))
        trace = Trace(
            nodes=(
                TraceNode(
                    "requirement:BookshopRequirements::paidOrderIsInvoiced",
                    "requirement",
                    "BookshopRequirements::paidOrderIsInvoiced",
                    "Every paid order gets an invoice with a number.",
                ),
                TraceNode(
                    "spec:Bookshop.PaidOrderIsInvoiced",
                    "spec",
                    "Bookshop.PaidOrderIsInvoiced",
                    "property",
                ),
                TraceNode("spec:Bookshop.invoices", "spec", "Bookshop.invoices", "variable"),
                TraceNode(
                    "spec:Billing.IssueInvoice_issue",
                    "spec",
                    "Billing.IssueInvoice_issue",
                    "action",
                ),
                TraceNode(
                    "model:Billing::IssueInvoice",
                    "model",
                    "Billing::IssueInvoice",
                    "action def",
                ),
                TraceNode(
                    "code:services/billing.py#issue_invoice",
                    "code",
                    "services/billing.py#issue_invoice",
                    "symbol",
                ),
            ),
            edges=(
                TraceEdge(
                    "spec:Bookshop.PaidOrderIsInvoiced",
                    "states",
                    "requirement:BookshopRequirements::paidOrderIsInvoiced",
                ),
                TraceEdge("spec:Bookshop.PaidOrderIsInvoiced", "reads", "spec:Bookshop.invoices"),
                TraceEdge("spec:Billing.IssueInvoice_issue", "writes", "spec:Bookshop.invoices"),
                TraceEdge(
                    "spec:Billing.IssueInvoice_issue",
                    "model",
                    "model:Billing::IssueInvoice",
                ),
                TraceEdge(
                    "spec:Billing.IssueInvoice_issue",
                    "code",
                    "code:services/billing.py#issue_invoice",
                ),
            ),
        )
        extra_docs.append(SysmlDocument("Bookshop/Specifications.trace.json", trace_json(trace)))
    else:
        views = views_documents(await sysml.facts(documents), documents)
        extra_docs.extend(views)

    await world.ports.models.begin_run(repo.id, "run_real", seed=[*documents, *extra_docs])
    await world.ports.models.publish(
        repo.id,
        "run_real",
        "verdicts" if with_trace else "views",
        code_version=report.version_label,
    )
    if freeze:
        await runfiles.freeze(repo.id, "run_real")

    ports = replace(
        world.ports,
        sysml=sysml,
        indexes=idx_store,
        graphs=graph_store,
        runfiles=runfiles,
    )
    return repo, ports, repo_root, index_dir


@pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")
async def test_bidirectional_roundtrip_and_three_snapshot_honesty_with_real_adapters(
    world: FakeApp, tmp_path: Path, sysml: OpenSysmlTool
) -> None:
    repo, ports, repo_root, index_dir = await _setup_real_toy_app(
        world, tmp_path, sysml, freeze=True, with_trace=True
    )
    callers = {MODEL: Caller("model", None)}
    try:
        async with (
            listening(app(model_tools(lambda: ports), callers.get)) as url,
            connected(url) as client,
        ):
            # 1. search across both domains
            search_res = await client.call_tool(
                "search", {"repository": repo.id, "text": "issue_invoice", "domain": "both"}
            )
            assert not search_res.is_error
            search_out = SearchOutput.model_validate(search_res.structured_content)
            assert search_out.status == "ok"
            assert search_out.untrusted_repo_text is True
            assert any(
                item.domain == "code" and "issue_invoice" in item.label for item in search_out.items
            )

            # 2. inspect_code: file realization owner vs direct symbol tie + verified source
            code_res = await client.call_tool(
                "inspect_code",
                {
                    "repository": repo.id,
                    "target": "services/billing.py#issue_invoice",
                    "include_source": True,
                },
            )
            assert not code_res.is_error
            code_out = InspectCodeOutput.model_validate(code_res.structured_content)
            assert code_out.status == "ok"
            assert code_out.snapshot.stale is False
            assert code_out.source is not None
            assert code_out.source.status == "ok"
            assert any("def issue_invoice" in ln.text for ln in code_out.source.lines)
            assert code_out.model_ties is not None
            assert code_out.model_ties.model_graph_status == "ok"
            assert any(
                o.qualified_name == "Billing::Billing"
                for o in code_out.model_ties.file_realization_owners
            )
            assert any(
                t.tie_kind == "way_in" and t.element == "Billing::IssueInvoice"
                for t in code_out.model_ties.direct_symbol_ties
            )

            # 3. trace: code -> requirement roundtrip
            trace_res = await client.call_tool(
                "trace",
                {
                    "repository": repo.id,
                    "start": "services/billing.py#issue_invoice",
                    "direction": "up",
                    "mode": "traceability",
                },
            )
            assert not trace_res.is_error
            trace_out = TraceOutput.model_validate(trace_res.structured_content)
            assert trace_out.status == "ok"
            assert any(
                n.id == "requirement:BookshopRequirements::paidOrderIsInvoiced"
                for n in trace_out.nodes
            )

            # 4. inspect_model on the requirement -> cited code/document source
            model_res = await client.call_tool(
                "inspect_model",
                {
                    "repository": repo.id,
                    "element": "BookshopRequirements::PaidOrderIsInvoiced",
                    "include_source": True,
                },
            )
            assert not model_res.is_error
            model_out = InspectModelOutput.model_validate(model_res.structured_content)
            assert model_out.status == "ok"
            assert any(t.tie_kind == "source" for t in model_out.symbol_ties)

            # 5. touches with symbols + include_callers=True over real frozen graph
            touches_text = await ask(
                client,
                "touches",
                repository=repo.id,
                paths=["services/billing.py"],
                symbols=["services/billing.py#issue_invoice"],
                include_callers=True,
                depth=2,
            )
            assert "Direct:" in touches_text
            assert "Transitive callers" in touches_text
            assert "charge_order()" in touches_text

            # 6. findings computes graph-backed reach & tie lists
            findings_text = await ask(client, "findings", repository=repo.id)
            assert "Parts no test file reaches (1):" in findings_text
            assert "- Gateway::Gateway" in findings_text
            assert "not told here" not in findings_text

            # 7. Live edit on disk before watcher reindex -> source_changed
            (repo_root / "services/billing.py").write_text("# edited\n", encoding="utf-8")
            edited_code = await client.call_tool(
                "inspect_code",
                {
                    "repository": repo.id,
                    "target": "services/billing.py#issue_invoice",
                    "include_source": True,
                },
            )
            edited_out = InspectCodeOutput.model_validate(edited_code.structured_content)
            assert edited_out.source is not None
            assert edited_out.source.status == "source_changed"

            # 8. Re-index live graph -> stale=True, frozen model ties preserved separately
            new_report = build_index(repo_root, index_dir, on_phase=lambda _phase: None)
            await ports.graphs.load(
                repo.id,
                VersionLabel(new_report.version_label),
                index_dir / GRAPH_FILE,
                expected_sha256=new_report.graph_sha256,
            )
            stale_res = await client.call_tool(
                "inspect_code",
                {"repository": repo.id, "target": "services/payments/api.py#charge_order"},
            )
            stale_out = InspectCodeOutput.model_validate(stale_res.structured_content)
            assert stale_out.snapshot.stale is True
            assert stale_out.model_ties is not None
            assert stale_out.model_ties.model_graph_status == "stale"
    finally:
        await ports.graphs.close()


@pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")
async def test_pre_verdicts_and_legacy_unavailable_over_real_opensysml(
    world: FakeApp, tmp_path: Path, sysml: OpenSysmlTool
) -> None:
    repo, ports, _, _ = await _setup_real_toy_app(
        world, tmp_path, sysml, freeze=False, with_trace=False
    )
    callers = {MODEL: Caller("model", None)}
    try:
        async with (
            listening(app(model_tools(lambda: ports), callers.get)) as url,
            connected(url) as client,
        ):
            trace_res = await client.call_tool(
                "trace",
                {"repository": repo.id, "start": "Billing::Billing", "mode": "traceability"},
            )
            trace_out = TraceOutput.model_validate(trace_res.structured_content)
            assert trace_out.status == "not_yet_published"

            code_res = await client.call_tool(
                "inspect_code",
                {"repository": repo.id, "target": "services/billing.py#issue_invoice"},
            )
            code_out = InspectCodeOutput.model_validate(code_res.structured_content)
            assert code_out.model_ties is not None
            assert code_out.model_ties.model_graph_status == "unavailable"

            model_res = await client.call_tool(
                "inspect_model",
                {"repository": repo.id, "element": "Billing::Billing"},
            )
            model_out = InspectModelOutput.model_validate(model_res.structured_content)
            assert model_out.realizing_files is not None
            assert model_out.realizing_files.status == "unavailable"
            assert model_out.message is not None
            assert "not_yet_published" in model_out.message
    finally:
        await ports.graphs.close()


async def test_derive_mcp_tool_handles_scope_parts_no_drift_and_domain_errors(
    world: FakeApp, repository: Repository
) -> None:
    held = Derivations()
    await define_derivation(world, held)

    derive_schema = next(t for t in model_listing() if t.name == "derive").input_schema
    assert "scope" in derive_schema["properties"]
    assert "parts" in derive_schema["properties"]
    assert "$ref" not in json.dumps(derive_schema)
    assert "$defs" not in json.dumps(derive_schema)

    async with served(world, world.ports.sysml) as url, connected(url) as client:
        invalid_res = await client.call_tool(
            "derive",
            {"repository": repository.id, "scope": "full", "parts": ["Payments::Payments"]},
        )
        assert invalid_res.is_error is True
        assert "parts-with-full" in text_of(invalid_res)

        missing_baseline = await client.call_tool(
            "derive",
            {"repository": repository.id, "scope": "drifted"},
        )
        assert missing_baseline.is_error is True
        assert "DeriveBaselineUnavailable" in text_of(missing_baseline)

        index = await world.ports.indexes.get(repository.id)
        assert index is not None
        semantic = tuple(step for step in DECLARED_STEPS["derive"] if step != "views")
        await world.ports.models.begin_run(repository.id, "run_base", seed=DOCUMENTS)
        await world.ports.models.publish(
            repository.id,
            "run_base",
            "verdicts",
            code_version=index.version_label,
            checkpoint=CheckpointMetadata(
                last_semantic_stage=semantic[-1],
                completed_stages=semantic,
                code_version=index.version_label,
                digests_sha256="d" * 64,
                graph_sha256="g" * 64,
                workflow_revision=INCREMENTAL_MIN_WORKFLOW_REVISION,
                effective_policies={"review": "behavior-specification"},
            ),
        )
        drift_check = world.ports.drift_check
        assert isinstance(drift_check, FakeDriftCheck)
        drift_check.drifted_parts = ()
        drift_check.requires_full = False

        no_drift = await ask(client, "derive", repository=repository.id, scope="drifted")
        assert "no drifted" in no_drift.lower()
        assert await usecases.list_runs(world.ports) == []

        started = await ask(
            client,
            "derive",
            repository=repository.id,
            scope="drifted",
            parts=["Payments::Payments"],
        )
        (run,) = await usecases.list_runs(world.ports)
        assert run.id in started
        assert run.request == DeriveRequest(scope="drifted", parts=("Payments::Payments",))
        await held.until_entered(run.id)
        held.release(run.id)
