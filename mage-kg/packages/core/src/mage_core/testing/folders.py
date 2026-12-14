"""Test support for the `RepositoryFolders` port: an in-memory fake and the contract every adapter
meets.

Each adapter's tests subclass `RepositoryFoldersContract` as `Test<Adapter>Contract` and override
`folders`, `seed` (puts something in a repository's folder) and `holds` (whether anything of a
repository's folder is left).
"""

from collections.abc import Callable
from dataclasses import dataclass, field

import pytest

from mage_core.repositories import RepositoryFolders, RepositoryId

type Seed = Callable[[RepositoryId], None]
type Holds = Callable[[RepositoryId], bool]


@dataclass
class FakeRepositoryFolders:
    """A `RepositoryFolders` over a set of the repositories that hold a folder (`seed` adds one)."""

    held: set[RepositoryId] = field(default_factory=set[RepositoryId])
    removed: list[RepositoryId] = field(default_factory=list[RepositoryId])
    """Every repository `remove` was asked for, in order."""

    def seed(self, repository_id: RepositoryId) -> None:
        self.held.add(repository_id)

    def holds(self, repository_id: RepositoryId) -> bool:
        return repository_id in self.held

    async def remove(self, repository_id: RepositoryId) -> None:
        self.removed.append(repository_id)
        self.held.discard(repository_id)


class RepositoryFoldersContract:
    """Behaviour every `RepositoryFolders` must show."""

    @pytest.fixture
    def folders(self) -> RepositoryFolders:
        raise NotImplementedError

    @pytest.fixture
    def seed(self) -> Seed:
        raise NotImplementedError

    @pytest.fixture
    def holds(self) -> Holds:
        raise NotImplementedError

    async def test_remove_takes_everything_of_the_repository(
        self, folders: RepositoryFolders, seed: Seed, holds: Holds
    ) -> None:
        seed("r1")

        await folders.remove("r1")

        assert not holds("r1")

    async def test_remove_leaves_another_repository_alone(
        self, folders: RepositoryFolders, seed: Seed, holds: Holds
    ) -> None:
        seed("r1")
        seed("r2")

        await folders.remove("r1")

        assert holds("r2")

    async def test_remove_of_a_repository_with_no_folder_is_quiet(
        self, folders: RepositoryFolders, holds: Holds
    ) -> None:
        await folders.remove("r1")

        assert not holds("r1")
