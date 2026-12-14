"""What a derivation published, as the engine's tests read it from a repository's SQLite
model store (`RepoMageLayout.history`, `<repo>/.mage/history.sqlite3`): its versions, the files
of one version, and its draft commits."""

import contextlib
import json
import os
import sqlite3
from pathlib import Path
from typing import cast
from urllib.parse import quote

from mage_infra.modelstore.sqlite import files_at as sqlite_files_at
from mage_infra.modelstore.sqlite import versions as sqlite_versions


def versions(history_db: Path) -> list[tuple[str, str, str]]:
    """The model store's published versions, newest first: `(id, run, pass)`."""
    return sqlite_versions(history_db)


def files_at(
    history_db: Path, version: str, suffixes: tuple[str, ...] = (".sysml",)
) -> dict[str, str]:
    """The files of a published version with one of `suffixes`, by path: by default `.sysml`."""
    return sqlite_files_at(history_db, version, suffixes)


def draft_files(
    history_db: Path, run_id: str, suffixes: tuple[str, ...] = (".sysml",)
) -> dict[str, str]:
    """The files of `run_id`'s latest draft commit with one of `suffixes`, by path."""
    if not history_db.is_file() or not suffixes:
        return {}
    with contextlib.closing(_connect_ro(history_db)) as conn:
        row = conn.execute(
            "SELECT tree_json FROM draft_commits WHERE run_id = ? ORDER BY seq DESC LIMIT 1",
            (run_id,),
        ).fetchone()
        if row is None:
            return {}
        tree = cast(dict[str, str], json.loads(cast(str, row[0])))
        wanted = {path: sha for path, sha in tree.items() if path.endswith(suffixes)}
        if not wanted:
            return {}
        unique = tuple(dict.fromkeys(wanted.values()))
        blobs: dict[str, bytes] = {}
        for start in range(0, len(unique), 500):
            chunk = unique[start : start + 500]
            placeholders = ",".join("?" for _ in chunk)
            for sha, content in conn.execute(
                f"SELECT sha256, content FROM blobs WHERE sha256 IN ({placeholders})",
                chunk,
            ):
                blobs[cast(str, sha)] = bytes(cast(bytes, content))
    return {path: blobs[wanted[path]].decode("utf-8") for path in sorted(wanted)}


def draft_messages(history_db: Path, run_id: str) -> list[str]:
    """The messages of every commit `run_id`'s draft holds, newest first."""
    if not history_db.is_file():
        return []
    with contextlib.closing(_connect_ro(history_db)) as conn:
        rows = conn.execute(
            "SELECT message FROM draft_commits WHERE run_id = ? ORDER BY seq DESC",
            (run_id,),
        ).fetchall()
    return [cast(str, row[0]) for row in rows]


def history_dump(history_db: Path) -> str:
    """Summary of `draft_commits`, `turns`, and `published_versions` in `history_db` for logs."""
    if not history_db.is_file():
        return ""
    lines: list[str] = []
    with contextlib.closing(_connect_ro(history_db)) as conn:
        lines.append("draft_commits:")
        for row in conn.execute(
            "SELECT run_id, seq, turn, message, created_at FROM draft_commits ORDER BY rowid"
        ):
            lines.append(f"  {row!r}")
        lines.append("turns:")
        for row in conn.execute("SELECT run_id, turn, base_seq, merged FROM turns ORDER BY rowid"):
            lines.append(f"  {row!r}")
        lines.append("published_versions:")
        for row in conn.execute(
            "SELECT id, run_id, pass_name, code_version, published_at "
            "FROM published_versions ORDER BY rowid"
        ):
            lines.append(f"  {row!r}")
    return "\n".join(lines)


def _connect_ro(history_db: Path) -> sqlite3.Connection:
    uri = f"file:{quote(os.path.abspath(history_db))}?mode=ro"
    return sqlite3.connect(uri, uri=True, timeout=5.0)
