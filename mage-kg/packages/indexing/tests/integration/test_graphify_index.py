"""The graphify adapter end to end: graphify's own walk, its pipeline, the files it
writes and the version label, over a small repository written into a temporary folder (`repo`, in
`conftest.py`)."""

import hashlib
import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
from mage_core.index.model import IndexPhase
from mage_indexing.graphify_adapter import (
    DIGESTS_FILE,
    GRAPH_FILE,
    MANIFEST_FILE,
    REPORT_FILE,
    IndexReport,
    _version_label,  # pyright: ignore[reportPrivateUsage] - build_index writes fresh AST hashes
    build_index,
    walk,
)

# graphify keeps one word-count index per process, bound to the first cache root it sees, and warns
# when a later call names another (graphify.cache._ensure_stat_index, #3989). The worker runs one
# index per process; these tests run many, each in its own folder.
pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")


def index(repo: Path, out: Path) -> IndexReport:
    return build_index(repo, out, on_phase=lambda phase: None)


def graph_of(folder: Path) -> dict[str, Any]:
    return json.loads((folder / GRAPH_FILE).read_text(encoding="utf-8"))


def test_the_written_graph_holds_every_raw_relation_whose_two_ends_are_nodes(
    repo: Path, tmp_path: Path
) -> None:
    report = index(repo, tmp_path / "out")
    data = graph_of(tmp_path / "out")
    assert len(data["links"]) == report.relations
    assert report.relations > 0
    assert (tmp_path / "out" / REPORT_FILE).is_file()
    assert (tmp_path / "out" / MANIFEST_FILE).is_file()


def test_two_relations_between_the_same_two_nodes_are_both_written(
    repo: Path, tmp_path: Path
) -> None:
    (repo / "app" / "twice.py").write_text(
        "import app.pay\nfrom app.pay import charge\n", encoding="utf-8"
    )
    index(repo, tmp_path / "out")
    data = graph_of(tmp_path / "out")
    between = sorted(
        e["relation"]
        for e in data["links"]
        if {e["source"], e["target"]} == {"app_twice", "app_pay"}
    )
    assert between == ["imports", "imports_from"]
    assert data["multigraph"] is True


def test_a_second_index_of_unchanged_code_keeps_the_label_and_the_community_ids(
    repo: Path, tmp_path: Path
) -> None:
    first = index(repo, tmp_path / "a")
    before = graph_of(tmp_path / "a")
    second = index(repo, tmp_path / "a")
    after = graph_of(tmp_path / "a")
    assert first.version_label == second.version_label
    assert {(n["id"], n.get("community")) for n in before["nodes"]} == {
        (n["id"], n.get("community")) for n in after["nodes"]
    }


def test_communities_keep_their_ids_when_a_larger_community_is_added(
    repo: Path, tmp_path: Path
) -> None:
    # on an empty folder graphify numbers the new, larger community first
    index(repo, tmp_path / "out")
    before = {n["id"]: n["community"] for n in graph_of(tmp_path / "out")["nodes"]}
    (repo / "big").mkdir()
    names = [f"m{i}" for i in range(8)]
    for name in names:
        calls = "\n".join(f"    {other}.f()" for other in names if other != name)
        imports = "\n".join(f"from big import {other}" for other in names if other != name)
        (repo / "big" / f"{name}.py").write_text(
            f"{imports}\n\n\ndef f():\n{calls}\n    return 1\n", encoding="utf-8"
        )
    index(repo, tmp_path / "out")
    after = {n["id"]: n["community"] for n in graph_of(tmp_path / "out")["nodes"]}
    assert after["app_pay"] == before["app_pay"]
    assert after["web_view"] == before["web_view"]


def test_the_same_code_gives_the_same_nodes_and_relations_on_an_empty_cache(
    repo: Path, tmp_path: Path
) -> None:
    index(repo, tmp_path / "a")
    index(repo, tmp_path / "b")
    a, b = graph_of(tmp_path / "a"), graph_of(tmp_path / "b")
    assert sorted(n["id"] for n in a["nodes"]) == sorted(n["id"] for n in b["nodes"])
    assert sorted((e["source"], e["target"], e["relation"]) for e in a["links"]) == sorted(
        (e["source"], e["target"], e["relation"]) for e in b["links"]
    )


