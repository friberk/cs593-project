"""Names both sides of MAGE's MCP server share, in a module that imports nothing."""

SERVER_NAME = "mage-work"
"""What the bridge of a session MAGE started announces itself as: the name its tools carry."""
USER_SERVER_NAME = "mage"
"""What `mage mcp` announces itself as to the user's own agent: the name `mage setup` registers."""
PATH = "/mcp"
"""Where the engine serves MAGE's MCP server."""

MODEL_TOOL_NAMES: tuple[str, ...] = (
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
"""The names of the model tools, in the order `model_tools` lists them: the skill for the user's
own agent may name these and no others (a test holds the two together)."""
