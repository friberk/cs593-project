"""Stages, the recipe and the check of its order (spec section 9.1b).

A derivation is data: a stage says what one kind of work needs and gives, and a recipe lists the
passes that run stages over the tree. The runner walks a recipe and never names a stage. Nothing
here does IO, and nothing here knows a model library or an agent library.
"""

import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, get_args

from mage_core.specs import SpecFile, SpecReading
from mage_core.sysml import ElementKind, ModelEdit, ModelFacts, SysmlDocument

from mage_modeling.problems import ProblemCode
from mage_modeling.specs import SpecInputs
from mage_modeling.ties import PartPairs

_POINTER_PATH = re.compile(r"^([a-z0-9-]+)/references/([a-z0-9-]+)\.md$")

EvidenceKind = Literal[
    "folders",
    "shape",
    "boundary",
    "pieces",
    "tests",
    "observations",
    "ways in",
    "documents",
    "specification",
    "exits",
    "owed exits",
]

ReadKind = Literal["documents", "tests", "own tests"]
"""What a turn's texts tell its agent to read beyond its part's code (`Turn.reads`): the documents
the evidence lists, every test file, or the part's own test files."""

_LISTED_BY: dict[EvidenceKind, tuple[ReadKind, ...]] = {
    "documents": ("documents",),
    "tests": ("own tests", "tests"),
    "specification": ("own tests", "tests"),
}
"""The files an evidence kind lists, as the reads that carry them (any one of them does)."""

RunsWhen = Literal[
    "always",
    "the part has pieces",
    "the part has test files",
    "the model has ways in or documents",
    "MAGE generates a module",
]

MAX_ROUNDS = 12
"""A guard against a loop of the runner that cannot end, not a budget: the most times one turn is
sent back by its gate, one part has its pieces done again, or one pass's root is run again for
the final checks' problems. A loop that reaches it fails the run with what would not clear; it
designs no recovery and retries nothing."""


@dataclass(frozen=True)
class PartRef:
    path: str  # "Bookshop/Payments"; "" before the system has a name
    file: str  # "Bookshop/Payments.sysml"; "" at the nameless root
    is_root: bool


@dataclass(frozen=True)
class TurnFacts:
    """What MAGE knows about a part when it opens a turn."""

    code_files: tuple[str, ...]
    model_files: tuple[str, ...]
    pieces: tuple[str, ...]
    evidence: str = ""  # what the code graph says, titled by kind, for a turn that is given any
    notes_files: tuple[str, ...] = ()  # the files under `/memory/`, relative to it


@dataclass(frozen=True)
class ScaffoldInput:
    """What code that writes into a turn's checkout, or refuses its round, is given."""

    part: PartRef
    facts: ModelFacts
    documents: tuple[SysmlDocument, ...]
    tests: frozenset[str]
    own_tests: frozenset[str] | None
    """The test files whose test is the part's, given for a turn whose `evidence` has
    `"tests"`."""
    pairs: tuple[PartPairs, ...] | None
    """The part's own pairs, given for a turn with `ties`."""
    result: Mapping[str, object]
    """The round's result as JSON, `{}` before the agent."""
    own_requests: tuple[Mapping[str, object], ...] = ()
    """The requests the round was given as its own, as `Asked` JSON."""


@dataclass(frozen=True)
class GenerateInput:
    """What code that writes a part's generated specification files is given."""

    part: PartRef
    facts: ModelFacts
    files: tuple[SpecFile, ...]  # the part's specification files as the checkout holds them
    readings: Mapping[str, SpecReading]  # what the checker read of each module, by module


type Scaffold = Callable[[ScaffoldInput], tuple[ModelEdit, ...]]
type Refusal = Callable[[ScaffoldInput], tuple[str, ...]]