def test_an_edit_changes_the_version_label(repo: Path, tmp_path: Path) -> None:
    before = index(repo, tmp_path / "out").version_label
    (repo / "app" / "pay.py").write_text("def charge():\n    return 2\n", encoding="utf-8")
    assert index(repo, tmp_path / "out").version_label != before


@pytest.mark.parametrize(
    "changed", [b"server.port=8081\r\n", b"server.port=8080\n", b"server.port=\xff\r\n"]
)
def test_an_edit_to_a_kept_unclassified_file_changes_the_version_label(
    repo: Path, tmp_path: Path, changed: bytes
) -> None:
    config = "src/main/resources/application.properties"
    written(repo, {config: b"server.port=8080\r\n"})
    out = tmp_path / "out"
    before = index(repo, out)
    manifest = json.loads((out / MANIFEST_FILE).read_text(encoding="utf-8"))
    graph = graph_of(out)
    assert config in before.walk.kept
    assert config in before.walk.unclassified
    assert config not in manifest

    (repo / config).write_bytes(changed)
    after = index(repo, out)

    after_manifest = json.loads((out / MANIFEST_FILE).read_text(encoding="utf-8"))
    assert {path: entry["ast_hash"] for path, entry in after_manifest.items()} == {
        path: entry["ast_hash"] for path, entry in manifest.items()
    }
    assert graph_of(out) == graph
    assert after.version_label != before.version_label


def test_unchanged_kept_unclassified_files_keep_the_version_label(
    repo: Path, tmp_path: Path
) -> None:
    written(repo, {"application.properties": b"server.port=8080\r\n"})
    before = index(repo, tmp_path / "out")

    after = index(repo, tmp_path / "out")

    assert "application.properties" in after.walk.unclassified
    assert after.version_label == before.version_label


def test_the_version_label_is_independent_of_folder_and_file_creation_order(
    tmp_path: Path,
) -> None:
    files = {
        "app/a.py": "def a():\n    return 1\n",
        "README.md": "# app\n",
        "src/main/resources/application.properties": b"server.port=8080\r\n",
        "other.properties": b"other=\xff\n",
    }
    first = written(tmp_path / "first", files)
    second = written(tmp_path / "elsewhere" / "second", dict(reversed(files.items())))

    before = index(first, tmp_path / "a")
    after = index(second, tmp_path / "b")

    assert before.walk.kept == after.walk.kept
    assert before.version_label == after.version_label


def test_an_edit_to_a_file_the_walk_does_not_keep_leaves_the_version_label_unchanged(
    repo: Path, tmp_path: Path
) -> None:
    before = index(repo, tmp_path / "out")
    assert ".env" not in before.walk.kept
    assert "app/pay.py" in before.walk.kept

    (repo / ".env").write_text("KEY=changed\n", encoding="utf-8")

    assert index(repo, tmp_path / "out").version_label == before.version_label


def test_the_version_label_is_sixteen_hex_characters(repo: Path, tmp_path: Path) -> None:
    label = index(repo, tmp_path / "out").version_label
    assert len(label) == 16
    assert int(label, 16) >= 0


@pytest.mark.parametrize(
    "entry",
    [{"ast_hash": ""}, {"mtime": 123}, {"ast_hash": 123}, {"ast_hash": None}, 123],
    ids=["blank", "missing-key", "number", "null", "legacy-mtime"],
)
def test_a_kept_file_with_no_usable_manifest_hash_changes_the_label_when_edited(
    tmp_path: Path, entry: object
) -> None:
    path = tmp_path / "application.properties"
    path.write_bytes(b"server.port=8080\r\n")
    kept = (path.name,)
    manifest = {str(path): entry}
    before = _version_label(manifest, root=tmp_path, kept=kept)
    before_without_manifest = _version_label({}, root=tmp_path, kept=kept)

    path.write_bytes(b"server.port=8081\r\n")
    after = _version_label(manifest, root=tmp_path, kept=kept)

    assert after != before
    assert before == before_without_manifest
    assert after == _version_label({}, root=tmp_path, kept=kept)


