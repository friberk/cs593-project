"""Deterministic git repositories for tests: the fixture corpus and the builder that makes it.

Integration tests that need a git repository build it here, never by hand and never from the
network. A repository is described by a `FixtureRepoSpec`; `build_fixture_repo` makes it in a folder
and `build_corpus` makes the named repositories of `CORPUS`. The commit SHAs do not depend on the
machine: every git call ignores the user's and the system's git config, and the identity, the dates
and the object format are fixed.

Commits are written with `git fast-import`, not through a checkout, so a tree the working tree
cannot hold (paths that differ only in case on a case-insensitive volume, a submodule gitlink whose
commit does not exist) is still written exactly. Nothing here touches the network.

`commit_all` makes one more commit in a built repository, for tests that change a repository after
it is built: the same identity and environment, dated a day after HEAD.

`build_repo_with_literal_tree` and `build_repo_with_literal_index` write what git's own tools would
not: a commit whose tree holds unsafe names, and an index holding raw names (invalid UTF-8, NFD).

Run it as a script to build repositories for a manual or end-to-end run:

    python -m mage_infra.testing.fixture_repos <dest> [name ...] [--copy <suffix> ...]
    python -m mage_infra.testing.fixture_repos --commit <repo> -m <message>

With `--copy`, each name is built once per suffix as `<name>-<suffix>` (and not under its plain
name): the same repository, with the same SHAs, in as many folders as a caller needs, so that
callers that must not share a repository (the browsers of the end-to-end suite) each get their own.
It prints `{"<name>": {"path": ..., "head": ...}}` as JSON. The second form commits everything in a
built repository with `commit_all` and prints `{"head": ...}`; it takes no `<dest>`. This is test
support, so unlike the engine's own git calls it may write to a repository.
"""

import argparse
import json
import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

_IDENTITY = "MAGE Fixtures <fixtures@mage.invalid>"
_FIRST_COMMIT_AT = 1704110400  # 2024-01-01T12:00:00Z; each later commit is a day after
_DAY = 86400

type Kind = Literal[
    "history",
    "empty",
    "bare-clone",
    "linked-worktree",
    "partial-clone",
    "sparse-checkout",
    "submodule",
    "nested-repo",
    "conflicted",
    "plain",
]
type ObjectFormat = Literal["sha1", "sha256"]


@dataclass(frozen=True)
class Entry:
    """A path in a commit's tree. `mode` `160000` is a submodule gitlink whose `content` is the
    commit id; `120000` is a symlink whose `content` is its target."""

    path: str
    content: bytes = b""
    mode: Literal["100644", "100755", "120000", "160000"] = "100644"


@dataclass(frozen=True)
class Commit:
    """A commit that adds or replaces `entries`; everything else carries over from the parent."""

    message: str
    entries: tuple[Entry, ...]


@dataclass(frozen=True)
class FixtureRepoSpec:
    """What `build_fixture_repo` builds.

    - `history`: `commits` on `main`; `checkout` also writes the working tree and index.
    - `empty`: an initialised repository with no commits.
    - `bare-clone`, `partial-clone`, `linked-worktree`: derived from `source`. A partial clone is
      `--filter=blob:none --no-checkout` over `file://`, so its HEAD's blobs are missing, and its
      source is deleted so nothing could be fetched. A linked worktree is made from a copy of
      `source` kept beside it as `<name>.main`.
    - `sparse-checkout`: `source`, then a cone sparse checkout of `src`: the other folders stay in
      the index and leave the working tree.
    - `partial-clone` with `sparse`: the same, but the cone is these folders: only the blobs of the
      cone (and of the root files) are fetched before the source is deleted, so a file git would
      read from the index of a folder left out (an ignore file) is missing.
    - `submodule`: `commits` (a superproject) plus a last commit that adds `vendor/lib`, a real
      submodule cloned from `source` over `file://` and then deleted, so `vendor/lib/.git` is a
      gitfile.
    - `nested-repo`: `source`, plus an untracked folder `nested/` holding a repository of its own.
    - `conflicted`: `source` (one commit), then `main` and a `feature` branch each change
      `README.md`, and `git merge feature` stops on the conflict (stages 1, 2 and 3).
    - `plain`: a folder holding `worktree_files` and no git.

    `worktree_files` are written to the working tree after the checkout and left uncommitted.
    """

    kind: Kind
    commits: tuple[Commit, ...] = ()
    object_format: ObjectFormat = "sha1"
    checkout: bool = False
    source: FixtureRepoSpec | None = None
    worktree_files: tuple[Entry, ...] = ()
    sparse: tuple[str, ...] = ()


