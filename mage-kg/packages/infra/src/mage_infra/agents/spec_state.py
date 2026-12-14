"""What a specification turn's files state, as a revision may not lose it (`SpecState`): its
properties, its scenarios, its `@code` ties and the verdicts its checks' last run found violated,
read from the files and `SpecVerdicts` as data (`spec_state`). A revision that loses one, with no
new `@code` tie on what takes its place, is dropped (`lost`), and the accepted files stand byte
for byte."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from mage_core.agents import SpecVerdicts, TurnRequest
from mage_modeling.specs.tags import read_tags

from mage_infra.agents import packet

if TYPE_CHECKING:
    from mage_infra.agents.piece import Piece


@dataclass(frozen=True)
class SpecState:
    """What a specification turn's files state, as a revision may not lose it: the properties
    (tagged `@requirement` or `@says`), the scenarios (`@assumption`), each element's `@model`
    elements, the `@code` ties (element, path, symbol, quote), and the verdicts `violated`
    (property, cfg) of the checks' last run of the files, as data (`SpecVerdicts`)."""

    properties: frozenset[str]
    scenarios: frozenset[str]
    models: Mapping[str, frozenset[str]]
    ties: frozenset[tuple[str, str, str, str]]
    violated: frozenset[tuple[str, str]]


async def spec_state(request: TurnRequest, verdicts: SpecVerdicts) -> SpecState:
    """The state of the turn's own TLA+ files, and the verdicts the checks' last run of them
    kept (none is run again)."""
    tags = [
        read_tags(text, path)
        for path, text in packet.checkout_files(request)[0]
        if path.endswith(".tla")
    ]
    models: dict[str, set[str]] = {}
    for found in tags:
        for element, tagged in found.model.items():
            models.setdefault(element, set()).update(tag.text for tag in tagged)
    resolved = await verdicts(request.checkout)
    return SpecState(
        frozenset(name for found in tags for name in (*found.requirement, *found.says)),
        frozenset(name for found in tags for name in found.assumptions),
        {element: frozenset(targets) for element, targets in models.items()},
        frozenset(
            (element, tie.path, tie.symbol, tie.quote)
            for found in tags
            for element, ties in found.code.items()
            for tie in ties
        ),
        frozenset((v.property, v.config) for v in resolved if v.result == "violated"),
    )


def kept(piece: Piece) -> bool:
    """Whether the receipt that stands is the one of the piece's present phase."""
    receipt = piece.record.receipt
    return receipt is not None and receipt["phase"] == piece.work.phase


def lost(accepted: SpecState, revised: SpecState) -> str | None:
    """Why a specification revision is dropped (None: it is not): it lost a property, a scenario
    or a violated verdict without a new `@code` tie on what takes its place. What takes the place
    of a property (and of its violated verdict) is the property itself, or an element of the
    revision tagged `@model` with a model element the property was tagged with; of a scenario,
    the scenario or one of its `Scenario_<name>_` operators. A new tie anywhere else justifies
    nothing."""
    tied = {element for element, *_ in revised.ties - accepted.ties}

    def replaced(name: str) -> bool:
        of = accepted.models.get(name, frozenset())
        return any(e == name or revised.models.get(e, frozenset()) & of for e in tied)

    def rescoped(name: str) -> bool:
        return any(e == name or e.startswith(f"Scenario_{name}_") for e in tied)

    gone = [
        *(
            f"the property {name}"
            for name in sorted(accepted.properties - revised.properties)
            if not replaced(name)
        ),
        *(
            f"the scenario {name}"
            for name in sorted(accepted.scenarios - revised.scenarios)
            if not rescoped(name)
        ),
        *(
            f"the violated verdict of {name} under {cfg}"
            for name, cfg in sorted(accepted.violated - revised.violated)
            if not replaced(name)
        ),
    ]
    if not gone:
        return None
    return f"it removed {', '.join(gone)} without a new `@code` tie on what takes its place"
