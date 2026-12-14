"""The bridge a session starts is a light module: importing it loads nothing of the server."""

import subprocess
import sys

from mage_infra.mcp.bridge import command

# The MCP SDK itself imports uvicorn, so that one is not ours to keep out.
HEAVY = (
    "mage_infra.mcp.server",
    "mage_infra.mcp.tools",
    "mage_infra.agents",
    "mage_modeling",
    "mage_engine",
)


def test_importing_the_bridge_imports_nothing_of_the_servers_side() -> None:
    code = (
        "import sys, mage_infra.mcp.bridge;"
        f"heavy = [n for n in {HEAVY!r} if n in sys.modules];"
        "print(','.join(heavy))"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == ""


def test_the_bridge_command_runs_the_module_with_this_interpreter() -> None:
    assert command() == (sys.executable, "-m", "mage_infra.mcp.bridge")
