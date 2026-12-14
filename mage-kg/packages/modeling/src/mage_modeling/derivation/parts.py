"""One part's work: the part flow runs each stage's turns at the part, its pieces as child
flows wave by wave, the pieces named to be done again, and the requests carried between
parts.
"""

import json
import posixpath
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from functools import partial

from mage_core.errors import ToolFailed
from mage_core.jobs import FlowContext
from mage_core.json import JsonValue
from mage_core.modelstore import ModelStore
from mage_core.runfiles import RunFiles
from mage_core.runs import RunError, RunFailure, RunId
from mage_core.sysml import SysmlTool

from mage_modeling.checks import NORMALIZED_REPEAT_LIMIT, LoopDetector
from mage_modeling.derivation.asking import asks, carry_refused, named_again, unknown_refused
from mage_modeling.derivation.errors import invalid, tool_failed
from mage_modeling.derivation.invalidation import InvalidationPlan, extend_invalidation_for_requests
from mage_modeling.derivation.model_files import holds_no_part, pieces_of, realized, root_of
from mage_modeling.derivation.names import (
    PART_FLOW,
    SPEC_FILES,
    PartCall,
    asked,
    definition_of,
    part_ref,
    pulled_up,
    requests_up,
    shown_part,
    text,
    texts,
    turn_name,
)
from mage_modeling.derivation.plan import Plan
from mage_modeling.derivation.reads import read_facts
from mage_modeling.derivation.spec_evidence import persist_callee_verdicts
from mage_modeling.derivation.spec_readings import SpecChecks
from mage_modeling.derivation.turns import TurnRunner
from mage_modeling.recipe import MAX_ROUNDS, PartRef, Pass, Turn
from mage_modeling.requests import (
    Asked,
    Routing,
    asked_in,
    reason_declined,
    render_carried,
    render_own,
    route,
)
from mage_modeling.waves import waves


