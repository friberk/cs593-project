"""One turn at a part, gated before it merges: asked, verified round by round, then merged;
or, when the part gives it nothing to do, not asked at all.
"""

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from typing import assert_never

from mage_core.jobs import FlowContext
from mage_core.json import JsonValue
from mage_core.modelstore import ModelStore, TurnConflict
from mage_core.runfiles import RunFiles
from mage_core.runs import DeriveRequest, RunError, RunFailure, RunId
from mage_core.sysml import SysmlTool

from mage_modeling.checks import NORMALIZED_REPEAT_LIMIT, LoopDetector
from mage_modeling.derivation.asking import Asker, named_again, refusal_of, result_of
from mage_modeling.derivation.checking import (
    digest_of,
    found,
    message,
    normalized_digest_of,
)
from mage_modeling.derivation.gating import Gate
from mage_modeling.derivation.model_files import declares
from mage_modeling.derivation.names import (
    SPEC_FILES,
    PartCall,
    TurnKind,
    definition_of,
    shown_part,
    text,
    turn_name,
)
from mage_modeling.derivation.part_graph import part_own_tests
from mage_modeling.derivation.plan import Plan
from mage_modeling.derivation.reads import read_facts
from mage_modeling.documents import is_document
from mage_modeling.recipe import MAX_ROUNDS, PartRef, Pass, Turn, TurnFacts
from mage_modeling.requests import Asked
from mage_modeling.specs.generate import generates_nothing
from mage_modeling.specs.layout import FILL
from mage_modeling.ties import parts_with_pieces

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TurnEnded:
    """How a turn ended: its result, and the exact and coordinate-normalized digests of what its
    last `<turn>/verify.<n>` found (`checking.digest_of`, `checking.normalized_digest_of`: every
    problem, those set aside included), `""` for a turn skipped; read from kept task results,
    so that a run entered again compares the same (ruling R42)."""

    result: JsonValue
    left: str
    normalized_problems: str = ""


