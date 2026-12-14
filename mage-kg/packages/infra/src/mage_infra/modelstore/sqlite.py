"""`SqliteModelStore`: content-addressed SQLite model store under `<repo>/.mage/`.

- `<repo>/.mage/history.sqlite3` uses SQLite's default rollback journal (`delete`) and
  `PRAGMA busy_timeout = 5000` (no WAL mode).
- `<repo>/.mage/model/` and `<repo>/.mage/meta.json` hold the newest published model on disk.
- `<work_dir(repo_id)>/<run_id>/turns/<segment>/` holds active turn checkouts (never `.git`).
- Read-only queries (`published`, `published_for_run`, `list_versions`, `versions`, `files_at`)
  check `history_db.is_file()` first and open with `?mode=ro` so fresh clones never create an
  empty database.
- `current()` is strictly read-only from disk (`meta.json` + `model/`) with no `_repair()` and
  no `repo_lock`.
"""

import contextlib
import copy
import hashlib
import json
import os
import shutil
import sqlite3
import stat
from collections.abc import (
    Awaitable,
    Callable,
    Collection,
    Generator,
    Iterable,
    Mapping,
    Sequence,
)
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Final, cast
from urllib.parse import quote

from mage_core.clock import Clock
from mage_core.drafts import (
    DesignDraft,
    DesignDraftId,
    DraftCheckReceipt,
    DraftConflict,
    DraftNotFound,
    DraftScope,
    DraftStatus,
    tree_sha256,
)
from mage_core.json import JsonValue
from mage_core.modelstore import (
    DEFAULT_SEED_EXCLUDE,
    CheckpointMetadata,
    ModelVersion,
    ModelVersionId,
    PublishedModel,
    TurnCheckout,
    TurnConflict,
    is_seed_excluded,
    is_views_projection,
)
from mage_core.repositories import RepositoryId
from mage_core.runs import RunId
from mage_core.specs import SPEC_SUFFIXES, SpecFile
from mage_core.sysml import SysmlDocument

from mage_infra.fs.layout import RepoMageLayout, RunWorkLayout
from mage_infra.fs.lock import repo_lock
from mage_infra.fs.threads import in_thread

BUSY_TIMEOUT_MS: Final = 5000
_BLOB_CHUNK_SIZE: Final = 500
_PUBLISHING: Final = ".publishing"
_MODEL_OLD: Final = ".model.old"
_OPENING_SUFFIX: Final = ".opening"

_SCHEMA_STATEMENTS: Final[tuple[str, ...]] = (
    """
    CREATE TABLE IF NOT EXISTS blobs (
        sha256  TEXT PRIMARY KEY,
        content BLOB NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS draft_commits (
        run_id      TEXT NOT NULL,
        seq         INTEGER NOT NULL,
        turn        TEXT,
        message     TEXT NOT NULL,
        tree_json   TEXT NOT NULL,
        created_at  TEXT NOT NULL,
        PRIMARY KEY (run_id, seq)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS turns (
        run_id   TEXT NOT NULL,
        turn     TEXT NOT NULL,
        base_seq INTEGER NOT NULL,
        merged   INTEGER NOT NULL DEFAULT 0 CHECK (merged IN (0, 1)),
        PRIMARY KEY (run_id, turn)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS published_versions (
        id              TEXT PRIMARY KEY,
        run_id          TEXT NOT NULL,
        pass_name       TEXT NOT NULL,
        code_version    TEXT NOT NULL,
        published_at    TEXT NOT NULL,
        tree_json       TEXT NOT NULL,
        checkpoint_json TEXT,
        UNIQUE (run_id, pass_name)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS design_drafts (
        draft_id           TEXT PRIMARY KEY,
        base_version_id    TEXT,
        base_tree_json     TEXT NOT NULL,
        branch_name        TEXT,
        title              TEXT NOT NULL,
        status             TEXT NOT NULL
            CHECK (status IN ('drafting', 'approved', 'reconciled', 'abandoned')),
        tree_json          TEXT NOT NULL,
        planned_scope_json TEXT NOT NULL,
        last_check_json    TEXT,
        approved_tree_sha  TEXT,
        approved_at        TEXT,
        approved_by        TEXT,
        created_at         TEXT NOT NULL,
        updated_at         TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_design_drafts_active
        ON design_drafts (status, branch_name)
        WHERE status IN ('drafting', 'approved')
    """,
)

_DRAFT_COLUMNS: Final = (
    "draft_id, base_version_id, base_tree_json, branch_name, title, status, "
    "tree_json, planned_scope_json, last_check_json, approved_tree_sha, "
    "approved_at, approved_by, created_at, updated_at"
)
_DRAFT_STATUSES: Final[frozenset[str]] = frozenset(
    {"drafting", "approved", "reconciled", "abandoned"}
)
_DRAFT_FILE_SUFFIXES: Final[frozenset[str]] = frozenset({".sysml", ".tla", ".cfg"})


