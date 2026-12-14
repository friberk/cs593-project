"""Test support for the `ModelStore` port: `FakeModelStore` and the contract every store meets.

Each adapter's tests subclass `ModelStoreContract` as `Test<Adapter>Contract` and override the
`store` fixture (a store whose clock reads `NOW`) and the `published_versions` fixture.
"""

import copy
import shutil
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Final
from urllib.parse import quote

import pytest

from mage_core.clock import Clock
from mage_core.json import JsonValue
from mage_core.modelstore import (
    DEFAULT_SEED_EXCLUDE,
    CheckpointMetadata,
    ModelStore,
    ModelVersion,
    ModelVersionId,
    PublishedModel,
    TurnCheckout,
    TurnConflict,
    is_seed_excluded,
    is_views_projection,
    views_projection_pass,
)
from mage_core.repositories import RepositoryId
from mage_core.runs import RunId
from mage_core.specs import SPEC_SUFFIXES, SpecFile
from mage_core.sysml import SysmlDocument

NOW: Final = datetime(2026, 11, 17, 9, 30, tzinfo=UTC)

REPO: Final = "repo_a"
OTHER_REPO: Final = "repo_b"
RUN: Final = "run_1"
LATER_RUN: Final = "run_2"
SEED: Final = SysmlDocument("Mage.sysml", "package Mage;\n")
BOOKSHOP: Final = SysmlDocument("Bookshop.sysml", "package Bookshop;\n")
PAYMENTS: Final = SysmlDocument("Bookshop/Payments.sysml", "package Payments;\n")
BILLING: Final = SysmlDocument("Bookshop/Billing.sysml", "package Billing;\n")
FILL: Final = SysmlDocument("Bookshop/PaymentsFill.tla", "---- MODULE PaymentsFill ----\n====\n")
CONFIG: Final = SysmlDocument("Bookshop/Payments.cfg", "SPECIFICATION Spec\n")
TRACE: Final = SysmlDocument("Bookshop/Specifications.trace.json", "[]\n")

type PublishedVersions = Callable[[RepositoryId], tuple[ModelVersionId, ...]]


def model_files(folder: Path) -> dict[str, str]:
    """The `.sysml` files in a checkout, by POSIX path relative to it."""
    return {
        path.relative_to(folder).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(folder.rglob("*.sysml"))
    }


def checkout_files(folder: Path) -> dict[str, str]:
    """Every file in a checkout, by POSIX path relative to it, but its dotted ones (`.git`)."""
    return {
        path.relative_to(folder).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(folder.rglob("*"))
        if path.is_file()
        and not any(part.startswith(".") for part in path.relative_to(folder).parts)
    }


def put(folder: Path, document: SysmlDocument) -> None:
    """Write `document` into a checkout, as an agent does."""
    target = folder / document.path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(document.text, encoding="utf-8")


type _Files = dict[str, str]  # a snapshot of a branch: every file, by POSIX path


@dataclass
class _Turn:
    cut: _Files  # what the run held when the turn was cut, or when it last merged
    folder: Path
    tip: _Files | None = None  # the turn's own commit, until it is merged


@dataclass
class _Repository:
    runs: dict[RunId, _Files] = field(default_factory=dict[RunId, _Files])
    turns: dict[tuple[RunId, str], _Turn] = field(default_factory=dict[tuple[RunId, str], _Turn])
    published: list[PublishedModel] = field(default_factory=list[PublishedModel])
    published_files: dict[ModelVersionId, _Files] = field(
        default_factory=dict[ModelVersionId, _Files]
    )
    published_realizations: dict[ModelVersionId, dict[str, JsonValue] | None] = field(
        default_factory=dict[ModelVersionId, dict[str, JsonValue] | None]
    )


