"""The gate: which problems of a turn's checkout send the turn back to its agent.

A problem lies in the model files `problems.places` gives it. It is the turn's when the turn may
write every one of them (its writable patterns, matched as `"/" + place`, as `problems.owned`
matches them), when it lies in no model file, or when its code is a duty of the turn wherever it
lies (`DUTIES`). A problem that lies only in the part's own files and in files of its pieces is
the pieces' to fix: the turn is sent back to name one of them in `again`, unless it does or its
result has no `again`. Any other problem lies in a file outside the part, whose own agent answers
for it, and is set aside: the final checks hold it. Pure; no IO.
"""

import itertools
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Literal

from mage_core.json import JsonValue
from mage_core.sysml import SysmlDocument

from mage_modeling.problems import Problem, ProblemCode, places, render

DUTIES: frozenset[ProblemCode] = frozenset({"way-in-uncovered"})
"""Codes that are the turn's wherever the problem lies: the requirements turn answers a way in
that no use case covers in its own file, whichever part's action the way in is."""

_SUFFIX = ".sysml"

_INTRO = (
    "Your work ended, and MAGE's exact checks found these problems in your own files. Fix each of "
    "them, then call `submit` again."
)

_FOUND = "MAGE found these in your work: fix each, then call `submit` again."


@dataclass(frozen=True)
class Split:
    """The problems of a turn's checkout, divided as the gate reads them (`split`)."""

    mine: tuple[Problem, ...]
    """The turn's own: they send it back."""
    repeats: tuple[tuple[Problem, frozenset[str], frozenset[str]], ...]
    """Each with the own files and the pieces it lies in: a name declared in both."""
    in_pieces: tuple[tuple[Problem, frozenset[str]], ...]
    """Each with the pieces whose files it lies in alone."""
    set_aside: tuple[Problem, ...]
    """Every problem that is not the turn's own, in the order the checks gave them: those in
    its pieces' files (`repeats`, `in_pieces`) and in files outside the part."""


def split(
    problems: Sequence[Problem],
    *,
    packages: Mapping[str, str],
    part_path: str,
    writable: Sequence[str],
) -> Split:
    """The problems divided by whose they are: the one reading of `verdict`, which the review is
    handed too, so that what it is told is the agent's is what sends the turn back. A problem is
    the turn's own when it lies in no model file, when the turn may write every file it lies in,
    or when its code is a `DUTY`; otherwise it lies in files of the part's pieces (`repeats` when
    it also lies in an own file, `in_pieces` otherwise) or of files outside the part, all
    `set_aside`. The arguments are `verdict`'s."""
    mine: list[Problem] = []
    repeats: list[tuple[Problem, frozenset[str], frozenset[str]]] = []
    in_pieces: list[tuple[Problem, frozenset[str]]] = []
    set_aside: list[Problem] = []
    for problem in problems:
        found = places(problem, packages)
        foreign = frozenset(place for place in found if not _writable(place, writable))
        if problem.code in DUTIES or not foreign:
            mine.append(problem)
            continue
        set_aside.append(problem)
        children = {_child_of(place, part_path) for place in foreign}
        pieces = frozenset(child for child in children if child is not None)
        if len(pieces) < len(children):
            continue  # a file outside the part: its own agent answers for it
        if own := found - foreign:
            repeats.append((problem, own, pieces))
        else:
            in_pieces.append((problem, pieces))
    return Split(tuple(mine), tuple(repeats), tuple(in_pieces), tuple(set_aside))


def verdict(
    problems: Sequence[Problem],
    *,
    packages: Mapping[str, str],
    part_path: str,
    writable: Sequence[str],
    again: frozenset[str] | None,
    pointers: Sequence[tuple[ProblemCode, str]] = (),
) -> tuple[Literal["merge", "back"], str]:
    """`merge`, or `back` with the message of one more round for the same agent.

    `problems` are the exact checks over the turn's checkout; `packages` the model's packages by
    name, each with the file that declares it (`{}` without the facts); `part_path` the part's
    path (its own file is `<part_path>.sysml`, its pieces' files lie under `<part_path>/`);
    `writable` the turn's patterns; `again` the pieces its result names, None when its result
    type has no `again`.

    The problems that lie in its pieces' files are set aside when `again` is None, or when it
    names any piece such a problem lies in: the pieces named are run again, and the turn comes
    back and is checked again after them. Otherwise the turn is sent back to name one. `again`
    is what every round of the turn has named so far (the runner carries it from round to
    round), so the message never asks to name a piece again."""
    found = split(problems, packages=packages, part_path=part_path, writable=writable)
    named = {piece for *_, pieces in found.repeats for piece in pieces} | {
        piece for _, pieces in found.in_pieces for piece in pieces
    }
    asking = again is not None and bool(named) and not again & named
    if not found.mine and not asking:
        return "merge", ""
    sections: list[str] = []
    if found.mine:
        sections.append(f"{_INTRO}\n\n{render(found.mine, pointers=pointers)}")
    if asking:
        sections.append(_ask(found.repeats, found.in_pieces))
    return "back", "\n\n".join(sections)


