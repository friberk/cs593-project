"""The names of the model tools, as a skill for the user's own agent may name them."""

import json

import mcp_types as types
import pytest
from mage_core.usecases import AppPorts
from mage_infra.mcp.model_tools import (
    CheckConformanceArguments,
    CheckSpecArguments,
    DraftApproveArguments,
    DraftCheckArguments,
    DraftDiffArguments,
    DraftDocument,
    DraftOpenArguments,
    DraftReconcileArguments,
    DraftSpecFile,
    TouchesArguments,
    ValidateModelArguments,
    model_tools,
)
from mage_infra.mcp.names import MODEL_TOOL_NAMES
from mage_infra.mcp.schemas import (
    ConformanceReportOutput,
    DraftApproveOutput,
    DraftCheckOutput,
    DraftDiffOutput,
    DraftOpenOutput,
    DraftReconcileOutput,
    InspectCodeOutput,
    InspectModelOutput,
    ModelValidationReportOutput,
    SearchOutput,
    SpecCheckReportOutput,
    TraceOutput,
)
from pydantic import ValidationError

EXPECTED_TOOLS: tuple[str, ...] = (
    "repositories",
    "derive",
    "run",
    "cancel",
    "model",
    "views",
    "view",
    "findings",
    "touches",
    "search",
    "inspect_code",
    "inspect_model",
    "trace",
    "check_conformance",
    "validate_model",
    "check_spec",
    "draft_open",
    "draft_check",
    "draft_diff",
    "draft_approve",
    "draft_reconcile",
)


def _no_ports() -> AppPorts:
    raise AssertionError("listing the tools asks for no ports")


def test_the_model_tool_names_are_the_names_of_the_tools_the_server_lists() -> None:
    listed = tuple(tool.name for tool in model_tools(_no_ports))

    assert MODEL_TOOL_NAMES == EXPECTED_TOOLS
    assert listed == MODEL_TOOL_NAMES


def test_the_findings_description_says_where_the_lists_it_cannot_compute_are_named() -> None:
    findings = next(tool for tool in model_tools(_no_ports) if tool.name == "findings")

    assert "ends with" not in findings.description
    assert "right after the model's version" in findings.description
    assert "how many entries" in findings.description


def test_structured_query_tools_have_output_models_and_read_only_annotations() -> None:
    tools = {tool.name: tool for tool in model_tools(_no_ports)}
    expected_models = {
        "search": SearchOutput,
        "inspect_code": InspectCodeOutput,
        "inspect_model": InspectModelOutput,
        "trace": TraceOutput,
        "check_conformance": ConformanceReportOutput,
        "validate_model": ModelValidationReportOutput,
        "check_spec": SpecCheckReportOutput,
    }
    expected_annotations = types.ToolAnnotations(
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    )

    for name, output_model in expected_models.items():
        tool = tools[name]
        assert tool.output_model is output_model
        assert tool.annotations == expected_annotations
        out_schema = tool.output_schema()
        assert out_schema is not None
        assert out_schema.get("type") == "object"
        assert "anyOf" not in out_schema
        assert "$ref" not in json.dumps(out_schema)

    for name in MODEL_TOOL_NAMES:
        tool = tools[name]
        in_schema = tool.schema()
        assert in_schema.get("type") == "object"
        assert "anyOf" not in in_schema
        assert "$ref" not in json.dumps(in_schema)


def test_touches_arguments_requires_non_empty_paths_or_symbols() -> None:
    assert TouchesArguments(repository="r1", paths=["a.py"]).paths == ["a.py"]
    assert TouchesArguments(repository="r1", symbols=["a.py#fn"]).symbols == ["a.py#fn"]

    with pytest.raises(ValidationError):
        TouchesArguments(repository="r1")


