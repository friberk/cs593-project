"""The checks' input: the exact checks over a turn's checkout and over the whole draft, with
what each is given, and a check's task result.
"""

import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Literal

from mage_core.index.excerpt import FileReader
from mage_core.index.graph import CodeGraph
from mage_core.json import JsonValue
from mage_core.modelstore import ModelStore, ModelVersionId
from mage_core.repositories import RepositoryId, RepositoryStore
from mage_core.runfiles import MAX_EXAMPLES, FrozenIndex, RunFiles, relation_examples
from mage_core.runs import DeriveRequest, RunId
from mage_core.specs import SPEC_SUFFIXES, SpecFile
from mage_core.sysml import (
    ElementKind,
    ModelFacts,
    RenderedView,
    SysmlDocument,
    SysmlProblem,
    SysmlTool,
)

from mage_modeling.cases import is_verification_file, system_of
from mage_modeling.checks import (
    SPEC_LIBRARIES,
    CheckInput,
    Problem,
    exact_checks,
    exact_problems_digest,
    normalized_problems_digest,
    render,
    structured_problems,
)
from mage_modeling.crossings import PartCrossings
from mage_modeling.derivation.invalidation import (
    FileOwnershipExemptions,
    file_ownership_exemptions,
)
from mage_modeling.derivation.model_files import gated_path, pieced, pieces_of
from mage_modeling.derivation.names import SPEC_FILES, definition_of, text
from mage_modeling.derivation.part_graph import part_crossings, part_separations, part_ways_of
from mage_modeling.derivation.plan import Plan, crosses, separates
from mage_modeling.derivation.reads import (
    case_inputs,
    ids_before,
    last_published_snapshot,
    pairs_of,
    read_model,
    rendered_views,
    repository_folder,
    seed_snapshot,
)
from mage_modeling.derivation.spec_readings import SpecChecks
from mage_modeling.derivation.writing import Writable
from mage_modeling.kept import as_published
from mage_modeling.kinds import KIND_NEEDS
from mage_modeling.owed import RECORD_SUFFIX, stated_places
from mage_modeling.owed_items import OwedItemsPage, build_owed_items
from mage_modeling.owed_ways import PartWays
from mage_modeling.problems import places
from mage_modeling.recipe import PartRef, Pass, Turn
from mage_modeling.specs import SpecInputs
from mage_modeling.ties import PartPairs, Separations, parts_with_pieces, wait_problems


