"""Test support for the `SpecChecker` port: an in-memory fake and the contract every checker meets.

Each adapter's tests subclass `SpecCheckerContract` as `Test<Adapter>Contract` and override the
`checker` fixture. The contract's modules are `FIXTURES`: four tiny TLA+ modules, each with a
configuration, written so that the real SANY and TLC give the answers the contract states
(checked against the `tla2tools.jar` that ships with `mage_infra`, ADR 0057).

`FakeSpecChecker.read` reads, with regular expressions, the forms the generator writes (see its
docstring), so that the tests of the pure tasks and of the runner need no JVM. A fake that has been
registered answers (`answer`, `refuse`) gives them back; `register_fixture_answers` registers the
real tool's answers for `FIXTURES`, which is how the contract holds the registry to reality.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import PurePosixPath
from typing import Literal

import pytest

from mage_core.specs import (
    SpecChecker,
    SpecConfig,
    SpecFile,
    SpecInvalid,
    SpecLogContext,
    SpecOperator,
    SpecProblem,
    SpecReading,
    SpecRun,
    TraceStep,
)
from mage_core.sysml import SysmlDocument


@dataclass(frozen=True)
class SpecFixture:
    """A module of the contract: its files and one configuration to check it under."""

    module: str
    files: tuple[SpecFile, ...]
    config: SpecConfig


COUNTER = """---- MODULE Counter ----
EXTENDS Naturals
CONSTANTS Limit
VARIABLES count

Init == count = 0

Inc == /\\ count < Limit
       /\\ count' = count + 1

Reset == count' = 0

Next == Inc

Spec == Init /\\ [][Next]_count

InBounds == count <= Limit
====
"""

VIOLATED = """---- MODULE Violated ----
EXTENDS Naturals
VARIABLES x

Init == x = 0

Step == x' = x + 1

Next == Step

Spec == Init /\\ [][Next]_x

Small == x < 1
====
"""

UNTAKEN = """---- MODULE Untaken ----
EXTENDS Naturals
VARIABLES x

Init == x = 0

Go == /\\ x < 2
      /\\ x' = x + 1

Never == /\\ x > 5
         /\\ x' = 0

Next == Go \\/ Never

Spec == Init /\\ [][Next]_x
====
"""

BROKEN = """---- MODULE Broken ----
EXTENDS Naturals
VARIABLES x

Init == x = 0

Next == x' = y + 1

Spec == Init /\\ [][Next]_x
====
"""


LAYERED_STATE = """---- MODULE LayeredState ----
EXTENDS Naturals
VARIABLES step
====
"""

LAYERED = """---- MODULE Layered ----
EXTENDS LayeredState

Init == step = 0

Advance == step' = step + 1

Next == Advance
====
"""
"""A module whose variable is declared in the module it extends, as a generated `<N>.tla` over its
`<N>State`: the variable is not the module's own, and its operators still read and write it."""

LEVELS = """---- MODULE Levels ----
EXTENDS Naturals
VARIABLES x

Two == 2

Positive == x >= 0

Inc == x' = x + 1

Grows == [][x' >= x]_x

Ever == <>(x > Two)

Settles == Ever
====
"""

ALIASES = """---- MODULE Aliases ----
EXTENDS Naturals
VARIABLES y

L == INSTANCE Levels WITH x <- y

L_Positive == L!Positive

L_Grows == L!Grows
====
"""
"""A module of each level SANY gives a definition (0 a constant, 1 a state predicate, 2 an action,
3 a temporal formula), and one that states two of them again through an instance, as a
composition states a leaf's properties: the copy has the level of what it names."""


