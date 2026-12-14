"""No duty held means "the caller did not say" (R34): the toy's finished model is clean then, as
it is under the duties of the recipe's last pass.

A rule that depends on a duty, either way round ("refused until the duty holds", "required once
it holds"), does not run its duty-dependent part when `CheckInput.held` is empty; with the duties
a real turn holds, every rule runs as its task built it. The model is every agent pass of the
toy's script (`the_toys_finished_model()`) with each computed pass's documents written after it,
in the recipe's order, as the runner writes them; the checks are given every input the runner's
builders make for the whole model, the same in both halves but for `held`. A new duty-gated rule
that refuses with no duty held fails the first test.
"""

from collections.abc import Mapping

import pytest
from mage_core.sysml import ModelFacts, RenderedView, SysmlDocument, ViewNotRendered
from mage_infra.fs.reading import FsFileReader
from mage_infra.testing.toy_model import Toy, held_in, the_toys_finished_model
from mage_modeling.cases import cited_files, reach_groups
from mage_modeling.checks import CheckInput, exact_checks, render
from mage_modeling.derivation.part_graph import (
    part_crossings,
    part_pairs,
    part_separations,
    reach_of_tests,
)
from mage_modeling.stages import RECIPE, STAGES

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

LAST_PASS = RECIPE.passes[-1].name


async def computed(toy: Toy, files: Mapping[str, str]) -> list[SysmlDocument]:
    """The documents of `files` with every computed pass's written after them, in the recipe's
    order, each stage seeing what the one before it wrote, as the runner's `<pass>/compute`."""
    documents = {path: SysmlDocument(path, text) for path, text in files.items()}
    for one in RECIPE.passes:
        for name in one.stages:
            compute = STAGES[name].compute
            if compute is None:
                continue
            ordered = [documents[path] for path in sorted(documents)]
            written = compute(await toy.tool.facts(ordered), ordered, None)
            documents.update((document.path, document) for document in written)
    return [documents[path] for path in sorted(documents)]


async def rendered(
    toy: Toy, facts: ModelFacts, documents: list[SysmlDocument]
) -> dict[str, RenderedView | str]:
    found: dict[str, RenderedView | str] = {}
    for view in sorted(e.qualified_name for e in facts.elements if e.kind == "view"):
        try:
            found[view] = await toy.tool.render(documents, view)
        except ViewNotRendered as refused:
            found[view] = refused.reason
    return found


async def the_last_pass_checks(toy: Toy, held: frozenset[str]) -> str:
    """The exact checks of the toy's finished model with every input the runner's builders give
    the whole model (every part's pairs, crossings and separations, the reach of the test files,
    the cited texts and the rendered views) and the duties `held`, rendered."""
    documents = await computed(toy, the_toys_finished_model())
    assert await toy.tool.check(documents) == (), "the model is valid"
    facts = await toy.tool.facts(documents)
    frozen = toy.frozen(toy.graph)
    files = toy.run_files
    model_files = frozenset(document.path for document in documents)
    groups = reach_groups(facts, model_files, frozen.code, frozen.tests)
    reader = FsFileReader()
    given = CheckInput(
        problems=(),
        facts=facts,
        kept=frozen.kept,
        code=frozen.code,
        ids_before={},
        part=None,
        own_agent_pieces=frozenset(),
        model_files=model_files,
        pairs=await part_pairs(files, facts, model_files, frozen, only=None),
        tests=frozen.tests,
        held=held,
        test_reach=await reach_of_tests(files, frozen, groups),
        texts={
            path: await reader.read_text(str(toy.index.repository), path)
            for path in sorted(cited_files(facts, frozen.kept))
        },
        rendered=await rendered(toy, facts, documents),
        crossings=await part_crossings(files, facts, model_files, frozen, only=None),
        separations=await part_separations(files, facts, model_files, frozen, only=None),
        graph=await files.code_graph(frozen),
    )
    return render(exact_checks(given))


async def test_with_no_duty_held_the_toys_finished_model_has_no_problem(toy: Toy) -> None:
    assert await the_last_pass_checks(toy, frozenset()) == "0 problems"


async def test_with_the_last_passs_duties_the_toys_finished_model_has_no_problem(
    toy: Toy,
) -> None:
    assert held_in(LAST_PASS)
    assert await the_last_pass_checks(toy, held_in(LAST_PASS)) == "0 problems"
