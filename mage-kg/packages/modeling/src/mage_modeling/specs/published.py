"""What the verdicts pass wrote into a published model, read back from the model's own text (no
fact of `ModelFacts` reads a `@Mage::Verdict`): the verdicts, and the parts the model states not
specified. The writer is `mage_modeling.stages.verdicts`. No IO."""

import json
import posixpath
import re
from collections.abc import Iterable, Mapping

from mage_core.specs import SpecFile, TraceStep
from mage_core.sysml import ModelFacts, SysmlDocument

from mage_modeling.specs.configs import config_kind
from mage_modeling.specs.verdicts import Verdict

_STRING = r'"((?:[^"\\]|\\.)*)"'
_CASE = re.compile(r"verification def (\w+)\b")
_SUBJECT = re.compile(r"\bsubject\s+\w+\s*:\s*([\w:]+)\s*;")
_MODULE = re.compile(rf"\bmodule = {_STRING}")
_VERDICT = re.compile(
    r"@Mage::Verdict about (\w+) \{\s*"
    rf"config = {_STRING};\s*result = {_STRING};\s*property = {_STRING};\s*"
    rf"states = (\d+);\s*trace = {_STRING};\s*assumptions = {_STRING};"
    r"(?:\s*deadline = ([\d.]+);)?\s*\}"
)


def published_verdicts(
    documents: Iterable[SysmlDocument], files: Iterable[SpecFile]
) -> tuple[Verdict, ...]:
    """The verdicts the verdicts pass wrote into the model, read back from its `@Mage::Verdict`
    statements: each with the part its case has as subject, its module, the scenario its
    configuration stands for with that scenario's assumption, and, for a violated one, the
    counterexample the statement's `trace` names in `files`."""
    by_path = {file.path: file.text for file in files}
    found: list[Verdict] = []
    for document in documents:
        text = document.text
        cases = _cases(text)
        for match in _VERDICT.finditer(text):
            case, config, result, prop, states, trace, assumptions, deadline = match.groups()
            part, module = cases.get(case, ("", case.removesuffix("Specification")))
            stem = posixpath.basename(_unescaped(config)).removesuffix(".cfg")
            _, scenario = config_kind(module, stem)
            said = _unescaped(assumptions)
            found.append(
                Verdict(
                    part,
                    module,
                    stem,
                    scenario,
                    (said,) if said else (),
                    _unescaped(prop),
                    "holds"
                    if result == "holds"
                    else "violated"
                    if result == "violated"
                    else "unchecked",
                    int(states),
                    _counterexample(by_path, _unescaped(trace)),
                    None if deadline is None else float(deadline),
                )
            )
    return tuple(found)


def not_specified_parts(facts: ModelFacts) -> tuple[tuple[str, str], ...]:
    """Each part the published model states not specified, with the reason: the
    `@Mage::NotSpecified` statements about a part definition, which the verdicts pass writes for
    every part code does not specify and every part whose agent said `@nothing`; a statement
    about anything else (a boundary call) is no part's."""
    parts = {e.qualified_name for e in facts.elements if e.kind == "part def"}
    return tuple(
        sorted(
            {
                (name, statement.reason)
                for statement in facts.not_specified
                for name in statement.about
                if name in parts
            }
        )
    )


def _cases(text: str) -> Mapping[str, tuple[str, str]]:
    """Each `verification def` of the text with its subject's definition and its module."""
    cases: dict[str, tuple[str, str]] = {}
    starts = [(m.start(), m.group(1)) for m in _CASE.finditer(text)]
    for index, (start, name) in enumerate(starts):
        end = starts[index + 1][0] if index + 1 < len(starts) else len(text)
        subject = _SUBJECT.search(text, start, end)
        module = _MODULE.search(text, start, end)
        cases[name] = (
            subject.group(1) if subject else "",
            _unescaped(module.group(1)) if module else name.removesuffix("Specification"),
        )
    return cases


def _unescaped(text: str) -> str:
    return re.sub(r"\\(.)", r"\1", text)


def _counterexample(files: Mapping[str, str], path: str) -> tuple[TraceStep, ...]:
    if not path or path not in files:
        return ()
    return tuple(TraceStep(str(step["action"]), step["state"]) for step in json.loads(files[path]))
