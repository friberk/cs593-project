"""The requirements turn's scaffold: a requirement quoted from a test file is verified by the
case that realizes that test."""

from collections.abc import Collection

from mage_core.sysml import AddVerify, ModelEdit

from mage_modeling.patterns import PatternError, matched
from mage_modeling.recipe import ScaffoldInput


def _realizes(patterns: Collection[str], test: str) -> bool:
    for pattern in patterns:
        try:
            if matched(pattern, [test]):
                return True
        except PatternError:  # `pattern-invalid` reports it
            continue
    return False


def quoted_verifies(given: ScaffoldInput) -> tuple[ModelEdit, ...]:
    """A `verify` of the requirement's usage in each verification case that realizes the test
    file the requirement is quoted from, where no realizing case verifies it yet (the rule of
    `verify-missing`). A requirement with one source that is a kept test file is quoted from a
    test; one with no usage, or with several, gets none (which usage is not decided), and
    neither does a test that no case realizes."""
    facts = given.facts
    usages: dict[str, list[str]] = {}
    for usage, definition in facts.references:
        if any(e.qualified_name == usage and e.kind == "requirement" for e in facts.elements):
            usages.setdefault(definition, []).append(usage)
    realized = {e.qualified_name: e.realizations for e in facts.elements}
    cases = sorted(
        (case for case in facts.cases if case.kind == "verification"),
        key=lambda case: case.qualified_name,
    )
    edits: list[ModelEdit] = []
    for element in facts.elements:
        if element.kind != "requirement def" or len(element.sources) != 1:
            continue
        test = element.sources[0].path.strip()
        if test not in given.tests or len(usages.get(element.qualified_name, ())) != 1:
            continue
        realizing = [c for c in cases if _realizes(realized.get(c.qualified_name, ()), test)]
        if any(element.qualified_name in case.verifies for case in realizing):
            continue
        usage = usages[element.qualified_name][0]
        edits.extend(AddVerify(case.document, case.qualified_name, usage) for case in realizing)
    return tuple(edits)
