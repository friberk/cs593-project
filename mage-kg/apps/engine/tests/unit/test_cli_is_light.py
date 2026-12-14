"""`mage daemon`, `mage ui` and `mage status` do not import the stdio bridge at start-up."""

import subprocess
import sys


def test_importing_the_cli_does_not_import_the_bridge() -> None:
    code = "import sys, mage_engine.cli; print('mage_infra.mcp.bridge' in sys.modules)"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "False"


def test_importing_the_cli_does_not_import_setup() -> None:
    code = "import sys, mage_engine.cli; print('mage_engine.setup' in sys.modules)"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "False"