SHARED = """---- MODULE Shared ----
EXTENDS Naturals
CONSTANTS Inst
VARIABLES counter, phase, issued

Init == /\\ counter = 0
        /\\ phase = [p \\in Inst |-> 0]
        /\\ issued = {}

Store(p) == /\\ counter' = phase[p] + 1
            /\\ phase' = [phase EXCEPT ![p] = counter]
            /\\ UNCHANGED issued

Issue(p) == /\\ issued' = issued \\cup {<<p, counter>>}
            /\\ UNCHANGED <<counter, phase>>

Two == {"a", "b"}

Unique == \\A a, b \\in issued : a[2] = b[2] => a = b

Nested == \\A a \\in issued : \\E b \\in issued : a = b

Positive == \\A i \\in issued : i[2] > 0
====
"""
"""A module of shared state, in the forms a Fill writes (rulings R43): a variable set to a value
and one set to a function over a constant in its initial predicate; writes whose new values read
other variables; a set written out; and properties that bind one name, or two at once."""


def _fixture(module: str, text: str, config: str) -> SpecFixture:
    return SpecFixture(
        module,
        (SysmlDocument(f"{module}.tla", text),),
        SpecConfig(module, f"SPECIFICATION Spec\n{config}"),
    )


FIXTURES: Mapping[str, SpecFixture] = {
    "Counter": _fixture("Counter", COUNTER, "CONSTANT Limit = 3\nINVARIANT InBounds\n"),
    "Violated": _fixture("Violated", VIOLATED, "INVARIANT Small\n"),
    "Untaken": _fixture("Untaken", UNTAKEN, ""),
    "Broken": _fixture("Broken", BROKEN, ""),
    "Layered": SpecFixture(
        "Layered",
        (
            SysmlDocument("specs/LayeredState.tla", LAYERED_STATE),
            SysmlDocument("specs/Layered.tla", LAYERED),
        ),
        SpecConfig("Layered", "INIT Init\nNEXT Next\n"),
    ),
    "Aliases": SpecFixture(
        "Aliases",
        (
            SysmlDocument("specs/Levels.tla", LEVELS),
            SysmlDocument("specs/Aliases.tla", ALIASES),
        ),
        SpecConfig("Aliases", ""),
    ),
    "Shared": _fixture("Shared", SHARED, ""),
}
"""The contract's four modules, each with one configuration (named for the module). Their answers
under the real SANY and TLC (the jar that ships with `mage_infra`):

- `Counter` holds, over four states, and has six operators whose reads, writes and calls the
  contract pins (`Reset` writes `count` and reads nothing: a primed variable is a write only);
- `Violated` breaks the invariant `Small` after one step: a trace of two states, depth 2;
- `Untaken` holds, and its action `Never` is never enabled (coverage 0);
- `Broken` is refused by SANY: `y` is an unknown operator at line 7;
- `Layered` extends `LayeredState`, whose variable its operators read and write;
- `Aliases` states two operators of `Levels` again through an instance, each at the level of the
  operator it names (it is only read, never checked);
- `Shared` is only read: what its operators set variables equal to, what flows into each write,
  the names they bind and the set it writes out (rulings R43)."""


_COMMENTS_AND_STRINGS = re.compile(r'\(\*.*?\*\)|\\\*[^\n]*|"(?:[^"\\\n]|\\.)*"', re.DOTALL)
_MODULE = re.compile(r"^-{4,}\s*MODULE\s+(\w+)\s*-{4,}\s*$")
_LIST = re.compile(r"^(EXTENDS|CONSTANT|VARIABLE)S?\s+(.*)$")
_DEFINITION = re.compile(r"^([A-Za-z_]\w*)(?:\(([^)]*)\))?\s*==(.*)$")
_NAME = re.compile(r"(?<![\w\\.!])([A-Za-z_]\w*)('?)")
_SUBSCRIPT = re.compile(r"(\]|>>)_")
_INSTANCE = re.compile(r"^\s*INSTANCE\s+(\w+)")
_INSTANCE_REF = re.compile(r"(?<![\w\\.!])([A-Za-z_]\w*)!([A-Za-z_]\w*)")
_TEMPORAL = re.compile(r"\[\]|(?<!<)<>(?!>)|~>|\bWF_|\bSF_|\\EE|\\AA")
_ACTION = re.compile(r"'|\bUNCHANGED\b")
_ACTIONS_OF_A_STEP = ("ModelNext", "AgentNext", "EnvNext")


