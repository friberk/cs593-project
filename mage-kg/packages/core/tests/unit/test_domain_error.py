import pickle
from dataclasses import dataclass

import pytest
from mage_core.errors import DomainError
from mage_core.repositories import RepositoryAlreadyAdded
from mage_core.usecases.codemap import NodeNotFound


@dataclass(eq=False)
class _Sample(DomainError):
    path: str
    detail: str


def test_a_domain_error_carries_its_fields() -> None:
    error = _Sample("/a", "boom")

    assert (error.path, error.detail) == ("/a", "boom")


def test_a_domain_error_prints_its_name_and_fields() -> None:
    assert str(_Sample("/a", "boom")) == "_Sample(path='/a', detail='boom')"


def test_a_domain_error_survives_pickling_with_every_field() -> None:
    restored = pickle.loads(pickle.dumps(_Sample("/a", "boom")))

    assert isinstance(restored, _Sample)
    assert (restored.path, restored.detail) == ("/a", "boom")


@pytest.mark.parametrize(
    "error",
    [
        _Sample(path="/a", detail="boom"),
        _Sample("/a", detail="boom"),
        NodeNotFound(repository_id="repo_a", node_id="a.py", reason="unknown"),
        RepositoryAlreadyAdded("repo_a", path="/p"),
        NodeNotFound(reason="no-source", node_id="b.py", repository_id="repo_b"),
    ],
    ids=["all-keywords", "mixed", "node-not-found", "already-added", "reordered-keywords"],
)
def test_a_domain_error_built_with_keywords_survives_pickling(error: DomainError) -> None:
    restored = pickle.loads(pickle.dumps(error))

    assert type(restored) is type(error)
    assert vars(restored) == vars(error)