class Checks:
    """The exact checks over a turn's checkout and over the whole draft, with what each is
    given: over the model store, the run's files, the SysML tool, the repositories and the file
    reader, as the plan decides of each pass, with the specifications' checks and what a turn may
    write."""

    def __init__(
        self,
        models: ModelStore,
        files: RunFiles,
        sysml: SysmlTool,
        repositories: RepositoryStore,
        reader: FileReader,
        plan: Plan,
        spec_checks: SpecChecks,
        writable: Writable,
        *,
        invalidated: Mapping[str, tuple[str, ...]] | None = None,
        test_only_parts: tuple[str, ...] = (),
    ) -> None:
        self._models = models
        self._files = files
        self._sysml = sysml
        self._repositories = repositories
        self._reader = reader
        self._plan = plan
        self._spec_checks = spec_checks
        self._writable = writable
        self._invalidated = invalidated
        self._test_only_parts = test_only_parts

    @property
    def invalidated(self) -> Mapping[str, tuple[str, ...]] | None:
        """Per-pass invalidated part definitions for an incremental run, or None on full runs."""
        return self._invalidated

    def for_plan(self, plan: Plan) -> Checks:
        """Return a `Checks` bound to `plan`, sharing all ports and caches."""
        if plan is self._plan:
            return self
        return Checks(
            self._models,
            self._files,
            self._sysml,
            self._repositories,
            self._reader,
            plan,
            self._spec_checks,
            self._writable,
            invalidated=self._invalidated,
            test_only_parts=self._test_only_parts,
        )

    def with_invalidated(
        self,
        invalidated: Mapping[str, tuple[str, ...]] | None,
        *,
        test_only_parts: tuple[str, ...] | None = None,
    ) -> Checks:
        """Return a `Checks` bound to `invalidated` (and optional `test_only_parts`)."""
        effective_test_only = self._test_only_parts if test_only_parts is None else test_only_parts
        if invalidated == self._invalidated and effective_test_only == self._test_only_parts:
            return self
        return Checks(
            self._models,
            self._files,
            self._sysml,
            self._repositories,
            self._reader,
            self._plan,
            self._spec_checks,
            self._writable,
            invalidated=invalidated,
            test_only_parts=effective_test_only,
        )

    async def exemptions_for(
        self,
        one: Pass,
        repository_id: RepositoryId,
        run_id: RunId,
        *,
        seed_version: ModelVersionId | None = None,
        checkout_documents: Sequence[SysmlDocument] = (),
        checkout_texts: Sequence[SpecFile] = (),
    ) -> FileOwnershipExemptions:
        """Compute pass-scoped `FileOwnershipExemptions` against the last published/seeded model."""
        if self._invalidated is None:
            return FileOwnershipExemptions(frozenset(), frozenset())
        pub_docs, pub_texts, pub_facts = await last_published_snapshot(
            self._models, self._sysml, repository_id, run_id, seed_version=seed_version
        )
        if pub_facts is None:
            return FileOwnershipExemptions(frozenset(), frozenset())
        all_model_files = {d.path for d in checkout_documents} | {d.path for d in pub_docs}
        return file_ownership_exemptions(
            self._invalidated,
            pub_facts,
            (*pub_texts, *checkout_texts),
            model_files=all_model_files,
            include_verdicts=(one.name == "verdicts"),
            pass_name=one.name,
            test_only_parts=self._test_only_parts,
        )

    def for_request(self, request: DeriveRequest) -> Checks:
        """Return a `Checks` whose `Plan` is truncated to `request`."""
        return self.for_plan(self._plan.for_request(request))

    async def final_checks(
        self,
        repository_id: RepositoryId,
        run_id: RunId,
        one: Pass,
        *,
        seed_version: ModelVersionId | None = None,
    ) -> JsonValue:
        """The exact checks over the whole draft, rendered (`""` when there is no problem), with the
        digest of their problems (`found`). In a
        pass that has a turn with ties, they hold the ties of every part with pieces; the views
        of the model are rendered for them, here, where the checks run. A wait for a piece that
        any part with pieces still states is `wait-unnamed`: every turn has ended."""
        documents = await self._models.documents(repository_id, run_id)
        frozen = await self._files.freeze(repository_id, run_id)
        errors, facts = await read_model(self._sysml, documents)
        pairs = (
            await pairs_of(self._files, facts, documents, frozen, only=None)
            if facts is not None and self._plan.holds_ties(one)
            else None
        )
        model_files = frozenset(document.path for document in documents)
        crossings = (
            await part_crossings(self._files, facts, model_files, frozen, only=None)
            if facts is not None and self._plan.holds_crossings(one)
            else None
        )
        separations = (
            await part_separations(self._files, facts, model_files, frozen, only=None)
            if facts is not None and self._plan.holds_separations(one)
            else None
        )
        held = self._plan.held(one)
        folder = await repository_folder(self._repositories, repository_id, run_id)
        test_reach, texts = await case_inputs(
            self._files, self._reader, facts, documents, frozen, held, folder
        )
        run_dir = await self._files.run_dir(repository_id, run_id)
        draft_texts = await self._models.texts(repository_id, run_id, suffixes=SPEC_SUFFIXES)
        exemptions = await self.exemptions_for(
            one,
            repository_id,
            run_id,
            seed_version=seed_version,
            checkout_documents=documents,
            checkout_texts=draft_texts,
        )
        generator = self._plan.generator(one)
        specifications = (
            None
            if self._invalidated is not None and generator is None
            else await self._spec_checks.spec_inputs(
                await self._models.texts(repository_id, run_id, suffixes=SPEC_FILES),
                facts,
                frozen,
                folder,
                generator=generator,
                within=None,
                run_id=run_id,
                run_dir=run_dir,
                piece_slug=f"final-{one.name}",
            )
        )
        ways = await part_ways_of(self._files, self._reader, facts, frozen, held, folder, only=None)
        graph = await self._files.code_graph(frozen) if facts is not None else None
        problems = _exact(
            errors,
            facts,
            documents,
            frozen,
            await ids_before(
                self._models, self._sysml, repository_id, run_id, seed_version=seed_version
            ),
            part=None,
            own_agent_pieces=frozenset(),
            pairs=pairs,
            held=held,
            test_reach=test_reach,
            texts=texts,
            rendered=await rendered_views(self._sysml, facts, documents),
            specifications=specifications,
            crossings=crossings,
            separations=separations,
            stated_open=stated_places(
                (f.path, f.text)
                for f in await self._models.texts(repository_id, run_id, suffixes=(RECORD_SUFFIX,))
            ),
            ways=ways,
            graph=graph,
            ids_removable=exemptions.ids_removable,
            exempt_files=exemptions.exempted_files,
            exempt_elements=exemptions.exempt_elements,
        )
        if self._invalidated is not None:
            seed_docs, _, seed_facts = await seed_snapshot(
                self._models, self._sysml, repository_id, seed_version
            )
            problems = _filter_seeded_later_problems(
                problems,
                one,
                facts,
                model_files,
                self._invalidated,
                seed_facts=seed_facts,
                seed_documents=seed_docs or None,
                documents=documents,
            )
        if facts is not None:  # once its turn has ended, a wait names no piece to be done again
            model_files = frozenset(document.path for document in documents)
            waiting = [
                problem
                for part in sorted(parts_with_pieces(facts, model_files))
                for problem in wait_problems(facts, part, frozenset())
            ]
            problems = _sorted((*problems, *waiting))
        return found(render(problems) if problems else "", problems)

    async def turn_checks(
        self,
        turn: Turn,
        one: Pass,
        part: PartRef,
        pieces: Sequence[str],
        frozen: FrozenIndex,
        ids_before: Mapping[str, str],
        *,
        folder: str,
        checkout: Path,
        waits: frozenset[str] | None = None,
        result: JsonValue = None,
        published: ModelFacts | None = None,
        early: bool = False,
        tlc: bool | Literal["none"] = True,
        cached_tlc: bool = True,
        run_id: RunId | None = None,
        run_dir: Path | None = None,
        exempt_files: frozenset[str] = frozenset(),
        ids_removable: frozenset[str] = frozenset(),
        exempt_elements: frozenset[str] | None = None,
        repository_id: RepositoryId | None = None,
        seed_version: ModelVersionId | None = None,
    ) -> tuple[tuple[Problem, ...], ModelFacts | None, tuple[SysmlDocument, ...]]:
        """The exact checks of the turn `turn` of the pass `one`, over its own checkout: the one
        function the agent's tool and MAGE's gate both run. They are the whole model's at the
        root, the part's own elsewhere, with its pieces' files as the pieces handed to agents of
        their own, with the ties of its part's pieces for a turn with `ties`, the duties the pass
        holds, the cited files read from the repository's `folder`, and the turn's writable
        patterns (`_writable` with the `pieces` the part flow knew); with `waits`, the pieces the
        turn's result names in `again` (None for the agent's own tool, which has no result),
        each wait the part states is held to them (`wait_problems`); with `published`, the facts
        of the run's last published version (`_published`), what it holds is kept as the turn's
        `keeps` says (`kept`). They judge the model as the end of the round completes it: the
        turn's scaffolds applied in memory (`scaffolded`), given the round's `result` at the gate
        and `{}` in the agent's own tool, which has none yet; an edit the tool refused is an
        `invalid` problem. Nothing is written. They return the problems, the model's facts (None
        when OpenSysML reports errors, and the checks that need them did not run) and the
        documents checked, scaffolded. With `early` (the agent's own tool and what its review is
        handed, never the gate), a part whose base cfg does not hold is not checked under its
        other cfgs in that round (`_part_runs`). Without `tlc` (after a write), the modules are
        read and TLC is not run: a part has only the runs kept for its files, or none."""
        documents = await self._files.model_files(checkout)
        errors, facts = await read_model(self._sysml, documents)
        refused: tuple[Problem, ...] = ()
        if facts is not None and turn.scaffolds:  # as the end of the round will complete it
            documents, facts, refused = await self._writable.scaffolded(
                turn, turn.scaffolds, part, frozen, documents, facts, result
            )
        own_agent = frozenset(f"{piece}::{piece}" for piece in pieces_of(part, documents))
        pairs = (
            await pairs_of(self._files, facts, documents, frozen, only=definition_of(part))
            if turn.ties and facts is not None
            else None
        )
        model_files = frozenset(document.path for document in documents)
        crossings = (
            await part_crossings(self._files, facts, model_files, frozen, only=definition_of(part))
            if facts is not None and crosses(turn, is_root=part.is_root)
            else None
        )
        separations = (
            await part_separations(
                self._files, facts, model_files, frozen, only=pieced(part, documents)
            )
            if facts is not None and separates(turn)
            else None
        )
        held = self._plan.held(one)
        test_reach, texts = await case_inputs(
            self._files, self._reader, facts, documents, frozen, held, folder
        )
        generator = turn.generates or self._plan.generator(one)
        specifications = (
            None
            if self._invalidated is not None and generator is None
            else await self._spec_checks.spec_inputs(
                await self._files.texts(checkout, SPEC_FILES),
                facts,
                frozen,
                folder,
                generator=generator,
                within=None if part.is_root else part.path,
                own_part=part if turn.generates is not None else None,
                early=early,
                tlc=tlc,
                cached_tlc=cached_tlc,
                run_id=run_id,
                run_dir=run_dir,
                piece_slug=part.path,
            )
        )
        ways = (
            ()
            if part.is_root  # the system has no code of its own
            else await part_ways_of(
                self._files,
                self._reader,
                facts,
                frozen,
                held,
                folder,
                only=definition_of(part),
            )
        )
        graph = await self._files.code_graph(frozen) if facts is not None else None
        problems = _exact(
            errors,
            facts,
            documents,
            frozen,
            ids_before,
            part=None if part.is_root else definition_of(part),
            own_agent_pieces=own_agent,
            pairs=pairs,
            held=held,
            test_reach=test_reach,
            texts=texts,
            writable=await self._writable.agent_writable(turn, part, one, pieces, checkout),
            published=published,
            keeps=None if published is None else turn.keeps,
            specifications=specifications,
            crossings=crossings,
            separations=separations,
            stated_open=stated_places(
                (f.path, f.text) for f in await self._files.texts(checkout, (RECORD_SUFFIX,))
            ),
            ways=ways,
            graph=graph,
            ids_removable=ids_removable,
            exempt_files=exempt_files,
            exempt_elements=exempt_elements,
        )
        if self._invalidated is not None:
            seed_docs: tuple[SysmlDocument, ...] = ()
            seed_facts: ModelFacts | None = None
            if repository_id is not None and seed_version is not None:
                seed_docs, _, seed_facts = await seed_snapshot(
                    self._models, self._sysml, repository_id, seed_version
                )
            elif published is not None:
                seed_facts = published
            problems = _filter_seeded_later_problems(
                problems,
                one,
                facts,
                model_files,
                self._invalidated,
                seed_facts=seed_facts,
                seed_documents=seed_docs or None,
                documents=documents,
            )
        problems = _sorted((*problems, *refused))
        if waits is not None and facts is not None:
            unnamed = wait_problems(facts, definition_of(part), waits)
            problems = _sorted((*problems, *unnamed))
        return problems, facts, tuple(documents)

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
        writable: Writable | None = None,
        published: ModelFacts | None = None,
        own_requests: tuple[Mapping[str, JsonValue], ...] = (),
        category: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
        example_offset: int = 0,
        example_limit: int | None = MAX_EXAMPLES,
        exempt_files: frozenset[str] = frozenset(),
        ids_removable: frozenset[str] = frozenset(),
        exempt_elements: frozenset[str] | None = None,
        repository_id: RepositoryId | None = None,
        seed_version: ModelVersionId | None = None,
    ) -> OwedItemsPage:
        """Cache-independent pre-TLC `owed_items` page for a turn's checkout."""
        problems, facts, documents = await self.turn_checks(
            turn,
            one,
            part,
            pieces,
            frozen,
            ids_before,
            folder=folder,
            checkout=checkout,
            published=published,
            tlc=False,
            cached_tlc=False,
            exempt_files=exempt_files,
            ids_removable=ids_removable,
            exempt_elements=exempt_elements,
            repository_id=repository_id,
            seed_version=seed_version,
        )
        writer = self._writable if writable is None else writable
        raw_model_files = await self._files.model_files(checkout)
        raw_spec_files = await self._files.texts(checkout, SPEC_FILES)
        record_files = await self._files.texts(checkout, (RECORD_SUFFIX,))
        agent_writable = await writer.agent_writable(turn, part, one, pieces, checkout)
        refusal_sentences: tuple[str, ...] = ()
        if facts is not None and turn.refusals:
            scaffold_input = await writer.scaffold_input(
                turn, part, frozen, documents, facts, {}, own_requests=own_requests
            )
            refusal_sentences = tuple(
                sentence for refusal in turn.refusals for sentence in refusal(scaffold_input)
            )
        graph = await self._files.code_graph(frozen)
        has_again = "again" in getattr(turn.result_type, "model_fields", {})
        return build_owed_items(
            problems,
            facts=facts,
            documents=documents,
            part_path=gated_path(part, documents),
            writable=agent_writable,
            checkout_files=(*raw_model_files, *raw_spec_files),
            generates=turn.generates is not None,
            has_again=has_again,
            record_files=record_files,
            refusal_sentences=refusal_sentences,
            frozen_code=frozen.code,
            frozen_tests=frozen.tests,
            graph_relations=relation_examples(graph),
            category=category,
            limit=limit,
            cursor=cursor,
            example_offset=example_offset,
            example_limit=example_limit,
        )


