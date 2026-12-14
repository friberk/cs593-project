"""The rules of an import: a model never imports a package of its own with a wildcard, every
import is private, and nothing with no name stands at a file's top, outside every package. Pure:
the facts in, problems out."""

from pathlib import PurePosixPath

from mage_core.sysml import ModelFacts

from mage_modeling.problems import Problem


def import_problems(facts: ModelFacts) -> list[Problem]:
    """`import-wildcard` for a wildcard import (`::*` or `::**`) of a package that is not a
    library's; `import-not-private` for an import that is `public` or `protected`. The texts tell
    an agent to name every other part's element by its qualified name, so no name is reached
    through another package and nothing needs an import seen from outside."""
    found = [_outside(member.document, member.line, member.kind) for member in facts.top_members]
    for item in facts.imports:
        if item.wildcard and not item.library:
            found.append(
                Problem(
                    "import-wildcard",
                    item.owner,
                    f"{item.owner} imports all of {item.imported}: a package and its part share "
                    "a name, so a wildcard resolves to the wrong one. Delete the import and name "
                    "its elements by their qualified names, such as `Billing::InvoicePort`.",
                )
            )
        if item.visibility != "private":
            found.append(
                Problem(
                    "import-not-private",
                    item.owner,
                    f"{item.owner} has a {item.visibility} import of {item.imported}: write "
                    f"`private import {item.imported}"
                    f"{'::*' if item.wildcard else ''};` (every import here is private).",
                )
            )
    return found


_KIND_WORDS = {
    "import": "an import",
    "doc": "a doc",
    "comment": "a comment",
    "metadata": "a metadata usage",
}


def _outside(document: str, line: int, kind: str) -> Problem:
    """`member-outside-package`: OpenSysML names a member with no name at a file's top by its
    place there, so two files with one at the same place cannot be converted (and the tool names
    one collision a round); every such member is refused at once."""
    package = PurePosixPath(document).stem
    return Problem(
        "member-outside-package",
        f"{document}:{line}",
        f"{document} has {_KIND_WORDS[kind]} at its top, outside every package: write it inside "
        f"the file's package, `package {package} {{ … }}`, as every example does. OpenSysML "
        "cannot tell two members with no name at the tops of two files apart.",
    )
