"""The tools of a piece of work, as the MCP server lists them (`mage_infra.mcp.tools`): which
tools each audience reaches, what their arguments are, and what a handler passes to the work."""

import hashlib
import json
import logging
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import mcp_types as types
import pytest
from mage_core.errors import ToolFailed
from mage_core.json import JsonValue
from mage_core.runs import RunError, RunFailure
from mage_core.testing.agents import a_request
from mage_infra.agents import image
from mage_infra.agents.record import Record
from mage_infra.agents.review import NEEDS_AN_OBJECTION, NotActedOn, Objection, TurnReview
from mage_infra.agents.work import (
    NOTES_LIMIT,
    READ_LIMIT,
    FolderUnread,
    Functions,
    ReadSlice,
    Work,
    WorkRegistry,
)
from mage_infra.mcp.model_query_tools import InspectCodeArguments, InspectModelArguments
from mage_infra.mcp.server import listed as list_server_tools
from mage_infra.mcp.server import work_callers
from mage_infra.mcp.tools import (
    READ_FAILED,
    WORK_TOOLS,
    Audience,
    Caller,
    NoArguments,
    StructuredResult,
    Tool,
    refusal,
)
from pydantic import BaseModel, ValidationError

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


async def clean(_folder: Path) -> str:
    return "0 problems"


class Recording(Work):
    """A piece of work that records what its tools were called with."""

    def __init__(self, root: Path, *, raising: OSError | None = None) -> None:
        root.mkdir(parents=True, exist_ok=True)
        request = a_request(root, message_id="structure/Shop/structure.before.0")
        super().__init__(
            request,
            Functions(clean, None, None),
            Record(request.message_id, request.thread_id),
            before=image.take(request.checkout),
            tool_wait_s=45.0,
        )
        self.calls: list[tuple[str, tuple[object, ...]]] = []
        self.raising = raising

    async def read(self, requests: Sequence[ReadSlice]) -> str:
        self.calls.append(("read", tuple((r.path, r.first, r.last) for r in requests)))
        return "read"

    def notes(self, text: str) -> str:
        self.calls.append(("notes", (text,)))
        return "noted"

    def blocked(self, reason: str) -> str:
        self.calls.append(("blocked", (reason,)))
        return "blocked"

    def objections(self, review: TurnReview) -> str:
        self.calls.append(("objections", (review,)))
        return "objected"

    async def submit(
        self,
        result: JsonValue | str,
        declined: Sequence[NotActedOn] = (),
        *,
        progress: Callable[[], Awaitable[None]] | None = None,
    ) -> str:
        if self.raising is not None:  # as `Work.submit` answers a folder it could not read
            raise FolderUnread(self.raising)
        if progress is not None:  # as a submission whose checks take a while reports them
            await progress()
        self.calls.append(("submit", (result, list(declined))))
        return "submitted"


def tool(name: str) -> Tool:
    (found,) = (t for t in WORK_TOOLS if t.name == name)
    return found


async def call(tool_name: str, caller: Caller, **arguments: object) -> str:
    chosen = tool(tool_name)
    result = await chosen.handler(caller, chosen.arguments.model_validate(arguments))
    assert isinstance(result, str)
    return result


def writers(work: Work) -> Caller:
    return Caller("work", work)


def reviewers(work: Work) -> Caller:
    return Caller("review", work)


def reached(audience: Audience) -> set[str]:
    return {t.name for t in WORK_TOOLS if audience in t.audiences}


def test_the_work_tools_are_the_specs_and_each_audience_reaches_its_own() -> None:
    assert [t.name for t in WORK_TOOLS] == [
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
        "objections",
    ]
    assert reached("work") == WRITERS
    assert reached("review") == REVIEWERS
    assert reached("model") == set()


def test_no_work_tool_advertises_output_schema(tmp_path: Path) -> None:
    work = Recording(tmp_path)
    for work_tool in WORK_TOOLS:
        assert work_tool.output_model is None
        assert work_tool.output_schema() is None
    for audience in ("work", "review"):
        for emitted in list_server_tools(WORK_TOOLS, Caller(audience, work)):
            assert emitted.output_schema is None


