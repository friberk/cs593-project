"""The model's views, computed from its facts without IO."""

from collections.abc import Sequence

from mage_core.sysml import ModelElement, ModelFacts, SysmlDocument

from mage_modeling.cases import property_definitions
from mage_modeling.library import MAGE_FILE
from mage_modeling.specs import SpecInputs
from mage_modeling.ties import parts_with_pieces


def _part_names(parts: Sequence[ModelElement]) -> dict[str, str]:
    shorts = [part.qualified_name.rsplit("::", 1)[-1] for part in parts]
    names: dict[str, str] = {}
    for part, short in zip(parts, shorts, strict=True):
        name = short if shorts.count(short) == 1 else part.qualified_name.replace("::", "_")
        candidate = name
        suffix = 2
        while candidate in names.values():
            candidate = f"{name}_{suffix}"
            suffix += 1
        names[part.qualified_name] = candidate
    return names


def _view(
    name: str,
    definition: str,
    exposes: Sequence[str],
    *,
    rendering: str | None = None,
    filter_: str | None = None,
) -> str:
    lines = [f"    view {name} : {definition} {{"]
    lines.extend(f"        expose {name};" for name in sorted(set(exposes)))
    if filter_:
        lines.append(f"        filter {filter_};")
    if rendering:
        lines.append(f"        render {rendering};")
    return "\n".join([*lines, "    }"])


def views_documents(
    facts: ModelFacts,
    documents: Sequence[SysmlDocument],
    specs: SpecInputs | None = None,
) -> tuple[SysmlDocument, ...]:
    """Write one views document under the system's folder; no top file means no document.

    Each query names model elements in full and lives outside their packages, avoiding the
    shadowing caused by a package and its own part definition sharing a name. Matrix views
    are omitted: the pinned OpenSysML libraries have no matrix definition or rendering.

    `specs` is the third argument of every `Stage.compute`. A requirement definition that a
    `@Mage::Property` marks, where a specification confirms the mark (the rule of
    `source-missing`), is shown in its own view `unstatedRequirements`, apart from the
    `requirements` a document states, so a reader can tell which someone wrote down and which
    MAGE read out of the code. With no specifications, nothing is marked.
    """
    tops = sorted(
        d.path
        for d in documents
        if "/" not in d.path and d.path != MAGE_FILE and d.path.endswith(".sysml")
    )
    if not tops:
        return ()
    system = tops[0].removesuffix(".sysml")
    root = f"{system}::{system}"
    elements = sorted(facts.elements, key=lambda e: e.qualified_name)
    if not any(e.qualified_name == root and e.kind == "part def" for e in elements):
        return ()
    blocks = [
        _view(
            "parts",
            "StandardViewDefinitions::GeneralView",
            [f"{system}::**"],
            filter_="(@SysML::PartDefinition or @SysML::PartUsage) and not @SysML::ConnectionUsage",
            rendering="Views::asTreeDiagram",
        )
    ]
    context = f"{system}Context::{system}Context"
    if any(e.qualified_name == context and e.kind == "part def" for e in elements):
        blocks.append(
            _view(
                "context",
                "StandardViewDefinitions::InterconnectionView",
                [context],
                rendering="Views::asInterconnectionDiagram",
            )
        )
    pieces = parts_with_pieces(facts, frozenset(d.path for d in documents))
    parts = [e for e in elements if e.kind == "part def"]
    names = _part_names(parts)
    for part in parts:
        prefix = f"{part.qualified_name}::"
        own = [e for e in elements if e.qualified_name.startswith(prefix)]
        if part.qualified_name in pieces or any(e.kind in ("part", "port") for e in own):
            blocks.append(
                _view(
                    f"inside{names[part.qualified_name]}",
                    "StandardViewDefinitions::InterconnectionView",
                    [part.qualified_name],
                    rendering="Views::asInterconnectionDiagram",
                )
            )
    ports = [e.qualified_name for e in elements if e.kind == "port def"]
    if ports:
        blocks.append(
            _view(
                "interfaces",
                "StandardViewDefinitions::GridView",
                ports,
                rendering="Views::asElementTable",
            )
        )
    for part in parts:
        prefix = f"{part.qualified_name}::"
        canonical = part.qualified_name == "::".join(
            [part.document.rsplit("/", 1)[-1].removesuffix(".sysml")] * 2
        )
        actions = [
            e.qualified_name
            for e in elements
            if e.kind == "action def"
            and (
                e.qualified_name.startswith(prefix)
                or (canonical and e.document == part.document)
                or any(
                    one.startswith(prefix) and other == e.qualified_name
                    for one, other in facts.references
                )
            )
        ]
        if actions:
            blocks.append(
                _view(
                    f"actions{names[part.qualified_name]}",
                    "StandardViewDefinitions::ActionFlowView",
                    actions,
                )
            )
    unstated = property_definitions(facts, specs)
    requirement_defs = [e.qualified_name for e in elements if e.kind == "requirement def"]
    for name, standard, exposes, rendering in (
        (
            "useCases",
            "OpenSysMLRenderings::CaseView",
            [e.qualified_name for e in elements if e.kind == "use case def"],
            None,
        ),
        (
            "requirements",
            "StandardViewDefinitions::GridView",
            [q for q in requirement_defs if q not in unstated],
            "Views::asElementTable",
        ),
        (
            "unstatedRequirements",
            "StandardViewDefinitions::GridView",
            [q for q in requirement_defs if q in unstated],
            "Views::asElementTable",
        ),
    ):
        if exposes:
            blocks.append(_view(name, standard, exposes, rendering=rendering))
    text = f"package {system}Views {{\n" + "\n\n".join(blocks) + "\n}\n"
    return (SysmlDocument(f"{system}/Views.sysml", text),)
