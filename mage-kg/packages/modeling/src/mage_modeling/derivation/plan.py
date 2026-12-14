"""What the recipe decides of a run, with no port: its passes and stages, and, for a pass, the
duties its checks hold, whether they hold the ties, the crossings and the separations, what
writes the specifications' generated files by then, and whether its stages are computed.
"""

from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass

from mage_core.modelstore import views_projection_pass
from mage_core.runs import DeriveRequest
from mage_core.specs import SpecFile

from mage_modeling.recipe import GenerateInput, Pass, Recipe, RecipeInvalid, Stage, Turn

type Generator = Callable[[GenerateInput], tuple[SpecFile, ...]]


@dataclass(frozen=True)
class Plan:
    """The stages and the recipe of a derivation, and the canonical packaged skill folders no turn
    may list a skill outside."""

    stages: Mapping[str, Stage]
    recipe: Recipe
    skills: Collection[str] = frozenset()

    def held(self, one: Pass) -> frozenset[str]:
        """The duties the checks hold in the pass `one`: what the stages of the passes up to it,
        and its own, give."""
        held: set[str] = set()
        for each in self.recipe.passes:
            held.update(given for name in each.stages for given in self.stages[name].gives)
            if each.name == one.name:
                break
        return frozenset(held)

    def holds_ties(self, one: Pass) -> bool:
        return any(
            turn is not None and turn.ties
            for name in one.stages
            for turn in (self.stages[name].before, self.stages[name].after)
        )

    def holds_crossings(self, one: Pass) -> bool:
        return self._has_turn(one, lambda turn: crosses(turn, is_root=False))

    def holds_separations(self, one: Pass) -> bool:
        return self._has_turn(one, separates)

    def _has_turn(self, one: Pass, wanted: Callable[[Turn], bool]) -> bool:
        return any(
            turn is not None and wanted(turn)
            for name in one.stages
            for turn in (self.stages[name].before, self.stages[name].after)
        )

    def pass_named(self, name: str) -> Pass:
        (found,) = [one for one in self.recipe.passes if one.name == name]
        return found

    def generator(self, one: Pass) -> Generator | None:
        """What writes the specifications' generated files by the pass `one`: the last turn
        that generates, of the stages of the passes up to it and its own."""
        found: Generator | None = None
        for each in self.recipe.passes:
            for name in each.stages:
                stage = self.stages[name]
                for turn in (stage.before, stage.after):
                    if turn is not None and turn.generates is not None:
                        found = turn.generates
            if each.name == one.name:
                break
        return found

    def computed(self, one: Pass) -> bool:
        """Whether the pass's stages are computed: `check_recipe` holds them all of one kind."""
        return all(self.stages[name].compute is not None for name in one.stages)

    def for_request(self, request: DeriveRequest) -> Plan:
        """Return a per-run `Plan` whose recipe is truncated to `request`."""
        if request.until == "views" and request.include_views:
            return self
        truncated = truncated_recipe(self.recipe, request)
        if truncated == self.recipe:
            return self
        return Plan(self.stages, truncated, self.skills)


def truncated_recipe(recipe: Recipe, request: DeriveRequest) -> Recipe:
    """Truncate `recipe` to `request`, preserving the full 8-step recipe when `until == 'views'`
    with views enabled and appending a single `views@<stage>` projection pass for partial runs."""
    if request.until == "views":
        if request.include_views:
            return recipe
        return Recipe(
            tuple(one for one in recipe.passes if one.name != "views" and "views" not in one.stages)
        )
    cutoff = next(
        (
            index
            for index, one in enumerate(recipe.passes)
            if one.name == request.until or request.until in one.stages
        ),
        None,
    )
    if cutoff is None:
        raise RecipeInvalid(f"the recipe has no pass for target stage {request.until!r}")
    semantic = recipe.passes[: cutoff + 1]
    if not request.include_views:
        return Recipe(semantic)
    projection = Pass(views_projection_pass(request.until), ("views",), "root")
    return Recipe((*semantic, projection))


def crosses(turn: Turn, *, is_root: bool) -> bool:
    """Whether a turn's checks hold the crossings of its part's boundary: it is shown the boundary
    (`"boundary"` in its evidence) and its part is not the root, which has none. The one rule of
    the runner and of the toy's replay."""
    return "boundary" in turn.evidence and not is_root


def separates(turn: Turn) -> bool:
    """Whether a turn's checks hold the pairs of its part's pieces that need a reason why they are
    separate pieces: it is shown the pieces before any tie (`"pieces"` in its evidence, no
    `ties`), as the system turn and the cutting turns are. The one rule of the runner and of the
    toy's replay."""
    return "pieces" in turn.evidence and not turn.ties