VALID: dict[str, dict[str, Any]] = {
    "check": {},
    "evidence": {},
    "owed_items": {},
    "graph_context": {"target": "services/billing.py"},
    "call_slice": {"entry_symbol": "issue_invoice"},
    "read": {"requests": [{"path": "a"}]},
    "other_kept": {},
    "list_files": {"section": "code"},
    "notes": {"text": "a"},
    "submit": {"result": "{}"},
    "blocked": {"reason": "a"},
    "objections": {"verdict": "satisfied", "objections": []},
}


@pytest.mark.parametrize("name", sorted(WRITERS | REVIEWERS))
def test_every_arguments_type_rejects_an_unknown_field(name: str) -> None:
    arguments: type[BaseModel] = tool(name).arguments
    arguments.model_validate(VALID[name])

    with pytest.raises(ValidationError):
        arguments.model_validate({**VALID[name], "checkout": "/somewhere"})


@pytest.mark.parametrize("name", sorted(WRITERS | REVIEWERS))
def test_no_argument_names_a_checkout_or_a_token(name: str) -> None:
    fields = set(tool(name).arguments.model_fields)

    assert not fields & {"checkout", "token", "work", "folder"}


def test_no_tool_text_says_turn_grader_or_direct() -> None:
    texts = [
        text
        for t in WORK_TOOLS
        for text in (t.name, t.description, str(t.arguments.model_json_schema()))
    ]

    for text in texts:
        assert not re.search(r"\b(turns?|graders?|direct)\b", text, re.IGNORECASE), text


def test_the_descriptions_of_read_and_notes_say_their_limits() -> None:
    assert f"{READ_LIMIT:,} characters" in tool("read").description
    assert f"{NOTES_LIMIT:,} characters" in tool("notes").description


async def test_read_passes_its_path_and_its_range(tmp_path: Path) -> None:
    work = Recording(tmp_path)

    answer = await call(
        "read",
        writers(work),
        requests=[{"path": "services/billing.py", "first": 3, "last": 9}],
    )

    assert answer == "read"
    assert work.calls == [("read", (("services/billing.py", 3, 9),))]


async def test_read_without_a_range_reads_the_whole_file(tmp_path: Path) -> None:
    work = Recording(tmp_path)

    await call("read", reviewers(work), requests=[{"path": "a.py"}, {"path": "b.py", "first": 2}])

    assert work.calls == [("read", (("a.py", None, None), ("b.py", 2, None)))]


def test_read_rejects_legacy_single_file_arguments_and_keeps_model_query_defaults() -> None:
    with pytest.raises(ValidationError):
        tool("read").arguments.model_validate({"path": "a.py"})
    assert tool("graph_context").arguments.model_fields["include_source"].default is True
    assert tool("call_slice").arguments.model_fields["include_source"].default is True
    assert "cursor" in tool("graph_context").arguments.model_fields
    assert "cursor" in tool("call_slice").arguments.model_fields
    assert InspectCodeArguments.model_fields["include_source"].default is False
    assert InspectModelArguments.model_fields["include_source"].default is False


async def test_submit_passes_an_object_as_it_is_and_what_was_declined(tmp_path: Path) -> None:
    work = Recording(tmp_path)

    answer = await call(
        "submit",
        writers(work),
        result={"summary": "Done."},
        declined=[{"objection": 2, "reason": "It is the code's.", "owner": "/Shop.sysml"}],
    )

    assert answer == "submitted"
    [(_, (result, declined))] = work.calls
    assert result == {"summary": "Done."}
    assert declined == [NotActedOn(objection=2, reason="It is the code's.", owner="/Shop.sysml")]


async def test_submit_passes_a_string_that_holds_the_result(tmp_path: Path) -> None:
    work = Recording(tmp_path)

    await call("submit", writers(work), result='{"summary": "Done."}')

    assert work.calls == [("submit", ('{"summary": "Done."}', []))]


async def test_submit_asks_to_call_again_when_a_file_vanished_and_names_no_path(
    tmp_path: Path,
) -> None:
    work = Recording(tmp_path, raising=OSError(2, "No such file", "/home/someone/else/Shop.sysml"))

    answer = await call("submit", writers(work), result={})

    assert answer == "MAGE could not read your working folder just now: call `submit` again."
    assert "/home" not in answer


