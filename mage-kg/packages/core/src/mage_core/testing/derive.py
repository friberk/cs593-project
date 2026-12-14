"""Test support for the use cases that start and stop a derivation: the derive job of a world,
standing in for the engine's (a flow that holds until the test lets it go).

`Derivations` is the job's body: every run enters one durable `work` task of its root flow and
holds there until `release`; then it succeeds, or fails when `failing` names it. With `parts`, the
root then starts one part flow per name, each holding the same way, keyed `<run>/<part>`.
`define_derivation` defines the job on a world's runner.
"""

import asyncio
from functools import partial

from mage_core.jobs import Flow, FlowContext
from mage_core.json import JsonValue
from mage_core.runs import RunError, RunFailure
from mage_core.testing.app import WAIT_S, FakeApp
from mage_core.testing.jobs import PART_FLOW, flow_job, root_flow


class Derivations:
    """See the module's text. `arguments` holds what each run's root flow was started with."""

    def __init__(self, *, parts: tuple[str, ...] = ()) -> None:
        self.parts = parts
        self.arguments: dict[str, JsonValue] = {}
        self.failing: set[str] = set()
        self._entered: dict[str, asyncio.Event] = {}
        self._opened: dict[str, asyncio.Event] = {}
        self._cut_off: dict[str, asyncio.Event] = {}

    def entered(self, key: str) -> asyncio.Event:
        return self._entered.setdefault(key, asyncio.Event())

    def opened(self, key: str) -> asyncio.Event:
        return self._opened.setdefault(key, asyncio.Event())

    def cut_off(self, key: str) -> asyncio.Event:
        return self._cut_off.setdefault(key, asyncio.Event())

    async def until_entered(self, key: str) -> None:
        async with asyncio.timeout(WAIT_S):
            await self.entered(key).wait()

    def release(self, key: str) -> None:
        self.opened(key).set()

    async def root(self, context: FlowContext, argument: JsonValue) -> JsonValue:
        self.arguments[context.run_id] = argument
        await context.task("work", partial(self._work, context.run_id))
        if self.parts:
            await context.children(PART_FLOW, [(name, name) for name in self.parts])
        return None

    async def part(self, context: FlowContext, argument: JsonValue) -> JsonValue:
        await context.task("work", partial(self._work, f"{context.run_id}/{argument}"))
        return None

    async def _work(self, key: str) -> JsonValue:
        self.entered(key).set()
        try:
            await self.opened(key).wait()
        except asyncio.CancelledError:
            self.cut_off(key).set()
            raise
        if key in self.failing:
            raise RunFailure(RunError("derive-stopped", "The grader gave up."))
        return None


async def define_derivation(app: FakeApp, derivations: Derivations) -> None:
    """Defines the `derive` job of `derivations` on the world's runner."""
    await app.ports.jobs.define_flow(root_flow(derivations.root))
    await app.ports.jobs.define_flow(Flow(PART_FLOW, derivations.part))
    await app.ports.jobs.define(flow_job())
