"""Parts named so that their specification files would share a name (`mtk-r1u.67`).

A real run of the toy named its system `PaymentsSystem` and a part `Payments`: the system's run
module, `PaymentsSystem/PaymentsSystem.tla`, has the name of the composition of `Payments`, which
has pieces, `PaymentsSystem/Payments/PaymentsSystem.tla`. The checks took the first for Payments'
own (`spec-generated-changed … is missing: code writes it`), a problem no agent can repair, and
the checker, which reads a part's files with every module below it in one folder, cannot read two
files of one name at all.

Here the toy is renamed the same way, its system `Bookshop` named `PaymentsSystem`, and the
model's checks, with the real OpenSysML reading it, refuse it at the part `Payments`
(`part-name-collides`), from the structure on. With Payments renamed too, the finished model and
specification pass the specification pass's checks, with the real SANY and TLC reading and running
every module, as the toy's own finished specification is held in
`test_graph_changes_what_mage_accepts_of_a_specification.py`.
"""

from collections.abc import Mapping
from dataclasses import dataclass

import pytest
from mage_core.specs import SpecFile
from mage_core.sysml import SysmlDocument
from mage_infra.testing.toy_derivation import SPECIFICATION_TURNS
from mage_infra.testing.toy_model import (
    Toy,
    held_in,
    part_of,
    the_toys_fills,
    the_toys_finished_model,
    the_toys_model,
    the_turn,
)
from mage_infra.testing.toy_spec_runs import Graph, Specs, generator_of
from mage_modeling.recipe import PartRef

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

HELD = held_in("specification")


@dataclass
class Draft:
    """The model's files by path, as `Specs` reads and writes them."""

    files: dict[str, str]

    def spec_files(self) -> list[SpecFile]:
        return [
            SysmlDocument(path, self.files[path])
            for path in sorted(self.files)
            if path.endswith((".tla", ".cfg"))
        ]


Names = tuple[tuple[str, str], ...]
"""Each name of the toy, in the model's paths and texts, with what it is written instead, in
order."""

THE_RUNS_NAMES: Names = (("Bookshop", "PaymentsSystem"),)
PAYMENTS_RENAMED: Names = (("Payments", "Charges"), *THE_RUNS_NAMES)


def renamed(files: Mapping[str, str], names: Names) -> dict[str, str]:
    """`files` with every name of `names` in their paths and texts written as it says."""
    for old, new in names:
        files = {path.replace(old, new): text.replace(old, new) for path, text in files.items()}
    return dict(files)


def renamed_part(part: PartRef, names: Names) -> PartRef:
    path, file = part.path, part.file
    for old, new in names:
        path, file = path.replace(old, new), file.replace(old, new)
    return PartRef(path=path, file=file, is_root=part.is_root)


def model_files(files: Mapping[str, str]) -> dict[str, str]:
    return {path: text for path, text in files.items() if path.endswith(".sysml")}


async def problems_of_the_toy_named(toy: Toy, names: Names) -> list[tuple[str, str]]:
    """What the specification pass's final checks find of the toy's finished model and
    specification renamed by `names`: every turn's generated files written by code, each module
    read and run by the real checker, as the runner gives the checks."""
    model = renamed(the_toys_finished_model(), names)
    draft = Draft({**model, **renamed(the_toys_fills(), names)})
    sysml = model_files(model)
    facts = await toy.tool.facts([SysmlDocument(p, sysml[p]) for p in sorted(sysml)])
    specs = Specs.of(Graph.of(toy.index, toy.folder))
    for turn in SPECIFICATION_TURNS:
        generates = the_turn(turn).generates
        assert generates is not None
        await specs.complete(draft, renamed_part(part_of(turn), names), facts, generates)
    given = await specs.inputs(draft, facts, only=None, generator=generator_of("specification"))
    assert given is not None
    return await toy.problems(sysml, toy.graph, held=HELD, specifications=given)


async def test_a_system_named_as_a_part_with_an_ending_is_refused_at_the_part(toy: Toy) -> None:
    structure = model_files(renamed(the_toys_model(), THE_RUNS_NAMES))

    found = await toy.problems(structure, toy.graph, held=held_in("structure"))

    assert found == [("part-name-collides", "Payments::Payments")]


async def test_with_the_part_renamed_the_toys_specification_passes(toy: Toy) -> None:
    assert await problems_of_the_toy_named(toy, PAYMENTS_RENAMED) == []