@dataclass(frozen=True)
class Turn:
    instructions: str
    rubric: str
    result_type: type[Any]  # a pydantic model with at least `summary: str`
    writable: Callable[[PartRef], tuple[str, ...]]
    message: Callable[[PartRef, TurnFacts, str], str]  # the part, what MAGE knows, the instruction
    evidence: tuple[EvidenceKind, ...] = ()
    """Which evidence of the code graph the turn is given, in this order: in its first message
    (`TurnFacts.evidence`) and as the `evidence` tool. None: it gets neither."""
    ties: bool = False
    """Whether the turn connects the part's pieces: its exact checks hold the ties of its part's
    pieces, and MAGE verifies those ties itself before it merges the turn. It needs `"pieces"` in
    `evidence`, the pairs the ties are held to."""
    runs_when: RunsWhen = "always"
    """When the turn has something to do; otherwise the runner skips it."""
    keeps: frozenset[ElementKind] | None = None
    """None: the turn may change what earlier passes published. A set: it changes nothing the
    run's last published version holds, and adds to its files only elements of these kinds."""
    prepare: tuple[Scaffold, ...] = ()
    """Before the agent, in each round; it creates only documents the checkout lacks."""
    scaffolds: tuple[Scaffold, ...] = ()
    """After the agent ends each round; it adds only what is missing."""
    refusals: tuple[Refusal, ...] = ()
    """Once the round's scaffolds are written, each sentence sends the turn back as a correction
    round."""
    generates: Callable[[GenerateInput], tuple[SpecFile, ...]] | None = None
    """For a turn that writes a specification: the generated files code writes before each round
    and after it, which the agent may not change."""
    reads: tuple[ReadKind, ...] = ()
    """What the turn's texts tell its agent to read beyond its part's code, in this order: what a
    piece of work is given in the context code assembles for it (`TurnRequest.read_files`).
    A turn whose evidence lists files reads them (`check_recipe`)."""
    skills: tuple[str, ...] = ()
    """The canonical packaged skills the turn's agent is told of, by folder name
    (`"mage-spec-generation"`). The skills folder stays readable to it. None: it is told of none.
    The stage's own text governs where it and a skill differ."""
    pointers: tuple[tuple[ProblemCode, str], ...] = ()
    """Render-time problem-code pointers `(problem_code, "<skill>/references/<file>.md")` emitted
    once per matched code when rendering check or gate problems (never mutated onto `Problem`)."""


@dataclass(frozen=True)
class Stage:
    name: str
    needs: frozenset[str]  # names of facts earlier stages give, e.g. "parts"
    gives: frozenset[str]
    before: Turn | None  # a turn before the part's pieces run
    after: Turn | None  # a turn after them
    compute: (
        Callable[[ModelFacts, Sequence[SysmlDocument], SpecInputs | None], Sequence[SysmlDocument]]
        | None
    ) = None
    """For a stage with no agent: the documents to write (new ones, or ones that replace a
    document of the same path), from the model's facts and its documents and, for a stage that
    needs them, the parts' specifications (None: none were read). Pure."""


@dataclass(frozen=True)
class Pass:
    name: str  # also the run record's step
    stages: tuple[str, ...]
    scope: Literal["root", "every part"]
    order: Literal["waves", "all at once"] = "waves"
    share_conversation: bool = True


@dataclass(frozen=True)
class Recipe:
    passes: tuple[Pass, ...]


class RecipeInvalid(ValueError):
    """A recipe whose order cannot run: the message names the pass or stage at fault."""