@dataclass(frozen=True)
class BuiltRepo:
    """A built repository. `commits` runs oldest first; both it and `head` are empty for a
    repository without commits."""

    path: Path
    commits: tuple[str, ...]
    head: str


# The user's global attributes (eol, filters) and ignore file are read from core.attributesFile and
# core.excludesFile, which default to files under XDG_CONFIG_HOME even when GIT_CONFIG_GLOBAL is
# set; pointing both at /dev/null keeps them out of every checkout.
_CONFIG = [
    arg
    for setting in (
        "init.defaultBranch=main",
        "core.autocrlf=false",
        f"core.attributesFile={os.devnull}",
        f"core.excludesFile={os.devnull}",
    )
    for arg in ("-c", setting)
]


def _git_env(at: int = _FIRST_COMMIT_AT, *, lazy_fetch: bool = False) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    name, _, email = _IDENTITY.partition(" <")
    env.update(
        {
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "XDG_CONFIG_HOME": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_AUTHOR_NAME": name,
            "GIT_AUTHOR_EMAIL": email.rstrip(">"),
            "GIT_AUTHOR_DATE": f"@{at} +0000",
            "GIT_COMMITTER_NAME": name,
            "GIT_COMMITTER_EMAIL": email.rstrip(">"),
            "GIT_COMMITTER_DATE": f"@{at} +0000",
            "LC_ALL": "C",
        }
    )
    if not lazy_fetch:
        env["GIT_NO_LAZY_FETCH"] = "1"
    return env


def _git(
    *args: str,
    cwd: Path | None = None,
    stdin: bytes | None = None,
    at: int = _FIRST_COMMIT_AT,
    exit_codes: tuple[int, ...] = (0,),
    lazy_fetch: bool = False,
) -> str:
    """Run git in the builder's environment; `at` dates any commit made, `exit_codes` are the
    exit codes that are not failures, and `lazy_fetch` lets a partial clone fetch the blobs the
    command needs (otherwise it may not)."""
    command = ["git", *_CONFIG, *args]
    result = subprocess.run(
        command,
        cwd=cwd,
        env=_git_env(at, lazy_fetch=lazy_fetch),
        input=stdin,
        capture_output=True,
        check=False,
    )
    if result.returncode not in exit_codes:
        raise RuntimeError(
            f"{' '.join(command)} failed ({result.returncode}): {result.stderr.decode().strip()}"
        )
    return result.stdout.decode()


def _fast_import_stream(commits: tuple[Commit, ...]) -> bytes:
    stream = bytearray()
    for index, commit in enumerate(commits):
        at = f"{_FIRST_COMMIT_AT + index * _DAY} +0000"
        message = commit.message.encode()
        stream += b"commit refs/heads/main\n"
        stream += f"author {_IDENTITY} {at}\ncommitter {_IDENTITY} {at}\n".encode()
        stream += b"data %d\n%s\n" % (len(message), message)
        for entry in commit.entries:
            if "\n" in entry.path or entry.path.startswith('"'):
                raise ValueError(f"fast-import would need to quote the path {entry.path!r}")
            if entry.mode == "160000":
                stream += f"M 160000 {entry.content.decode()} {entry.path}\n".encode()
            else:
                stream += f"M {entry.mode} inline {entry.path}\n".encode()
                stream += b"data %d\n%s\n" % (len(entry.content), entry.content)
    return bytes(stream)


def _build_history(dest: Path, spec: FixtureRepoSpec) -> None:
    _git("init", "--quiet", f"--object-format={spec.object_format}", "--template=", str(dest))
    # `init` probes the volume; on APFS it sets core.ignorecase, which makes fast-import treat
    # README.md and readme.md as one path. The tree must hold both whatever the volume.
    _git("config", "core.ignorecase", "false", cwd=dest)
    _git("fast-import", "--quiet", cwd=dest, stdin=_fast_import_stream(spec.commits))
    if spec.checkout:
        _git("reset", "--quiet", "--hard", cwd=dest)
    _write_worktree_files(dest, spec.worktree_files)


