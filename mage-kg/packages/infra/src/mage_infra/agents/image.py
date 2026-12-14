"""The bytes of a whole checkout (an `Image`): every regular file, by its path in the checkout,
the `.git` pointer included. A piece of work takes one before its session, and one at each
submission, and puts the checkout back to one when the files must be as an image says.

A link is no file of an image: `take` never follows one, and `put_back` removes one where it
stands and never writes through one, so no byte is read or written outside the checkout."""

import os
import shutil
from collections.abc import Callable, Mapping
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from mage_core.agents import TurnRequest

Image = Mapping[str, bytes]
"""The checkout's files, by their path in it (POSIX, relative: `Shop/Till.sysml`), to bytes."""

IMAGES = "images"  # under the run's folder: each piece of work's saved images
_SAVING = ".saving"  # the suffix of the folder a save writes before it takes the folder's place


def segment(message_id: str) -> str:
    """`message_id` as one path segment: percent-quoted (`/` among the rest), with a leading `.`
    quoted too, so that no id names `.`, `..` or a dotted folder; the empty id is `%`, which
    quoting never gives. Different ids give different segments."""
    quoted = quote(message_id, safe="")
    if quoted.startswith("."):
        return "%2E" + quoted[1:]
    return quoted or "%"


def saved_in(request: TurnRequest) -> Path:
    """The folder a piece of work's images are saved in, under its run's folder and named from its
    message id (`segment`); each phase's receipt is `receipt.<phase>` in it."""
    return request.run_dir / IMAGES / segment(request.message_id)


def take(checkout: Path) -> Image:
    """Every regular file of `checkout`, the `.git` pointer included; no link, and nothing under
    a linked folder."""
    found: dict[str, bytes] = {}
    for path, kind in _entries(checkout).items():
        if kind == "file":
            found[path] = (checkout / path).read_bytes()
    return found


def put_back(
    checkout: Path, image: Image, *, only: Callable[[str], bool] | None = None
) -> tuple[str, ...]:
    """Makes `checkout` what `image` says, where `only` names the path (everywhere without it):
    removes what was added (a file, a link), restores what was removed, and rewrites what
    changed. A folder it empties goes too. Returns the paths it touched, sorted."""
    named = only or _everywhere
    touched: set[str] = set()
    for path, kind in sorted(_entries(checkout).items(), reverse=True):
        if named(path) and (path not in image or kind != "file"):
            _remove(checkout, path)
            touched.add(path)
    for path, data in image.items():
        if not named(path):
            continue
        target = checkout / path
        if target.is_file() and not target.is_symlink() and target.read_bytes() == data:
            continue
        _make_room(checkout, path)
        target.write_bytes(data)
        touched.add(path)
    return tuple(sorted(touched))


def write(folder: Path, image: Image) -> None:
    """`image` as files in `folder`, which must hold nothing yet (it is made when absent)."""
    if folder.exists() and any(folder.iterdir()):
        raise FileExistsError(
            f"{folder} holds files already: an image is written only into an empty folder"
        )
    folder.mkdir(parents=True, exist_ok=True)
    for path, data in image.items():
        target = folder / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def save(folder: Path, image: Image) -> None:
    """`image` kept in `folder` (under the run's folder), for a piece of work entered again: written
    whole beside it first, then put in its place, so that `load` never reads half of one. An image
    saved there before is replaced whole."""
    saving = folder.with_name(folder.name + _SAVING)
    shutil.rmtree(saving, ignore_errors=True)  # left by a save that was cut off
    write(saving, image)
    shutil.rmtree(folder, ignore_errors=True)
    saving.rename(folder)


def load(folder: Path) -> Image | None:
    """The image `save` kept in `folder`; None when none was kept."""
    return take(folder) if folder.is_dir() else None


def _entries(root: Path) -> dict[str, str]:
    """Each file and link under `root`, by its path: `file` for a regular file, `other` for a link
    or anything else that is not a folder; links are never followed."""
    found: dict[str, str] = {}
    for folder, folders, files in os.walk(root):
        here = Path(folder)
        for name in folders:
            if (here / name).is_symlink():
                found[_relative(root, here / name)] = "other"
        for name in files:
            entry = here / name
            regular = entry.is_file() and not entry.is_symlink()
            found[_relative(root, entry)] = "file" if regular else "other"
    return found


def _everywhere(_path: str) -> bool:
    return True


def _relative(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _remove(checkout: Path, path: str) -> None:
    """Removes the file or link at `path`, then each folder above it that it left empty."""
    (checkout / path).unlink(missing_ok=True)
    for parent in PurePosixPath(path).parents:
        folder = checkout / parent
        if folder == checkout or folder.is_symlink() or any(folder.iterdir()):
            break
        folder.rmdir()


def _make_room(checkout: Path, path: str) -> None:
    """Every folder above `path` a real folder of `checkout` (a link or a file in the way is
    removed), and nothing but a regular file at `path` itself."""
    folder = checkout
    for part in PurePosixPath(path).parts[:-1]:
        folder = folder / part
        if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
            folder.unlink()
        folder.mkdir(exist_ok=True)
    target = checkout / path
    if target.is_symlink():
        target.unlink()
    elif target.is_dir():
        shutil.rmtree(target)
