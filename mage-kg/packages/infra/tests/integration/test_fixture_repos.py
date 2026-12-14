import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from mage_infra.testing.fixture_repos import (
    CORPUS,
    BuiltRepo,
    Entry,
    build_corpus,
    build_fixture_repo,
    build_repo_with_literal_index,
    build_repo_with_literal_tree,
    commit_all,
)

# Golden values: the heads of the first correct build, fixed by the pinned dates, identity and
# contents in the corpus. A change here means a fixture changed, and every test that depends on
# the corpus is affected.
PINNED_HEADS = {
    "small": "120a42376f9167251490622c3e5fd0d7308de19d",
    "edge-cases": "c0367f45ef7eac2d6009ec7b95cad16abdb86756",
    "many-files": "da124f21e4d4d71c30a9be4d9a38d43ad07a41c4",
    "bare": "120a42376f9167251490622c3e5fd0d7308de19d",
    "no-commits": "",
    "sha256": "454b3ad0434702b680c8378d95991ef418502e76a8aa4fe64a300b2623bcfd40",
    "worktree": "120a42376f9167251490622c3e5fd0d7308de19d",
    "partial": "120a42376f9167251490622c3e5fd0d7308de19d",
    "sparse": "120a42376f9167251490622c3e5fd0d7308de19d",
    "submodule": "c833a1f52761a9a1c5fd39c778a480751b1051c5",
    "nested-repo": "120a42376f9167251490622c3e5fd0d7308de19d",
    "conflicted": "1bc5a5b11f91cc0fbe157ea3cf0c21775cf898fa",
    "ignored": "cdaf85abdef4a60e83c047b9ad9f0f02f62bf40c",
    "plain": "",
    "partial-sparse": "e2d63779b50d355cbd9bfcbb769056446fae1bb4",
}


def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    """Read-only git for assertions: no user config, no lazy fetch."""
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_NO_LAZY_FETCH": "1",
        "GIT_OPTIONAL_LOCKS": "0",
        "LC_ALL": "C",
    }
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=check,
        env=env,
    )


@pytest.fixture(scope="module")
def corpus(tmp_path_factory: pytest.TempPathFactory) -> dict[str, BuiltRepo]:
    return build_corpus(tmp_path_factory.mktemp("corpus"))


def test_the_corpus_has_the_documented_repositories() -> None:
    assert set(CORPUS) == set(PINNED_HEADS)


def test_builds_the_corpus_with_pinned_commit_shas(
    corpus: dict[str, BuiltRepo], tmp_path: Path
) -> None:
    assert {name: built.head for name, built in corpus.items()} == PINNED_HEADS

    again = build_corpus(tmp_path)

    assert {name: built.head for name, built in again.items()} == PINNED_HEADS


def test_ignores_the_users_git_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    home.mkdir()
    hooks = home / "hooks"
    hooks.mkdir()
    hook = hooks / "post-checkout"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    (home / ".gitconfig").write_text(
        f"[commit]\n\tgpgsign = true\n[init]\n\tdefaultBranch = trunk\n"
        f"[core]\n\thooksPath = {hooks}\n[user]\n\tname = Someone Else\n\temail = x@example.com\n"
    )
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.delenv("GIT_CONFIG_GLOBAL", raising=False)

    built = build_corpus(tmp_path / "out", ["small", "bare", "worktree"])

    assert {name: b.head for name, b in built.items()} == {
        name: PINNED_HEADS[name] for name in ("small", "bare", "worktree")
    }
    assert git(built["small"].path, "symbolic-ref", "HEAD").stdout.strip() == "refs/heads/main"


def test_checked_out_files_ignore_the_users_global_attributes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_home = tmp_path / "config"
    (config_home / "git").mkdir(parents=True)
    (config_home / "git" / "attributes").write_text("* text eol=crlf\n")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config_home))

    built = build_corpus(tmp_path / "out", ["small", "worktree"])

    for name in ("small", "worktree"):
        assert b"\r" not in (built[name].path / "README.md").read_bytes()


