from collections.abc import Sequence
from dataclasses import FrozenInstanceError, fields, replace
from typing import get_args

import pytest
from mage_core.sysml import ModelFacts, SysmlDocument
from mage_modeling.recipe import (
    EvidenceKind,
    PartRef,
    Pass,
    ReadKind,
    Recipe,
    RecipeInvalid,
    Stage,
    Turn,
    TurnFacts,
    check_recipe,
)
from mage_modeling.specs import SpecInputs
from pydantic import BaseModel


class Result(BaseModel):
    summary: str


def _turn() -> Turn:
    return Turn(
        instructions="do it",
        rubric="is it done",
        result_type=Result,
        writable=lambda part: (part.file,),
        message=lambda part, facts, instruction: f"{part.path}: {instruction} {facts.pieces}",
    )


def _stage(
    name: str, needs: frozenset[str] = frozenset(), gives: frozenset[str] = frozenset()
) -> Stage:
    return Stage(name, needs, gives, before=_turn(), after=None)


SYSTEM = _stage("system", gives=frozenset({"parts"}))
STRUCTURE = _stage("structure", needs=frozenset({"parts"}), gives=frozenset({"ports"}))
CONNECT = _stage("connect", needs=frozenset({"ports"}))
STAGES = {stage.name: stage for stage in (SYSTEM, STRUCTURE, CONNECT)}


def test_a_stage_whose_needs_no_earlier_stage_gives_is_refused():
    with pytest.raises(RecipeInvalid, match="structure needs parts"):
        check_recipe(Recipe((Pass("structure", ("structure",), "every part"),)), STAGES)


def test_a_pass_that_names_an_unknown_stage_is_refused():
    with pytest.raises(RecipeInvalid, match="nothing"):
        check_recipe(Recipe((Pass("first", ("nothing",), "root"),)), STAGES)


def test_two_passes_with_one_name_are_refused():
    recipe = Recipe(
        (Pass("again", ("system",), "root"), Pass("again", ("structure",), "every part"))
    )
    with pytest.raises(RecipeInvalid, match="again"):
        check_recipe(recipe, STAGES)


def test_a_stage_with_neither_turn_is_refused():
    empty = Stage("empty", frozenset(), frozenset(), before=None, after=None)
    with pytest.raises(RecipeInvalid, match="empty"):
        check_recipe(Recipe((Pass("only", ("empty",), "root"),)), {"empty": empty})


def test_a_stage_whose_turn_before_the_pieces_has_ties_is_refused():
    tying = replace(_turn(), ties=True, evidence=("pieces",))
    early = Stage("early", frozenset(), frozenset(), before=tying, after=None)
    with pytest.raises(RecipeInvalid, match=r"early.*before.*pieces.*not modelled yet"):
        check_recipe(Recipe((Pass("only", ("early",), "root"),)), {"early": early})


def test_a_turn_with_ties_and_no_pieces_evidence_is_refused():
    for evidence in ((), ("folders", "boundary")):
        tying = replace(_turn(), ties=True, evidence=evidence)
        late = Stage("late", frozenset(), frozenset(), before=None, after=tying)
        with pytest.raises(RecipeInvalid, match=r"late.*ties.*evidence \"pieces\""):
            check_recipe(Recipe((Pass("only", ("late",), "root"),)), {"late": late})


def test_a_turn_with_ties_and_pieces_evidence_is_accepted():
    tying = replace(_turn(), ties=True, evidence=("folders", "pieces"))
    late = Stage("late", frozenset(), frozenset(), before=None, after=tying)
    check_recipe(Recipe((Pass("only", ("late",), "root"),)), {"late": late})


def test_the_order_system_then_structure_is_accepted():
    check_recipe(
        Recipe(
            (Pass("system", ("system",), "root"), Pass("structure", ("structure",), "every part"))
        ),
        STAGES,
    )


def test_a_pass_with_no_stages_is_refused():
    with pytest.raises(RecipeInvalid, match="pass 'empty' has no stages"):
        check_recipe(Recipe((Pass("empty", (), "root"),)), STAGES)


def test_a_stage_listed_twice_in_one_pass_is_refused():
    with pytest.raises(RecipeInvalid, match="pass 'twice' lists stage 'system' more than once"):
        check_recipe(Recipe((Pass("twice", ("system", "system"), "root"),)), STAGES)


def test_a_need_that_only_a_later_pass_gives_is_refused():
    recipe = Recipe(
        (Pass("structure", ("structure",), "every part"), Pass("system", ("system",), "root"))
    )
    with pytest.raises(RecipeInvalid, match="structure needs parts"):
        check_recipe(recipe, STAGES)


def test_a_need_that_only_a_later_stage_of_the_same_pass_gives_is_refused():
    with pytest.raises(RecipeInvalid, match="structure needs parts"):
        check_recipe(Recipe((Pass("both", ("structure", "system"), "every part"),)), STAGES)


def test_a_need_that_an_earlier_stage_of_the_same_pass_gives_is_accepted():
    check_recipe(Recipe((Pass("both", ("system", "structure"), "every part"),)), STAGES)


