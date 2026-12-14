"""The views of a repository's published model: which there are, and one rendered as data."""

from collections.abc import Sequence
from dataclasses import dataclass

from mage_core.errors import DomainError
from mage_core.modelstore import PublishedModel
from mage_core.repositories import RepositoryId, RepositoryNotFound
from mage_core.sysml import RenderedView, SysmlDocument
from mage_core.usecases.ports import AppPorts


@dataclass(eq=False)
class ModelNotPublished(DomainError):
    """No derivation has published a model for the repository, so it has no view to render."""

    repository_id: RepositoryId


@dataclass(frozen=True)
class ModelViewRendered:
    """A view as data, and the realization patterns of the model element each node draws, by the
    node's qualified name. A node that draws no element of the model (or one that has no
    realization) gives `()`."""

    view: RenderedView
    realizations: dict[str, tuple[str, ...]]


async def _published_documents(
    ports: AppPorts,
    repository_id: RepositoryId,
    *,
    published: PublishedModel | None = None,
    documents: Sequence[SysmlDocument] | None = None,
) -> tuple[SysmlDocument, ...] | None:
    if documents is not None:
        return tuple(documents)
    if published is not None:
        return tuple(published.documents)
    if await ports.repositories.get(repository_id) is None:
        raise RepositoryNotFound(repository_id)
    current = await ports.models.current(repository_id)
    return None if current is None else tuple(current.documents)


async def model_views(
    ports: AppPorts,
    repository_id: RepositoryId,
    *,
    published: PublishedModel | None = None,
    documents: Sequence[SysmlDocument] | None = None,
) -> tuple[str, ...] | None:
    """The qualified names of the views of the published model, sorted, or `None` before any
    derivation published one. Raises `RepositoryNotFound`."""
    resolved = await _published_documents(
        ports, repository_id, published=published, documents=documents
    )
    if resolved is None:
        return None
    facts = await ports.sysml.facts(resolved)
    return tuple(sorted(e.qualified_name for e in facts.elements if e.kind == "view"))


async def model_view(
    ports: AppPorts,
    repository_id: RepositoryId,
    name: str,
    *,
    published: PublishedModel | None = None,
    documents: Sequence[SysmlDocument] | None = None,
) -> ModelViewRendered:
    """The view `name` of the published model, rendered. Raises `RepositoryNotFound`,
    `ModelNotPublished` and `ViewNotRendered`."""
    resolved = await _published_documents(
        ports, repository_id, published=published, documents=documents
    )
    if resolved is None:
        raise ModelNotPublished(repository_id)
    view = await ports.sysml.render(resolved, name)
    facts = await ports.sysml.facts(resolved)
    patterns = {e.qualified_name: e.realizations for e in facts.elements}
    return ModelViewRendered(
        view,
        {
            node.qualified_name: patterns.get(node.qualified_name, ())
            for node in view.nodes
            if node.qualified_name is not None
        },
    )