def _write_worktree_files(dest: Path, entries: Iterable[Entry]) -> None:
    for entry in entries:
        path = dest / entry.path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(entry.content)


def commit_all(repo: Path, message: str) -> str:
    """Stage every change in `repo` and commit it, with the builder's identity and environment,
    dated one day after HEAD, so the commit is the same on every machine. Returns the new head.

    This is test support and writes to the repository, unlike the engine's own git calls.
    """
    at = int(_git("log", "-1", "--format=%ct", "HEAD", cwd=repo)) + _DAY
    _git("add", "-A", cwd=repo)
    _git("commit", "--quiet", "-m", message, cwd=repo, at=at)
    return _git("rev-parse", "HEAD", cwd=repo).strip()


def _build_conflicted(dest: Path, spec: FixtureRepoSpec) -> None:
    """`spec.source`, then `main` and `feature` change `README.md` differently and `main` merges
    `feature`: the merge stops on the conflict and leaves it unresolved."""
    assert spec.source is not None, "conflicted needs a source"
    _build(dest, replace(spec.source, checkout=True))
    readme = dest / "README.md"
    _git("checkout", "--quiet", "-b", "feature", cwd=dest)
    readme.write_text("# Conflict\n\nThe feature branch's text.\n")
    commit_all(dest, "Change the readme on feature")
    _git("checkout", "--quiet", "main", cwd=dest)
    readme.write_text("# Conflict\n\nThe main branch's text.\n")
    commit_all(dest, "Change the readme on main")
    _git("merge", "--quiet", "feature", cwd=dest, exit_codes=(1,))  # 1: stopped on a conflict


def _build_submodule(dest: Path, spec: FixtureRepoSpec) -> None:
    """A superproject whose last commit adds `vendor/lib`, a submodule cloned from `spec.source`.

    The commits name a URL that does not exist, so they do not depend on where the source is
    built; the clone reads the source over `file://` (which git refuses by default for
    submodules, hence `protocol.file.allow`, for this builder only) and the source is deleted
    afterwards.
    """
    assert spec.source is not None, "submodule needs a source"
    scratch = Path(tempfile.mkdtemp(prefix=".fixture-source-", dir=dest.parent))
    try:
        library = build_fixture_repo(scratch / "source", spec.source)
        add_submodule = Commit(
            "Add the vendor/lib submodule",
            (
                Entry(".gitmodules", _GITMODULES),
                Entry("vendor/lib", library.head.encode(), "160000"),
            ),
        )
        _build_history(
            dest,
            FixtureRepoSpec(
                kind="history",
                commits=(*spec.commits, add_submodule),
                object_format=spec.object_format,
                checkout=True,
            ),
        )
        _git("submodule", "init", cwd=dest)
        _git("config", "submodule.vendor/lib.url", library.path.as_uri(), cwd=dest)
        _git("-c", "protocol.file.allow=always", "submodule", "update", "--quiet", cwd=dest)
    finally:
        shutil.rmtree(scratch)


def _build_derived(dest: Path, spec: FixtureRepoSpec) -> None:
    assert spec.source is not None, f"{spec.kind} needs a source"
    if spec.kind == "linked-worktree":
        main = dest.with_name(f"{dest.name}.main")
        build_fixture_repo(main, replace(spec.source, checkout=True))
        _git("worktree", "add", "--quiet", "--detach", str(dest), cwd=main)
        return
    if spec.kind == "sparse-checkout":
        _build(dest, replace(spec.source, checkout=True))
        _git("sparse-checkout", "set", "--cone", "src", cwd=dest)
        return
    if spec.kind == "nested-repo":
        _build(dest, replace(spec.source, checkout=True))
        build_fixture_repo(dest / "nested", _NESTED_REPOSITORY)
        return
    if spec.kind == "submodule":
        _build_submodule(dest, spec)
        return
    if spec.kind == "conflicted":
        _build_conflicted(dest, spec)
        return
    scratch = Path(tempfile.mkdtemp(prefix=".fixture-source-", dir=dest.parent))
    try:
        source = scratch / "source"
        build_fixture_repo(source, spec.source)
        if spec.kind == "bare-clone":
            _git("clone", "--quiet", "--bare", "--no-hardlinks", str(source), str(dest))
        else:
            _git("config", "uploadpack.allowFilter", "true", cwd=source)
            _git(
                "clone", "--quiet", "--filter=blob:none", "--no-checkout",
                source.as_uri(), str(dest),
            )  # fmt: skip
            if spec.sparse:
                # checking out the cone fetches its blobs from the source, which is deleted next
                _git(
                    "sparse-checkout", "set", "--cone", *spec.sparse,
                    cwd=dest, lazy_fetch=True,
                )  # fmt: skip
                _git("checkout", "--quiet", "main", cwd=dest, lazy_fetch=True)
    finally:
        shutil.rmtree(scratch)


