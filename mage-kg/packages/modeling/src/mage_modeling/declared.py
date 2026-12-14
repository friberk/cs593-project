"""The names a model file declares, read from its text alone (no IO), the way MAGE's checks name
elements: a SysML file's elements by qualified name (`Payments::ChargeOrder::takeOrder`), as
OpenSysML's facts give them; a TLA+ module's operators, constants and variables, as the
specification's checks read them (`specs.holds`). What a review's objection names is held to
these (`names_element`), never to a word that occurs in the file."""

import re
from collections.abc import Collection
from pathlib import PurePosixPath

from mage_modeling.specs.holds import declared_names as tla_names

_BLANKED = re.compile(r'/\*.*?\*/|//[^\n]*|"(?:[^"\\]|\\.)*"', re.DOTALL)
_NAME_BLANKED = re.compile(_BLANKED.pattern + r"|'(?:[^'\\]|\\.)*'", re.DOTALL)
_MODIFIERS = r"(?:(?:in|out|inout|abstract|ref|readonly|derived|private|public|protected)\s+)*"
_KEYWORDS = (
    r"package|part|port|item|action|attribute|enum|interface|connection|requirement|"
    r"verification|use\s+case|analysis|case|concern|viewpoint|view|rendering|state|occurrence|"
    r"calc|constraint|allocation|metadata|flow|actor|subject|dependency|decide|merge|fork|join"
)
_DECLARATION = re.compile(
    rf"(?:^|[\s;])(?:library\s+)?{_MODIFIERS}(?:perform\s+|exhibit\s+|include\s+)?"
    rf"(?:{_KEYWORDS})(?:\s+def)?\s+([A-Za-z_]\w*|'[^']*')"
)
_SPELLED = re.compile(
    rf"(?:library\s+)?{_MODIFIERS}(?:perform\s+|exhibit\s+|include\s+)?(?:{_KEYWORDS})(?:\s+def)?"
    r"\s+([A-Za-z_]\w*(?:(?:::|\.)[A-Za-z_]\w*)*|'[^']*')(?:\s*:(?!:).*)?",
    re.DOTALL,
)
"""An element named as its declaration spells it: its keyword (with any modifier and `def`), its
name, and its type after a colon or none."""
_ACCEPTED = re.compile(r"\baccept\s+([A-Za-z_]\w*)\s*:")
_PARAMETER = re.compile(rf"\b(?:in|out|inout)\s+(?!(?:{_KEYWORDS})\b)([A-Za-z_]\w*)")
_ALIAS = re.compile(r"\balias\s+([A-Za-z_]\w*)")


def declared_names(path: str, text: str) -> frozenset[str]:
    """The names `text`, the file at `path`, declares: for a `.sysml` file the qualified name of
    each definition and usage it writes (a package, a definition, a usage, a port, an `accept`'s
    item, a decision, a connection), nested by its braces, with comments and strings left out;
    for a `.tla` module its operators, constants and variables; for any other file none."""
    suffix = PurePosixPath(path).suffix
    if suffix == ".tla":
        return tla_names(text)
    if suffix != ".sysml":
        return frozenset()
    return frozenset(_sysml_names(_BLANKED.sub(_blank, text)))


def reserved_declarations(text: str, reserved: Collection[str]) -> tuple[tuple[str, int], ...]:
    """Reserved basic names at declaration sites, even in unparseable text, with their lines.

    A keyword introducing more syntax (`flow of Payload`, `subject : T`) is no declared name.
    Comments, strings and unrestricted names are excluded; OpenSysML still decides validity.
    """
    blanked = _NAME_BLANKED.sub(_blank, text)
    matches = (
        *_DECLARATION.finditer(blanked),
        *_ACCEPTED.finditer(blanked),
        *_PARAMETER.finditer(blanked),
        *_ALIAS.finditer(blanked),
    )
    return tuple(
        (found.group(1), blanked.count("\n", 0, found.start(1)) + 1)
        for found in matches
        if found.group(1) in reserved
        and (
            found.re is _ACCEPTED
            or re.match(
                r"\s*(?::(?!:)|[;{]|\b(?:accept|send|connect|for)\b)", blanked[found.end() :]
            )
        )
    )


def _blank(found: re.Match[str]) -> str:
    return re.sub(r"[^\n]", " ", found.group())


def _sysml_names(text: str) -> list[str]:
    names: list[str] = []
    scope: list[str | None] = []
    head = 0
    for at, mark in ((m.start(), m.group()) for m in re.finditer(r"[{};]", text)):
        statement = text[head:at]
        head = at + 1
        if mark == "}":
            if scope:
                scope.pop()
            continue
        found = _DECLARATION.search(statement)
        name = found.group(1) if found else None
        outer = [part for part in scope if part is not None]
        if name is not None:
            names.append("::".join([*outer, name]))
            accepted = _ACCEPTED.search(statement, found.end() if found else 0)
            if accepted:
                names.append("::".join([*outer, name, accepted.group(1)]))
        if mark == "{":
            scope.append(name)
    return names


def names_element(names: frozenset[str], element: str) -> bool:
    """Whether `element`, as an objection names it, is one of `names`: the whole qualified name,
    or its last segments (`ChargeOrder::takeOrder` of `Payments::ChargeOrder::takeOrder`), a
    feature chain written with dots read as one, an operator with or without its parameters, and
    any of these spelled as its declaration is (`action takeOrder`, `part def Till`,
    `port provider : ProviderPort`): its name. Nothing else is read into it."""
    wanted = element.strip().strip("`").strip()
    spelled = _SPELLED.fullmatch(wanted)
    if spelled is not None:
        wanted = spelled.group(1)
    wanted = wanted.split("(")[0].strip().replace(".", "::")
    if not wanted:
        return False
    return any(name == wanted or name.endswith(f"::{wanted}") for name in names)
