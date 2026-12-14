"""The gate's rounds (ADR 0041): a turn's checks, which of their problems are the turn's, the
refusals of its result, the obligations it may leave open, and the facts its review is given.
"""

from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath

from mage_core.agents import CheckReport, Opened
from mage_core.json import JsonValue
from mage_core.modelstore import ModelStore, ModelVersionId
from mage_core.repositories import RepositoryId, RepositoryStore
from mage_core.runfiles import MAX_EXAMPLES, FrozenIndex, RunFiles
from mage_core.runs import DeriveRequest, RunId
from mage_core.specs import SPEC_SUFFIXES
from mage_core.sysml import ModelFacts, SysmlDocument, SysmlTool

from mage_modeling.checks import Problem, check_report
from mage_modeling.derivation.checking import Checks, collect_owed_items, found
from mage_modeling.derivation.invalidation import FileOwnershipExemptions
from mage_modeling.derivation.model_files import gated_path
from mage_modeling.derivation.names import SPEC_FILES, PartCall
from mage_modeling.derivation.plan import Plan
from mage_modeling.derivation.reads import ids_before, published_facts, repository_folder
from mage_modeling.derivation.turn_evidence import Evidence
from mage_modeling.derivation.writing import Writable
from mage_modeling.evidence import (
    GRADING_CAN_CHANGE_TITLE,
    GRADING_CHECKS_TITLE,
    GRADING_EVIDENCE_TITLE,
    render_can_change,
)
from mage_modeling.gate import refused, result_problems, split, verdict
from mage_modeling.owed import RECORD_SUFFIX, owed_codes, record_path, record_text
from mage_modeling.owed_items import render_owed_items
from mage_modeling.problems import render_owned
from mage_modeling.recipe import PartRef, Pass, Turn
from mage_modeling.specs.layout import FILL
from mage_modeling.specs.opened import open_statements


