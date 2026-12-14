"""Asking an agent for one turn: the request it is given, the rules its result is held to,
and the files code generates and scaffolds before and after it.
"""

import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path

from mage_core.agents import (
    AgentRateLimited,
    AgentRunner,
    AgentUnavailable,
    CheckReport,
    ResultRules,
    TurnRequest,
)
from mage_core.errors import ToolFailed
from mage_core.json import JsonValue
from mage_core.modelstore import ModelStore
from mage_core.repositories import RepositoryStore
from mage_core.runfiles import FrozenIndex, RunFiles
from mage_core.runs import DeriveRequest, RunCancelled, RunError, RunFailure, RunId
from mage_core.sysml import ModelFacts, SysmlDocument, SysmlTool

from mage_modeling.derivation.errors import agent_unavailable, invalid, tool_failed
from mage_modeling.derivation.gating import Gate
from mage_modeling.derivation.model_files import pieces_of, top_refused
from mage_modeling.derivation.names import ROOT, SPEC_FILES, PartCall, TurnKind, shown_part
from mage_modeling.derivation.plan import Plan
from mage_modeling.derivation.reads import (
    ids_before,
    other_kept_files,
    part_code_files,
    published_facts,
    read_facts,
    read_files,
)
from mage_modeling.derivation.spec_evidence import spec_verdicts
from mage_modeling.derivation.spec_readings import SpecChecks
from mage_modeling.derivation.turn_evidence import Evidence
from mage_modeling.derivation.writing import Writable
from mage_modeling.owed import owed_codes
from mage_modeling.recipe import PartRef, Pass, Turn, TurnFacts
from mage_modeling.requests import asked_in

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _TurnExactChecks:
    """Serve textual exact checks and structured problems from `Gate.check_turn_report`."""

    _report: Callable[[Path], Awaitable[CheckReport]]

    async def __call__(self, checkout: Path) -> str:
        return (await self.check_structured(checkout)).text

    async def check_structured(self, checkout: Path) -> CheckReport:
        return await self._report(checkout)