class SqliteModelStore:
    """Content-addressed SQLite + disk model store under `<repo>/.mage/`."""

    def __init__(
        self,
        repo_dir: Callable[[RepositoryId], Awaitable[Path]],
        work_dir: Callable[[RepositoryId], Path],
        clock: Clock,
    ) -> None:
        self._repo_dir = repo_dir
        self._work_dir = work_dir
        self._clock = clock

    async def begin_run(
        self, repository_id: RepositoryId, run_id: RunId, *, seed: Sequence[SysmlDocument]
    ) -> None:
        repo_root = await self._repo_dir(repository_id)
        await in_thread(self._begin_run, repo_root, run_id, tuple(seed))

    async def begin_run_from(
        self,
        repository_id: RepositoryId,
        run_id: RunId,
        seed_version: ModelVersionId,
        exclude: Collection[str] = DEFAULT_SEED_EXCLUDE,
    ) -> None:
        repo_root = await self._repo_dir(repository_id)
        await in_thread(
            self._begin_run_from, repo_root, repository_id, run_id, seed_version, tuple(exclude)
        )

    async def open_turn(
        self, repository_id: RepositoryId, run_id: RunId, turn: str
    ) -> TurnCheckout:
        repo_root = await self._repo_dir(repository_id)
        work_root = self._work_dir(repository_id)
        return await in_thread(self._open_turn, repo_root, work_root, run_id, turn)

    async def close_turn(self, repository_id: RepositoryId, run_id: RunId, turn: str) -> bool:
        repo_root = await self._repo_dir(repository_id)
        work_root = self._work_dir(repository_id)
        return await in_thread(self._close_turn, repo_root, work_root, run_id, turn)

    async def documents(
        self, repository_id: RepositoryId, run_id: RunId
    ) -> tuple[SysmlDocument, ...]:
        repo_root = await self._repo_dir(repository_id)
        return await in_thread(self._documents, repo_root, run_id)

    async def texts(
        self, repository_id: RepositoryId, run_id: RunId, *, suffixes: tuple[str, ...]
    ) -> tuple[SpecFile, ...]:
        repo_root = await self._repo_dir(repository_id)
        return await in_thread(self._texts, repo_root, run_id, suffixes)

    async def write(
        self,
        repository_id: RepositoryId,
        run_id: RunId,
        documents: Sequence[SysmlDocument],
        *,
        message: str,
    ) -> None:
        repo_root = await self._repo_dir(repository_id)
        await in_thread(self._write, repo_root, run_id, tuple(documents), message)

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
        repo_root = await self._repo_dir(repository_id)
        copied_realizations = (
            copy.deepcopy(dict(realizations)) if realizations is not None else None
        )
        return await in_thread(
            self._publish,
            repo_root,
            repository_id,
            run_id,
            pass_name,
            code_version,
            checkpoint,
            copied_realizations,
        )

    async def current(self, repository_id: RepositoryId) -> PublishedModel | None:
        repo_root = await self._repo_dir(repository_id)
        return await in_thread(self._current, repo_root, repository_id)

    async def published(
        self, repository_id: RepositoryId, version_id: ModelVersionId
    ) -> PublishedModel | None:
        repo_root = await self._repo_dir(repository_id)
        return await in_thread(self._published, repo_root, repository_id, version_id)

    async def published_for_run(
        self, repository_id: RepositoryId, run_id: RunId
    ) -> PublishedModel | None:
        repo_root = await self._repo_dir(repository_id)
        return await in_thread(self._published_for_run, repo_root, repository_id, run_id)

    async def list_versions(
        self, repository_id: RepositoryId, *, include_projections: bool = True
    ) -> tuple[ModelVersion, ...]:
        repo_root = await self._repo_dir(repository_id)
        return await in_thread(self._list_versions, repo_root, repository_id, include_projections)

    async def open_draft(
        self,
        repository_id: RepositoryId,
        draft_id: DesignDraftId,
        *,
        title: str,
        seed: Sequence[SysmlDocument],
        base_version_id: ModelVersionId | None = None,
        branch_name: str | None = None,
    ) -> DesignDraft:
        repo_root = await self._repo_dir(repository_id)
        work_root = self._work_dir(repository_id)
        return await in_thread(
            self._open_draft,
            repo_root,
            work_root,
            draft_id,
            title,
            tuple(seed),
            base_version_id,
            branch_name,
        )

    async def list_drafts(
        self,
        repository_id: RepositoryId,
        *,
        status: DraftStatus | None = None,
        branch: str | None = None,
    ) -> tuple[DesignDraft, ...]:
        repo_root = await self._repo_dir(repository_id)
        return await in_thread(self._list_drafts, repo_root, status, branch)

    async def get_draft(
        self, repository_id: RepositoryId, draft_id: DesignDraftId
    ) -> DesignDraft | None:
        repo_root = await self._repo_dir(repository_id)
        return await in_thread(self._get_draft, repo_root, draft_id)

    async def draft_workspace(self, repository_id: RepositoryId, draft_id: DesignDraftId) -> Path:
        repo_root = await self._repo_dir(repository_id)
        work_root = self._work_dir(repository_id)
        return await in_thread(self._draft_workspace, repo_root, work_root, repository_id, draft_id)

    async def read_draft_documents(
        self,
        repository_id: RepositoryId,
        draft_id: DesignDraftId,
        *,
        base: bool = False,
        tree: Mapping[str, str] | None = None,
    ) -> tuple[SysmlDocument, ...]:
        repo_root = await self._repo_dir(repository_id)
        explicit_tree = dict(tree) if tree is not None else None
        return await in_thread(
            self._read_draft_documents,
            repo_root,
            repository_id,
            draft_id,
            base,
            explicit_tree,
        )

    async def save_draft_snapshot(
        self,
        repository_id: RepositoryId,
        draft_id: DesignDraftId,
        documents: Sequence[SysmlDocument] | None = None,
    ) -> DesignDraft:
        repo_root = await self._repo_dir(repository_id)
        work_root = self._work_dir(repository_id)
        docs = tuple(documents) if documents is not None else None
        return await in_thread(
            self._save_draft_snapshot, repo_root, work_root, repository_id, draft_id, docs
        )

    async def record_draft_check(
        self,
        repository_id: RepositoryId,
        draft_id: DesignDraftId,
        *,
        receipt: DraftCheckReceipt,
        planned_scope: DraftScope,
    ) -> DesignDraft:
        repo_root = await self._repo_dir(repository_id)
        return await in_thread(
            self._record_draft_check, repo_root, repository_id, draft_id, receipt, planned_scope
        )

    async def approve_draft(
        self,
        repository_id: RepositoryId,
        draft_id: DesignDraftId,
        *,
        approved_tree_sha: str,
        approved_by: str,
    ) -> DesignDraft:
        repo_root = await self._repo_dir(repository_id)
        return await in_thread(
            self._approve_draft, repo_root, repository_id, draft_id, approved_tree_sha, approved_by
        )

    async def commit_reconcile(
        self,
        repository_id: RepositoryId,
        draft_id: DesignDraftId,
        *,
        merged_tree: Mapping[str, str],
        new_blobs: Mapping[str, bytes] | None = None,
        code_version: str,
        realizations: Mapping[str, JsonValue] | None = None,
        checked_version_id: ModelVersionId | None = None,
    ) -> tuple[DesignDraft, ModelVersion]:
        repo_root = await self._repo_dir(repository_id)
        copied_realizations = (
            copy.deepcopy(dict(realizations)) if realizations is not None else None
        )
        return await in_thread(
            self._commit_reconcile,
            repo_root,
            repository_id,
            draft_id,
            dict(merged_tree),
            dict(new_blobs) if new_blobs is not None else None,
            code_version,
            copied_realizations,
            checked_version_id,
        )

    async def abandon_draft(
        self, repository_id: RepositoryId, draft_id: DesignDraftId
    ) -> DesignDraft:
        repo_root = await self._repo_dir(repository_id)
        return await in_thread(self._abandon_draft, repo_root, repository_id, draft_id)

    # Worker-thread implementations

    def _begin_run(self, repo_root: Path, run_id: RunId, seed: tuple[SysmlDocument, ...]) -> None:
        layout = RepoMageLayout(repo_root)
        with repo_lock(repo_root, blocking=True):
            _repair(layout)
            tree, blobs = _encode_documents(seed)
            created_at = _format_timestamp(self._clock.now())
            with contextlib.closing(_connect_rw(layout.history)) as conn, _begin_immediate(conn):
                _ensure_schema(conn)
                if conn.execute(
                    "SELECT 1 FROM draft_commits WHERE run_id = ? AND seq = 1",
                    (run_id,),
                ).fetchone():
                    return
                _insert_blobs(conn, blobs)
                conn.execute(
                    """
                    INSERT INTO draft_commits(run_id, seq, turn, message, tree_json, created_at)
                    VALUES (?, 1, NULL, ?, ?, ?)
                    """,
                    (run_id, f"begin run {run_id}", _canonical_tree_json(tree), created_at),
                )

    def _begin_run_from(
        self,
        repo_root: Path,
        repository_id: RepositoryId,
        run_id: RunId,
        seed_version: ModelVersionId,
        exclude: tuple[str, ...],
    ) -> None:
        layout = RepoMageLayout(repo_root)
        with repo_lock(repo_root, blocking=True):
            _repair(layout)
            if not layout.history.is_file():
                raise ValueError(
                    f"Unknown model version {seed_version!r} for repository {repository_id!r}."
                )
            created_at = _format_timestamp(self._clock.now())
            with contextlib.closing(_connect_rw(layout.history)) as conn, _begin_immediate(conn):
                _ensure_schema(conn)
                row = conn.execute(
                    "SELECT pass_name, tree_json FROM published_versions WHERE id = ?",
                    (seed_version,),
                ).fetchone()
                if row is None:
                    raise ValueError(
                        f"Unknown model version {seed_version!r} for repository {repository_id!r}."
                    )
                pass_name, raw_tree = cast(tuple[str, str], row)
                if is_views_projection(pass_name):
                    raise ValueError(
                        f"Cannot seed run {run_id!r} from views projection "
                        f"{pass_name!r} ({seed_version})."
                    )
                if conn.execute(
                    "SELECT 1 FROM draft_commits WHERE run_id = ? AND seq = 1",
                    (run_id,),
                ).fetchone():
                    return
                seed_tree = _decode_tree(raw_tree)
                filtered_tree = {
                    path: sha
                    for path, sha in seed_tree.items()
                    if not is_seed_excluded(path, exclude)
                }
                conn.execute(
                    """
                    INSERT INTO draft_commits(run_id, seq, turn, message, tree_json, created_at)
                    VALUES (?, 1, NULL, ?, ?, ?)
                    """,
                    (
                        run_id,
                        f"begin run {run_id}",
                        _canonical_tree_json(filtered_tree),
                        created_at,
                    ),
                )

    def _open_turn(
        self, repo_root: Path, work_root: Path, run_id: RunId, turn: str
    ) -> TurnCheckout:
        layout = RepoMageLayout(repo_root)
        if not layout.history.is_file():
            raise KeyError(run_id)
        segment = _segment(turn)
        turns_dir = RunWorkLayout(work_root / run_id).turns
        folder = turns_dir / segment
        opening = turns_dir / f"{segment}{_OPENING_SUFFIX}"
        already_exists = folder.exists()

        tree: dict[str, str] = {}
        blobs: dict[str, bytes] = {}
        with contextlib.closing(_connect_rw(layout.history)) as conn, _begin_immediate(conn):
            turn_row = conn.execute(
                "SELECT base_seq, merged FROM turns WHERE run_id = ? AND turn = ?",
                (run_id, turn),
            ).fetchone()
            if turn_row is None:
                latest_row = conn.execute(
                    "SELECT seq, tree_json FROM draft_commits "
                    "WHERE run_id = ? ORDER BY seq DESC LIMIT 1",
                    (run_id,),
                ).fetchone()
                if latest_row is None:
                    raise KeyError(run_id)
                base_seq, raw_tree = cast(tuple[int, str], latest_row)
                conn.execute(
                    "INSERT INTO turns(run_id, turn, base_seq, merged) VALUES (?, ?, ?, 0)",
                    (run_id, turn, base_seq),
                )
            else:
                base_seq, merged = cast(tuple[int, int], turn_row)
                if merged == 0:
                    commit_row = conn.execute(
                        "SELECT tree_json FROM draft_commits WHERE run_id = ? AND seq = ?",
                        (run_id, base_seq),
                    ).fetchone()
                else:
                    commit_row = conn.execute(
                        "SELECT tree_json FROM draft_commits "
                        "WHERE run_id = ? ORDER BY seq DESC LIMIT 1",
                        (run_id,),
                    ).fetchone()
                if commit_row is None:
                    raise KeyError(run_id)
                raw_tree = cast(str, commit_row[0])
            if not already_exists:
                tree = _decode_tree(raw_tree)
                blobs = _fetch_blobs(conn, tree.values())

        if not already_exists:
            turns_dir.mkdir(parents=True, exist_ok=True)
            _rmtree_or_unlink(opening)
            _materialize_tree(opening, tree, blobs)
            os.rename(opening, folder)
        return TurnCheckout(folder=folder, turn=turn)

    def _close_turn(self, repo_root: Path, work_root: Path, run_id: RunId, turn: str) -> bool:
        layout = RepoMageLayout(repo_root)
        if not layout.history.is_file():
            raise KeyError(run_id)
        folder = RunWorkLayout(work_root / run_id).turns / _segment(turn)
        checkout_present = folder.is_dir() and not folder.is_symlink()
        edited_files = _read_regular_files(folder) if checkout_present else {}
        edited_tree = {
            path: hashlib.sha256(data).hexdigest() for path, data in edited_files.items()
        }

        merged_now = False
        with contextlib.closing(_connect_rw(layout.history)) as conn, _begin_immediate(conn):
            turn_row = conn.execute(
                "SELECT base_seq, merged FROM turns WHERE run_id = ? AND turn = ?",
                (run_id, turn),
            ).fetchone()
            if turn_row is None:
                raise KeyError((run_id, turn))
            base_seq, already_merged = cast(tuple[int, int], turn_row)
            if already_merged == 1:
                merged_now = False
            else:
                base_row = conn.execute(
                    "SELECT tree_json FROM draft_commits WHERE run_id = ? AND seq = ?",
                    (run_id, base_seq),
                ).fetchone()
                latest_row = conn.execute(
                    "SELECT seq, tree_json FROM draft_commits "
                    "WHERE run_id = ? ORDER BY seq DESC LIMIT 1",
                    (run_id,),
                ).fetchone()
                if base_row is None or latest_row is None:
                    raise KeyError(run_id)
                base_tree = _decode_tree(cast(str, base_row[0]))
                latest_seq, latest_raw_tree = cast(tuple[int, str], latest_row)
                draft_tree = _decode_tree(latest_raw_tree)

                if not checkout_present or edited_tree == base_tree:
                    conn.execute(
                        "UPDATE turns SET merged = 1 WHERE run_id = ? AND turn = ?",
                        (run_id, turn),
                    )
                    merged_now = False
                else:
                    ours = _changed_paths(base_tree, draft_tree)
                    theirs = _changed_paths(base_tree, edited_tree)
                    if both := sorted(ours & theirs):
                        raise TurnConflict(turn=turn, paths=tuple(both))
                    new_tree = dict(draft_tree)
                    new_blobs: list[tuple[str, bytes]] = []
                    for path in theirs:
                        if path in edited_tree:
                            sha = edited_tree[path]
                            new_tree[path] = sha
                            new_blobs.append((sha, edited_files[path]))
                        else:
                            new_tree.pop(path, None)
                    if new_blobs:
                        conn.executemany(
                            "INSERT OR IGNORE INTO blobs(sha256, content) VALUES (?, ?)",
                            new_blobs,
                        )
                    created_at = _format_timestamp(self._clock.now())
                    conn.execute(
                        """
                        INSERT INTO draft_commits(
                            run_id, seq, turn, message, tree_json, created_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            run_id,
                            latest_seq + 1,
                            turn,
                            f"merge turn {turn}",
                            _canonical_tree_json(new_tree),
                            created_at,
                        ),
                    )
                    conn.execute(
                        "UPDATE turns SET merged = 1 WHERE run_id = ? AND turn = ?",
                        (run_id, turn),
                    )
                    merged_now = True

        _rmtree_or_unlink(folder)
        return merged_now

    def _documents(self, repo_root: Path, run_id: RunId) -> tuple[SysmlDocument, ...]:
        files = self._latest_draft_files(repo_root, run_id, suffixes=(".sysml",))
        return tuple(SysmlDocument(path, files[path].decode("utf-8")) for path in sorted(files))

    def _texts(
        self, repo_root: Path, run_id: RunId, suffixes: tuple[str, ...]
    ) -> tuple[SpecFile, ...]:
        files = self._latest_draft_files(repo_root, run_id, suffixes=suffixes)
        return tuple(SysmlDocument(path, files[path].decode("utf-8")) for path in sorted(files))

    def _latest_draft_files(
        self, repo_root: Path, run_id: RunId, *, suffixes: tuple[str, ...]
    ) -> dict[str, bytes]:
        layout = RepoMageLayout(repo_root)
        if not layout.history.is_file():
            raise KeyError(run_id)
        with contextlib.closing(_connect_ro(layout.history)) as conn, _begin_read(conn):
            row = conn.execute(
                "SELECT tree_json FROM draft_commits WHERE run_id = ? ORDER BY seq DESC LIMIT 1",
                (run_id,),
            ).fetchone()
            if row is None:
                raise KeyError(run_id)
            if not suffixes:
                return {}
            tree = _decode_tree(cast(str, row[0]))
            wanted = {path: sha for path, sha in tree.items() if path.endswith(suffixes)}
            if not wanted:
                return {}
            blobs = _fetch_blobs(conn, wanted.values())
            return {path: blobs[sha] for path, sha in wanted.items()}

    def _write(
        self,
        repo_root: Path,
        run_id: RunId,
        documents: tuple[SysmlDocument, ...],
        message: str,
    ) -> None:
        layout = RepoMageLayout(repo_root)
        if not layout.history.is_file():
            raise KeyError(run_id)
        updates, blobs = _encode_documents(documents)
        with contextlib.closing(_connect_rw(layout.history)) as conn, _begin_immediate(conn):
            row = conn.execute(
                "SELECT seq, tree_json FROM draft_commits "
                "WHERE run_id = ? ORDER BY seq DESC LIMIT 1",
                (run_id,),
            ).fetchone()
            if row is None:
                raise KeyError(run_id)
            latest_seq, raw_tree = cast(tuple[int, str], row)
            draft_tree = _decode_tree(raw_tree)
            new_tree = dict(draft_tree)
            new_tree.update(updates)
            if new_tree != draft_tree:
                if blobs:
                    conn.executemany(
                        "INSERT OR IGNORE INTO blobs(sha256, content) VALUES (?, ?)",
                        blobs,
                    )
                created_at = _format_timestamp(self._clock.now())
                conn.execute(
                    """
                    INSERT INTO draft_commits(run_id, seq, turn, message, tree_json, created_at)
                    VALUES (?, ?, NULL, ?, ?, ?)
                    """,
                    (
                        run_id,
                        latest_seq + 1,
                        message,
                        _canonical_tree_json(new_tree),
                        created_at,
                    ),
                )

    def _publish(
        self,
        repo_root: Path,
        repository_id: RepositoryId,
        run_id: RunId,
        pass_name: str,
        code_version: str,
        checkpoint: CheckpointMetadata | None,
        realizations: Mapping[str, JsonValue] | None,
    ) -> ModelVersion:
        layout = RepoMageLayout(repo_root)
        if not layout.history.is_file():
            raise KeyError(run_id)
        with contextlib.closing(_connect_rw(layout.history)) as conn, _begin_immediate(conn):
            existing = conn.execute(
                """
                SELECT id, run_id, pass_name, code_version, published_at, tree_json, checkpoint_json
                FROM published_versions
                WHERE run_id = ? AND pass_name = ?
                """,
                (run_id, pass_name),
            ).fetchone()
            if existing is not None:
                version = _version_from_row(repository_id, existing)
                tree = _decode_tree(cast(str, existing[5]))
            else:
                draft_row = conn.execute(
                    "SELECT tree_json FROM draft_commits "
                    "WHERE run_id = ? ORDER BY seq DESC LIMIT 1",
                    (run_id,),
                ).fetchone()
                if draft_row is None:
                    raise KeyError(run_id)
                tree = _decode_tree(cast(str, draft_row[0]))
                published_at = self._clock.now()
                version_id = _compute_version_id(run_id, pass_name, code_version, tree)
                checkpoint_json = _encode_checkpoint_json(checkpoint)
                conn.execute(
                    """
                    INSERT INTO published_versions(
                        id,
                        run_id,
                        pass_name,
                        code_version,
                        published_at,
                        tree_json,
                        checkpoint_json
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        version_id,
                        run_id,
                        pass_name,
                        code_version,
                        _format_timestamp(published_at),
                        _canonical_tree_json(tree),
                        checkpoint_json,
                    ),
                )
                version = ModelVersion(
                    id=version_id,
                    repository_id=repository_id,
                    run_id=run_id,
                    pass_name=pass_name,
                    code_version=code_version,
                    published_at=published_at,
                    checkpoint=_copy_checkpoint(checkpoint),
                )

        with repo_lock(repo_root, blocking=True):
            _repair(layout)
            with contextlib.closing(_connect_ro(layout.history)) as conn, _begin_read(conn):
                should_materialize = _is_newest_published(conn, version.id) and _disk_needs_swap(
                    layout, version.id, realizations
                )
                blobs = _fetch_blobs(conn, tree.values()) if should_materialize else {}
            if should_materialize:
                _materialize_published(layout, version, tree, blobs, realizations=realizations)
        return version

    def _current(self, repo_root: Path, repository_id: RepositoryId) -> PublishedModel | None:
        layout = RepoMageLayout(repo_root)
        if (
            not layout.meta.is_file()
            or layout.meta.is_symlink()
            or not layout.model.is_dir()
            or layout.model.is_symlink()
        ):
            return None
        version = _decode_meta_version(repository_id, layout.meta.read_text(encoding="utf-8"))
        files = _read_regular_files(layout.model)
        return _published_model_from_files(version, files)

    def _published(
        self, repo_root: Path, repository_id: RepositoryId, version_id: ModelVersionId
    ) -> PublishedModel | None:
        layout = RepoMageLayout(repo_root)
        if not layout.history.is_file():
            return None
        with contextlib.closing(_connect_ro(layout.history)) as conn, _begin_read(conn):
            row = conn.execute(
                """
                SELECT id, run_id, pass_name, code_version, published_at, tree_json, checkpoint_json
                FROM published_versions
                WHERE id = ?
                """,
                (version_id,),
            ).fetchone()
            if row is None:
                return None
            return _load_published_row(conn, repository_id, row)

    def _published_for_run(
        self, repo_root: Path, repository_id: RepositoryId, run_id: RunId
    ) -> PublishedModel | None:
        layout = RepoMageLayout(repo_root)
        if not layout.history.is_file():
            return None
        with contextlib.closing(_connect_ro(layout.history)) as conn, _begin_read(conn):
            row = conn.execute(
                """
                SELECT id, run_id, pass_name, code_version, published_at, tree_json, checkpoint_json
                FROM published_versions
                WHERE run_id = ?
                ORDER BY rowid DESC
                LIMIT 1
                """,
                (run_id,),
            ).fetchone()
            if row is None:
                return None
            return _load_published_row(conn, repository_id, row)

    def _list_versions(
        self, repo_root: Path, repository_id: RepositoryId, include_projections: bool
    ) -> tuple[ModelVersion, ...]:
        layout = RepoMageLayout(repo_root)
        if not layout.history.is_file():
            return ()
        with contextlib.closing(_connect_ro(layout.history)) as conn, _begin_read(conn):
            rows = conn.execute(
                """
                SELECT id, run_id, pass_name, code_version, published_at, tree_json, checkpoint_json
                FROM published_versions
                ORDER BY rowid DESC
                """
            ).fetchall()
        found = [_version_from_row(repository_id, row) for row in rows]
        if include_projections:
            return tuple(found)
        return tuple(v for v in found if not is_views_projection(v.pass_name))

    def _open_draft(
        self,
        repo_root: Path,
        work_root: Path,
        draft_id: DesignDraftId,
        title: str,
        seed: tuple[SysmlDocument, ...],
        base_version_id: ModelVersionId | None,
        branch_name: str | None,
    ) -> DesignDraft:
        layout = RepoMageLayout(repo_root)
        drafts_dir = work_root / "drafts"
        segment = _segment(draft_id)
        _validate_tree_paths(drafts_dir / segment, (doc.path for doc in seed))
        tree, blobs = _encode_documents(seed)
        now = self._clock.now()
        now_str = _format_timestamp(now)
        scope = DraftScope()
        scope_json = _encode_scope_json(scope)
        tree_json = _canonical_tree_json(tree)

        with repo_lock(repo_root, blocking=True):
            _repair(layout)
            with contextlib.closing(_connect_rw(layout.history)) as conn, _begin_immediate(conn):
                _ensure_schema(conn)
                if conn.execute(
                    "SELECT 1 FROM design_drafts WHERE draft_id = ?",
                    (draft_id,),
                ).fetchone():
                    raise DraftConflict(
                        draft_id=draft_id, reason=f"draft {draft_id!r} already exists"
                    )
                _insert_blobs(conn, blobs)
                conn.execute(
                    """
                    INSERT INTO design_drafts(
                        draft_id, base_version_id, base_tree_json, branch_name, title,
                        status, tree_json, planned_scope_json, last_check_json,
                        approved_tree_sha, approved_at, approved_by, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, 'drafting', ?, ?, NULL, NULL, NULL, NULL, ?, ?)
                    """,
                    (
                        draft_id,
                        base_version_id,
                        tree_json,
                        branch_name,
                        title,
                        tree_json,
                        scope_json,
                        now_str,
                        now_str,
                    ),
                )

        _replace_draft_workspace(drafts_dir, segment, tree, {sha: data for sha, data in blobs})
        return DesignDraft(
            draft_id=draft_id,
            base_version_id=base_version_id,
            base_tree=dict(tree),
            branch_name=branch_name,
            title=title,
            status="drafting",
            tree=dict(tree),
            planned_scope=scope,
            last_check=None,
            approved_tree_sha=None,
            approved_at=None,
            approved_by=None,
            created_at=now,
            updated_at=now,
        )

    def _list_drafts(
        self, repo_root: Path, status: DraftStatus | None, branch: str | None
    ) -> tuple[DesignDraft, ...]:
        layout = RepoMageLayout(repo_root)
        if not layout.history.is_file():
            return ()
        clauses: list[str] = []
        params: list[object] = []
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        if branch is not None:
            clauses.append("branch_name = ?")
            params.append(branch)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            f"SELECT {_DRAFT_COLUMNS} FROM design_drafts{where} "
            "ORDER BY updated_at DESC, rowid DESC"
        )
        with contextlib.closing(_connect_ro(layout.history)) as conn, _begin_read(conn):
            rows = conn.execute(sql, params).fetchall()
        return tuple(_draft_from_row(row) for row in rows)

    def _get_draft(self, repo_root: Path, draft_id: DesignDraftId) -> DesignDraft | None:
        layout = RepoMageLayout(repo_root)
        if not layout.history.is_file():
            return None
        with contextlib.closing(_connect_ro(layout.history)) as conn, _begin_read(conn):
            row = conn.execute(
                f"SELECT {_DRAFT_COLUMNS} FROM design_drafts WHERE draft_id = ?",
                (draft_id,),
            ).fetchone()
        return _draft_from_row(row) if row is not None else None

    def _draft_workspace(
        self,
        repo_root: Path,
        work_root: Path,
        repository_id: RepositoryId,
        draft_id: DesignDraftId,
    ) -> Path:
        layout = RepoMageLayout(repo_root)
        if not layout.history.is_file():
            raise DraftNotFound(repository_id=repository_id, draft_id=draft_id)
        drafts_dir = work_root / "drafts"
        segment = _segment(draft_id)
        workspace = drafts_dir / segment
        tree: dict[str, str] = {}
        blobs: dict[str, bytes] = {}
        needs_materialize = False
        with contextlib.closing(_connect_ro(layout.history)) as conn, _begin_read(conn):
            draft = _select_draft(conn, repository_id, draft_id)
            if workspace.is_symlink() or (workspace.exists() and not workspace.is_dir()):
                raise ValueError(f"Unsafe draft workspace path: {workspace}")
            if not workspace.exists():
                tree = dict(draft.tree)
                blobs = _fetch_blobs(conn, tree.values())
                needs_materialize = True
        if needs_materialize:
            _materialize_missing_workspace(drafts_dir, segment, tree, blobs)
        return workspace

    def _read_draft_documents(
        self,
        repo_root: Path,
        repository_id: RepositoryId,
        draft_id: DesignDraftId,
        base: bool,
        explicit_tree: dict[str, str] | None = None,
    ) -> tuple[SysmlDocument, ...]:
        layout = RepoMageLayout(repo_root)
        if not layout.history.is_file():
            raise DraftNotFound(repository_id=repository_id, draft_id=draft_id)
        column = "base_tree_json" if base else "tree_json"
        with contextlib.closing(_connect_ro(layout.history)) as conn, _begin_read(conn):
            row = conn.execute(
                f"SELECT {column} FROM design_drafts WHERE draft_id = ?",
                (draft_id,),
            ).fetchone()
            if row is None:
                raise DraftNotFound(repository_id=repository_id, draft_id=draft_id)
            tree = explicit_tree if explicit_tree is not None else _decode_tree(cast(str, row[0]))
            blobs = _fetch_blobs(conn, tree.values())
        return tuple(
            SysmlDocument(path, blobs[tree[path]].decode("utf-8")) for path in sorted(tree)
        )

    def _save_draft_snapshot(
        self,
        repo_root: Path,
        work_root: Path,
        repository_id: RepositoryId,
        draft_id: DesignDraftId,
        documents: tuple[SysmlDocument, ...] | None,
    ) -> DesignDraft:
        layout = RepoMageLayout(repo_root)
        if not layout.history.is_file():
            raise DraftNotFound(repository_id=repository_id, draft_id=draft_id)
        drafts_dir = work_root / "drafts"
        segment = _segment(draft_id)
        workspace = drafts_dir / segment

        if documents is not None:
            _validate_tree_paths(workspace, (doc.path for doc in documents))
            new_tree, new_blobs = _encode_documents(documents)
            now = self._clock.now()
            with contextlib.closing(_connect_rw(layout.history)) as conn, _begin_immediate(conn):
                _ensure_schema(conn)
                draft = _select_draft(conn, repository_id, draft_id)
                if draft.status in ("reconciled", "abandoned"):
                    raise DraftConflict(
                        draft_id=draft_id, reason=f"cannot modify {draft.status} draft"
                    )
                _insert_blobs(conn, new_blobs)
                conn.execute(
                    "UPDATE design_drafts SET tree_json = ?, updated_at = ? WHERE draft_id = ?",
                    (_canonical_tree_json(new_tree), _format_timestamp(now), draft_id),
                )
            _replace_draft_workspace(
                drafts_dir, segment, new_tree, {sha: data for sha, data in new_blobs}
            )
            return replace(draft, tree=new_tree, updated_at=now)

        now = self._clock.now()
        materialize_blobs: dict[str, bytes] | None = None
        existing_tree: dict[str, str] = {}
        with contextlib.closing(_connect_rw(layout.history)) as conn, _begin_immediate(conn):
            _ensure_schema(conn)
            draft = _select_draft(conn, repository_id, draft_id)
            if draft.status in ("reconciled", "abandoned"):
                raise DraftConflict(draft_id=draft_id, reason=f"cannot modify {draft.status} draft")
            if not workspace.exists():
                existing_tree = dict(draft.tree)
                materialize_blobs = _fetch_blobs(conn, existing_tree.values())
                new_tree = dict(existing_tree)
                new_blobs: list[tuple[str, bytes]] = []
            elif workspace.is_symlink() or not workspace.is_dir():
                raise ValueError(f"Unsafe draft workspace path: {workspace}")
            else:
                files = _read_regular_files(workspace, suffixes=_DRAFT_FILE_SUFFIXES)
                new_tree = {path: hashlib.sha256(data).hexdigest() for path, data in files.items()}
                blobs_by_sha = {new_tree[path]: data for path, data in files.items()}
                new_blobs = list(blobs_by_sha.items())
            _insert_blobs(conn, new_blobs)
            conn.execute(
                "UPDATE design_drafts SET tree_json = ?, updated_at = ? WHERE draft_id = ?",
                (_canonical_tree_json(new_tree), _format_timestamp(now), draft_id),
            )
        if materialize_blobs is not None:
            _materialize_missing_workspace(drafts_dir, segment, existing_tree, materialize_blobs)
        return replace(draft, tree=new_tree, updated_at=now)

    def _record_draft_check(
        self,
        repo_root: Path,
        repository_id: RepositoryId,
        draft_id: DesignDraftId,
        receipt: DraftCheckReceipt,
        planned_scope: DraftScope,
    ) -> DesignDraft:
        layout = RepoMageLayout(repo_root)
        if not layout.history.is_file():
            raise DraftNotFound(repository_id=repository_id, draft_id=draft_id)
        now = self._clock.now()
        receipt_json = _encode_check_receipt_json(receipt)
        scope_json = _encode_scope_json(planned_scope)
        with contextlib.closing(_connect_rw(layout.history)) as conn, _begin_immediate(conn):
            _ensure_schema(conn)
            draft = _select_draft(conn, repository_id, draft_id)
            if draft.status in ("reconciled", "abandoned"):
                raise DraftConflict(
                    draft_id=draft_id, reason=f"cannot record check on {draft.status} draft"
                )
            conn.execute(
                """
                UPDATE design_drafts
                SET last_check_json = ?, planned_scope_json = ?, updated_at = ?
                WHERE draft_id = ?
                """,
                (receipt_json, scope_json, _format_timestamp(now), draft_id),
            )
        return replace(draft, last_check=receipt, planned_scope=planned_scope, updated_at=now)

    def _approve_draft(
        self,
        repo_root: Path,
        repository_id: RepositoryId,
        draft_id: DesignDraftId,
        approved_tree_sha: str,
        approved_by: str,
    ) -> DesignDraft:
        layout = RepoMageLayout(repo_root)
        if not layout.history.is_file():
            raise DraftNotFound(repository_id=repository_id, draft_id=draft_id)
        now = self._clock.now()
        now_str = _format_timestamp(now)
        with contextlib.closing(_connect_rw(layout.history)) as conn, _begin_immediate(conn):
            _ensure_schema(conn)
            draft = _select_draft(conn, repository_id, draft_id)
            if draft.status not in ("drafting", "approved"):
                raise DraftConflict(
                    draft_id=draft_id, reason=f"cannot approve {draft.status} draft"
                )
            current_sha = tree_sha256(draft.tree)
            if approved_tree_sha != current_sha:
                raise DraftConflict(
                    draft_id=draft_id,
                    reason="approved_tree_sha does not match current draft tree",
                )
            receipt = draft.last_check
            if receipt is None or receipt.tree_sha256 != current_sha:
                raise DraftConflict(
                    draft_id=draft_id,
                    reason="draft has no matching check receipt for current tree",
                )
            if not receipt.valid or receipt.problems_count != 0 or receipt.tlc_violated != 0:
                raise DraftConflict(
                    draft_id=draft_id,
                    reason="draft check receipt has errors or TLC violations",
                )
            conn.execute(
                """
                UPDATE design_drafts
                SET status = 'approved',
                    approved_tree_sha = ?,
                    approved_at = ?,
                    approved_by = ?,
                    updated_at = ?
                WHERE draft_id = ?
                """,
                (approved_tree_sha, now_str, approved_by, now_str, draft_id),
            )
        return replace(
            draft,
            status="approved",
            approved_tree_sha=approved_tree_sha,
            approved_at=now,
            approved_by=approved_by,
            updated_at=now,
        )

    def _commit_reconcile(
        self,
        repo_root: Path,
        repository_id: RepositoryId,
        draft_id: DesignDraftId,
        merged_tree: dict[str, str],
        new_blobs: dict[str, bytes] | None,
        code_version: str,
        realizations: Mapping[str, JsonValue] | None,
        checked_version_id: ModelVersionId | None,
    ) -> tuple[DesignDraft, ModelVersion]:
        layout = RepoMageLayout(repo_root)
        _validate_tree_paths(layout.model, merged_tree)
        if not layout.history.is_file():
            raise DraftNotFound(repository_id=repository_id, draft_id=draft_id)

        with repo_lock(repo_root, blocking=True):
            _repair(layout)
            should_materialize = False
            materialize_tree: Mapping[str, str] = {}
            blobs: dict[str, bytes] = {}
            with contextlib.closing(_connect_rw(layout.history)) as conn, _begin_immediate(conn):
                _ensure_schema(conn)
                draft = _select_draft(conn, repository_id, draft_id)
                if draft.status == "reconciled":
                    existing = conn.execute(
                        """
                        SELECT id, run_id, pass_name, code_version,
                               published_at, tree_json, checkpoint_json
                        FROM published_versions
                        WHERE run_id = ? AND pass_name = 'reconcile'
                        """,
                        (draft_id,),
                    ).fetchone()
                    if existing is None:
                        raise DraftConflict(
                            draft_id=draft_id,
                            reason="draft is marked reconciled without a published version",
                        )
                    version = _version_from_row(repository_id, existing)
                    pub_tree = _decode_tree(cast(str, existing[5]))
                    if _is_newest_published(conn, version.id) and _disk_needs_swap(
                        layout, version.id, realizations
                    ):
                        blobs = _fetch_blobs(conn, pub_tree.values())
                        materialize_tree = pub_tree
                        should_materialize = True
                else:
                    if draft.status != "approved":
                        raise DraftConflict(
                            draft_id=draft_id,
                            reason=f"draft status is {draft.status!r}, expected 'approved'",
                        )
                    if (
                        draft.approved_tree_sha is None
                        or tree_sha256(draft.tree) != draft.approved_tree_sha
                    ):
                        raise DraftConflict(
                            draft_id=draft_id,
                            reason="draft tree changed since approval (approved_tree_sha)",
                        )
                    if _disk_meta_version_id(layout) != checked_version_id:
                        raise DraftConflict(
                            draft_id=draft_id,
                            reason="published model version changed before reconcile commit",
                        )
                    newest_row = conn.execute(
                        "SELECT id FROM published_versions ORDER BY rowid DESC LIMIT 1"
                    ).fetchone()
                    if newest_row is not None and cast(str, newest_row[0]) != checked_version_id:
                        raise DraftConflict(
                            draft_id=draft_id,
                            reason="published model version changed before reconcile commit",
                        )
                    if new_blobs:
                        _insert_blobs(conn, list(new_blobs.items()))
                    blobs = _fetch_blobs(conn, merged_tree.values())
                    published_at = self._clock.now()
                    published_at_str = _format_timestamp(published_at)
                    version_id = _compute_version_id(
                        str(draft_id), "reconcile", code_version, merged_tree
                    )
                    try:
                        conn.execute(
                            """
                            INSERT INTO published_versions(
                                id, run_id, pass_name, code_version,
                                published_at, tree_json, checkpoint_json
                            )
                            VALUES (?, ?, 'reconcile', ?, ?, ?, NULL)
                            """,
                            (
                                version_id,
                                draft_id,
                                code_version,
                                published_at_str,
                                _canonical_tree_json(merged_tree),
                            ),
                        )
                    except sqlite3.IntegrityError as exc:
                        raise DraftConflict(
                            draft_id=draft_id,
                            reason=f"reconcile publication conflict for {draft_id!r}",
                        ) from exc
                    conn.execute(
                        "UPDATE design_drafts SET status = 'reconciled', updated_at = ? "
                        "WHERE draft_id = ?",
                        (published_at_str, draft_id),
                    )
                    draft = replace(draft, status="reconciled", updated_at=published_at)
                    version = ModelVersion(
                        id=version_id,
                        repository_id=repository_id,
                        run_id=str(draft_id),
                        pass_name="reconcile",
                        code_version=code_version,
                        published_at=published_at,
                        checkpoint=None,
                    )
                    should_materialize = _is_newest_published(conn, version.id)
                    materialize_tree = merged_tree
            if should_materialize:
                _materialize_published(
                    layout, version, materialize_tree, blobs, realizations=realizations
                )
            return draft, version

    def _abandon_draft(
        self, repo_root: Path, repository_id: RepositoryId, draft_id: DesignDraftId
    ) -> DesignDraft:
        layout = RepoMageLayout(repo_root)
        if not layout.history.is_file():
            raise DraftNotFound(repository_id=repository_id, draft_id=draft_id)
        now = self._clock.now()
        with contextlib.closing(_connect_rw(layout.history)) as conn, _begin_immediate(conn):
            _ensure_schema(conn)
            draft = _select_draft(conn, repository_id, draft_id)
            if draft.status == "reconciled":
                raise DraftConflict(draft_id=draft_id, reason="cannot abandon a reconciled draft")
            if draft.status == "abandoned":
                return draft
            conn.execute(
                "UPDATE design_drafts SET status = 'abandoned', updated_at = ? WHERE draft_id = ?",
                (_format_timestamp(now), draft_id),
            )
        return replace(draft, status="abandoned", updated_at=now)


