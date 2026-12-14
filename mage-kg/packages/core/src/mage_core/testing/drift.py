"""Test support for the `DriftCheck` port: configurable in-memory drift responses."""

from dataclasses import dataclass, field

from mage_core.modelstore import ModelVersion
from mage_core.repositories import RepositoryId
from mage_core.usecases.ports import DriftSummary


@dataclass
class FakeDriftCheck:
    """An in-memory `DriftCheck` recording calls and returning configured `DriftSummary`."""

    drifted_parts: tuple[str, ...] = ()
    requires_full: bool = False
    by_repository: dict[RepositoryId, DriftSummary] = field(default_factory=dict)
    calls: list[tuple[RepositoryId, ModelVersion]] = field(default_factory=list)

    async def check_drift(
        self, repository_id: RepositoryId, baseline: ModelVersion
    ) -> DriftSummary:
        self.calls.append((repository_id, baseline))
        if repository_id in self.by_repository:
            return self.by_repository[repository_id]
        return DriftSummary(
            drifted_parts=self.drifted_parts,
            requires_full=self.requires_full,
        )
