"""What the runner reads through its ports, for every job of a run: the model's errors and facts,
the version the run published last and the ids it added, the views as the tool renders them,
the inputs of the rules over cases, the text of the files a specification cites, what the test
files observe, a part's pairs and code files, and the files a turn reads. Each is a function of
the ports it is given.
"""

from collections.abc import Iterable, Mapping, Sequence
from pathlib import PurePosixPath
from typing import assert_never

from mage_core.index.excerpt import FileReader
from mage_core.modelstore import (
    DEFAULT_SEED_EXCLUDE,
    ModelStore,
    ModelVersionId,
    is_seed_excluded,
)
from mage_core.repositories import RepositoryId, RepositoryStore
from mage_core.runfiles import FrozenIndex, RunFiles
from mage_core.runs import RunCancelled, RunId
from mage_core.specs import SpecFile
from mage_core.sysml import (
    ModelFacts,
    RenderedView,
    SysmlDocument,
    SysmlInvalid,
    SysmlProblem,
    SysmlTool,
    ViewNotRendered,
)

from mage_modeling.cases import cited_files, reach_groups, reach_needed
from mage_modeling.derivation.errors import read_verified_texts
from mage_modeling.derivation.model_files import realized
from mage_modeling.derivation.names import definition_of
from mage_modeling.derivation.part_graph import part_own_tests, part_pairs, reach_of_tests
from mage_modeling.documents import is_non_text_asset
from mage_modeling.evidence import listed_documents
from mage_modeling.observations import Observation, observations_by_file
from mage_modeling.recipe import PartRef, Turn
from mage_modeling.specs import PartSpec
from mage_modeling.specs.checked import part_tags
from mage_modeling.ties import PartPairs


async def rendered_views(
    sysml: SysmlTool, facts: ModelFacts | None, documents: Sequence[SysmlDocument]
) -> dict[str, RenderedView | str] | None:
    """Each view of the model as the tool renders it, or the tool's reason for refusing it;
    None for a model with no view, which is not rendered at all, or without its facts."""
    views = sorted(e.qualified_name for e in facts.elements if e.kind == "view") if facts else []
    if not views:
        return None
    rendered: dict[str, RenderedView | str] = {}
    for view in views:
        try:
            rendered[view] = await sysml.render(documents, view)
        except ViewNotRendered as refused:
            rendered[view] = refused.reason
    return rendered


async def repository_folder(
    repositories: RepositoryStore, repository_id: RepositoryId, run_id: RunId
) -> str:
    repository = await repositories.get(repository_id)
    if repository is None:
        raise RunCancelled(run_id)  # removed with its runs
    return repository.path


async def case_inputs(
    files: RunFiles,
    reader: FileReader,
    facts: ModelFacts | None,
    documents: Sequence[SysmlDocument],
    frozen: FrozenIndex,
    held: frozenset[str],
    folder: str,
) -> tuple[dict[str, dict[str, int]] | None, dict[str, str] | None]:
    """What the rules over cases and cited requirements are held to, read where the checks
    run: the reach of the test files, once a case or the duty asks for it, and the text of
    each kept file a requirement cites. Without the model's facts, neither."""
    if facts is None:
        return None, None
    test_reach = None
    if reach_needed(facts, held):
        model_files = frozenset(document.path for document in documents)
        groups = reach_groups(facts, model_files, frozen.code, frozen.tests)
        test_reach = await reach_of_tests(files, frozen, groups)
    texts = await read_verified_texts(
        reader, folder, cited_files(facts, frozen.kept), frozen.digests
    )
    return test_reach, texts


async def cited_texts(
    reader: FileReader, specs: Sequence[PartSpec], frozen: FrozenIndex, folder: str
) -> dict[str, str]:
    """The text of each kept file a part's tags cite, `@code` and `@test` alike, read and
    verified against `frozen.digests`."""
    cited: set[str] = set()
    for spec in specs:
        tags = part_tags(spec)
        cited.update(tie.path for ties in tags.code.values() for tie in ties)
        cited.update(outcome.path for outcome in tags.tests)
        cited.update(tie.path for tie, _ in tags.exit_not_modelled)
    return await read_verified_texts(reader, folder, cited & frozen.kept, frozen.digests)


async def observations_of(
    files: RunFiles, frozen: FrozenIndex, tests: Sequence[str]
) -> dict[str, tuple[Observation, ...]]:
    """What each of `tests` observes (`observations_by_file`), read from the frozen code graph."""
    if not tests:
        return {}
    graph = await files.code_graph(frozen)
    return observations_by_file(graph, tests)


async def pairs_of(
    files: RunFiles,
    facts: ModelFacts,
    documents: Sequence[SysmlDocument],
    frozen: FrozenIndex,
    *,
    only: str | None,
) -> tuple[PartPairs, ...]:
    return await part_pairs(
        files,
        facts,
        frozenset(document.path for document in documents),
        frozen,
        only=only,
    )


async def read_model(
    sysml: SysmlTool, documents: Sequence[SysmlDocument]
) -> tuple[tuple[SysmlProblem, ...], ModelFacts | None]:
    """OpenSysML's errors in the model, and the model's facts when it has none."""
    errors = await sysml.check(documents)
    return errors, None if errors else await sysml.facts(documents)