def _declared_variables(text: str, kind: str = "VARIABLE") -> list[str]:
    lines = _COMMENTS_AND_STRINGS.sub(_blanked, text).split("\n")
    listed = (_LIST.match(line) for line in lines)
    return [
        name
        for found in listed
        if found and found.group(1) == kind
        for name in _names(found.group(2))
    ]


_EQUALS = re.compile(r"(?<![\w'!.])([A-Za-z_]\w*)\s*=(?![=<>])")
_WRITE = re.compile(r"(?<![\w!.])([A-Za-z_]\w*)'\s*(?:=(?![=<>])|\\in\b)")
_FUNCTION = re.compile(r"\s*\[\s*\w+\s*\\in\s*([A-Za-z_]\w*)\s*\|->")
_BINDERS = re.compile(
    r"\\[AE]\s+([\w\s,]+?)\s*(?:\\in\b|:)|[\[{]\s*([\w\s,]+?)\s*\\in\b|:\s*(\w+)\s*\\in\b"
)
_OPEN, _CLOSE = "([{", ")]}"


def _value_end(body: str, start: int) -> int:
    """Where the value that starts at `start` ends: the next `/\\` or `\\/`, `THEN`, `ELSE` or
    closing bracket outside any bracket of its own, else the body's end."""
    depth = 0
    at = start
    while at < len(body):
        char = body[at]
        if char in _OPEN or body.startswith("<<", at):
            depth += 1
            at += 2 if char == "<" else 1
            continue
        if char in _CLOSE or body.startswith(">>", at):
            if depth == 0:
                return at
            depth -= 1
            at += 2 if char == ">" else 1
            continue
        if depth == 0 and (
            body.startswith("/\\", at)
            or body.startswith("\\/", at)
            or re.match(r"\b(THEN|ELSE)\b", body[at:])
        ):
            return at
        at += 1
    return len(body)


def _shared_facts(
    body: str, parameters: set[str], variables: set[str], constants: set[str]
) -> tuple[frozenset[tuple[str, str | None]], frozenset[tuple[str, str]], int, int | None]:
    """`equals`, `flows`, `binds` and `elements` of a body, read from its text (see
    `FakeSpecChecker`)."""
    equals: set[tuple[str, str | None]] = set()
    for found in _EQUALS.finditer(body):
        if found.group(1) in variables:
            function = _FUNCTION.match(body, found.end())
            domain = function.group(1) if function and function.group(1) in constants else None
            equals.add((found.group(1), domain))
    flows: set[tuple[str, str]] = set()
    for found in _WRITE.finditer(body):
        if found.group(1) not in variables:
            continue
        value = body[found.end() : _value_end(body, found.end())]
        for name, primed in _NAME.findall(value):
            if name in variables and name not in parameters and not primed:
                flows.add((found.group(1), name))
    binds = sum(
        len(_names(next(g for g in found.groups() if g is not None)))
        for found in _BINDERS.finditer(body)
    )
    stripped = body.strip()
    elements = None
    if stripped.startswith("{") and _value_end(stripped, 1) == len(stripped) - 1:
        inner = stripped[1:-1]
        elements = 0 if not inner.strip() else _top_level_commas(inner) + 1
    return frozenset(equals), frozenset(flows), binds, elements


def _top_level_commas(text: str) -> int:
    depth = 0
    commas = 0
    for char in text:
        if char in _OPEN:
            depth += 1
        elif char in _CLOSE:
            depth -= 1
        elif char == "," and depth == 0:
            commas += 1
    return commas


def _blanked(match: re.Match[str]) -> str:
    return re.sub(r"[^\n]", " ", match.group())


def _names(text: str) -> list[str]:
    return [name.strip() for name in text.split(",") if name.strip()]


