"""Every skill reference path named in a stage turn must use `<skill>/references/<file>.md`,
belong to a skill declared on that turn, and exist under `packaged_skills_root()`."""

import re

from mage_infra.skills import packaged_skills_root
from mage_modeling.recipe import Turn
from mage_modeling.stages import STAGES

_BARE_REF = re.compile(r"(?<![a-z0-9-/])references/[a-z0-9-]+\.md\b")
_FULL_REF = re.compile(r"([a-z0-9-]+)/references/([a-z0-9-]+\.md)\b")


def test_every_stage_skill_reference_is_fully_qualified_declared_and_present() -> None:
    root = packaged_skills_root()
    for name, stage in STAGES.items():
        for slot in ("before", "after"):
            turn = getattr(stage, slot)
            if not isinstance(turn, Turn):
                continue
            for source, text in (
                ("instructions", turn.instructions),
                ("rubric", turn.rubric),
                *(("pointers", path) for _, path in turn.pointers),
            ):
                bare = _BARE_REF.findall(text)
                assert not bare, f"{name}.{slot} ({source}) has bare skill ref: {bare}"
                for skill, filename in _FULL_REF.findall(text):
                    assert skill in turn.skills, (
                        f"{name}.{slot} ({source}) names {skill}/references/{filename} "
                        f"outside turn.skills={turn.skills}"
                    )
                    assert (root / skill / "references" / filename).is_file(), (
                        f"missing skill file {skill}/references/{filename}"
                    )
