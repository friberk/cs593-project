"""The base of the typed domain errors that `mage_engine` maps to HTTP problems. No IO."""

from dataclasses import dataclass, fields
from typing import Any


def _rebuild(cls: type[DomainError], values: dict[str, object]) -> DomainError:
    return cls(**values)


@dataclass(eq=False)
class DomainError(Exception):
    """A failure the domain names. Subclasses are `@dataclass(eq=False)` classes whose fields say
    what failed.

    `str()` names the error with its fields. Pickling rebuilds the error from its fields, so it
    survives however it was constructed: `BaseException` keeps only the positional arguments, which
    would lose keyword-built errors. `eq=False` keeps the identity hash exceptions need.
    """

    def __str__(self) -> str:
        return repr(self)

    def __reduce__(self) -> tuple[Any, ...]:
        return (_rebuild, (type(self), {f.name: getattr(self, f.name) for f in fields(self)}))


@dataclass(eq=False)
class ToolFailed(DomainError):
    """A tool of MAGE's own failed, not the model and not the model's text: the OpenSysML
    helper's connection lost, Java or the TLA+ tools not found. `tool` names it and `cause` says
    what happened, in words that carry no secret."""

    tool: str
    cause: str
