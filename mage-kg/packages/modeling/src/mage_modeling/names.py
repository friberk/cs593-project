"""SysML basic names shared by generated text and the exact checks. No IO."""

from collections.abc import Sequence

from mage_core.sysml import ModelFacts, SysmlDocument

from mage_modeling.declared import reserved_declarations
from mage_modeling.problems import Problem

# OpenSysML v0.12.1, internal/syntax/source/keywords.go, keywordListSysML:
# https://github.com/Open-MBEE/OpenSysML/blob/v0.12.1/internal/syntax/source/keywords.go
# The SysML.xtext + KerMLExpressions.xtext literals, NOT the KerML/SysML union:
# e.g. `type` and `namespace` are legal in .sysml. Held to OpenSysmlTool in
# test_reserved_sysml_names.py. Recheck against the binary when upgrading it.
RESERVED_WORDS = frozenset(
    [
        "about",
        "abstract",
        "accept",
        "action",
        "actor",
        "after",
        "alias",
        "all",
        "allocate",
        "allocation",
        "analysis",
        "and",
        "as",
        "assert",
        "assign",
        "assume",
        "at",
        "attribute",
        "bind",
        "binding",
        "by",
        "calc",
        "case",
        "comment",
        "concern",
        "connect",
        "connection",
        "constant",
        "constraint",
        "crosses",
        "decide",
        "def",
        "default",
        "defined",
        "dependency",
        "derived",
        "do",
        "doc",
        "else",
        "end",
        "entry",
        "enum",
        "event",
        "exhibit",
        "exit",
        "expose",
        "false",
        "filter",
        "first",
        "flow",
        "for",
        "fork",
        "frame",
        "from",
        "hastype",
        "if",
        "implies",
        "import",
        "in",
        "include",
        "individual",
        "inout",
        "interface",
        "istype",
        "item",
        "join",
        "language",
        "library",
        "locale",
        "loop",
        "merge",
        "message",
        "meta",
        "metadata",
        "new",
        "nonunique",
        "not",
        "null",
        "objective",
        "occurrence",
        "of",
        "or",
        "ordered",
        "out",
        "package",
        "parallel",
        "part",
        "perform",
        "port",
        "private",
        "protected",
        "public",
        "redefines",
        "ref",
        "references",
        "render",
        "rendering",
        "rep",
        "require",
        "requirement",
        "return",
        "satisfy",
        "send",
        "snapshot",
        "specializes",
        "stakeholder",
        "standard",
        "state",
        "subject",
        "subsets",
        "succession",
        "terminate",
        "then",
        "timeslice",
        "to",
        "transition",
        "true",
        "until",
        "use",
        "variant",
        "variation",
        "verification",
        "verify",
        "via",
        "view",
        "viewpoint",
        "when",
        "while",
        "xor",
    ]
)


def safe_name(name: str) -> str:
    """Keep a basic name, suffixing a reserved word rather than introducing quoted names.

    Plain identifiers round-trip through facts, feature chains, ties, TLA+ and views without
    quote normalization. Scaffolds allocating siblings also check collisions (`free_name`).
    """
    return f"{name}2" if name in RESERVED_WORDS else name


def name_problems(documents: Sequence[SysmlDocument], facts: ModelFacts | None) -> list[Problem]:
    """Actionable naming errors before the parser's diagnostics; no validity rule of our own.

    Text is inspected only when facts cannot be read. Valid unrestricted names are allowed.
    Crossing ports are agent instructions to code, so their spelling must be preserved or refused.
    """
    found = [
        Problem(
            "identifier-reserved",
            f"{document.path}:{line}",
            f"`{word}` is a SysML reserved word: write `{safe_name(word)}` as the name "
            "and update its references.",
        )
        for document in documents
        if facts is None and document.path.endswith(".sysml")
        for word, line in reserved_declarations(document.text, RESERVED_WORDS)
    ]
    if facts is not None:
        found.extend(
            Problem(
                "identifier-reserved",
                statement.owner,
                f"`{statement.port.strip()}` is a SysML reserved word: write "
                f'`through = "{safe_name(statement.port.strip())}"` in the crossing statement '
                "and update its references. MAGE cannot write that reserved port name.",
            )
            for statement in facts.crossing_answers
            if statement.port.strip() in RESERVED_WORDS
        )
    return found
