"""Where a part's specification files lie in the model. No IO.

A part definition's files lie in the folder named after the model file that declares it, the
folder its pieces' model files go in: `Bookshop/Billing.sysml` gives `Bookshop/Billing/`, and the
system's `Bookshop.sysml` gives `Bookshop/`. So a piece modelled in place (`Payments::Checkout`,
declared in `Bookshop/Payments.sysml`) lies with the part whose turn writes it, a piece with a
file of its own (`Bookshop/Payments/Gateway.sysml`) one folder deeper, and no part's folder holds
a sibling's files: one pattern, `<folder>/*Fill.tla`, is a turn's own Fill files and no other
agent's.
"""

from collections.abc import Iterable
from pathlib import PurePosixPath
from posixpath import join

from mage_core.specs import SpecFile

FILL = "Fill.tla"  # the end of the one kind of specification file an agent writes
_MODEL_SUFFIX = ".sysml"


def spec_folder(document: str) -> str:
    """The folder of the specification files of the definitions `document` declares."""
    return document.removesuffix(_MODEL_SUFFIX)


def fill_path(document: str, module: str) -> str:
    """The agent's file of the module `module`, for a definition `document` declares."""
    return join(spec_folder(document), f"{module}{FILL}")


def own_files(module: str, fill: str, files: Iterable[SpecFile]) -> tuple[SpecFile, ...]:
    """The files of the part whose module is `module` and whose Fill is at `fill`, by path: in the
    Fill's folder (a file of another folder is another part's, whatever its name), `<N>.tla`,
    `<N>State.tla`, `<N>System.tla`, `<N>Fill.tla`, `<N>.cfg` and each `<N>_<label>.cfg`. The one
    reading of which files are a part's: the checks' of the checkout's files and of what code
    generates (`holds.element_problems`) alike."""
    folder = PurePosixPath(fill).parent
    modules = {f"{module}{suffix}.tla" for suffix in ("", "State", "System", "Fill")}
    return tuple(
        sorted(
            (
                f
                for f in files
                if PurePosixPath(f.path).parent == folder
                and (
                    (name := PurePosixPath(f.path).name) in modules
                    or name == f"{module}.cfg"
                    or (name.startswith(f"{module}_") and name.endswith(".cfg"))
                )
            ),
            key=lambda f: f.path,
        )
    )
