"""The stages of a derivation and the recipe that orders them (spec sections 9.1b, 10 and 11)."""

from collections.abc import Mapping

from mage_modeling.recipe import Pass, Recipe, Stage
from mage_modeling.stages.behavior import BEHAVIOR
from mage_modeling.stages.requirements import REQUIREMENTS
from mage_modeling.stages.specification import SPECIFICATION
from mage_modeling.stages.structure import STRUCTURE
from mage_modeling.stages.system import SYSTEM
from mage_modeling.stages.verdicts import VERDICTS
from mage_modeling.stages.verification import VERIFICATION
from mage_modeling.stages.views import VIEWS

STAGES: Mapping[str, Stage] = {
    "system": SYSTEM,
    "structure": STRUCTURE,
    "behavior": BEHAVIOR,
    "verification": VERIFICATION,
    "requirements": REQUIREMENTS,
    "specification": SPECIFICATION,
    "verdicts": VERDICTS,
    "views": VIEWS,
}

RECIPE = Recipe(
    (
        Pass("system", ("system",), "root"),
        Pass("structure", ("structure",), "every part"),
        Pass(
            "behavior", ("behavior",), "every part", order="all at once", share_conversation=False
        ),
        Pass(
            "verification",
            ("verification",),
            "every part",
            order="all at once",
            share_conversation=False,
        ),
        Pass("requirements", ("requirements",), "root", share_conversation=False),
        Pass(
            "specification",
            ("specification",),
            "every part",
            order="waves",
            share_conversation=False,
        ),
        Pass("verdicts", ("verdicts",), "root"),
        Pass("views", ("views",), "root"),
    )
)

__all__ = [
    "BEHAVIOR",
    "RECIPE",
    "REQUIREMENTS",
    "SPECIFICATION",
    "STAGES",
    "STRUCTURE",
    "SYSTEM",
    "VERDICTS",
    "VERIFICATION",
    "VIEWS",
]