def _build(dest: Path, spec: FixtureRepoSpec) -> None:
    """Build `spec` in the existing, empty folder `dest`."""
    if spec.kind == "history":
        _build_history(dest, spec)
    elif spec.kind == "empty":
        _git("init", "--quiet", f"--object-format={spec.object_format}", "--template=", str(dest))
    elif spec.kind == "plain":
        _write_worktree_files(dest, spec.worktree_files)
    else:
        _build_derived(dest, spec)


def build_fixture_repo(dest: Path, spec: FixtureRepoSpec) -> BuiltRepo:
    """Build the repository `spec` describes in the new folder `dest`."""
    dest.mkdir(parents=True)
    _build(dest, spec)
    if spec.kind in ("empty", "plain"):
        return BuiltRepo(dest, (), "")
    commits = tuple(_git("rev-list", "--reverse", "HEAD", cwd=dest).split())
    return BuiltRepo(dest, commits, commits[-1])


def build_repo_with_literal_tree(dest: Path, entries: Sequence[Entry]) -> BuiltRepo:
    """Build a repository with one commit whose root tree holds `entries` verbatim.

    Entry names are not validated, so a name may be `..`, hold a `/` (`../escape.txt`) or start
    with one: trees git would never write, for testing that a reader refuses them. Such a tree
    cannot be checked out, so the repository has no working tree.
    """
    dest.mkdir(parents=True)
    _git("init", "--quiet", "--object-format=sha1", "--template=", str(dest))
    raw_tree = bytearray()
    for entry in entries:
        if entry.mode == "160000":
            object_id = entry.content.decode()
        else:
            object_id = _git("hash-object", "-w", "--stdin", cwd=dest, stdin=entry.content).strip()
        raw_tree += f"{entry.mode} {entry.path}".encode() + b"\0" + bytes.fromhex(object_id)
    tree = _git(
        "hash-object", "-t", "tree", "--literally", "-w", "--stdin",
        cwd=dest, stdin=bytes(raw_tree),
    ).strip()  # fmt: skip
    commit = _git("commit-tree", tree, "-m", "Literal tree", cwd=dest).strip()
    _git("update-ref", "refs/heads/main", commit, cwd=dest)
    return BuiltRepo(dest, (commit,), commit)


def build_repo_with_literal_index(dest: Path, entries: Sequence[tuple[bytes, bytes]]) -> BuiltRepo:
    """Build a repository without commits whose index holds `entries` (raw name, content) as
    regular files, verbatim, and whose working tree is empty.

    Names are raw bytes and are not normalised (`core.precomposeunicode` is off for the write), so
    a name may be invalid UTF-8 or NFD: names git's own tools would not produce on macOS. Git
    still refuses a name that is not a safe path (`..`, an empty part, `.git`).
    """
    dest.mkdir(parents=True)
    _git("init", "--quiet", "--object-format=sha1", "--template=", str(dest))
    for name, content in entries:
        object_id = _git("hash-object", "-w", "--stdin", cwd=dest, stdin=content).strip()
        _git(
            "-c", "core.precomposeunicode=false",
            "update-index", "--add", "--cacheinfo", f"100644,{object_id},{os.fsdecode(name)}",
            cwd=dest,
        )  # fmt: skip
    return BuiltRepo(dest, (), "")


def _big_file() -> bytes:
    return b"".join(b"line %06d of the big fixture file\n" % i for i in range(30_000))


def _files(*files: tuple[str, str]) -> tuple[Entry, ...]:
    return tuple(Entry(path, content.encode()) for path, content in files)


