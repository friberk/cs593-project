"""The published specifications' trace, walked: the engine's read of `Specifications.trace.json`.

Delegates to the shared `mage_infra.mcp.trace_queries` facade so both the HTTP route and the
user-facing MCP server share one snapshot-pinned implementation.
"""

from mage_infra.mcp.trace_queries import model_trace

__all__ = ["model_trace"]
