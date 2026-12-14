"""What the exact checks are given of a model's TLA+ specifications: each part's files, what the
checker read of its module and what its runs gave, with the code graph the ties are held to. No
IO."""

from collections.abc import Mapping
from dataclasses import dataclass, field

from mage_core.index.graph import CodeGraph
from mage_core.specs import SpecFile, SpecProblem, SpecReading, SpecRun


@dataclass(frozen=True)
class PartSpec:
    """One part's specification."""

    part: str  # the part's definition, "Payments::Payments"
    module: str  # the module every check of it runs
    files: tuple[SpecFile, ...]  # its `.tla` and `.cfg` files
    reading: SpecReading | None  # None: the checker could not read the module
    problems: tuple[SpecProblem, ...]  # what the checker reported where it could not
    runs: tuple[SpecRun, ...]  # one for each configuration it was checked under
    deadlines: Mapping[str, float] = field(default_factory=dict[str, float])
    # the deadline each cfg's check was given, in seconds (`checked.deadline_s` of the profile it
    # ran under); a cfg not in it was given its part's deadline of the `full` profile
    again: Mapping[str, tuple[SpecRun, ...]] = field(default_factory=dict[str, tuple[SpecRun, ...]])
    # the runs of a cfg after its first, in order, each without the properties the runs before
    # it found violated (`settle.settle`, ADR 0059); `runs` keeps each cfg's first run
    unchecked: tuple[str, ...] = ()
    # the cfgs a turn's own checks did not check in the round, since its base cfg does not hold
    # (`verdicts.stops_the_others`); the gate and the final checks check every cfg


@dataclass(frozen=True)
class SpecInputs:
    """The specifications of every part that has one."""

    parts: tuple[PartSpec, ...]
    graph: CodeGraph
    texts: Mapping[str, str]  # the text of each kept code file a tie names
    generated: Mapping[str, str]  # the text code would write for each generated path
    test_reach: Mapping[str, Mapping[str, int]] = field(
        default_factory=dict[str, Mapping[str, int]]
    )
    """Test file -> part definition -> the graph's relations between them, counted against every
    part that has a specification (`CheckInput.test_reach` is counted against the parts the cases
    need): whose test file it is, for `spec-test-outcome-missing`."""