class PartFlow:
    """The part flow: each stage's turns at one part, over the model store, the run's files and
    the SysML tool, as the plan decides, with the runner of its turns."""

    def __init__(
        self,
        models: ModelStore,
        files: RunFiles,
        sysml: SysmlTool,
        plan: Plan,
        turns: TurnRunner,
        *,
        spec_checks: SpecChecks | None = None,
    ) -> None:
        self._models = models
        self._files = files
        self._sysml = sysml
        self._plan = plan
        self._turns = turns
        self._spec_checks = spec_checks if spec_checks is not None else _spec_checks_of(turns)

    async def part(self, context: FlowContext, argument: JsonValue) -> JsonValue:
        """One part's stages in the pass (`_part_stages`); a tool of MAGE's that fails in a task
        of it ends the run naming the tool."""
        try:
            return await self._part_stages(context, argument)
        except ToolFailed as failure:
            raise RunFailure(tool_failed(failure)) from failure

    async def _part_stages(self, context: FlowContext, argument: JsonValue) -> JsonValue:
        """One part's stages in the pass. Its result counts the parts done and holds the requests
        that go up from it (`requests_up`)."""
        call = PartCall.from_json(argument)
        plan = self._plan.for_request(call.request)
        turns = self._turns.for_plan(plan)
        one = plan.pass_named(call.pass_name)
        parts = 1  # this part, and the parts below it that finished
        incoming = list(call.requests)  # then its pieces' requests from their first round
        up: list[Asked] = []
        active_invalidated = (
            None if call.invalidated is None else {k: tuple(v) for k, v in call.invalidated.items()}
        )
        pulled_accum: dict[str, set[str]] = {}
        active_call = call
        for name in one.stages:
            stage = plan.stages[name]
            path, pieces = await self._look(context, active_call, f"{name}.look")
            instruction = active_call.instruction  # for the stage's first turn
            instructed = bool(instruction)  # and no turn of the stage has seen it yet
            before_instruction = instruction
            should_refresh = _should_refresh_structure(
                active_call, path, pieces, stage.before is not None
            )
            if should_refresh:
                before_instruction = (
                    "Incremental refresh: this part or its dependencies drifted. Re-evaluate its "
                    "existing piece cuts against the current code and keep or refine them cleanly."
                )
            if stage.before is not None and (instruction or not pieces or should_refresh):
                # a part that has pieces was cut already, by an earlier stage or pass
                part = part_ref(path, is_root=active_call.path is None)
                await turns.with_invalidated(
                    active_invalidated, test_only_parts=active_call.test_only_parts
                ).run(
                    context,
                    active_call,
                    one,
                    name,
                    "before",
                    stage.before,
                    part,
                    pieces,
                    before_instruction,
                    instructed=instructed,
                )
                instruction = _seen(instruction)  # the turn after acts on it too
                instructed = False
            path, order = await self._order(context, active_call, one, name)
            if one.scope == "every part":
                done = 0
                for number, wave in enumerate(order):
                    run_wave = _active_pieces(active_call, wave)
                    if run_wave:
                        ended = await self._pieces(
                            context, active_call, path, dict.fromkeys(run_wave, ""), "0"
                        )
                        done += sum(_parts(result) for result in ended)
                        if active_call.label == "0":
                            incoming.extend(
                                asked for result in ended for asked in requests_up(result)
                            )
                        for result in ended:
                            _merge_pulled(pulled_accum, pulled_up(result))
                        if pulled_accum and active_invalidated is not None:
                            _apply_pulled(active_invalidated, pulled_accum)
                            active_call = replace(active_call, invalidated=active_invalidated)
                    if plan.generator(one) is not None:
                        await self._persist_wave_verdicts(
                            context, active_call, one, name, f"wave.{number}", path, wave
                        )
                    if active_call.path is None:  # the root counts for the whole tree
                        await self._progress(
                            context, active_call, f"{name}.total.{number}", path, done
                        )
                parts = max(parts, 1 + done)
            if stage.after is not None:
                if _should_run_after(active_call, one, path, incoming):
                    part = part_ref(path, is_root=active_call.path is None)
                    connect_up, connect_pulled = await self._connect(
                        context,
                        active_call,
                        one,
                        name,
                        stage.after,
                        part,
                        order,
                        instruction,
                        incoming,
                        instructed=instructed,
                        plan=plan,
                        turns=turns,
                    )
                    up.extend(connect_up)
                    _merge_pulled(pulled_accum, connect_pulled)
                    if connect_pulled and active_invalidated is not None:
                        _apply_pulled(active_invalidated, connect_pulled)
                        active_call = replace(active_call, invalidated=active_invalidated)
                incoming = []
        assert not incoming, "only an `after` turn's result asks, and only it carries requests"
        # every request's owner and asker are parts below the root: `asked_in` refuses others
        assert active_call.path is not None or not up, f"requests left the root: {up!r}"
        pulled_payload: dict[str, JsonValue] = {
            k: list[JsonValue](sorted(v)) for k, v in sorted(pulled_accum.items()) if v
        }
        return {
            "parts": parts,
            "requests": [asked.to_json() for asked in up],
            "pulled": pulled_payload,
        }

    async def _progress(
        self, context: FlowContext, call: PartCall, key: str, path: str, done: int
    ) -> None:
        """Parts done, of the parts with files of their own below the root as the model now
        has them: a part cut since adds to the total."""
        total = await context.task(
            f"{call.instance}/{key}", partial(self._parts_below, call, context.run_id, path)
        )
        assert isinstance(total, int), "a total is a count"
        await context.step_progress(call.pass_name, done, total)

    async def _parts_below(self, call: PartCall, run_id: RunId, path: str) -> JsonValue:
        documents = await self._models.documents(call.repository_id, run_id)
        return sum(
            1
            for document in documents
            if document.path.startswith(f"{path}/") and not holds_no_part(document.path)
        )

    async def _connect(
        self,
        context: FlowContext,
        call: PartCall,
        one: Pass,
        stage: str,
        turn: Turn,
        part: PartRef,
        order: Sequence[Sequence[str]],
        instruction: str,
        incoming: Sequence[Asked],
        *,
        instructed: bool,
        plan: Plan | None = None,
        turns: TurnRunner | None = None,
    ) -> tuple[list[Asked], dict[str, set[str]]]:
        """The stage's `after` turn, then, while its result names pieces to do again or requests
        are to be carried down, those pieces' flows (with their instructions, and the requests
        carried to each) and the `after` turn again. Each turn is told the requests that are its
        part's own and those that pass through it; after each, the requests its result makes
        (`/requests`), its own ones it answered or declined, and those passing through are routed
        again. The rounds stop, failing the run with what is still named, once a turn ends as an
        earlier turn of the loop ended (`_standing`: the problems its checks found, the pieces it
        names again, by name, and the requests left to carry; it made no progress, ruling R42),
        or once the pieces have been done again `MAX_ROUNDS` times. Returns the requests that go
        up to the part above and any runtime-pulled invalidations.
        `instructed` says whether
        `instruction` is one no turn before this one has seen; a turn brought back, or given
        requests of its own, is sent an instruction too."""
        active_plan = self._plan.for_request(call.request) if plan is None else plan
        active_invalidated = (
            None if call.invalidated is None else {k: tuple(v) for k, v in call.invalidated.items()}
        )
        pulled_here: dict[str, set[str]] = {}
        active_call = call
        base_turns = self._turns.for_plan(active_plan) if turns is None else turns
        active_turns = base_turns.with_invalidated(
            active_invalidated, test_only_parts=active_call.test_only_parts
        )
        pieces = tuple(piece for wave in order for piece in wave)
        shown = shown_part(part.path)
        routed = route(incoming, part.path)
        own, passing = routed.own, _passing(routed)
        up: list[Asked] = []
        label: str | None = None  # the label of the turn that just ran: None for the first
        ended = await active_turns.run(
            context,
            active_call,
            one,
            stage,
            "after",
            turn,
            part,
            pieces,
            _joined(instruction, render_own(own), render_carried(passing)),
            own=own,
            instructed=instructed or bool(own),
        )
        repeat = 0
        detector = LoopDetector[Standing]()  # exact and normalized standing per loop round
        while True:
            result = ended.result
            name = turn_name(active_call, part, stage, label)
            made = await self._requests(context, active_call, part, name, result)
            answered = [_answered(asked, result) for asked in own if not asked.answered]
            routed = route((*passing, *answered, *made), part.path)
            up.extend(routed.up)
            named = named_again(result, of=shown)
            if unknown := unknown_refused(named, pieces, of=shown):
                raise invalid(unknown)
            carrying = [piece for piece in routed.down if piece not in named]
            carried_down = [asked for down in routed.down.values() for asked in down]
            assert all(piece in pieces for piece in carrying), "a request goes to a piece"
            again = {**named, **dict.fromkeys(carrying, "")}
            if not again and not routed.own:
                return up, pulled_here
            left = (*routed.own, *carried_down)
            standing = _standing(ended.left, named, left)
            normalized_standing = _standing(ended.normalized_problems, named, left)
            reason = detector.observe(standing, normalized_standing)
            if reason is not None or repeat == MAX_ROUNDS:
                raise RunFailure(
                    RunError(
                        "derive-pieces-stuck",
                        _pieces_stuck(
                            active_call.pass_name,
                            shown,
                            again,
                            left,
                            stalled=reason == "exact",
                            normalized_stalled=reason == "normalized",
                        ),
                    )
                )
            repeat += 1
            round_ = str(repeat) if active_call.label == "0" else f"{active_call.label}.{repeat}"
            if active_invalidated is not None and (again or (one.name == "behavior" and carrying)):
                raw_pulled = await context.task(
                    f"{name}/pull.{repeat}",
                    partial(
                        self._extend_for_again,
                        active_call,
                        context.run_id,
                        one,
                        dict(again),
                        tuple(carrying),
                        dict(active_invalidated),
                    ),
                )
                new_pulled = _decode_pulled(raw_pulled)
                if new_pulled:
                    _merge_pulled(pulled_here, new_pulled)
                    _apply_pulled(active_invalidated, new_pulled)
                    active_call = replace(active_call, invalidated=active_invalidated)
                    active_turns = active_turns.with_invalidated(
                        active_invalidated, test_only_parts=active_call.test_only_parts
                    )
            back: list[Asked] = []
            for number, wave in enumerate(order):
                ran = {piece: again[piece] for piece in wave if piece in again}
                if ran:
                    ended = await self._pieces(
                        context, active_call, part.path, ran, round_, routed.down
                    )
                    back.extend(asked for ending in ended for asked in requests_up(ending))
                    for ending in ended:
                        child_pulled = pulled_up(ending)
                        if child_pulled:
                            _merge_pulled(pulled_here, child_pulled)
                            if active_invalidated is not None:
                                _apply_pulled(active_invalidated, child_pulled)
                                active_call = replace(active_call, invalidated=active_invalidated)
                                active_turns = active_turns.with_invalidated(
                                    active_invalidated, test_only_parts=active_call.test_only_parts
                                )
                    if active_plan.generator(one) is not None:
                        await self._persist_wave_verdicts(
                            context,
                            active_call,
                            one,
                            stage,
                            f"again.{repeat}.{number}",
                            part.path,
                            tuple(ran),
                        )
            # an answer for this part is its next turn's; the rest go on after that turn
            returned = route(back, part.path)
            own, passing = (*routed.own, *returned.own), _passing(returned)
            label = f"{active_call.label}#again{repeat}"
            ended = await active_turns.run(
                context,
                active_call,
                one,
                stage,
                "after",
                turn,
                part,
                pieces,
                _joined(_done_again(named, carrying), render_own(own), render_carried(passing)),
                label=label,
                own=own,
                instructed=True,
            )

    async def _extend_for_again(
        self,
        call: PartCall,
        run_id: RunId,
        one: Pass,
        again: Mapping[str, str],
        carrying: Sequence[str],
        active_invalidated: Mapping[str, tuple[str, ...]],
    ) -> JsonValue:
        current = set(active_invalidated.get(one.name, ()))
        out: dict[str, set[str]] = {}
        added = [f"{piece}::{piece}" for piece in again if f"{piece}::{piece}" not in current]
        if added:
            out[one.name] = set(added)
        if one.name == "behavior" and carrying:
            documents = await self._models.documents(call.repository_id, run_id)
            facts = await read_facts(self._sysml, documents)
            if facts is not None:
                model_files = frozenset(d.path for d in documents)
                pulled_qnames = tuple(f"{piece}::{piece}" for piece in carrying)
                base_plan = InvalidationPlan(
                    fallback_to_full=False,
                    fallback_reasons=(),
                    code_parts=frozenset(),
                    test_only_parts=frozenset(),
                    cone=frozenset(current),
                    invalidated=active_invalidated,
                    inherited=(),
                )
                extended = extend_invalidation_for_requests(
                    base_plan, pulled_qnames, facts, model_files=model_files
                )
                for pass_name, parts_list in extended.invalidated.items():
                    diff = set(parts_list) - set(active_invalidated.get(pass_name, ()))
                    if diff:
                        out.setdefault(pass_name, set()).update(diff)
        return {k: list[JsonValue](sorted(v)) for k, v in sorted(out.items()) if v}

    async def _requests(
        self, context: FlowContext, call: PartCall, part: PartRef, name: str, result: JsonValue
    ) -> tuple[Asked, ...]:
        """The requests the turn `name`'s result makes, as MAGE carries them, read in the task
        `<turn>/requests`; none, and no task, for a result that makes none."""
        if not asks(result):
            return ()
        kept = await context.task(
            f"{name}/requests",
            partial(self._read_requests, call, context.run_id, part, name, result),
        )
        return asked(kept)

    async def _read_requests(
        self, call: PartCall, run_id: RunId, part: PartRef, name: str, result: JsonValue
    ) -> JsonValue:
        """The requests of the turn `name`'s result, asked by `part`, each to the part whose file
        declares its element in the run's draft, which the turn has merged into."""
        assert isinstance(result, dict), "a result that asks is an object"
        documents = await self._models.documents(call.repository_id, run_id)
        facts = await read_facts(self._sysml, documents)
        if refused := carry_refused(result, part, facts, name):
            raise invalid(refused)
        assert facts is not None, "requests MAGE can carry were read from the model's facts"
        return [asked.to_json() for asked in asked_in(result, part, facts)]

    async def _pieces(
        self,
        context: FlowContext,
        call: PartCall,
        path: str,
        pieces: Mapping[str, str],
        label: str,
        requests: Mapping[str, Sequence[Asked]] | None = None,
    ) -> list[JsonValue]:
        """The flows of `pieces` (each with its instruction, and the `requests` carried to it) at
        once, in round `label`."""
        suffix = "" if label == "0" else f"#again{label}"
        carried = requests or {}
        children = [
            PartCall(
                call.repository_id,
                call.pass_name,
                f"{call.pass_name}/{path}/{piece}{suffix}",
                f"{path}/{piece}",
                instruction,
                label,
                tuple(carried.get(piece, ())),
                request=call.request,
                seed_version=call.seed_version,
                invalidated=call.invalidated,
                seed_parts=call.seed_parts,
                filter_parts=call.filter_parts if label == "0" else False,
                test_only_parts=call.test_only_parts,
            )
            for piece, instruction in pieces.items()
        ]
        return await context.children(
            PART_FLOW, [(child.instance, child.to_json()) for child in children]
        )

    async def _order(
        self, context: FlowContext, call: PartCall, one: Pass, stage: str
    ) -> tuple[str, tuple[tuple[str, ...], ...]]:
        order = await context.task(
            f"{call.instance}/{stage}.waves", partial(self._read_waves, call, context.run_id, one)
        )
        assert isinstance(order, dict), "an order is an object"
        return text(order["path"]), _waves(order["waves"])

    async def _look(
        self, context: FlowContext, call: PartCall, what: str
    ) -> tuple[str, tuple[str, ...]]:
        """The part's path (the root's, as the model now gives it) and its pieces."""
        look = await context.task(
            f"{call.instance}/{what}", partial(self._read_part, call, context.run_id)
        )
        assert isinstance(look, dict), "a look is an object"
        return text(look["path"]), texts(look["pieces"])

    async def _read_waves(self, call: PartCall, run_id: RunId, one: Pass) -> JsonValue:
        """The part's path and its pieces in waves: a piece that uses another comes after it, by
        the frozen graph's uses between the code files their patterns match."""
        repository_id = call.repository_id
        documents = await self._models.documents(repository_id, run_id)
        path = root_of(documents) if call.path is None else call.path
        pieces = pieces_of(part_ref(path, is_root=call.path is None), documents)
        if one.order == "all at once" or not pieces:
            return {"path": path, "waves": [list(pieces)] if pieces else []}
        frozen = await self._files.freeze(repository_id, run_id)
        facts = await read_facts(self._sysml, documents)
        groups = (
            {}
            if facts is None
            else {
                piece: realized(facts, f"{piece}::{piece}", frozen.code - frozen.tests)
                for piece in pieces
            }
        )
        uses = await self._files.uses(frozen, groups) if groups else frozenset[tuple[str, str]]()
        ordered: list[JsonValue] = [list[JsonValue](wave) for wave in waves(pieces, uses)]
        return {"path": path, "waves": ordered}

    async def _read_part(self, call: PartCall, run_id: RunId) -> JsonValue:
        documents = await self._models.documents(call.repository_id, run_id)
        path = root_of(documents) if call.path is None else call.path
        pieces = pieces_of(part_ref(path, is_root=call.path is None), documents)
        return {"path": path, "pieces": list(pieces)}

    async def _persist_wave_verdicts(
        self,
        context: FlowContext,
        call: PartCall,
        one: Pass,
        stage: str,
        tag: str,
        parent_path: str,
        wave: Sequence[str],
    ) -> None:
        await context.task(
            f"{call.instance}/{stage}.verdicts.{tag}",
            partial(
                self._record_wave_verdicts, call, context.run_id, one, parent_path, tuple(wave)
            ),
        )

    async def _record_wave_verdicts(
        self,
        call: PartCall,
        run_id: RunId,
        one: Pass,
        parent_path: str,
        wave: tuple[str, ...],
    ) -> JsonValue:
        documents = await self._models.documents(call.repository_id, run_id)
        spec_files = await self._models.texts(call.repository_id, run_id, suffixes=SPEC_FILES)
        if not spec_files:
            return []
        facts = await read_facts(self._sysml, documents)
        frozen = await self._files.freeze(call.repository_id, run_id)
        run_dir = await self._files.run_dir(call.repository_id, run_id)
        folders = tuple(
            posixpath.join(parent_path, piece) if parent_path else piece for piece in wave
        )
        modules = await persist_callee_verdicts(
            self._files,
            run_dir,
            self._spec_checks,
            spec_files,
            facts,
            frozen,
            self._plan.for_request(call.request).generator(one),
            folders,
        )
        return list(modules)


