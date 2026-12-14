"""The MCP server of a piece of work's tools, on 127.0.0.1 with a port the OS picks, driven by the
MCP SDK's own client: a token decides which tools a caller sees and reaches, an unknown token is
refused, and the stdio bridge (`mage mcp`, run as a process) lists and calls the same tools."""

import hashlib
import json
import os
import socket
import sys
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx2
import mcp_types as types
import pytest
from mage_core.json import JsonValue
from mage_core.runs import RunError, RunFailure
from mage_core.testing.agents import a_request
from mage_infra.agents import image
from mage_infra.agents.packet import NO_CREDENTIAL_IN_NOTES
from mage_infra.agents.record import Record
from mage_infra.agents.review import NotActedOn, Objection, TurnReview
from mage_infra.agents.work import ACCEPTED, OVER, Functions, Work, WorkRegistry
from mage_infra.mcp.bridge import TOKEN_VARIABLE, URL_VARIABLE, command
from mage_infra.mcp.server import SERVER_NAME, app, listening, work_callers
from mage_infra.mcp.tools import WORK_TOOLS, Caller, NoArguments, StructuredResult, Tool
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from mcp.client.streamable_http import streamable_http_client
from pydantic import BaseModel

WRITERS = {
    "check",
    "evidence",
    "owed_items",
    "graph_context",
    "call_slice",
    "read",
    "other_kept",
    "list_files",
    "notes",
    "submit",
    "blocked",
}
REVIEWERS = {
    "evidence",
    "owed_items",
    "graph_context",
    "call_slice",
    "read",
    "other_kept",
    "list_files",
    "objections",
}


class Summary(BaseModel):
    summary: str


async def clean(_folder: Path) -> str:
    return "0 problems"


class Reporting(Work):
    """A piece of work that records its submissions, and reports progress `reports` times."""

    def __init__(self, root: Path, reports: int = 0) -> None:
        root.mkdir(parents=True, exist_ok=True)
        request = replace(
            a_request(root, message_id="structure/Shop/structure.before.0"), result_type=Summary
        )
        super().__init__(
            request,
            Functions(clean, None, None),
            Record(request.message_id, request.thread_id),
            before=image.take(request.checkout),
            tool_wait_s=45.0,
        )
        self.reports = reports
        self.submitted: list[tuple[JsonValue | str, list[NotActedOn]]] = []

    async def submit(
        self,
        result: JsonValue | str,
        declined: Sequence[NotActedOn] = (),
        *,
        progress: Callable[[], Awaitable[None]] | None = None,
    ) -> str:
        for _ in range(self.reports):
            assert progress is not None
            await progress()
        self.submitted.append((result, list(declined)))
        return ACCEPTED


@asynccontextmanager
async def served(registry: WorkRegistry) -> AsyncGenerator[str]:
    async with listening(app(WORK_TOOLS, work_callers(registry))) as url:
        yield url


@asynccontextmanager
async def connected(url: str, token: str) -> AsyncGenerator[Client]:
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


async def names(client: Client) -> set[str]:
    return {tool.name for tool in (await client.list_tools()).tools}


async def test_a_work_token_lists_the_work_tools_with_no_output_schema_and_no_objections(
    tmp_path: Path,
) -> None:
    registry = WorkRegistry()
    token = registry.register(Reporting(tmp_path))

    async with served(registry) as url, connected(url, token) as client:
        listed = await client.list_tools()
        assert {t.name for t in listed.tools} == WRITERS
        assert all(t.output_schema is None for t in listed.tools)
        assert client.server_info is not None
        assert client.server_info.name == SERVER_NAME


async def test_a_reviewer_token_lists_reviewer_tools_with_no_output_schema_and_no_submit(
    tmp_path: Path,
) -> None:
    registry = WorkRegistry()
    token = registry.register(Reporting(tmp_path), reviewer=True)

    async with served(registry) as url, connected(url, token) as client:
        listed = await client.list_tools()
        assert {t.name for t in listed.tools} == REVIEWERS
        assert all(t.output_schema is None for t in listed.tools)


