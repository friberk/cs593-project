"""What a specification turn still owes when it ends, stated open by code (`mtk-dq6.49`). No IO.

A specification turn ends with files that are valid: they read, they keep what code generated,
and every cfg runs to its end. What it still owes beyond that (a tie, an answer to a call, a step
the base run never takes, a property a requirement asks for) code states in the turn's own Fill,
one `\\* @open <code> <where> "<message>"` each (`open_statements`): such a problem is then no
problem of the checks (`stated_open`) and the findings list it (`open_obligations`). The turn is
never sent back for it, so the pass converges; the next turn of the part is shown its Fill with
the statements, and the checks hold it to every obligation again once it writes the Fill, since
the statements are code's to write and the agent's text says not to keep them.

A problem whose code is not `OPENABLE` (the specification does not read, changes what code
generated, or a cfg does not run to its end; a tie that quotes or names what is not there) is
never stated open: code states nothing while one is left, and the turn keeps the files it had
before.
"""

import posixpath
import re
from collections.abc import Iterable, Sequence

from mage_core.specs import SpecFile
from mage_core.sysml import SysmlDocument

from mage_modeling.owed import SPECIFICATION_OWED, without_stated
from mage_modeling.problems import Problem, ProblemCode, render
from mage_modeling.specs.tags import read_tags

OPENABLE: frozenset[ProblemCode] = SPECIFICATION_OWED
"""What a valid specification may still owe (`owed.SPECIFICATION_OWED`, the specification stage's
set of `owed.OWED_BY_STAGE`)."""

_NOT_KEPT = (
    "\\* The agent's specification was not kept: MAGE put back its stub or the earlier Fill,\n"
    "\\* since the agent's had a problem MAGE may not state open.\n"
)
_NOT_KEPT_LINE = re.compile(r"^\s*\\\*\s*@not-kept\b.*\n?", re.MULTILINE)
_HEADER = (
    "\\* What the work still owed when it ended, stated open by MAGE: findings of the\n"
    "\\* specification, until a later piece of work meets them.\n"
)
_OPEN_LINE = re.compile(r"^\s*\\\*\s*@open\b.*\n?", re.MULTILINE)
_END = "===="


def open_statements(
    problems: Sequence[Problem], fills: Sequence[SpecFile], *, not_kept: Sequence[str] = ()
) -> tuple[SpecFile, ...] | None:
    """`fills` (the turn's own Fills, its own module's first) with what they state open replaced
    by `problems`, each in the Fill its place names, else in the first; None when a problem is
    not `OPENABLE`, or its place cannot be written in a tag (code states nothing then). With
    `not_kept` (the problems, as lines, that kept the agent's own files from being kept: the
    fills are the stub or the earlier Fill, put back), the first Fill says so first
    (`@not-kept`, `mtk-dq6.55`)."""
    if any(p.code not in OPENABLE or not p.where or re.search(r"\s", p.where) for p in problems):
        return None
    paths = [f.path for f in fills]
    owed: dict[str, list[Problem]] = {path: [] for path in paths}
    for problem in problems:
        place = problem.where.split(":", 1)[0]
        owed[place if place in owed else paths[0]].append(problem)
    return tuple(
        _stated(fill, owed[fill.path], not_kept if index == 0 else ())
        for index, fill in enumerate(fills)
    )


def stated_open(problems: Iterable[Problem], files: Iterable[SpecFile]) -> list[Problem]:
    """`problems` without those a Fill of `files` states open: each statement opens one problem
    of its code at its place, in the problems' order (`owed.without_stated`), of a code that is
    `OPENABLE` (a statement of any other code opens nothing). Not by the message (`mtk-dq6.55`):
    one that reads another part's files may change before the pass's final checks."""
    opened = [(code, where) for code, where, _ in _opened(files) if code in OPENABLE]
    return without_stated(problems, opened)


def open_obligations(files: Iterable[SpecFile]) -> tuple[str, ...]:
    """Each obligation the Fills of `files` state open, as `<code> <where>: <message>`, in the
    order written: what the findings list."""
    return tuple(
        f"{code} {where}: {message}" for code, where, message in _opened(files) if code in OPENABLE
    )


def render_staged(
    problems: Sequence[Problem],
    *,
    pointers: Sequence[tuple[ProblemCode, str]] = (),
) -> str:
    """The problems as a specification turn is shown them, in stages: while one of them makes
    the specification invalid or unchecked (a code of the specification's, `spec-…`, that is not
    `OPENABLE`), what it owes once it is valid is held back and counted by code, so that a
    generation works from the whole of what blocks it, never from a list cut in the middle;
    otherwise every problem, as `render` gives them."""
    blocking = [p for p in problems if p.code.startswith("spec-") and p.code not in OPENABLE]
    if not blocking:
        return render(problems, pointers=pointers)
    waiting = [p for p in problems if p.code in OPENABLE]
    shown = render([p for p in problems if p.code not in OPENABLE], pointers=pointers)
    if not waiting:
        return shown
    codes = ", ".join(sorted({p.code for p in waiting}))
    return (
        f"{shown}\nMAGE holds back {len(waiting)} obligations of the specification until it is "
        f"valid ({codes}): it shows them then."
    )


def not_kept_specifications(files: Iterable[SpecFile]) -> tuple[tuple[str, str], ...]:
    """Each part whose Fill says the agent's specification was not kept, with why, as
    `(part definition, reason)`: what the findings list first. The part is the one the Fill's
    `@model <module>Fill` tag names (else the Fill's path)."""
    found: list[tuple[str, str]] = []
    for file in files:
        if not posixpath.basename(file.path).endswith("Fill.tla"):
            continue
        tags = read_tags(file.text, file.path)
        module = posixpath.basename(file.path).removesuffix(".tla")
        part = next((t.text for t in tags.model.get(module, ())), file.path)
        found += [(part, reason) for reason in tags.not_kept]
    return tuple(found)


def without_statements(text: str) -> str:
    """`text` without what code stated in it (open obligations, a specification not kept): what
    an agent writes of its Fill, since the statements are code's (a turn is held to every
    obligation until it ends)."""
    for header in (_HEADER, _NOT_KEPT):
        text = text.replace(f"\n{header}", "").replace(header, "")
    return _NOT_KEPT_LINE.sub("", _OPEN_LINE.sub("", text))


def _opened(files: Iterable[SpecFile]) -> list[tuple[str, str, str]]:
    return [
        opened
        for file in files
        if posixpath.basename(file.path).endswith("Fill.tla")
        for opened in read_tags(file.text, file.path).open
    ]


def _stated(fill: SpecFile, problems: Sequence[Problem], not_kept: Sequence[str]) -> SpecFile:
    text = without_statements(fill.text)
    if not problems and not not_kept:
        return SysmlDocument(fill.path, text)
    head, end, tail = text.rpartition(_END)
    if not end:
        head, tail = text, ""
    blocks = ""
    if not_kept:
        blocks += _NOT_KEPT + "".join(f'\\* @not-kept "{_message(r)}"\n' for r in not_kept)
    if problems:
        lines = "".join(f'\\* @open {p.code} {p.where} "{_message(p.message)}"\n' for p in problems)
        blocks += _HEADER + lines
    return SysmlDocument(fill.path, f"{head.rstrip()}\n\n{blocks}{_END}{tail}")


def _message(message: str) -> str:
    """The message as a tag's quote: one line, no quotation mark and no backslash at its end."""
    return " ".join(message.split()).replace('"', "'").rstrip("\\")
