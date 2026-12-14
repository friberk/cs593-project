"""The texts and rules of the review of a piece of work (run by `mage_infra.agents.reviewing`):
the reviewer reads the accepted piece of work once, read-only, and answers with typed objections
(`Objection`); code checks each (`vetted`: its kind may make a revision, its file is the piece's,
its element is one the file declares, its quote is in a kept code file, it repeats no other) and
sets aside, with why, what fails; a call whose objections it would set aside for a citation the
reviewer can repair is answered once, from the same screening, with what would fit (`to_repair`).
What passes is given to ONE revision, which may leave an objection as it is, with a reason
(`NotActedOn`)."""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Literal, Self, cast

from mage_core.agents import TurnRequest
from mage_core.json import JsonValue
from mage_modeling.declared import declared_names, names_element
from mage_modeling.specs.holds import occurrences
from pydantic import BaseModel, Field, field_validator, model_validator

from mage_infra.agents import packet
from mage_infra.agents import record as records
from mage_infra.agents.record import Record
from mage_infra.code_graph import code_path, dotted, load_frozen_digests, verify_kept_source

REVISE_TEXT = (
    "A review of your files as MAGE accepted them found what follows, and MAGE checked each "
    "objection below against your files and the code it quotes. Correct what they show in your "
    "working folder and change nothing else, then call `submit` with your result. Where an "
    "objection is wrong, or its fix belongs to another piece of work, leave what it names as it "
    "is and give, in `declined`, its number and why, and, when the change belongs in a model "
    "file you may not write, that file as `owner`, so that MAGE keeps the objection for it; when "
    "that is so of every one, change no file. MAGE runs its exact checks on the revised "
    "files, and keeps the files it accepted before if they find a problem, or if a property, a "
    "scenario or a violated verdict is "
    "gone without a new `@code` tie, on it or on what takes its place, that cites the code that "
    "shows why."
)


REVIEW_OPENING = """\
You review ONE piece of work of a derivation, read-only, once: change no file. Below are the \
piece's message, lean pointer manifest, read-only checkout summaries, its files (or diff) and \
result as it left them, what MAGE hands you about its working folder, and last the rules of your \
review and how you answer. Judge from what is below and inspect files selectively: read model \
files in the working folder with your own tools, call `read` for kept repository files, \
`list_files` or `other_kept` for paginated manifest entries, `evidence` for code-graph evidence \
(with optional `section`), `graph_context` or `call_slice` for code-graph queries, and \
`owed_items` for pre-TLC obligations.
"""
"""The review's system text: what it is and where things are in its one message."""


REVIEW_RULES = """\
## How you review

Judge, by the rules of your review just above and nothing else, what code cannot: that the \
files and the result are true of the code. MAGE's exact checks have passed the work's files: \
never judge what they check. What the rules say never to ask for or never to hold against the \
work, and what they say MAGE writes or another piece of work owns, is never an objection. Answer \
with ONE call of `objections`: its `verdict` is `satisfied` (its `objections` empty, left out, \
or remarks only), or `needs_revision` with at least one objection in `objections` that is not a \
remark, each a criterion the work fails, with the fields below (`kind`, `file`, `element`, \
`path`, `quote`, `observed`, `proposed` and, for an omission, `requires`).

Each objection has a kind:
- `fidelity`: an element of the work's files says what the code it cites does not do;
- `omission`: something the stage's text requires is missing from the work's files; it names, \
in `requires`, the sentence that requires it, copied verbatim from the work's instructions, its \
message, the rules of your review, or what MAGE hands you about its working folder;
- `contradiction`: two elements of the work's files contradict each other;
- `remark`: anything else for a person to read, which is never acted on. Anything about the \
summary, the notes, wording, or what would be better is a `remark`, and so is a matter another \
piece of work or pass owns, something the exact checks hold, or something you could not see.

An objection you yourself find does not apply, do not write: a criterion the work meets is no \
objection, whatever words you would give it.

An objection names, in `file`, the work's file it is about (`/Bookshop.sysml`) and, in \
`element`, the element or operator in it (empty, or left out, for an omission), by its name as \
the file declares it, without its keyword (`ChargeOrder::requestCharge`, never `action \
requestCharge` nor a statement), and the code it \
rests on: in `path`, a file of the code shown to you, by its path in the repository \
(`services/billing.py`), and in `quote`, a quote of that file, copied verbatim as shown to you, \
without its line numbers. \
Only a contradiction inside the model may cite no code. MAGE checks each objection: the file is \
one the work may write, the element is in it, the quote is in the cited file, and an omission's \
`requires` is in one of those texts; an objection without one is recorded and not acted on. \
When MAGE cannot find what an objection cites, it answers your call once, taking nothing from it, \
with what would fit. Then say, in `observed`, what you observed and, in `proposed`, what you \
propose. MAGE may give the objections that pass to the work's agent once, to correct what they \
show and change nothing else, and then checks the result again; there is no second review.
"""
"""What the review reads last, after the rubric, which is read whole just before it."""


