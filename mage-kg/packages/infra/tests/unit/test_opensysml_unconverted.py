"""A model OpenSysML parses and cannot convert is a problem of its text, whatever the tool's
conversion error says: never an exception out of `check`. The real tool's one known case (an
unnamed element at one place of two documents' tops) is in `SysmlToolContract`; the forms of the
error no known model gives are played here by a stand-in for the client's connection, the
boundary MAGE does not own."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import opensysml
from mage_core.sysml import UNCONVERTED, SysmlDocument, SysmlProblem
from mage_infra.sysml.opensysml import OpenSysmlTool

DOCUMENTS = (
    SysmlDocument("Shop.sysml", "package Shop;\n"),
    SysmlDocument("Shop/Billing.sysml", "package Billing;\n"),
)


@dataclass(frozen=True)
class Diagnostic:
    file: str
    start_line: int
    message: str
    severity: str = "error"


@dataclass
class Unconvertible:
    """A parsed model with no error, which no conversion can write."""

    error: opensysml.ConversionError
    diagnostics: list[Diagnostic] = field(default_factory=list[Diagnostic])

    def convert(self, *_: Any, **__: Any) -> Any:
        raise self.error


@dataclass
class Connection:
    error: opensysml.ConversionError
    parsed: list[list[str]] = field(default_factory=list[list[str]])

    def parse_sources(self, sources: Sequence[tuple[str, str]]) -> Unconvertible:
        self.parsed.append([path for path, _ in sources])
        return Unconvertible(self.error)


async def test_an_error_that_names_no_document_is_a_problem_at_the_first_one() -> None:
    error = opensysml.ConversionError("the model cannot be written as api-json")
    connection = Connection(error)

    problems = await OpenSysmlTool(connection).check(DOCUMENTS)

    assert problems == (
        SysmlProblem("Shop.sysml", 1, f"{UNCONVERTED}: the model cannot be written as api-json"),
    )
    # each document was read alone too, for repeated names, and none of them converted
    assert connection.parsed == [
        ["Shop.sysml", "Shop/Billing.sysml"],
        ["Shop.sysml"],
        ["Shop/Billing.sysml"],
    ]


async def test_an_error_with_diagnostics_is_a_problem_at_each_one_that_names_a_document() -> None:
    error = opensysml.ConversionError(
        "the model cannot be written as api-json",
        diagnostics=[
            Diagnostic("Shop/Billing.sysml", 7, "no IRI for this element"),
            Diagnostic("Elsewhere.sysml", 2, "not one of the model's"),
        ],
    )

    problems = await OpenSysmlTool(Connection(error)).check(DOCUMENTS)

    assert problems == (
        SysmlProblem(
            "Shop/Billing.sysml",
            7,
            f"{UNCONVERTED}: the model cannot be written as api-json (no IRI for this element)",
        ),
    )
