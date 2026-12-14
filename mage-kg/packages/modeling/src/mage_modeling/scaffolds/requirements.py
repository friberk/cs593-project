"""The requirements turn's scaffolds and its refusal: a requirement's one usage, written from the
model, and each `satisfy` and `verify` the turn's result names, written with the usages that name
its requirement and its part. The agent names definitions; code finds the usages, because which
usage names a part follows from the parts tree (a main part by the system's usage of it, a piece
by its part's, the system by its context's). An answer code cannot write sends the turn back."""

from collections.abc import Iterator, Mapping

from mage_core.sysml import AddRequirement, AddSatisfy, AddVerify, ModelEdit, ModelFacts

from mage_modeling.recipe import ScaffoldInput
from mage_modeling.scaffolds import free_name, lower_first


def requirement_usages(given: ScaffoldInput) -> tuple[ModelEdit, ...]:
    """One usage, named after it, for each requirement definition of the requirements file that
    no requirement usage is typed by, written beside it in its package. The definition is named
    as it resolves from there: its short name."""
    facts = given.facts
    file = _requirements_file(given)
    kinds = _kinds(facts)
    usages = _usages(facts)
    planned: set[str] = set()
    edits: list[ModelEdit] = []
    for element in facts.elements:
        if (
            element.kind != "requirement def"
            or element.document != file
            or usages.get(element.qualified_name)
        ):
            continue
        owner, short = _split(element.qualified_name)
        if kinds.get(owner) != "package":
            continue
        name = free_name(facts, owner, lower_first(short))
        if f"{owner}::{name}" in planned:  # two definitions lowered alike: the next round
            continue
        planned.add(f"{owner}::{name}")
        edits.append(AddRequirement(file, owner, name, short))
    return tuple(edits)


def satisfies_scaffold(given: ScaffoldInput) -> tuple[ModelEdit, ...]:
    """A `satisfy` for each of the result's `satisfies` the model lacks: of the requirement's one
    usage, by the one part usage that a part definition holds of the part named, written beside
    the requirement's usage. An answer that names no requirement definition, no part definition,
    a requirement without exactly one usage or a part without exactly one such usage gets none:
    the refusal or the exact checks say why."""
    facts = given.facts
    kinds = _kinds(facts)
    held = {(s.requirement, s.by) for s in facts.satisfactions}
    edits: list[ModelEdit] = []
    for requirement, by in _answers(given.result, "satisfies", "requirement", "by"):
        if (requirement, by) in held or kinds.get(by) != "part def":
            continue
        usage = _one(_usages(facts).get(requirement, []))
        path = _one(_part_usages(facts, by))
        if usage is None or path is None or kinds.get(requirement) != "requirement def":
            continue
        held.add((requirement, by))
        owner, short = _split(usage)
        document = next(e.document for e in facts.elements if e.qualified_name == usage)
        edits.append(AddSatisfy(document, owner, short, path))
    return tuple(edits)


def verifies_scaffold(given: ScaffoldInput) -> tuple[ModelEdit, ...]:
    """A `verify` of the requirement's one usage in the objective of each verification case the
    result's `verifies` names with it, where the case does not verify it yet."""
    facts = given.facts
    kinds = _kinds(facts)
    cases = {c.qualified_name: c for c in facts.cases if c.kind == "verification"}
    held = {(c.qualified_name, r) for c in cases.values() for r in c.verifies}
    edits: list[ModelEdit] = []
    for name, requirement in _answers(given.result, "verifies", "case", "requirement"):
        case = cases.get(name)
        usage = _one(_usages(facts).get(requirement, []))
        if (
            case is None
            or (name, requirement) in held
            or kinds.get(requirement) != "requirement def"
            or usage is None
        ):
            continue
        held.add((name, requirement))
        edits.append(AddVerify(case.document, name, usage))
    return tuple(edits)