class Asker:
    """Asks an agent for one round of a turn: over the agent runner, the model store, the run's
    files, the SysML tool and the repositories, with the specifications' checks, what a turn may
    write, the turn's evidence and the gate its agent and its review are given."""

    def __init__(
        self,
        agents: AgentRunner,
        models: ModelStore,
        files: RunFiles,
        sysml: SysmlTool,
        repositories: RepositoryStore,
        spec_checks: SpecChecks,
        writable: Writable,
        evidence: Evidence,
        gate: Gate,
    ) -> None:
        self._agents = agents
        self._models = models
        self._files = files
        self._sysml = sysml
        self._repositories = repositories
        self._spec_checks = spec_checks
        self._writable = writable
        self._evidence = evidence
        self._gate = gate

    def for_plan(self, plan: Plan) -> Asker:
        """Return an `Asker` whose gate uses `plan`, sharing all ports and caches."""
        gate = self._gate.for_plan(plan)
        if gate is self._gate:
            return self
        return Asker(
            self._agents,
            self._models,
            self._files,
            self._sysml,
            self._repositories,
            self._spec_checks,
            self._writable,
            self._evidence,
            gate,
        )

    def for_request(self, request: DeriveRequest) -> Asker:
        """Return an `Asker` whose gate uses the `Plan` truncated to `request`."""
        gate = self._gate.for_request(request)
        if gate is self._gate:
            return self
        return Asker(
            self._agents,
            self._models,
            self._files,
            self._sysml,
            self._repositories,
            self._spec_checks,
            self._writable,
            self._evidence,
            gate,
        )

    def with_invalidated(
        self,
        invalidated: Mapping[str, tuple[str, ...]] | None,
        *,
        test_only_parts: tuple[str, ...] | None = None,
    ) -> Asker:
        """Return an `Asker` whose gate uses `invalidated`, sharing all ports and caches."""
        gate = self._gate.with_invalidated(invalidated, test_only_parts=test_only_parts)
        if gate is self._gate:
            return self
        return Asker(
            self._agents,
            self._models,
            self._files,
            self._sysml,
            self._repositories,
            self._spec_checks,
            self._writable,
            self._evidence,
            gate,
        )

    async def ask(
        self,
        call: PartCall,
        run_id: RunId,
        one: Pass,
        turn: Turn,
        part: PartRef,
        pieces: Sequence[str],
        name: str,
        *,
        message_id: str,
        message: Callable[[TurnFacts], str],
        stage: str,
        kind: TurnKind,
    ) -> JsonValue:
        """The agent's turn on the checkout of the turn `name`, as the message `message_id`: the
        turn itself, or one of its correction rounds, each with its message as the facts of the
        checkout give it (`message`). It may write what
        the part's `pieces` leave it (`_writable`), and its result is held to the rules the flow
        holds it to later (`_result_rules`), so that the runner sends a result they refuse back
        to the agent. Its result, once it ended satisfied or unsatisfied (its review left an
        objection open, or it ended on problems it could not repair, R38: the gate judges it all
        the same; a result the rules refuse comes back with the refusal, for a correction round);
        any other ending stops the run:
        `blocked` as `derive-blocked`, with the agent's reason. An agent that cannot be used, or
        whose service's rate limit outlasted MAGE's patience, stops it too. Whatever the ending,
        every refusal of the piece is kept with the run first, in order, with the ending.
        Nothing is merged."""
        repository_id = call.repository_id
        repository = await self._repositories.get(repository_id)
        if repository is None:
            raise RunCancelled(run_id)  # removed with its runs
        frozen = await self._files.freeze(repository_id, run_id)
        notes = await self._files.fresh_notes(repository_id, run_id)
        run_dir = await self._files.run_dir(repository_id, run_id)
        checkout = await self._models.open_turn(repository_id, run_id, name)
        notes_file = "AGENTS.md" if part.is_root else f"{part.path}.md"
        rules: ResultRules = partial(self._result_rules, part, pieces, name, after=kind == "after")
        request = TurnRequest(
            thread_id=_thread(run_id, one, part),
            message_id=message_id,
            message="",  # computed on the checkout once it is entered, below
            instructions=turn.instructions,
            review_rules=turn.rubric,
            result_type=turn.result_type,
            checkout=checkout.folder,
            writable=(),
            repository=Path(repository.path),
            kept=frozen.kept,
            graph_file=frozen.graph_file,
            notes_dir=notes,
            notes_file=notes_file,
            notes_read=tuple(dict.fromkeys(("AGENTS.md", notes_file))),
            run_dir=run_dir,
            stage=stage,
            result_rules=rules,
            skills=turn.skills,
        )
        # first of all: a piece cut off is put back as it was before its first session, so that
        # everything below is computed on the files it started from
        try:
            ended = await self._agents.enter(request)
        except Exception as error:  # a put-back that fails fails the piece, as its task would
            raise _turn_failed(message_id, error) from error
        await self._write(turn, part, frozen, checkout.folder, {}, prepare=True)
        await self._generate(turn, part, checkout.folder)
        # the same tool on every entry: a resumed conversation may hold a call of it
        evidence = (
            partial(self._evidence.evidence, turn, part, frozen, repository.path)
            if turn.evidence
            else None
        )
        documents = await self._files.model_files(checkout.folder)
        code_files = await part_code_files(self._sysml, part, documents, frozen)
        rendered_evidence = (
            await self._evidence.rendered(turn, part, frozen, repository.path, checkout.folder)
            if turn.evidence
            else None
        )
        facts = TurnFacts(
            code_files=code_files,
            model_files=tuple(document.path for document in documents),
            pieces=pieces_of(part, documents),
            evidence="" if rendered_evidence is None else rendered_evidence.text,
            notes_files=await self._files.notes_files(notes),
        )
        part_read_files = await read_files(self._files, self._sysml, turn, part, documents, frozen)
        fallback_files = other_kept_files(frozen, part_read_files)
        request = replace(
            request,
            message=message(facts),
            writable=await self._writable.agent_writable(turn, part, one, pieces, checkout.folder),
            code_files=code_files,
            read_files=part_read_files,
            other_kept_files=fallback_files,
            other_kept_total=len(fallback_files),
            evidence_caps=(
                ()
                if rendered_evidence is None
                else tuple(sorted(rendered_evidence.caps_hit.items()))
            ),
        )
        try:
            gate = self._gate.for_request(call.request).with_invalidated(
                call.invalidated, test_only_parts=call.test_only_parts
            )
            held = (
                turn,
                one,
                part,
                pieces,
                frozen,
                await ids_before(
                    self._models,
                    self._sysml,
                    repository_id,
                    run_id,
                    seed_version=call.seed_version,
                ),
                repository.path,
            )
            published = await published_facts(
                self._models,
                self._sysml,
                repository_id,
                run_id,
                turn,
                seed_version=call.seed_version,
            )
            written = partial(
                gate.check_turn,
                *held,
                published=published,
                tlc=False,
                run_id=run_id,
                run_dir=run_dir,
                repository_id=repository_id,
                seed_version=call.seed_version,
            )
            # what the turn may leave open, by its stage (`owed`, mtk-dq6.55)
            codes = owed_codes(stage, generates=turn.generates is not None)
            opens = (
                partial(
                    gate.open_obligations,
                    *held,
                    stage=stage,
                    turn_name=name,
                    published=published,
                    run_id=run_id,
                    run_dir=run_dir,
                    repository_id=repository_id,
                    seed_version=call.seed_version,
                )
                if codes
                else None
            )
            if opens is not None and turn.generates is None and not ended:
                # a piece that has ended keeps what code stated open of it: it runs no more
                await gate.clear_record(part, stage, name, checkout.folder)
            is_spec_turn = turn.generates is not None and not part.is_root
            result = await self._agents.run_turn(
                replace(
                    request,
                    quick_checks=written,
                    open_obligations=opens,
                    openable=codes,
                    puts_back=turn.generates is not None,
                    work_limit_kind="specification" if is_spec_turn else "standard",
                ),
                exact_checks=_TurnExactChecks(
                    partial(
                        gate.check_turn_report,
                        *held,
                        published=published,
                        run_id=run_id,
                        run_dir=run_dir,
                        repository_id=repository_id,
                        seed_version=call.seed_version,
                    )
                ),
                graph_evidence=evidence,
                review_facts=partial(
                    gate.review_facts,
                    *held,
                    published=published,
                    run_id=run_id,
                    run_dir=run_dir,
                    repository_id=repository_id,
                    seed_version=call.seed_version,
                ),
                owed_items=partial(
                    gate.owed_items,
                    *held,
                    published=published,
                    repository_id=repository_id,
                    run_id=run_id,
                    seed_version=call.seed_version,
                ),
                spec_verdicts=(
                    None
                    if not is_spec_turn
                    else partial(
                        spec_verdicts,
                        self._files,
                        self._sysml,
                        self._spec_checks,
                        turn,
                        part,
                        frozen,
                    )
                ),
            )
        except RunFailure, RunCancelled:
            raise
        except ToolFailed as failure:
            raise RunFailure(tool_failed(failure, message_id)) from failure
        except AgentUnavailable as unavailable:
            raise RunFailure(agent_unavailable(unavailable)) from unavailable
        except AgentRateLimited as limited:
            raise RunFailure(
                RunError(
                    "agent-rate-limited",
                    f"The agent's service refused the piece of work {message_id} for its rate "
                    f"limit, and still refused after MAGE had waited {limited.waited_s:.0f} s.",
                )
            ) from limited
        except Exception as error:
            raise _turn_failed(message_id, error) from error
        if result.objections:  # R38: every refusal of the turn, kept for a person to read
            await self._files.keep_objections(
                repository_id, run_id, message_id, result.ending, result.objections
            )
        if result.ending == "blocked":  # the draft stays, and nothing of the turn is merged
            raise RunFailure(
                RunError(
                    "derive-blocked",
                    result.feedback
                    or f"The agent said it cannot do the piece of work {message_id}, and gave no "
                    "reason.",
                )
            )
        # R38: an `unsatisfied` piece (an objection of its review left open, or problems it
        # could not repair) is judged by MAGE's gate as a satisfied piece is
        if result.ending not in ("satisfied", "unsatisfied"):
            # the turn's checkout stays as the agent left it, and nothing of it is merged
            raise RunFailure(
                RunError(
                    "derive-stopped",
                    result.feedback
                    or f"The piece of work {message_id} ended {result.ending}, and the review "
                    "gave no "
                    "feedback.",
                )
            )
        # a result the rules refused when the work stopped, or never judged when its limit cut
        # it, is no runner's fault: held to them here, before anything reads it, a refusal goes
        # back to the agent as a correction round
        if result.ending == "unsatisfied" and (
            refused := await rules(checkout.folder, result.result)
        ):
            return {"result": result.result, "refused": refused}
        await self._write(turn, part, frozen, checkout.folder, result.result, prepare=False)
        await self._generate(turn, part, checkout.folder)
        return {"result": result.result, "refused": None}

    async def _result_rules(
        self,
        part: PartRef,
        pieces: Sequence[str],
        name: str,
        checkout: Path,
        result: JsonValue,
        *,
        after: bool,
    ) -> str | None:
        """Why the result of the piece of work `name`, with its checkout as submitted, may not be
        kept (`TurnRequest.result_rules`), one paragraph a rule; None when it may. The rules are
        the flow's own later checks, the same functions: the shape of `again`, the pieces an
        `after` turn names to do again (`pieces`, as the part flow knew them when it began), the
        requests MAGE must carry (by the facts of the checkout's model) and the files at the
        model's top. A result they keep never fails the run as `derive-result-invalid`."""
        shown = shown_part(part.path)
        documents = await self._files.model_files(checkout)
        shape = _again_refused(result, of=shown)
        reasons = (
            shape,
            await self._requests_refused(result, part, name, documents),
            unknown_refused(named_again(result, of=shown), pieces, of=shown)
            if after and shape is None
            else None,
            top_refused(documents),
        )
        return "\n\n".join(reason for reason in reasons if reason) or None

    async def _requests_refused(
        self, result: JsonValue, part: PartRef, name: str, documents: Sequence[SysmlDocument]
    ) -> str | None:
        """`carry_refused` over the facts of `documents`, read only for a result that asks."""
        if not asks(result):
            return None
        return carry_refused(result, part, await read_facts(self._sysml, documents), name)

    async def _generate(self, turn: Turn, part: PartRef, checkout: Path) -> None:
        """Writes into the checkout the specification files code writes for a turn with
        `generates`: the state, the run module, the stub while the agent's Fill is absent, and
        what follows from reading them (`_complete`). A file whose text is what is there is not
        written, so a turn entered again writes nothing new. A model whose facts cannot be read
        is left as it is: the checks report it."""
        if turn.generates is None:
            return
        files = self._files
        facts = await read_facts(self._sysml, await files.model_files(checkout))
        if facts is None:
            return
        completed = await self._spec_checks.complete(
            turn.generates,
            part,
            facts,
            await files.texts(checkout, SPEC_FILES),
            within=None if part.is_root else part.path,
            run=True,
        )
        if completed.written:
            await files.write_model_files(checkout, completed.written)

    async def _write(
        self,
        turn: Turn,
        part: PartRef,
        frozen: FrozenIndex,
        checkout: Path,
        result: JsonValue,
        *,
        prepare: bool,
    ) -> None:
        """Writes into the checkout what the turn's `prepare` (before the agent) or its
        `scaffolds` (after it) give (`scaffolded`). A model whose facts cannot be read is left
        as it is: the checks report it. An edit the tool refused is written nowhere: the turn's
        checks report it, which apply the scaffolds in memory too."""
        scaffolds = turn.prepare if prepare else turn.scaffolds
        if not scaffolds:
            return
        before = await self._files.model_files(checkout)
        facts = await read_facts(self._sysml, before)
        if facts is None:
            return
        documents, _, refused = await self._writable.scaffolded(
            turn, scaffolds, part, frozen, before, facts, result, prepare=prepare
        )
        for problem in refused:
            logger.warning(
                "A scaffold of %s wrote nothing: %s", shown_part(part.path), problem.message
            )
        was = {document.path: document.text for document in before}
        changed = [document for document in documents if was.get(document.path) != document.text]
        if changed:
            await self._files.write_model_files(checkout, changed)