def test_small_has_three_commits_and_the_shapes_the_brief_lists(
    corpus: dict[str, BuiltRepo],
) -> None:
    small = corpus["small"]

    assert len(small.commits) == 3
    assert small.commits[-1] == small.head
    assert git(small.path, "rev-parse", "HEAD").stdout.strip() == small.head
    tree = git(small.path, "-c", "core.quotepath=off", "ls-tree", "-r", "-l", "HEAD").stdout
    # mode, type, oid, size, path
    by_path = {
        fields[4]: fields for fields in (line.split(maxsplit=4) for line in tree.splitlines())
    }
    assert "docs/with space.txt" in by_path
    assert "docs/naïve.txt" in by_path
    assert by_path["tools/run.sh"][0] == "100755"
    assert by_path["empty.txt"][3] == "0"
    assert (small.path / "tools" / "run.sh").exists()  # small is checked out


def test_builds_symlinks_submodules_case_collisions_and_export_ignore_without_network(
    corpus: dict[str, BuiltRepo],
) -> None:
    edge = corpus["edge-cases"]

    tree = git(edge.path, "ls-tree", "-r", "-z", "HEAD").stdout.split("\0")
    modes = {entry.split("\t", 1)[1]: entry.split(" ", 1)[0] for entry in tree if entry}

    assert modes["links/inside"] == "120000"
    assert modes["links/outside"] == "120000"
    assert modes["vendor/lib"] == "160000"
    assert modes["README.md"] == "100644"
    assert modes["readme.md"] == "100644"
    assert modes[".gitattributes"] == "100644"
    attributes = git(edge.path, "show", "HEAD:.gitattributes").stdout
    assert "export-ignore" in attributes


def test_edge_cases_hold_a_blob_over_one_mebibyte_and_deep_nesting(
    corpus: dict[str, BuiltRepo],
) -> None:
    edge = corpus["edge-cases"]

    sizes = {
        line.split("\t", 1)[1]: 0 if line.split()[3] == "-" else int(line.split()[3])
        for line in git(edge.path, "ls-tree", "-r", "-l", "HEAD").stdout.splitlines()
    }

    assert max(sizes.values()) > 1024 * 1024
    assert max(path.count("/") for path in sizes) >= 20


def test_many_files_holds_five_thousand_files(corpus: dict[str, BuiltRepo]) -> None:
    listing = git(corpus["many-files"].path, "ls-tree", "-r", "--name-only", "HEAD").stdout

    assert len(listing.splitlines()) == 5000


def test_bare_is_a_bare_clone_of_small(corpus: dict[str, BuiltRepo]) -> None:
    bare = corpus["bare"]

    assert git(bare.path, "rev-parse", "--is-bare-repository").stdout.strip() == "true"
    assert bare.head == corpus["small"].head


def test_no_commits_has_no_head(corpus: dict[str, BuiltRepo]) -> None:
    empty = corpus["no-commits"]

    assert empty.commits == ()
    assert git(empty.path, "rev-parse", "--verify", "HEAD^{commit}", check=False).returncode != 0


def test_worktree_is_a_linked_worktree_of_a_copy_of_small(corpus: dict[str, BuiltRepo]) -> None:
    linked = corpus["worktree"]

    assert linked.head == corpus["small"].head
    assert (linked.path / ".git").is_file()  # a linked worktree has a .git file, not a folder
    assert git(linked.path, "rev-parse", "--show-toplevel").stdout.strip() == str(
        linked.path.resolve()
    )
    assert (
        git(linked.path, "rev-parse", "--git-dir").stdout
        != git(linked.path, "rev-parse", "--git-common-dir").stdout
    )


def test_builds_a_partial_clone_with_missing_blobs(corpus: dict[str, BuiltRepo]) -> None:
    partial = corpus["partial"]
    readme = git(partial.path, "rev-parse", "HEAD:README.md").stdout.strip()

    assert partial.head == corpus["small"].head
    assert git(partial.path, "cat-file", "-e", readme, check=False).returncode != 0
    assert git(partial.path, "cat-file", "-e", "HEAD^{tree}", check=False).returncode == 0


def test_a_sparse_partial_clone_lacks_the_blobs_of_the_folders_left_out(
    corpus: dict[str, BuiltRepo],
) -> None:
    sparse_partial = corpus["partial-sparse"]
    root = sparse_partial.path
    in_cone = git(root, "rev-parse", "HEAD:src/main.py").stdout.strip()
    ignore_file = git(root, "rev-parse", "HEAD:docs/.gitignore").stdout.strip()

    assert (root / "src" / "main.py").is_file()
    assert not (root / "docs").exists()  # in the index, off disk
    assert "docs/.gitignore" in git(root, "ls-files").stdout.splitlines()
    assert git(root, "cat-file", "-e", in_cone, check=False).returncode == 0
    # the shape that makes `ls-files -o` read a blob git does not have: an ignore file in a folder
    # the sparse checkout leaves out
    assert git(root, "cat-file", "-e", ignore_file, check=False).returncode != 0
    assert git(root, "config", "remote.origin.promisor").stdout.strip() == "true"
    assert not [p for p in root.parent.iterdir() if p.name.startswith(".fixture-source-")]