def _spec_checks_of(turns: TurnRunner) -> SpecChecks | None:
    gate: object = getattr(turns, "_gate", None)
    checks: object = getattr(gate, "_checks", None)
    spec_checks: object = getattr(checks, "_spec_checks", None)
    return spec_checks if isinstance(spec_checks, SpecChecks) else None


def _parts(result: JsonValue) -> int:
    assert isinstance(result, dict), "a part flow's result is an object"
    parts = result["parts"]
    assert isinstance(parts, int), "a part flow counts its parts"
    return parts


def _seen(instruction: str) -> str:
    """The instruction a part was run again with, for the turn after the one that took it."""
    if not instruction:
        return ""
    return (
        "This part was run again with this instruction; the piece of work before this one has "
        f"seen it. Do what remains of it in this piece of work:\n{instruction}"
    )


def _should_refresh_structure(
    call: PartCall, path: str, pieces: Sequence[str], has_before: bool
) -> bool:
    if (
        not has_before
        or call.path is None
        or call.invalidated is None
        or call.label != "0"
        or call.instruction
        or not pieces
    ):
        return False
    qname = definition_of(part_ref(path, is_root=False))
    return qname in call.invalidated.get(call.pass_name, ())


def _should_run_after(
    call: PartCall,
    one: Pass,
    path: str,
    incoming: Sequence[Asked],
) -> bool:
    if one.name != "verification" or call.invalidated is None:
        return True
    if call.label != "0" or call.instruction or incoming:
        return True
    qname = definition_of(part_ref(path, is_root=call.path is None))
    if qname in call.invalidated.get("behavior", ()) or qname in call.test_only_parts:
        return True
    return bool(call.seed_parts) and qname not in set(call.seed_parts)