async def seed_snapshot(
    models: ModelStore,
    sysml: SysmlTool,
    repository_id: RepositoryId,
    seed_version: ModelVersionId | None,
) -> tuple[tuple[SysmlDocument, ...], tuple[SpecFile, ...], ModelFacts | None]:
    """Documents, spec texts, and facts of `seed_version`, excluding seed-excluded paths."""
    if seed_version is None:
        return (), (), None
    seeded = await models.published(repository_id, seed_version)
    if seeded is None:
        return (), (), None
    documents = tuple(
        document
        for document in seeded.documents
        if not is_seed_excluded(document.path, DEFAULT_SEED_EXCLUDE)
    )
    texts = tuple(
        spec for spec in seeded.texts if not is_seed_excluded(spec.path, DEFAULT_SEED_EXCLUDE)
    )
    return documents, texts, await sysml.facts(documents)


async def last_published_snapshot(
    models: ModelStore,
    sysml: SysmlTool,
    repository_id: RepositoryId,
    run_id: RunId,
    *,
    seed_version: ModelVersionId | None = None,
) -> tuple[tuple[SysmlDocument, ...], tuple[SpecFile, ...], ModelFacts | None]:
    """Documents, spec texts, and facts of the version this run published last (or `seed_version`
    before it has published, excluding seed-excluded paths); empty and None before either exists."""
    own = await models.published_for_run(repository_id, run_id)
    if own is not None:
        return tuple(own.documents), tuple(own.texts), await sysml.facts(own.documents)
    return await seed_snapshot(models, sysml, repository_id, seed_version)


async def last_published(
    models: ModelStore,
    sysml: SysmlTool,
    repository_id: RepositoryId,
    run_id: RunId,
    *,
    seed_version: ModelVersionId | None = None,
) -> ModelFacts | None:
    """The facts of the version this run published last, or `seed_version` before this run has
    published; None before either exists."""
    _, _, facts = await last_published_snapshot(
        models, sysml, repository_id, run_id, seed_version=seed_version
    )
    return facts


async def ids_before(
    models: ModelStore,
    sysml: SysmlTool,
    repository_id: RepositoryId,
    run_id: RunId,
    *,
    seed_version: ModelVersionId | None = None,
) -> Mapping[str, str]:
    """The ids this run has added or inherited: each id of the version it published last (or
    `seed_version` before it has published), with the qualified name of the element that had it."""
    facts = await last_published(models, sysml, repository_id, run_id, seed_version=seed_version)
    if facts is None:
        return {}
    return {e.element_id: e.qualified_name for e in facts.elements if e.element_id is not None}


async def published_facts(
    models: ModelStore,
    sysml: SysmlTool,
    repository_id: RepositoryId,
    run_id: RunId,
    turn: Turn,
    *,
    seed_version: ModelVersionId | None = None,
) -> ModelFacts | None:
    """For a turn whose `keeps` is set, the facts of the version this run published last (or
    `seed_version` before it has published), which the turn keeps; None for any other turn, and
    before the run has published or inherited a seed."""
    if turn.keeps is None:
        return None
    return await last_published(models, sysml, repository_id, run_id, seed_version=seed_version)


async def part_code_files(
    sysml: SysmlTool, part: PartRef, documents: Sequence[SysmlDocument], frozen: FrozenIndex
) -> tuple[str, ...]:
    """The part's code files, test files left out: all of them at the root, else those its
    patterns match."""
    untested = frozen.code - frozen.tests
    if part.is_root:
        return tuple(sorted(untested))
    facts = await read_facts(sysml, documents)
    if facts is None:
        return ()
    return tuple(sorted(realized(facts, definition_of(part), untested)))


async def read_files(
    files: RunFiles,
    sysml: SysmlTool,
    turn: Turn,
    part: PartRef,
    documents: Sequence[SysmlDocument],
    frozen: FrozenIndex,
) -> tuple[str, ...]:
    """The files the turn reads beyond its code (`Turn.reads`), in its order, each once: the
    documents its evidence lists (`render_documents`' list), every test file, or the part's own
    test files (none while the model cannot be read)."""
    found: list[str] = []
    for kind in turn.reads:
        match kind:
            case "documents":
                model_files = frozenset(document.path for document in documents)
                found += listed_documents(frozen.kept - frozen.code - model_files)
            case "tests":
                found += sorted(frozen.tests)
            case "own tests":
                facts = await read_facts(sysml, documents)
                if facts is not None:
                    owner = None if part.is_root else definition_of(part)
                    found += await part_own_tests(files, owner, documents, facts, frozen)
            case _:
                assert_never(kind)
    return tuple(dict.fromkeys(found))


def other_kept_files(frozen: FrozenIndex, read_files: Iterable[str]) -> tuple[str, ...]:
    """Sorted non-CodeGraph fallback repository paths (`frozen.kept` minus `frozen.code`,
    `read_files`, and non-text binary/image assets), independent of `listed_documents`."""
    excluded = frozen.code | frozenset(read_files)
    return tuple(
        sorted(
            path
            for path in frozen.kept - excluded
            if not is_non_text_asset(path) and not PurePosixPath(path).as_posix().endswith("/")
        )
    )


async def read_facts(sysml: SysmlTool, documents: Sequence[SysmlDocument]) -> ModelFacts | None:
    try:
        return await sysml.facts(documents)
    except SysmlInvalid:
        return None