def result_problems(result: JsonValue, documents: Sequence[SysmlDocument]) -> tuple[str, ...]:
    """The sentences that send a turn back for its result's own words, each to follow the
    problems of the checks: its `summary` pastes two consecutive lines of a model file of the
    checkout (stripped, blank lines left out, neither a lone brace), or says "component".
    A result with no `summary` is not judged."""
    summary = result.get("summary") if isinstance(result, dict) else None
    if not isinstance(summary, str):
        return ()
    sentences: list[str] = []
    said = _lines(summary)
    for document in documents:
        written = _lines(document.text)
        if any(
            pair == tuple(said[i : i + 2]) and not _a_lone_brace(pair)
            for pair in itertools.pairwise(written)
            for i in range(len(said) - 1)
        ):
            sentences.append(
                f"Your summary holds lines of {document.path}: say in a few sentences what you "
                "did; the review opens the file."
            )
    if _COMPONENT.search(summary):
        sentences.append("Your summary says component: say part.")
    return tuple(sentences)


def refused(sentences: Sequence[str]) -> str:
    """The section of a correction message for the sentences a turn's `refusals` gave: one bullet
    for each, under one heading; `""` for none. Each sentence says what the agent changes in its
    result or its files."""
    if not sentences:
        return ""
    return f"{_FOUND}\n\n" + "\n".join(f"- {sentence}" for sentence in sentences)


_COMPONENT = re.compile(r"\bcomponents?\b", re.IGNORECASE)


def _lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


def _a_lone_brace(pair: tuple[str, str]) -> bool:
    return any(line in ("{", "}") for line in pair)


def _ask(
    repeats: Sequence[tuple[Problem, frozenset[str], frozenset[str]]],
    in_pieces: Sequence[tuple[Problem, frozenset[str]]],
) -> str:
    """What the turn is asked of the problems in its pieces' files, then those problems."""
    asks: list[str] = []
    if repeats:
        own = ", ".join(
            f"`{file}`" for file in sorted({f for _, files, _ in repeats for f in files})
        )
        pieces = sorted({piece for *_, found in repeats for piece in found})
        asks.append(
            f"A name is declared both in your own file, {own}, and in a file of your "
            f"{_pieces_named(pieces)} (the problem gives both places): remove the repeat from your "
            "own file, or name the piece that holds the other declaration in `again`."
        )
    if in_pieces:
        pieces = sorted({piece for _, found in in_pieces for piece in found})
        one = "it" if len(pieces) == 1 else "at least one of them"
        asks.append(
            f"Problems lie in the files of your {_pieces_named(pieces)}, which you do not write (a "
            f"file below a piece is that piece's): name {one} in `again`, with an instruction to "
            "fix them, so that MAGE runs that piece's agent again and then brings you back to "
            "this conversation."
        )
    shown = [problem for problem, *_ in repeats] + [problem for problem, _ in in_pieces]
    return f"{' '.join(asks)}\n\n{render(shown)}"


def _writable(place: str, patterns: Sequence[str]) -> bool:
    return any(PurePosixPath("/" + place).full_match(pattern) for pattern in patterns)


def _pieces_named(children: Sequence[str]) -> str:
    return f"piece {children[0]}" if len(children) == 1 else f"pieces {_listed(children)}"


def _child_of(file: str, part_path: str) -> str | None:
    """The direct child of the part whose subtree holds `file`, or None for a file outside the
    part or of no child: `<part>/<Child>.sysml` and everything under `<part>/<Child>/` belong to
    `Child`; any other file directly in `<part>/` (the part's own specification files,
    `specs.layout`) belongs to none."""
    inside = file.removeprefix(f"{part_path}/")
    if inside == file:
        return None
    head, nested, _ = inside.partition("/")
    if not nested and not head.endswith(_SUFFIX):
        return None
    return head.removesuffix(_SUFFIX)


def _listed(names: Sequence[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
