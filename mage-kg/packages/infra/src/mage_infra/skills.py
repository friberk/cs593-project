"""Packaged canonical MAGE skills (`mage_infra/skills_data/`)."""

from __future__ import annotations

import hashlib
from importlib import resources
from pathlib import Path

CANONICAL_SKILLS: tuple[str, ...] = (
    "mage",
    "mage-modeling",
    "mage-sysml-v2",
    "mage-spec-generation",
    "mage-code-analysis",
    "mage-design",
)


def canonical_skill_names() -> tuple[str, ...]:
    """Return the canonical skill directory names in deterministic order."""
    return CANONICAL_SKILLS


def packaged_skills_root() -> Path:
    """Return the filesystem directory holding the packaged `skills_data/` mirror."""
    traversable = resources.files("mage_infra") / "skills_data"
    if isinstance(traversable, Path):
        return traversable
    return Path(str(traversable))


def _skill_files(skill_dir: Path) -> list[Path]:
    if not skill_dir.is_dir():
        msg = f"packaged skill directory missing: {skill_dir}"
        raise FileNotFoundError(msg)
    return [
        path
        for path in sorted(skill_dir.rglob("*"))
        if path.is_file() and not path.is_symlink() and path.name != ".DS_Store"
    ]


def skill_digest(name: str | None = None) -> str:
    """Return a deterministic SHA-256 hex digest over sorted relative paths and bytes.

    If `name` is provided, digest only that canonical skill (`ValueError` if unknown).
    If `name` is None, digest all canonical skills in deterministic sorted order.
    """
    if name is not None and name not in CANONICAL_SKILLS:
        msg = f"unknown canonical skill: {name!r}"
        raise ValueError(msg)

    root = packaged_skills_root()
    hasher = hashlib.sha256()
    selected = (name,) if name is not None else tuple(sorted(CANONICAL_SKILLS))

    for skill_name in selected:
        skill_dir = root / skill_name
        prefix = "" if name is not None else f"{skill_name}/"
        for file_path in _skill_files(skill_dir):
            rel = f"{prefix}{file_path.relative_to(skill_dir).as_posix()}".encode()
            data = file_path.read_bytes()
            hasher.update(rel)
            hasher.update(b"\0")
            hasher.update(len(data).to_bytes(8, "big"))
            hasher.update(data)
    return hasher.hexdigest()
