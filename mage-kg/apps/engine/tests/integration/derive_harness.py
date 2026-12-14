"""Test support: the real `mage daemon`, whose coding agent is the scripted ACP agent
(`mage_infra.testing.acp_agent`), so that a whole derivation runs with every real adapter and no
model service.

    python derive_harness.py daemon --data-dir <dir>     (with MAGE_TEST_DERIVE_FOLDER=<folder>)

The production engine builds its agent's sessions from its settings; `open_services` takes others
as `agent_sessions`, and only this entry point passes any. It reads the folder
(`mage_infra.testing.derive_folder`), replaces the `open_services` the app's lifespan calls by
one that passes an `AcpSessions` over the scripted agent playing the folder's script, and runs
the engine's own `main`: the daemon's factory makes the `/mcp` route and the `WorkAccess`, as in
production. Everything else is the production engine.

- **The scripted agent's own flags** (`FLAGS`), such as `--deaf-to-sigterm`, are the folder's.
- **Every prompt the sessions are sent** is logged (`PROMPTS`), by the engine's process id, and
  every answer of a work tool (`ANSWERS`), for the tests that read what a piece of work was given
  or look for a secret.
- **Every call of the model store's `close_turn`** is logged with its answer, whether that call
  merged the turn (`MERGED`), by every engine on the folder: a test reads how often a turn was
  merged, which a repeated call (answering `False`) does not change.
- **A hold of the engine's** (`HOLD`) waits for ever just before or just after a turn's merge
  (`SqliteModelStore.close_turn`), or just before a durable task of a flow starts (`before task`:
  DBOS has kept every task before it). It writes `HELD` first and holds only once over every
  engine on the folder, so a test kills the engine there and the next engine carries on. A hold
  inside a piece of work is a step of the script (`derive_folder.held_at`).
"""

import asyncio
import json
import os
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from mage_core.json import JsonValue
from mage_engine.api import factory
from mage_engine.cli import main
from mage_engine.services import EngineServices, open_services
from mage_infra.agents.acp import AcpSessions
from mage_infra.agents.sessions import Asked, Prompted, Session, SessionObserver, ToolServer, Wanted
from mage_infra.jobs.dbos_runner import _DbosFlowContext  # pyright: ignore[reportPrivateUsage]
from mage_infra.mcp.tools import Caller, Tool
from mage_infra.modelstore.sqlite import SqliteModelStore
from mage_infra.testing.acp_harness import the_profile
from mage_infra.testing.derive_folder import (
    ANSWERS,
    FLAGS,
    FOLDER_VARIABLE,
    HELD,
    HOLD,
    MERGED,
    PROMPTS,
    SCRIPT,
)


class Harness:
    """The folder: its script and hold, and the logs beside them."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.script = json.loads((folder / SCRIPT).read_text("utf-8"))
        self.hold_at = json.loads((folder / HOLD).read_text("utf-8"))
        flags = folder / FLAGS
        self.flags: list[str] = json.loads(flags.read_text("utf-8")) if flags.exists() else []

    def log(self, name: str, entry: dict[str, Any]) -> None:
        with (self.folder / name).open("a", encoding="utf-8") as file:
            file.write(json.dumps(entry) + "\n")

    async def hold(self, where: dict[str, Any]) -> None:
        if where != self.hold_at or (self.folder / HELD).exists():
            return
        (self.folder / HELD).write_text(json.dumps(where), encoding="utf-8")
        await asyncio.Event().wait()  # until the engine is killed


@dataclass(frozen=True)
class _Heard:
    """A session whose prompts are logged."""

    session: Session
    harness: Harness

    async def prompt(self, text: str) -> Prompted:
        self.harness.log(PROMPTS, {"engine": os.getpid(), "text": text})
        return await self.session.prompt(text)

    async def cancel(self) -> None:
        await self.session.cancel()

    async def close(self) -> None:
        await self.session.close()


class _Hearing(AcpSessions):
    """The scripted agent's sessions, whose prompts are logged."""

    def __init__(self, harness: Harness) -> None:
        super().__init__(
            the_profile(harness.folder, harness.script, *harness.flags),
            env={"PATH": os.environ["PATH"]},
        )
        self.harness = harness

    async def open(
        self,
        *,
        cwd: Path,
        tools: ToolServer,
        wanted: Wanted,
        permit: Callable[[Asked], bool],
        additional_directories: Sequence[Path] = (),
        observer: SessionObserver | None = None,
    ) -> Session:
        opened = await super().open(
            cwd=cwd,
            tools=tools,
            wanted=wanted,
            permit=permit,
            additional_directories=additional_directories,
            observer=observer,
        )
        return _Heard(opened, self.harness)


def _answering(tools: Sequence[Tool], harness: Harness) -> tuple[Tool, ...]:
    """`tools`, each logging its answers."""

    def kept(served: Tool) -> Tool:
        async def handler(caller: Caller, arguments: Any) -> str:
            answer = await served.handler(caller, arguments)
            assert isinstance(answer, str)
            harness.log(ANSWERS, {"tool": served.name, "text": answer})
            return answer

        return replace(served, handler=handler)

    return tuple(kept(served) for served in tools)


def _on_the_script(harness: Harness) -> Callable[..., Any]:
    """The services over sessions of the scripted agent playing the folder's script."""

    @asynccontextmanager
    async def opened(*args: Any, **kwargs: Any) -> AsyncGenerator[EngineServices]:
        async with open_services(*args, agent_sessions=_Hearing(harness), **kwargs) as services:
            yield services

    return opened


def _hold_around_merges(harness: Harness) -> None:
    close_turn = SqliteModelStore.close_turn

    async def closing(self: SqliteModelStore, repository_id: str, run_id: str, turn: str) -> bool:
        await harness.hold({"before merge": turn})
        merged = await close_turn(self, repository_id, run_id, turn)
        harness.log(MERGED, {"turn": turn, "merged": merged})  # before a hold that is a kill
        await harness.hold({"after merge": turn})
        return merged

    SqliteModelStore.close_turn = closing  # pyright: ignore[reportAttributeAccessIssue]


def _hold_before_tasks(harness: Harness) -> None:
    task = _DbosFlowContext.task

    async def starting(
        self: _DbosFlowContext, key: str, body: Callable[[], Awaitable[JsonValue]]
    ) -> JsonValue:
        await harness.hold({"before task": key})
        return await task(self, key, body)

    _DbosFlowContext.task = starting  # pyright: ignore[reportAttributeAccessIssue]


def run() -> None:
    harness = Harness(Path(os.environ[FOLDER_VARIABLE]))
    # the names the app's factory looks up when it builds the app and starts it
    if factory.open_services is not open_services:  # pyright: ignore[reportPrivateImportUsage]
        raise RuntimeError("the app's lifespan no longer opens the services it imports")
    factory.open_services = _on_the_script(harness)  # pyright: ignore[reportPrivateImportUsage]
    factory.WORK_TOOLS = _answering(factory.WORK_TOOLS, harness)  # pyright: ignore[reportPrivateImportUsage]
    _hold_around_merges(harness)
    _hold_before_tasks(harness)
    main()


if __name__ == "__main__":
    run()
