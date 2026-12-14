"""The trace of a repository's published model: the specifications' trace, which the computed
`verdicts` pass publishes as `<System>/Specifications.trace.json`.

The trace's types and its walks are `mage_modeling.specs.trace`, a layer above this one, so this
module reads the text and the engine parses and walks it.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from mage_core.errors import DomainError
from mage_core.modelstore import PublishedModel
from mage_core.repositories import RepositoryId, RepositoryNotFound
from mage_core.specs import SpecFile
from mage_core.usecases.ports import AppPorts
from mage_core.usecases.views import ModelNotPublished

TRACE_FILE = "Specifications.trace.json"
"""The name of the system's trace file, in the system's folder."""


@dataclass(eq=False)
class TraceNotFound(DomainError):
    """The published trace has no node `start`, so there is nothing to walk from it."""

    repository_id: RepositoryId
    start: str


async def published_trace_text(
    ports: AppPorts,
    repository_id: RepositoryId,
    *,
    published: PublishedModel | None = None,
    texts: Sequence[SpecFile] | None = None,
) -> str | None:
    """The text of the published model's trace file, or `None` when the published version has
    none (a version before the specification pass). The system's trace is the file named
    `TRACE_FILE` nearest the root: a part's own `<name>.<config>.trace.json` is no trace of the
    system. Raises `RepositoryNotFound` and `ModelNotPublished`."""
    if texts is not None:
        source_texts: Sequence[SpecFile] = texts
    elif published is not None:
        source_texts = published.texts
    else:
        if await ports.repositories.get(repository_id) is None:
            raise RepositoryNotFound(repository_id)
        current = await ports.models.current(repository_id)
        if current is None:
            raise ModelNotPublished(repository_id)
        source_texts = current.texts
    files = [
        file
        for file in source_texts
        if file.path == TRACE_FILE or file.path.endswith(f"/{TRACE_FILE}")
    ]
    if not files:
        return None
    return min(files, key=lambda file: (file.path.count("/"), file.path)).text
