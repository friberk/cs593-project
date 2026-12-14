"""What an element is linked to, as the exact checks hold it: where a realization may lie.

A realization says which code an element sums up. It belongs on a definition alone (never on a
usage, a package or any other element); a test file belongs to a verification case alone; and
what is outside the system has no code in it.
Pure: no IO.
"""

from collections.abc import Collection

from mage_core.sysml import ModelElement, ModelFacts

from mage_modeling.patterns import PatternError, matched
from mage_modeling.problems import Problem

_CONTEXT = "Context"


def in_context(element: ModelElement, systems: frozenset[str]) -> bool:
    top = element.qualified_name.split("::", 1)[0]
    return top.endswith(_CONTEXT) and top.removesuffix(_CONTEXT) in systems


def _is_definition(element: ModelElement) -> bool:
    """Whether a realization may lie on it. An element the reader could not name a kind for
    (`other`) is not known to be a definition, so it may not."""
    return element.kind.endswith(" def")


def _kind_word(element: ModelElement) -> str:
    return "element" if element.kind == "other" else element.kind


def link_problems(
    facts: ModelFacts, kept: Collection[str], tests: Collection[str]
) -> list[Problem]:
    """The problems of where the model's realizations lie: on anything but a definition, on test
    files outside a verification case, and on the services outside the system (the
    `<System>Context` package's)."""
    packages = frozenset(e.qualified_name for e in facts.elements if e.kind == "package")
    found: list[Problem] = []
    for element in facts.elements:
        if not element.realizations:
            continue
        name = element.qualified_name
        if not _is_definition(element):
            found.append(
                Problem(
                    "realization-on-usage",
                    name,
                    f"The {_kind_word(element)} {name} has a realization: a realization belongs "
                    "on a definition alone. Move it to the definition that types it, or whose "
                    "code it names.",
                )
            )
        elif in_context(element, packages):
            found.append(
                Problem(
                    "realization-outside",
                    name,
                    f"{name} lies outside the system, and its code is not in this repository: "
                    "remove its realization.",
                )
            )
        if element.kind != "verification def":
            tested = _test_realized(element.realizations, kept, tests)
            if tested:
                found.append(
                    Problem(
                        "test-realized",
                        name,
                        f"{name} realizes only test files ({tested}): remove the realization; a "
                        "later pass gives each test file a verification case.",
                    )
                )
    return found


def _test_realized(patterns: tuple[str, ...], kept: Collection[str], tests: Collection[str]) -> str:
    """The first pattern whose matches are all test files, or an empty string."""
    for pattern in patterns:
        try:
            files = matched(pattern, kept)
        except PatternError:
            continue
        if files and files <= frozenset(tests):
            return pattern
    return ""
