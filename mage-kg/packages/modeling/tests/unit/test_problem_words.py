"""The words of what MAGE tells an agent or a person when a piece of work is sent back, refused or
failed (a problem's message, a refusal, a finding, a reason, a run's error) say "piece of work" or
"work", never "turn", "grader" or "direct": the same rule as the stage texts' (`test_stage_texts`,
`mage_infra`'s `test_texts_name_the_tools`), held over the string constants of the modules that
write them. A docstring or a comment is for a developer, a code (`turn-failed`) is a name, and a
log line or an assertion's message is no one's answer, so none of them is held."""

import ast
import re
from collections.abc import Iterator
from pathlib import Path

import mage_modeling
import pytest

INTERNAL_WORDS = re.compile(r"\b(turns?|graders?|direct)\b", re.IGNORECASE)
_CODE = re.compile(r"^[a-z][a-z0-9_-]*$")
_SOURCE = Path(mage_modeling.__file__).parent
# the modules whose strings reach an agent or a person as an answer of MAGE's
SPEAKING = (
    "gate.py",
    "kept.py",
    "crossings.py",
    "requests.py",
    "findings.py",
    "scaffolds/refused.py",
    "specs/opened.py",
    "specs/checked.py",
    "specs/verdicts.py",
    *(f"derivation/{path.name}" for path in sorted((_SOURCE / "derivation").glob("*.py"))),
)


def _spoken(tree: ast.AST) -> Iterator[ast.Constant]:
    """The string constants of `tree` that are no docstring, no code, no log line's and no
    assertion's."""
    skipped: set[int] = set()
    for node in ast.walk(tree):
        quiet = (
            (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant))
            or isinstance(node, ast.Assert)
            or (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "logger"
            )
        )
        if quiet:
            skipped.update(id(inner) for inner in ast.walk(node))
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in skipped
            and not _CODE.match(node.value)
        ):
            yield node


@pytest.mark.parametrize("module", SPEAKING)
def test_what_a_module_tells_an_agent_or_a_person_says_no_turn_grader_or_direct(
    module: str,
) -> None:
    tree = ast.parse((_SOURCE / module).read_text(encoding="utf-8"))

    said = [
        f"line {node.lineno}: {node.value!r}"
        for node in _spoken(tree)
        if isinstance(node.value, str) and INTERNAL_WORDS.search(node.value)
    ]

    assert not said, f"{module} says turn, grader or direct in:\n" + "\n".join(said)
