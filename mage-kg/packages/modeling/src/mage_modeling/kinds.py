"""What a pass may write: an element's kind is allowed once the duty it belongs to holds.

A pass writes the kinds of its own work (the structure pass the ports and the items, the behavior
pass the actions, and so on), and no pass writes a kind that a later pass or MAGE itself writes.

The rule runs only when the caller says what is held. Like every other input of the exact checks
(`None` and empty mean "not checked"), an empty `held` means the caller did not say: no turn of a
real derivation holds no duty (the system pass holds `parts`), so nothing is refused. Pure: no IO.
"""

from collections.abc import Mapping

from mage_core.sysml import ElementKind, ModelFacts

from mage_modeling.problems import Problem

KIND_NEEDS: Mapping[ElementKind, str | None] = {
    "port def": "structure",
    "port": "structure",
    "item def": "structure",
    "item": "structure",
    "attribute def": "structure",
    "attribute": "structure",
    "enum def": "structure",
    "interface def": "structure",
    "interface": "structure",
    "connection": "structure",
    "dependency": "structure",
    "action def": "behavior",
    "action": "behavior",
    "accept": "behavior",
    "send": "behavior",
    "perform": "behavior",
    "succession": "behavior",
    "transition": "behavior",
    "decision": "behavior",
    "state def": "behavior",
    "state": "behavior",
    "verification def": "verification",
    "requirement def": "requirements",
    "requirement": "requirements",
    "use case def": "requirements",
    "viewpoint def": "views",
    "view def": "views",
    "view": "views",
    "concern def": None,
    "flow": None,
}
"""The duty that must hold (as `CheckInput.held` gives it) before an element of the kind may
exist; None: no pass writes it. A kind not listed (`other` among them) is never refused."""


def kind_problems(facts: ModelFacts, held: frozenset[str]) -> list[Problem]:
    if not held:
        return []
    found: list[Problem] = []
    for element in facts.elements:
        if element.kind not in KIND_NEEDS:
            continue
        need = KIND_NEEDS[element.kind]
        if need is None:
            message = (
                f"A derived model has no {element.kind}: remove it, and say what it carries in "
                "a `doc` or in the elements the pass may write."
            )
        elif need not in held:
            message = (
                f"A {element.kind} is not written in this pass: it belongs to the {need} pass, "
                "which comes later. Remove it."
            )
        else:
            continue
        found.append(Problem("kind-not-allowed", element.qualified_name, message))
    return found