class TurnRunner:
    """One turn at a part, gated before it merges: over the model store, the run's files and the
    SysML tool, with the asker of its rounds and the gate on them."""

    def __init__(
        self, models: ModelStore, files: RunFiles, sysml: SysmlTool, asker: Asker, gate: Gate
    ) -> None:
        self._models = models
        self._files = files
        self._sysml = sysml
        self._asker = asker
        self._gate = gate

    def for_plan(self, plan: Plan) -> TurnRunner:
        """Return a `TurnRunner` whose asker and gate use `plan`."""
        asker = self._asker.for_plan(plan)
        gate = self._gate.for_plan(plan)
        if asker is self._asker and gate is self._gate:
            return self
        return TurnRunner(self._models, self._files, self._sysml, asker, gate)

    def for_request(self, request: DeriveRequest) -> TurnRunner:
        """Return a `TurnRunner` whose asker and gate use the `Plan` truncated to `request`."""
        asker = self._asker.for_request(request)
        gate = self._gate.for_request(request)
        if asker is self._asker and gate is self._gate:
            return self
        return TurnRunner(self._models, self._files, self._sysml, asker, gate)

    def with_invalidated(
        self,
        invalidated: Mapping[str, tuple[str, ...]] | None,
        *,
        test_only_parts: tuple[str, ...] | None = None,
    ) -> TurnRunner:
        """Return a `TurnRunner` whose asker and gate use `invalidated`."""
        asker = self._asker.with_invalidated(invalidated, test_only_parts=test_only_parts)
        gate = self._gate.with_invalidated(invalidated, test_only_parts=test_only_parts)
        if asker is self._asker and gate is self._gate:
            return self
        return TurnRunner(self._models, self._files, self._sysml, asker, gate)

    async def run(
        self,
        context: FlowContext,
        call: PartCall,
        one: Pass,
        stage: str,
        kind: TurnKind,
        turn: Turn,
        part: PartRef,
        pieces: Sequence[str],
        instruction: str,
        *,
        label: str | None = None,
        own: Sequence[Asked] = (),
        instructed: bool,
    ) -> TurnEnded:
        """One turn, gated by MAGE before it merges: the agent's turn, a durable task named for it
        (`<pass>/<part>/<stage>.<kind>.<round>`); then each `<turn>/verify.<n>` decides, a problem
        of the turn's going back to the same agent as a correction round `<turn>#verify<n+1>` on
        the turn's conversation and checkout, at most `MAX_ROUNDS` times (a problem left after
        the last fails the run), and no more once a round ends with exactly the problems of an
        earlier round of the piece (it made no progress, ruling R42, which fails the run too); then
        `<turn>/merge` merges it, and it ends with its result and the digest of what that last
        verify found (`TurnEnded`). `pieces` are the
        part's pieces as the part flow knew them when the turn began, which decide what every
        round may write; `own` are the requests the turn was given as its part's own, which its
        gate is handed. Its result is its last round's, with `again` (for a result type that
        has it) every piece some round named, in the order first named, each with the last
        instruction given for it: a piece named once stays named until it runs.

        A turn that runs only when it has work (`Turn.runs_when`), and is sent no instruction
        (`instructed`: its part's instruction that no turn before it has seen, an instruction to
        do pieces again, a request of its own, the final checks' problems), first asks
        `<turn>/needed`; when there is none, the turn is skipped, with no checkout, no agent and
        no merge, and its result is `{"skipped": <why>}`, with no digest. A turn sent an
        instruction always runs, so that the instruction is never lost."""
        name = turn_name(call, part, stage, label, kind=kind)
        run_id = context.run_id
        if turn.runs_when != "always" and not instructed:
            why = text(
                await context.task(
                    f"{name}/needed", partial(self._nothing_to_do, call, run_id, turn, part)
                )
            )
            if why:
                logger.info("The turn %s is skipped: %s", name, why)
                return TurnEnded({"skipped": why}, "", "")
        shown = shown_part(part.path)
        names_again = _names_again(turn)
        own_requests = tuple(asked.to_json() for asked in own)

        def opening(facts: TurnFacts) -> str:
            return turn.message(part, facts, instruction)

        asker = self._asker.for_request(call.request).with_invalidated(
            call.invalidated, test_only_parts=call.test_only_parts
        )
        gate = self._gate.for_request(call.request).with_invalidated(
            call.invalidated, test_only_parts=call.test_only_parts
        )
        ask = partial(
            asker.ask, call, run_id, one, turn, part, pieces, name, stage=stage, kind=kind
        )
        asked = await context.task(name, partial(ask, message_id=name, message=opening))
        carried: dict[str, str] = {}
        rounds = 0
        detector = LoopDetector[str]()  # exact any-earlier and bounded normalized repeat tracker
        while True:
            result = result_of(asked)
            if (refusal := refusal_of(asked)) is not None:
                verified = _refused(refusal)  # its result is read no further
            else:
                carried.update(named_again(result, of=shown))  # a later instruction replaces
                verified = await context.task(
                    f"{name}/verify.{rounds}",
                    partial(
                        gate.verify,
                        call,
                        run_id,
                        one,
                        turn,
                        part,
                        pieces,
                        name,
                        list(carried) if names_again else None,
                        result,
                        own_requests=own_requests,
                    ),
                )
            if not (back := message(verified)):
                break
            reason = detector.observe(digest_of(verified), normalized_digest_of(verified))
            if reason == "exact":
                raise RunFailure(
                    RunError(
                        "derive-turn-stuck",
                        f"The correction round {rounds} of the piece of work {name} ended with "
                        "exactly the problems an earlier round of it ended with, so it made no "
                        "progress and the run stopped (ruling R42). The checks' last message to "
                        f"it:\n\n{back}",
                    )
                )
            if reason == "normalized":
                raise RunFailure(
                    RunError(
                        "derive-turn-stuck",
                        f"The correction round {rounds} of the piece of work {name} ended with "
                        f"coordinate-normalized problems repeated {NORMALIZED_REPEAT_LIMIT} "
                        "consecutive times, so it made no progress and the run stopped (ruling "
                        f"R42). The checks' last message to it:\n\n{back}",
                    )
                )
            if rounds == MAX_ROUNDS:
                raise RunFailure(
                    RunError(
                        "derive-turn-stuck",
                        f"The piece of work {name} was sent back {MAX_ROUNDS} times and MAGE's "
                        "checks "
                        "still find problems in it, so the run stopped: no round of its agent "
                        f"cleared them. The checks' last message to it:\n\n{back}",
                    )
                )
            rounds += 1
            correction = f"{name}#verify{rounds}"
            asked = await context.task(
                correction,
                partial(ask, message_id=correction, message=partial(_sent_back, opening, back)),
            )
        await context.task(f"{name}/merge", partial(self._close, call, run_id, name))
        ended = _carrying(result, carried) if names_again else result
        return TurnEnded(ended, digest_of(verified), normalized_digest_of(verified))

    async def _nothing_to_do(
        self, call: PartCall, run_id: RunId, turn: Turn, part: PartRef
    ) -> JsonValue:
        """Why the turn `turn` has nothing to do at `part`, by its `runs_when`, in one sentence,
        over the draft as it stands; `""` when it has work, or when the model's facts cannot be
        read."""
        repository_id = call.repository_id
        documents = await self._models.documents(repository_id, run_id)
        facts = await read_facts(self._sysml, documents)
        if facts is None:
            return ""
        model_files = frozenset(document.path for document in documents)
        match turn.runs_when:
            case "always":
                return ""
            case "the part has pieces":
                if part.is_root or parts_with_pieces(facts, model_files).get(definition_of(part)):
                    return ""
                return f"The part {part.path} has no pieces, so there is nothing to connect."
            case "the part has test files":
                frozen = await self._files.freeze(repository_id, run_id)
                owner = None if part.is_root else definition_of(part)
                if owner is not None and not declares(facts, owner, part.file):
                    return ""  # which tests are its own cannot be told
                if await part_own_tests(self._files, owner, documents, facts, frozen):
                    return ""
                if part.is_root:
                    return f"The system {part.path} has no test file that reaches no part."
                return f"The part {part.path} has no test file of its own."
            case "the model has ways in or documents":
                frozen = await self._files.freeze(repository_id, run_id)
                ways_in = any(element.kind == "action def" for element in facts.elements)
                has_documents = any(
                    is_document(path) for path in frozen.kept - frozen.code - model_files
                )
                if ways_in or has_documents:
                    return ""
                return (
                    "The model has no action definition and the repository no document, so there "
                    "is nothing to cover."
                )
            case "MAGE generates a module":
                texts = await self._models.texts(repository_id, run_id, suffixes=SPEC_FILES)
                fills = {f.path: f.text for f in texts if f.path.endswith(FILL)}
                reasons = generates_nothing(definition_of(part), facts, fills=fills)
                if not reasons:
                    return ""
                return (
                    f"MAGE generates no module for the part {part.path}, so no agent is asked "
                    "for its specification: "
                    + " ".join(
                        f"{r.where} is not specified: {_sentence(r.reason)}" for r in reasons
                    )
                )
            case _:
                assert_never(turn.runs_when)

    async def _close(self, call: PartCall, run_id: RunId, name: str) -> JsonValue:
        """Merges the turn `name` into the run's draft; merging it again merges nothing."""
        try:
            await self._models.close_turn(call.repository_id, run_id, name)
        except TurnConflict as conflict:
            raise RunFailure(
                RunError(
                    "derive-conflict",
                    f"The piece of work {name} changed {', '.join(conflict.paths)}, which "
                    "another piece of work changed since it began. Every file has one owner, so "
                    "this is a fault of the run: nothing of the piece of work was merged.",
                )
            ) from conflict
        return None