ObjectionKind = Literal["fidelity", "omission", "contradiction", "remark"]


ACTED_ON: frozenset[str] = frozenset({"fidelity", "omission", "contradiction"})
"""The kinds of objection that may make a revision; a `remark` never does."""


class Objection(BaseModel):
    kind: ObjectionKind = Field(
        description="`fidelity`, `omission`, `contradiction`, or `remark` (never acted on)."
    )
    file: str = Field(description="The work's file it is about, by its path: `/Bookshop.sysml`.")
    element: str = Field(
        default="",
        description="The element or operator in that file it is about; empty, or left out, for "
        "an omission.",
    )
    path: str = Field(
        default="",
        description="The code file it rests on, by its path in the repository "
        "(`services/billing.py`); empty, or left out, only for a contradiction inside the model.",
    )
    quote: str = Field(
        default="",
        description="Code it rests on, copied verbatim from that file as shown to you, without "
        "line numbers; empty, or left out, only for a contradiction inside the model.",
    )
    observed: str = Field(description="What you observed: what is wrong, and where.")
    proposed: str = Field(description="What you propose instead.")
    requires: str = Field(
        default="",
        description="For an omission: the sentence that requires what is missing, copied "
        "verbatim from the work's instructions, its message, the rules of your review or what "
        "MAGE hands you; empty for any other kind.",
    )

    @field_validator("element", "path", "quote", "requires", mode="before")
    @classmethod
    def _null_is_empty(cls, given: object) -> object:
        """A text that may be empty, given as null, reads as empty, as one left out does."""
        return "" if given is None else given


NEEDS_AN_OBJECTION = (
    "`needs_revision` needs at least one objection of a kind MAGE may act on (`fidelity`, "
    "`omission` or `contradiction`) saying what to revise; a review with nothing to revise, or "
    "with remarks only, is `satisfied`."
)
"""Why a review that asks for a revision and names nothing to revise is not taken."""


class TurnReview(BaseModel):
    verdict: Literal["satisfied", "needs_revision"] = Field(
        description="`satisfied` when the work meets every criterion (a review with remarks only "
        "is `satisfied`); `needs_revision` otherwise."
    )
    objections: list[Objection] = Field(
        default_factory=list[Objection],
        description="Each criterion the work fails, one objection each: at least one that is "
        "not a `remark` when `needs_revision`; empty, or left out, or remarks only, when "
        "`satisfied`.",
    )

    @field_validator("objections", mode="before")
    @classmethod
    def _null_is_none(cls, given: object) -> object:
        """Objections given as null read as none, as when they are left out."""
        return [] if given is None else given

    @model_validator(mode="after")
    def _a_revision_names_what_to_revise(self) -> Self:
        acted_on = any(objection.kind in ACTED_ON for objection in self.objections)
        if self.verdict == "needs_revision" and not acted_on:
            raise ValueError(NEEDS_AN_OBJECTION)
        return self