def _decode_pulled(raw: JsonValue) -> dict[str, set[str]]:
    assert isinstance(raw, dict), f"expected an object for pulled, got {raw!r}"
    return {pass_name: set(texts(part_names)) for pass_name, part_names in raw.items()}


def _active_pieces(call: PartCall, wave: Sequence[str]) -> tuple[str, ...]:
    if call.invalidated is None:
        return tuple(wave)
    if call.label != "0" and not call.filter_parts:
        # `final_checks` round trips re-enter the root without spawning initial-round preserved
        # children; child repairs are explicitly dispatched via `again` in `_connect`.
        return ()
    inv_set = set(call.invalidated.get(call.pass_name, ()))
    seed_set = set(call.seed_parts)
    if not call.filter_parts:
        return tuple(wave)
    return tuple(
        piece
        for piece in wave
        if (qname := f"{piece}::{piece}") in inv_set or qname not in seed_set
    )


def _merge_pulled(
    target: dict[str, set[str]],
    addition: Mapping[str, Sequence[str]] | Mapping[str, set[str]],
) -> None:
    for pass_name, parts in addition.items():
        if parts:
            target.setdefault(pass_name, set()).update(parts)


def _apply_pulled(
    active_invalidated: dict[str, tuple[str, ...]],
    addition: Mapping[str, set[str]] | Mapping[str, Sequence[str]],
) -> None:
    for pass_name, parts in addition.items():
        if not parts:
            continue
        existing = list(active_invalidated.get(pass_name, ()))
        seen = set(existing)
        for part_name in sorted(parts):
            if part_name not in seen:
                existing.append(part_name)
                seen.add(part_name)
        active_invalidated[pass_name] = tuple(existing)


