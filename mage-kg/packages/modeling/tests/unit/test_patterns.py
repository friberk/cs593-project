import pytest
from mage_modeling.patterns import PatternError, matched

FILES = [
    "services/billing.py",
    "services/payments/api.py",
    "services/payments/gateway/client.py",
    "apps/web/src/a.tsx",
    "apps/web/src/x/b.test.tsx",
    "README.md",
]


@pytest.mark.parametrize(
    ("pattern", "expected"),
    [
        ("services/billing.py", {"services/billing.py"}),
        (
            "services/payments/**",
            {"services/payments/api.py", "services/payments/gateway/client.py"},
        ),
        ("apps/web/src/**/*.test.tsx", {"apps/web/src/x/b.test.tsx"}),
        (
            "**/*.py",
            {
                "services/billing.py",
                "services/payments/api.py",
                "services/payments/gateway/client.py",
            },
        ),
        ("Services/billing.py", set[str]()),  # case-sensitive
        ("services/missing/**", set[str]()),
    ],
)
def test_a_pattern_matches_the_files_python_says_it_matches(
    pattern: str, expected: set[str]
) -> None:
    assert matched(pattern, FILES) == expected


@pytest.mark.parametrize("pattern", ["", "/etc/passwd", "../x", "a\\b", "services/../x"])
def test_a_pattern_that_could_leave_the_repository_is_refused(pattern: str) -> None:
    with pytest.raises(PatternError):
        matched(pattern, FILES)


@pytest.mark.parametrize(
    "pattern",
    [
        "./services/billing.py",  # pathlib would silently drop the "./"
        "services/payments/",  # pathlib would silently match the bare name "payments"
        "services//billing.py",  # pathlib would silently collapse the empty part
        "services/./billing.py",
        ".",
        "/",
    ],
)
def test_a_pattern_with_a_redundant_spelling_is_refused(pattern: str) -> None:
    with pytest.raises(PatternError):
        matched(pattern, FILES)


def test_a_double_star_alone_matches_every_file() -> None:
    assert matched("**", FILES) == set(FILES)


def test_a_single_star_stays_within_one_folder() -> None:
    assert matched("*.py", FILES) == set()
    assert matched("services/*.py", FILES) == {"services/billing.py"}


def test_a_name_with_a_space_or_a_dot_is_matched_literally() -> None:
    files = ["notes/my notes.md", "notes/my-notes.md", ".env", "config/.env"]

    assert matched("notes/my notes.md", files) == {"notes/my notes.md"}
    assert matched(".env", files) == {".env"}


def test_a_star_matches_a_dot_file_as_python_does() -> None:
    # pathlib does not hide dot-files from a wildcard; the walk decides what is kept
    assert matched("*", [".env", "README.md"]) == {".env", "README.md"}


def test_a_folder_pattern_does_not_match_a_file_named_like_the_folder() -> None:
    assert matched("services/**", ["services", "services/a"]) == {"services/a"}


def test_matching_no_files_gives_nothing() -> None:
    assert matched("**", []) == frozenset()


def test_matched_returns_a_frozenset() -> None:
    assert isinstance(matched("README.md", FILES), frozenset)