class NotActedOn(BaseModel):
    objection: int = Field(description="The objection's number, as the list above numbers it.")
    reason: str = Field(description="Why you leave what it names as it is.")
    owner: str = Field(
        default="",
        description="When the change it asks for belongs in a model file you may not write (a "
        "definition another piece of work owns), that file's path, as `/Bookshop.sysml`; else "
        "empty.",
    )


@dataclass(frozen=True)
class SetAside:
    """Why code will not act on an objection, in the words the record keeps (`why`), and, when
    the reviewer can repair it (`fits`), what would fit in its place."""

    why: str
    fits: str | None = None


NAMES_SHOWN = 40
"""The most names of a file an answer at the call lists: enough to find the one meant, which
come first, and few enough to read."""

TO_REPAIR = (
    "MAGE took nothing from this call of `objections`: it cannot find what these objections "
    "cite, so it could not act on them."
)
"""How the answer at the call begins, before each objection it names."""

CALL_AGAIN = (
    "Call `objections` again with every objection, these corrected and the others as they were, "
    "or make one a `remark` if it cannot be tied to the work's files. MAGE answers this once: "
    "your next call is recorded as it is."
)
"""How the answer at the call ends."""


def vetted(
    request: TurnRequest, objections: Sequence[Objection], handed: str = ""
) -> list[dict[str, JsonValue]]:
    """Each objection as the record keeps it, with its `outcome`: `open` when code may act on it,
    else `set aside: ` and why (`_set_aside`, then a repeat of one that passed, which also keeps
    that one's number as `repeats`). `handed` is the review facts the review was given."""
    return [kept for kept, _ in _screened(request, objections, handed)]


def to_repair(
    request: TurnRequest, objections: Sequence[Objection], handed: str = ""
) -> str | None:
    """The answer to the reviewer's call when the screening (`vetted`'s, the same reasons) sets
    an objection aside for a reason the reviewer can repair: each such objection by its number,
    with the reason and what would fit, then how to call again. None when there is none: a
    remark, a file the piece may not write or does not hold, and a repeat are not sent back."""
    named = [
        f"- Objection {number}: {aside.why}. {aside.fits}"
        for number, (_, aside) in enumerate(_screened(request, objections, handed), start=1)
        if aside is not None and aside.fits is not None
    ]
    if not named:
        return None
    return "\n\n".join((TO_REPAIR, "\n".join(named), CALL_AGAIN))


def _screened(
    request: TurnRequest, objections: Sequence[Objection], handed: str
) -> list[tuple[dict[str, JsonValue], SetAside | None]]:
    """Each objection as the record keeps it, with why it is set aside (None: it stands)."""
    mine = dict(packet.checkout_files(request)[0])
    criteria = _criteria(request, handed)
    digests = load_frozen_digests(request.graph_file)
    passed: dict[tuple[str, ...], int] = {}
    screened: list[tuple[dict[str, JsonValue], SetAside | None]] = []
    for number, objection in enumerate(objections, start=1):
        aside = _set_aside(request, objection, mine, criteria, digests)
        key = (
            objection.kind,
            packet.shown(objection.file, request.checkout),
            objection.element.strip(),
            code_path(objection.path, request.repository),
            " ".join(objection.quote.split()),
            " ".join(objection.requires.split()),  # two omissions differ by what they require
        )
        repeats = passed.get(key) if aside is None else None
        if repeats is not None:
            aside = SetAside(f"it repeats objection {repeats}")
        elif aside is None:
            passed[key] = number
        outcome = "open" if aside is None else f"set aside: {aside.why}"
        kept = cast(dict[str, JsonValue], objection.model_dump()) | {"outcome": outcome}
        if repeats is not None:
            kept["repeats"] = repeats
        if aside is not None and aside.why == _not_writable(
            packet.shown(objection.file, request.checkout)
        ):
            owner = owned_elsewhere(request, objection.file)
            if owner is not None:
                kept["for"] = owner
        screened.append((kept, aside))
    return screened