class FakeModelStore:
    """A `ModelStore` in memory, with each turn's checkout a real folder under `folder`, so an
    agent can write files into it.

    It behaves as `SqliteModelStore` does where a caller can see it: a turn is cut from the run's
    draft when it opens, a sibling's open turn is not in it, a checkout opened again is the same
    folder with its edits, closing merges once, a file changed by both a turn and the draft since
    the turn was cut is a `TurnConflict`, and one pass of one run publishes one version.
    `versions(repository_id)` lists the published versions, newest first.
    """

    def __init__(self, folder: Path, *, clock: Clock) -> None:
        self._folder = folder
        self._clock = clock
        self._repositories: dict[RepositoryId, _Repository] = {}

    def versions(self, repository_id: RepositoryId) -> tuple[ModelVersionId, ...]:
        repository = self._repositories.get(repository_id)
        published = repository.published if repository is not None else []
        return tuple(model.version.id for model in reversed(published))

    def realizations(self, repository_id: RepositoryId) -> dict[str, JsonValue] | None:
        """Precomputed realizations payload for the current published version, if provided."""
        repository = self._repositories.get(repository_id)
        if repository is None or not repository.published:
            return None
        stored = repository.published_realizations.get(repository.published[-1].version.id)
        return copy.deepcopy(stored) if stored is not None else None

    async def begin_run(
        self, repository_id: RepositoryId, run_id: RunId, *, seed: Sequence[SysmlDocument]
    ) -> None:
        runs = self._repositories.setdefault(repository_id, _Repository()).runs
        if run_id not in runs:
            runs[run_id] = {document.path: document.text for document in seed}

    async def begin_run_from(
        self,
        repository_id: RepositoryId,
        run_id: RunId,
        seed_version: ModelVersionId,
        exclude: Collection[str] = DEFAULT_SEED_EXCLUDE,
    ) -> None:
        repository = self._repositories.get(repository_id)
        found = (
            next((m for m in repository.published if m.version.id == seed_version), None)
            if repository is not None
            else None
        )
        if repository is None or found is None:
            raise ValueError(
                f"Unknown model version {seed_version!r} for repository {repository_id!r}."
            )
        if is_views_projection(found.version.pass_name):
            raise ValueError(
                f"Cannot seed run {run_id!r} from views projection "
                f"{found.version.pass_name!r} ({seed_version})."
            )
        if run_id in repository.runs:
            return
        source = repository.published_files.get(seed_version)
        if source is None:
            source = {d.path: d.text for d in found.documents} | {
                t.path: t.text for t in found.texts
            }
        repository.runs[run_id] = {
            path: text for path, text in source.items() if not is_seed_excluded(path, exclude)
        }

    async def open_turn(
        self, repository_id: RepositoryId, run_id: RunId, turn: str
    ) -> TurnCheckout:
        repository = self._repositories[repository_id]
        draft = repository.runs[run_id]
        known = repository.turns.get((run_id, turn))
        if known is None:
            folder = self._folder / quote(repository_id, safe="") / quote(run_id, safe="")
            known = _Turn(cut=dict(draft), folder=folder / quote(turn, safe=""))
            repository.turns[run_id, turn] = known
        if not known.folder.exists():
            _check_out(known.tip if known.tip is not None else known.cut, known.folder)
        return TurnCheckout(folder=known.folder, turn=turn)

    async def close_turn(self, repository_id: RepositoryId, run_id: RunId, turn: str) -> bool:
        repository = self._repositories[repository_id]
        draft = repository.runs[run_id]
        known = repository.turns[run_id, turn]
        if known.folder.exists():
            edited = _read(known.folder)
            if edited != (known.tip if known.tip is not None else known.cut):
                known.tip = edited
        merged = known.tip is not None
        if known.tip is not None:
            ours = _changed(known.cut, draft)
            theirs = _changed(known.cut, known.tip)
            if both := sorted(ours & theirs):
                raise TurnConflict(turn=turn, paths=tuple(both))
            for path in theirs:
                if path in known.tip:
                    draft[path] = known.tip[path]
                else:
                    del draft[path]
            known.cut, known.tip = known.tip, None
        if known.folder.exists():
            shutil.rmtree(known.folder)
        return merged

    async def documents(
        self, repository_id: RepositoryId, run_id: RunId
    ) -> tuple[SysmlDocument, ...]:
        return _documents(self._repositories[repository_id].runs[run_id])

    async def write(
        self,
        repository_id: RepositoryId,
        run_id: RunId,
        documents: Sequence[SysmlDocument],
        *,
        message: str,
    ) -> None:
        draft = self._repositories[repository_id].runs[run_id]
        draft.update({document.path: document.text for document in documents})

    async def publish(
        self,
        repository_id: RepositoryId,
        run_id: RunId,
        pass_name: str,
        *,
        code_version: str,
        checkpoint: CheckpointMetadata | None = None,
        realizations: Mapping[str, JsonValue] | None = None,
    ) -> ModelVersion:
        repository = self._repositories[repository_id]
        return self._append_published(
            repository,
            repository_id,
            run_id,
            pass_name,
            files=repository.runs[run_id],
            code_version=code_version,
            checkpoint=checkpoint,
            realizations=realizations,
        )

    def find_published(
        self, repository_id: RepositoryId, run_id: RunId, pass_name: str
    ) -> ModelVersion | None:
        """Return the published version matching `(run_id, pass_name)`, if any."""
        repository = self._repositories.get(repository_id)
        if repository is None:
            return None
        for model in repository.published:
            if (model.version.run_id, model.version.pass_name) == (run_id, pass_name):
                return _copy_version(model.version)
        return None

    def publish_tree(
        self,
        repository_id: RepositoryId,
        run_id: RunId,
        pass_name: str,
        *,
        files: Mapping[str, str],
        code_version: str,
        checkpoint: CheckpointMetadata | None = None,
        realizations: Mapping[str, JsonValue] | None = None,
    ) -> ModelVersion:
        """Publish an explicit file tree (used by `FakeDesignDraftStore.commit_reconcile`)."""
        repository = self._repositories.setdefault(repository_id, _Repository())
        return self._append_published(
            repository,
            repository_id,
            run_id,
            pass_name,
            files=files,
            code_version=code_version,
            checkpoint=checkpoint,
            realizations=realizations,
        )

    def _append_published(
        self,
        repository: _Repository,
        repository_id: RepositoryId,
        run_id: RunId,
        pass_name: str,
        *,
        files: Mapping[str, str],
        code_version: str,
        checkpoint: CheckpointMetadata | None,
        realizations: Mapping[str, JsonValue] | None,
    ) -> ModelVersion:
        for model in repository.published:
            if (model.version.run_id, model.version.pass_name) == (run_id, pass_name):
                return _copy_version(model.version)
        version = ModelVersion(
            id=ModelVersionId(f"version-{len(repository.published) + 1}"),
            repository_id=repository_id,
            run_id=run_id,
            pass_name=pass_name,
            code_version=code_version,
            published_at=self._clock.now(),
            checkpoint=_copy_checkpoint(checkpoint),
        )
        file_map = dict(files)
        documents = _documents(file_map)
        texts = _texts(file_map, SPEC_SUFFIXES)
        repository.published_files[version.id] = file_map
        repository.published_realizations[version.id] = (
            {
                "version_id": str(version.id),
                "parts": copy.deepcopy(dict(realizations)),
            }
            if realizations is not None
            else None
        )
        repository.published.append(PublishedModel(version, documents, texts))
        return _copy_version(version)

    async def current(self, repository_id: RepositoryId) -> PublishedModel | None:
        repository = self._repositories.get(repository_id)
        if repository is None or not repository.published:
            return None
        return _copy_published(repository.published[-1])

    async def published(
        self, repository_id: RepositoryId, version_id: ModelVersionId
    ) -> PublishedModel | None:
        repository = self._repositories.get(repository_id)
        if repository is None:
            return None
        for model in repository.published:
            if model.version.id == version_id:
                return _copy_published(model)
        return None

    async def published_for_run(
        self, repository_id: RepositoryId, run_id: RunId
    ) -> PublishedModel | None:
        repository = self._repositories.get(repository_id)
        if repository is None:
            return None
        for model in reversed(repository.published):
            if model.version.run_id == run_id:
                return _copy_published(model)
        return None

    async def list_versions(
        self, repository_id: RepositoryId, *, include_projections: bool = True
    ) -> tuple[ModelVersion, ...]:
        repository = self._repositories.get(repository_id)
        if repository is None:
            return ()
        return tuple(
            _copy_version(model.version)
            for model in reversed(repository.published)
            if include_projections or not is_views_projection(model.version.pass_name)
        )

    async def texts(
        self, repository_id: RepositoryId, run_id: RunId, *, suffixes: tuple[str, ...]
    ) -> tuple[SpecFile, ...]:
        return _texts(self._repositories[repository_id].runs[run_id], suffixes)


