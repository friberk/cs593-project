"""The form of a port definition: an item of a port is what arrives or leaves in one call, and an
accept or a send takes it by its type, so no two items of one direction have one type (rulings
R39, point 2). Pure: the facts in, problems out.

The items are the directed features of kind `item` or `attribute` a port definition owns, as the
specification's generator reads them (`specs.skeleton.port_elements`): an `inout` one goes both
ways. An untyped one is not judged here (an accept of it is `accept-not-an-item`)."""

from collections import defaultdict

from mage_core.sysml import DirectedFeature, ModelFacts

from mage_modeling.kept import as_published
from mage_modeling.problems import Problem

_MESSAGE_KINDS = ("item", "attribute")
_WAYS = {"in": ("in",), "out": ("out",), "inout": ("in", "out")}
_WORDS = {"in": "coming in", "out": "going out"}


def port_problems(facts: ModelFacts, *, published: ModelFacts | None = None) -> list[Problem]:
    """`items-share-a-type` for each port definition, direction and type that two or more of the
    definition's items have; not for a port definition as `published` has it (`as_published`)."""
    definitions = {
        e.qualified_name
        for e in facts.elements
        if e.kind == "port def" and not as_published(published, facts, e.qualified_name)
    }
    alike: defaultdict[tuple[str, str, str], list[DirectedFeature]] = defaultdict(list)
    for feature in facts.directed:
        if (
            feature.owner not in definitions
            or feature.kind not in _MESSAGE_KINDS
            or feature.type is None
        ):
            continue
        for way in _WAYS[feature.direction]:
            alike[(feature.owner, way, feature.type)].append(feature)
    return [
        _shared(definition, way, type_, features)
        for (definition, way, type_), features in sorted(alike.items())
        if len(features) > 1
    ]


def _shared(definition: str, way: str, type_: str, features: list[DirectedFeature]) -> Problem:
    names = " and ".join(f"`{name}`" for name in sorted(f.name for f in features))
    return Problem(
        "items-share-a-type",
        definition,
        f"{definition} has {names} {_WORDS[way]}, both typed {type_}. An item of a port is what "
        "arrives or leaves in one call, and an accept or a send takes it by its type, so items of "
        "one direction and one type cannot be told apart. If they are the values of one call, "
        "write one item definition that carries them as attributes and give the port one item "
        "of it (`item def InvoiceRequest { attribute orderId : String; attribute total : Real; }` "
        "and `in item request : InvoiceRequest;`); if they are different calls or answers, give "
        "each its own item definition.",
    )
