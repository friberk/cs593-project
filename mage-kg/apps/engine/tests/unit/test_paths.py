from pathlib import Path

import pytest
from mage_engine.runtime.paths import EnginePaths, Profile, checkout_key, repo_root


@pytest.mark.parametrize(
    ("root", "key"),
    [
        ("/Users/alice/mage-toolkit", "7459d49f"),
        ("/Users/alice/My Projects/mage toolkit", "89b7eac0"),
    ],
)
def test_checkout_key_matches_the_shared_vectors(root: str, key: str) -> None:
    assert checkout_key(Path(root)) == key


def test_prod_uses_dot_mage_in_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))

    paths = EnginePaths.resolve("prod", Path("/Users/alice/mage-toolkit"), None)

    assert paths.data_dir == tmp_path / ".mage"


@pytest.mark.parametrize("profile", ["dev", "e2e"])
def test_dev_and_e2e_are_keyed_by_checkout_under_home_mage(
    profile: Profile, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    root = Path("/Users/alice/mage-toolkit")

    paths = EnginePaths.resolve(profile, root, None)

    assert paths.data_dir == tmp_path / ".mage" / profile / "7459d49f"


def test_xdg_data_home_is_ignored_without_an_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))

    prod_paths = EnginePaths.resolve("prod", None, None)
    dev_paths = EnginePaths.resolve("dev", Path("/Users/alice/mage-toolkit"), None)

    assert prod_paths.data_dir == tmp_path / ".mage"
    assert dev_paths.data_dir == tmp_path / ".mage" / "dev" / "7459d49f"


def test_dev_without_a_checkout_needs_a_data_dir() -> None:
    with pytest.raises(ValueError, match="--data-dir"):
        EnginePaths.resolve("dev", None, None)


def test_data_dir_override_wins(tmp_path: Path) -> None:
    override = tmp_path / "custom %x"

    paths = EnginePaths.resolve("dev", Path("/Users/alice/mage-toolkit"), override)

    assert paths == EnginePaths(
        data_dir=override,
        lock=override / "engine.lock",
        discovery=override / "engine.json",
        database=override / "mage.sqlite3",
        backups=override / "backups",
        log_file=override / "logs" / "engine.log",
        dbos_database=override / "dbos.sqlite3",
        work=override / "work",
    )


def test_the_dbos_database_and_work_live_in_the_data_folder_without_repositories(
    tmp_path: Path,
) -> None:
    paths = EnginePaths.resolve("prod", None, tmp_path / "data")

    assert paths.dbos_database == tmp_path / "data" / "dbos.sqlite3"
    assert paths.work == tmp_path / "data" / "work"
    assert not hasattr(paths, "repositories")
    assert not hasattr(EnginePaths, "repositories")


def test_own_folders_are_the_data_and_log_folders(tmp_path: Path) -> None:
    paths = EnginePaths.resolve("prod", None, tmp_path / "data")

    assert paths.own_folders == (tmp_path / "data", tmp_path / "data" / "logs")


def test_relative_data_dir_is_made_absolute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    paths = EnginePaths.resolve("prod", None, Path("my data"))

    assert paths.data_dir == tmp_path / "my data"


def test_resolving_paths_creates_nothing(tmp_path: Path) -> None:
    EnginePaths.resolve("prod", None, tmp_path / "data")

    assert not (tmp_path / "data").exists()


def test_repo_root_is_this_checkout() -> None:
    assert repo_root() == Path(__file__).resolve().parents[4]