def _operator(
    name: str,
    params: str | None,
    line: int,
    body: str,
    variables: set[str],
    defined: set[str],
    constants: set[str],
) -> SpecOperator:
    parameters = set(_names(params or ""))
    reads: set[str] = set()
    writes: set[str] = set()
    calls: set[str] = set()
    for found, primed in _NAME.findall(_SUBSCRIPT.sub(r"\1 ", body)):
        if found in parameters:
            continue
        if found in variables:
            (writes if primed else reads).add(found)
        elif found in defined:
            calls.add(found)
    arity = len(parameters) if params else 0
    equals, flows, binds, elements = _shared_facts(body, parameters, variables, constants)
    return SpecOperator(
        name,
        arity,
        line,
        frozenset(reads),
        frozenset(writes),
        frozenset(calls),
        equals=equals,
        flows=flows,
        binds=binds,
        elements=elements,
    )


def _own_level(body: str, operator: SpecOperator) -> int:
    """The level of a body by what it writes itself: a temporal operator, then a prime or an
    `UNCHANGED`, then a variable."""
    if _TEMPORAL.search(body):
        return 3
    if operator.writes or _ACTION.search(body):
        return 2
    return 1 if operator.reads else 0


@dataclass
class FakeSpecChecker:
    """A `SpecChecker` with no JVM.

    **`read`** reads the forms the generator writes, by regular expression: the `MODULE` line;
    `EXTENDS`, `CONSTANTS` and `VARIABLES` at column 0 (one line each; they may repeat); and
    operator definitions `name(params) ==` at column 0, whose body runs on to the first blank or
    unindented line. Comments and strings count for nothing. An operator's reads are the variables
    its body names without a prime, its writes those it primes (so a variable only primed is no
    read), and its calls the operators this module defines that it names (itself included). The
    variables counted are those declared in any of the given files, as a module that extends
    another reads and writes its variables; `variables` lists only the module's own. A name after
    `!` is an instance's operator and no call. An operator's level is 3 when its body writes a
    temporal operator (`[]`, `<>`, `~>`, `WF_`, `SF_`), else 2 when it primes or writes
    `UNCHANGED`, else 1 when it reads a variable, else 0, and at least the level of each operator
    it calls and of each instance's operator it names (`L!P`, read from the module `L ==
    INSTANCE` names, or a module that one extends); `L == INSTANCE M` itself is no operator.
    What the obligations read of shared state is read from the text too: `equals` from each
    `x = e` of a declared variable (the domain when `e` starts `[p \\in S |->` with `S` a declared
    constant); `flows` from each `x' = e` or `x' \\in e`, whose value runs to the next `/\\`,
    `\\/`, `THEN`, `ELSE` or closing bracket outside its own brackets; `binds` as every name
    `\\A`, `\\E`, `[p \\in`, `{x \\in` and `: x \\in` bind in the body, added up (the deepest
    nesting, for the forms a Fill writes, where binders nest rather than stand side by side); and
    `elements` from a body that is one `{…}`, by its commas outside inner brackets.
    A module the fake cannot find, or whose first line is no `MODULE` line, is `SpecInvalid`, and so
    is one registered with `refuse`.

    **`check`** gives the run registered for the module and the configuration's name with
    `answer`. With none registered, a module that `read` accepts holds, with each action that
    `ModelNext`, `AgentNext` and `EnvNext` call covered once; one it refuses ends in `error`.
    The deadline and the configuration's text are not read.
    """

    answers: dict[tuple[str, str], SpecRun] = field(default_factory=dict[tuple[str, str], SpecRun])
    refused: dict[str, tuple[SpecProblem, ...]] = field(
        default_factory=dict[str, tuple[SpecProblem, ...]]
    )
    log_contexts: list[tuple[str, str, SpecLogContext | None]] = field(
        default_factory=list[tuple[str, str, SpecLogContext | None]],
        compare=False,
        repr=False,
    )

    def answer(self, module: str, config: str, run: SpecRun) -> None:
        self.answers[module, config] = run

    def refuse(self, module: str, *problems: SpecProblem) -> None:
        self.refused[module] = problems

    async def read(self, files: Sequence[SpecFile], module: str) -> SpecReading:
        if module in self.refused:
            raise SpecInvalid(self.refused[module])
        return self._read(files, module, frozenset())

    def _read(self, files: Sequence[SpecFile], module: str, seen: frozenset[str]) -> SpecReading:
        path = f"{module}.tla"
        file = next((f for f in files if PurePosixPath(f.path).name == path), None)
        if file is None:
            raise SpecInvalid((SpecProblem(path, 1, f"module {module} is not among the files"),))
        original = file.text.split("\n")
        lines = _COMMENTS_AND_STRINGS.sub(_blanked, file.text).split("\n")
        header = _MODULE.match(lines[0])
        if header is None or header.group(1) != module:
            raise SpecInvalid((SpecProblem(file.path, 1, f"no `MODULE {module}` line"),))
        lists: dict[str, list[str]] = {"EXTENDS": [], "CONSTANT": [], "VARIABLE": []}
        definitions: list[tuple[str, str | None, int, str]] = []
        for number, line in enumerate(lines, 1):
            listed = _LIST.match(line)
            if listed:
                lists[listed.group(1)].extend(_names(listed.group(2)))
            definition = _DEFINITION.match(line)
            if definition:
                body = [definition.group(3)]
                for following, text in zip(lines[number:], original[number:], strict=False):
                    if not text.strip() or not text[0].isspace():
                        break
                    body.append(following)
                definitions.append(
                    (definition.group(1), definition.group(2), number, " ".join(body))
                )
        instances = {
            name: found.group(1)
            for name, _, _, body in definitions
            if (found := _INSTANCE.match(body))
        }
        definitions = [d for d in definitions if d[0] not in instances]
        variables = {name for f in files for name in _declared_variables(f.text)}
        constants = {name for f in files for name in _declared_variables(f.text, "CONSTANT")}
        defined = {name for name, _, _, _ in definitions}
        operators = [
            _operator(name, params, number, body, variables, defined, constants)
            for name, params, number, body in definitions
        ]
        bodies = {name: body for name, _, _, body in definitions}
        levels = {op.name: _own_level(bodies[op.name], op) for op in operators}
        for op in operators:
            for instance, name in _INSTANCE_REF.findall(bodies[op.name]):
                if instance in instances:
                    named = self._levels(files, instances[instance], seen | {module}).get(name, 0)
                    levels[op.name] = max(levels[op.name], named)
        changed = True
        while changed:  # a call has at least the level of what it calls
            changed = False
            for op in operators:
                level = max([levels[op.name], *(levels[c] for c in op.calls)])
                if level != levels[op.name]:
                    levels[op.name], changed = level, True
        return SpecReading(
            module=module,
            extends=tuple(lists["EXTENDS"]),
            constants=tuple(lists["CONSTANT"]),
            variables=tuple(lists["VARIABLE"]),
            operators=tuple(replace(op, level=levels[op.name]) for op in operators),
        )

    def _levels(
        self, files: Sequence[SpecFile], module: str, seen: frozenset[str]
    ) -> dict[str, int]:
        """The level of each operator `module` defines or has from a module it extends."""
        if module in seen or not any(PurePosixPath(f.path).stem == module for f in files):
            return {}
        reading = self._read(files, module, seen)
        found: dict[str, int] = {}
        for extended in reading.extends:
            found |= self._levels(files, extended, seen | {module})
        return found | {op.name: op.level or 0 for op in reading.operators}

    async def check(
        self,
        files: Sequence[SpecFile],
        module: str,
        config: SpecConfig,
        *,
        deadline_s: float,
        log_context: SpecLogContext | None = None,
    ) -> SpecRun:
        self.log_contexts.append((module, config.name, log_context))
        registered = self.answers.get((module, config.name))
        if registered is not None:
            return registered
        try:
            reading = await self.read(files, module)
        except SpecInvalid as invalid:
            message = "; ".join(f"{p.path}:{p.line}: {p.message}" for p in invalid.problems)
            return _run(config.name, "error", message=message)
        steps = {op.name: op for op in reading.operators if op.name in _ACTIONS_OF_A_STEP}
        actions = sorted({call for op in steps.values() for call in op.calls})
        return _run(config.name, "holds", coverage=dict.fromkeys(actions, 1))


