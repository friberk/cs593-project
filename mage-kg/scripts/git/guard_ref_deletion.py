#!/usr/bin/env python3
"""Git `reference-transaction` hook: refuse to delete (or rename away) a branch.

    guard_ref_deletion.py <state>      # git passes: prepared | committed | aborted

On `prepared`, stdin carries one `<old> <new> <ref>` line per ref update. A line
whose ref is under `refs/heads/` and whose new value is the all-zero object id is
a deletion; a branch rename is a creation plus such a deletion. Any such line
aborts the transaction (exit 1). Tags, `refs/dolt/*` and other refs are not
guarded. The user may override with `MAGE_ALLOW_REF_DELETE=1`.

One deletion is let through: pruning a loose ref that `git pack-refs --prune`
(and so `git gc`) has just written into `packed-refs`. It looks like `<oid> 0..0 <ref>`
and is not a real deletion because the same `<oid> <ref>` is in `packed-refs`. Git
takes `packed-refs.lock` for every real deletion (which has to rewrite `packed-refs`),
and pack-refs has released it by the time it prunes, so the guard only trusts a
matching `packed-refs` entry while the lock is absent.

Python stdlib only.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

OVERRIDE_ENV = "MAGE_ALLOW_REF_DELETE"


def deleted_branches(transaction: str) -> list[tuple[str, str]]:
    """`(old, ref)` for each branch the `<old> <new> <ref>` lines in `transaction` delete."""
    deleted: list[tuple[str, str]] = []
    for line in transaction.splitlines():
        parts = line.split()
        if len(parts) != 3:
            continue
        old, new, ref = parts
        if ref.startswith("refs/heads/") and set(new) == {"0"}:
            deleted.append((old, ref))
    return deleted


def common_dir() -> Path | None:
    result = subprocess.run(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
        check=False,
        capture_output=True,
        text=True,
    )
    return Path(result.stdout.strip()) if result.returncode == 0 else None


def packed_entries(git_dir: Path) -> set[tuple[str, str]]:
    """`(oid, ref)` pairs in `packed-refs`, or none while `packed-refs.lock` is held."""
    if (git_dir / "packed-refs.lock").exists():
        return set()
    try:
        text = (git_dir / "packed-refs").read_text()
    except OSError:
        return set()
    entries: set[tuple[str, str]] = set()
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0][0] not in "#^":
            entries.add((parts[0], parts[1]))
    return entries


def main(argv: list[str]) -> int:
    if argv[1:2] != ["prepared"] or os.environ.get(OVERRIDE_ENV) == "1":
        return 0
    deleted = deleted_branches(sys.stdin.read())
    if deleted:
        git_dir = common_dir()
        packed: set[tuple[str, str]] = packed_entries(git_dir) if git_dir else set()
        deleted = [(old, ref) for old, ref in deleted if (old, ref) not in packed]
    if not deleted:
        return 0
    refs = ", ".join(ref for _old, ref in deleted)
    print(
        f"guard_ref_deletion: refusing to delete branch(es): {refs}\n"
        "Branches are archival and are never deleted, renamed or force-moved.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
