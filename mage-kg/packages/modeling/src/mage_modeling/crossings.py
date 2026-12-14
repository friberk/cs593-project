"""The crossings of a part's boundary that the model must answer, one `@Mage::Crossing` each or a
reference, as the exact checks are given them. No IO.

A crossing (`mage_core.runfiles.Crossing`) is the code graph's relations between a part's own code
and one other side, in one direction: "out" when the part uses the other, "in" when the other uses
the part. It is answered, in this order, by a reference from a declaration of the part to one of
the other side ("out") or the other way ("in"); by MAGE itself, for an "in" crossing of `inherits`
alone, and for an "out" one of `inherits` alone whose inside ends all lie in one piece that has an
agent of its own (it is that piece's to answer); or by a statement the part writes in its own
definition, through a port of the part or with a reason why nothing passes.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from mage_core.runfiles import MAX_EXAMPLES, Crossing
from mage_core.sysml import CrossingAnswer, ModelFacts

from mage_modeling.evidence import (
    NO_PART,
    READ_FIRST,
    crossing_examples,
    crossing_head,
    in_boundary_order,
    record_cap,
    render_boundary,
)
from mage_modeling.problems import Problem
from mage_modeling.ties import counts_text, example_text

_SUFFIX = ".sysml"

AnswerKind = Literal["reference", "port", "reason", "inherited", "deferred"]


@dataclass(frozen=True)
class PartCrossings:
    part: str  # the part's definition, "Payments::Payments"
    path: str  # its path, "Bookshop/Payments"
    crossings: tuple[Crossing, ...]
    # what crosses its boundary, as `_boundary_text` folds it, test files left out
    own_agent: Mapping[str, frozenset[str]]
    # its pieces with files of their own, each with its code files (test files left out)


def _direction(crossing: Crossing) -> str:
    return "out" if crossing.outward else "in"


class _Model:
    """What the rules read of the model's facts, looked up once."""

    def __init__(self, facts: ModelFacts) -> None:
        self.facts = facts
        self.kinds = {e.qualified_name: e.kind for e in facts.elements}
        self.documents = {e.qualified_name: e.document for e in facts.elements}
        self.packages = {
            e.qualified_name: e.document
            for e in facts.elements
            if e.kind == "package" and "::" not in e.qualified_name
        }
        self.typings = {p.port: p.definition for p in facts.ports}

    def belongs(self, side: str, declaration: str) -> bool:
        """Whether a declaration is the side's: for a side with a file of its own
        (`Pkg::Pkg` in `<...>/Pkg.sysml`), every declaration of a package declared in that file or
        in a file under its folder; for any other (a piece in place), its definition and what is
        below it. Nothing is code in no part's."""
        if side == NO_PART:
            return False
        package, _, name = side.partition("::")
        document = self.documents.get(side)
        own_file = (
            package == name
            and document is not None
            and document.removesuffix(_SUFFIX).rsplit("/", 1)[-1] == name
        )
        if not own_file:
            return declaration == side or declaration.startswith(f"{side}::")
        assert document is not None
        folder = f"{document.removesuffix(_SUFFIX)}/"
        first = declaration.split("::", 1)[0]
        held = self.packages.get(first)
        return held is not None and (held == document or held.startswith(folder))

    def typing(self, port: str) -> str | None:
        """The port definition that types a port usage: its `PortTyping`, else its reference to a
        port definition; None when neither says."""
        if port in self.typings:
            return self.typings[port]
        typed = sorted(
            other
            for one, other in self.facts.references
            if one == port and self.kinds.get(other) == "port def"
        )
        return typed[0] if typed else None

    def definition_fault(self, part: str, other: str, inward: bool, definition: str) -> str | None:
        """Why a port definition cannot type a port of a crossing's answer, or None when it can:
        it is a port definition, the part's own for an "in" crossing and the other side's for an
        "out" one."""
        if self.kinds.get(definition) != "port def":
            return f"{definition} names no port definition"
        owner = part if inward else other
        if not self.belongs(owner, definition):
            way, whose = ("in", "your part's own") if inward else ("out", f"{other}'s")
            return (
                f"{definition} is no port definition of {owner}: a port of an {way} crossing is "
                f"typed by a port definition of {whose}"
            )
        return None


def port_definition_fault(facts: ModelFacts, part: str, statement: CrossingAnswer) -> str | None:
    """Why the `definition` of a statement of `part` cannot type the port it names (see
    `_Model.definition_fault`), or None when it can."""
    return _Model(facts).definition_fault(
        part,
        statement.other.strip(),
        statement.direction.strip() == "in",
        statement.definition.strip(),
    )


def _names(statement: CrossingAnswer, crossing: Crossing) -> bool:
    return statement.other.strip() == crossing.other and statement.direction.strip() == _direction(
        crossing
    )