def _run(
    config: str,
    outcome: Literal["holds", "violated", "incomplete", "error"],
    *,
    coverage: Mapping[str, int] | None = None,
    message: str = "",
) -> SpecRun:
    return SpecRun(
        config=config,
        outcome=outcome,
        violated=None,
        kind=None,
        trace=(),
        coverage=coverage or {},
        states=0,
        distinct=0,
        depth=0,
        seconds=0.0,
        message=message,
    )


def register_fixture_answers(checker: FakeSpecChecker) -> None:
    """Register what the real SANY and TLC answer for `FIXTURES` (see there), so that the contract
    holds the registry to reality."""
    counter, violated, untaken = (
        FIXTURES[m].config.name for m in ("Counter", "Violated", "Untaken")
    )
    checker.answer(
        "Counter",
        counter,
        replace(_run(counter, "holds", coverage={"Inc": 3}), states=4, distinct=4, depth=4),
    )
    checker.answer(
        "Violated",
        violated,
        replace(
            _run(violated, "violated", coverage={"Step": 2}),
            violated="Small",
            kind="invariant",
            trace=(
                TraceStep("Initial predicate", {"x": "0"}),
                TraceStep("Step", {"x": "1"}),
            ),
            states=2,
            distinct=2,
            depth=2,
        ),
    )
    checker.answer(
        "Untaken",
        untaken,
        replace(
            _run(untaken, "holds", coverage={"Go": 2, "Never": 0}), states=3, distinct=3, depth=3
        ),
    )
    checker.refuse("Broken", SpecProblem("Broken.tla", 7, "Unknown operator: `y'."))