def test_a_chain_of_needs_across_several_passes_is_accepted():
    recipe = Recipe(
        (
            Pass("system", ("system",), "root"),
            Pass("structure", ("structure",), "every part"),
            Pass("connect", ("connect",), "every part"),
        )
    )
    check_recipe(recipe, STAGES)


def test_a_stage_that_needs_what_only_it_gives_is_refused():
    selfish = _stage("selfish", needs=frozenset({"x"}), gives=frozenset({"x"}))
    with pytest.raises(RecipeInvalid, match="selfish needs x"):
        check_recipe(Recipe((Pass("only", ("selfish",), "root"),)), {"selfish": selfish})


def test_an_empty_recipe_is_refused():
    with pytest.raises(RecipeInvalid, match="no passes"):
        check_recipe(Recipe(()), STAGES)


def test_the_refusal_names_every_need_that_is_missing_in_sorted_order():
    wants = _stage("wants", needs=frozenset({"b", "a"}))
    with pytest.raises(RecipeInvalid, match="wants needs a, b"):
        check_recipe(Recipe((Pass("only", ("wants",), "root"),)), {"wants": wants})


def test_a_pass_orders_in_waves_and_shares_one_conversation_unless_told_otherwise():
    one = Pass("one", ("system",), "root")
    assert (one.order, one.share_conversation) == ("waves", True)


def test_a_part_ref_cannot_be_changed():
    part = PartRef("Bookshop/Payments", "Bookshop/Payments.sysml", is_root=False)
    with pytest.raises(FrozenInstanceError):
        part.path = "x"  # pyright: ignore[reportAttributeAccessIssue]


def test_a_turn_holds_no_ties_and_no_evidence_and_its_facts_none_unless_given():
    facts = TurnFacts(code_files=(), model_files=(), pieces=())

    assert _turn().ties is False
    assert _turn().evidence == ()
    assert facts.evidence == ""


def test_the_shape_of_the_code_graph_is_a_kind_of_evidence():
    assert "shape" in get_args(EvidenceKind)


def test_a_turn_builds_its_message_and_its_writable_files_from_the_part_and_the_facts():
    part = PartRef("Bookshop/Payments", "Bookshop/Payments.sysml", is_root=False)
    facts = TurnFacts(code_files=("a.py",), model_files=("m.sysml",), pieces=("Gateway",))
    turn = _turn()
    assert turn.writable(part) == ("Bookshop/Payments.sysml",)
    assert turn.message(part, facts, "go") == "Bookshop/Payments: go ('Gateway',)"


def _compute(
    facts: ModelFacts, documents: Sequence[SysmlDocument], specs: SpecInputs | None
) -> Sequence[SysmlDocument]:
    return (SysmlDocument("Bookshop/Views.sysml", "package BookshopViews { }\n"),)


def _computed(name: str) -> Stage:
    return Stage(name, frozenset(), frozenset(), before=None, after=None, compute=_compute)


def test_a_stage_computes_nothing_unless_given():
    assert SYSTEM.compute is None


def test_a_pass_of_computed_stages_at_the_root_is_accepted():
    stages = {**STAGES, "views": _computed("views"), "more": _computed("more")}
    recipe = Recipe((Pass("system", ("system",), "root"), Pass("views", ("views", "more"), "root")))

    check_recipe(recipe, stages)


def test_a_stage_with_a_turn_and_a_compute_is_refused():
    both = replace(SYSTEM, name="both", compute=_compute)
    with pytest.raises(RecipeInvalid, match=r"stage 'both' has a turn and a compute"):
        check_recipe(Recipe((Pass("only", ("both",), "root"),)), {"both": both})


def test_a_stage_with_neither_a_turn_nor_a_compute_says_both_are_missing():
    empty = Stage("empty", frozenset(), frozenset(), before=None, after=None)
    with pytest.raises(RecipeInvalid, match=r"stage 'empty' has neither a turn nor a compute"):
        check_recipe(Recipe((Pass("only", ("empty",), "root"),)), {"empty": empty})


def test_a_pass_that_mixes_computed_stages_and_stages_of_turns_is_refused():
    stages = {**STAGES, "views": _computed("views")}
    with pytest.raises(RecipeInvalid, match=r"pass 'mixed' mixes computed stages and stages of"):
        check_recipe(Recipe((Pass("mixed", ("system", "views"), "root"),)), stages)


def test_a_computed_pass_over_every_part_is_refused():
    stages = {"views": _computed("views")}
    with pytest.raises(RecipeInvalid, match=r"pass 'views' is computed.*scope 'root'"):
        check_recipe(Recipe((Pass("views", ("views",), "every part"),)), stages)


def test_a_turn_built_without_its_hooks_writes_nothing_and_refuses_nothing():
    turn = _turn()

    assert (turn.prepare, turn.scaffolds, turn.refusals) == ((), (), ())


def test_a_turn_built_without_a_condition_always_runs_and_may_change_what_was_published():
    turn = _turn()

    assert turn.runs_when == "always"
    assert turn.keeps is None


def _listing(*skills: str) -> dict[str, Stage]:
    turn = replace(_turn(), skills=skills)
    return {"writes": Stage("writes", frozenset(), frozenset(), before=None, after=turn)}