async def test_a_tool_outside_the_audience_is_a_tool_the_server_does_not_have(
    tmp_path: Path,
) -> None:
    registry = WorkRegistry()
    work = Reporting(tmp_path)
    writers = registry.register(work)
    reviewers = registry.register(work, reviewer=True)

    async with served(registry) as url:
        async with connected(url, writers) as client:
            refused = await client.call_tool("objections", {"verdict": "ok", "objections": []})
            assert refused.is_error
            assert "Unknown tool" in text_of(refused)
        async with connected(url, reviewers) as client:
            calls: list[tuple[str, dict[str, Any]]] = [
                ("submit", {"result": {}}),
                ("check", {}),
                ("notes", {"text": "x"}),
            ]
            for name, arguments in calls:
                refused = await client.call_tool(name, arguments)
                assert refused.is_error
                assert "Unknown tool" in text_of(refused)
    assert work.submitted == []


async def test_a_submit_with_an_object_reaches_the_registered_work(tmp_path: Path) -> None:
    registry = WorkRegistry()
    work = Reporting(tmp_path)
    token = registry.register(work)

    async with served(registry) as url, connected(url, token) as client:
        answer = await client.call_tool(
            "submit",
            {
                "result": {"summary": "Done."},
                "declined": [{"objection": 1, "reason": "It is the code's."}],
            },
        )

    assert text_of(answer) == ACCEPTED
    assert work.submitted == [
        ({"summary": "Done."}, [NotActedOn(objection=1, reason="It is the code's.")])
    ]


async def test_a_submit_with_the_same_object_as_a_string_reaches_the_registered_work(
    tmp_path: Path,
) -> None:
    registry = WorkRegistry()
    work = Reporting(tmp_path)
    token = registry.register(work)

    async with served(registry) as url, connected(url, token) as client:
        await client.call_tool("submit", {"result": json.dumps({"summary": "Done."})})

    assert work.submitted == [(json.dumps({"summary": "Done."}), [])]


async def test_arguments_the_tool_does_not_have_are_refused(tmp_path: Path) -> None:
    registry = WorkRegistry()
    work = Reporting(tmp_path)
    token = registry.register(work)

    async with served(registry) as url, connected(url, token) as client:
        refused = await client.call_tool("submit", {"result": {}, "checkout": "/elsewhere"})

    assert refused.is_error
    assert "/elsewhere" not in text_of(refused)
    assert work.submitted == []