def _done_again(named: Iterable[str], carrying: Iterable[str] = ()) -> str:
    """What a turn is told of the pieces run again since its last: those it named, and those MAGE
    ran to carry requests through them; "" for none."""
    said: list[str] = []
    if named := list(named):
        said.append(
            f"The pieces you named were done again with your instructions: {', '.join(named)}."
        )
    if carrying := list(carrying):
        said.append(
            f"MAGE ran these pieces again to carry requests through them: {', '.join(carrying)}."
        )
    if not said:
        return ""
    return " ".join(
        (
            *said,
            "Read their files again and check that the pieces fit together now; name a piece "
            "again only if it still does not fit.",
        )
    )


def _answered(asked: Asked, result: JsonValue) -> Asked:
    """A request the part's own turn was given, now that the turn has had it: answered, or
    declined with the reason its result gives."""
    return asked.done(declined=reason_declined(asked, result) if isinstance(result, dict) else "")


def _passing(routed: Routing) -> tuple[Asked, ...]:
    """The requests that only pass through a part: down to its pieces, or up."""
    return (*(asked for down in routed.down.values() for asked in down), *routed.up)


type Standing = tuple[str, tuple[str, ...], tuple[str, ...]]
"""How a turn of a part's loop ended (`_standing`)."""


def _standing(left: str, named: Mapping[str, str], requests: Sequence[Asked]) -> Standing:
    """How a turn of a part's loop ended, for the rounds to be compared by: the digest of what
    its checks found last, the pieces it names again by name alone (an agent words the same
    instruction otherwise each time), and the requests left to carry."""
    carried = sorted(json.dumps(asked.to_json(), sort_keys=True) for asked in requests)
    return left, tuple(sorted(named)), tuple(carried)


