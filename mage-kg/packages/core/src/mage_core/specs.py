"""The TLA+ specification port: read a module's declarations and check it with a model checker
(plan "Taming the turns", group 4).

A specification is a set of `.tla` and `.cfg` files kept in the model's store beside the `.sysml`
files, so they travel as the same kind of document. The port names no checker: an adapter in
`mage_infra` is the judge (SANY reads a module, TLC checks it). No IO.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from mage_core.errors import DomainError
from mage_core.sysml import SysmlDocument

type SpecFile = SysmlDocument
"""A file of a specification: its path in the model's store and its text, as any model file."""

SPEC_SUFFIXES: tuple[str, ...] = (".tla", ".cfg", ".trace.json", ".open.json")
"""The files a published model keeps beside its `.sysml` ones: a module, a configuration, a
trace (`Specifications.trace.json`, a verdict's counterexample), and a record of what a turn left
open (`<part path>.<turn>.open.json`, `mage_modeling.owed`, `mtk-dq6.55`)."""


@dataclass(frozen=True)
class SpecOperator:
    """An operator a module defines, with the variables and operators its body names.

    Only the module's own definitions count: an operator of a module it extends (`<`, `+`,
    `Cardinality`), an instance's copy (`Leaf!Step`) and a `LET`'s definition are no call (a
    `LET`'s body counts as the body of the operator that holds it). A variable counts wherever it
    is declared, so an operator of `<N>.tla` reads and writes the variables of the `<N>State` it
    extends. A variable that is only primed (`x' = 0`) is a write and no read;
    one named unprimed anywhere in the body (`x' = x + 1`, `UNCHANGED x`, the subscript of
    `[][Next]_x`) is a read.

    `level` is the level SANY gives the definition: 0 a constant, 1 a state predicate (an
    invariant), 2 an action, 3 a temporal formula (a property). It follows what the body names,
    an instance's copy included, so `Leaf_P == Leaf!P` has the level of the leaf's `P`. `None`:
    not read (a reading built by hand).

    What a specification's obligations read of shared state (rulings R43), each empty, 0 or
    `None` when not read:

    - `equals`: each variable the body sets equal to a value unprimed (`x = e`, as an initial
      predicate does), with the constant `e` is a function over (`[p \\in S |-> …]` gives `S`),
      else `None`;
    - `flows`: for each variable the body gives a new value (`x' = e`, `x' \\in e`), each variable
      `e` reads unprimed, as `(x, read)`; an `UNCHANGED` gives none;
    - `binds`: the most names the body binds at once, along its deepest nesting of quantifiers,
      set and function constructors (`\\A a, b \\in S` binds two, and so does
      `\\A a \\in S : \\E b \\in S`); an operator's own parameters are not counted;
    - `elements`: when the body is a set written out (`{a, b}`), how many it lists.
    """

    name: str
    arity: int
    line: int  # where its definition begins, from 1
    reads: frozenset[str]  # the variables its body names without a prime
    writes: frozenset[str]  # the variables its body primes
    calls: frozenset[str]  # the operators of this module it names
    level: int | None = None  # SANY's level of the definition, 0 to 3
    equals: frozenset[tuple[str, str | None]] = frozenset()
    flows: frozenset[tuple[str, str]] = frozenset()
    binds: int = 0
    elements: int | None = None


@dataclass(frozen=True)
class SpecReading:
    """A module's declarations, read as data."""

    module: str
    extends: tuple[str, ...]
    constants: tuple[str, ...]
    variables: tuple[str, ...]
    operators: tuple[SpecOperator, ...]


@dataclass(frozen=True)
class SpecProblem:
    """An error of the checker in one file of a specification."""

    path: str
    line: int
    message: str


@dataclass(eq=False)
class SpecInvalid(DomainError):
    """A module the checker cannot read, so its declarations cannot be given."""

    problems: tuple[SpecProblem, ...]


@dataclass(frozen=True)
class SpecConfig:
    """A configuration file of a module: its name (the `.cfg` file's stem) and its text."""

    name: str
    text: str


@dataclass(frozen=True)
class TraceStep:
    """One state of a counterexample: the action taken and the value of each variable.

    The first state's action is `Initial predicate`, as TLC labels it; a later one's is the bare
    name of the action taken (`IssueInvoice_takeRequest`, never its arguments). A behaviour that
    ends by stuttering ends with a step `Stuttering` in the state before it, and one that ends in a
    loop with the step back to the state it returns to, labelled by the action that leads there.

    A value is TLC's JSON of it (`-dumpTrace json`) as compact text: `0`, `true`, `"a"`,
    `[1,2,3]`, `{"req":"r1"}`. That loses what JSON cannot tell apart: a set and a sequence are
    both an array (`{1, 2}` and `<<1, 2>>` are both `[1,2]`), a string and a model value both a
    string (`"a1"`), and a record and a function both an object (`[a |-> 1]` and `a :> 1` are
    both `{"a":1}`).
    """

    action: str
    state: Mapping[str, str]


@dataclass(frozen=True)
class SpecLogContext:
    """Owning run and piece identity for raw specification checker logs (no IO)."""

    run_id: str
    piece_slug: str
    run_dir: Path | None = None


@dataclass(frozen=True)
class SpecRun:
    """One check of a module under one configuration.

    - `outcome`: `holds` (TLC ended with no error), `violated`, `incomplete` (stopped at the
      deadline: the counts are those reached) or `error` (the module could not be checked; `message`
      says why).
    - `violated` and `kind` name the property that did not hold and its class (TLC's: a
      `PROPERTY []P` it checks as an invariant is an `invariant`); both `None` unless `violated`.
      A broken temporal property is the one TLC names, or the ones it names, joined by ", "; only
      where TLC names none is it the configuration's `PROPERTY` names, joined the same way.
      `trace` is the counterexample, from the initial state, and empty unless `violated`: a run
      TLC says is violated whose counterexample cannot be read whole is an `error`.
    - `error_trace` holds any partial/counterexample steps parsed from TLC's `-tool` messages when
      `outcome == "error"` (e.g. evaluation failure mid-trace or missing `trace.json`), keeping
      `trace` empty for non-`violated` outcomes.
    - `coverage` maps each action of `Next` to the count TLC gives it (the second figure of its
      `distinct:total`, the times it was taken); an action never enabled is 0.
    - `states` and `distinct` are the states generated and the distinct ones found; `depth` is the
      depth TLC reports, which for a violated run can be less than the trace's length (a
      trace that ends in a state seen before); with none reported, the trace's length.
    """

    config: str
    outcome: Literal["holds", "violated", "incomplete", "error"]
    violated: str | None  # the property that did not hold; None unless `violated`
    kind: Literal["invariant", "action property", "temporal property"] | None
    trace: tuple[TraceStep, ...]
    coverage: Mapping[str, int]  # each named action to the number of times it was taken
    states: int
    distinct: int
    depth: int
    seconds: float
    message: str
    error_trace: tuple[TraceStep, ...] = ()


class SpecChecker(Protocol):
    async def read(self, files: Sequence[SpecFile], module: str) -> SpecReading:
        """The declarations of `module`. Raises `SpecInvalid` for a module with errors."""
        ...

    async def check(
        self,
        files: Sequence[SpecFile],
        module: str,
        config: SpecConfig,
        *,
        deadline_s: float,
        log_context: SpecLogContext | None = None,
    ) -> SpecRun:
        """Check `module` under `config`, in a folder of its own, within `deadline_s` seconds."""
        ...