def _not_writable(shown: str) -> str:
    """The reason an objection to `shown` is set aside when the piece of work may not write it:
    `vetted` compares against it too, to find the file's owner."""
    return f"{shown} is not a file this piece of work may write"


def owned_elsewhere(request: TurnRequest, path: str) -> str | None:
    """`path` as the checkout shows it, when it names a model file of the checkout this turn may
    not write: another turn's, which an objection the turn cannot act on belongs to. None when
    it names no such file (empty, missing, dotted, or the turn's own)."""
    if not path.strip():
        return None
    shown = packet.shown(path, request.checkout)
    parts = PurePosixPath(shown).parts[1:]
    if not parts or ".." in parts or dotted(shown) or records.writable(request, shown):
        return None
    return shown if request.checkout.joinpath(*parts).is_file() else None


def _set_aside(
    request: TurnRequest,
    objection: Objection,
    mine: dict[str, str],
    criteria: Sequence[str],
    digests: Mapping[str, str] | None,
) -> SetAside | None:
    """Why code will not act on `objection` (None: it may): its kind is a remark; its file is not
    one the turn may write, or not one it holds; its element is not one that file declares, as
    the checks name elements (`mage_modeling.declared`: a qualified name or its last segments, an
    operator, any of them spelled with its declaration's keyword; an omission names none, but
    names in `requires` the sentence of the stage's text that requires what is missing, which
    must occur, white space collapsed, in one of `criteria`, the texts the turn and its review
    were given (`_criteria`)); or it cites no code a quote of which is in a verified frozen file
    the walk kept (a contradiction inside the model may cite none). A path is read as the review
    was told the folders (`packet.shown`, `code_graph.code_path`); a code file the walk did not
    keep is named as it was given. From the element on, the reviewer can repair the citation: what
    would fit is given with the reason (except unrepairable digest/file unavailability)."""
    if objection.kind not in ACTED_ON:
        return SetAside(f"a {objection.kind} is never acted on")
    shown = packet.shown(objection.file, request.checkout)
    if not records.writable(request, shown):
        return SetAside(_not_writable(shown))
    if shown not in mine:
        return SetAside(f"{shown} is not in this piece of work's files")
    if objection.kind == "omission":
        if not objection.requires.strip():
            why = "an omission names no sentence of the stage's text that requires what is missing"
            return SetAside(why, _A_SENTENCE)
        if not any(occurrences(objection.requires, text) for text in criteria):
            return SetAside("the sentence it names is not in the stage's text", _A_SENTENCE)
    else:
        element = objection.element.strip().strip("`")
        names = declared_names(shown, mine[shown])
        if not element:
            return SetAside(f"it names no element of {shown}", _names_fit(shown, names, ""))
        if not names_element(names, element):
            why = f"{element} is not an element of {shown}"
            return SetAside(why, _names_fit(shown, names, element))
    path, quote = code_path(objection.path, request.repository), objection.quote.strip()
    if objection.kind == "contradiction" and not path and not quote:
        return None
    if not path or not quote:
        return SetAside("it quotes no code", _A_QUOTE)
    cited = objection.path.strip()
    if path not in request.kept or dotted(path):
        return SetAside(f"{cited} is not a file the walk kept", _A_KEPT_FILE)
    checked = verify_kept_source(request.repository, request.kept, digests, path)
    if checked.status == "source_changed":
        return SetAside(f"cannot verify quote in {cited}: source_changed")
    if checked.status == "source_unavailable" or checked.text is None:
        return SetAside(f"cannot verify quote in {cited}: source_unavailable")
    if not occurrences(quote, checked.text):
        return SetAside(
            f"the quote is not in {cited}",
            f"Copy `quote` verbatim from {cited} as it is shown to you, without its line "
            "numbers (`read` shows it).",
        )
    return None


