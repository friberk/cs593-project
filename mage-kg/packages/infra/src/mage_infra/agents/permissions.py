"""What a coding agent's session is permitted (spec section 7): one decision a permission request,
by the piece of work it serves.

Every path is resolved here again, whatever the adapter did, and held by where it leads: a path
that is not absolute, cannot be resolved or leads anywhere not named below is refused, and a
request with one such path is refused whole. The checkout, the repository and the skills' folder
are resolved once, when the permits are made: one replaced by a link afterwards leads nowhere
they allow. An MCP call names no file, so one that carries a location is refused."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from mage_core.agents import TurnRequest

from mage_infra.agents.sessions import Asked, ToolServer
from mage_infra.code_graph import kept_file
from mage_infra.skills import packaged_skills_root


def permit(
    request: TurnRequest,
    tools: ToolServer,
    *,
    edits: bool = True,
    skill_roots: tuple[Path, ...] | None = None,
) -> Callable[[Asked], bool]:
    """The decision on each request of a session that serves `request` with MAGE's `tools`."""
    roots = (
        tuple(root.resolve() for root in skill_roots)
        if skill_roots is not None
        else (packaged_skills_root().resolve(),)
    )
    places = _Places(request, request.checkout.resolve(), request.repository.resolve(), roots)

    def decide(asked: Asked) -> bool:
        if not asked.kind:
            return False  # a tool call whose start the session never saw
        if asked.server is not None:
            return not asked.paths and asked.server == tools.name
        if asked.kind == "read":
            return bool(asked.paths) and all(places.readable(path) for path in asked.paths)
        if asked.kind == "edit":
            return (
                edits and bool(asked.paths) and all(places.writable(path) for path in asked.paths)
            )
        return False

    return decide


@dataclass(frozen=True)
class _Places:
    """Where a session may read and write, resolved once."""

    request: TurnRequest
    checkout: Path
    repository: Path
    skill_roots: tuple[Path, ...]

    def writable(self, path: Path) -> bool:
        """Whether `path` leads to a file of the checkout (what is kept is decided at
        `submit`)."""
        real = _resolved(path)
        return real is not None and real != self.checkout and self._in_checkout(real)

    def readable(self, path: Path) -> bool:
        """Whether `path` leads into the checkout, to a kept file of the repository or under the
        packaged skills' folders."""
        real = _resolved(path)
        if real is None:
            return False
        return (
            self._in_checkout(real)
            or self._kept(real)
            or any(real.is_relative_to(root) for root in self.skill_roots)
        )

    def _in_checkout(self, real: Path) -> bool:
        """Whether `real` lies in the checkout and under none of its dotted top-level names (its
        `.git` leads to the whole store)."""
        try:
            inside = real.relative_to(self.checkout)
        except ValueError:
            return False
        return not (inside.parts and inside.parts[0].startswith("."))

    def _kept(self, real: Path) -> bool:
        """Whether `real` is a file of the repository the walk kept, by `code_graph.kept_file`'s
        rule."""
        try:
            inside = real.relative_to(self.repository)
        except ValueError:
            return False
        return kept_file(self.request.repository, self.request.kept, inside.as_posix()) is not None


def _resolved(path: Path) -> Path | None:
    if not path.is_absolute():
        return None
    try:
        return path.resolve()
    except OSError, RuntimeError, ValueError:
        return None
