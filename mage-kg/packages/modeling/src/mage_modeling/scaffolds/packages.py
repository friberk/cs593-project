"""The step files' packages, created by code before the turn: the file of a part's verification
cases and the requirements file each start from the one package the layout rules expect."""

from mage_core.sysml import AddPackage, ModelEdit

from mage_modeling.recipe import ScaffoldInput


def verification_package(given: ScaffoldInput) -> tuple[ModelEdit, ...]:
    """`<System>/<Part>Verification.sysml` with `package <Part>Verification` (at the root,
    `<System>Verification.sysml`), when the part owns a test file and the checkout lacks it."""
    if not given.own_tests:
        return ()
    system = given.part.path.split("/", 1)[0]
    name = given.part.path.rsplit("/", 1)[-1]
    return _package(given, f"{system}/{name}Verification.sysml", f"{name}Verification")


def requirements_package(given: ScaffoldInput) -> tuple[ModelEdit, ...]:
    """`<System>/Requirements.sysml` with `package <System>Requirements`, when the checkout lacks
    the file."""
    system = given.part.path.split("/", 1)[0]
    return _package(given, f"{system}/Requirements.sysml", f"{system}Requirements")


def _package(given: ScaffoldInput, path: str, name: str) -> tuple[ModelEdit, ...]:
    if any(document.path == path for document in given.documents):
        return ()
    return (AddPackage(path, name),)
