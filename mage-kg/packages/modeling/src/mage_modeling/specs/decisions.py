"""What holds the attribute a decision reads (`mtk-dq6.37`): the step before the decision sets
it in its Effect, from the code, with the code tie (`spec-decision-unset`). No IO.

Why a rule of its own: an Effect that sets nothing is refused by TLC only after a run, in words
that name `UNCHANGED agentVars` rather than the attribute (TLC 1.7.4); and one that sets a single
value is held by `spec-step-unreached` (the decision's other way is never taken), which is
enough for that. What neither says is where the value comes from: the code's condition, tied
with `@code`, or a choice where the code reads a value from outside the part."""

import re
from pathlib import PurePosixPath

from mage_core.sysml import ModelFacts

from mage_modeling.problems import Problem
from mage_modeling.specs import PartSpec
from mage_modeling.specs.layout import FILL
from mage_modeling.specs.skeleton import decision_reads
from mage_modeling.specs.tags import read_tags

_DEFINITION = re.compile(r"^([A-Za-z_]\w*)\s*(?:\([^)]*\))?\s*==")


def unset_problems(spec: PartSpec, facts: ModelFacts) -> list[Problem]:
    """`spec-decision-unset` for each attribute a decision of the part's actions reads whose
    hook (the Effect of the step before the decision) sets no value of it, or which has no
    `@code` tie, at the hook's line of the part's Fill. For a leaf's module or a part's own; the
    caller leaves a composition out."""
    fill = next(
        (f for f in spec.files if PurePosixPath(f.path).name == f"{spec.module}{FILL}"), None
    )
    if fill is None:
        return []
    tags = read_tags(fill.text, fill.path)
    bodies = _definitions(fill.text)
    found: list[Problem] = []
    for read in decision_reads(spec.part, facts):
        line, body = bodies.get(read.hook, (None, ""))
        missing: list[str] = []
        if f"{read.variable}'" not in body:
            missing.append(f"{read.hook} sets no value of it")
        if not tags.code.get(read.variable):
            missing.append(f"{read.variable} has no @code tie")
        if not missing:
            continue
        decisions = ", ".join(
            f"{d} (`{read.attribute.rsplit('::', 1)[-1]}`)" for d in read.decisions
        )
        found.append(
            Problem(
                "spec-decision-unset",
                fill.path if line is None else f"{fill.path}:{line}",
                f"{read.variable} is read by the decision {decisions}, and "
                f"{' and '.join(missing)}. Set it in {read.hook}, before UNCHANGED agentVars, "
                "from the condition the code tests there "
                f"({read.variable}' = [{read.variable} EXCEPT ![p] = <condition>]), and tie it "
                f'with \\* @code {read.variable} <file> <symbol> "<the condition in the code>"; '
                "where the code reads the value from outside the part, choose it there "
                f"(\\E v \\in BOOLEAN : {read.variable}' = [{read.variable} EXCEPT ![p] = v]), "
                "tied to the code that reads it.",
            )
        )
    return found


def _definitions(text: str) -> dict[str, tuple[int, str]]:
    """Each operator a module defines at its left margin: its line and its text, up to the next
    line at the margin."""
    found: dict[str, tuple[int, str]] = {}
    lines = text.splitlines()
    for number, line in enumerate(lines, start=1):
        match = _DEFINITION.match(line)
        if match is None:
            continue
        body = [line]
        for after in lines[number:]:
            if after and not after[0].isspace():
                break
            body.append(after)
        found.setdefault(match.group(1), (number, "\n".join(body)))
    return found
