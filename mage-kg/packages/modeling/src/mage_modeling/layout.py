"""Where a model's packages and files lie: the package each file holds, the definition a part's file
holds, what a verification file and the requirements file may hold, and a stub package that stands
in for the context's. Pure: the facts in, problems out.

Only `.sysml` files are judged. The other files of a model (a specification's `.tla`, `.cfg` and
`.trace.json`) are no part of its SysML and `model_files` leaves them out; a path of that kind is
skipped here too.
"""

from collections.abc import Iterable

from mage_core.sysml import ElementKind, ModelElement, ModelFacts

from mage_modeling.cases import belongs_in, is_step_file, is_verification_file, system_of
from mage_modeling.library import MAGE_FILE
from mage_modeling.problems import Problem

_SUFFIX = ".sysml"
_REQUIREMENTS = "Requirements"
_VIEWS = "Views"
_SPECIFICATIONS = "Specifications"
_VERIFICATION_KINDS: frozenset[ElementKind] = frozenset({"verification def", "other"})
_REQUIREMENTS_KINDS: frozenset[ElementKind] = frozenset(
    {"requirement def", "requirement", "use case def", "other"}
)
# `other` is never refused: a named `satisfy` is one, and an invented kind is OpenSysML's. A
# concern is refused by `kind-not-allowed` in every pass, so no file or package makes room for one.


def layout_problems(
    facts: ModelFacts, model_files: frozenset[str], part: str | None
) -> list[Problem]:
    """`package-misnamed`, `member-misplaced` and `library-misplaced` over every model file, and,
    when `part` is None (the whole model), `definition-missing`: a part's file with no definition
    of the part, and a main part of the system declared outside its own file. At a part's own
    checks `_missing` reports a part whose definition is absent, so this leaves it to it. Nothing
    is judged while the model's one system file cannot be told (`file-misplaced` reports that)."""
    system = system_of(model_files)
    if system is None:
        return []
    files = sorted(f for f in model_files if f != MAGE_FILE and f.endswith(_SUFFIX))
    found: list[Problem] = []
    for file in files:
        packages = _packages_of(file, system)
        found += _package_misnamed(facts, file, packages)
        found += _members_misplaced(facts, file, system)
    context = _context_packages(facts, system)
    for file in files:
        if _is_part_file(file, system):
            found += _stubs(facts, file, context, system)
            if part is None:
                found += _definition_missing(facts, file)
    if part is None:
        found += _main_parts(facts, system)
    return found


def _packages_of(file: str, system: str) -> frozenset[str]:
    """The top-level packages a file may hold, by its name."""
    if file == f"{system}{_SUFFIX}":
        return frozenset({system, f"{system}Context"})
    if file == f"{system}/{_REQUIREMENTS}{_SUFFIX}":
        return frozenset({f"{system}{_REQUIREMENTS}"})
    if file == f"{system}/{_VIEWS}{_SUFFIX}":
        return frozenset({f"{system}{_VIEWS}"})
    if file == f"{system}/{_SPECIFICATIONS}{_SUFFIX}":
        return frozenset({f"{system}{_SPECIFICATIONS}"})
    return frozenset({_stem(file)})  # `<X>Verification.sysml` and a part's `<N>.sysml`


def _stem(file: str) -> str:
    return file.removesuffix(_SUFFIX).rsplit("/", 1)[-1]


def _is_part_file(file: str, system: str) -> bool:
    """A part's own file: neither the system's file at the top nor one of the step files
    (`cases.is_step_file` is the one list of those)."""
    return file != f"{system}{_SUFFIX}" and not is_step_file(file, system)


def _of(facts: ModelFacts, file: str) -> Iterable[ModelElement]:
    return (e for e in facts.elements if e.document == file)


def _top_level(qualified_name: str) -> bool:
    return "::" not in qualified_name


def _package_misnamed(facts: ModelFacts, file: str, allowed: frozenset[str]) -> list[Problem]:
    expected = " and ".join(f"`{name}`" for name in sorted(allowed))
    return [
        Problem(
            "package-misnamed",
            e.qualified_name,
            f"{file} holds the package {e.qualified_name}, and the packages of that file are "
            f"{expected}: rename the package, or move its elements to the file that is named for "
            "it.",
        )
        for e in _of(facts, file)
        if e.kind == "package" and _top_level(e.qualified_name) and e.qualified_name not in allowed
    ]