def test_an_empty_index_keeps_its_manifest_only_version_label(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()

    report = index(repo, tmp_path / "out")

    assert report.walk.kept == ()
    # The old digest of an empty manifest (SHA-256 of `[]`, truncated to 16 hex characters).
    assert report.version_label == "4f53cda18c2baa0c"


def written(root: Path, files: dict[str, str | bytes]) -> Path:
    """`files` written under `root` (created), as text or as bytes; returns `root`."""
    for name, content in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, str):
            target.write_text(content, encoding="utf-8")
        else:
            target.write_bytes(content)
    return root


CODE = "def f():\n    return 1\n"


def test_a_file_named_mageignore_is_an_ordinary_file_and_what_it_lists_is_kept(
    tmp_path: Path,
) -> None:
    repo = written(
        tmp_path / "repo",
        {
            ".mageignore": "vendor/\n*.tmp.py\n",
            "app/.mageignore": "private.py\n",
            "vendor/a.py": CODE,
            "app/scratch.tmp.py": CODE,
            "app/private.py": CODE,
            "app/b.py": CODE,
        },
    )

    report = walk(repo)

    assert {
        ".mageignore",
        "app/.mageignore",
        "vendor/a.py",
        "app/scratch.tmp.py",
        "app/private.py",
        "app/b.py",
    } <= set(report.kept)
    assert report.ignored == ()


def test_a_negation_cannot_bring_back_a_sensitive_file(tmp_path: Path) -> None:
    repo = written(
        tmp_path / "repo", {".gitignore": "!.env\n", ".env": "KEY=abc\n", "app/a.py": CODE}
    )
    report = walk(repo)
    assert "app/a.py" in report.kept
    assert ".env" not in report.kept
    assert ".env" in report.sensitive


def test_the_paths_a_rule_dropped_are_named_in_the_reports_ignored_list(tmp_path: Path) -> None:
    repo = written(
        tmp_path / "repo",
        {
            ".gitignore": "vendor/\n*.tmp.py\n",
            "vendor/a.py": CODE,
            "app/scratch.tmp.py": CODE,
            "app/b.py": CODE,
        },
    )
    ignored = walk(repo).ignored
    assert "vendor/" in ignored
    assert "app/scratch.tmp.py" in ignored
    assert not [path for path in ignored if path.startswith("app/b")]


def test_a_rule_added_between_two_indexes_leaves_the_file_out_of_graph_report_and_manifest(
    tmp_path: Path,
) -> None:
    repo = written(
        tmp_path / "repo",
        {
            "app/main.py": "from app.hidden_prices import PRICE\n\n\ndef run():\n    return 1\n",
            "app/hidden_prices.py": "PRICE = 3\n\n\ndef quote():\n    return PRICE\n",
            "app/other.py": "def other():\n    return 2\n",
        },
    )
    out = tmp_path / "out"
    index(repo, out)
    assert "app/hidden_prices.py" in {n.get("source_file") for n in graph_of(out)["nodes"]}

    (repo / ".gitignore").write_text("hidden_prices.py\n", encoding="utf-8")
    index(repo, out)

    nodes = graph_of(out)["nodes"]
    assert "app/other.py" in {n.get("source_file") for n in nodes}  # the neighbour is still indexed
    assert "app/hidden_prices.py" not in {n.get("source_file") for n in nodes}
    # the kept file that imports the module still gives a node with its name and no source file
    named = [n for n in nodes if "hidden_prices" in n["label"]]
    assert named
    assert [n for n in named if n.get("source_file")] == []
    assert "hidden_prices.py" not in (out / REPORT_FILE).read_text(encoding="utf-8")
    assert "hidden_prices.py" not in (out / MANIFEST_FILE).read_text(encoding="utf-8")