_SMALL = FixtureRepoSpec(
    kind="history",
    checkout=True,
    commits=(
        Commit(
            "Initial commit",
            _files(
                ("README.md", "# Small\n\nA small fixture repository.\n"),
                ("src/app/main.py", 'def main() -> None:\n    print("hello")\n'),
            ),
        ),
        Commit(
            "Add tooling and docs",
            (
                Entry("tools/run.sh", b"#!/bin/sh\necho run\n", "100755"),
                Entry("empty.txt"),
                *_files(
                    ("docs/with space.txt", "A file whose name holds a space.\n"),
                    ("docs/naïve.txt", "A file whose name is not ASCII.\n"),
                ),
            ),
        ),
        Commit(
            "Extend the app",
            _files(
                ("README.md", "# Small\n\nA small fixture repository, now with docs.\n"),
                ("src/app/util.py", "def double(value: int) -> int:\n    return value * 2\n"),
            ),
        ),
    ),
)

_EDGE_CASES = FixtureRepoSpec(
    kind="history",
    commits=(
        Commit(
            "Add edge cases",
            (
                *_files(
                    ("README.md", "Upper-case readme.\n"),
                    ("readme.md", "Lower-case readme: collides with README.md on APFS.\n"),
                    (
                        ".gitattributes",
                        "build-output/ export-ignore\ninternal-notes.txt export-ignore\n",
                    ),
                    ("build-output/artifact.bin", "built\n"),
                    ("internal-notes.txt", "not for export\n"),
                    ("src/main.py", "print('edge')\n"),
                    (
                        ".gitmodules",
                        '[submodule "vendor/lib"]\n\tpath = vendor/lib\n'
                        "\turl = https://example.invalid/lib.git\n",
                    ),
                ),
                Entry("links/inside", b"../src/main.py", "120000"),
                Entry("links/outside", b"../../outside-target", "120000"),
                Entry("vendor/lib", b"1234567890abcdef1234567890abcdef12345678", "160000"),
                Entry("assets/big.bin", _big_file()),
                Entry(
                    "deep/" + "/".join(f"level{n:02d}" for n in range(1, 25)) + "/leaf.txt",
                    b"deep\n",
                ),
            ),
        ),
    ),
)

_MANY_FILES = FixtureRepoSpec(
    kind="history",
    checkout=True,
    commits=(
        Commit(
            "Add 5000 files",
            tuple(
                Entry(f"files/dir{n // 100:02d}/file{n:04d}.txt", f"file {n}\n".encode())
                for n in range(5000)
            ),
        ),
    ),
)

# The URL names nothing that exists: the submodule fixture clones from a folder it builds, and the
# commits must not depend on where that folder is.
_GITMODULES = (
    b'[submodule "vendor/lib"]\n\tpath = vendor/lib\n\turl = https://example.invalid/lib.git\n'
)

_NESTED_REPOSITORY = FixtureRepoSpec(
    kind="history",
    checkout=True,
    commits=(Commit("Nested commit", _files(("inner.txt", "A file of the nested repository.\n"))),),
)

# What `ignored` commits, what it leaves in the working tree beside that, and the `plain` folder
# that holds both with no git. `tracked.log` is tracked although `*.log` matches it; `sub/keep.tmp`
# is not ignored although `*.tmp` matches it; `build/out.bin`, `debug.log` and `sub/a.tmp` are
# ignored; `notes.txt` is untracked.
_IGNORED_COMMITTED = _files(
    (".gitignore", "*.log\nbuild/\n"),
    ("sub/.gitignore", "*.tmp\n!keep.tmp\n"),
    ("README.md", "# Ignored\n\nA fixture with ignore files at two levels.\n"),
    ("tracked.log", "A log that git tracks anyway.\n"),
)
_IGNORED_UNCOMMITTED = _files(
    ("build/out.bin", "built\n"),
    ("debug.log", "ignored by *.log\n"),
    ("sub/a.tmp", "ignored by sub/.gitignore\n"),
    ("sub/keep.tmp", "kept by !keep.tmp\n"),
    ("notes.txt", "untracked\n"),
)