def test_the_partial_clones_source_is_gone_and_leaves_no_scratch_folder(
    corpus: dict[str, BuiltRepo],
) -> None:
    partial = corpus["partial"]
    remote = git(partial.path, "config", "remote.origin.url").stdout.strip()

    assert not Path(remote.removeprefix("file://")).exists()
    assert not [p for p in partial.path.parent.iterdir() if p.name.startswith(".fixture-source-")]


def test_sparse_leaves_files_out_of_the_working_tree_but_in_the_index(
    corpus: dict[str, BuiltRepo],
) -> None:
    sparse = corpus["sparse"]

    assert sparse.head == corpus["small"].head
    assert (sparse.path / "src" / "app" / "main.py").is_file()
    assert (sparse.path / "README.md").is_file()
    assert not (sparse.path / "docs").exists()
    assert not (sparse.path / "tools").exists()
    indexed = git(sparse.path, "ls-files").stdout.splitlines()
    assert "docs/with space.txt" in indexed
    assert "tools/run.sh" in indexed
    assert git(sparse.path, "config", "core.sparseCheckout").stdout.strip() == "true"


def test_submodule_is_checked_out_with_a_gitfile(corpus: dict[str, BuiltRepo]) -> None:
    superproject = corpus["submodule"]
    checkout = superproject.path / "vendor" / "lib"

    assert (checkout / ".git").is_file()  # a submodule's .git is a gitfile, not a folder
    assert (checkout / ".git").read_text().startswith("gitdir: ")
    assert (checkout / "README.md").is_file()
    gitlink = git(superproject.path, "ls-files", "-s", "vendor/lib").stdout.split()
    assert gitlink[:2] == ["160000", corpus["small"].head]
    assert git(checkout, "rev-parse", "HEAD").stdout.strip() == corpus["small"].head
    assert "vendor/lib" in (superproject.path / ".gitmodules").read_text()


def test_nested_repo_is_an_untracked_repository_inside(corpus: dict[str, BuiltRepo]) -> None:
    outer = corpus["nested-repo"]

    assert outer.head == corpus["small"].head
    assert (outer.path / "nested" / ".git").is_dir()
    assert git(outer.path / "nested", "rev-list", "--count", "HEAD").stdout.strip() == "1"
    untracked = git(outer.path, "ls-files", "-o", "--exclude-standard").stdout.splitlines()
    assert untracked == ["nested/"]


def test_conflicted_has_three_stages_of_one_path(corpus: dict[str, BuiltRepo]) -> None:
    conflicted = corpus["conflicted"]

    unmerged = git(conflicted.path, "ls-files", "-u").stdout.splitlines()

    assert [(line.split()[2], line.split("\t")[1]) for line in unmerged] == [
        ("1", "README.md"),
        ("2", "README.md"),
        ("3", "README.md"),
    ]
    assert "<<<<<<<" in (conflicted.path / "README.md").read_text()
    assert git(conflicted.path, "rev-parse", "--verify", "MERGE_HEAD").returncode == 0


def test_ignored_has_nested_gitignores_a_negation_and_a_tracked_ignored_file(
    corpus: dict[str, BuiltRepo],
) -> None:
    ignored = corpus["ignored"]

    assert (ignored.path / ".gitignore").read_text() == "*.log\nbuild/\n"
    assert (ignored.path / "sub" / ".gitignore").read_text() == "*.tmp\n!keep.tmp\n"
    tracked = git(ignored.path, "ls-files").stdout.splitlines()
    untracked = git(ignored.path, "ls-files", "-o", "--exclude-standard").stdout.splitlines()
    ignored_files = git(ignored.path, "ls-files", "-o", "-i", "--exclude-standard").stdout
    assert "tracked.log" in tracked  # tracked although `*.log` matches it
    assert untracked == ["notes.txt", "sub/keep.tmp"]  # `!keep.tmp` wins over `*.tmp`
    assert ignored_files.splitlines() == ["build/out.bin", "debug.log", "sub/a.tmp"]