def _check_out(files: _Files, folder: Path) -> None:
    folder.mkdir(parents=True)
    for path, text in files.items():
        put(folder, SysmlDocument(path, text))


def _read(folder: Path) -> _Files:
    return {
        path.relative_to(folder).as_posix(): path.read_text(encoding="utf-8")
        for path in folder.rglob("*")
        if path.is_file()
    }


def _changed(before: _Files, after: _Files) -> set[str]:
    return {path for path in before.keys() | after.keys() if before.get(path) != after.get(path)}


def _documents(files: Mapping[str, str]) -> tuple[SysmlDocument, ...]:
    return tuple(
        SysmlDocument(path, files[path]) for path in sorted(files) if path.endswith(".sysml")
    )


def _texts(files: Mapping[str, str], suffixes: tuple[str, ...]) -> tuple[SpecFile, ...]:
    return tuple(
        SysmlDocument(path, files[path]) for path in sorted(files) if path.endswith(suffixes)
    )


def _copy_checkpoint(checkpoint: CheckpointMetadata | None) -> CheckpointMetadata | None:
    if checkpoint is None:
        return None
    return replace(
        checkpoint,
        effective_policies=copy.deepcopy(dict(checkpoint.effective_policies)),
    )


def _copy_version(version: ModelVersion) -> ModelVersion:
    return replace(version, checkpoint=_copy_checkpoint(version.checkpoint))


def _copy_published(model: PublishedModel) -> PublishedModel:
    return replace(
        model,
        version=_copy_version(model.version),
    )


