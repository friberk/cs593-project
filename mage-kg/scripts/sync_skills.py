#!/usr/bin/env python3
"""Sync rendered stage prompts -> canonical `skills/` -> `skills_data/` & `plugin/skills/`.

Usage:
    uv run python scripts/sync_skills.py           # sync in place (deletes stale targets)
    uv run python scripts/sync_skills.py --check   # exit 0 iff byte-for-byte in sync
"""

from __future__ import annotations

import argparse
import shutil
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

STAGES_SRC_REL = Path("packages/modeling/src/mage_modeling/stages/prompts")
STAGES_DST_REL = Path("skills/mage-modeling/references/stages")
SKILLS_SRC_REL = Path("skills")
SKILLS_DST_REL = Path("packages/infra/src/mage_infra/skills_data")
PLUGIN_SKILLS_DST_REL = Path("plugin/skills")


def _stage_sources(root: Path) -> dict[Path, bytes]:
    from mage_modeling.stages import prompts

    prompts_file = getattr(prompts, "__file__", None)
    if prompts_file is None or not Path(prompts_file).resolve().is_relative_to(root.resolve()):
        msg = (
            f"--root {root.resolve()} does not contain imported mage_modeling.stages.prompts "
            f"({prompts_file})"
        )
        raise RuntimeError(msg)
    return {Path(filename): body.encode("utf-8") for filename, body in prompts.rendered().items()}


def _tree_sources(root: Path) -> dict[Path, bytes]:
    src = root / SKILLS_SRC_REL
    if not src.is_dir():
        msg = f"missing canonical skills directory: {src}"
        raise FileNotFoundError(msg)
    files: dict[Path, bytes] = {}
    for path in sorted(src.rglob("*")):
        rel = path.relative_to(src)
        if path.name == ".DS_Store" or "__pycache__" in rel.parts:
            continue
        if path.is_file() and not path.is_symlink():
            files[rel] = path.read_bytes()
    return files


def _existing_target_entries(dst: Path) -> tuple[dict[Path, bytes | None], list[Path]]:
    """Return `(files_or_symlinks, dirs)` under `dst` relative to `dst`."""
    if not dst.exists() and not dst.is_symlink():
        return {}, []
    entries: dict[Path, bytes | None] = {}
    dirs: list[Path] = []
    for path in sorted(dst.rglob("*")):
        rel = path.relative_to(dst)
        if path.is_symlink():
            entries[rel] = None
        elif path.is_file():
            entries[rel] = path.read_bytes()
        elif path.is_dir():
            dirs.append(rel)
    return entries, dirs


def _ensure_safe_mirror_path(root: Path, dst: Path, *, allow_dst_symlink: bool = False) -> None:
    """Raise ValueError if any path segment from `root` to `dst` is a symlink or escapes `root`."""
    resolved_root = root.resolve()
    if root.is_symlink():
        msg = f"refusing symlinked root: {root}"
        raise ValueError(msg)
    rel = dst.relative_to(root)
    parts = rel.parts[:-1] if allow_dst_symlink and rel.parts else rel.parts
    current = root
    for part in parts:
        current = current / part
        if current.is_symlink():
            msg = f"refusing symlinked mirror ancestor: {current}"
            raise ValueError(msg)
        if current.exists() and not current.resolve().is_relative_to(resolved_root):
            msg = f"refusing mirror path outside root: {current}"
            raise ValueError(msg)
    if dst.exists() and not dst.is_symlink() and not dst.resolve().is_relative_to(resolved_root):
        msg = f"refusing mirror path outside root: {dst}"
        raise ValueError(msg)


