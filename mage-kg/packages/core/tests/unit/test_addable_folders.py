"""Which folders may be added as repositories: anything but the filesystem root, MAGE's own folders
and folders inside them (ruling R1). Paths are canonical and compared part by part."""

import pytest
from mage_core.repositories import FolderNotAllowed, check_addable

OWN_FOLDERS = ("/data/mage", "/data/mage/logs")


def test_the_filesystem_root_is_not_allowed() -> None:
    with pytest.raises(FolderNotAllowed) as raised:
        check_addable("/", OWN_FOLDERS)

    assert (raised.value.path, raised.value.reason) == ("/", "filesystem-root")


def test_an_own_folder_is_not_allowed() -> None:
    with pytest.raises(FolderNotAllowed) as raised:
        check_addable("/data/mage", OWN_FOLDERS)

    assert (raised.value.path, raised.value.reason) == ("/data/mage", "own-folder")


@pytest.mark.parametrize("path", ["/data/mage/projects", "/data/mage/logs", "/data/mage/logs/old"])
def test_a_folder_inside_an_own_folder_is_not_allowed(path: str) -> None:
    # The log folder is an own folder too, but inside the data folder: "inside" is checked first.
    with pytest.raises(FolderNotAllowed) as raised:
        check_addable(path, OWN_FOLDERS)

    assert (raised.value.path, raised.value.reason) == (path, "inside-own-folder")


def test_a_folder_holding_an_own_folder_is_allowed() -> None:
    check_addable("/data", OWN_FOLDERS)  # the watcher leaves the own folders out


def test_a_sibling_sharing_a_prefix_is_allowed() -> None:
    check_addable("/data/mage-old", OWN_FOLDERS)


def test_any_other_folder_is_allowed() -> None:
    check_addable("/work/alpha", OWN_FOLDERS)


@pytest.mark.parametrize(
    ("path", "own_folders"),
    [
        ("/home/user", ("/home/user/.mage", "/home/user/.mage/logs")),
        ("/home/user", ("/home/user/.mage/dev/checkout123",)),
        ("/home/user/.mage", ("/home/user/.mage",)),
        ("/home/user/.mage/sub", ("/home/user/.mage",)),
    ],
    ids=[
        "mage-equals-own-folder",
        "mage-contains-own-folder",
        "folder-equals-own-folder",
        "mage-inside-own-folder",
    ],
)
def test_a_folder_whose_mage_dir_collides_with_own_folders_is_not_allowed(
    path: str, own_folders: tuple[str, ...]
) -> None:
    with pytest.raises(FolderNotAllowed) as raised:
        check_addable(path, own_folders)

    assert raised.value.path == path


def test_home_folder_is_not_allowed_when_data_dir_is_dot_mage() -> None:
    with pytest.raises(FolderNotAllowed) as raised:
        check_addable("/home/user", ("/home/user/.mage", "/home/user/.mage/logs"))

    assert (raised.value.path, raised.value.reason) == ("/home/user", "own-folder")


def test_a_sibling_whose_name_starts_with_mage_does_not_collide_with_dot_mage() -> None:
    check_addable("/home/user", ("/home/user/.mage-backup",))