class ModelStoreContract:
    """Behaviour every `ModelStore` must show."""

    @pytest.fixture
    def store(self) -> ModelStore:
        raise NotImplementedError("override with the store under test, its clock reading NOW")

    @pytest.fixture
    def published_versions(self) -> PublishedVersions:
        """The ids of every version reachable from the repository's published model, newest
        first."""
        raise NotImplementedError("override with how the store under test lists its versions")

    async def _begun(self, store: ModelStore, *documents: SysmlDocument) -> None:
        await store.begin_run(REPO, RUN, seed=[SEED])
        if documents:
            await store.write(REPO, RUN, documents, message="the system")

    async def test_there_is_no_published_model_at_first(self, store: ModelStore) -> None:
        assert await store.current(REPO) is None
        assert await store.published_for_run(REPO, RUN) is None

    async def test_a_run_starts_with_only_its_seed_even_after_an_earlier_version(
        self, store: ModelStore
    ) -> None:
        await self._begun(store, BOOKSHOP, PAYMENTS)
        await store.publish(REPO, RUN, "system", code_version="v1")

        await store.begin_run(REPO, LATER_RUN, seed=[SEED])

        assert await store.documents(REPO, LATER_RUN) == (SEED,)

    async def test_beginning_a_run_twice_keeps_what_it_holds(self, store: ModelStore) -> None:
        await self._begun(store, BOOKSHOP)

        await store.begin_run(REPO, RUN, seed=[SEED])

        assert await store.documents(REPO, RUN) == (BOOKSHOP, SEED)

    async def test_a_turns_checkout_holds_the_runs_documents(self, store: ModelStore) -> None:
        await self._begun(store, BOOKSHOP)

        checkout = await store.open_turn(REPO, RUN, "structure/Bookshop/structure.before.0")

        assert checkout.turn == "structure/Bookshop/structure.before.0"
        assert model_files(checkout.folder) == {
            "Bookshop.sysml": BOOKSHOP.text,
            "Mage.sysml": SEED.text,
        }

    async def test_a_closed_turn_is_in_the_runs_documents_and_its_folder_is_gone(
        self, store: ModelStore
    ) -> None:
        await self._begun(store, BOOKSHOP)
        checkout = await store.open_turn(REPO, RUN, "cut")
        put(checkout.folder, PAYMENTS)

        merged = await store.close_turn(REPO, RUN, "cut")

        assert merged is True
        assert await store.documents(REPO, RUN) == (BOOKSHOP, PAYMENTS, SEED)
        assert not checkout.folder.exists()

    async def test_a_turn_that_changed_nothing_merges_nothing(self, store: ModelStore) -> None:
        await self._begun(store, BOOKSHOP)
        checkout = await store.open_turn(REPO, RUN, "cut")

        merged = await store.close_turn(REPO, RUN, "cut")

        assert merged is False
        assert await store.documents(REPO, RUN) == (BOOKSHOP, SEED)
        assert not checkout.folder.exists()

    async def test_two_turns_cut_from_the_same_tip_merge_one_after_the_other(
        self, store: ModelStore
    ) -> None:
        await self._begun(store, BOOKSHOP)
        payments = await store.open_turn(REPO, RUN, "payments")
        billing = await store.open_turn(REPO, RUN, "billing")
        put(payments.folder, PAYMENTS)
        put(billing.folder, BILLING)

        assert await store.close_turn(REPO, RUN, "payments") is True
        assert await store.close_turn(REPO, RUN, "billing") is True

        assert await store.documents(REPO, RUN) == (BOOKSHOP, BILLING, PAYMENTS, SEED)

    async def test_a_turn_does_not_see_a_sibling_turn_that_is_still_open(
        self, store: ModelStore
    ) -> None:
        await self._begun(store, BOOKSHOP)
        payments = await store.open_turn(REPO, RUN, "payments")
        put(payments.folder, PAYMENTS)

        billing = await store.open_turn(REPO, RUN, "billing")

        assert "Bookshop/Payments.sysml" not in model_files(billing.folder)

    async def test_a_turn_does_not_see_a_sibling_merged_after_it_was_cut(
        self, store: ModelStore
    ) -> None:
        await self._begun(store, BOOKSHOP)
        payments = await store.open_turn(REPO, RUN, "payments")
        billing = await store.open_turn(REPO, RUN, "billing")
        put(payments.folder, PAYMENTS)

        await store.close_turn(REPO, RUN, "payments")

        assert "Bookshop/Payments.sysml" not in model_files(billing.folder)

    async def test_opening_a_turn_twice_gives_the_same_checkout_with_its_edits(
        self, store: ModelStore
    ) -> None:
        await self._begun(store, BOOKSHOP)
        first = await store.open_turn(REPO, RUN, "cut")
        put(first.folder, PAYMENTS)

        second = await store.open_turn(REPO, RUN, "cut")

        assert second == first
        assert model_files(second.folder)["Bookshop/Payments.sysml"] == PAYMENTS.text

    async def test_closing_a_turn_twice_merges_once(self, store: ModelStore) -> None:
        await self._begun(store, BOOKSHOP)
        checkout = await store.open_turn(REPO, RUN, "cut")
        put(checkout.folder, PAYMENTS)
        assert await store.close_turn(REPO, RUN, "cut") is True

        merged = await store.close_turn(REPO, RUN, "cut")

        assert merged is False
        assert await store.documents(REPO, RUN) == (BOOKSHOP, PAYMENTS, SEED)

    async def test_a_closed_turn_entered_again_holds_its_edits_and_merges_nothing(
        self, store: ModelStore
    ) -> None:
        await self._begun(store, BOOKSHOP)
        checkout = await store.open_turn(REPO, RUN, "cut")
        put(checkout.folder, PAYMENTS)
        await store.close_turn(REPO, RUN, "cut")

        again = await store.open_turn(REPO, RUN, "cut")

        assert model_files(again.folder)["Bookshop/Payments.sysml"] == PAYMENTS.text
        assert await store.close_turn(REPO, RUN, "cut") is False
        assert await store.documents(REPO, RUN) == (BOOKSHOP, PAYMENTS, SEED)
        assert not again.folder.exists()

    async def test_a_turn_that_changed_a_file_a_merged_sibling_changed_is_refused(
        self, store: ModelStore
    ) -> None:
        await self._begun(store, BOOKSHOP)
        first = await store.open_turn(REPO, RUN, "first")
        second = await store.open_turn(REPO, RUN, "second")
        put(first.folder, SysmlDocument(BOOKSHOP.path, "package Bookshop { part a; }\n"))
        put(second.folder, SysmlDocument(BOOKSHOP.path, "package Bookshop { part b; }\n"))
        await store.close_turn(REPO, RUN, "first")
        before = await store.documents(REPO, RUN)

        with pytest.raises(TurnConflict) as refused:
            await store.close_turn(REPO, RUN, "second")

        assert refused.value.turn == "second"
        assert refused.value.paths == ("Bookshop.sysml",)
        assert await store.documents(REPO, RUN) == before
        assert model_files(second.folder)["Bookshop.sysml"] == "package Bookshop { part b; }\n"

    async def test_publishing_makes_the_runs_documents_the_current_version(
        self, store: ModelStore
    ) -> None:
        await self._begun(store, BOOKSHOP, PAYMENTS)

        version = await store.publish(REPO, RUN, "system", code_version="v1")

        current = await store.current(REPO)
        assert current is not None
        assert current.version == version
        assert (version.repository_id, version.run_id, version.pass_name) == (REPO, RUN, "system")
        assert (version.code_version, version.published_at) == ("v1", NOW)
        assert current.documents == (BOOKSHOP, PAYMENTS, SEED)
        assert await store.published_for_run(REPO, RUN) == current

    async def test_publishing_the_same_pass_twice_gives_one_version(
        self, store: ModelStore, published_versions: PublishedVersions
    ) -> None:
        await self._begun(store, BOOKSHOP)
        first = await store.publish(REPO, RUN, "system", code_version="v1")

        again = await store.publish(REPO, RUN, "system", code_version="v1")

        assert again == first
        assert published_versions(REPO) == (first.id,)

    async def test_earlier_versions_stay_reachable_and_published_for_run_is_isolated(
        self, store: ModelStore, published_versions: PublishedVersions
    ) -> None:
        await self._begun(store, BOOKSHOP)
        system = await store.publish(REPO, RUN, "system", code_version="v1")
        await store.write(REPO, RUN, [PAYMENTS], message="the structure")
        structure = await store.publish(REPO, RUN, "structure", code_version="v1")
        await store.begin_run(REPO, LATER_RUN, seed=[SEED])
        assert await store.published_for_run(REPO, LATER_RUN) is None
        run_pub_before = await store.published_for_run(REPO, RUN)
        assert run_pub_before is not None
        assert run_pub_before.version == structure

        later = await store.publish(REPO, LATER_RUN, "system", code_version="v2")

        assert published_versions(REPO) == (later.id, structure.id, system.id)
        current = await store.current(REPO)
        assert current is not None
        assert current.version == later
        assert current.documents == (SEED,)
        # Each run's `published_for_run` stays isolated from other runs' publications
        run_pub_after = await store.published_for_run(REPO, RUN)
        assert run_pub_after == run_pub_before
        later_pub = await store.published_for_run(REPO, LATER_RUN)
        assert later_pub == current

    async def test_a_second_pass_publishes_the_runs_documents_as_they_are_then(
        self, store: ModelStore
    ) -> None:
        await self._begun(store, BOOKSHOP)
        await store.publish(REPO, RUN, "system", code_version="v1")
        checkout = await store.open_turn(REPO, RUN, "cut")
        put(checkout.folder, PAYMENTS)
        await store.close_turn(REPO, RUN, "cut")

        await store.publish(REPO, RUN, "structure", code_version="v1")

        current = await store.current(REPO)
        assert current is not None
        assert current.version.pass_name == "structure"
        assert current.documents == (BOOKSHOP, PAYMENTS, SEED)
        assert await store.documents(REPO, RUN) == (BOOKSHOP, PAYMENTS, SEED)

    async def test_a_third_pass_publishes_when_each_pass_changed_the_same_line_of_a_file(
        self, store: ModelStore
    ) -> None:
        def bookshop(part: str) -> SysmlDocument:
            return SysmlDocument(BOOKSHOP.path, f"package Bookshop {{ part {part}; }}\n")

        await self._begun(store, bookshop("a"))
        await store.publish(REPO, RUN, "system", code_version="v1")
        await store.write(REPO, RUN, [bookshop("b")], message="the structure")
        await store.publish(REPO, RUN, "structure", code_version="v1")
        await store.write(REPO, RUN, [bookshop("c")], message="the behavior")

        await store.publish(REPO, RUN, "behavior", code_version="v1")

        current = await store.current(REPO)
        assert current is not None
        assert current.version.pass_name == "behavior"
        assert current.documents == (bookshop("c"), SEED)

    async def test_two_turns_opened_at_once_after_a_publish_both_merge(
        self, store: ModelStore
    ) -> None:
        await self._begun(store, BOOKSHOP)
        await store.publish(REPO, RUN, "system", code_version="v1")
        payments = await store.open_turn(REPO, RUN, "payments")
        billing = await store.open_turn(REPO, RUN, "billing")
        put(payments.folder, PAYMENTS)
        put(billing.folder, BILLING)

        assert await store.close_turn(REPO, RUN, "payments") is True
        assert await store.close_turn(REPO, RUN, "billing") is True

        assert await store.documents(REPO, RUN) == (BOOKSHOP, BILLING, PAYMENTS, SEED)

    async def test_a_turn_opened_after_a_publish_holds_only_the_runs_files(
        self, store: ModelStore
    ) -> None:
        await self._begun(store, BOOKSHOP)
        await store.publish(REPO, RUN, "system", code_version="v1")

        checkout = await store.open_turn(REPO, RUN, "cut")

        assert checkout_files(checkout.folder) == {
            "Bookshop.sysml": BOOKSHOP.text,
            "Mage.sysml": SEED.text,
        }

    async def test_repositories_have_stores_of_their_own(self, store: ModelStore) -> None:
        await self._begun(store, BOOKSHOP)
        await store.publish(REPO, RUN, "system", code_version="v1")

        assert await store.current(OTHER_REPO) is None
        assert await store.published_for_run(OTHER_REPO, RUN) is None

    async def test_texts_are_the_drafts_files_with_the_suffixes_in_path_order(
        self, store: ModelStore
    ) -> None:
        await self._begun(store, BOOKSHOP, FILL, CONFIG, TRACE)

        assert await store.texts(REPO, RUN, suffixes=(".tla", ".cfg")) == (CONFIG, FILL)
        assert await store.texts(REPO, RUN, suffixes=(".trace.json",)) == (TRACE,)

    async def test_texts_leave_out_the_sysml_files_and_a_suffix_no_file_has(
        self, store: ModelStore
    ) -> None:
        await self._begun(store, BOOKSHOP, FILL)

        assert await store.texts(REPO, RUN, suffixes=(".tla",)) == (FILL,)
        assert await store.texts(REPO, RUN, suffixes=(".cfg",)) == ()
        assert await store.texts(REPO, RUN, suffixes=()) == ()

    async def test_a_closed_turns_spec_file_is_in_the_runs_texts(self, store: ModelStore) -> None:
        await self._begun(store, BOOKSHOP)
        checkout = await store.open_turn(REPO, RUN, "specification/Payments")
        put(checkout.folder, FILL)

        await store.close_turn(REPO, RUN, "specification/Payments")

        assert await store.texts(REPO, RUN, suffixes=(".tla",)) == (FILL,)
        assert await store.documents(REPO, RUN) == (BOOKSHOP, SEED)

    async def test_a_later_run_starts_without_an_earlier_runs_spec_files(
        self, store: ModelStore
    ) -> None:
        await self._begun(store, BOOKSHOP, FILL, CONFIG)
        await store.publish(REPO, RUN, "specification", code_version="v1")

        await store.begin_run(REPO, LATER_RUN, seed=[SEED])

        assert await store.texts(REPO, LATER_RUN, suffixes=(".tla", ".cfg", ".trace.json")) == ()

    async def test_a_published_version_holds_the_spec_files_and_not_the_sysml_ones(
        self, store: ModelStore
    ) -> None:
        await self._begun(store, BOOKSHOP, FILL, CONFIG, TRACE)

        await store.publish(REPO, RUN, "verdicts", code_version="v1")

        current = await store.current(REPO)
        assert current is not None
        assert current.texts == (CONFIG, FILL, TRACE)
        assert current.documents == (BOOKSHOP, SEED)

    async def test_a_published_version_without_spec_files_has_no_texts(
        self, store: ModelStore
    ) -> None:
        await self._begun(store, BOOKSHOP)

        await store.publish(REPO, RUN, "system", code_version="v1")

        current = await store.current(REPO)
        assert current is not None
        assert current.texts == ()

    async def test_checkpoint_metadata_round_trips_across_publish_current_and_version_lookup(
        self, store: ModelStore
    ) -> None:
        await self._begun(store, BOOKSHOP)
        policies: dict[str, JsonValue] = {
            "review": "behavior-specification",
            "spec_checks": "fast",
            "effort_by_stage": {"structure": "medium"},
        }
        expected = CheckpointMetadata(
            last_semantic_stage="structure",
            completed_stages=("system", "structure"),
            code_version="v1",
            digests_sha256="a" * 64,
            graph_sha256="b" * 64,
            workflow_revision=24,
            effective_policies={
                "review": "behavior-specification",
                "spec_checks": "fast",
                "effort_by_stage": {"structure": "medium"},
            },
        )
        checkpoint = CheckpointMetadata(
            last_semantic_stage="structure",
            completed_stages=("system", "structure"),
            code_version="v1",
            digests_sha256="a" * 64,
            graph_sha256="b" * 64,
            workflow_revision=24,
            effective_policies=policies,
        )

        published_version = await store.publish(
            REPO,
            RUN,
            "structure",
            code_version="v1",
            checkpoint=checkpoint,
        )
        # Mutating caller policy dict after publish must not mutate stored checkpoint
        policies["review"] = "off"

        assert published_version.checkpoint == expected
        assert published_version.checkpoint is not None
        assert published_version.checkpoint.effective_policies["review"] == "behavior-specification"
        current = await store.current(REPO)
        assert current is not None
        assert current.version == published_version
        assert current.version.checkpoint == expected
        by_id = await store.published(REPO, published_version.id)
        assert by_id == current
        by_run = await store.published_for_run(REPO, RUN)
        assert by_run == current
        listed = await store.list_versions(REPO)
        assert listed == (published_version,)
        # Idempotent publish retry returns exact same ModelVersion with checkpoint intact
        retried = await store.publish(
            REPO,
            RUN,
            "structure",
            code_version="v1",
            checkpoint=expected,
        )
        assert retried == published_version

    async def test_version_addressed_retrieval_and_views_projection_filtering(
        self, store: ModelStore
    ) -> None:
        assert await store.published(REPO, ModelVersionId("nonexistent")) is None
        assert await store.list_versions(REPO) == ()

        await self._begun(store, BOOKSHOP)
        sys_ver = await store.publish(REPO, RUN, "system", code_version="v1")
        await store.write(REPO, RUN, [PAYMENTS], message="structure")
        struct_ver = await store.publish(REPO, RUN, "structure", code_version="v1")
        views_doc = SysmlDocument("Bookshop/Views.sysml", "package BookshopViews {}\n")
        await store.write(REPO, RUN, [views_doc], message="views")
        proj_pass = views_projection_pass("structure")
        assert proj_pass == "views@structure"
        proj_ver = await store.publish(REPO, RUN, proj_pass, code_version="v1")

        current = await store.current(REPO)
        assert current is not None
        assert current.version == proj_ver
        assert await store.list_versions(REPO) == (proj_ver, struct_ver, sys_ver)
        assert await store.list_versions(REPO, include_projections=False) == (struct_ver, sys_ver)

        fetched_struct = await store.published(REPO, struct_ver.id)
        assert fetched_struct is not None
        assert fetched_struct.version == struct_ver
        assert fetched_struct.documents == (BOOKSHOP, PAYMENTS, SEED)

    async def test_begin_run_from_excludes_views_and_rejects_projections(
        self, store: ModelStore
    ) -> None:
        await self._begun(store, BOOKSHOP, PAYMENTS, FILL)
        struct = await store.publish(REPO, RUN, "structure", code_version="v1")
        views_doc = SysmlDocument("Bookshop/Views.sysml", "package BookshopViews {}\n")
        view_lib_doc = SysmlDocument("StandardViewDefinitions.sysml", "package Std {}\n")
        await store.write(REPO, RUN, [views_doc, view_lib_doc], message="views")
        proj = await store.publish(
            REPO,
            RUN,
            views_projection_pass("structure"),
            code_version="v1",
        )

        # Seeding directly from a views projection (interim or full) or unknown version is refused
        with pytest.raises(ValueError, match="views projection"):
            await store.begin_run_from(REPO, LATER_RUN, proj.id)
        with pytest.raises(ValueError, match="Unknown model version"):
            await store.begin_run_from(REPO, LATER_RUN, ModelVersionId("missing-id"))

        # Even if a semantic commit carried view files, default exclude strips them
        await store.begin_run(REPO, "run_with_extra_views", seed=[SEED])
        await store.write(
            REPO,
            "run_with_extra_views",
            [BOOKSHOP, PAYMENTS, views_doc, view_lib_doc],
            message="semantic with stray view",
        )
        semantic_with_views = await store.publish(
            REPO, "run_with_extra_views", "structure", code_version="v1"
        )

        await store.begin_run_from(REPO, LATER_RUN, semantic_with_views.id)
        assert await store.documents(REPO, LATER_RUN) == (BOOKSHOP, PAYMENTS, SEED)
        checkout = await store.open_turn(REPO, LATER_RUN, "behavior/turn")
        assert checkout_files(checkout.folder) == {
            BOOKSHOP.path: BOOKSHOP.text,
            PAYMENTS.path: PAYMENTS.text,
            SEED.path: SEED.text,
        }
        await store.close_turn(REPO, LATER_RUN, "behavior/turn")

        # Retrying begin_run_from on an already-begun run keeps its edits
        await store.write(REPO, LATER_RUN, [BILLING], message="behavior edit")
        await store.begin_run_from(REPO, LATER_RUN, struct.id)
        assert await store.documents(REPO, LATER_RUN) == (BOOKSHOP, BILLING, PAYMENTS, SEED)

        # Spec files in the seed commit carry over into the resumed run
        await store.begin_run_from(REPO, "run_with_specs", struct.id)
        assert await store.texts(REPO, "run_with_specs", suffixes=(".tla",)) == (FILL,)

    async def test_structure_plus_views_then_behavior_leaves_zero_stale_views_on_current(
        self, store: ModelStore
    ) -> None:
        await self._begun(store, BOOKSHOP, PAYMENTS)
        struct = await store.publish(REPO, RUN, "structure", code_version="v1")
        views_doc = SysmlDocument("Bookshop/Views.sysml", "package BookshopViews {}\n")
        await store.write(REPO, RUN, [views_doc], message="views@structure")
        await store.publish(
            REPO,
            RUN,
            views_projection_pass("structure"),
            code_version="v1",
        )

        await store.begin_run_from(REPO, LATER_RUN, struct.id)
        updated_payments = SysmlDocument(PAYMENTS.path, "package Payments { action charge; }\n")
        await store.write(REPO, LATER_RUN, [updated_payments], message="behavior")
        beh = await store.publish(REPO, LATER_RUN, "behavior", code_version="v1")

        current = await store.current(REPO)
        assert current is not None
        assert current.version == beh
        assert current.documents == (BOOKSHOP, updated_payments, SEED)
        assert all(doc.path != "Bookshop/Views.sysml" for doc in current.documents)

    async def test_full_then_structure_leaves_zero_stale_later_pass_files_on_current(
        self, store: ModelStore
    ) -> None:
        reqs = SysmlDocument("Bookshop/Requirements.sysml", "package Requirements {}\n")
        verif = SysmlDocument("Bookshop/PaymentsVerification.sysml", "package PaymentsVerif {}\n")
        views_doc = SysmlDocument("Bookshop/Views.sysml", "package BookshopViews {}\n")
        await self._begun(store, BOOKSHOP, PAYMENTS)
        first_struct = await store.publish(REPO, RUN, "structure", code_version="v1")
        await store.write(
            REPO,
            RUN,
            [reqs, verif, FILL, CONFIG, TRACE, views_doc],
            message="later passes",
        )
        await store.publish(REPO, RUN, "views", code_version="v1")
        full_current = await store.current(REPO)
        assert full_current is not None
        with pytest.raises(ValueError, match="views projection"):
            await store.begin_run_from(REPO, "bad_full", full_current.version.id)

        await store.begin_run_from(REPO, LATER_RUN, first_struct.id)
        updated_bookshop = SysmlDocument(BOOKSHOP.path, "package Bookshop { part payments; }\n")
        await store.write(REPO, LATER_RUN, [updated_bookshop], message="re-run structure")
        second_struct = await store.publish(REPO, LATER_RUN, "structure", code_version="v1")

        current = await store.current(REPO)
        assert current is not None
        assert current.version == second_struct
        assert current.documents == (updated_bookshop, PAYMENTS, SEED)
        assert current.texts == ()

    async def test_publish_accepts_optional_realizations_map(self, store: ModelStore) -> None:
        await self._begun(store, BOOKSHOP, PAYMENTS)
        parts: dict[str, JsonValue] = {
            "Payments::Payments": {
                "patterns": ["services/payments/**"],
                "requirements_count": 2,
                "verification_cases": ["VerifyPayments"],
                "violated_verdicts": [],
            }
        }

        version = await store.publish(
            REPO,
            RUN,
            "structure",
            code_version="v1",
            realizations=parts,
        )
        parts["Payments::Payments"] = "mutated"

        current = await store.current(REPO)
        assert current is not None
        assert current.version == version
        retried = await store.publish(
            REPO,
            RUN,
            "structure",
            code_version="v1",
            realizations=parts,
        )
        assert retried == version