def test_plain_has_the_same_files_and_no_git(corpus: dict[str, BuiltRepo]) -> None:
    plain, ignored = corpus["plain"], corpus["ignored"]

    def files_of(root: Path) -> dict[str, bytes]:
        return {
            str(path.relative_to(root)): path.read_bytes()
            for path in sorted(root.rglob("*"))
            if path.is_file() and ".git" not in path.relative_to(root).parts
        }

    assert files_of(plain.path) == files_of(ignored.path)
    assert files_of(plain.path)  # not vacuous
    assert not (plain.path / ".git").exists()
    assert (plain.commits, plain.head) == ((), "")


def test_commit_all_is_deterministic_and_ignores_the_users_git_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    (home / "hooks").mkdir(parents=True)
    hook = home / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    (home / ".gitconfig").write_text(
        f"[commit]\n\tgpgsign = true\n[core]\n\thooksPath = {home / 'hooks'}\n"
        "[user]\n\tname = Someone Else\n\temail = x@example.com\n"
    )
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.delenv("GIT_CONFIG_GLOBAL", raising=False)
    heads: list[str] = []
    for name in ("one", "two"):
        repo = build_fixture_repo(tmp_path / name, CORPUS["small"]).path
        (repo / "README.md").write_text("# Small\n\nEdited.\n")
        (repo / "new.txt").write_text("A new file.\n")
        (repo / "empty.txt").unlink()
        heads.append(commit_all(repo, "Edit the working tree"))

    one = tmp_path / "one"
    assert heads[0] == heads[1] != PINNED_HEADS["small"]
    assert git(one, "rev-parse", "HEAD").stdout.strip() == heads[0]
    assert git(one, "rev-parse", "HEAD^").stdout.strip() == PINNED_HEADS["small"]
    assert git(one, "status", "--porcelain").stdout == ""  # everything, deletions included
    # one day after the previous commit (the third, at the first date plus two days)
    identity = "MAGE Fixtures <fixtures@mage.invalid>"
    log = git(one, "log", "-1", "--format=%ct %an <%ae> %cn <%ce>").stdout.strip()
    assert log == f"{1704110400 + 3 * 86400} {identity} {identity}"


def test_builds_a_sha256_repository(corpus: dict[str, BuiltRepo]) -> None:
    sha256 = corpus["sha256"]

    assert git(sha256.path, "rev-parse", "--show-object-format").stdout.strip() == "sha256"
    assert len(sha256.head) == 64
    assert re.fullmatch(r"[0-9a-f]{64}", sha256.head)


def test_build_fixture_repo_builds_one_repository_at_the_given_folder(tmp_path: Path) -> None:
    built = build_fixture_repo(tmp_path / "only", CORPUS["small"])

    assert built.path == tmp_path / "only"
    assert built.head == PINNED_HEADS["small"]


def test_a_literal_tree_keeps_entry_names_git_would_refuse_to_check_out(tmp_path: Path) -> None:
    entries = [
        Entry("..", b"dot dot\n"),
        Entry("../escape.txt", b"escape\n"),
        Entry("/etc/absolute.txt", b"absolute\n"),
        Entry("fine.txt", b"fine\n"),
    ]

    built = build_repo_with_literal_tree(tmp_path / "literal", entries)

    listed = git(built.path, "ls-tree", "-r", "--name-only", "HEAD").stdout.splitlines()
    assert sorted(listed) == sorted(entry.path for entry in entries)
    assert git(built.path, "show", "HEAD:fine.txt").stdout == "fine\n"
    assert built.commits == (built.head,)
    again = build_repo_with_literal_tree(tmp_path / "again", entries)
    assert again.head == built.head


def test_a_literal_index_keeps_raw_names_git_would_never_write(tmp_path: Path) -> None:
    nfd = "naïve.txt".encode()
    entries = [(b"bad\xff.txt", b"not utf-8\n"), (nfd, b"decomposed\n"), (b"fine.txt", b"fine\n")]

    built = build_repo_with_literal_index(tmp_path / "literal", entries)

    listed = subprocess.run(
        ["git", "-C", str(built.path), "ls-files", "-z"], capture_output=True, check=True
    ).stdout
    assert listed.split(b"\0")[:-1] == [b"bad\xff.txt", b"fine.txt", nfd]
    assert git(built.path, "cat-file", "-p", ":fine.txt").stdout == "fine\n"
    assert built.commits == ()
    assert not (built.path / "fine.txt").exists()