# Local-only read-only traceability helpers


def versions(history_db: Path) -> list[tuple[str, str, str]]:
    """Return `(id, run_id, pass_name)` newest-first from `history_db`, or `[]` if absent."""
    if not history_db.is_file():
        return []
    with contextlib.closing(_connect_ro(history_db)) as conn, _begin_read(conn):
        rows = conn.execute(
            "SELECT id, run_id, pass_name FROM published_versions ORDER BY rowid DESC"
        ).fetchall()
    return [(cast(str, r[0]), cast(str, r[1]), cast(str, r[2])) for r in rows]


def files_at(
    history_db: Path, version_id: str, suffixes: tuple[str, ...] = (".sysml",)
) -> dict[str, str]:
    """Reconstruct `{path: content}` for `version_id` from `history_db` (read-only), or `{}`."""
    if not history_db.is_file() or not suffixes:
        return {}
    with contextlib.closing(_connect_ro(history_db)) as conn, _begin_read(conn):
        row = conn.execute(
            "SELECT tree_json FROM published_versions WHERE id = ?",
            (version_id,),
        ).fetchone()
        if row is None:
            return {}
        tree = _decode_tree(cast(str, row[0]))
        wanted = {path: sha for path, sha in tree.items() if path.endswith(suffixes)}
        if not wanted:
            return {}
        blobs = _fetch_blobs(conn, wanted.values())
    return {path: blobs[wanted[path]].decode("utf-8") for path in sorted(wanted)}