async def collect_owed_items(
    checks: Checks,
    writable: Writable,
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
    stage: str = "",
    own_requests: tuple[Mapping[str, JsonValue], ...] = (),
    category: str | None = None,
    limit: int = 50,
    cursor: str | None = None,
    example_offset: int = 0,
    example_limit: int | None = MAX_EXAMPLES,
    exempt_files: frozenset[str] = frozenset(),
    ids_removable: frozenset[str] = frozenset(),
    exempt_elements: frozenset[str] | None = None,
    repository_id: RepositoryId | None = None,
    seed_version: ModelVersionId | None = None,
) -> OwedItemsPage:
    """Deterministic async helper collecting a cache-independent pre-TLC `OwedItemsPage`."""
    _ = stage
    return await checks.owed_items(
        turn,
        one,
        part,
        pieces,
        frozen,
        ids_before,
        folder,
        checkout,
        writable=writable,
        published=published,
        own_requests=own_requests,
        category=category,
        limit=limit,
        cursor=cursor,
        example_offset=example_offset,
        example_limit=example_limit,
        exempt_files=exempt_files,
        ids_removable=ids_removable,
        exempt_elements=exempt_elements,
        repository_id=repository_id,
        seed_version=seed_version,
    )


def found(message: str, problems: Sequence[Problem], sentences: Sequence[str] = ()) -> JsonValue:
    """A check's task result: its message, and sorted-multiset digests of what it found (both
    exact `problems` and coordinate-normalized `normalized_problems`), preserving duplicate
    multiplicity so deduplicating `[p, p] -> [p]` changes both digests (ruling R42)."""
    structured = structured_problems(problems)
    return {
        "message": message,
        "problems": exact_problems_digest(structured, sentences),
        "normalized_problems": normalized_problems_digest(structured, sentences),
    }


