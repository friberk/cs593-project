"""Test-file classification delegates to graphify's own path rule (`graphify.paths._is_test_path`).

An upgrade that removes or renames `_is_test_path` must fail loudly with `GraphifyPatchError`
rather than silently classifying every file as non-test.
"""

import pytest
from mage_indexing.graphify_adapter import GraphifyPatchError, is_test_path


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("tests/test_billing.py", True),
        ("spec/a_spec.rb", True),
        ("FooTest.java", True),
        ("foo_test.go", True),
        ("services/billing.py", False),
        ("contest.py", False),
    ],
)
def test_marks_test_paths_by_graphifys_path_rule(path: str, expected: bool) -> None:
    assert is_test_path(path) is expected


def test_fails_loudly_when_graphify_renames_is_test_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import graphify.paths as paths  # pyright: ignore[reportMissingTypeStubs]

    monkeypatch.delattr(paths, "_is_test_path")
    with pytest.raises(GraphifyPatchError, match="_is_test_path"):
        is_test_path("tests/test_billing.py")