def _by_statement(
    model: _Model, part: PartCrossings, crossing: Crossing, statement: CrossingAnswer
) -> tuple[tuple[AnswerKind, str] | None, str | None]:
    """What a statement of the part naming the crossing answers, or why it answers nothing."""
    port, definition = statement.port.strip(), statement.definition.strip()
    reason = statement.reason.strip()
    inward = not crossing.outward
    if not port:
        if reason:
            return ("reason", reason), None
        return None, "the statement states neither a port nor a reason"
    usage = f"{part.part}::{port}"
    if model.kinds.get(usage) == "port":
        typed = model.typing(usage)
        if inward and (typed is None or not model.belongs(part.part, typed)):
            by = "no port definition" if typed is None else typed
            return None, (
                f"its port {port} is typed by {by}: an offered port is typed by a port "
                "definition of your part's own"
            )
        return ("port", f"the port {port}" + (f" ({typed})" if typed else "")), None
    if not definition:
        return None, (
            f"{part.part} has no port {port}, and the statement names no `definition` for MAGE "
            "to write it from"
        )
    fault = model.definition_fault(part.part, crossing.other, inward, definition)
    if fault is not None:
        return None, fault
    return ("port", f"the port {port} ({definition}), to be written by MAGE"), None


def _judge(
    model: _Model, part: PartCrossings, crossing: Crossing
) -> tuple[tuple[AnswerKind, str] | None, list[str]]:
    """The crossing's answer, or None with why each of the part's statements for it fails."""
    if crossing.other != NO_PART:
        for one, other in model.facts.references:
            inside, outside = (one, other) if crossing.outward else (other, one)
            if model.belongs(part.part, inside) and model.belongs(crossing.other, outside):
                return ("reference", f"the reference {one} -> {other}"), []
        inherits = all(kind == "inherits" for kind, _ in crossing.counts)
        if inherits and not crossing.outward:
            return (
                "inherited",
                f"every relation is an inherits: {crossing.other} builds on your part's code",
            ), []
        if inherits and crossing.inside_files:
            for piece, files in sorted(part.own_agent.items()):
                if set(crossing.inside_files) <= files:
                    return (
                        "deferred",
                        f"deferred to the piece {piece}, whose files hold every end inside your "
                        "part",
                    ), []
    failures: list[str] = []
    for statement in model.facts.crossing_answers:
        if statement.owner != part.part or not _names(statement, crossing):
            continue
        found, failure = _by_statement(model, part, crossing, statement)
        if found is not None:
            return found, []
        if failure is not None:
            failures.append(failure)
    return None, failures


def answer(
    facts: ModelFacts, part: PartCrossings, crossing: Crossing
) -> tuple[AnswerKind, str] | None:
    """What answers one crossing of the part's boundary, and a text that says so; None when
    nothing does."""
    return _judge(_Model(facts), part, crossing)[0]


def _head(part: str, crossing: Crossing) -> str:
    if crossing.outward:
        return f"{part} uses {crossing.other}"
    if crossing.other == NO_PART:
        return f"{NO_PART.capitalize()} uses {part}"
    return f"{crossing.other} uses {part}"


def _statement(crossing: Crossing, *attributes: str) -> str:
    named = f'other = "{crossing.other}"; direction = "{_direction(crossing)}"'
    return f"@Mage::Crossing {{ {named}; {'; '.join(attributes)}; }}"


def _port_statement(crossing: Crossing) -> str:
    """The statement that answers a crossing by a port: the port that carries it and, but for an
    "out" crossing into code in no part (no port definition is its), the definition that types
    it."""
    if crossing.outward and crossing.other == NO_PART:
        return _statement(crossing, 'through = "..."')
    return _statement(crossing, 'through = "..."', 'definition = "..."')


def _reason_statement(crossing: Crossing) -> str:
    return _statement(crossing, 'reason = "..."')


def _unanswered(part: str, crossing: Crossing, failures: Sequence[str]) -> Problem:
    example = next((example_text(e) for e in crossing.examples), None)
    for_example = f", for example {example}" if example else ""
    tried = "".join(f" A statement for it answers nothing: {why}." for why in failures)
    by_reference = (
        f"type a port of {part} by a port definition of {crossing.other}, or "
        if crossing.outward and crossing.other != NO_PART
        else ""
    )
    through = f"the port of {part} that carries it, in {part}"
    if not (crossing.outward and crossing.other == NO_PART):
        through += f" (MAGE writes the port from `definition` when {part} does not have it yet)"
    return Problem(
        "crossing-unanswered",
        part,
        f"The code graph says {_head(part, crossing)} by {counts_text(crossing.counts)}"
        f"{for_example}, and the model does not answer it.{tried} Answer it: "
        f"{by_reference}state {through}: {_port_statement(crossing)}; or state why nothing "
        f"passes: {_reason_statement(crossing)}",
        witness_key=("crossing", part, crossing.other, _direction(crossing)),
    )