def _diff_mirror(label: str, expected: Mapping[Path, bytes], dst: Path, *, root: Path) -> list[str]:
    _ensure_safe_mirror_path(root, dst, allow_dst_symlink=True)
    problems: list[str] = []
    if not dst.is_dir() or dst.is_symlink():
        return [f"{label}: target directory missing or not a directory: {dst}"]
    actual, _ = _existing_target_entries(dst)
    for rel, expected_bytes in expected.items():
        if rel not in actual:
            problems.append(f"{label}: missing {rel.as_posix()}")
        elif actual[rel] != expected_bytes:
            problems.append(f"{label}: drifted {rel.as_posix()}")
    for rel in sorted(set(actual) - set(expected)):
        problems.append(f"{label}: stale {rel.as_posix()}")
    return problems


def _sync_mirror(expected: Mapping[Path, bytes], dst: Path, *, root: Path) -> None:
    _ensure_safe_mirror_path(root, dst)
    dst.mkdir(parents=True, exist_ok=True)
    actual, dirs = _existing_target_entries(dst)

    for rel in sorted(set(actual) - set(expected)):
        target = dst / rel
        if target.is_symlink() or target.is_file():
            target.unlink()

    for rel, expected_bytes in expected.items():
        current = dst
        for part in rel.parent.parts:
            current = current / part
            if current.is_symlink():
                msg = f"refusing symlinked mirror subdirectory: {current}"
                raise ValueError(msg)
        target = dst / rel
        if target.is_symlink():
            target.unlink()
        elif target.is_dir():
            shutil.rmtree(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.is_file() or target.read_bytes() != expected_bytes:
            target.write_bytes(expected_bytes)

    expected_dirs = {parent for rel in expected for parent in rel.parents if parent != Path(".")}
    for rel_dir in sorted(dirs, key=lambda p: len(p.parts), reverse=True):
        if rel_dir not in expected_dirs:
            candidate = dst / rel_dir
            if candidate.is_dir() and not any(candidate.iterdir()):
                candidate.rmdir()


def _byte_summary(tree: Mapping[Path, bytes]) -> str:
    by_skill: dict[str, int] = {}
    for rel, data in tree.items():
        key = rel.parts[0] if len(rel.parts) > 1 else "(root)"
        by_skill[key] = by_skill.get(key, 0) + len(data)
    parts = [f"{name}: {size:,} B" for name, size in sorted(by_skill.items())]
    parts.append(f"total: {sum(by_skill.values()):,} B")
    return " | ".join(parts)


def check_sync(
    root: Path = REPO_ROOT,
    *,
    stage_sources: Callable[[Path], Mapping[Path, bytes]] | None = None,
) -> list[str]:
    """Return a list of drift diagnostics; empty when everything is byte-for-byte synced."""
    loader = stage_sources or _stage_sources
    problems: list[str] = []
    problems.extend(_diff_mirror("stages", loader(root), root / STAGES_DST_REL, root=root))
    skills_tree = _tree_sources(root)
    problems.extend(_diff_mirror("skills_data", skills_tree, root / SKILLS_DST_REL, root=root))
    problems.extend(
        _diff_mirror("plugin_skills", skills_tree, root / PLUGIN_SKILLS_DST_REL, root=root)
    )
    return problems


def sync_all(
    root: Path = REPO_ROOT,
    *,
    stage_sources: Callable[[Path], Mapping[Path, bytes]] | None = None,
) -> None:
    """Sync rendered stage prompts -> canonical `skills/` -> `skills_data/` & `plugin/skills/`."""
    loader = stage_sources or _stage_sources
    _sync_mirror(loader(root), root / STAGES_DST_REL, root=root)
    skills_tree = _tree_sources(root)
    _sync_mirror(skills_tree, root / SKILLS_DST_REL, root=root)
    _sync_mirror(skills_tree, root / PLUGIN_SKILLS_DST_REL, root=root)
    print(f"skills synced: {_byte_summary(skills_tree)}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify byte-for-byte parity without modifying files.",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=REPO_ROOT,
        help="Repository root (defaults to the checkout holding this script).",
    )
    args = parser.parse_args(argv)
    root = args.root.resolve()

    try:
        if args.check:
            problems = check_sync(root)
            if problems:
                for problem in problems:
                    print(problem)
                return 1
            return 0

        sync_all(root)
    except (ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