class SpecCheckerContract:
    """Behaviour every `SpecChecker` must show over `FIXTURES`."""

    @pytest.fixture
    def checker(self) -> SpecChecker:
        raise NotImplementedError("override with the checker under test")

    async def _check(self, checker: SpecChecker, module: str) -> SpecRun:
        fixture = FIXTURES[module]
        return await checker.check(fixture.files, module, fixture.config, deadline_s=60.0)

    async def test_a_module_whose_invariant_holds_holds(self, checker: SpecChecker) -> None:
        run = await self._check(checker, "Counter")

        assert (run.config, run.outcome, run.violated, run.kind) == ("Counter", "holds", None, None)
        assert run.trace == ()
        assert (run.states, run.distinct) == (4, 4)
        assert run.seconds >= 0

    async def test_a_broken_invariant_is_violated_with_the_trace_that_breaks_it(
        self, checker: SpecChecker
    ) -> None:
        run = await self._check(checker, "Violated")

        assert (run.outcome, run.violated, run.kind) == ("violated", "Small", "invariant")
        assert [step.action for step in run.trace] == ["Initial predicate", "Step"]
        assert [dict(step.state) for step in run.trace] == [{"x": "0"}, {"x": "1"}]
        assert run.depth == 2

    async def test_an_action_never_enabled_has_coverage_zero(self, checker: SpecChecker) -> None:
        run = await self._check(checker, "Untaken")

        assert run.outcome == "holds"
        assert run.coverage["Never"] == 0
        assert run.coverage["Go"] > 0

    async def test_a_module_with_an_error_is_refused_with_the_line_of_the_error(
        self, checker: SpecChecker
    ) -> None:
        fixture = FIXTURES["Broken"]

        with pytest.raises(SpecInvalid) as refused:
            await checker.read(fixture.files, "Broken")

        assert [(p.path, p.line) for p in refused.value.problems] == [("Broken.tla", 7)]
        assert "y" in refused.value.problems[0].message

    async def test_checking_a_module_with_an_error_ends_in_error_with_a_message(
        self, checker: SpecChecker
    ) -> None:
        run = await self._check(checker, "Broken")

        assert run.outcome == "error"
        assert run.message

    async def test_read_gives_the_constants_the_variables_and_what_the_module_extends(
        self, checker: SpecChecker
    ) -> None:
        reading = await checker.read(FIXTURES["Counter"].files, "Counter")

        assert reading.module == "Counter"
        assert reading.extends == ("Naturals",)
        assert reading.constants == ("Limit",)
        assert reading.variables == ("count",)

    async def test_an_operator_reads_and_writes_a_variable_of_a_module_it_extends(
        self, checker: SpecChecker
    ) -> None:
        reading = await checker.read(FIXTURES["Layered"].files, "Layered")

        assert (reading.extends, reading.variables) == (("LayeredState",), ())
        operators = {op.name: (op.reads, op.writes, op.calls) for op in reading.operators}
        assert operators == {
            "Init": (frozenset({"step"}), frozenset(), frozenset()),
            "Advance": (frozenset({"step"}), frozenset({"step"}), frozenset()),
            "Next": (frozenset(), frozenset(), frozenset({"Advance"})),
        }

    async def test_read_gives_each_operator_the_level_of_its_definition(
        self, checker: SpecChecker
    ) -> None:
        files = (SysmlDocument("specs/Levels.tla", LEVELS),)
        reading = await checker.read(files, "Levels")

        assert {op.name: op.level for op in reading.operators} == {
            "Two": 0,
            "Positive": 1,
            "Inc": 2,
            "Grows": 3,
            "Ever": 3,
            "Settles": 3,
        }

    async def test_an_operator_that_names_an_instances_operator_has_that_operators_level(
        self, checker: SpecChecker
    ) -> None:
        reading = await checker.read(FIXTURES["Aliases"].files, "Aliases")

        assert {op.name: op.level for op in reading.operators} == {
            "L_Positive": 1,
            "L_Grows": 3,
        }

    async def test_read_gives_each_operator_with_its_line_its_reads_its_writes_and_its_calls(
        self, checker: SpecChecker
    ) -> None:
        reading = await checker.read(FIXTURES["Counter"].files, "Counter")

        operators = {
            op.name: (op.arity, op.line, op.reads, op.writes, op.calls) for op in reading.operators
        }
        assert operators == {
            "Init": (0, 6, frozenset({"count"}), frozenset(), frozenset()),
            "Inc": (0, 8, frozenset({"count"}), frozenset({"count"}), frozenset()),
            "Reset": (0, 11, frozenset(), frozenset({"count"}), frozenset()),
            "Next": (0, 13, frozenset(), frozenset(), frozenset({"Inc"})),
            "Spec": (0, 15, frozenset({"count"}), frozenset(), frozenset({"Init", "Next"})),
            "InBounds": (0, 17, frozenset({"count"}), frozenset(), frozenset()),
        }

    async def test_read_gives_what_an_operator_sets_each_variable_equal_to(
        self, checker: SpecChecker
    ) -> None:
        reading = await checker.read(FIXTURES["Shared"].files, "Shared")

        equals = {op.name: op.equals for op in reading.operators if op.equals}
        assert equals == {
            "Init": frozenset({("counter", None), ("phase", "Inst"), ("issued", None)}),
        }

    async def test_read_gives_the_variables_read_in_the_value_each_write_gives(
        self, checker: SpecChecker
    ) -> None:
        reading = await checker.read(FIXTURES["Shared"].files, "Shared")

        flows = {op.name: op.flows for op in reading.operators if op.flows}
        assert flows == {
            "Store": frozenset({("counter", "phase"), ("phase", "phase"), ("phase", "counter")}),
            "Issue": frozenset({("issued", "issued"), ("issued", "counter")}),
        }

    async def test_read_gives_how_many_names_an_operator_binds_at_once(
        self, checker: SpecChecker
    ) -> None:
        reading = await checker.read(FIXTURES["Shared"].files, "Shared")

        binds = {op.name: op.binds for op in reading.operators}
        assert (binds["Unique"], binds["Nested"], binds["Positive"]) == (2, 2, 1)
        assert (binds["Store"], binds["Two"]) == (0, 0)

    async def test_read_gives_how_many_elements_a_set_written_out_lists(
        self, checker: SpecChecker
    ) -> None:
        reading = await checker.read(FIXTURES["Shared"].files, "Shared")

        elements = {op.name: op.elements for op in reading.operators}
        assert elements["Two"] == 2
        assert elements["Init"] is None