def _unneeded(part: PartCrossings, statement: CrossingAnswer) -> Problem:
    other, direction = statement.other.strip(), statement.direction.strip()
    return Problem(
        "statement-unneeded",
        part.part,
        f'The statement @Mage::Crossing {{ other = "{other}"; direction = "{direction}"; ... }} '
        f"in {part.part} names no crossing the code graph has of its boundary (a direction is "
        '"out" where your part uses the other, "in" where the other uses it), so it says '
        "something untrue. Remove the statement.",
    )


def crossing_problems(facts: ModelFacts, parts: Iterable[PartCrossings]) -> list[Problem]:
    """For each part: `crossing-unanswered` for each crossing nothing answers, and
    `statement-unneeded` for each statement of the part that names no crossing of it."""
    model = _Model(facts)
    found: list[Problem] = []
    for part in parts:
        for crossing in part.crossings:
            answered, failures = _judge(model, part, crossing)
            if answered is None:
                found.append(_unanswered(part.part, crossing, failures))
        for statement in facts.crossing_answers:
            if statement.owner == part.part and not any(
                _names(statement, crossing) for crossing in part.crossings
            ):
                found.append(_unneeded(part, statement))
    return found


# The crossings as the evidence words them: each with its answer, or what would answer it.

MAX_USED = 10
_BY_MAGE = {"inherited", "deferred"}  # the kinds MAGE answers itself: nothing is owed for them


def _answered_by(kind: AnswerKind, text: str) -> str:
    match kind:
        case "reference" | "port":
            return f"answered by {text}"
        case "reason":
            return f'answered by your stated reason: "{text}"'
        case "inherited" | "deferred":
            return f"answered by MAGE itself, nothing is owed: {text}"


def _used_line(crossing: Crossing, *, caps: dict[str, int] | None = None) -> str | None:
    if not crossing.used:
        return None
    shown = ", ".join(
        f"{label} ({kind}, {file})" if kind else f"{label} ({file})"
        for file, label, kind in crossing.used[:MAX_USED]
    )
    left = len(crossing.used) - MAX_USED
    if left > 0:
        record_cap(caps, "MAX_USED")
    return f"  - what it uses: {shown}" + (f" and {left} more" if left > 0 else "")


def _piece_line(part: PartCrossings, crossing: Crossing) -> str | None:
    """Where every inside end of the crossing lies in one piece with an agent of its own."""
    held = set(crossing.inside_files)
    for piece, files in sorted(part.own_agent.items()):
        if held and held <= files:
            return (
                f"  - its code lies in your piece `{piece}`, which has an agent of its own: the "
                "port on your part def is yours to write now, and its `bind` comes in your "
                "connecting work"
            )
    return None


def _read_first(crossing: Crossing) -> str:
    files = dict.fromkeys(
        file for e in crossing.examples for file in (e.source_file, e.target_file)
    )
    return f"  - {READ_FIRST} " + ", ".join(f"`{file}`" for file in files)


def render_crossings(
    facts: ModelFacts, part: PartCrossings, *, caps: dict[str, int] | None = None
) -> str:
    """What crosses the part's boundary, as `evidence.render_boundary` words it, and for each
    crossing how the model answers it now ("answered by ...") or the statements that would
    ("not answered: ..."), the symbols of the other side it uses, where its code lies when that
    is one piece with an agent of its own, and, for one answered by a reason, the files to read
    before accepting it. With no crossing: the boundary's text for none."""
    if not part.crossings:
        return render_boundary(())
    model = _Model(facts)
    lines = [
        "Test files are left out: every relation here is between code files that are no tests."
    ]
    for crossing in in_boundary_order(part.crossings):
        found, _ = _judge(model, part, crossing)
        if found is None:
            ending = f"not answered: {_port_statement(crossing)}, or {_reason_statement(crossing)}"
        else:
            ending = _answered_by(*found)
        lines.append(f"{crossing_head(crossing)}; {ending}")
        lines.extend(crossing_examples(crossing))
        if len(crossing.examples) >= MAX_EXAMPLES and sum(
            count for _, count in crossing.counts
        ) > len(crossing.examples):
            record_cap(caps, "MAX_EXAMPLES")
        if used := _used_line(crossing, caps=caps):
            lines.append(used)
        if (found is None or found[0] not in _BY_MAGE) and (piece := _piece_line(part, crossing)):
            lines.append(piece)
        if found is not None and found[0] == "reason":
            lines.append(_read_first(crossing))
    return "\n".join(lines)