def message(found: JsonValue) -> str:
    assert isinstance(found, dict), "a check's result is an object"
    return text(found["message"])


def digest_of(found: JsonValue) -> str:
    assert isinstance(found, dict), "a check's result is an object"
    return text(found["problems"])


def normalized_digest_of(found: JsonValue) -> str:
    assert isinstance(found, dict), "a check's result is an object"
    normalized = found.get("normalized_problems")
    return text(normalized) if normalized is not None else digest_of(found)


def _sorted(problems: Iterable[Problem]) -> tuple[Problem, ...]:
    """In the order the exact checks give theirs."""
    return tuple(sorted(problems, key=lambda p: (p.code, p.where, p.message)))


def _exact(
    errors: tuple[SysmlProblem, ...],
    facts: ModelFacts | None,
    documents: Sequence[SysmlDocument],
    frozen: FrozenIndex,
    ids_before: Mapping[str, str],
    *,
    part: str | None,
    own_agent_pieces: frozenset[str],
    pairs: tuple[PartPairs, ...] | None,
    held: frozenset[str],
    test_reach: Mapping[str, Mapping[str, int]] | None,
    texts: Mapping[str, str] | None,
    rendered: Mapping[str, RenderedView | str] | None = None,
    writable: tuple[str, ...] | None = None,
    published: ModelFacts | None = None,
    keeps: frozenset[ElementKind] | None = None,
    specifications: SpecInputs | None = None,
    crossings: tuple[PartCrossings, ...] | None = None,
    separations: tuple[Separations, ...] | None = None,
    stated_open: tuple[tuple[str, str], ...] = (),
    ways: tuple[PartWays, ...] | None = None,
    graph: CodeGraph | None = None,
    ids_removable: frozenset[str] = frozenset(),
    exempt_files: frozenset[str] = frozenset(),
    exempt_elements: frozenset[str] | None = None,
) -> tuple[Problem, ...]:
    return exact_checks(
        CheckInput(
            documents=tuple(documents),
            problems=errors,
            facts=facts,
            kept=frozen.kept,
            code=frozen.code,
            ids_before=ids_before,
            part=part,
            own_agent_pieces=own_agent_pieces,
            model_files=frozenset(document.path for document in documents),
            pairs=pairs,
            tests=frozen.tests,
            held=held,
            test_reach=test_reach,
            texts=texts,
            rendered=rendered,
            writable=writable,
            published=published,
            keeps=keeps,
            specifications=specifications,
            crossings=crossings,
            separations=separations,
            stated_open=stated_open,
            ways=ways,
            graph=graph,
            ids_removable=ids_removable,
            exempt_files=exempt_files,
            exempt_elements=exempt_elements,
        )
    )


