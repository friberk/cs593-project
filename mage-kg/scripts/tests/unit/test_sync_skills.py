"""Unit tests for `scripts/sync_skills.py`."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "sync_skills.py"


def _load_sync_module() -> Any:
    spec = importlib.util.spec_from_file_location("sync_skills", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _fake_stages(_root: Path) -> dict[Path, bytes]:
    return {
        Path("behavior-task.md"): b"# Behavior task\n",
        Path("system-intro.md"): b"# System intro\n",
    }


def _seed_fake_repo(root: Path) -> None:
    mage_dir = root / "skills" / "mage"
    mage_dir.mkdir(parents=True)
    (mage_dir / "SKILL.md").write_text("---\nname: mage\n---\n", encoding="utf-8")

    modeling_dir = root / "skills" / "mage-modeling"
    modeling_dir.mkdir(parents=True)
    (modeling_dir / "SKILL.md").write_text("---\nname: mage-modeling\n---\n", encoding="utf-8")
    (modeling_dir / "LEARNED.md").write_text("# Learned\n", encoding="utf-8")

    (root / "skills" / "VENDORED.md").write_text("# Vendored\n", encoding="utf-8")


def test_clean_sync_creates_exact_byte_for_byte_mirror_and_prints_sizes(
    tmp_path: Path, capsys: Any
) -> None:
    _seed_fake_repo(tmp_path)
    sync_mod = _load_sync_module()

    sync_mod.sync_all(tmp_path, stage_sources=_fake_stages)
    out = capsys.readouterr().out

    assert "mage:" in out
    assert "mage-modeling:" in out
    assert "total:" in out

    stages_target = tmp_path / "skills" / "mage-modeling" / "references" / "stages"
    assert sorted(p.name for p in stages_target.iterdir()) == [
        "behavior-task.md",
        "system-intro.md",
    ]
    assert (stages_target / "system-intro.md").read_bytes() == b"# System intro\n"

    skills_data = tmp_path / "packages" / "infra" / "src" / "mage_infra" / "skills_data"
    assert (skills_data / "mage" / "SKILL.md").read_bytes() == b"---\nname: mage\n---\n"
    assert (skills_data / "mage-modeling" / "LEARNED.md").read_bytes() == b"# Learned\n"
    assert (
        skills_data / "mage-modeling" / "references" / "stages" / "behavior-task.md"
    ).read_bytes() == b"# Behavior task\n"
    assert (skills_data / "VENDORED.md").read_bytes() == b"# Vendored\n"

    plugin_skills = tmp_path / "plugin" / "skills"
    assert (plugin_skills / "mage" / "SKILL.md").read_bytes() == b"---\nname: mage\n---\n"
    assert (plugin_skills / "mage-modeling" / "LEARNED.md").read_bytes() == b"# Learned\n"
    assert (
        plugin_skills / "mage-modeling" / "references" / "stages" / "behavior-task.md"
    ).read_bytes() == b"# Behavior task\n"
    assert (plugin_skills / "VENDORED.md").read_bytes() == b"# Vendored\n"


def test_check_passes_when_synced(tmp_path: Path) -> None:
    _seed_fake_repo(tmp_path)
    sync_mod = _load_sync_module()
    sync_mod.sync_all(tmp_path, stage_sources=_fake_stages)

    assert sync_mod.check_sync(tmp_path, stage_sources=_fake_stages) == []


def test_check_fails_on_skills_data_content_drift(tmp_path: Path) -> None:
    _seed_fake_repo(tmp_path)
    sync_mod = _load_sync_module()
    sync_mod.sync_all(tmp_path, stage_sources=_fake_stages)

    drifted = (
        tmp_path / "packages" / "infra" / "src" / "mage_infra" / "skills_data" / "mage" / "SKILL.md"
    )
    drifted.write_text("drifted\n", encoding="utf-8")

    problems = sync_mod.check_sync(tmp_path, stage_sources=_fake_stages)

    assert any("mage/SKILL.md" in problem for problem in problems)


def test_check_fails_on_plugin_skills_content_drift(tmp_path: Path) -> None:
    _seed_fake_repo(tmp_path)
    sync_mod = _load_sync_module()
    sync_mod.sync_all(tmp_path, stage_sources=_fake_stages)

    drifted = tmp_path / "plugin" / "skills" / "mage" / "SKILL.md"
    drifted.write_text("drifted\n", encoding="utf-8")

    problems = sync_mod.check_sync(tmp_path, stage_sources=_fake_stages)

    assert any("plugin_skills" in problem and "mage/SKILL.md" in problem for problem in problems)


def test_check_fails_on_stage_text_content_drift(tmp_path: Path) -> None:
    _seed_fake_repo(tmp_path)
    sync_mod = _load_sync_module()
    sync_mod.sync_all(tmp_path, stage_sources=_fake_stages)

    stage_target = (
        tmp_path / "skills" / "mage-modeling" / "references" / "stages" / "system-intro.md"
    )
    stage_target.write_text("drifted stage\n", encoding="utf-8")

    problems = sync_mod.check_sync(tmp_path, stage_sources=_fake_stages)

    assert any("system-intro.md" in problem for problem in problems)


def test_check_fails_on_missing_file(tmp_path: Path) -> None:
    _seed_fake_repo(tmp_path)
    sync_mod = _load_sync_module()
    sync_mod.sync_all(tmp_path, stage_sources=_fake_stages)

    missing_pkg = (
        tmp_path
        / "packages"
        / "infra"
        / "src"
        / "mage_infra"
        / "skills_data"
        / "mage-modeling"
        / "LEARNED.md"
    )
    missing_pkg.unlink()
    missing_plugin = tmp_path / "plugin" / "skills" / "mage" / "SKILL.md"
    missing_plugin.unlink()

    problems = sync_mod.check_sync(tmp_path, stage_sources=_fake_stages)

    joined = "\n".join(problems)
    assert "LEARNED.md" in joined
    assert "plugin_skills: missing mage/SKILL.md" in joined


def test_check_fails_on_extra_stale_file(tmp_path: Path) -> None:
    _seed_fake_repo(tmp_path)
    sync_mod = _load_sync_module()
    sync_mod.sync_all(tmp_path, stage_sources=_fake_stages)

    stale_stage = tmp_path / "skills" / "mage-modeling" / "references" / "stages" / "old-stage.md"
    stale_stage.write_text("stale\n", encoding="utf-8")
    stale_pkg = (
        tmp_path
        / "packages"
        / "infra"
        / "src"
        / "mage_infra"
        / "skills_data"
        / "obsolete"
        / "SKILL.md"
    )
    stale_pkg.parent.mkdir(parents=True)
    stale_pkg.write_text("stale\n", encoding="utf-8")
    stale_plugin = tmp_path / "plugin" / "skills" / "obsolete_plugin" / "SKILL.md"
    stale_plugin.parent.mkdir(parents=True)
    stale_plugin.write_text("stale\n", encoding="utf-8")

    problems = sync_mod.check_sync(tmp_path, stage_sources=_fake_stages)

    joined = "\n".join(problems)
    assert "old-stage.md" in joined
    assert "obsolete/SKILL.md" in joined
    assert "obsolete_plugin/SKILL.md" in joined


def test_resync_removes_stale_files_and_restores_byte_parity(tmp_path: Path) -> None:
    _seed_fake_repo(tmp_path)
    sync_mod = _load_sync_module()
    sync_mod.sync_all(tmp_path, stage_sources=_fake_stages)

    stale_stage = tmp_path / "skills" / "mage-modeling" / "references" / "stages" / "old-stage.md"
    stale_stage.write_text("stale\n", encoding="utf-8")
    skills_data = tmp_path / "packages" / "infra" / "src" / "mage_infra" / "skills_data"
    stale_pkg = skills_data / "obsolete" / "SKILL.md"
    stale_pkg.parent.mkdir(parents=True)
    stale_pkg.write_text("stale\n", encoding="utf-8")
    (skills_data / "mage" / "SKILL.md").write_text("corrupted\n", encoding="utf-8")
    plugin_skills = tmp_path / "plugin" / "skills"
    stale_plugin = plugin_skills / "obsolete" / "SKILL.md"
    stale_plugin.parent.mkdir(parents=True)
    stale_plugin.write_text("stale\n", encoding="utf-8")
    (plugin_skills / "mage" / "SKILL.md").write_text("corrupted\n", encoding="utf-8")

    sync_mod.sync_all(tmp_path, stage_sources=_fake_stages)

    assert not stale_stage.exists()
    assert not stale_pkg.exists()
    assert not stale_pkg.parent.exists()
    assert not stale_plugin.exists()
    assert not stale_plugin.parent.exists()
    assert sync_mod.check_sync(tmp_path, stage_sources=_fake_stages) == []


def test_stage_sources_refuses_mismatched_root(tmp_path: Path) -> None:
    sync_mod = _load_sync_module()

    with pytest.raises(RuntimeError, match="--root"):
        sync_mod._stage_sources(tmp_path)


def test_sync_and_check_refuse_symlinked_ancestor_under_root(tmp_path: Path) -> None:
    external_stages = tmp_path / "outside_stages"
    external_stages.mkdir()
    (external_stages / "keep.txt").write_text("keep", encoding="utf-8")
    repo_a = tmp_path / "repo_a"
    _seed_fake_repo(repo_a)
    refs_dir = repo_a / "skills" / "mage-modeling" / "references"
    refs_dir.symlink_to(external_stages, target_is_directory=True)

    sync_mod = _load_sync_module()
    with pytest.raises(ValueError, match="symlink"):
        sync_mod.sync_all(repo_a, stage_sources=_fake_stages)
    with pytest.raises(ValueError, match="symlink"):
        sync_mod.check_sync(repo_a, stage_sources=_fake_stages)
    assert (external_stages / "keep.txt").read_text(encoding="utf-8") == "keep"

    external_pkg = tmp_path / "outside_pkg"
    external_pkg.mkdir()
    (external_pkg / "extra.md").write_text("keep2", encoding="utf-8")
    repo_b = tmp_path / "repo_b"
    _seed_fake_repo(repo_b)
    infra_pkg = repo_b / "packages" / "infra" / "src" / "mage_infra"
    infra_pkg.parent.mkdir(parents=True)
    infra_pkg.symlink_to(external_pkg, target_is_directory=True)

    with pytest.raises(ValueError, match="symlink"):
        sync_mod.sync_all(repo_b, stage_sources=_fake_stages)
    with pytest.raises(ValueError, match="symlink"):
        sync_mod.check_sync(repo_b, stage_sources=_fake_stages)
    assert (external_pkg / "extra.md").read_text(encoding="utf-8") == "keep2"

    external_plugin = tmp_path / "outside_plugin"
    external_plugin.mkdir()
    (external_plugin / "extra.md").write_text("keep3", encoding="utf-8")
    repo_c = tmp_path / "repo_c"
    _seed_fake_repo(repo_c)
    (repo_c / "plugin").symlink_to(external_plugin, target_is_directory=True)

    with pytest.raises(ValueError, match="symlink"):
        sync_mod.sync_all(repo_c, stage_sources=_fake_stages)
    with pytest.raises(ValueError, match="symlink"):
        sync_mod.check_sync(repo_c, stage_sources=_fake_stages)
    assert (external_plugin / "extra.md").read_text(encoding="utf-8") == "keep3"


def test_real_checkout_is_in_sync() -> None:
    sync_mod = _load_sync_module()

    assert sync_mod.check_sync(REPO_ROOT) == []