def result_of(asked: JsonValue) -> JsonValue:
    """The agent's result of a round, as `Asker.ask` gave it."""
    assert isinstance(asked, dict), "a round's task result is an object"
    return asked["result"]


def refusal_of(asked: JsonValue) -> str | None:
    """Why the rules refused the result of a round that ended `unsatisfied`, as `Asker.ask`
    gave it; None when they kept it, or the round ended `satisfied`."""
    assert isinstance(asked, dict), "a round's task result is an object"
    refused = asked["refused"]
    return refused if isinstance(refused, str) else None


def named_again(result: JsonValue, *, of: str) -> dict[str, str]:
    """The pieces an `after` turn's result names to do again (its `again` entries, each
    `{piece, instruction}`), with their instructions: several for one piece are joined. A result
    without `again` names none; one whose `again` has another shape fails the run
    (`_again_refused`)."""
    if refused := _again_refused(result, of=of):
        raise invalid(refused)
    entries = _again_entries(result)
    assert isinstance(entries, list), "`_again_refused` keeps only a list"
    again: dict[str, str] = {}
    for entry in entries:
        match entry:
            case {"piece": str(piece), "instruction": str(instruction)}:
                again[piece] = f"{again[piece]}\n\n{instruction}" if piece in again else instruction
            case other:
                raise AssertionError(f"`_again_refused` kept {other!r}")
    return again


