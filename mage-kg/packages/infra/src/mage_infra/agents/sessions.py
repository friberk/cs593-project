"""What the runner of a piece of work talks to: a coding agent's sessions. Protocols and types
only; the one real adapter is `mage_infra.agents.acp`."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from mage_core.agents import AgentUnavailable, Usage

__all__ = [
    "AgentSessions",
    "AgentUnavailable",
    "Asked",
    "ContextUsageSnapshot",
    "ObservedToolCall",
    "Prompted",
    "RateLimit",
    "Session",
    "SessionObserver",
    "ToolCallServer",
    "ToolServer",
    "Usage",
    "Wanted",
]

ToolCallServer = Literal["mage", "agent", "unknown"]


@dataclass(frozen=True)
class ObservedToolCall:
    """One deduplicated ACP tool call observed in a session, in plain domain types."""

    call_id: str
    server: ToolCallServer
    tool_name: str
    status: str
    started_at: float
    total_ms: float | None = None
    locations: tuple[str, ...] = ()


@dataclass(frozen=True)
class ContextUsageSnapshot:
    """One context-window utilization snapshot emitted during a session."""

    used: int
    size: int
    cost_amount: float | None = None
    cost_currency: str | None = None
    timestamp: float = 0.0


class SessionObserver(Protocol):
    """Receives deduplicated tool-call completions and context-usage updates from a session."""

    def on_tool_call(self, event: ObservedToolCall) -> None: ...

    def on_usage_update(self, snapshot: ContextUsageSnapshot) -> None: ...


@dataclass(frozen=True)
class Wanted:
    model: str | None = None  # None: the agent's own default
    effort: str | None = None
    mode: str | None = None


@dataclass(frozen=True)
class ToolServer:
    name: str
    command: tuple[str, ...]
    env: Mapping[str, str]


@dataclass(frozen=True)
class Asked:
    """One permission request, as the runner decides on it."""

    kind: str | None  # ACP's tool kind: read, edit, execute, fetch, other; None: never announced
    paths: tuple[Path, ...]  # resolved
    server: str | None  # for an MCP tool call
    tool: str | None


@dataclass(frozen=True)
class Prompted:
    stop: Literal["ended", "cancelled", "refused", "limit"]
    usage: Usage


class RateLimit(Exception):
    """One prompt met the agent's rate limit."""


class Session(Protocol):
    async def prompt(self, text: str) -> Prompted:
        """Raises `RateLimit` and `AgentUnavailable`."""
        ...

    async def cancel(self) -> None:
        """Returns once the prompt has settled; raises `AgentUnavailable` when the cancel could
        not reach the agent, or the prompt did not settle in time (it has settled then too)."""
        ...

    async def close(self) -> None: ...


class AgentSessions(Protocol):
    async def ready(self, wanted: Sequence[Wanted]) -> None:
        """Raises `AgentUnavailable`."""
        ...

    async def open(
        self,
        *,
        cwd: Path,
        tools: ToolServer,
        wanted: Wanted,
        permit: Callable[[Asked], bool],
        additional_directories: Sequence[Path] = (),
        observer: SessionObserver | None = None,
    ) -> Session: ...

    async def close(self) -> None: ...