# Private helpers


def _connect_rw(history_db: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(history_db, isolation_level=None, timeout=BUSY_TIMEOUT_MS / 1000)
    conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
    return conn


def _connect_ro(history_db: Path) -> sqlite3.Connection:
    uri = f"file:{quote(os.path.abspath(history_db))}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, isolation_level=None, timeout=BUSY_TIMEOUT_MS / 1000)
    conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
    return conn


@contextmanager
def _begin_immediate(conn: sqlite3.Connection) -> Generator[None]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    else:
        if conn.in_transaction:
            conn.execute("COMMIT")


@contextmanager
def _begin_read(conn: sqlite3.Connection) -> Generator[None]:
    conn.execute("BEGIN")
    try:
        yield
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    else:
        if conn.in_transaction:
            conn.execute("COMMIT")


def _ensure_schema(conn: sqlite3.Connection) -> None:
    for statement in _SCHEMA_STATEMENTS:
        conn.execute(statement)


def _segment(turn: str) -> str:
    quoted = quote(turn, safe="@")
    if quoted.startswith("."):
        return "%2E" + quoted[1:]
    return quoted or "%"


def _encode_documents(
    documents: Sequence[SysmlDocument],
) -> tuple[dict[str, str], list[tuple[str, bytes]]]:
    tree: dict[str, str] = {}
    blobs_by_sha: dict[str, bytes] = {}
    for document in documents:
        data = document.text.encode("utf-8")
        sha = hashlib.sha256(data).hexdigest()
        tree[document.path] = sha
        blobs_by_sha[sha] = data
    return tree, list(blobs_by_sha.items())


def _canonical_tree_json(tree: Mapping[str, str]) -> str:
    return json.dumps(dict(tree), sort_keys=True, separators=(",", ":"))


def _decode_tree(raw: str) -> dict[str, str]:
    loaded: object = json.loads(raw)
    if not isinstance(loaded, dict):
        raise ValueError("tree_json must be a JSON object")
    items = cast(dict[object, object], loaded)
    if not all(isinstance(k, str) and isinstance(v, str) for k, v in items.items()):
        raise ValueError("tree_json entries must be strings")
    return {cast(str, k): cast(str, v) for k, v in items.items()}


def _compute_version_id(
    run_id: RunId, pass_name: str, code_version: str, tree: Mapping[str, str]
) -> ModelVersionId:
    payload = json.dumps(
        [run_id, pass_name, code_version, dict(tree)],
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return ModelVersionId(hashlib.sha256(payload).hexdigest())


def _format_timestamp(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError(f"a naive datetime has no zone, so it cannot be stored: {value!r}")
    return value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _encode_checkpoint(checkpoint: CheckpointMetadata) -> dict[str, JsonValue]:
    return {
        "last_semantic_stage": checkpoint.last_semantic_stage,
        "completed_stages": list(checkpoint.completed_stages),
        "code_version": checkpoint.code_version,
        "digests_sha256": checkpoint.digests_sha256,
        "graph_sha256": checkpoint.graph_sha256,
        "workflow_revision": checkpoint.workflow_revision,
        "effective_policies": copy.deepcopy(dict(checkpoint.effective_policies)),
    }


def _encode_checkpoint_json(checkpoint: CheckpointMetadata | None) -> str | None:
    if checkpoint is None:
        return None
    return json.dumps(
        _encode_checkpoint(checkpoint),
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def _decode_checkpoint_obj(loaded: object) -> CheckpointMetadata | None:
    if loaded is None:
        return None
    if not isinstance(loaded, dict):
        raise ValueError("checkpoint metadata must be a JSON object")
    data = cast(dict[str, object], loaded)
    last_stage = data.get("last_semantic_stage")
    completed = data.get("completed_stages")
    code_version = data.get("code_version")
    digests_sha256 = data.get("digests_sha256")
    graph_sha256 = data.get("graph_sha256")
    workflow_revision = data.get("workflow_revision")
    effective_policies = data.get("effective_policies")
    if (
        not isinstance(last_stage, str)
        or not isinstance(completed, list)
        or not all(isinstance(stage, str) for stage in cast(list[object], completed))
        or not isinstance(code_version, str)
        or not isinstance(digests_sha256, str)
        or not isinstance(graph_sha256, str)
        or not isinstance(workflow_revision, int)
        or isinstance(workflow_revision, bool)
        or not isinstance(effective_policies, dict)
    ):
        raise ValueError("checkpoint metadata has invalid field types")
    return CheckpointMetadata(
        last_semantic_stage=last_stage,
        completed_stages=tuple(cast(list[str], completed)),
        code_version=code_version,
        digests_sha256=digests_sha256,
        graph_sha256=graph_sha256,
        workflow_revision=workflow_revision,
        effective_policies=copy.deepcopy(cast(dict[str, JsonValue], effective_policies)),
    )


def _decode_checkpoint_json(raw: str | None) -> CheckpointMetadata | None:
    if raw is None:
        return None
    return _decode_checkpoint_obj(json.loads(raw))


def _copy_checkpoint(checkpoint: CheckpointMetadata | None) -> CheckpointMetadata | None:
    if checkpoint is None:
        return None
    return replace(
        checkpoint,
        effective_policies=copy.deepcopy(dict(checkpoint.effective_policies)),
    )


def _version_from_row(repository_id: RepositoryId, row: tuple[object, ...]) -> ModelVersion:
    vid, run_id, pass_name, code_version, published_at, _tree_json, checkpoint_json = cast(
        tuple[str, str, str, str, str, str, str | None], row
    )
    return ModelVersion(
        id=ModelVersionId(vid),
        repository_id=repository_id,
        run_id=run_id,
        pass_name=pass_name,
        code_version=code_version,
        published_at=datetime.fromisoformat(published_at),
        checkpoint=_decode_checkpoint_json(checkpoint_json),
    )


def _fetch_blobs(conn: sqlite3.Connection, hashes: Iterable[str]) -> dict[str, bytes]:
    unique = tuple(dict.fromkeys(hashes))
    if not unique:
        return {}
    found: dict[str, bytes] = {}
    for start in range(0, len(unique), _BLOB_CHUNK_SIZE):
        chunk = unique[start : start + _BLOB_CHUNK_SIZE]
        placeholders = ",".join("?" for _ in chunk)
        rows = conn.execute(
            f"SELECT sha256, content FROM blobs WHERE sha256 IN ({placeholders})",
            chunk,
        ).fetchall()
        for sha, content in rows:
            found[cast(str, sha)] = bytes(cast(bytes, content))
    missing = [sha for sha in unique if sha not in found]
    if missing:
        raise KeyError(missing[0])
    return found


def _load_published_row(
    conn: sqlite3.Connection, repository_id: RepositoryId, row: tuple[object, ...]
) -> PublishedModel:
    version = _version_from_row(repository_id, row)
    tree = _decode_tree(cast(str, row[5]))
    blobs = _fetch_blobs(conn, tree.values())
    files = {path: blobs[sha] for path, sha in tree.items()}
    return _published_model_from_files(version, files)


def _published_model_from_files(
    version: ModelVersion, files: Mapping[str, bytes]
) -> PublishedModel:
    documents = tuple(
        SysmlDocument(path, files[path].decode("utf-8"))
        for path in sorted(files)
        if path.endswith(".sysml")
    )
    texts = tuple(
        SysmlDocument(path, files[path].decode("utf-8"))
        for path in sorted(files)
        if path.endswith(SPEC_SUFFIXES)
    )
    return PublishedModel(version=version, documents=documents, texts=texts)


def _safe_target(root: Path, rel_path: str) -> Path:
    pure = PurePosixPath(rel_path)
    if (
        not rel_path
        or pure.is_absolute()
        or not pure.parts
        or ".." in pure.parts
        or "." in pure.parts
    ):
        raise ValueError(f"Unsafe relative model path: {rel_path!r}")
    return root.joinpath(*pure.parts)


def _materialize_tree(root: Path, tree: Mapping[str, str], blobs: Mapping[str, bytes]) -> None:
    root.mkdir(parents=True, exist_ok=True)
    for rel_path, sha in sorted(tree.items()):
        target = _safe_target(root, rel_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(blobs[sha])


def _read_regular_files(root: Path, *, suffixes: frozenset[str] | None = None) -> dict[str, bytes]:
    found: dict[str, bytes] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        here = Path(dirpath)
        dirnames[:] = sorted(
            name for name in dirnames if not name.startswith(".") and not (here / name).is_symlink()
        )
        for name in sorted(filenames):
            if name.startswith("."):
                continue
            if suffixes is not None and PurePosixPath(name).suffix.lower() not in suffixes:
                continue
            entry = here / name
            try:
                mode = entry.lstat().st_mode
            except OSError:
                continue
            if not stat.S_ISREG(mode):
                continue
            rel = entry.relative_to(root).as_posix()
            found[rel] = entry.read_bytes()
    return found


def _changed_paths(before: Mapping[str, str], after: Mapping[str, str]) -> set[str]:
    return {path for path in before.keys() | after.keys() if before.get(path) != after.get(path)}


def _rmtree_or_unlink(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink(missing_ok=True)
    elif path.is_dir():
        shutil.rmtree(path, ignore_errors=True)


def _encode_meta_json(version: ModelVersion) -> str:
    payload: dict[str, JsonValue] = {
        "id": str(version.id),
        "run_id": version.run_id,
        "pass_name": version.pass_name,
        "code_version": version.code_version,
        "published_at": _format_timestamp(version.published_at),
    }
    if version.checkpoint is not None:
        payload["checkpoint"] = _encode_checkpoint(version.checkpoint)
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _encode_realizations_json(
    version_id: ModelVersionId, realizations: Mapping[str, JsonValue]
) -> str:
    payload: dict[str, JsonValue] = {
        "version_id": str(version_id),
        "parts": copy.deepcopy(dict(realizations)),
    }
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _decode_meta_version(repository_id: RepositoryId, raw_text: str) -> ModelVersion:
    loaded: object = json.loads(raw_text)
    if not isinstance(loaded, dict):
        raise ValueError("meta.json must be a JSON object")
    data = cast(dict[str, object], loaded)
    vid = data.get("id")
    run_id = data.get("run_id")
    pass_name = data.get("pass_name")
    code_version = data.get("code_version")
    published_at = data.get("published_at")
    if (
        not isinstance(vid, str)
        or not isinstance(run_id, str)
        or not isinstance(pass_name, str)
        or not isinstance(code_version, str)
        or not isinstance(published_at, str)
    ):
        raise ValueError("meta.json has invalid or missing fields")
    return ModelVersion(
        id=ModelVersionId(vid),
        repository_id=repository_id,
        run_id=run_id,
        pass_name=pass_name,
        code_version=code_version,
        published_at=datetime.fromisoformat(published_at),
        checkpoint=_decode_checkpoint_obj(data.get("checkpoint")),
    )


def _disk_matches(layout: RepoMageLayout, version_id: ModelVersionId) -> bool:
    if (
        not layout.meta.is_file()
        or layout.meta.is_symlink()
        or not layout.model.is_dir()
        or layout.model.is_symlink()
    ):
        return False
    try:
        loaded: object = json.loads(layout.meta.read_text(encoding="utf-8"))
    except OSError, UnicodeDecodeError, json.JSONDecodeError:
        return False
    return isinstance(loaded, dict) and cast(dict[str, object], loaded).get("id") == version_id


def _realizations_matches(layout: RepoMageLayout, version_id: ModelVersionId) -> bool:
    if not layout.realizations.is_file() or layout.realizations.is_symlink():
        return False
    try:
        loaded: object = json.loads(layout.realizations.read_text(encoding="utf-8"))
    except OSError, UnicodeDecodeError, json.JSONDecodeError:
        return False
    return (
        isinstance(loaded, dict) and cast(dict[str, object], loaded).get("version_id") == version_id
    )


def _repair(layout: RepoMageLayout) -> None:
    """Repair interrupted `publish()` swaps inside `repo_lock`; never called by `current()`."""
    publishing = layout.root / _PUBLISHING
    model_old = layout.root / _MODEL_OLD
    staged_meta = publishing / "meta.json"
    staged_model = publishing / "model"
    staged_realizations = publishing / "realizations.json"

    if staged_meta.is_file() and not staged_meta.is_symlink():
        if staged_model.is_dir() and not staged_model.is_symlink():
            if layout.model.exists() or layout.model.is_symlink():
                _rmtree_or_unlink(model_old)
                layout.model.rename(model_old)
            staged_model.rename(layout.model)
        if staged_realizations.is_file() and not staged_realizations.is_symlink():
            os.replace(staged_realizations, layout.realizations)
        os.replace(staged_meta, layout.meta)
        _rmtree_or_unlink(model_old)
        _rmtree_or_unlink(publishing)
    elif (
        model_old.is_dir()
        and not model_old.is_symlink()
        and not layout.model.exists()
        and not layout.model.is_symlink()
    ):
        model_old.rename(layout.model)
        _rmtree_or_unlink(publishing)
    else:
        _rmtree_or_unlink(model_old)
        _rmtree_or_unlink(publishing)


def _materialize_published(
    layout: RepoMageLayout,
    version: ModelVersion,
    tree: Mapping[str, str],
    blobs: Mapping[str, bytes],
    *,
    realizations: Mapping[str, JsonValue] | None = None,
) -> None:
    publishing = layout.root / _PUBLISHING
    model_old = layout.root / _MODEL_OLD
    _rmtree_or_unlink(publishing)
    _rmtree_or_unlink(model_old)

    staged_model = publishing / "model"
    _materialize_tree(staged_model, tree, blobs)
    staged_realizations = publishing / "realizations.json"
    if realizations is not None:
        realizations_tmp = publishing / ".realizations.tmp"
        realizations_tmp.write_text(
            _encode_realizations_json(version.id, realizations), encoding="utf-8"
        )
        os.replace(realizations_tmp, staged_realizations)

    meta_tmp = publishing / ".meta.tmp"
    meta_tmp.write_text(_encode_meta_json(version), encoding="utf-8")
    staged_meta = publishing / "meta.json"
    os.replace(meta_tmp, staged_meta)

    if layout.model.exists() or layout.model.is_symlink():
        layout.model.rename(model_old)
    staged_model.rename(layout.model)
    if staged_realizations.is_file() and not staged_realizations.is_symlink():
        os.replace(staged_realizations, layout.realizations)
    elif realizations is None:
        _rmtree_or_unlink(layout.realizations)
    os.replace(staged_meta, layout.meta)
    _rmtree_or_unlink(model_old)
    _rmtree_or_unlink(publishing)


def _insert_blobs(conn: sqlite3.Connection, blobs: Sequence[tuple[str, bytes]]) -> None:
    if blobs:
        conn.executemany(
            "INSERT OR IGNORE INTO blobs(sha256, content) VALUES (?, ?)",
            blobs,
        )


def _is_newest_published(conn: sqlite3.Connection, version_id: ModelVersionId) -> bool:
    newest_row = conn.execute(
        "SELECT id FROM published_versions ORDER BY rowid DESC LIMIT 1"
    ).fetchone()
    return newest_row is not None and cast(str, newest_row[0]) == version_id


def _disk_needs_swap(
    layout: RepoMageLayout,
    version_id: ModelVersionId,
    realizations: Mapping[str, JsonValue] | None,
) -> bool:
    return not _disk_matches(layout, version_id) or (
        realizations is not None and not _realizations_matches(layout, version_id)
    )


def _disk_meta_version_id(layout: RepoMageLayout) -> ModelVersionId | None:
    if not layout.meta.is_file() or layout.meta.is_symlink():
        return None
    loaded: object = json.loads(layout.meta.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError("meta.json must be a JSON object")
    vid = cast(dict[str, object], loaded).get("id")
    if not isinstance(vid, str):
        raise ValueError("meta.json has invalid or missing id")
    return ModelVersionId(vid)


def _validate_tree_paths(root: Path, paths: Iterable[str]) -> None:
    for rel_path in paths:
        _safe_target(root, rel_path)


def _replace_draft_workspace(
    drafts_dir: Path, segment: str, tree: Mapping[str, str], blobs: Mapping[str, bytes]
) -> Path:
    drafts_dir.mkdir(parents=True, exist_ok=True)
    workspace = drafts_dir / segment
    opening = drafts_dir / f"{segment}{_OPENING_SUFFIX}"
    old = drafts_dir / f"{segment}.old"
    _rmtree_or_unlink(opening)
    _rmtree_or_unlink(old)
    _materialize_tree(opening, tree, blobs)
    if workspace.exists() or workspace.is_symlink():
        workspace.rename(old)
    os.rename(opening, workspace)
    _rmtree_or_unlink(old)
    return workspace


def _materialize_missing_workspace(
    drafts_dir: Path, segment: str, tree: Mapping[str, str], blobs: Mapping[str, bytes]
) -> Path:
    drafts_dir.mkdir(parents=True, exist_ok=True)
    workspace = drafts_dir / segment
    opening = drafts_dir / f"{segment}{_OPENING_SUFFIX}"
    _rmtree_or_unlink(opening)
    _materialize_tree(opening, tree, blobs)
    try:
        os.rename(opening, workspace)
    except OSError:
        _rmtree_or_unlink(opening)
        if not (workspace.is_dir() and not workspace.is_symlink()):
            raise
    return workspace


def _select_draft(
    conn: sqlite3.Connection, repository_id: RepositoryId, draft_id: DesignDraftId
) -> DesignDraft:
    row = conn.execute(
        f"SELECT {_DRAFT_COLUMNS} FROM design_drafts WHERE draft_id = ?",
        (draft_id,),
    ).fetchone()
    if row is None:
        raise DraftNotFound(repository_id=repository_id, draft_id=draft_id)
    return _draft_from_row(row)


def _draft_from_row(row: tuple[object, ...]) -> DesignDraft:
    (
        draft_id,
        base_version_id,
        base_tree_json,
        branch_name,
        title,
        status,
        tree_json,
        planned_scope_json,
        last_check_json,
        approved_tree_sha,
        approved_at,
        approved_by,
        created_at,
        updated_at,
    ) = cast(
        tuple[
            str,
            str | None,
            str,
            str | None,
            str,
            str,
            str,
            str,
            str | None,
            str | None,
            str | None,
            str | None,
            str,
            str,
        ],
        row,
    )
    if status not in _DRAFT_STATUSES:
        raise ValueError(f"Invalid draft status in SQLite: {status!r}")
    return DesignDraft(
        draft_id=DesignDraftId(draft_id),
        base_version_id=ModelVersionId(base_version_id) if base_version_id is not None else None,
        base_tree=_decode_tree(base_tree_json),
        branch_name=branch_name,
        title=title,
        status=cast(DraftStatus, status),
        tree=_decode_tree(tree_json),
        planned_scope=_decode_scope_json(planned_scope_json),
        last_check=_decode_check_receipt_json(last_check_json),
        approved_tree_sha=approved_tree_sha,
        approved_at=datetime.fromisoformat(approved_at) if approved_at is not None else None,
        approved_by=approved_by,
        created_at=datetime.fromisoformat(created_at),
        updated_at=datetime.fromisoformat(updated_at),
    )


def _encode_scope_json(scope: DraftScope) -> str:
    payload: dict[str, JsonValue] = {
        "added_targets": list(scope.added_targets),
        "modified_targets": list(scope.modified_targets),
        "removed_targets": list(scope.removed_targets),
        "touched_parts": list(scope.touched_parts),
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _decode_str_tuple(raw: object, field_name: str) -> tuple[str, ...]:
    if not isinstance(raw, list) or not all(
        isinstance(item, str) for item in cast(list[object], raw)
    ):
        raise ValueError(f"{field_name} must be a list of strings")
    return tuple(cast(list[str], raw))


def _decode_scope_json(raw: str) -> DraftScope:
    loaded: object = json.loads(raw)
    if not isinstance(loaded, dict):
        raise ValueError("planned_scope_json must be a JSON object")
    data = cast(dict[str, object], loaded)
    return DraftScope(
        added_targets=_decode_str_tuple(data.get("added_targets"), "added_targets"),
        modified_targets=_decode_str_tuple(data.get("modified_targets"), "modified_targets"),
        removed_targets=_decode_str_tuple(data.get("removed_targets"), "removed_targets"),
        touched_parts=_decode_str_tuple(data.get("touched_parts"), "touched_parts"),
    )


def _encode_check_receipt_json(receipt: DraftCheckReceipt) -> str:
    payload: dict[str, JsonValue] = {
        "tree_sha256": receipt.tree_sha256,
        "valid": receipt.valid,
        "problems_count": receipt.problems_count,
        "tlc_violated": receipt.tlc_violated,
        "tlc_unchecked": receipt.tlc_unchecked,
        "checked_at": _format_timestamp(receipt.checked_at),
        "summary_json": receipt.summary_json,
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _decode_check_receipt_json(raw: str | None) -> DraftCheckReceipt | None:
    if raw is None:
        return None
    loaded: object = json.loads(raw)
    if not isinstance(loaded, dict):
        raise ValueError("last_check_json must be a JSON object")
    data = cast(dict[str, object], loaded)
    tree_hash = data.get("tree_sha256")
    valid = data.get("valid")
    problems_count = data.get("problems_count")
    tlc_violated = data.get("tlc_violated")
    tlc_unchecked = data.get("tlc_unchecked")
    checked_at = data.get("checked_at")
    summary_json = data.get("summary_json")
    if (
        not isinstance(tree_hash, str)
        or not isinstance(valid, bool)
        or not isinstance(problems_count, int)
        or isinstance(problems_count, bool)
        or not isinstance(tlc_violated, int)
        or isinstance(tlc_violated, bool)
        or not isinstance(tlc_unchecked, int)
        or isinstance(tlc_unchecked, bool)
        or not isinstance(checked_at, str)
        or not isinstance(summary_json, str)
    ):
        raise ValueError("last_check_json has invalid field types")
    return DraftCheckReceipt(
        tree_sha256=tree_hash,
        valid=valid,
        problems_count=problems_count,
        tlc_violated=tlc_violated,
        tlc_unchecked=tlc_unchecked,
        checked_at=datetime.fromisoformat(checked_at),
        summary_json=summary_json,
    )
