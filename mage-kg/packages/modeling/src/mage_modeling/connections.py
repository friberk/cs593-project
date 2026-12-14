"""The rules of a connection: it has a name, and it joins the port that uses to the port that
offers. Pure: the facts in, problems out."""

from mage_core.sysml import ModelFacts, PortTyping

from mage_modeling.problems import Problem


def connection_problems(facts: ModelFacts) -> list[Problem]:
    """`connection-unnamed` for a connection or an interface usage whose last name segment is
    OpenSysML's positional one (`@3`); `connection-unconjugated` for a `connection` whose ends
    reach two ports typed by the model's own port definitions, when the definitions differ, the
    first end is not conjugated, or the second is. A port with no typing of the model (a part
    usage, a library's port definition, a port a `perform` redefines) is not judged."""
    typings = {p.port: p for p in facts.ports}
    found: list[Problem] = []
    for joining in facts.joinings:
        name = joining.qualified_name
        if name.rsplit("::", 1)[-1].startswith("@"):
            found.append(
                Problem(
                    "connection-unnamed",
                    name,
                    f"The {joining.kind} {name} has no name: write `connection <name> connect "
                    "...;` (or `interface <name> ...;`).",
                )
            )
        if joining.kind != "connection":
            continue
        first, second = (typings.get(port) if port else None for port in joining.ports)
        if first is None or second is None:
            continue
        if first.definition != second.definition or not first.conjugated or second.conjugated:
            found.append(
                Problem("connection-unconjugated", name, _unconjugated(name, first, second))
            )
    return found


def _typed(port: PortTyping) -> str:
    return f"{port.port} (`{'~' if port.conjugated else ''}{port.definition}`)"


def _unconjugated(name: str, first: PortTyping, second: PortTyping) -> str:
    """What the connection's ends must be, in the definitions they have: the port that uses is
    typed by the conjugate of the port definition that types the port that offers, and comes
    first."""
    joins = f"The connection {name} joins {_typed(first)} to {_typed(second)}"
    if first.conjugated == second.conjugated:
        if first.conjugated:
            return (
                f"{joins}, and both are conjugated: the port that offers is typed by the port "
                "definition the port that uses conjugates. "
                f"Type {second.port} by `{first.definition}`, or type {first.port} by "
                f"`{second.definition}` and swap the ends."
            )
        return (
            f"{joins}, and neither is conjugated: the port that uses is typed by the conjugate "
            "of the port definition of the port that offers. "
            f"Type {first.port} by `~{second.definition}`, or type {second.port} by "
            f"`~{first.definition}` and swap the ends."
        )
    using, offering = (first, second) if first.conjugated else (second, first)
    swap = (
        ""
        if first.conjugated
        else " A connection goes from the port that uses to the port that offers, so also swap "
        "its ends."
    )
    if using.definition == offering.definition:
        return (
            f"{joins}: a connection goes from the port that uses to the port that offers. "
            f"Swap its ends, so that it goes from {using.port} to {offering.port}."
        )
    return (
        f"{joins}, two port definitions: the port that uses, {using.port}, must be typed "
        f"`~{offering.definition}`, the conjugate of the port that offers it connects to (or "
        f"connect it to a port typed by `{using.definition}`).{swap}"
    )