def test_the_walk_names_files_relative_to_the_repository_in_posix_form_and_sorted(
    repo: Path,
) -> None:
    report = walk(repo)
    assert report.kept == tuple(sorted(report.kept))
    assert set(report.code) == {"app/main.py", "app/pay.py", "web/view.ts"}
    assert report.code == tuple(sorted(report.code))
    assert set(report.code) <= set(report.kept)


def test_sensitive_files_are_not_kept_and_are_named(repo: Path) -> None:
    report = walk(repo)
    assert ".env" not in report.kept
    assert ".env" in report.sensitive


def test_the_phases_are_reported_in_order(repo: Path, tmp_path: Path) -> None:
    seen: list[IndexPhase] = []
    build_index(repo, tmp_path / "out", on_phase=seen.append)
    assert seen == ["walk", "extract", "build", "analyse", "write"]


def test_no_rationale_node_is_written(repo: Path, tmp_path: Path) -> None:
    (repo / "app" / "doc.py").write_text(
        '"""Why this module exists."""\n\n\ndef f():\n    """Why f."""\n    return 1\n',
        encoding="utf-8",
    )
    report = index(repo, tmp_path / "out")
    data = graph_of(tmp_path / "out")
    assert report.rationale_stripped > 0
    assert not [n for n in data["nodes"] if n.get("file_type") == "rationale"]
    assert not [e for e in data["links"] if e["relation"] == "rationale_for"]


def test_relations_with_an_end_that_is_not_a_node_are_counted_as_dropped(
    repo: Path, tmp_path: Path
) -> None:
    # graphify's build keeps no node for a package a manifest depends on, so it drops the relation
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "shop"\nversion = "1"\ndependencies = ["requests"]\n',
        encoding="utf-8",
    )
    report = index(repo, tmp_path / "out")
    data = graph_of(tmp_path / "out")
    ids = {n["id"] for n in data["nodes"]}
    assert all(e["source"] in ids and e["target"] in ids for e in data["links"])
    assert report.relations == len(data["links"])
    assert report.relations_dropped > 0


