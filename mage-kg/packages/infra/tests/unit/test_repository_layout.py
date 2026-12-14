from pathlib import Path

import mage_infra.fs.layout as layout_module
from mage_infra.fs.layout import (
    RepoMageLayout,
    RunWorkLayout,
    WorkLayout,
    ensure_mage_gitignore,
)


def test_legacy_repository_layout_and_layout_of_are_deleted() -> None:
    assert not hasattr(layout_module, "RepositoryLayout")
    assert not hasattr(layout_module, "layout_of")


def test_repo_mage_layout_exposes_repo_local_paths() -> None:
    mage = RepoMageLayout(Path("/repo"))

    assert mage.repo_root == Path("/repo")
    assert mage.root == Path("/repo/.mage")
    assert mage.gitignore == Path("/repo/.mage/.gitignore")
    assert mage.lock == Path("/repo/.mage/.lock")
    assert mage.model == Path("/repo/.mage/model")
    assert mage.meta == Path("/repo/.mage/meta.json")
    assert mage.realizations == Path("/repo/.mage/realizations.json")
    assert mage.history == Path("/repo/.mage/history.sqlite3")
    assert mage.index == Path("/repo/.mage/index")
    assert mage.graph == Path("/repo/.mage/index/graph.json")
    assert mage.report == Path("/repo/.mage/index/report.md")
    assert mage.manifest == Path("/repo/.mage/index/manifest.json")
    assert mage.digests == Path("/repo/.mage/index/digests.json")
    assert mage.record == Path("/repo/.mage/index/index.json")


def test_work_and_run_work_layouts_expose_global_work_paths() -> None:
    work = WorkLayout(Path("/home/u/.mage/work"), "r1")
    run_work = work.run("run-9")

    assert work.root == Path("/home/u/.mage/work/r1")
    assert isinstance(run_work, RunWorkLayout)
    assert run_work.root == Path("/home/u/.mage/work/r1/run-9")
    assert run_work.index == Path("/home/u/.mage/work/r1/run-9/index")
    assert run_work.memory == Path("/home/u/.mage/work/r1/run-9/memory")
    assert run_work.turns == Path("/home/u/.mage/work/r1/run-9/turns")
    assert run_work.objections == Path("/home/u/.mage/work/r1/run-9/objections.json")


def test_ensure_mage_gitignore_creates_once_and_never_overwrites(tmp_path: Path) -> None:
    mage_dir = tmp_path / ".mage"
    mage_dir.mkdir()

    ensure_mage_gitignore(mage_dir)

    gitignore = mage_dir / ".gitignore"
    assert gitignore.read_text(encoding="utf-8").splitlines() == [
        "index/",
        "history.sqlite3",
        "history.sqlite3-journal",
        ".lock",
        ".publishing/",
        ".model.old/",
    ]

    gitignore.write_text("# user customized\nindex/\n", encoding="utf-8")
    ensure_mage_gitignore(mage_dir)

    assert gitignore.read_text(encoding="utf-8") == "# user customized\nindex/\n"
