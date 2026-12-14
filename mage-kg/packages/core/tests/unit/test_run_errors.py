import pickle

import pytest
from mage_core.errors import DomainError
from mage_core.runs import (
    RunAlreadyActive,
    RunAlreadyExists,
    RunCancelled,
    RunError,
    RunFailure,
    RunNotCancellable,
    RunNotFound,
    RunStatus,
)


@pytest.mark.parametrize(
    "error",
    [
        RunNotFound(run_id="run_1"),
        RunAlreadyActive(repository_id="repo_a", run_id="run_1"),
        RunAlreadyExists(run_id="run_1"),
        RunNotCancellable(run_id="run_1", status=RunStatus.SUCCEEDED),
        RunCancelled(run_id="run_1"),
        RunFailure(error=RunError("no-commits", "the repository has no commits")),
    ],
    ids=lambda error: type(error).__name__,
)
def test_run_errors_are_domain_errors_that_survive_pickling(error: DomainError) -> None:
    restored = pickle.loads(pickle.dumps(error))

    assert type(restored) is type(error)
    assert vars(restored) == vars(error)