def _again_entries(result: JsonValue) -> JsonValue:
    return result.get("again", []) if isinstance(result, dict) else []


def _again_refused(result: JsonValue, *, of: str) -> str | None:
    """Why the result's `again` is not a list of pieces, each with an instruction; None when it
    is, or when the result has none. A rule of the result (`_result_rules`)."""
    entries = _again_entries(result)
    if not isinstance(entries, list):
        return f"An agent of {of} gave `again` as {entries!r}, not as a list."
    for entry in entries:
        match entry:
            case {"piece": str(), "instruction": str()}:
                pass
            case _:
                return (
                    f"An agent of {of} named {entry!r} to do again, not a piece with an "
                    "instruction."
                )
    return None


def unknown_refused(named: Iterable[str], pieces: Sequence[str], *, of: str) -> str | None:
    """Why the pieces `named` to do again are not all of the part's `pieces` with a file of
    their own; None when they are. A rule of the result (`_result_rules`)."""
    unknown = [piece for piece in named if piece not in pieces]
    if not unknown:
        return None
    return (
        f"An agent of {of} named {', '.join(unknown)} to do again, but a piece to do again is "
        f"one of its part's pieces with a file of its own: {', '.join(pieces) or 'it has none'}."
    )


def carry_refused(
    result: JsonValue, part: PartRef, facts: ModelFacts | None, name: str
) -> str | None:
    """Why MAGE cannot carry the requests the result of the piece of work `name` makes, asked by
    `part`, by the model's `facts`; None when it can, when the result makes none, or when the
    facts could not be read (None): then the exact checks answer with what does not read, as for
    a result that asks nothing, and the requests are held once the model reads (`mtk-r1u.66`). A
    rule of the result (`_result_rules`)."""
    if not asks(result) or facts is None:
        return None
    assert isinstance(result, dict), "a result that asks is an object"
    try:
        asked_in(result, part, facts)
    except ValueError as refused:
        return f"The piece of work {name} made a request MAGE cannot carry: {refused}"
    return None


def _turn_failed(message_id: str, error: Exception) -> RunFailure:
    """A piece of work that raised what neither the model service nor a tool of MAGE's named:
    it fails, by the error's class, and blames no one."""
    return RunFailure(
        RunError(
            "turn-failed",
            f"The piece of work {message_id} raised {type(error).__name__}, which neither the "
            "model service nor a tool of MAGE's named.",
        )
    )


def _thread(run_id: RunId, one: Pass, part: PartRef) -> str:
    """The part's conversation: the same for every stage at the part, unless the pass has
    conversations of its own. The root is one part throughout, named or not."""
    shown = ROOT if part.is_root else part.path
    return f"{run_id}/{shown}" if one.share_conversation else f"{run_id}/{one.name}/{shown}"


def asks(result: JsonValue) -> bool:
    """Whether a turn's result makes requests: `requests` there and not empty."""
    return isinstance(result, dict) and result.get("requests", []) != []