def _pieces_stuck(
    pass_name: str,
    part: str,
    again: Mapping[str, str],
    requests: Sequence[Asked],
    *,
    stalled: bool,
    normalized_stalled: bool = False,
) -> str:
    """Why a part's pieces did not settle: a turn ended as an earlier one had (`stalled`),
    repeated coordinate-normalized standings consecutively (`normalized_stalled`), or the guard
    was reached; then the pieces still to do again and the requests still to be carried."""
    named = "\n".join(
        f"- {piece}: {instruction or 'run again to carry requests through it'}"
        for piece, instruction in again.items()
    )
    carried = "\n".join(
        f"- from `{asked.asker}` to `{asked.owner}`: `{asked.element}` needs `{asked.item}`, "
        f"for `{asked.asked_by}`{' (answered, going back)' if asked.answered else ''}"
        for asked in requests
    )
    if stalled:
        reason = (
            f"The part {part} had its pieces done again in the {pass_name} pass, and its "
            "work ended as it had ended before: MAGE's checks found the same problems, it "
            "named the same pieces to do again, and the same requests were left to carry. "
            "Doing them again made no progress, so the run stopped."
        )
    elif normalized_stalled:
        reason = (
            f"The part {part} had its pieces done again in the {pass_name} pass, and its "
            "work ended with the same coordinate-normalized problems, named pieces, and "
            f"requests {NORMALIZED_REPEAT_LIMIT} consecutive times. Doing them again made no "
            "progress, so the run stopped (ruling R42)."
        )
    else:
        reason = (
            f"The part {part} had its pieces done again {MAX_ROUNDS} times in the "
            f"{pass_name} pass and its work still asks for more, so the run stopped: the "
            "part and its pieces did not settle."
        )
    return "\n\n".join(
        text
        for text in (
            reason,
            f"Still named to do again:\n{named}" if named else "",
            f"Requests still to be carried:\n{carried}" if carried else "",
        )
        if text
    )


def _joined(*texts: str) -> str:
    """The texts that are not empty, one paragraph each."""
    return "\n\n".join(text for text in texts if text)


def _waves(value: JsonValue) -> tuple[tuple[str, ...], ...]:
    assert isinstance(value, list), f"expected a list of waves, got {value!r}"
    return tuple(texts(wave) for wave in value)