def check_recipe(
    recipe: Recipe, stages: Mapping[str, Stage], skills: Collection[str] = frozenset()
) -> None:
    """Refuse a recipe whose passes or stages cannot run in the order given.

    Every stage's needs must be given by a stage that runs before it: an earlier stage of the same
    pass, or any stage of an earlier pass. Every skill a turn lists must be one of `skills`, the
    canonical packaged skills injected from the composition root (`mage_modeling` does no IO; none
    by default: no turn may list one).
    """
    if not recipe.passes:
        raise RecipeInvalid("the recipe has no passes")
    given: set[str] = set()
    seen_passes: set[str] = set()
    for one in recipe.passes:
        if one.name in seen_passes:
            raise RecipeInvalid(f"two passes are named {one.name!r}; a pass name is used once")
        seen_passes.add(one.name)
        if not one.stages:
            raise RecipeInvalid(f"pass {one.name!r} has no stages")
        seen_stages: set[str] = set()
        for name in one.stages:
            if name not in stages:
                raise RecipeInvalid(f"pass {one.name!r} names stage {name!r}, which is not known")
            if name in seen_stages:
                raise RecipeInvalid(f"pass {one.name!r} lists stage {name!r} more than once")
            seen_stages.add(name)
            stage = stages[name]
            has_turn = stage.before is not None or stage.after is not None
            if has_turn and stage.compute is not None:
                raise RecipeInvalid(
                    f"stage {name!r} has a turn and a compute; a stage has one or the other"
                )
            if not has_turn and stage.compute is None:
                raise RecipeInvalid(f"stage {name!r} has neither a turn nor a compute")
            if stage.before is not None and stage.before.ties:
                raise RecipeInvalid(
                    f"stage {name!r} has ties on its turn before the pieces, whose pairs are "
                    "not modelled yet; a turn with ties comes after them"
                )
            valid_codes = frozenset(get_args(ProblemCode))
            for turn in (stage.before, stage.after):
                for skill in () if turn is None else turn.skills:
                    if skill not in skills:
                        raise RecipeInvalid(
                            f"stage {name!r} lists the skill {skill!r}, which is not a skill "
                            f"the agents are given ({', '.join(sorted(skills)) or 'none'})"
                        )
                seen_pointer_codes: set[ProblemCode] = set()
                for code, path in () if turn is None else turn.pointers:
                    if code not in valid_codes:
                        raise RecipeInvalid(
                            f"stage {name!r} lists unknown problem code {code!r} in pointers"
                        )
                    if code in seen_pointer_codes:
                        raise RecipeInvalid(
                            f"stage {name!r} lists duplicate pointer for problem code {code!r}"
                        )
                    seen_pointer_codes.add(code)
                    match = _POINTER_PATH.match(path)
                    if match is None:
                        raise RecipeInvalid(
                            f"stage {name!r} has invalid pointer path {path!r}: expected "
                            "'<skill>/references/<file>.md'"
                        )
                    if turn is not None and match.group(1) not in turn.skills:
                        raise RecipeInvalid(
                            f"stage {name!r} lists pointer {path!r} whose skill is not in "
                            "turn.skills"
                        )
                for kind in () if turn is None else turn.evidence:
                    carried = _LISTED_BY.get(kind, ())
                    if carried and turn is not None and not set(carried) & set(turn.reads):
                        raise RecipeInvalid(
                            f"stage {name!r} has a turn whose evidence lists {kind} files it "
                            f"does not read: give it reads {carried[0]!r}"
                        )
                if turn is not None and turn.ties and "pieces" not in turn.evidence:
                    raise RecipeInvalid(
                        f"stage {name!r} has ties on a turn that is not given the evidence "
                        '"pieces", the pairs its ties are held to'
                    )
            missing = sorted(stage.needs - given)
            if missing:
                raise RecipeInvalid(
                    f"{name} needs {', '.join(missing)}, which no earlier stage gives "
                    f"(pass {one.name!r})"
                )
            given |= stage.gives
        computed = {stages[name].compute is not None for name in one.stages}
        if len(computed) > 1:
            raise RecipeInvalid(
                f"pass {one.name!r} mixes computed stages and stages of turns; a pass has one kind"
            )
        if computed == {True} and one.scope != "root":
            raise RecipeInvalid(
                f"pass {one.name!r} is computed and runs over every part; a computed pass has "
                "the scope 'root'"
            )