class Gate:
    """MAGE's gate on a turn's rounds, and what the turn's agent and review are given of it: over
    the model store, the run's files, the SysML tool and the repositories, with the exact checks,
    what a turn may write and the turn's evidence."""

    def __init__(
        self,
        models: ModelStore,
        files: RunFiles,
        sysml: SysmlTool,
        repositories: RepositoryStore,
        checks: Checks,
        writable: Writable,
        evidence: Evidence,
    ) -> None:
        self._models = models
        self._files = files
        self._sysml = sysml
        self._repositories = repositories
        self._checks = checks
        self._writable = writable
        self._evidence = evidence

    def for_plan(self, plan: Plan) -> Gate:
        """Return a `Gate` whose checks use `plan`, sharing all ports and caches."""
        checks = self._checks.for_plan(plan)
        if checks is self._checks:
            return self
        return Gate(
            self._models,
            self._files,
            self._sysml,
            self._repositories,
            checks,
            self._writable,
            self._evidence,
        )

    def for_request(self, request: DeriveRequest) -> Gate:
        """Return a `Gate` whose checks use the `Plan` truncated to `request`."""
        checks = self._checks.for_request(request)
        if checks is self._checks:
            return self
        return Gate(
            self._models,
            self._files,
            self._sysml,
            self._repositories,
            checks,
            self._writable,
            self._evidence,
        )

    def with_invalidated(
        self,
        invalidated: Mapping[str, tuple[str, ...]] | None,
        *,
        test_only_parts: tuple[str, ...] | None = None,
    ) -> Gate:
        """Return a `Gate` whose checks use `invalidated`, sharing all ports and caches."""
        checks = self._checks.with_invalidated(invalidated, test_only_parts=test_only_parts)
        if checks is self._checks:
            return self
        return Gate(
            self._models,
            self._files,
            self._sysml,
            self._repositories,
            checks,
            self._writable,
            self._evidence,
        )

    async def _turn_exemptions(
        self,
        checks: Checks,
        one: Pass,
        repository_id: RepositoryId | None,
        run_id: RunId | None,
        seed_version: ModelVersionId | None,
        checkout: Path,
    ) -> FileOwnershipExemptions:
        if checks.invalidated is None or repository_id is None or run_id is None:
            return FileOwnershipExemptions(frozenset(), frozenset())
        checkout_docs = await self._files.model_files(checkout)
        checkout_texts = await self._files.texts(checkout, SPEC_SUFFIXES)
        return await checks.exemptions_for(
            one,
            repository_id,
            run_id,
            seed_version=seed_version,
            checkout_documents=checkout_docs,
            checkout_texts=checkout_texts,
        )

    async def verify(
        self,
        call: PartCall,
        run_id: RunId,
        one: Pass,
        turn: Turn,
        part: PartRef,
        pieces: Sequence[str],
        name: str,
        again: list[str] | None,
        result: JsonValue,
        *,
        own_requests: tuple[Mapping[str, JsonValue], ...] = (),
    ) -> JsonValue:
        """MAGE's gate on the turn `name`, which ended with `result`, and whose rounds so far
        named `again` (None: its result type has no `again`), as `found` gives it: the message
        `""` to merge it, else the message of its next correction round (`gate.verdict`, over the
        same checks as the agent's own tool, with each wait for a piece held to `again`; then
        `gate.result_problems` for the result's own words). `own_requests` are the requests the
        turn was given as its own, as `Asked` JSON: the `ScaffoldInput.own_requests` of the
        round's refusals. Each sentence the turn's `refusals` give of the result (over the model
        as the round's end completes it, and not run while the model has errors) sends the turn
        back too, in a section after the gate's own (`gate.refused`)."""
        repository_id = call.repository_id
        checks = self._checks.for_request(call.request).with_invalidated(
            call.invalidated, test_only_parts=call.test_only_parts
        )
        frozen = await self._files.freeze(repository_id, run_id)
        run_dir = await self._files.run_dir(repository_id, run_id)
        checkout = await self._models.open_turn(repository_id, run_id, name)
        exemptions = await self._turn_exemptions(
            checks, one, repository_id, run_id, call.seed_version, checkout.folder
        )
        problems, facts, documents = await checks.turn_checks(
            turn,
            one,
            part,
            pieces,
            frozen,
            await ids_before(
                self._models, self._sysml, repository_id, run_id, seed_version=call.seed_version
            ),
            folder=await repository_folder(self._repositories, repository_id, run_id),
            checkout=checkout.folder,
            waits=None if again is None else frozenset(again),
            result=result,
            published=await published_facts(
                self._models,
                self._sysml,
                repository_id,
                run_id,
                turn,
                seed_version=call.seed_version,
            ),
            run_id=run_id,
            run_dir=run_dir,
            exempt_files=exemptions.exempted_files,
            ids_removable=exemptions.ids_removable,
            exempt_elements=exemptions.exempt_elements,
            repository_id=repository_id,
            seed_version=call.seed_version,
        )
        decision, message = verdict(
            problems,
            packages=_packages(facts),
            part_path=gated_path(part, documents),
            writable=await self._writable.agent_writable(turn, part, one, pieces, checkout.folder),
            again=None if again is None else frozenset(again),
            pointers=turn.pointers,
        )
        words = result_problems(result, documents)
        sentences = (
            await self._refusals(turn, part, frozen, documents, facts, result, own_requests)
            if facts is not None  # the gate's own errors come first
            else ()
        )
        sections = ([message] if decision == "back" else []) + list(words)
        if sentences:
            sections.append(refused(sentences))
        return found("\n\n".join(sections), problems, (*words, *sentences))

    async def _refusals(
        self,
        turn: Turn,
        part: PartRef,
        frozen: FrozenIndex,
        documents: Sequence[SysmlDocument],
        facts: ModelFacts,
        result: JsonValue,
        own_requests: tuple[Mapping[str, JsonValue], ...],
    ) -> tuple[str, ...]:
        """What each of the turn's `refusals` says of the round's `result`, over the model as the
        end of the round completes it (`documents` and `facts` as `turn_checks` gave them):
        the sentences that send the turn back, in the order of the refusals."""
        if not turn.refusals:
            return ()
        given = await self._writable.scaffold_input(
            turn, part, frozen, documents, facts, result, own_requests=own_requests
        )
        return tuple(sentence for refusal in turn.refusals for sentence in refusal(given))

    async def check_turn_report(
        self,
        turn: Turn,
        one: Pass,
        part: PartRef,
        pieces: Sequence[str],
        frozen: FrozenIndex,
        ids_before: Mapping[str, str],
        folder: str,
        checkout: Path,
        *,
        published: ModelFacts | None = None,
        tlc: bool = True,
        run_id: RunId | None = None,
        run_dir: Path | None = None,
        repository_id: RepositoryId | None = None,
        seed_version: ModelVersionId | None = None,
    ) -> CheckReport:
        """A turn's exact checks over its checkout, rendered alongside structured problems."""
        exemptions = await self._turn_exemptions(
            self._checks, one, repository_id, run_id, seed_version, checkout
        )
        problems, _, _ = await self._checks.turn_checks(
            turn,
            one,
            part,
            pieces,
            frozen,
            ids_before,
            folder=folder,
            checkout=checkout,
            published=published,
            early=True,
            tlc=tlc,
            run_id=run_id,
            run_dir=run_dir,
            exempt_files=exemptions.exempted_files,
            ids_removable=exemptions.ids_removable,
            exempt_elements=exemptions.exempt_elements,
            repository_id=repository_id,
            seed_version=seed_version,
        )
        # a specification's obligations wait while it is not valid (mtk-dq6.49)
        return check_report(
            problems,
            staged=turn.generates is not None,
            pointers=turn.pointers,
        )

    async def check_turn(
        self,
        turn: Turn,
        one: Pass,
        part: PartRef,
        pieces: Sequence[str],
        frozen: FrozenIndex,
        ids_before: Mapping[str, str],
        folder: str,
        checkout: Path,
        *,
        published: ModelFacts | None = None,
        tlc: bool = True,
        run_id: RunId | None = None,
        run_dir: Path | None = None,
        repository_id: RepositoryId | None = None,
        seed_version: ModelVersionId | None = None,
    ) -> str:
        """A turn's exact checks over its checkout, rendered: the agent's `run_exact_checks`
        (see `turn_checks`), stopped early where a base cfg does not hold; without `tlc`, what
        the agent is told after each write: the same checks with the modules read (SANY) and no
        run of TLC."""
        return (
            await self.check_turn_report(
                turn,
                one,
                part,
                pieces,
                frozen,
                ids_before,
                folder,
                checkout,
                published=published,
                tlc=tlc,
                run_id=run_id,
                run_dir=run_dir,
                repository_id=repository_id,
                seed_version=seed_version,
            )
        ).text

    async def owed_items(
        self,
        turn: Turn,
        one: Pass,
        part: PartRef,
        pieces: Sequence[str],
        frozen: FrozenIndex,
        ids_before: Mapping[str, str],
        folder: str,
        checkout: Path,
        *,
        published: ModelFacts | None = None,
        category: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
        example_offset: int = 0,
        example_limit: int | None = MAX_EXAMPLES,
        repository_id: RepositoryId | None = None,
        run_id: RunId | None = None,
        seed_version: ModelVersionId | None = None,
    ) -> str:
        """Cache-independent pre-TLC owed items for `checkout`, rendered as deterministic JSON."""
        exemptions = await self._turn_exemptions(
            self._checks, one, repository_id, run_id, seed_version, checkout
        )
        page = await collect_owed_items(
            self._checks,
            self._writable,
            turn,
            one,
            part,
            pieces,
            frozen,
            ids_before,
            folder,
            checkout,
            published=published,
            category=category,
            limit=limit,
            cursor=cursor,
            example_offset=example_offset,
            example_limit=example_limit,
            exempt_files=exemptions.exempted_files,
            ids_removable=exemptions.ids_removable,
            exempt_elements=exemptions.exempt_elements,
            repository_id=repository_id,
            seed_version=seed_version,
        )
        return render_owed_items(page)

    async def open_obligations(
        self,
        turn: Turn,
        one: Pass,
        part: PartRef,
        pieces: Sequence[str],
        frozen: FrozenIndex,
        ids_before: Mapping[str, str],
        folder: str,
        checkout: Path,
        not_kept: tuple[str, ...] = (),
        *,
        stage: str = "",
        turn_name: str = "",
        published: ModelFacts | None = None,
        run_id: RunId | None = None,
        run_dir: Path | None = None,
        repository_id: RepositoryId | None = None,
        seed_version: ModelVersionId | None = None,
    ) -> Opened:
        """What a turn's checkout still owes, stated open by code (`TurnRequest.open_obligations`):
        its problems as the gate reads them (`turn_checks`, `gate.split`), stated when each is
        of a code its stage may leave open (`owed.owed_codes`), and nothing stated otherwise,
        with the problems that may not be stated open as `blocking`. A specification turn states
        them in its own Fills (`opened.open_statements`; with `not_kept`, the files were put back,
        and the Fill says first that the agent's were not kept, and why); any other turn in the
        record of its stage beside its part's file (`owed.record_text`). `ends`: the gate finds
        none of the turn's own problems once they are stated (`mtk-dq6.55`)."""
        codes = owed_codes(stage, generates=turn.generates is not None)
        writable = await self._writable.agent_writable(turn, part, one, pieces, checkout)
        exemptions = await self._turn_exemptions(
            self._checks, one, repository_id, run_id, seed_version, checkout
        )

        async def mine() -> tuple[Problem, ...]:
            problems, facts, documents = await self._checks.turn_checks(
                turn,
                one,
                part,
                pieces,
                frozen,
                ids_before,
                folder=folder,
                checkout=checkout,
                published=published,
                run_id=run_id,
                run_dir=run_dir,
                exempt_files=exemptions.exempted_files,
                ids_removable=exemptions.ids_removable,
                exempt_elements=exemptions.exempt_elements,
                repository_id=repository_id,
                seed_version=seed_version,
            )
            found = split(
                problems,
                packages=_packages(facts),
                part_path=gated_path(part, documents),
                writable=writable,
            )
            return found.mine

        owed = await mine()
        if turn.generates is None:
            if any(p.code not in codes for p in owed):
                blocking = [p for p in owed if p.code not in codes]
                return Opened(
                    (), False, tuple(f"{p.code} {p.where}: {p.message}" for p in blocking)
                )
            path = record_path(part.path, turn_name.rsplit("/", 1)[-1])
            record = SysmlDocument(path, record_text(stage, owed))
            await self._files.write_model_files(checkout, (record,))
            return Opened(tuple(f"{p.code} {p.where}: {p.message}" for p in owed), not await mine())
        fills = [
            file
            for file in await self._files.texts(checkout, SPEC_FILES)
            if file.path.endswith(FILL) and _may_write(file.path, writable)
        ]
        stated = open_statements(owed, fills, not_kept=not_kept) if fills else None
        if stated is None:
            blocking = [p for p in owed if p.code not in codes] or list(owed)
            return Opened((), False, tuple(f"{p.code} {p.where}: {p.message}" for p in blocking))
        await self._files.write_model_files(checkout, stated)
        return Opened(tuple(f"{p.code} {p.where}: {p.message}" for p in owed), not await mine())

    async def clear_record(self, part: PartRef, stage: str, name: str, checkout: Path) -> None:
        """Empties the record of what the turn `name` left open when it last ended, if there is
        one: every turn is held to every obligation until it ends (`mtk-dq6.55`)."""
        path = record_path(part.path, name.rsplit("/", 1)[-1])
        found = await self._files.texts(checkout, (RECORD_SUFFIX,))
        if any(file.path == path for file in found):
            await self._files.write_model_files(
                checkout, (SysmlDocument(path, record_text(stage, ())),)
            )

    async def review_facts(
        self,
        turn: Turn,
        one: Pass,
        part: PartRef,
        pieces: Sequence[str],
        frozen: FrozenIndex,
        ids_before: Mapping[str, str],
        folder: str,
        checkout: Path,
        *,
        published: ModelFacts | None = None,
        run_id: RunId | None = None,
        run_dir: Path | None = None,
        repository_id: RepositoryId | None = None,
        seed_version: ModelVersionId | None = None,
    ) -> str:
        """What the review of the turn is handed about its checkout (the text of
        `AgentRunner.run_turn`'s `review_facts`): MAGE's exact checks over the checkout as
        the gate reads them (`turn_checks`, with the scaffolds applied in memory), divided by
        whose file each problem lies in as the gate divides them (`gate.split`: the problems the
        turn is sent back for are the agent's; the rest are set aside), then, for a turn that is
        given evidence, the evidence as `graph_evidence` gives it now (`evidence`), stopped
        early where a base cfg does not hold, as the agent's own checks are."""
        exemptions = await self._turn_exemptions(
            self._checks, one, repository_id, run_id, seed_version, checkout
        )
        problems, facts, documents = await self._checks.turn_checks(
            turn,
            one,
            part,
            pieces,
            frozen,
            ids_before,
            folder=folder,
            checkout=checkout,
            published=published,
            early=True,
            run_id=run_id,
            run_dir=run_dir,
            exempt_files=exemptions.exempted_files,
            ids_removable=exemptions.ids_removable,
            exempt_elements=exemptions.exempt_elements,
            repository_id=repository_id,
            seed_version=seed_version,
        )
        writable = await self._writable.agent_writable(turn, part, one, pieces, checkout)
        found = split(
            problems,
            packages=_packages(facts),
            part_path=gated_path(part, documents),
            writable=writable,
        )
        can_change = render_can_change(writable, _fixed(published, writable), system=part.is_root)
        sections = [
            f"{GRADING_CHECKS_TITLE}\n{render_owned(found.mine, found.set_aside)}",
            f"{GRADING_CAN_CHANGE_TITLE}\n{can_change}",
        ]
        if turn.evidence and (
            evidence := await self._evidence.evidence(turn, part, frozen, folder, checkout)
        ):
            sections.append(f"{GRADING_EVIDENCE_TITLE}\n{evidence}")
        return "\n\n".join(sections)


def _packages(facts: ModelFacts | None) -> dict[str, str]:
    """The model's packages at its top, each with the file that declares it (the first, for a
    package declared in two files): where the gate finds the file of a problem at a qualified
    name. Empty without the facts."""
    packages: dict[str, str] = {}
    for element in facts.elements if facts is not None else ():
        if element.kind == "package" and "::" not in element.qualified_name:
            packages.setdefault(element.qualified_name, element.document)
    return packages


def _may_write(path: str, writable: Sequence[str]) -> bool:
    """Whether a pattern of `writable` lets the turn write `path` (as `"/" + path`)."""
    return any(PurePosixPath(f"/{path}").full_match(pattern) for pattern in writable)


def _fixed(published: ModelFacts | None, writable: Sequence[str]) -> tuple[str, ...] | None:
    """For a turn that keeps what the run published (`published`, its facts), the files the turn
    may write (`writable`) that hold some of it, by path; None for a turn that keeps nothing."""
    if published is None:
        return None
    held = {f"/{element.document}" for element in published.elements}
    return tuple(
        path
        for path in sorted(held)
        if any(PurePosixPath(path).full_match(pattern) for pattern in writable)
    )
