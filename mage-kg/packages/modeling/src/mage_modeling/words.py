"""The words of a model's docs and names: a requirement's doc is one sentence, and nothing but a
requirement's doc says "component"; nor does a TLA+ Fill, in its names, its comments and the
sentences of its tags. Pure; `checks.exact_checks` calls `word_problems` and
`fill_word_problems`."""

import re
from collections.abc import Iterable

from mage_core.specs import SpecFile
from mage_core.sysml import ModelFacts

from mage_modeling.problems import Problem
from mage_modeling.specs.layout import FILL

_SENTENCE_END = re.compile(r"[.!?]\s")
_COMPONENT = re.compile(r"(?<![A-Za-z])components?(?![A-Za-z])", re.IGNORECASE)
_CAMEL_JOINT = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_TAG_LINE = re.compile(r"^\s*\\\*\s*@([a-z-]+)(.*)$")
_QUOTED = re.compile(r'"((?:[^"\\]|\\.)*)"')
_COPIED = frozenset({"code", "test"})
"""The tags whose quote is copied from the code: the code's words, not the agent's."""


def _says_component(text: str) -> bool:
    return _COMPONENT.search(text) is not None


def word_problems(facts: ModelFacts) -> list[Problem]:
    """`doc-not-one-sentence` for a requirement def whose doc ends a sentence before its end, and
    `word-component` for an element whose name's last segment or whose doc says "component"
    (a requirement def's doc is exempt: it may quote its source)."""
    found: list[Problem] = []
    for element in facts.elements:
        name = element.qualified_name
        doc = (element.doc or "").strip()
        if element.kind == "requirement def" and _SENTENCE_END.search(doc):
            found.append(
                Problem(
                    "doc-not-one-sentence",
                    name,
                    f"The doc of {name} has more than one sentence: a requirement's doc is the "
                    "one sentence it states, so keep the first and move the rest out.",
                )
            )
        last = _CAMEL_JOINT.sub(" ", name.rsplit("::", 1)[-1])
        in_doc = element.kind != "requirement def" and _says_component(doc)
        if _says_component(last) or in_doc:
            found.append(
                Problem(
                    "word-component",
                    name,
                    f'{name} says "component": the model\'s word is part (or piece, or '
                    "definition): say which thing it is in its own name.",
                )
            )
    return found


def fill_word_problems(files: Iterable[SpecFile]) -> list[Problem]:
    """`word-component` at each line of a Fill among `files` (the one kind of specification file
    an agent writes) that says "component" in a name, a string or a comment. Of a tag line, only
    its sentences are read: its other words name the model's and the code's elements, and the
    quote of a `@code` or `@test` tag is copied from the code. Every other file is code's."""
    found: list[Problem] = []
    for file in files:
        if not file.path.endswith(FILL):
            continue
        for n, line in enumerate(file.text.splitlines(), start=1):
            if _says_component(_CAMEL_JOINT.sub(" ", _own_words(line))):
                where = f"{file.path}:{n}"
                found.append(
                    Problem(
                        "word-component",
                        where,
                        f'{where} says "component": the model\'s word is part (or piece): say '
                        "which thing it is, in names, in comments and in the sentences of tags.",
                    )
                )
    return found


def _own_words(line: str) -> str:
    """What of a Fill's `line` its agent wrote in its own words: the sentences of a tag line
    (none for a tag whose quote is copied from the code), else the whole line."""
    tag = _TAG_LINE.match(line)
    if tag is None:
        return line
    name, rest = tag.groups()
    return "" if name in _COPIED else " ".join(_QUOTED.findall(rest))