def test_a_folder_with_no_code_gives_an_empty_graph(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("# a\n", encoding="utf-8")
    report = index(tmp_path / "docs", tmp_path / "out")
    assert report.nodes == 0
    assert report.relations == 0
    assert report.walk.code == ()


def test_a_file_that_cannot_be_read_as_text_does_not_stop_the_index(
    repo: Path, tmp_path: Path
) -> None:
    (repo / "app" / "blob.py").write_bytes(b"\xff\xfe\x00\x01" * 64)
    report = index(repo, tmp_path / "out")
    assert report.nodes > 0


def test_nothing_is_written_into_the_repository(repo: Path, tmp_path: Path) -> None:
    before = sorted(p.relative_to(repo).as_posix() for p in repo.rglob("*"))
    index(repo, tmp_path / "out")
    assert sorted(p.relative_to(repo).as_posix() for p in repo.rglob("*")) == before


def test_a_walk_writes_nothing_into_the_repository(repo: Path, tmp_path: Path) -> None:
    before = sorted(p.relative_to(repo).as_posix() for p in repo.rglob("*"))
    walk(repo)
    # an index of another folder makes graphify write out what it kept from the walk (its
    # per-process word-count index), as the end of the process would
    other = tmp_path / "other"
    other.mkdir()
    (other / "a.py").write_text("def a():\n    return 1\n", encoding="utf-8")
    index(other, tmp_path / "out")
    assert sorted(p.relative_to(repo).as_posix() for p in repo.rglob("*")) == before


def test_graph_json_is_the_last_file_put_in_place(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    placed: list[str] = []
    replace = Path.replace

    def recording_replace(self: Path, target: str | os.PathLike[str]) -> Path:
        placed.append(Path(target).name)
        return replace(self, target)

    monkeypatch.setattr(Path, "replace", recording_replace)
    index(repo, tmp_path / "out")
    assert sorted(placed) == sorted([GRAPH_FILE, REPORT_FILE, MANIFEST_FILE, DIGESTS_FILE])
    assert placed[-1] == GRAPH_FILE


def test_graphify_prints_nothing_to_the_caller(
    repo: Path, tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    index(repo, tmp_path / "out")
    captured = capfd.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_only_the_four_files_and_the_cache_are_left_in_the_output_folder(
    repo: Path, tmp_path: Path
) -> None:
    index(repo, tmp_path / "out")
    index(repo, tmp_path / "out")
    left = {p.name for p in (tmp_path / "out").iterdir()}
    assert left == {GRAPH_FILE, REPORT_FILE, MANIFEST_FILE, DIGESTS_FILE, "cache"}


def test_digests_json_records_sha256_for_every_kept_file_including_unclassified(
    repo: Path, tmp_path: Path
) -> None:
    written(repo, {"config/app.properties": b"port=8080\r\n"})
    out = tmp_path / "out"

    report = index(repo, out)

    assert "config/app.properties" in report.walk.unclassified
    assert "config/app.properties" in report.walk.kept
    assert ".env" not in report.walk.kept
    digests = json.loads((out / DIGESTS_FILE).read_text(encoding="utf-8"))
    assert set(digests) == set(report.walk.kept)
    for rel in report.walk.kept:
        expected = hashlib.sha256((repo / rel).read_bytes()).hexdigest()
        assert digests[rel] == expected


def test_index_report_records_sha256_of_all_four_artifacts(repo: Path, tmp_path: Path) -> None:
    out = tmp_path / "out"

    report = index(repo, out)

    assert report.report_sha256 == hashlib.sha256((out / REPORT_FILE).read_bytes()).hexdigest()
    assert report.manifest_sha256 == hashlib.sha256((out / MANIFEST_FILE).read_bytes()).hexdigest()
    assert report.digests_sha256 == hashlib.sha256((out / DIGESTS_FILE).read_bytes()).hexdigest()
    assert report.graph_sha256 == hashlib.sha256((out / GRAPH_FILE).read_bytes()).hexdigest()


def _git(repo: Path, *args: str) -> None:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    subprocess.run(["git", *args], cwd=repo, env=env, check=True, capture_output=True)


def test_tracked_mage_folder_and_untracked_mage_artifacts_are_excluded_and_keep_version_label(
    tmp_path: Path,
) -> None:
    repo = written(
        tmp_path / "repo",
        {
            ".gitignore": "build/\n",
            "src/app.py": "def run():\n    return 1\n",
        },
    )
    _git(repo, "init")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")

    out = tmp_path / "out"
    before = index(repo, out)

    written(
        repo,
        {
            ".mage/.gitignore": "index/\nhistory.sqlite3\n.lock\n",
            ".mage/model/System.sysml": "package System {}\n",
            ".mage/meta.json": '{"version_id": "abc"}\n',
        },
    )
    _git(repo, "add", ".mage/.gitignore", ".mage/model/System.sysml", ".mage/meta.json")
    _git(repo, "commit", "-m", "track mage model")
    written(
        repo,
        {
            ".mage/index/graph.json": '{"nodes": [], "links": []}\n',
            ".mage/history.sqlite3": b"sqlite",
        },
    )

    walk_report = walk(repo)
    assert not any(path == ".mage" or path.startswith(".mage/") for path in walk_report.kept)
    assert ".mage/" in walk_report.ignored

    after = index(repo, out)
    assert after.walk.kept == before.walk.kept
    assert after.version_label == before.version_label
    assert not any(
        (node.get("source_file") or "").startswith(".mage") for node in graph_of(out)["nodes"]
    )


def test_nested_mage_folder_inside_user_code_is_not_excluded(tmp_path: Path) -> None:
    repo = written(
        tmp_path / "repo",
        {
            "src/app.py": CODE,
            "vendor/x/.mage/notes.md": "# vendored mage notes\n",
        },
    )

    walk_report = walk(repo)

    assert "vendor/x/.mage/notes.md" in walk_report.kept
