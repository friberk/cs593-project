"""Tests for guard_ref_deletion.py, the `reference-transaction` hook that keeps branches.

Each test builds a throwaway repo under tmp_path and installs the script directly as
`.git/hooks/reference-transaction`, so real git invokes it. Lefthook is not involved.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "guard_ref_deletion.py"


def clean_env(**extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.pop("MAGE_ALLOW_REF_DELETE", None)
    env.update(
        GIT_AUTHOR_NAME="Test",
        GIT_AUTHOR_EMAIL="test@example.com",
        GIT_COMMITTER_NAME="Test",
        GIT_COMMITTER_EMAIL="test@example.com",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
    )
    env.update(extra)
    return env


def git(
    repo: Path, *args: str, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
        env=env or clean_env(),
    )


def git_ok(repo: Path, *args: str) -> str:
    result = git(repo, *args)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def ref_exists(repo: Path, ref: str) -> bool:
    return git(repo, "rev-parse", "--verify", "--quiet", ref).returncode == 0


@pytest.fixture(params=["sha1", "sha256"])
def repo(tmp_path: Path, request: pytest.FixtureRequest) -> Path:
    path = (tmp_path / "repo").resolve()
    path.mkdir()
    git_ok(path, "init", "-q", "-b", "main", f"--object-format={request.param}")
    git_ok(path, "commit", "-q", "--allow-empty", "-m", "chore: root")
    git_ok(path, "branch", "x")
    hook = path / ".git" / "hooks" / "reference-transaction"
    shutil.copy(SCRIPT, hook)
    hook.chmod(0o755)
    return path


def test_blocks_branch_deletion(repo: Path) -> None:
    result = git(repo, "branch", "-D", "x")

    assert result.returncode != 0
    assert "refs/heads/x" in result.stderr
    assert ref_exists(repo, "refs/heads/x")


def test_blocks_branch_rename(repo: Path) -> None:
    result = git(repo, "branch", "-m", "x", "y")

    assert result.returncode != 0
    assert "refs/heads/x" in result.stderr
    assert ref_exists(repo, "refs/heads/x")
    assert not ref_exists(repo, "refs/heads/y")


def test_allows_commit_merge_and_tag(repo: Path) -> None:
    git_ok(repo, "switch", "-q", "x")
    git_ok(repo, "commit", "-q", "--allow-empty", "-m", "feat: on x")
    git_ok(repo, "switch", "-q", "main")
    git_ok(repo, "merge", "-q", "--no-ff", "-m", "merge x", "x")
    git_ok(repo, "tag", "v1")
    git_ok(repo, "branch", "z")

    assert ref_exists(repo, "refs/tags/v1")
    assert ref_exists(repo, "refs/heads/z")


@pytest.mark.parametrize("ref", ["refs/tags/v1", "refs/dolt/data"])
def test_allows_non_head_ref_deletion(repo: Path, ref: str) -> None:
    git_ok(repo, "update-ref", ref, "HEAD")

    git_ok(repo, "update-ref", "-d", ref)

    assert not ref_exists(repo, ref)


def test_override_env_allows_deletion(repo: Path) -> None:
    result = git(repo, "branch", "-D", "x", env=clean_env(MAGE_ALLOW_REF_DELETE="1"))

    assert result.returncode == 0, result.stderr
    assert not ref_exists(repo, "refs/heads/x")


def test_allows_pack_refs(repo: Path) -> None:
    result = git(repo, "pack-refs", "--all", "--prune")

    assert result.returncode == 0, result.stderr
    assert ref_exists(repo, "refs/heads/x")


def test_allows_gc(repo: Path) -> None:
    result = git(repo, "gc", "-q")

    assert result.returncode == 0, result.stderr
    assert "error" not in result.stderr
    assert ref_exists(repo, "refs/heads/x")


def test_blocks_deletion_of_packed_branch(repo: Path) -> None:
    git_ok(repo, "pack-refs", "--all", "--prune")

    result = git(repo, "branch", "-D", "x")

    assert result.returncode != 0
    assert "refs/heads/x" in result.stderr
    assert ref_exists(repo, "refs/heads/x")


def test_blocks_deletion_of_loose_branch_shadowing_packed(repo: Path) -> None:
    git_ok(repo, "pack-refs", "--all", "--prune")
    git_ok(repo, "switch", "-q", "x")
    git_ok(repo, "commit", "-q", "--allow-empty", "-m", "feat: on x")
    git_ok(repo, "switch", "-q", "main")

    result = git(repo, "branch", "-D", "x")

    assert result.returncode != 0
    assert "refs/heads/x" in result.stderr
    assert ref_exists(repo, "refs/heads/x")


def test_blocks_rename_of_packed_branch(repo: Path) -> None:
    git_ok(repo, "pack-refs", "--all", "--prune")

    result = git(repo, "branch", "-m", "x", "y")

    assert result.returncode != 0
    assert "refs/heads/x" in result.stderr
    assert ref_exists(repo, "refs/heads/x")
    assert not ref_exists(repo, "refs/heads/y")


def test_blocks_deletion_of_packed_branch_given_its_old_value(repo: Path) -> None:
    # `update-ref -d <ref> <oid>` emits the same `<oid> 0..0 <ref>` line as a pack-refs prune.
    git_ok(repo, "pack-refs", "--all", "--prune")
    oid = git_ok(repo, "rev-parse", "refs/heads/x")

    result = git(repo, "update-ref", "-d", "refs/heads/x", oid)

    assert result.returncode != 0
    assert "refs/heads/x" in result.stderr
    assert ref_exists(repo, "refs/heads/x")
