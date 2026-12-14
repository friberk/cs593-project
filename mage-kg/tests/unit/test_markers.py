"""The root conftest derives markers from the rootdir-relative test path."""

import tomllib
from pathlib import Path

import pytest

pytest_plugins = ["pytester"]

_REPO_ROOT = Path(__file__).parents[2]
_ROOT_CONFTEST = _REPO_ROOT / "conftest.py"
_TEST_BODY = """
def test_markers(request):
    names = {{m.name for m in request.node.iter_markers()}}
    assert names & {{"unit", "integration", "e2e"}} == {expected!r}
"""


def _collect(
    pytester: pytest.Pytester, relative: str, expected: set[str], base: str = ""
) -> pytest.RunResult:
    project = pytester.path / base if base else pytester.path
    project.mkdir(parents=True, exist_ok=True)
    (project / "conftest.py").write_text(_ROOT_CONFTEST.read_text())
    (project / "pytest.ini").write_text("[pytest]\nmarkers =\n    unit\n    integration\n    e2e\n")
    target = project / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(_TEST_BODY.format(expected=expected))
    return pytester.runpytest_subprocess(
        "--rootdir", str(project), "-p", "no:cacheprovider", str(project)
    )


def _run(pytester: pytest.Pytester, relative: str, expected: set[str], base: str = "") -> None:
    _collect(pytester, relative, expected, base).assert_outcomes(passed=1, warnings=0)


def _assert_usage_error(result: pytest.RunResult, *needles: str) -> None:
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    output = result.stderr.str()
    for needle in needles:
        assert needle in output


@pytest.mark.parametrize("segment", ["unit", "integration", "e2e"])
def test_marker_applied_from_tests_segment(pytester: pytest.Pytester, segment: str) -> None:
    _run(pytester, f"pkg/tests/{segment}/test_x.py", {segment})


@pytest.mark.parametrize("segment", ["units", "unitx", "integrations"])
def test_lookalike_segment_is_a_usage_error(pytester: pytest.Pytester, segment: str) -> None:
    relative = f"pkg/tests/{segment}/test_x.py"
    _assert_usage_error(_collect(pytester, relative, set()), relative)


@pytest.mark.parametrize("relative", ["pkg/unit/test_x.py", "pkg/tests/helpers/unit/test_x.py"])
def test_segment_not_directly_under_tests_is_a_usage_error(
    pytester: pytest.Pytester, relative: str
) -> None:
    _assert_usage_error(_collect(pytester, relative, set()), relative)


def test_unmarked_test_file_is_a_usage_error(pytester: pytest.Pytester) -> None:
    relative = "apps/x/tests/test_y.py"
    _assert_usage_error(
        _collect(pytester, relative, set()), relative, "tests/unit/", "tests/integration/"
    )


def test_outer_directories_above_rootdir_are_ignored(pytester: pytest.Pytester) -> None:
    _run(pytester, "pkg/tests/integration/test_x.py", {"integration"}, base="tests/unit/proj")


def test_outside_rootdir_is_a_usage_error(pytester: pytest.Pytester) -> None:
    (pytester.path / "conftest.py").write_text(_ROOT_CONFTEST.read_text())
    root = pytester.mkdir("root")
    outside = pytester.mkdir("outside")
    (outside / "test_x.py").write_text("def test_x(): pass\n")
    result = pytester.runpytest_subprocess(
        "--rootdir", str(root), "--confcutdir", str(pytester.path), str(outside)
    )
    _assert_usage_error(result, "test_x.py", "outside")


def test_a_warning_fails_the_test(pytester: pytest.Pytester) -> None:
    pyproject = tomllib.loads((_REPO_ROOT / "pyproject.toml").read_text())
    filters = pyproject["tool"]["pytest"]["ini_options"].get("filterwarnings", [])
    ini = "[pytest]\nfilterwarnings =\n" + "".join(f"    {f}\n" for f in filters)
    (pytester.path / "pytest.ini").write_text(ini)
    pytester.makepyfile(
        "import warnings\n\ndef test_warns():\n    warnings.warn('boom', UserWarning)\n"
    )
    pytester.runpytest_subprocess("-p", "no:cacheprovider").assert_outcomes(failed=1)