_SENT_BACK = "MAGE sent this piece of work back when its last session ended:"

_REFUSED = "Your work ended, and MAGE cannot keep the result you gave: "


def _refused(refusal: str) -> JsonValue:
    """A round whose result the rules refused, as a check's result (`found`): the refusal in its
    own words sends the piece back, and two rounds refused for the same words are the same."""
    return found(
        f"{_REFUSED}{refusal}\n\nCorrect your result, and your files where they need it, then "
        "call `submit` again.",
        (),
        (refusal,),
    )


def _sent_back(opening: Callable[[TurnFacts], str], back: str, facts: TurnFacts) -> str:
    """The message of a correction round, a new session (design section 6): the piece's opening
    message, as its checkout stands now, then what sent it back, after a line that says so."""
    return f"{opening(facts)}\n\n{_SENT_BACK}\n\n{back}"


def _names_again(turn: Turn) -> bool:
    """Whether the turn's result type has `again`: without it no problem is the turn's to ask a
    piece for, and no wait of its part is held to it."""
    fields: object = getattr(turn.result_type, "model_fields", None)
    return isinstance(fields, dict) and "again" in fields


def _carrying(result: JsonValue, again: Mapping[str, str]) -> JsonValue:
    """The turn's last result with `again` set to the pieces carried across its rounds."""
    if not isinstance(result, dict):
        return result
    entries: list[JsonValue] = [
        {"piece": piece, "instruction": instruction} for piece, instruction in again.items()
    ]
    return {**result, "again": entries}


def _sentence(text: str) -> str:
    """`text` as a sentence that ends in a full stop."""
    return text if text.endswith(".") else f"{text}."