class Reviewed(Reporting):
    """A piece of work that records the reviews handed in."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.reviews: list[TurnReview] = []

    def objections(self, review: TurnReview) -> str:
        self.reviews.append(review)
        return "Recorded."


async def test_the_reviewers_listed_schema_holds_each_field_inline_with_its_description(
    tmp_path: Path,
) -> None:
    registry = WorkRegistry()
    token = registry.register(Reviewed(tmp_path), reviewer=True)

    async with served(registry) as url, connected(url, token) as client:
        listed = (await client.list_tools()).tools

    (objections,) = (tool for tool in listed if tool.name == "objections")
    schema = objections.input_schema
    assert "$ref" not in json.dumps(schema)
    assert schema["properties"]["verdict"]["enum"] == ["satisfied", "needs_revision"]
    entry = schema["properties"]["objections"]["items"]
    for field, model in Objection.model_fields.items():
        assert entry["properties"][field]["description"] == model.description


async def test_the_listed_notes_tool_says_no_credential_is_written_into_the_notes(
    tmp_path: Path,
) -> None:
    registry = WorkRegistry()
    token = registry.register(Reporting(tmp_path))

    async with served(registry) as url, connected(url, token) as client:
        listed = (await client.list_tools()).tools

    (notes,) = (tool for tool in listed if tool.name == "notes")
    assert NO_CREDENTIAL_IN_NOTES in (notes.description or "")


async def test_a_review_that_does_not_fit_is_answered_and_the_reviewer_may_call_again(
    tmp_path: Path,
) -> None:
    registry = WorkRegistry()
    work = Reviewed(tmp_path)
    token = registry.register(work, reviewer=True)
    objection: dict[str, Any] = {
        "kind": "fidelity",
        "file": "/Shop.sysml",
        "element": None,
        "path": "services/till.py",
        "quote": "return result.ok",
        "observed": "Till says nothing of it.",
        "proposed": "Say it.",
    }

    async with served(registry) as url, connected(url, token) as client:
        refused = await client.call_tool(
            "objections", {"verdict": "needs_revision", "objections": ["Till is wrong."]}
        )
        taken = await client.call_tool(
            "objections", {"verdict": "needs_revision", "objections": [objection]}
        )

    assert refused.is_error
    assert "- `objections.0`: Input should be a valid dictionary" in text_of(refused)
    assert text_of(taken) == "Recorded."
    assert work.reviews == [
        TurnReview(verdict="needs_revision", objections=[Objection.model_validate(objection)])
    ]


async def test_a_token_nobody_registered_is_refused_with_no_tool_list(tmp_path: Path) -> None:
    registry = WorkRegistry()
    registry.register(Reporting(tmp_path))

    async with served(registry) as url, httpx2.AsyncClient() as http:
        for headers in ({"Authorization": "Bearer not-a-token"}, {}):
            answer = await http.post(
                url,
                headers={
                    **headers,
                    "Accept": "application/json, text/event-stream",
                    "Content-Type": "application/json",
                },
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            )
            assert answer.status_code == 401
            assert "submit" not in answer.text


async def test_a_closed_works_token_answers_that_the_piece_of_work_is_over(
    tmp_path: Path,
) -> None:
    registry = WorkRegistry()
    work = Reporting(tmp_path)
    token = registry.register(work)
    registry.close(work)

    async with served(registry) as url, connected(url, token) as client:
        answer = await client.call_tool("read", {"requests": [{"path": "a.py"}]})

    assert text_of(answer) == OVER


async def test_the_submit_tool_lists_the_results_schema_in_its_description(
    tmp_path: Path,
) -> None:
    registry = WorkRegistry()
    work = Reporting(tmp_path)
    token = registry.register(work)

    async with served(registry) as url, connected(url, token) as client:
        listed = (await client.list_tools()).tools

    (submit,) = (tool for tool in listed if tool.name == "submit")
    assert submit.description is not None
    assert json.dumps(Summary.model_json_schema()) in submit.description


async def test_a_submit_with_a_progress_token_gets_two_notifications_before_its_answer(
    tmp_path: Path,
) -> None:
    registry = WorkRegistry()
    work = Reporting(tmp_path, reports=2)
    token = registry.register(work)
    seen: list[str] = []

    async def on_progress(progress: float, total: float | None, message: str | None) -> None:
        seen.append(f"progress {progress:g}")

    async with served(registry) as url, connected(url, token) as client:
        answer = await client.call_tool("submit", {"result": {}}, progress_callback=on_progress)
        seen.append("answer")

    assert text_of(answer) == ACCEPTED
    assert seen == ["progress 1", "progress 2", "answer"]


async def test_a_submit_with_no_progress_token_reports_nothing_and_is_answered(
    tmp_path: Path,
) -> None:
    registry = WorkRegistry()
    token = registry.register(Reporting(tmp_path, reports=2))

    async with served(registry) as url, connected(url, token) as client:
        answer = await client.call_tool("submit", {"result": {}})

    assert text_of(answer) == ACCEPTED


async def test_the_bridge_lists_and_calls_the_same_tools_over_stdio(tmp_path: Path) -> None:
    registry = WorkRegistry()
    work = Reporting(tmp_path, reports=2)
    token = registry.register(work)
    seen: list[str] = []

    async def on_progress(progress: float, total: float | None, message: str | None) -> None:
        seen.append(f"progress {progress:g}")

    async with served(registry) as url:
        bridge = StdioServerParameters(
            command=command()[0],
            args=list(command()[1:]),
            env={"PATH": os.environ["PATH"], URL_VARIABLE: url, TOKEN_VARIABLE: token},
        )
        async with Client(bridge) as client:
            assert await names(client) == WRITERS
            answer = await client.call_tool(
                "submit", {"result": {"summary": "Done."}}, progress_callback=on_progress
            )
            seen.append("answer")

    assert text_of(answer) == ACCEPTED
    assert work.submitted == [({"summary": "Done."}, [])]
    assert seen == ["progress 1", "progress 2", "answer"]


def a_closed_port() -> int:
    """A port on 127.0.0.1 nothing listens on: the engine a session was given is gone."""
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


async def test_the_bridge_with_a_work_token_and_no_engine_answers_that_the_work_is_over() -> None:
    url = f"http://127.0.0.1:{a_closed_port()}/mcp"
    bridge = StdioServerParameters(
        command=command()[0],
        args=list(command()[1:]),
        env={"PATH": os.environ["PATH"], URL_VARIABLE: url, TOKEN_VARIABLE: "an-old-token"},
    )

    async with Client(bridge) as client:
        answer = await client.call_tool("submit", {"result": {}})

    assert text_of(answer) == OVER


async def test_the_mage_mcp_command_lists_and_calls_the_tools_too(tmp_path: Path) -> None:
    registry = WorkRegistry()
    work = Reporting(tmp_path, reports=0)
    token = registry.register(work)

    async with served(registry) as url:
        bridge = StdioServerParameters(
            command=sys.executable,
            args=["-m", "mage_engine", "mcp"],
            env={"PATH": os.environ["PATH"], URL_VARIABLE: url, TOKEN_VARIABLE: token},
        )
        async with Client(bridge) as client:
            assert await names(client) == WRITERS
            answer = await client.call_tool("submit", {"result": {"summary": "Done."}})

    assert text_of(answer) == ACCEPTED


class _InnerPayload(BaseModel):
    tag: str


class _OuterPayload(BaseModel):
    label: str
    items: list[_InnerPayload]


async def test_structured_result_round_trips_and_validates_against_output_schema() -> None:
    async def handle(_caller: Caller, _arguments: NoArguments) -> StructuredResult:
        return StructuredResult(_OuterPayload(label="αβγ", items=[_InnerPayload(tag="t1")]))

    tool = Tool(
        "inspect",
        frozenset({"model"}),
        NoArguments,
        "Inspect structured output.",
        handle,
        output_model=_OuterPayload,
        annotations=types.ToolAnnotations(read_only_hint=True),
    )

    def callers(token: str) -> Caller | None:
        return Caller("model", None) if token == "tok" else None

    async with listening(app((tool,), callers)) as url, connected(url, "tok") as client:
        listed_tools = (await client.list_tools()).tools
        (emitted,) = listed_tools
        assert emitted.output_schema is not None
        assert "$ref" not in json.dumps(emitted.output_schema)
        assert emitted.annotations == types.ToolAnnotations(read_only_hint=True)

        result = await client.call_tool("inspect", {})

    assert result.is_error is False
    expected = {"label": "αβγ", "items": [{"tag": "t1"}]}
    assert result.structured_content == expected
    assert text_of(result) == json.dumps(expected, ensure_ascii=False, separators=(",", ":"))


async def test_structured_tool_failure_returns_is_error_without_schema_validation_crash() -> None:
    async def handle(_caller: Caller, _arguments: NoArguments) -> StructuredResult:
        raise RuntimeError("boom")

    tool = Tool(
        "broken",
        frozenset({"model"}),
        NoArguments,
        "Failing structured tool.",
        handle,
        output_model=_OuterPayload,
    )

    def callers(token: str) -> Caller | None:
        return Caller("model", None) if token == "tok" else None

    async with listening(app((tool,), callers)) as url, connected(url, "tok") as client:
        await client.list_tools()
        result = await client.call_tool("broken", {})

    assert result.is_error is True
    assert text_of(result) == "Error executing tool broken"


async def test_domain_and_value_errors_surface_legible_failures_while_crashes_stay_opaque() -> None:
    from mage_core.errors import ToolFailed
    from mage_core.repositories import RepositoryNotFound
    from mage_core.usecases.views import ModelNotPublished

    async def fail_not_found(_caller: Caller, _arguments: NoArguments) -> str:
        raise RepositoryNotFound("repo-missing")

    async def fail_no_model(_caller: Caller, _arguments: NoArguments) -> str:
        raise ModelNotPublished("repo-1")

    async def fail_tool(_caller: Caller, _arguments: NoArguments) -> str:
        raise ToolFailed("tlc", "set MAGE_JAVA to a Java 21 runtime")

    async def fail_value(_caller: Caller, _arguments: NoArguments) -> str:
        raise ValueError("Config 'Missing' was not found")

    async def fail_runtime(_caller: Caller, _arguments: NoArguments) -> str:
        raise RuntimeError("/secret/internal/path")

    tools = (
        Tool("repo_tool", frozenset({"model"}), NoArguments, "Repo", fail_not_found),
        Tool("model_tool", frozenset({"model"}), NoArguments, "Model", fail_no_model),
        Tool("java_tool", frozenset({"model"}), NoArguments, "Java", fail_tool),
        Tool("val_tool", frozenset({"model"}), NoArguments, "Val", fail_value),
        Tool("crash_tool", frozenset({"model"}), NoArguments, "Crash", fail_runtime),
    )

    def callers(token: str) -> Caller | None:
        return Caller("model", None) if token == "tok" else None

    async with listening(app(tools, callers)) as url, connected(url, "tok") as client:
        repo_res = await client.call_tool("repo_tool", {})
        model_res = await client.call_tool("model_tool", {})
        java_res = await client.call_tool("java_tool", {})
        val_res = await client.call_tool("val_tool", {})
        crash_res = await client.call_tool("crash_tool", {})

    assert repo_res.is_error is True
    assert text_of(repo_res).startswith("repo_tool: ")
    assert "RepositoryNotFound" in text_of(repo_res)
    assert "repo-missing" in text_of(repo_res)

    assert model_res.is_error is True
    assert text_of(model_res).startswith("model_tool: ")
    assert "ModelNotPublished" in text_of(model_res)

    assert java_res.is_error is True
    assert text_of(java_res).startswith("java_tool: ")
    assert "set MAGE_JAVA" in text_of(java_res)

    assert val_res.is_error is True
    assert text_of(val_res) == "val_tool: Config 'Missing' was not found"

    assert crash_res.is_error is True
    assert text_of(crash_res) == "Error executing tool crash_tool"
    assert "/secret" not in text_of(crash_res)


async def test_wave2_work_tools_round_trip_over_mcp_including_owed_items_cursor_and_unreadable(
    tmp_path: Path,
) -> None:
    from datetime import UTC, datetime
    from functools import partial

    from mage_core.index.graph import CodeGraph, GraphNode, GraphRelation
    from mage_core.runfiles import relation_examples
    from mage_core.sysml import SysmlDocument
    from mage_core.testing.clock import FakeClock
    from mage_core.testing.disk import FakeDisk
    from mage_core.testing.index.excerpt import FakeFileReader
    from mage_core.testing.modelstore import FakeModelStore
    from mage_core.testing.repositories import FakeRepositoryStore
    from mage_core.testing.runfiles import FakeRunFiles
    from mage_core.testing.specs import FakeSpecChecker
    from mage_core.testing.sysml import FakeSysmlTool
    from mage_modeling.derivation.checking import Checks
    from mage_modeling.derivation.gating import Gate
    from mage_modeling.derivation.model_files import gated_path
    from mage_modeling.derivation.plan import Plan
    from mage_modeling.derivation.spec_readings import SpecChecks
    from mage_modeling.derivation.turn_evidence import Evidence
    from mage_modeling.derivation.writing import Writable
    from mage_modeling.gate import split
    from mage_modeling.library import MAGE_FILE, MAGE_SYSML
    from mage_modeling.recipe import PartRef
    from mage_modeling.specs.checked import FULL
    from mage_modeling.stages import RECIPE, STAGES

    t0 = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    repo = tmp_path / "repo"
    (repo / "services" / "payments").mkdir(parents=True)
    (repo / "services" / "billing.py").write_text("def issue():\n    return 1\n", encoding="utf-8")
    (repo / "services" / "payments" / "checkout.py").write_text(
        "def pay():\n    return gw()\n", encoding="utf-8"
    )
    (repo / "services" / "payments" / "gateway.py").write_text(
        "def gw():\n    return 2\n", encoding="utf-8"
    )
    graph_file = tmp_path / "graph.json"
    graph_file.write_text(
        json.dumps(
            {
                "directed": True,
                "multigraph": True,
                "nodes": [
                    {
                        "id": "c1",
                        "label": "pay()",
                        "source_file": "services/payments/checkout.py",
                        "source_location": "L1",
                        "_callable": True,
                    },
                    {
                        "id": "g1",
                        "label": "gw()",
                        "source_file": "services/payments/gateway.py",
                        "source_location": "L1",
                        "_callable": True,
                    },
                    {
                        "id": "b1",
                        "label": "issue()",
                        "source_file": "services/billing.py",
                        "source_location": "L1",
                        "_callable": True,
                    },
                ],
                "links": [
                    {
                        "source": "c1",
                        "target": "g1",
                        "relation": "calls",
                        "confidence": "EXTRACTED",
                    },
                    {"source": "c1", "target": "b1", "relation": "calls", "confidence": "INFERRED"},
                ],
            }
        ),
        encoding="utf-8",
    )
    nodes = (
        GraphNode("c1", "pay()", "function", "python", "services/payments/checkout.py", 1),
        GraphNode("g1", "gw()", "function", "python", "services/payments/gateway.py", 1),
        GraphNode("b1", "issue()", "function", "python", "services/billing.py", 1),
    )
    rels = (GraphRelation("c1", "g1", "calls"), GraphRelation("c1", "b1", "calls"))
    code = frozenset(
        {"services/billing.py", "services/payments/checkout.py", "services/payments/gateway.py"}
    )
    digests = {rel: hashlib.sha256((repo / rel).read_bytes()).hexdigest() for rel in sorted(code)}
    graph_file.with_name("digests.json").write_text(json.dumps(digests), encoding="utf-8")
    graph = CodeGraph(nodes, rels)
    plan = Plan(STAGES, RECIPE, frozenset({"mage-spec-generation", "mage-code-analysis"}))
    run_files = FakeRunFiles(
        tmp_path / "runfiles",
        kept=code,
        code=code,
        relations=relation_examples(graph),
        graph=graph,
        digests=digests,
    )
    clock = FakeClock(t0)
    reader = FakeFileReader(FakeDisk(clock))
    sysml = FakeSysmlTool()
    spec_checks = SpecChecks(FakeSpecChecker(), run_files, reader, FULL)
    writable = Writable(run_files, sysml, spec_checks)
    models = FakeModelStore(tmp_path / "models", clock=clock)
    repos = FakeRepositoryStore()
    checks = Checks(models, run_files, sysml, repos, reader, plan, spec_checks, writable)
    ev = Evidence(run_files, reader, sysml, spec_checks)
    gate = Gate(models, run_files, sysml, repos, checks, writable, ev)
    frozen = await run_files.freeze("repo_a", "run_1")

    one = next(p for p in RECIPE.passes if p.name == "structure")
    turn = STAGES["structure"].after
    assert turn is not None
    part = PartRef("Bookshop/Payments", "Bookshop/Payments.sysml", is_root=False)

    request = replace(
        a_request(tmp_path, message_id="structure/Bookshop/Payments/structure.after.0"),
        repository=repo,
        kept=code,
        code_files=("services/payments/checkout.py", "services/payments/gateway.py"),
        graph_file=graph_file,
        writable=("/Bookshop/Payments.sysml",),
    )
    payments_sysml = (
        "package Payments {\n"
        "    part def Payments {\n"
        "        doc /* Takes payments. */\n"
        '        @Mage::Realization { path = "services/payments/**"; }\n'
        "        part checkout : Checkout;\n"
        "        part gateway : Gateway::Gateway;\n"
        "    }\n"
        "    part def Checkout {\n"
        '        @Mage::Realization { path = "services/payments/checkout.py"; }\n'
        "    }\n"
        "}\n"
    )
    gateway_sysml = (
        "package Gateway {\n"
        "    part def Gateway {\n"
        "        doc /* Talks to provider. */\n"
        '        @Mage::Realization { path = "services/payments/gateway.py"; }\n'
        "    }\n"
        "}\n"
    )
    await run_files.write_model_files(
        request.checkout,
        (
            SysmlDocument(MAGE_FILE, MAGE_SYSML),
            SysmlDocument(
                "Bookshop.sysml",
                "package Bookshop { part def Bookshop { doc /* Root. */ "
                "part payments : Payments::Payments; } }\n",
            ),
            SysmlDocument("Bookshop/Payments.sysml", payments_sysml),
            SysmlDocument("Bookshop/Payments/Gateway.sysml", gateway_sysml),
        ),
    )

    ids_before: dict[str, str] = {}
    held = (turn, one, part, ("Gateway",), frozen, ids_before, str(repo))
    work = Work(
        request,
        Functions(
            clean,
            None,
            partial(ev.evidence, turn, part, frozen, str(repo)),
            owed_items=partial(gate.owed_items, *held),
        ),
        Record(request.message_id, request.thread_id),
        before=image.take(request.checkout),
        tool_wait_s=45.0,
    )
    registry = WorkRegistry()
    token = registry.register(work)

    # Compute expected pre-TLC gate.split parity.
    problems, facts, documents = await checks.turn_checks(
        *held[:6], folder=held[6], checkout=request.checkout, tlc=False, cached_tlc=False
    )
    assert facts is not None
    expected_mine = split(
        problems,
        packages={
            e.qualified_name: e.document
            for e in facts.elements
            if e.kind == "package" and "::" not in e.qualified_name
        },
        part_path=gated_path(part, documents),
        writable=await writable.agent_writable(turn, part, one, ("Gateway",), request.checkout),
    ).mine

    async with served(registry) as url, connected(url, token) as client:
        ev_res = await client.call_tool("evidence", {"section": "pieces"})
        assert "Checkout" in text_of(ev_res)

        ctx_res = await client.call_tool(
            "graph_context", {"target": "services/payments/checkout.py#pay()"}
        )
        assert "pay()" in text_of(ctx_res)

        slice_res = await client.call_tool("call_slice", {"entry_symbol": "pay()"})
        assert "pay()" in text_of(slice_res)

        page1_res = await client.call_tool("owed_items", {"limit": 1})
        page1 = json.loads(text_of(page1_res))
        assert page1["status"] == "ok"
        assert page1["total_count"] == len(expected_mine) >= 2
        assert page1["next_cursor"] is not None

        page2_res = await client.call_tool(
            "owed_items", {"limit": 1, "cursor": page1["next_cursor"]}
        )
        page2 = json.loads(text_of(page2_res))
        assert page2["status"] == "ok"
        assert [i["code"] for i in page1["items"] + page2["items"]] == [
            p.code for p in expected_mine[:2]
        ]

        # Checkout edit invalidates the cursor.
        (request.checkout / "Bookshop/Payments.sysml").write_text(
            payments_sysml + "// edited\n", encoding="utf-8"
        )
        expired_res = await client.call_tool(
            "owed_items", {"limit": 1, "cursor": page1["next_cursor"]}
        )
        assert json.loads(text_of(expired_res))["status"] == "cursor_expired"

        # Invalid model triggers unreadable_checkout.
        (request.checkout / "Bookshop/Payments/Gateway.sysml").unlink()
        unreadable_res = await client.call_tool("owed_items", {})
        unreadable = json.loads(text_of(unreadable_res))
        assert unreadable["status"] == "unreadable_checkout"
        assert unreadable["total_count"] >= 1


async def test_mcp_server_batch_read_manifest_pagination_and_deleted_kept_call_slice(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    (repo / "services").mkdir(parents=True)
    (repo / "docs").mkdir()
    pay = repo / "services" / "pay.py"
    bill = repo / "services" / "billing.py"
    readme = repo / "docs" / "readme.md"
    pay.write_text("def charge():\n    return issue()\n", encoding="utf-8")
    bill.write_text("def issue():\n    return 1\n", encoding="utf-8")
    readme.write_text("Bookshop docs\nLine 2\n", encoding="utf-8")
    graph_file = tmp_path / "graph.json"
    graph_file.write_text(
        json.dumps(
            {
                "directed": True,
                "multigraph": True,
                "nodes": [
                    {
                        "id": "fn_charge",
                        "label": "charge()",
                        "source_file": "services/pay.py",
                        "source_location": "L1",
                        "_callable": True,
                    },
                    {
                        "id": "fn_issue",
                        "label": "issue()",
                        "source_file": "services/billing.py",
                        "source_location": "L1",
                        "_callable": True,
                    },
                ],
                "links": [
                    {
                        "source": "fn_charge",
                        "target": "fn_issue",
                        "relation": "calls",
                        "confidence": "EXTRACTED",
                        "source_location": "services/pay.py:2",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    kept = frozenset({"services/pay.py", "services/billing.py", "docs/readme.md"})
    digests = {p: hashlib.sha256((repo / p).read_bytes()).hexdigest() for p in sorted(kept)}
    graph_file.with_name("digests.json").write_text(json.dumps(digests), encoding="utf-8")
    other = tuple(f"docs/extra_{i:03d}_{'x' * 50}.md" for i in range(110))
    request = replace(
        a_request(tmp_path, message_id="behavior/Shop/behavior.after.0"),
        repository=repo,
        kept=kept,
        code_files=("services/pay.py",),
        read_files=("docs/readme.md",),
        other_kept_files=other,
        other_kept_total=len(other),
        graph_file=graph_file,
    )
    work = Work(
        request,
        Functions(clean, None, None),
        Record(request.message_id, request.thread_id),
        before=image.take(request.checkout),
        tool_wait_s=45.0,
    )
    registry = WorkRegistry()
    writer_token = registry.register(work)

    async with served(registry) as url, connected(url, writer_token) as client:
        batch_res = await client.call_tool(
            "read",
            {
                "requests": [
                    {"path": "services/billing.py", "first": 1, "last": 2},
                    {"path": "docs/readme.md"},
                ]
            },
        )
        batch_text = text_of(batch_res)
        assert "1\tdef issue():" in batch_text
        assert "1\tBookshop docs" in batch_text

        # Paginate other_kept over real MCP
        seen_other: list[str] = []
        offset = 0
        while True:
            page_res = await client.call_tool("other_kept", {"offset": offset, "limit": 100})
            raw_page = text_of(page_res)
            assert len(raw_page.encode("utf-8")) <= 5_120
            page = json.loads(raw_page)
            seen_other.extend(page["paths"])
            if page["next_offset"] is None:
                break
            offset = page["next_offset"]
        assert seen_other == list(other)

        # Delete kept entry file and call call_slice(part=None) and graph_context over MCP
        pay.unlink()
        slc_res = await client.call_tool("call_slice", {"entry_symbol": "charge()"})
        slc_text = text_of(slc_res)
        assert "charge()" in slc_text
        assert "issue()" in slc_text
        assert "source_unavailable" in slc_text

        ctx_res = await client.call_tool("graph_context", {"target": "services/pay.py#charge()"})
        ctx_text = text_of(ctx_res)
        assert "charge()" in ctx_text
        assert "issue()" in ctx_text
        assert "source_unavailable" in ctx_text


@pytest.mark.parametrize(
    ("tool_name", "use_reviewer"),
    [
        ("check", False),
        ("evidence", False),
        ("evidence", True),
        ("owed_items", False),
        ("submit", False),
    ],
)
async def test_mcp_server_fatal_source_run_failure_calls_work_fail_and_fails_settle_without_submit(
    tmp_path: Path, tool_name: str, use_reviewer: bool
) -> None:
    drift = RunFailure(RunError("source-changed", "services/billing.py changed after freeze"))

    async def fail_exact(_checkout: Path) -> str:
        raise drift

    async def fail_quick(_checkout: Path) -> str:
        raise drift

    async def fail_ev(_checkout: Path) -> str:
        raise drift

    async def fail_owed(_checkout: Path, **_kwargs: object) -> str:
        raise drift

    request = a_request(tmp_path, message_id="behavior/Shop/behavior.after.0")
    work = Work(
        request,
        Functions(
            fail_exact if tool_name == "submit" else clean,
            fail_quick,
            fail_ev,
            owed_items=fail_owed,
        ),
        Record(request.message_id, request.thread_id),
        before=image.take(request.checkout),
        tool_wait_s=45.0,
    )
    if use_reviewer:
        await work.submit({"ok": True})
        assert work.state == "accepted"

    registry = WorkRegistry()
    token = registry.register(work, reviewer=use_reviewer)
    args = {"result": {"ok": True}} if tool_name == "submit" else {}

    async with served(registry) as url, connected(url, token) as client:
        res = await client.call_tool(tool_name, args)
        assert text_of(res)

    assert work.state == "stopped"
    with pytest.raises(RunFailure) as raised:
        await work.settle()
    assert raised.value is drift
