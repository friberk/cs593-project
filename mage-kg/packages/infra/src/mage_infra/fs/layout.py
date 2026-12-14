"""Where a repository's `.mage/` artifacts and per-run work folders live on disk, and
`FsRepositoryFolders`, which removes the work folder."""

import contextlib
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from mage_core.repositories import RepositoryId
from mage_core.runs import RunId

from mage_infra.fs.threads import in_thread

MAGE_GITIGNORE_ENTRIES: Final[tuple[str, ...]] = (
    "index/",
    "history.sqlite3",
    "history.sqlite3-journal",
    ".lock",
    ".publishing/",
    ".model.old/",
)


def ensure_mage_gitignore(mage_dir: Path) -> None:
    """Create `<repo>/.mage/.gitignore` once if absent; never rewrite an existing file."""
    gitignore = mage_dir / ".gitignore"
    if gitignore.exists() or gitignore.is_symlink():
        return
    content = "\n".join(MAGE_GITIGNORE_ENTRIES) + "\n"
    with contextlib.suppress(FileExistsError), gitignore.open("x", encoding="utf-8") as handle:
        handle.write(content)


@dataclass(frozen=True)
class RepoMageLayout:
    """Layout of MAGE's per-repository folder under `<repo_root>/.mage/`."""

    repo_root: Path

    @property
    def root(self) -> Path:
        return self.repo_root / ".mage"

    @property
    def gitignore(self) -> Path:
        return self.root / ".gitignore"

    @property
    def lock(self) -> Path:
        return self.root / ".lock"

    @property
    def model(self) -> Path:
        return self.root / "model"

    @property
    def meta(self) -> Path:
        return self.root / "meta.json"

    @property
    def realizations(self) -> Path:
        return self.root / "realizations.json"

    @property
    def history(self) -> Path:
        return self.root / "history.sqlite3"

    @property
    def index(self) -> Path:
        return self.root / "index"

    @property
    def graph(self) -> Path:
        return self.index / "graph.json"

    @property
    def report(self) -> Path:
        return self.index / "report.md"

    @property
    def manifest(self) -> Path:
        return self.index / "manifest.json"

    @property
    def digests(self) -> Path:
        return self.index / "digests.json"

    @property
    def record(self) -> Path:
        return self.index / "index.json"


@dataclass(frozen=True)
class RunWorkLayout:
    """Layout of one run's workspace under `~/.mage/work/<repository_id>/<run_id>/`."""

    root: Path

    @property
    def index(self) -> Path:
        return self.root / "index"

    @property
    def memory(self) -> Path:
        return self.root / "memory"

    @property
    def turns(self) -> Path:
        return self.root / "turns"

    @property
    def objections(self) -> Path:
        return self.root / "objections.json"


@dataclass(frozen=True)
class WorkLayout:
    """Layout of a repository's work folder under `<work_root>/<repository_id>/`."""

    work_root: Path
    repository_id: RepositoryId

    @property
    def root(self) -> Path:
        return self.work_root / self.repository_id

    def run(self, run_id: RunId) -> RunWorkLayout:
        return RunWorkLayout(self.root / run_id)


@dataclass(frozen=True)
class FsRepositoryFolders:
    """The `RepositoryFolders` over `WorkLayout` (`<work_root>/<repository id>/`): removing one
    deletes that work folder, never following a symlink inside it."""

    work_root: Path

    async def remove(self, repository_id: RepositoryId) -> None:
        await in_thread(self._remove, repository_id)

    def _remove(self, repository_id: RepositoryId) -> None:
        shutil.rmtree(WorkLayout(self.work_root, repository_id).root, onexc=_missing_is_fine)


def _missing_is_fine(_function: object, _path: str, error: BaseException) -> None:
    if not isinstance(error, FileNotFoundError):
        raise error