_STAGE_ORDER: Mapping[str, int] = {
    "system": 0,
    "structure": 1,
    "behavior": 2,
    "verification": 3,
    "requirements": 4,
    "specification": 5,
    "verdicts": 6,
    "views": 7,
}
_SYSML_COMMENT_OR_STRING = re.compile(r'"(?:\\.|[^"\\])*"|/\*[\s\S]*?\*/|//[^\n]*')


def _strip_comments_and_strings(text_body: str) -> str:
    return _SYSML_COMMENT_OR_STRING.sub(
        lambda m: "" if m.group(0).startswith('"') else " ",
        text_body,
    )


def _library_matches(text_body: str, library: str) -> Counter[str]:
    stripped = _strip_comments_and_strings(text_body)
    pattern = re.compile(rf"(?:^|\W)(import\s+{re.escape(library)}\b|{re.escape(library)}::)")
    return Counter(m.group(1) for m in pattern.finditer(stripped))


def _seeded_library_only(
    library: str,
    seed_facts: ModelFacts,
    facts: ModelFacts,
    seed_doc_texts: Mapping[str, str] | None,
    documents: Sequence[SysmlDocument] | None,
) -> bool:
    if library not in seed_facts.libraries:
        return False
    seed_imports = Counter(
        imp
        for imp in seed_facts.imports
        if imp.imported == library or imp.imported.startswith(f"{library}::")
    )
    now_imports = Counter(
        imp
        for imp in facts.imports
        if imp.imported == library or imp.imported.startswith(f"{library}::")
    )
    if now_imports - seed_imports:
        return False
    if seed_doc_texts is not None and documents is not None:
        for doc in documents:
            seed_text = seed_doc_texts.get(doc.path)
            if seed_text == doc.text:
                continue
            now_counts = _library_matches(doc.text, library)
            if not now_counts:
                continue
            if seed_text is None or (now_counts - _library_matches(seed_text, library)):
                return False
        return True
    return bool(now_imports)