def test_cli_prints_the_built_repositories_as_json(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "mage_infra.testing.fixture_repos", str(tmp_path), "small", "bare"],
        capture_output=True,
        text=True,
        check=True,
    )

    assert json.loads(result.stdout) == {
        "small": {"path": str(tmp_path / "small"), "head": PINNED_HEADS["small"]},
        "bare": {"path": str(tmp_path / "bare"), "head": PINNED_HEADS["bare"]},
    }


def test_cli_builds_a_named_copy_per_suffix_instead_of_the_plain_name(tmp_path: Path) -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "mage_infra.testing.fixture_repos",
            str(tmp_path),
            "small",
            "--copy",
            "one",
            "--copy",
            "two",
        ],
        capture_output=True,
        text=True,
        check=True,
    )

    assert json.loads(result.stdout) == {
        "small-one": {"path": str(tmp_path / "small-one"), "head": PINNED_HEADS["small"]},
        "small-two": {"path": str(tmp_path / "small-two"), "head": PINNED_HEADS["small"]},
    }
    assert not (tmp_path / "small").exists()


def test_cli_commit_commits_everything_with_the_fixture_identity(tmp_path: Path) -> None:
    repo = build_fixture_repo(tmp_path / "small", CORPUS["small"]).path
    (repo / "README.md").write_text("# Small\n\nEdited.\n")
    (repo / "new.txt").write_text("A new file.\n")

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "mage_infra.testing.fixture_repos",
            "--commit",
            str(repo),
            "-m",
            "Edit the working tree",
        ],
        capture_output=True,
        text=True,
        check=True,
    )

    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    assert json.loads(result.stdout) == {"head": head}
    assert head != PINNED_HEADS["small"]
    assert git(repo, "rev-parse", "HEAD^").stdout.strip() == PINNED_HEADS["small"]
    assert git(repo, "status", "--porcelain").stdout == ""
    assert git(repo, "log", "-1", "--format=%s").stdout.strip() == "Edit the working tree"
    identity = "MAGE Fixtures <fixtures@mage.invalid>"
    assert git(repo, "log", "-1", "--format=%an <%ae>").stdout.strip() == identity


@pytest.mark.parametrize(
    ("arguments", "complaint"),
    [
        pytest.param(["--commit", "{repo}"], "needs -m", id="commit-without-a-message"),
        pytest.param(["{dest}", "small", "-m", "Nope"], "only for --commit", id="message-alone"),
        pytest.param([], "destination", id="no-destination"),
        pytest.param(
            ["{dest}", "--commit", "{repo}", "-m", "Nope"],
            "--commit takes no destination",
            id="destination-with-commit",
        ),
        pytest.param(
            ["--commit", "{repo}", "-m", "Nope", "small"],
            "--commit takes no destination",
            id="names-with-commit",
        ),
        pytest.param(
            ["--commit", "{repo}", "-m", "Nope", "--copy", "one"],
            "--commit takes no destination",
            id="copy-with-commit",
        ),
    ],
)
def test_cli_refuses_a_misused_form_and_changes_nothing(
    tmp_path: Path, arguments: list[str], complaint: str
) -> None:
    repo = build_fixture_repo(tmp_path / "small", CORPUS["small"]).path
    dest = tmp_path / "out"
    values = {"repo": str(repo), "dest": str(dest)}

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "mage_infra.testing.fixture_repos",
            *(argument.format_map(values) for argument in arguments),
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 2
    assert complaint in result.stderr
    assert not dest.exists()
    assert git(repo, "rev-parse", "HEAD").stdout.strip() == PINNED_HEADS["small"]
    assert git(repo, "status", "--porcelain").stdout == ""


def test_cli_still_builds_copies_from_positional_arguments(tmp_path: Path) -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "mage_infra.testing.fixture_repos",
            str(tmp_path),
            "small",
            "plain",
            "--copy",
            "one",
            "--copy",
            "two",
        ],
        capture_output=True,
        text=True,
        check=True,
    )

    built = json.loads(result.stdout)
    assert sorted(built) == ["plain-one", "plain-two", "small-one", "small-two"]
    assert built["small-two"] == {
        "path": str(tmp_path / "small-two"),
        "head": PINNED_HEADS["small"],
    }
    assert (tmp_path / "plain-one" / "README.md").is_file()
    assert not (tmp_path / "plain-one" / ".git").exists()