def _members_misplaced(facts: ModelFacts, file: str, system: str) -> list[Problem]:
    """A direct member of a verification file's package that is no verification definition, or of
    the requirements package that is no requirement definition, requirement or use case
    definition; and a definition declared inside a member of either (an action definition in a
    use case or a verification case), which no other rule places. A nested definition that
    `element-misplaced` already sends to another file is left to that rule."""
    if is_verification_file(file, system):
        package, allowed, held = _stem(file), _VERIFICATION_KINDS, "verification definitions"
    elif file == f"{system}/{_REQUIREMENTS}{_SUFFIX}":
        package, allowed = f"{system}{_REQUIREMENTS}", _REQUIREMENTS_KINDS
        held = "requirement definitions, requirements and use case definitions"
    else:
        return []
    prefix = f"{package}::"
    found = [
        Problem(
            "member-misplaced",
            e.qualified_name,
            f"The {e.kind} {e.qualified_name} is a member of {package}, which holds only {held}: "
            "move it to the package of the part it belongs to.",
        )
        for e in _of(facts, file)
        if e.qualified_name.startswith(prefix)
        and "::" not in e.qualified_name.removeprefix(prefix)
        and e.kind not in allowed
    ]
    found.extend(
        Problem(
            "member-misplaced",
            e.qualified_name,
            f"The {e.kind} {e.qualified_name} is declared inside another member of {package}, "
            "which holds usages and no definitions: declare it in the package of the part it "
            "belongs to, and name it from here.",
        )
        for e in _of(facts, file)
        if e.qualified_name.startswith(prefix)
        and "::" in e.qualified_name.removeprefix(prefix)
        and e.kind.endswith(" def")
        and belongs_in(e.kind, file, system) is None
    )
    return found


def _definition_missing(facts: ModelFacts, file: str) -> list[Problem]:
    name = _stem(file)
    definition = f"{name}::{name}"
    if any(e.qualified_name == definition and e.kind == "part def" for e in _of(facts, file)):
        return []
    return [
        Problem(
            "definition-missing",
            file,
            f"{file} is the file of the part {name}, and it holds no `part def {name}` in "
            f"`package {name}`: write the part's definition there, or move the file to the name "
            "of the part it holds.",
        )
    ]


def _main_parts(facts: ModelFacts, system: str) -> list[Problem]:
    """A part usage of the system's definition typed by a part definition that is not
    `<Name>::<Name>` in `<System>/<Name>.sysml`: a main part has a file of its own."""
    owner = f"{system}::{system}::"
    definitions = {e.qualified_name: e for e in facts.elements if e.kind == "part def"}
    usages = {
        e.qualified_name
        for e in facts.elements
        if e.kind == "part"
        and e.qualified_name.startswith(owner)
        and "::" not in e.qualified_name.removeprefix(owner)
    }
    found: list[Problem] = []
    for usage in sorted(usages):
        for referring, referred in facts.references:
            typed = definitions.get(referred)
            if referring != usage or typed is None:
                continue
            name = referred.split("::")[0]
            if referred == f"{name}::{name}" and typed.document == f"{system}/{name}{_SUFFIX}":
                continue
            found.append(
                Problem(
                    "definition-missing",
                    usage,
                    f"The part {usage} is typed by {referred}, declared in {typed.document}: a "
                    f"main part of the system has a file of its own, `{system}/<Name>{_SUFFIX}`, "
                    "holding `package <Name>` and `part def <Name>` in it. Move the definition "
                    "there and type the usage by `<Name>::<Name>`.",
                )
            )
            break
    return found


def _context_packages(facts: ModelFacts, system: str) -> frozenset[str]:
    """The names of the packages nested directly in `<System>Context`."""
    prefix = f"{system}Context::"
    return frozenset(
        e.qualified_name.removeprefix(prefix)
        for e in facts.elements
        if e.kind == "package"
        and e.qualified_name.startswith(prefix)
        and "::" not in e.qualified_name.removeprefix(prefix)
    )


def _stubs(facts: ModelFacts, file: str, context: frozenset[str], system: str) -> list[Problem]:
    """A package nested in a part's package with no member, and the name of a package of the
    context: it stands in for the context's, and a dependency on it points at nothing."""
    top = _packages_of(file, system)
    found: list[Problem] = []
    for e in _of(facts, file):
        if e.kind != "package":
            continue
        owner, _, name = e.qualified_name.rpartition("::")
        if owner not in top or name not in context:
            continue
        if any(m.qualified_name.startswith(f"{e.qualified_name}::") for m in _of(facts, file)):
            continue
        found.append(
            Problem(
                "library-misplaced",
                e.qualified_name,
                f"{e.qualified_name} is an empty package with the name of a package of "
                f"{system}Context: delete it and point the dependency at "
                f"`{system}Context::{name}`.",
            )
        )
    return found
