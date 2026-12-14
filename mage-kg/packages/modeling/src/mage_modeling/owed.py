"""What a valid turn may still owe, by stage (`mtk-dq6.55`). No IO.

A turn is held to every problem of its checks through its generation and its repairs. When only
codes of its stage's set are left after them (`OWED_BY_STAGE`), its files are published, what is
left is stated open by code, and no exploring agent is started; anything else left (text that
does not read, a false tie) keeps the path of the turn's pass. A pass joins with one line here,
and a test.

Where it is stated: a specification turn in its own Fill (`specs.opened`, `@open`); any other
turn in a record of the model that code writes beside the part's file, one a turn
(`<part path>.<stage>.<before|after>.<label>.open.json`, `record_text`) and the checks read
(`stated_places`): the problems at those places, of codes the stage may leave open, are no
problems of the checks, and the findings list them (`record_obligations`).
"""

import json
from collections import Counter
from collections.abc import Iterable, Sequence

from mage_modeling.problems import Problem, ProblemCode

SPECIFICATION_OWED: frozenset[ProblemCode] = frozenset(
    {
        "spec-tie-missing",
        "spec-property-untied",
        "spec-boundary-unanswered",
        "spec-crossing-unrelated",
        "spec-step-unreached",
        "spec-test-outcome-missing",
        "spec-test-outcome-not-admitted",
        "spec-premise-unreached",
        "spec-decision-unset",
        "spec-exit-unaccounted",
        "spec-requirement-unstated",
        "spec-shared-invariant-missing",
        "spec-shared-writers-missing",
        "spec-test-outcome-unasserted",
        # a check's own cfg past its deadline while the base holds: that check's obligation
        "spec-check-unfinished",
    }
)
"""What a valid specification may still owe: a tie or a statement it has not written yet, a step
or an outcome it does not reach. Everything else of the specification's checks is its validity:
it reads, keeps what code generated, runs every cfg to its end, and ties nothing falsely."""

OWED_BY_STAGE: dict[str, frozenset[ProblemCode]] = {
    "specification": SPECIFICATION_OWED,
    # a way in no action models, an exit of one no action answers (`mtk-dq6.53`)
    "behavior": frozenset({"way-in-unmodelled", "exit-unanswered"}),
    # what a case or a requirement does not cite of what its tests observe (`mtk-dq6.54`)
    "verification": frozenset({"case-unobserved", "quote-unobserved"}),
    "requirements": frozenset({"quote-unobserved", "observation-uncited"}),
}
"""The codes each stage's turn may leave open, by the stage's name: one line a pass."""

RECORD_SUFFIX = ".open.json"


def owed_codes(stage: str, *, generates: bool = False) -> frozenset[ProblemCode]:
    """The codes a turn of `stage` may leave open; a turn that generates a specification may
    also leave the specification's open, whatever its stage is named."""
    none: frozenset[ProblemCode] = frozenset()
    return OWED_BY_STAGE.get(stage, none) | (SPECIFICATION_OWED if generates else none)


def record_path(part_path: str, turn: str) -> str:
    """Where code states open what the turn `turn` (the last segment of its name:
    `<stage>.<before|after>.<label>`) of the part at `part_path` left owed."""
    return f"{part_path}.{turn}{RECORD_SUFFIX}"


def record_text(stage: str, problems: Sequence[Problem]) -> str:
    """The record of what a turn of `stage` left owed: its stage, and each problem's code, place
    and message; the same problems give the same text."""
    owed = [{"code": p.code, "where": p.where, "message": p.message} for p in problems]
    return json.dumps({"stage": stage, "open": owed}, ensure_ascii=False, indent=1) + "\n"


def stated_places(files: Iterable[tuple[str, str]]) -> tuple[tuple[str, str], ...]:
    """The `(code, place)` of each obligation the records among `files` (path, text) state open,
    one for each statement, of a code their stage may leave open: what the checks drop. A record
    that does not read, or names a code its stage may not leave open, opens nothing of it."""
    return tuple((code, where) for code, where, _ in _stated(files))


def without_stated(
    problems: Iterable[Problem], statements: Iterable[tuple[str, str]]
) -> list[Problem]:
    """`problems` without those `statements` (`(code, place)`, one a statement) open: each
    statement opens one problem of its code at its place, the first in the problems' order, so
    that k statements open at most k there and one that appeared later is a problem again; a
    reworded message still matches (`mtk-dq6.55`)."""
    left = Counter(statements)
    kept: list[Problem] = []
    for problem in problems:
        if left[(problem.code, problem.where)] > 0:
            left[(problem.code, problem.where)] -= 1
        else:
            kept.append(problem)
    return kept


def record_obligations(files: Iterable[tuple[str, str]]) -> tuple[str, ...]:
    """Each obligation the records among `files` state open, as `<code> <where>: <message>`, in
    the order of the records' paths and then as written: what the findings list."""
    return tuple(f"{code} {where}: {message}" for code, where, message in _stated(files))


def _stated(files: Iterable[tuple[str, str]]) -> list[tuple[str, str, str]]:
    found: list[tuple[str, str, str]] = []
    for path, text in sorted(files):
        if not path.endswith(RECORD_SUFFIX):
            continue
        try:
            record = json.loads(text)
            codes: frozenset[str] = OWED_BY_STAGE.get(str(record["stage"]), frozenset())
            found += [
                (str(o["code"]), str(o["where"]), str(o["message"]))
                for o in record["open"]
                if o["code"] in codes
            ]
        except ValueError, KeyError, TypeError:
            continue
    return found
