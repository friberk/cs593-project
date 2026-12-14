"""No part definition's short name is another's with an ending MAGE names a part's specification
files with (`mtk-r1u.67`): a part `Payments` with pieces has the composition `PaymentsSystem.tla`,
so a system named `PaymentsSystem` has its own module under the same name, and the checker, which
reads a part's files with every module below it in one folder, finds two files of one name. The
rule holds whatever the parts' shape, from the system pass on, since a leaf may gain pieces and a
part with pieces may come to perform. Pure: the facts in, problems out."""

from collections.abc import Iterable

from mage_core.sysml import ModelElement, ModelFacts

from mage_modeling.kept import as_published
from mage_modeling.links import in_context
from mage_modeling.problems import Problem
from mage_modeling.specs.names import OWN, short_name

ENDINGS = ("State", "System", "Fill", OWN, f"{OWN}State", f"{OWN}Fill")
"""What MAGE puts after a part's name to name its specification's modules (`<N>State`,
`<N>System`, `<N>Fill`, and the own actions' `<N>Own` with its `State` and `Fill`)."""


def part_name_problems(facts: ModelFacts, *, published: ModelFacts | None = None) -> list[Problem]:
    """`part-name-collides` for each pair of part definitions of the system (an outside part of
    the context package has no specification) whose short names are one name and that name with
    an ending of `ENDINGS`. It is at the definition to rename, with `also` the other's file, so
    that the gate routes it as a name declared twice: the one with the ending, unless that is the
    system (its file and folder are named by it) or is as the run's last published version has
    it (`as_published`: not the turn's to change) and the other is not. A pair whose names are
    both the system's or as published is no problem of the turn's."""
    parts = _parts(facts)
    system = _system(parts)
    by_name: dict[str, list[ModelElement]] = {}
    for part in parts:
        by_name.setdefault(short_name(part.qualified_name), []).append(part)
    found: list[Problem] = []
    for name, named in sorted(by_name.items()):
        for ending in ENDINGS:
            for longer in by_name.get(f"{name}{ending}", ()):
                for shorter in named:
                    found.extend(_problem(longer, shorter, ending, system, facts, published))
    return found


def _parts(facts: ModelFacts) -> list[ModelElement]:
    systems = frozenset(
        e.qualified_name.split("::", 1)[0] for e in facts.elements if "/" not in e.document
    )
    return [e for e in facts.elements if e.kind == "part def" and not in_context(e, systems)]


def _system(parts: Iterable[ModelElement]) -> str | None:
    """The system's definition: `<S>::<S>`, declared in the model's file at its top."""
    for part in parts:
        top, _, rest = part.qualified_name.partition("::")
        if "/" not in part.document and rest == top:
            return part.qualified_name
    return None


def _problem(
    longer: ModelElement,
    shorter: ModelElement,
    ending: str,
    system: str | None,
    facts: ModelFacts,
    published: ModelFacts | None,
) -> list[Problem]:
    changeable = [
        e
        for e in (longer, shorter)
        if e.qualified_name != system and not as_published(published, facts, e.qualified_name)
    ]
    if not changeable:
        return []
    rename = changeable[0]
    other = shorter if rename is longer else longer
    stays = (
        " (the system's name stays, since its file and folder are named by it)"
        if other.qualified_name == system
        else ""
    )
    return [
        Problem(
            "part-name-collides",
            rename.qualified_name,
            f"`{short_name(longer.qualified_name)}` is `{short_name(shorter.qualified_name)}` "
            f"with `{ending}` after it, and MAGE names the files of a part's specification with "
            "that ending, so the two parts' files would share a name: give "
            f"`{short_name(rename.qualified_name)}` another name{stays}, and update its "
            "references.",
            also=other.document,
        )
    ]
