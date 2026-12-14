"""The specification turn and the canonical derivation skills it lists (ADR 0050, ADR 0065,
ADR 0067).

The names the turn lists are held to the packaged folder through `check_recipe`, and all packaged
derivation skills (`mage-spec-generation`, `mage-code-analysis`, `mage-sysml-v2`) are held free of
foreign upstream tool or file artifacts while keeping honest warnings against forbidden TLA+
keywords such as `LiveSpec`, `WF_`, `SF_`, `SYMMETRY`, and `VIEW`.
"""

import pytest
from mage_infra.skills import canonical_skill_names, packaged_skills_root
from mage_modeling.recipe import RecipeInvalid, check_recipe
from mage_modeling.stages import RECIPE, STAGES
from mage_modeling.stages.specification import SPECIFICATION

assert SPECIFICATION.after is not None
TURN = SPECIFICATION.after

DERIVATION_SKILLS = ("mage-spec-generation", "mage-code-analysis", "mage-sysml-v2")
FOREIGN_ARTIFACTS = (
    "file:line",
    "base.tla",
    "MC.tla",
    "Trace.tla",
    "gh issue",
    "specular",
    "Task subagents",
    "Subagents may be used",
    "modeling-brief.md",
    "analysis-report.md",
    "persistent-findings.md",
    "instrumentation-spec.md",
    "brief-coverage.md",
    "MC_hunt_",
    "grep -rn",
    "sysml -validate",
    "check_model",
)
SPECIFICATION_REFERENCES = (
    "mage-spec-generation/references/writing-a-fill.md",
    "mage-spec-generation/references/faults-and-bounds.md",
    "mage-spec-generation/references/properties.md",
    "mage-spec-generation/references/counterexample-triage.md",
    "mage-code-analysis/references/deciding-what-to-specify.md",
    "mage-code-analysis/references/shared-state.md",
    "mage-code-analysis/references/messages-between-parts.md",
    "mage-code-analysis/references/state-machines.md",
)


def test_the_recipe_is_accepted_with_the_packaged_skills_and_refused_without() -> None:
    check_recipe(RECIPE, STAGES, skills=canonical_skill_names())
    with pytest.raises(RecipeInvalid, match="specification"):
        check_recipe(RECIPE, STAGES)


def test_derivation_skills_contain_no_foreign_upstream_artifacts() -> None:
    root = packaged_skills_root()
    hits: list[str] = []
    for skill in DERIVATION_SKILLS:
        for md in sorted((root / skill).rglob("*.md")):
            body = "\n".join(
                line
                for line in md.read_text(encoding="utf-8").splitlines()
                if not line.startswith("Sourced/adapted from:")
            )
            lowered = body.lower()
            for artifact in FOREIGN_ARTIFACTS:
                if artifact.lower() in lowered:
                    hits.append(f"{md.relative_to(root)} -> {artifact}")
    assert hits == []


def test_specification_turn_advertises_and_points_to_all_first_party_references() -> None:
    assert set(TURN.skills) <= set(canonical_skill_names())
    root = packaged_skills_root()
    for skill in TURN.skills:
        assert (root / skill / "SKILL.md").is_file()
    for rel in SPECIFICATION_REFERENCES:
        assert (root / rel).is_file(), f"missing skill reference {rel}"
        assert f"`{rel}`" in TURN.instructions
