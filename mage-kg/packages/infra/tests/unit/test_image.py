"""The bytes of a whole checkout (`mage_infra.agents.image`): taken with every file, the `.git`
pointer included; put back, wholly or only where a predicate says; written into an empty folder;
saved under the run's folder and loaded again."""

from pathlib import Path

import pytest
from mage_infra.agents import image


def a_checkout(root: Path) -> Path:
    checkout = root / "checkout"
    (checkout / "Shop").mkdir(parents=True)
    (checkout / "Shop.sysml").write_text("part def Shop;\n")
    (checkout / "Shop" / "Till.sysml").write_text("part def Till;\n")
    (checkout / "Mage.sysml").write_text("library package Mage;\n")
    (checkout / ".git").write_text("gitdir: /store/.git/worktrees/shop\n")
    return checkout


def test_an_image_holds_every_file_the_git_pointer_included(tmp_path: Path) -> None:
    taken = image.take(a_checkout(tmp_path))

    assert dict(taken) == {
        ".git": b"gitdir: /store/.git/worktrees/shop\n",
        "Mage.sysml": b"library package Mage;\n",
        "Shop.sysml": b"part def Shop;\n",
        "Shop/Till.sysml": b"part def Till;\n",
    }


def test_put_back_rewrites_what_changed_restores_what_was_removed_and_names_them(
    tmp_path: Path,
) -> None:
    checkout = a_checkout(tmp_path)
    before = image.take(checkout)
    (checkout / "Shop.sysml").write_text("part def Shop { part till; }\n")
    (checkout / "Shop" / "Till.sysml").unlink()
    (checkout / "Shop" / "Door.sysml").write_text("part def Door;\n")

    touched = image.put_back(checkout, before)

    assert touched == ("Shop.sysml", "Shop/Door.sysml", "Shop/Till.sysml")
    assert image.take(checkout) == before


def test_put_back_of_an_unchanged_checkout_touches_nothing(tmp_path: Path) -> None:
    checkout = a_checkout(tmp_path)

    assert image.put_back(checkout, image.take(checkout)) == ()


def test_a_file_added_outside_the_patterns_is_removed(tmp_path: Path) -> None:
    checkout = a_checkout(tmp_path)
    before = image.take(checkout)
    (checkout / "Shop" / "Door.sysml").write_text("part def Door;\n")  # inside the patterns
    (checkout / "Notes").mkdir()
    (checkout / "Notes" / "todo.txt").write_text("outside\n")

    touched = image.put_back(checkout, before, only=lambda path: not path.startswith("Shop"))

    assert touched == ("Notes/todo.txt",)
    assert not (checkout / "Notes").exists()  # the folder it emptied goes too
    assert (checkout / "Shop" / "Door.sysml").read_text() == "part def Door;\n"


def test_put_back_leaves_alone_what_only_does_not_name(tmp_path: Path) -> None:
    checkout = a_checkout(tmp_path)
    before = image.take(checkout)
    (checkout / "Shop.sysml").write_text("changed\n")
    (checkout / ".git").write_text("gitdir: elsewhere\n")

    touched = image.put_back(checkout, before, only=lambda path: path == ".git")

    assert touched == (".git",)
    assert (checkout / "Shop.sysml").read_text() == "changed\n"
    assert (checkout / ".git").read_bytes() == before[".git"]


def test_put_back_writes_nothing_through_a_link(tmp_path: Path) -> None:
    checkout = a_checkout(tmp_path)
    before = image.take(checkout)
    outside = tmp_path / "outside"
    outside.mkdir()
    for file in (checkout / "Shop").iterdir():
        file.unlink()
    (checkout / "Shop").rmdir()
    (checkout / "Shop").symlink_to(outside, target_is_directory=True)
    (checkout / "Mage.sysml").unlink()
    (checkout / "Mage.sysml").symlink_to(outside / "Mage.sysml")

    image.put_back(checkout, before)

    assert list(outside.iterdir()) == []
    assert not (checkout / "Shop").is_symlink()
    assert not (checkout / "Mage.sysml").is_symlink()
    assert image.take(checkout) == before


def test_a_link_is_no_file_of_an_image(tmp_path: Path) -> None:
    checkout = a_checkout(tmp_path)
    (tmp_path / "secret.txt").write_text("not the checkout's\n")
    (checkout / "Shop" / "Secret.sysml").symlink_to(tmp_path / "secret.txt")

    assert "Shop/Secret.sysml" not in image.take(checkout)


def test_an_image_is_written_as_files_into_an_empty_folder(tmp_path: Path) -> None:
    taken = image.take(a_checkout(tmp_path))

    image.write(tmp_path / "copy", taken)

    assert image.take(tmp_path / "copy") == taken


def test_an_image_is_never_written_over_files_already_there(tmp_path: Path) -> None:
    taken = image.take(a_checkout(tmp_path))
    (tmp_path / "copy").mkdir()
    (tmp_path / "copy" / "left.txt").write_text("left over\n")

    with pytest.raises(FileExistsError):
        image.write(tmp_path / "copy", taken)


def test_an_image_saved_and_loaded_is_the_same_bytes(tmp_path: Path) -> None:
    taken = image.take(a_checkout(tmp_path))
    folder = tmp_path / "run" / "images" / "piece"

    image.save(folder, taken)

    assert image.load(folder) == taken


def test_a_second_save_replaces_the_first_whole(tmp_path: Path) -> None:
    folder = tmp_path / "run" / "images" / "piece"
    image.save(folder, {"Shop.sysml": b"first\n", "Old.sysml": b"gone\n"})

    image.save(folder, {"Shop.sysml": b"second\n"})

    assert image.load(folder) == {"Shop.sysml": b"second\n"}


def test_nothing_saved_loads_as_none(tmp_path: Path) -> None:
    assert image.load(tmp_path / "run" / "images" / "piece") is None


@pytest.mark.parametrize("message_id", [".", "..", "a/b", "", "behavior/Shop/behavior.after.0"])
def test_any_message_id_is_one_path_segment(message_id: str) -> None:
    segment = image.segment(message_id)

    assert segment not in {"", ".", ".."}
    assert "/" not in segment
    assert "\\" not in segment
    assert not segment.startswith(".")


def test_different_message_ids_are_different_segments() -> None:
    ids = [".", "..", "...", ".a", "%2Ea", "a/b", "a%2Fb", "", "%"]

    assert len({image.segment(message_id) for message_id in ids}) == len(ids)