# `docs/.gitignore` sits in a folder `partial-sparse` leaves out of its sparse checkout, and the
# partial clone never fetches its blob: git reads such an ignore file from the index when it lists
# untracked files, and would fetch it if it could.
_PARTIAL_SPARSE_SOURCE = FixtureRepoSpec(
    kind="history",
    checkout=True,
    commits=(
        Commit(
            "Initial commit",
            _files(
                ("README.md", "# Sparse and partial\n"),
                ("src/main.py", "print('in the cone')\n"),
                ("docs/.gitignore", "*.tmp\n"),
                ("docs/guide.md", "A guide outside the cone.\n"),
            ),
        ),
    ),
)


CORPUS: Mapping[str, FixtureRepoSpec] = {
    "small": _SMALL,
    "edge-cases": _EDGE_CASES,
    "many-files": _MANY_FILES,
    "bare": FixtureRepoSpec(kind="bare-clone", source=_SMALL),
    "no-commits": FixtureRepoSpec(kind="empty"),
    "sha256": replace(_SMALL, object_format="sha256"),
    "worktree": FixtureRepoSpec(kind="linked-worktree", source=_SMALL),
    "partial": FixtureRepoSpec(kind="partial-clone", source=_SMALL),
    "sparse": FixtureRepoSpec(kind="sparse-checkout", source=_SMALL),
    "submodule": FixtureRepoSpec(
        kind="submodule",
        source=_SMALL,
        commits=(Commit("Initial commit", _files(("README.md", "# Super\n\nHas a submodule.\n"))),),
    ),
    "nested-repo": FixtureRepoSpec(kind="nested-repo", source=_SMALL),
    "conflicted": FixtureRepoSpec(
        kind="conflicted",
        source=FixtureRepoSpec(
            kind="history",
            commits=(
                Commit("Initial commit", _files(("README.md", "# Conflict\n\nBase text.\n"))),
            ),
        ),
    ),
    "ignored": FixtureRepoSpec(
        kind="history",
        checkout=True,
        commits=(Commit("Add ignore files", _IGNORED_COMMITTED),),
        worktree_files=_IGNORED_UNCOMMITTED,
    ),
    "plain": FixtureRepoSpec(
        kind="plain", worktree_files=(*_IGNORED_COMMITTED, *_IGNORED_UNCOMMITTED)
    ),
    "partial-sparse": FixtureRepoSpec(
        kind="partial-clone",
        source=_PARTIAL_SPARSE_SOURCE,
        sparse=("src",),
    ),
}


def build_corpus(
    dest: Path, names: Iterable[str] | None = None, copies: Sequence[str] = ()
) -> dict[str, BuiltRepo]:
    """Build the named corpus repositories (all by default) as folders of `dest`.

    With `copies`, each repository is built once per suffix, as `<name>-<suffix>`, and not under
    its plain name.
    """
    return {
        folder: build_fixture_repo(dest / folder, CORPUS[name])
        for name in (CORPUS if names is None else names)
        for folder in ([f"{name}-{suffix}" for suffix in copies] if copies else [name])
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Build the fixture repository corpus.")
    parser.add_argument("dest", nargs="?", type=Path, help="folder to build in")
    parser.add_argument("names", nargs="*", choices=list(CORPUS), help="repositories (default all)")
    parser.add_argument(
        "--copy",
        action="append",
        default=[],
        metavar="SUFFIX",
        help="build each repository as <name>-SUFFIX, once per use (instead of the plain name)",
    )
    parser.add_argument(
        "--commit",
        type=Path,
        metavar="REPO",
        help="commit everything in the built repository REPO (with -m) instead of building",
    )
    parser.add_argument("-m", "--message", help="the commit message for --commit")
    args = parser.parse_args(argv)
    if args.commit is not None:
        if args.dest is not None or args.names or args.copy:
            parser.error("--commit takes no destination, names or --copy")
        if args.message is None:
            parser.error("--commit needs -m MESSAGE")
        print(json.dumps({"head": commit_all(args.commit, args.message)}))
        return
    if args.message is not None:
        parser.error("-m is only for --commit")
    if args.dest is None:
        parser.error("a destination folder is needed (or --commit REPO -m MESSAGE)")
    built = build_corpus(args.dest, args.names or None, args.copy)
    print(json.dumps({n: {"path": str(b.path), "head": b.head} for n, b in built.items()}))


if __name__ == "__main__":
    main()
