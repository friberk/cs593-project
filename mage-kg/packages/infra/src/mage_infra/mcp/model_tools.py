"""The model tools of the MCP server (spec section 9): what the user's own agent asks of MAGE.

Thin assembly module combining the 9 plain-text tools (`model_plain_tools`) and the 7 structured
model query, conformance, and draft-validation tools (`model_query_tools`) backed by shared
snapshot/verification helpers (`model_snapshots`) and conformance/draft services
(`conformance_service`)."""

from __future__ import annotations

from collections.abc import Callable

import mcp_types as types
from mage_core.usecases import AppPorts

from mage_infra.mcp.conformance_service import (
    DraftDocument as DraftDocument,
)
from mage_infra.mcp.conformance_service import (
    DraftSpecFile as DraftSpecFile,
)
from mage_infra.mcp.draft_tools import (
    DraftApproveArguments as DraftApproveArguments,
)
from mage_infra.mcp.draft_tools import (
    DraftCheckArguments as DraftCheckArguments,
)
from mage_infra.mcp.draft_tools import (
    DraftDiffArguments as DraftDiffArguments,
)
from mage_infra.mcp.draft_tools import (
    DraftOpenArguments as DraftOpenArguments,
)
from mage_infra.mcp.draft_tools import (
    DraftReconcileArguments as DraftReconcileArguments,
)
from mage_infra.mcp.draft_tools import (
    draft_model_tools,
)
from mage_infra.mcp.model_plain_tools import (
    DeriveArguments as DeriveArguments,
)
from mage_infra.mcp.model_plain_tools import (
    ModelArguments as ModelArguments,
)
from mage_infra.mcp.model_plain_tools import (
    RunArguments as RunArguments,
)
from mage_infra.mcp.model_plain_tools import (
    TouchesArguments as TouchesArguments,
)
from mage_infra.mcp.model_plain_tools import (
    ViewArguments as ViewArguments,
)
from mage_infra.mcp.model_plain_tools import (
    plain_model_tools,
)
from mage_infra.mcp.model_query_tools import (
    CheckConformanceArguments as CheckConformanceArguments,
)
from mage_infra.mcp.model_query_tools import (
    CheckSpecArguments as CheckSpecArguments,
)
from mage_infra.mcp.model_query_tools import (
    InspectCodeArguments as InspectCodeArguments,
)
from mage_infra.mcp.model_query_tools import (
    InspectModelArguments as InspectModelArguments,
)
from mage_infra.mcp.model_query_tools import (
    SearchArguments as SearchArguments,
)
from mage_infra.mcp.model_query_tools import (
    TraceArguments as TraceArguments,
)
from mage_infra.mcp.model_query_tools import (
    ValidateModelArguments as ValidateModelArguments,
)
from mage_infra.mcp.model_query_tools import (
    query_model_tools,
)
from mage_infra.mcp.model_query_tools import (
    set_of_relations as set_of_relations,
)
from mage_infra.mcp.model_snapshots import (
    ANSWER_LIMIT as ANSWER_LIMIT,
)
from mage_infra.mcp.model_snapshots import (
    RepositoryArguments as RepositoryArguments,
)
from mage_infra.mcp.server import listed
from mage_infra.mcp.tools import Caller, Tool


def model_tools(ports: Callable[[], AppPorts], *, limit: int = ANSWER_LIMIT) -> tuple[Tool, ...]:
    """The model tools of the user's own agent: `ports` is asked at each call (its `sysml` reads
    the published model's facts), and an answer over `limit` characters is cut."""
    return (
        *plain_model_tools(ports, limit=limit),
        *query_model_tools(ports),
        *draft_model_tools(ports),
    )


def _no_ports() -> AppPorts:
    raise RuntimeError("listing the model tools asks for no ports")


MODEL_TOOLS: tuple[Tool, ...] = model_tools(_no_ports)
"""Static model tool definitions used for schema inspection and listing without live ports."""


def model_listing() -> list[types.Tool]:
    """The model tools as the engine lists them to its own token, built with no engine: what the
    bridge of the user's own agent answers to a listing (a test holds it equal to the engine's)."""
    return listed(MODEL_TOOLS, Caller("model", None))


__all__ = [
    "ANSWER_LIMIT",
    "MODEL_TOOLS",
    "CheckConformanceArguments",
    "CheckSpecArguments",
    "DraftApproveArguments",
    "DraftCheckArguments",
    "DraftDiffArguments",
    "DraftDocument",
    "DraftOpenArguments",
    "DraftReconcileArguments",
    "DraftSpecFile",
    "InspectCodeArguments",
    "InspectModelArguments",
    "ModelArguments",
    "RepositoryArguments",
    "RunArguments",
    "SearchArguments",
    "TouchesArguments",
    "TraceArguments",
    "ValidateModelArguments",
    "ViewArguments",
    "model_listing",
    "model_tools",
    "set_of_relations",
]