def test_model_tools_constant_listing_and_reexports() -> None:
    from mage_infra.mcp import model_tools as mt

    expected_exports = (
        "ANSWER_LIMIT",
        "MODEL_TOOLS",
        "model_tools",
        "model_listing",
        "RepositoryArguments",
        "ModelArguments",
        "ViewArguments",
        "TouchesArguments",
        "RunArguments",
        "SearchArguments",
        "InspectCodeArguments",
        "InspectModelArguments",
        "TraceArguments",
        "CheckConformanceArguments",
        "ValidateModelArguments",
        "CheckSpecArguments",
        "DraftOpenArguments",
        "DraftCheckArguments",
        "DraftDiffArguments",
        "DraftApproveArguments",
        "DraftReconcileArguments",
        "set_of_relations",
    )
    for name in expected_exports:
        assert hasattr(mt, name), f"missing export: {name}"

    fresh = model_tools(_no_ports)
    assert isinstance(mt.MODEL_TOOLS, tuple)
    assert tuple(tool.name for tool in mt.MODEL_TOOLS) == MODEL_TOOL_NAMES
    assert tuple(tool.name for tool in mt.model_listing()) == MODEL_TOOL_NAMES
    assert [tool.schema() for tool in mt.MODEL_TOOLS] == [tool.schema() for tool in fresh]
    assert [tool.output_schema() for tool in mt.MODEL_TOOLS] == [
        tool.output_schema() for tool in fresh
    ]


def test_split_model_tool_modules_separate_plain_and_query_tools() -> None:
    from mage_infra.mcp import model_snapshots
    from mage_infra.mcp.draft_tools import draft_model_tools
    from mage_infra.mcp.model_plain_tools import plain_model_tools
    from mage_infra.mcp.model_query_tools import query_model_tools

    assert hasattr(model_snapshots, "pin_model")
    assert hasattr(model_snapshots, "pin_snapshot")

    plain = plain_model_tools(_no_ports)
    query = query_model_tools(_no_ports)
    draft = draft_model_tools(_no_ports)

    assert tuple(tool.name for tool in plain) == (
        "repositories",
        "derive",
        "run",
        "cancel",
        "model",
        "views",
        "view",
        "findings",
        "touches",
    )
    assert all(tool.output_model is None for tool in plain)
    assert tuple(tool.name for tool in query) == (
        "search",
        "inspect_code",
        "inspect_model",
        "trace",
        "check_conformance",
        "validate_model",
        "check_spec",
    )
    assert all(tool.output_model is not None for tool in query)
    assert tuple(tool.name for tool in draft) == (
        "draft_open",
        "draft_check",
        "draft_diff",
        "draft_approve",
        "draft_reconcile",
    )
    assert all(tool.output_model is not None for tool in draft)
    assert tuple(tool.name for tool in (*plain, *query, *draft)) == MODEL_TOOL_NAMES


def test_draft_tools_have_expected_output_models_annotations_and_argument_validation() -> None:
    tools = {tool.name: tool for tool in model_tools(_no_ports)}
    expected_outputs = {
        "draft_open": DraftOpenOutput,
        "draft_check": DraftCheckOutput,
        "draft_diff": DraftDiffOutput,
        "draft_approve": DraftApproveOutput,
        "draft_reconcile": DraftReconcileOutput,
    }
    expected_annotations = {
        "draft_open": types.ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=False,
        ),
        "draft_check": types.ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
        "draft_diff": types.ToolAnnotations(
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=False,
        ),
        "draft_approve": types.ToolAnnotations(
            read_only_hint=False,
            destructive_hint=True,
            idempotent_hint=True,
            open_world_hint=False,
        ),
        "draft_reconcile": types.ToolAnnotations(
            read_only_hint=False,
            destructive_hint=True,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    }

    for name, output_model in expected_outputs.items():
        tool = tools[name]
        assert tool.output_model is output_model
        assert tool.annotations == expected_annotations[name]
        out_schema = tool.output_schema()
        assert out_schema is not None
        assert out_schema.get("type") == "object"
        assert "anyOf" not in out_schema
        assert "$ref" not in json.dumps(out_schema)
        assert "$defs" not in json.dumps(out_schema)

    assert DraftOpenArguments(repository="r1", title="Add caching").base == "current"
    green_args = DraftOpenArguments(repository="r1", title="Init", base="greenfield", parts=["Api"])
    assert green_args.parts == ["Api"]
    with pytest.raises(ValidationError):
        DraftOpenArguments(repository="r1", title=" ", base="current")
    with pytest.raises(ValidationError):
        DraftOpenArguments(repository="r1", title="x", base="other")  # type: ignore[arg-type]

    assert DraftCheckArguments(repository="r1", draft_id="d1", timeout_s=0).timeout_s == 1
    assert DraftCheckArguments(repository="r1", draft_id="d1", timeout_s=999).timeout_s == 120
    with pytest.raises(ValidationError):
        DraftCheckArguments(repository="r1", draft_id="d1", timeout_s=True)

    assert DraftDiffArguments(repository="r1", draft_id="d1").draft_id == "d1"
    assert DraftApproveArguments(repository="r1", draft_id="d1", note="ok").note == "ok"
    assert DraftReconcileArguments(repository="r1", draft_id="d1").allow_remaining_planned is False