_A_SENTENCE = (
    "Copy in `requires`, verbatim, a sentence of the stage's text: of the work's instructions, "
    "its message, the rules of your review, or what MAGE hands you about its working folder."
)
_A_QUOTE = (
    "Give in `path` the code file it rests on, by its path in the repository, and in `quote` a "
    "quote of that file, copied verbatim as it is shown to you, without its line numbers."
)
_A_KEPT_FILE = (
    "Give in `path` a code file shown to you, by its path in the repository: `read` serves "
    "every file the walk kept."
)


def _names_fit(shown: str, names: frozenset[str], element: str) -> str:
    """What would fit for an element `shown` does not declare: an element named as the file
    declares it, without its keyword, and the names the file declares as the checks name them,
    those whose last segment is a word of `element` first, cut at `NAMES_SHOWN`."""
    words = set(re.findall(r"[A-Za-z_]\w*", element))
    ordered = sorted(names, key=lambda name: (name.rsplit("::", 1)[-1] not in words, name))
    listed = ", ".join(ordered[:NAMES_SHOWN])
    more = len(ordered) - NAMES_SHOWN
    if more > 0:
        listed += f", and {more} more"
    said = f"Name in `element` an element as {shown} declares it, by its name without its keyword"
    return f"{said}: {listed}." if names else f"{said}; it declares none."


def _criteria(request: TurnRequest, handed: str) -> tuple[str, ...]:
    """Where an omission's `requires` must occur: every text that states what the turn owes, as
    the turn and its review were given it: the stage's instructions, the turn's message (its own
    duties), the rubric, and the review facts MAGE hands the review (`handed`). On lavalamp-1
    (2026-11-30) five omissions quoted the rubric or the review facts word for word, and were set
    aside because code looked only in the first two."""
    return (request.instructions, request.message, request.review_rules, handed)


def line(objection: dict[str, JsonValue]) -> str:
    """An objection as `TurnResult.objections` keeps it for a person: its kind first."""
    where = f"{objection['file']} {objection['element']}".strip()
    cited = f' (code: {objection["path"]}: "{objection["quote"]}")' if objection["path"] else ""
    proposed = f" Proposed: {objection['proposed']}" if objection["proposed"] else ""
    owner = f" (for {objection['for']})" if objection.get("for") else ""
    return (
        f"{objection['kind']}: {where}: {objection['observed']}{proposed}{cited} "
        f"[{objection['outcome']}]{owner}"
    )


def still_open(objections: Sequence[Mapping[str, JsonValue]]) -> tuple[bool, ...]:
    """Whether each objection of a review is still open: its kind is one code may act on
    (`ACTED_ON`; a `remark` never is) and no revision took it up (it is open, set aside, declined
    or dropped). One set aside only because it repeats another (`repeats`) has that other's
    outcome: a repeat of a revised objection is not open."""

    def taken_up(objection: Mapping[str, JsonValue]) -> bool:
        return str(objection["outcome"]).startswith("revised")

    def is_open(objection: Mapping[str, JsonValue]) -> bool:
        if objection["kind"] not in ACTED_ON:
            return False
        repeats = objection.get("repeats")
        if isinstance(repeats, int) and 1 <= repeats <= len(objections):
            return not taken_up(objections[repeats - 1])
        return not taken_up(objection)

    return tuple(is_open(objection) for objection in objections)


def objected(objections: Sequence[Mapping[str, JsonValue]]) -> bool:
    """Whether a review has an open objection (`still_open`). The objections decide, never the
    verdict's word: the review runs the revision when it holds (on the objections code may act
    on), and the ending reads it, so a revision made always shows in the ending and in the
    result's objections."""
    return any(still_open(objections))


def said(record: Record) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The review's objections as `TurnResult.objections` keeps them for a person, each ending
    with what became of it (`[revised]` included, so a piece of work whose every objection a
    revision took up still shows that its review objected, and a remark too), after what became
    of a review that gave none (`Record.review`), and those of them still open (`still_open`).
    None of either when the review objected to nothing."""
    lines = tuple(line(o) for o in record.objections)
    opened = still_open(record.objections)
    still = tuple(line for line, open_ in zip(lines, opened, strict=True) if open_)
    return ((record.review,) if record.review else ()) + lines, still
