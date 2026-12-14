"""Test support: the real `mage daemon`, whose index worker runs through the held interpreter.

    python daemon_held_worker.py daemon --data-dir <dir>      (with HELD_WORKER_PYTHON set)

The engine has no switch for its worker's interpreter, so this entry point sets the default
`python` of `SubprocessIndexWorker` (the interpreter `install_held_worker` writes, from
`HELD_WORKER_PYTHON`) and then runs the engine's own `main`. Everything else is the production
engine, so a test can stop a real process while an index attempt is held (`held_worker.py`).
"""

import os

from mage_engine.cli import main
from mage_infra.index.subprocess import SubprocessIndexWorker

HELD_PYTHON = "HELD_WORKER_PYTHON"


def run() -> None:
    defaults = SubprocessIndexWorker.__init__.__kwdefaults__
    if defaults is None or "python" not in defaults:
        raise RuntimeError("the index worker's default interpreter moved")
    defaults["python"] = os.environ[HELD_PYTHON]
    main()


if __name__ == "__main__":
    run()