async def test_submit_fails_the_piece_at_once_on_any_other_file_system_error(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    denied = OSError(13, "Permission denied", "/home/someone/else/Shop.sysml")
    work = Recording(tmp_path, raising=denied)

    with caplog.at_level(logging.WARNING):
        answer = await call("submit", writers(work), result={})

    assert answer == READ_FAILED
    assert work.state == "stopped"
    with pytest.raises(ToolFailed) as failed:
        await work.settle()
    assert (failed.value.tool, failed.value.cause) == (
        "submit",
        "PermissionError: errno 13 (Permission denied)",
    )
    assert "PermissionError" in caplog.text
    assert "errno 13" in caplog.text
    assert "/home" not in caplog.text
    assert "/home" not in answer


async def test_a_progress_report_that_fails_is_no_failure_to_read_the_working_folder(
    tmp_path: Path,
) -> None:
    work = Recording(tmp_path)

    async def reporting() -> None:
        raise ConnectionResetError(54, "Connection reset by peer")  # the client went away

    with pytest.raises(ConnectionResetError):
        await call("submit", Caller("work", work, reporting), result={})

    assert work.state == "working"  # the piece goes on: the next call is answered


async def test_notes_and_blocked_pass_their_text(tmp_path: Path) -> None:
    work = Recording(tmp_path)

    await call("notes", writers(work), text="My notes.")
    await call("blocked", writers(work), reason="No `.env` to read.")

    assert work.calls == [("notes", ("My notes.",)), ("blocked", ("No `.env` to read.",))]


OBJECTION: dict[str, Any] = {
    "kind": "fidelity",
    "file": "/Shop.sysml",
    "element": "Shop::Till",
    "path": "services/till.py",
    "quote": "return result.ok",
    "observed": "Till says nothing of the answer.",
    "proposed": "Say it.",
}


async def test_objections_pass_the_review_typed(tmp_path: Path) -> None:
    work = Recording(tmp_path)

    answer = await call(
        "objections", reviewers(work), verdict="needs_revision", objections=[OBJECTION]
    )

    assert answer == "objected"
    assert work.calls == [
        ("objections", (TurnReview(verdict="needs_revision", objections=[Objection(**OBJECTION)]),))
    ]


def listed(name: str) -> dict[str, Any]:
    """The schema of a tool's arguments, as the server lists it."""
    return tool(name).schema()


@pytest.mark.parametrize("name", sorted(WRITERS | REVIEWERS))
def test_a_listed_schema_holds_no_reference(name: str) -> None:
    text = json.dumps(listed(name))

    assert "$ref" not in text
    assert "$defs" not in text


class Again(BaseModel):
    piece: str


class WithAgain(BaseModel):
    """A result with a list of models, as a stage's result has (`again`)."""

    summary: str
    again: list[Again]


def a_work_with_again(root: Path) -> Work:
    request = replace(
        a_request(root, message_id="structure/Shop/structure.after.0"), result_type=WithAgain
    )
    return Work(
        request,
        Functions(clean, None, None),
        Record(request.message_id, request.thread_id),
        before=image.take(request.checkout),
        tool_wait_s=45.0,
    )


async def test_the_writers_result_schema_is_inline_where_submit_prints_it(tmp_path: Path) -> None:
    root = tmp_path / "piece"
    root.mkdir()
    work = a_work_with_again(root)
    submit = tool("submit")
    assert submit.described is not None

    described = submit.described(writers(work))
    answer = await call("submit", writers(work), result="not an object")

    for text in (described, answer):
        assert "$ref" not in text
        assert "$defs" not in text
        assert '"piece"' in text  # the list's entries, inline


def test_the_reviewers_schema_holds_the_verdicts_values_and_each_objections_fields_inline() -> None:
    schema = listed("objections")

    assert schema["properties"]["verdict"]["enum"] == ["satisfied", "needs_revision"]
    entry = schema["properties"]["objections"]["items"]
    assert entry["type"] == "object"
    for field, model in Objection.model_fields.items():
        assert entry["properties"][field]["description"] == model.description
    assert set(entry["required"]) == {"kind", "file", "observed", "proposed"}


def test_a_null_reads_as_empty_and_a_contradiction_may_leave_out_its_code() -> None:
    contradiction = {
        "kind": "contradiction",
        "file": "/Shop.sysml",
        "element": None,
        "requires": None,
        "observed": "Till says two things.",
        "proposed": "Say one.",
    }
    given = {"verdict": "needs_revision", "objections": [contradiction | {"quote": None}]}

    read = TurnReview.model_validate(tool("objections").arguments.model_validate(given))
    nothing = {"verdict": "satisfied", "objections": None}
    passed = TurnReview.model_validate(tool("objections").arguments.model_validate(nothing))

    (objection,) = read.objections
    assert (objection.element, objection.path, objection.quote, objection.requires) == ("",) * 4
    assert passed.objections == []
    entry = listed("objections")["properties"]["objections"]["items"]["properties"]
    assert "left out" in entry["path"]["description"]
    assert "left out" in entry["quote"]["description"]


def test_the_writers_declined_entries_are_listed_with_their_fields_inline() -> None:
    entry = listed("submit")["properties"]["declined"]["items"]

    assert entry["type"] == "object"
    assert set(entry["properties"]) == {"objection", "reason", "owner"}
    assert entry["properties"]["reason"]["description"] == "Why you leave what it names as it is."


@pytest.mark.parametrize(
    ("arguments", "said"),
    [
        (
            {"verdict": "needs revision", "objections": []},
            "- `verdict`: Input should be 'satisfied' or 'needs_revision'",
        ),
        (
            {"verdict": "needs_revision", "objections": ["Till is wrong."]},
            "- `objections.0`: Input should be a valid dictionary",
        ),
        (
            {"verdict": "needs_revision", "objections": [OBJECTION, {"kind": "remark"}]},
            "- `objections.1.observed`: Field required",
        ),
    ],
)
def test_a_call_that_does_not_fit_is_answered_with_where_what_is_allowed_and_the_schema(
    arguments: dict[str, Any], said: str
) -> None:
    objections = tool("objections")
    with pytest.raises(ValidationError) as error:
        objections.arguments.model_validate(arguments)

    answer = refusal(objections, error.value)

    assert answer.startswith("MAGE took nothing from this call of `objections`")
    assert said in answer
    assert answer.endswith(json.dumps(listed("objections")))
    assert "Till is wrong." not in answer  # what the caller sent is not repeated


async def test_a_satisfied_review_may_leave_its_objections_out(tmp_path: Path) -> None:
    work = Recording(tmp_path)
    objections = tool("objections")

    await objections.handler(
        Caller("review", work), objections.arguments.model_validate({"verdict": "satisfied"})
    )

    assert work.calls == [("objections", (TurnReview(verdict="satisfied", objections=[]),))]
    schema = listed("objections")
    assert schema["required"] == ["verdict"]
    assert "left out" in schema["properties"]["objections"]["description"]
    assert "$ref" not in json.dumps(schema)


def test_a_revision_asked_for_with_no_objection_is_answered_with_what_it_needs() -> None:
    objections = tool("objections")
    with pytest.raises(ValidationError) as error:
        objections.arguments.model_validate({"verdict": "needs_revision", "objections": []})

    answer = refusal(objections, error.value)

    assert answer.startswith("MAGE took nothing from this call of `objections`")
    assert NEEDS_AN_OBJECTION in answer


def test_a_revision_asked_for_with_remarks_only_is_answered_with_what_it_needs() -> None:
    objections = tool("objections")
    remark = OBJECTION | {"kind": "remark"}
    with pytest.raises(ValidationError) as error:
        objections.arguments.model_validate({"verdict": "needs_revision", "objections": [remark]})

    answer = refusal(objections, error.value)

    assert NEEDS_AN_OBJECTION in answer
    assert "remark" in NEEDS_AN_OBJECTION
    assert "remark" in listed("objections")["properties"]["verdict"]["description"]


def test_a_declined_entry_of_the_wrong_shape_is_answered_with_the_shape() -> None:
    submit = tool("submit")
    with pytest.raises(ValidationError) as error:
        submit.arguments.model_validate({"result": {}, "declined": ["It is the code's."]})

    answer = refusal(submit, error.value)

    assert "- `declined.0`: Input should be a valid dictionary" in answer
    assert answer.endswith(json.dumps(listed("submit")))


def test_a_token_is_the_writers_or_the_reviewers_and_a_stranger_has_none(tmp_path: Path) -> None:
    registry = WorkRegistry()
    work = Recording(tmp_path)
    writing, reviewing = registry.register(work), registry.register(work, reviewer=True)
    callers = work_callers(registry)

    assert callers(writing) == Caller("work", work)
    assert callers(reviewing) == Caller("review", work)
    assert callers("not a token") is None


class _NestedOutput(BaseModel):
    item: str


class _StructuredOutput(BaseModel):
    count: int
    items: list[_NestedOutput]


async def _unstructured_handler(_caller: Caller, _arguments: NoArguments) -> str:
    return "ok"


async def _structured_handler(_caller: Caller, _arguments: NoArguments) -> StructuredResult:
    return StructuredResult(_StructuredOutput(count=1, items=[_NestedOutput(item="a")]))


def test_tool_without_output_model_or_annotations_keeps_them_none() -> None:
    plain = Tool(
        "plain",
        frozenset({"model"}),
        NoArguments,
        "A plain tool.",
        _unstructured_handler,
    )

    assert plain.output_model is None
    assert plain.annotations is None
    assert plain.output_schema() is None
    (emitted,) = list_server_tools([plain], Caller("model", None))
    assert emitted.output_schema is None
    assert emitted.annotations is None


def test_tool_with_output_model_inlines_refs_and_emits_annotations_in_listed() -> None:
    annotations = types.ToolAnnotations(read_only_hint=True, idempotent_hint=True)
    structured = Tool(
        "structured",
        frozenset({"model"}),
        NoArguments,
        "A structured tool.",
        _structured_handler,
        output_model=_StructuredOutput,
        annotations=annotations,
    )

    schema = structured.output_schema()
    assert schema is not None
    assert schema["type"] == "object"
    dumped = json.dumps(schema)
    assert "$ref" not in dumped
    assert "$defs" not in dumped
    assert '"item"' in dumped
    (emitted,) = list_server_tools([structured], Caller("model", None))
    assert emitted.output_schema == schema
    assert emitted.annotations == annotations


async def test_evidence_tool_passes_optional_section_and_owed_items_passes_pagination(
    tmp_path: Path,
) -> None:
    seen: list[tuple[str, object]] = []

    async def ev(_checkout: Path, *, section: str | None = None) -> str:
        seen.append(("evidence", section))
        return f"ev:{section}"

    async def owed(
        _checkout: Path,
        *,
        category: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
        example_offset: int = 0,
        example_limit: int | None = None,
    ) -> str:
        seen.append(("owed", (category, limit, cursor, example_offset, example_limit)))
        return '{"status":"ok"}'

    request = a_request(tmp_path, message_id="behavior/Shop/behavior.after.0")
    work = Work(
        request,
        Functions(clean, None, ev, owed_items=owed),
        Record(request.message_id, request.thread_id),
        before=image.take(request.checkout),
        tool_wait_s=45.0,
    )

    assert await call("evidence", writers(work), section="boundary") == "ev:boundary"
    assert (
        await call(
            "owed_items",
            reviewers(work),
            category="spec",
            limit=5,
            cursor="oi1.x",
            example_offset=2,
            example_limit=4,
        )
        == '{"status":"ok"}'
    )
    assert seen == [
        ("evidence", "boundary"),
        ("owed", ("spec", 5, "oi1.x", 2, 4)),
    ]


async def test_graph_context_and_call_slice_fallback_to_confined_work_graph_service(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    (repo / "services").mkdir(parents=True)
    (repo / "services" / "pay.py").write_text(
        "def charge():\n    return helper()\n\ndef helper():\n    return 1\n",
        encoding="utf-8",
    )
    (repo / "services" / "billing.py").write_text(
        "def invoice():\n    return 'inv'\n",
        encoding="utf-8",
    )
    (repo / ".env").write_text("SECRET=do-not-leak\n", encoding="utf-8")
    (repo / "services" / "leak.py").symlink_to(repo / ".env")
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
                        "id": "fn_helper",
                        "label": "helper()",
                        "source_file": "services/pay.py",
                        "source_location": "L4",
                        "_callable": True,
                    },
                    {
                        "id": "fn_inv",
                        "label": "invoice()",
                        "source_file": "services/billing.py",
                        "source_location": "L1",
                        "_callable": True,
                    },
                    {
                        "id": "fn_leak",
                        "label": "leak()",
                        "source_file": "services/leak.py",
                        "source_location": "L1",
                        "_callable": True,
                    },
                ],
                "links": [
                    {
                        "source": "fn_charge",
                        "target": "fn_helper",
                        "relation": "calls",
                        "confidence": "EXTRACTED",
                        "confidence_score": 1.0,
                        "source_location": "services/pay.py:2",
                    },
                    {
                        "source": "fn_helper",
                        "target": "fn_inv",
                        "relation": "calls",
                        "confidence": "INFERRED",
                        "confidence_score": 0.7,
                        "source_location": "services/pay.py:5",
                    },
                    {
                        "source": "fn_charge",
                        "target": "fn_leak",
                        "relation": "calls",
                        "confidence": "EXTRACTED",
                        "confidence_score": 1.0,
                        "source_location": "services/pay.py:2",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    graph_file.with_name("digests.json").write_text(
        json.dumps(
            {
                "services/pay.py": hashlib.sha256(
                    (repo / "services" / "pay.py").read_bytes()
                ).hexdigest(),
                "services/billing.py": hashlib.sha256(
                    (repo / "services" / "billing.py").read_bytes()
                ).hexdigest(),
            }
        ),
        encoding="utf-8",
    )
    request = replace(
        a_request(tmp_path, message_id="behavior/Shop/behavior.after.0"),
        repository=repo,
        kept=frozenset({"services/pay.py", "services/billing.py", "services/leak.py"}),
        code_files=("services/pay.py",),
        graph_file=graph_file,
    )
    work = Work(
        request,
        Functions(clean, None, None),
        Record(request.message_id, request.thread_id),
        before=image.take(request.checkout),
        tool_wait_s=45.0,
    )

    ctx = await call("graph_context", writers(work), target="services/pay.py#charge()")
    assert "charge()" in ctx
    assert "helper()" in ctx
    assert "1\tdef charge():" in ctx  # include_source=True default serves verified frozen snippet
    assert "leak()" not in ctx

    refused = await call("graph_context", writers(work), target="services/leak.py")
    assert "does not lead to a kept non-dotted file" in refused

    slc = await call("call_slice", writers(work), entry_symbol="charge()")
    assert "charge()" in slc
    assert "helper()" in slc
    assert "invoice()" in slc
    assert "leak()" not in slc


async def test_mcp_graph_context_and_call_slice_forward_cursor_to_injected_providers(
    tmp_path: Path,
) -> None:
    ctx_calls: list[tuple[bool, str | None]] = []
    slice_calls: list[tuple[bool, str | None]] = []

    async def provider_ctx(
        target: str,
        *,
        direction: str = "both",
        depth: int = 1,
        min_confidence: str = "all",
        max_nodes: int = 80,
        max_edges: int = 200,
        include_source: bool = True,
        cursor: str | None = None,
    ) -> str:
        del direction, depth, min_confidence, max_nodes, max_edges
        ctx_calls.append((include_source, cursor))
        return f"ctx:{target}:next='c2'" if cursor is None else f"ctx:{target}:{cursor}:done"

    async def provider_slice(
        entry_symbol: str,
        *,
        part: str | None = None,
        max_depth: int = 4,
        min_confidence: str = "all",
        max_nodes: int = 80,
        max_edges: int = 200,
        include_exits: bool = True,
        include_source: bool = True,
        cursor: str | None = None,
    ) -> str:
        del part, max_depth, min_confidence, max_nodes, max_edges, include_exits
        slice_calls.append((include_source, cursor))
        if cursor is None:
            return f"slc:{entry_symbol}:next='s2'"
        return f"slc:{entry_symbol}:{cursor}:done"

    request = a_request(tmp_path, message_id="behavior/Shop/behavior.after.0")
    work = Work(
        request,
        Functions(clean, None, None, graph_context=provider_ctx, call_slice=provider_slice),
        Record(request.message_id, request.thread_id),
        before=image.take(request.checkout),
        tool_wait_s=45.0,
    )

    p1 = await call("graph_context", writers(work), target="services/a.py")
    p2 = await call("graph_context", reviewers(work), target="services/a.py", cursor="c2")
    s1 = await call("call_slice", writers(work), entry_symbol="pay()")
    s2 = await call("call_slice", reviewers(work), entry_symbol="pay()", cursor="s2")

    assert p1 == "ctx:services/a.py:next='c2'"
    assert p2 == "ctx:services/a.py:c2:done"
    assert s1 == "slc:pay():next='s2'"
    assert s2 == "slc:pay():s2:done"
    assert ctx_calls == [(True, None), (True, "c2")]
    assert slice_calls == [(True, None), (True, "s2")]


async def test_mcp_call_slice_part_none_preserves_deleted_kept_entry_and_source_location(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    (repo / "services").mkdir(parents=True)
    pay = repo / "services" / "pay.py"
    loc_only = repo / "services" / "loc_only.py"
    billing = repo / "services" / "billing.py"
    pay.write_text("def charge():\n    return invoice()\n", encoding="utf-8")
    loc_only.write_text("def caller():\n    return 1\n", encoding="utf-8")
    billing.write_text("def invoice():\n    return 1\n", encoding="utf-8")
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
                        "id": "fn_inv",
                        "label": "invoice()",
                        "source_file": "services/billing.py",
                        "source_location": "L1",
                        "_callable": True,
                    },
                ],
                "links": [
                    {
                        "source": "fn_charge",
                        "target": "fn_inv",
                        "relation": "calls",
                        "confidence": "EXTRACTED",
                        "source_location": "services/loc_only.py:2",
                    },
                    {
                        "source": "fn_inv",
                        "target": "fn_charge",
                        "relation": "calls",
                        "confidence": "EXTRACTED",
                        "source_location": "services/unkept.py:9",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    kept = frozenset({"services/pay.py", "services/loc_only.py", "services/billing.py"})
    digests = {p: hashlib.sha256((repo / p).read_bytes()).hexdigest() for p in sorted(kept)}
    graph_file.with_name("digests.json").write_text(json.dumps(digests), encoding="utf-8")
    # Delete both kept entry file and non-endpoint source_location file after freeze
    pay.unlink()
    loc_only.unlink()

    request = replace(
        a_request(tmp_path, message_id="behavior/Shop/behavior.after.0"),
        repository=repo,
        kept=kept,
        code_files=("services/pay.py", "services/loc_only.py"),
        graph_file=graph_file,
    )
    work = Work(
        request,
        Functions(clean, None, None),
        Record(request.message_id, request.thread_id),
        before=image.take(request.checkout),
        tool_wait_s=45.0,
    )

    slc = await call("call_slice", writers(work), entry_symbol="charge()")
    assert "charge()" in slc
    assert "invoice()" in slc
    assert "services/loc_only.py:2" in slc
    assert "services/unkept.py" not in slc
    assert "source_unavailable" in slc


async def test_mcp_tools_catch_fatal_source_run_failure_and_fail_work(tmp_path: Path) -> None:
    drift = RunFailure(RunError("source-changed", "services/pay.py drifted"))
    unavail = RunFailure(RunError("source-unavailable", "services/pay.py missing"))

    async def fail_check(_checkout: Path) -> str:
        raise drift

    async def fail_evidence(_checkout: Path) -> str:
        raise unavail

    async def fail_owed(_checkout: Path, **_kwargs: object) -> str:
        raise drift

    # Writer check
    (tmp_path / "w1").mkdir()
    req1 = a_request(tmp_path / "w1", message_id="behavior/Shop/behavior.after.0")
    w1 = Work(
        req1,
        Functions(clean, fail_check, None),
        Record(req1.message_id, req1.thread_id),
        before=image.take(req1.checkout),
        tool_wait_s=45.0,
    )
    ans1 = await call("check", writers(w1))
    assert "source-changed" in ans1
    assert w1.state == "stopped"
    with pytest.raises(RunFailure) as exc1:
        await w1.settle()
    assert exc1.value is drift

    # Reviewer evidence (in accepted state)
    (tmp_path / "w2").mkdir()
    req2 = a_request(tmp_path / "w2", message_id="behavior/Shop/behavior.after.0")
    w2 = Work(
        req2,
        Functions(clean, None, fail_evidence),
        Record(req2.message_id, req2.thread_id),
        before=image.take(req2.checkout),
        tool_wait_s=45.0,
    )
    await w2.submit({"ok": True})
    ans2 = await call("evidence", reviewers(w2))
    assert "source-unavailable" in ans2
    assert w2.state == "stopped"
    with pytest.raises(RunFailure) as exc2:
        await w2.settle()
    assert exc2.value is unavail

    # Writer owed_items
    (tmp_path / "w3").mkdir()
    req3 = a_request(tmp_path / "w3", message_id="behavior/Shop/behavior.after.0")
    w3 = Work(
        req3,
        Functions(clean, None, None, owed_items=fail_owed),
        Record(req3.message_id, req3.thread_id),
        before=image.take(req3.checkout),
        tool_wait_s=45.0,
    )
    ans3 = await call("owed_items", writers(w3))
    assert "source-changed" in ans3
    assert w3.state == "stopped"
    with pytest.raises(RunFailure) as exc3:
        await w3.settle()
    assert exc3.value is drift