def requirements_refusal(given: ScaffoldInput) -> tuple[str, ...]:
    """A sentence for each entry of the result that code could not write because it names what
    the model does not have (a requirement definition, a part definition, a verification case,
    a usage of the part) or a part it uses more than once. What is wrong in the model itself, a
    requirement with no usage or with several, is the exact checks' (`requirement-usage-missing`,
    `requirement-usage-repeated`); an entry the model already holds is not refused."""
    facts = given.facts
    kinds = _kinds(facts)
    held = {(s.requirement, s.by) for s in facts.satisfactions}
    sentences: list[str] = []

    def requirement_fault(requirement: str, what: str) -> str | None:
        if kinds.get(requirement) != "requirement def":
            return (
                f"Your result's {what} names {requirement} as a requirement, and the model has "
                "no requirement definition of that name: name the requirement definition by "
                "its qualified name (`BookshopRequirements::PaidOrderIsInvoiced`), never its "
                "usage."
            )
        # a requirement with no usage, or with several, is the exact checks'
        # (`requirement-usage-missing`, `requirement-usage-repeated`)
        return None

    for requirement, by in _answers(given.result, "satisfies", "requirement", "by"):
        fault = requirement_fault(requirement, "satisfies")
        if fault is not None:
            sentences.append(fault)
            continue
        if kinds.get(by) != "part def":
            sentences.append(
                f"Your result's satisfies names {by} as the part that satisfies {requirement}, "
                "and it is no part definition of the model: name the part definition by its "
                "qualified name (`Payments::Payments`); MAGE writes the usage that names it."
            )
            continue
        if (requirement, by) in held:  # the model has the `satisfy`: nothing for code to write
            continue
        paths = _part_usages(facts, by)
        if not paths:
            sentences.append(
                f"{by} has no usage in a part definition, so MAGE cannot write the `satisfy` "
                f"of {requirement} by it: name the part above it, or one of its pieces."
            )
        elif len(paths) > 1:
            sentences.append(
                f"{by} is used as {' and '.join(paths)}, so MAGE cannot tell which usage "
                f"satisfies {requirement}: name the part above it, or one of its pieces."
            )
    cases = {c.qualified_name for c in facts.cases if c.kind == "verification"}
    for case, requirement in _answers(given.result, "verifies", "case", "requirement"):
        fault = requirement_fault(requirement, "verifies")
        if fault is not None:
            sentences.append(fault)
        elif case not in cases:
            sentences.append(
                f"Your result's verifies names {case} as the case that verifies {requirement}, "
                "and it is no verification case of the model: name a verification case by its "
                "qualified name (`BillingVerification::InvoiceNumbering`)."
            )
    return tuple(sentences)


def _requirements_file(given: ScaffoldInput) -> str:
    return f"{given.part.path.split('/', 1)[0]}/Requirements.sysml"


def _kinds(facts: ModelFacts) -> dict[str, str]:
    return {e.qualified_name: e.kind for e in facts.elements}


def _split(qualified_name: str) -> tuple[str, str]:
    owner, _, short = qualified_name.rpartition("::")
    return owner, short


def _usages(facts: ModelFacts) -> dict[str, list[str]]:
    """Each requirement definition's requirement usages, sorted."""
    kinds = _kinds(facts)
    found: dict[str, list[str]] = {}
    for usage, definition in sorted(facts.references):
        if kinds.get(usage) == "requirement":
            found.setdefault(definition, []).append(usage)
    return found


def _part_usages(facts: ModelFacts, definition: str) -> list[str]:
    """The part usages typed by `definition` that a part definition holds directly, sorted: the
    system's usage of a main part, a part's usage of a piece, the context's usage of the system.
    An actor in a use case, or a case's subject, is no such usage."""
    kinds = _kinds(facts)
    return sorted(
        usage
        for usage, typed in facts.references
        if typed == definition
        and kinds.get(usage) == "part"
        and kinds.get(_split(usage)[0]) == "part def"
    )


def _one(names: list[str]) -> str | None:
    return names[0] if len(names) == 1 else None


def _answers(
    result: Mapping[str, object], key: str, first: str, second: str
) -> Iterator[tuple[str, str]]:
    """The result's entries under `key`, as pairs of their two fields, stripped; an entry that is
    not of that shape is skipped (the result type refuses one before it gets here)."""
    entries = result.get(key)
    if not isinstance(entries, list):
        return
    for entry in entries:  # pyright: ignore[reportUnknownVariableType]
        if not isinstance(entry, Mapping):
            continue
        one, two = entry.get(first), entry.get(second)  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        if isinstance(one, str) and isinstance(two, str):
            yield one.strip(), two.strip()