WRITES = Recipe((Pass("only", ("writes",), "root"),))


def test_a_turn_lists_no_skill_unless_it_is_given_some():
    assert _turn().skills == ()


def test_a_turn_that_lists_a_vendored_skill_is_accepted():
    check_recipe(
        WRITES, _listing("mage-spec-generation"), skills=frozenset({"mage-spec-generation"})
    )


def test_a_turn_that_lists_a_skill_that_is_no_vendored_folder_is_refused():
    with pytest.raises(RecipeInvalid, match=r"writes.*'spec_generation'.*not a skill"):
        check_recipe(
            WRITES, _listing("spec_generation"), skills=frozenset({"mage-spec-generation"})
        )


def test_a_turn_that_lists_a_skill_is_refused_when_no_skill_is_known():
    with pytest.raises(RecipeInvalid, match=r"writes.*'mage-spec-generation'.*not a skill"):
        check_recipe(WRITES, _listing("mage-spec-generation"))


# --- what a turn reads (D2, gap A): a direct turn is given whatever its texts tell it to read -----


@pytest.mark.parametrize(
    ("evidence", "reads", "missing"),
    [
        (("documents",), (), "documents"),
        (("tests",), (), "own tests"),
        (("specification",), ("documents",), "own tests"),
    ],
)
def test_a_turn_whose_evidence_lists_files_it_does_not_read_is_refused(
    evidence: tuple[EvidenceKind, ...], reads: tuple[ReadKind, ...], missing: str
) -> None:
    listing = replace(_turn(), evidence=evidence, reads=reads)
    late = Stage("late", frozenset(), frozenset(), before=None, after=listing)
    with pytest.raises(RecipeInvalid, match=rf"late.*evidence lists.*reads {missing!r}"):
        check_recipe(Recipe((Pass("only", ("late",), "root"),)), {"late": late})


def test_a_turn_that_reads_what_its_evidence_lists_is_accepted() -> None:
    for evidence, reads in (
        (("documents",), ("documents",)),
        (("tests",), ("own tests",)),
        (("tests",), ("tests",)),  # every test file holds the part's own
        (("specification",), ("own tests",)),
    ):
        listing = replace(_turn(), evidence=evidence, reads=reads)
        late = Stage("late", frozenset(), frozenset(), before=None, after=listing)
        check_recipe(Recipe((Pass("only", ("late",), "root"),)), {"late": late})


def test_a_turn_reads_nothing_beyond_its_code_unless_told() -> None:
    assert _turn().reads == ()
    assert get_args(ReadKind) == ("documents", "tests", "own tests")


# --- no inline skill files on Turn ----------------------------------------------------------------


def test_a_turn_carries_no_skill_files_field() -> None:
    assert "skill_files" not in {field.name for field in fields(Turn)}


# --- Turn.pointers -------------------------------------------------------------------------------


def test_turn_pointers_are_accepted_when_valid_and_keep_turn_hashable() -> None:
    turn = replace(
        _turn(),
        skills=("mage-spec-generation",),
        pointers=(("spec-premise-unreached", "mage-spec-generation/references/properties.md"),),
    )
    stage = Stage("spec", frozenset(), frozenset(), before=None, after=turn)
    check_recipe(
        Recipe((Pass("only", ("spec",), "root"),)),
        {"spec": stage},
        skills=("mage-spec-generation",),
    )
    assert hash(turn) == hash(replace(turn))


@pytest.mark.parametrize(
    ("skills", "pointers", "match"),
    [
        (
            ("mage-spec-generation",),
            (
                ("spec-premise-unreached", "mage-spec-generation/references/properties.md"),
                ("spec-premise-unreached", "mage-spec-generation/references/faults-and-bounds.md"),
            ),
            "duplicate",
        ),
        (
            ("mage-spec-generation",),
            (("not-a-problem-code", "mage-spec-generation/references/properties.md"),),
            "problem code",
        ),
        (
            ("mage-spec-generation",),
            (("spec-premise-unreached", "mage-code-analysis/references/shared-state.md"),),
            "skills",
        ),
        (
            ("mage-spec-generation",),
            (("spec-premise-unreached", "references/properties.md"),),
            "pointer path",
        ),
        (
            ("mage-spec-generation",),
            (("spec-premise-unreached", "mage-spec-generation/references/../SKILL.md"),),
            "pointer path",
        ),
        (
            ("mage-spec-generation",),
            (("spec-premise-unreached", "mage-spec-generation/references/properties.txt"),),
            "pointer path",
        ),
    ],
)
def test_invalid_turn_pointers_are_refused(
    skills: tuple[str, ...],
    pointers: tuple[tuple[str, str], ...],
    match: str,
) -> None:
    turn = replace(_turn(), skills=skills, pointers=pointers)  # type: ignore[arg-type]
    stage = Stage("spec", frozenset(), frozenset(), before=None, after=turn)
    with pytest.raises(RecipeInvalid, match=match):
        check_recipe(
            Recipe((Pass("only", ("spec",), "root"),)),
            {"spec": stage},
            skills=skills,
        )
