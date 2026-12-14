"""Ephemeral session receipts under `<data_dir>/sessions/`, protected by `fcntl.flock`."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import cast


@dataclass(frozen=True)
class SessionReceipt:
    """Per-session hook tracking state stored in `<data_dir>/sessions/<host>-<hash>.json`."""

    conversation_id: str
    repo_root: str
    model_map_consulted: bool = False
    map_nudged_once: bool = False
    read_gated_once: bool = False
    nudged_files: tuple[str, ...] = ()
    denied_once_files: tuple[str, ...] = ()
    inspected_files: tuple[str, ...] = ()
    inspected_parts: tuple[str, ...] = ()
    edited_files: tuple[str, ...] = ()
    stop_prompted: bool = False
    active_draft_id: str | None = None
    updated_at: str = ""

    def with_model_map_consulted(self) -> SessionReceipt:
        if self.model_map_consulted:
            return self
        return replace(self, model_map_consulted=True)

    def with_map_nudged(self) -> SessionReceipt:
        if self.map_nudged_once:
            return self
        return replace(self, map_nudged_once=True)

    def with_read_gated_once(self) -> SessionReceipt:
        if self.read_gated_once:
            return self
        return replace(self, read_gated_once=True)

    def with_nudged_file(self, path: str) -> SessionReceipt:
        updated = _append_unique(self.nudged_files, path)
        return self if updated is self.nudged_files else replace(self, nudged_files=updated)

    def with_denied_once_file(self, path: str) -> SessionReceipt:
        updated = _append_unique(self.denied_once_files, path)
        if updated is self.denied_once_files:
            return self
        return replace(self, denied_once_files=updated)

    def with_inspected_file(self, path: str) -> SessionReceipt:
        updated = _append_unique(self.inspected_files, path)
        return self if updated is self.inspected_files else replace(self, inspected_files=updated)

    def with_inspected_part(self, part: str) -> SessionReceipt:
        updated = _append_unique(self.inspected_parts, part)
        return self if updated is self.inspected_parts else replace(self, inspected_parts=updated)

    def with_edited_file(self, path: str) -> SessionReceipt:
        updated = _append_unique(self.edited_files, path)
        return self if updated is self.edited_files else replace(self, edited_files=updated)

    def with_stop_prompted(self) -> SessionReceipt:
        if self.stop_prompted:
            return self
        return replace(self, stop_prompted=True)

    def with_active_draft_id(self, draft_id: str | None) -> SessionReceipt:
        cleaned = draft_id.strip() if isinstance(draft_id, str) and draft_id.strip() else None
        if self.active_draft_id == cleaned:
            return self
        return replace(self, active_draft_id=cleaned)


def receipt_file_path(sessions_dir: Path, *, host: str, conversation_id: str) -> Path:
    """Return `<sessions_dir>/<host>-<sha256(conversation_id)[:16]>.json`."""
    digest = hashlib.sha256(conversation_id.encode("utf-8")).hexdigest()[:16]
    return sessions_dir / f"{host}-{digest}.json"


def read_receipt(path: Path) -> SessionReceipt | None:
    """Read a receipt file from disk, or return `None` if absent or malformed."""
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        loaded: object = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return _decode_receipt(loaded)


def update_receipt[T](
    sessions_dir: Path,
    *,
    host: str,
    conversation_id: str,
    repo_root: Path,
    mutate: Callable[[SessionReceipt], tuple[SessionReceipt, T]],
) -> T:
    """Perform a locked read-modify-write cycle on a session receipt via sibling `.lock`."""
    sessions_dir.mkdir(parents=True, exist_ok=True)
    path = receipt_file_path(sessions_dir, host=host, conversation_id=conversation_id)
    lock_path = path.with_suffix(".lock")
    canonical_repo = str(repo_root.resolve())

    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        try:
            existing = read_receipt(path)
            if existing is None or existing.repo_root != canonical_repo:
                current = SessionReceipt(conversation_id=conversation_id, repo_root=canonical_repo)
            else:
                current = existing
            updated, result = mutate(current)
            if updated != current:
                stamped = replace(updated, updated_at=_utc_now_iso())
                _write_atomic(path, _encode_receipt(stamped))
            return result
        finally:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
    finally:
        os.close(lock_fd)


def _append_unique(items: tuple[str, ...], value: str) -> tuple[str, ...]:
    if not value or value in items:
        return items
    return (*items, value)


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_atomic(path: Path, text: str) -> None:
    fd, tmp_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        handle = os.fdopen(fd, "w", encoding="utf-8")
    except BaseException:
        os.close(fd)
        tmp_path.unlink(missing_ok=True)
        raise
    try:
        with handle:
            handle.write(text)
            handle.flush()
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _encode_receipt(receipt: SessionReceipt) -> str:
    payload: dict[str, object] = {
        "conversation_id": receipt.conversation_id,
        "repo_root": receipt.repo_root,
        "model_map_consulted": receipt.model_map_consulted,
        "map_nudged_once": receipt.map_nudged_once,
        "read_gated_once": receipt.read_gated_once,
        "nudged_files": list(receipt.nudged_files),
        "denied_once_files": list(receipt.denied_once_files),
        "inspected_files": list(receipt.inspected_files),
        "inspected_parts": list(receipt.inspected_parts),
        "edited_files": list(receipt.edited_files),
        "stop_prompted": receipt.stop_prompted,
        "active_draft_id": receipt.active_draft_id,
        "updated_at": receipt.updated_at,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def _decode_receipt(loaded: object) -> SessionReceipt | None:
    if not isinstance(loaded, dict):
        return None
    data = cast("dict[str, object]", loaded)
    conversation_id = data.get("conversation_id")
    repo_root = data.get("repo_root")
    if not isinstance(conversation_id, str) or not isinstance(repo_root, str):
        return None
    raw_draft = data.get("active_draft_id")
    active_draft_id = (
        raw_draft.strip() if isinstance(raw_draft, str) and raw_draft.strip() else None
    )
    return SessionReceipt(
        conversation_id=conversation_id,
        repo_root=repo_root,
        model_map_consulted=bool(data.get("model_map_consulted", False)),
        map_nudged_once=bool(data.get("map_nudged_once", False)),
        read_gated_once=bool(data.get("read_gated_once", False)),
        nudged_files=_str_tuple(data.get("nudged_files")),
        denied_once_files=_str_tuple(data.get("denied_once_files")),
        inspected_files=_str_tuple(data.get("inspected_files")),
        inspected_parts=_str_tuple(data.get("inspected_parts")),
        edited_files=_str_tuple(data.get("edited_files")),
        stop_prompted=bool(data.get("stop_prompted", False)),
        active_draft_id=active_draft_id,
        updated_at=raw if isinstance((raw := data.get("updated_at")), str) else "",
    )


def _str_tuple(value: object) -> tuple[str, ...]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return ()
    return tuple(item for item in cast("Sequence[object]", value) if isinstance(item, str))