def _filter_seeded_later_problems(
    problems: tuple[Problem, ...],
    one: Pass,
    facts: ModelFacts | None,
    model_files: frozenset[str],
    invalidated: Mapping[str, tuple[str, ...]],
    *,
    seed_facts: ModelFacts | None = None,
    seed_documents: Sequence[SysmlDocument] | None = None,
    documents: Sequence[SysmlDocument] | None = None,
) -> tuple[Problem, ...]:
    """Suppress premature diagnostics ONLY on unchanged baseline-seeded later-pass entries."""
    pass_idx = _STAGE_ORDER.get(one.name)
    if pass_idx is None or pass_idx >= _STAGE_ORDER["verdicts"] or not problems:
        return problems
    packages = (
        {
            e.qualified_name: e.document
            for e in facts.elements
            if e.kind == "package" and "::" not in e.qualified_name
        }
        if facts is not None
        else {}
    )
    element_kinds: dict[str, ElementKind] = (
        {e.qualified_name: e.kind for e in facts.elements} if facts is not None else {}
    )
    later_files: set[str] = set()
    system = system_of(model_files)
    if system is not None:
        if pass_idx < _STAGE_ORDER["verdicts"]:
            later_files.add(f"{system}/Specifications.sysml")
        if pass_idx < _STAGE_ORDER["requirements"]:
            later_files.add(f"{system}/Requirements.sysml")
    if pass_idx < _STAGE_ORDER["verification"] and facts is not None and system is not None:
        ver_parts = invalidated.get("verification", ())
        if ver_parts:
            ver_files = file_ownership_exemptions(
                {"verification": ver_parts}, facts, model_files=model_files
            ).exempted_files
            later_files.update(path for path in ver_files if is_verification_file(path, system))
    seed_cases = {c.qualified_name: c for c in seed_facts.cases} if seed_facts is not None else {}
    now_cases = {c.qualified_name: c for c in facts.cases} if facts is not None else {}
    seed_doc_texts = (
        {d.path: d.text for d in seed_documents} if seed_documents is not None else None
    )
    now_doc_texts = {d.path: d.text for d in documents} if documents is not None else None

    kept: list[Problem] = []
    for problem in problems:
        if problem.code == "verification-early" and pass_idx < _STAGE_ORDER["requirements"]:
            if (
                seed_facts is not None
                and facts is not None
                and (sc := seed_cases.get(problem.where)) is not None
                and now_cases.get(problem.where) == sc
                and (
                    pass_idx >= _STAGE_ORDER["verification"]
                    or as_published(seed_facts, facts, problem.where)
                )
            ):
                continue
        elif problem.code == "library-not-allowed" and (
            (problem.where == "Actions" and pass_idx < _STAGE_ORDER["behavior"])
            or (problem.where in SPEC_LIBRARIES and pass_idx < _STAGE_ORDER["specification"])
        ):
            if (
                seed_facts is not None
                and facts is not None
                and _seeded_library_only(
                    problem.where, seed_facts, facts, seed_doc_texts, documents
                )
            ):
                continue
        elif problem.code == "kind-not-allowed":
            kind = element_kinds.get(problem.where)
            need = None if kind is None else KIND_NEEDS.get(kind)
            need_idx = None if need is None else _STAGE_ORDER.get(need)
            if (
                need_idx is not None
                and need_idx > pass_idx
                and seed_facts is not None
                and facts is not None
                and as_published(seed_facts, facts, problem.where)
                and (
                    problem.where not in now_cases
                    or now_cases[problem.where] == seed_cases.get(problem.where)
                )
            ):
                continue
        if problem.code != "invalid" and later_files:
            locs = places(problem, packages)
            if locs and locs <= later_files:
                if seed_doc_texts is not None and now_doc_texts is not None:
                    if all(
                        loc in seed_doc_texts and now_doc_texts.get(loc) == seed_doc_texts[loc]
                        for loc in locs
                    ):
                        continue
                elif (
                    seed_facts is not None
                    and facts is not None
                    and as_published(seed_facts, facts, problem.where)
                ):
                    continue
        kept.append(problem)
    return tuple(kept)
