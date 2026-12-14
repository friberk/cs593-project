"""The errors a derivation run ends with that the runner itself words: a tool of MAGE's that
failed, an agent that cannot be used, a result MAGE cannot take.
"""

from collections.abc import Iterable, Mapping

from mage_core.agents import AgentUnavailable
from mage_core.errors import ToolFailed
from mage_core.index.excerpt import FileReader
from mage_core.runs import RunError, RunFailure


async def read_verified_texts(
    reader: FileReader,
    folder: str,
    paths: Iterable[str],
    digests: Mapping[str, str] | None,
) -> dict[str, str]:
    """Read and verify each path in `paths` against `digests`, failing closed on drift or
    unavailability (`RunFailure`)."""
    texts: dict[str, str] = {}
    for path in sorted(set(paths)):
        verified = await reader.read_verified(folder, path, digests)
        if verified.status == "ok":
            assert verified.text is not None
            texts[path] = verified.text
        elif verified.status == "source_changed":
            raise RunFailure(
                RunError(
                    "source-changed",
                    f"Frozen repository file `{path}` changed after the run froze the index.",
                )
            )
        else:
            raise RunFailure(
                RunError(
                    "source-unavailable",
                    f"Frozen repository file `{path}` is unavailable or missing its frozen digest.",
                )
            )
    return texts


def agent_unavailable(unavailable: AgentUnavailable) -> RunError:
    """The run's error when its agent cannot be used: the reason, which tells a person what to
    do."""
    return RunError("agent-unavailable", unavailable.reason)


def tool_failed(failure: ToolFailed, turn: str | None = None) -> RunError:
    """The run's error when a tool of MAGE's own failed: never the agent's, nor the model
    service's; it names the tool, the turn it failed in when it did, and the cause."""
    where = "" if turn is None else f" in the piece of work {turn}"
    return RunError(
        "tool-failed", f"{failure.tool}, a tool of MAGE's, failed{where}: {failure.cause}"
    )


def invalid(detail: str) -> RunFailure:
    return RunFailure(RunError("derive-result-invalid", detail))
