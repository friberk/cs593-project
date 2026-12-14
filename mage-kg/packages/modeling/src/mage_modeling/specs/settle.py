"""Every property of a cfg settled (ADR 0059). No IO.

TLC stops at the first violation, so a run that is violated says nothing of the cfg's other
properties. `settle` runs the cfg again without the properties found violated, until a run holds,
every property but the hold is violated, or the cfg's one deadline for the whole sequence is
spent; what that leaves is `unchecked` (`verdicts.verdicts`). No run is asked to go on past a
violation (TLC's `-continue`): each run of the sequence is a check of its own, with its own trace.
"""

from collections.abc import Awaitable, Callable, Iterable

from mage_core.specs import SpecConfig, SpecRun

from mage_modeling.specs.verdicts import HOLD, culprits

type Check = Callable[[SpecConfig, float], Awaitable[SpecRun]]
"""A run of the part's module under a cfg, given the seconds it may take."""

_CHECKS = ("INVARIANT ", "PROPERTY ")


async def settle(check: Check, config: SpecConfig, deadline_s: float) -> tuple[SpecRun, ...]:
    """The runs of `config`, in order: the first, then, while the last is violated by
    properties the cfg still checks (never the hold alone, which fails the turn), one more without
    them, given what the runs before it left of `deadline_s` (by their own `seconds`)."""
    runs = [await check(config, deadline_s)]
    current = config
    while True:
        last = runs[-1]
        found = set(culprits(last))
        left = deadline_s - sum(run.seconds for run in runs)
        if last.outcome != "violated" or found == {HOLD} or left <= 0:
            break
        if not found & set(checked(current)):
            break  # it names nothing the cfg still checks: no progress to make
        again = without(current, found)
        if again is None:
            break
        current = again
        runs.append(await check(current, left))
    return tuple(runs)


def checked(config: SpecConfig) -> tuple[str, ...]:
    """The properties a cfg checks (its `INVARIANT` and `PROPERTY` lines), the hold included."""
    return tuple(
        line.split(" ", 1)[1].strip()
        for line in config.text.splitlines()
        if line.startswith(_CHECKS)
    )


def without(config: SpecConfig, found: Iterable[str]) -> SpecConfig | None:
    """`config`, of the same name, with the checks of the properties `found` taken out; None when
    it would check nothing but the hold."""
    out = set(found)
    lines = [
        line
        for line in config.text.splitlines(keepends=True)
        if not (line.startswith(_CHECKS) and line.split(" ", 1)[1].strip() in out)
    ]
    again = SpecConfig(config.name, "".join(lines))
    return again if set(checked(again)) - {HOLD} else None