def test_conformance_and_draft_argument_validation() -> None:
    valid_conformance = CheckConformanceArguments(repository="repo-1", paths=["services/pay.py"])
    assert valid_conformance.paths == ["services/pay.py"]

    for bad_path in ("../secret.py", "/abs/path.py", "a\\b.py", "", "services/../secret.py"):
        with pytest.raises(ValidationError):
            CheckConformanceArguments(repository="repo-1", paths=[bad_path])

    assert (
        ValidateModelArguments(
            documents=[DraftDocument(path="Toy.sysml", content="package Toy {}")]
        )
        .documents[0]
        .path
        == "Toy.sysml"
    )

    with pytest.raises(ValidationError):
        ValidateModelArguments(documents=[])
    for bad_path in (
        "../Toy.sysml",
        "/Toy.sysml",
        "Toy\\Part.sysml",
        "README.md",
    ):
        with pytest.raises(ValidationError):
            ValidateModelArguments(
                documents=[DraftDocument(path=bad_path, content="package Toy {}")]
            )
    with pytest.raises(ValidationError):
        ValidateModelArguments(
            documents=[
                DraftDocument(path="Toy.sysml", content="package Toy {}"),
                DraftDocument(path="Toy.sysml", content="package Toy {}"),
            ]
        )
    with pytest.raises(ValidationError):
        ValidateModelArguments(
            documents=[DraftDocument(path="Toy.sysml", content="x" * (512 * 1024 + 1))]
        )

    base_files = [
        DraftSpecFile(path="specs/Counter.tla", content="---- MODULE Counter ----\n===="),
        DraftSpecFile(path="specs/Counter.cfg", content="SPECIFICATION Spec\n"),
    ]
    clamped_low = CheckSpecArguments(
        files=base_files, module="Counter", config="Counter.cfg", timeout_s=0
    )
    assert clamped_low.timeout_s == 1
    clamped_high = CheckSpecArguments(
        files=base_files, module="Counter", config="Counter", timeout_s=999
    )
    assert clamped_high.timeout_s == 120

    with pytest.raises(ValidationError):
        CheckSpecArguments(files=base_files, module="Counter", config="Counter", timeout_s=True)
    with pytest.raises(ValidationError):
        CheckSpecArguments(
            files=[DraftSpecFile(path="../Counter.tla", content="x")],
            module="Counter",
            config="Counter",
        )
    with pytest.raises(ValidationError):
        CheckSpecArguments(
            files=[DraftSpecFile(path="Counter.txt", content="x")],
            module="Counter",
            config="Counter",
        )
    with pytest.raises(ValidationError):
        CheckSpecArguments(
            files=[DraftSpecFile(path="Counter.tla", content="x" * (512 * 1024 + 1))],
            module="Counter",
            config="Counter",
        )
