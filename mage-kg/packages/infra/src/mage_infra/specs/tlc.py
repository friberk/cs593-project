"""`TlcSpecChecker`: the `SpecChecker` port over the TLA+ tools (the `tla2tools.jar` that ships
with `mage_infra`, TLC 2026.12.03.193208; ADR 0057).

The jar is the only program of another project MAGE runs, and only as `tla2sany.SANY`,
`tla2sany.xml.XMLExporter` or `tlc2.TLC`. Each call:

- makes a fresh folder under `work` and writes every given file into it flat, by its file name
  (a module's name is its file's stem, and the names are unique in a specification): a TLC run in
  a folder an earlier run left its `states` in fails ("Module-Table lookup failure");
- runs Java as a child in a process group of its own, with stdin closed, an environment of `PATH`
  and `HOME` only, `java.io.tmpdir` in that folder (SANY unpacks the standard modules there) and
  a hosts file of its own there (`HOSTS_FILE`), so that no start waits on the host's name;
  at the deadline, on a cancellation or on any error, the whole group is killed;
- removes the folder afterwards.

**Reading** runs SANY, whose errors become `SpecProblem`s at the path the file was given by
(`sany_problems`), and then SANY's XML export, of which only the module's own declarations are
kept (`read_xml`). The export does not say what a module extends, so that is read from the
`EXTENDS` clause of its text.

**Checking** writes the configuration as `<name>.cfg` beside the files and runs
`tlc2.TLC -tool -coverage 1 -workers 1 -deadlock -metadir <folder>/meta -dumpTrace json trace.json
-noGenerateSpecTE`, never `-continue`: with the shipped jar it no longer crashes, but it leaves
no JSON trace and ends with exit code 2193, so a violated cfg is run again without what it broke
instead (`mage_modeling.specs.settle`, ADR 0059). The outcome, the counts and the
coverage are read from its `-tool` messages, and a counterexample from the JSON file it wrote in
the folder (`TRACE_FILE`), read before the folder goes and only for a run that ended on its own
(`parse_tool`). A run the deadline stops is `incomplete`, with what TLC had printed by then.
"""

import asyncio
import contextlib
import inspect
import json
import os
import re
import shutil
import socket
import tempfile
import time
import xml.etree.ElementTree as ET
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import cast

from mage_core.specs import (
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

from mage_infra.process import stop_process_group

_SEMANTIC_ERROR = re.compile(
    r"^line (?P<line>\d+), col \d+ to line \d+, col \d+ of module (?P<module>\w+)\n\n"
    r"(?P<message>.+?)(?:\n\n|\Z)",
    re.MULTILINE | re.DOTALL,
)
_PARSING = re.compile(r"^Parsing file (?P<path>.+)$", re.MULTILINE)
_PARSE_ERROR = re.compile(
    r"^\*\*\*Parse Error\*\*\*\n(?P<message>.+?)\n(?:\n|Residual stack trace)",
    re.MULTILINE | re.DOTALL,
)
_PARSE_AT = re.compile(r"at line (?P<line>\d+), column \d+")
_ABORTS = re.compile(r"^\*\*\* Abort messages: \d+\n\n(?P<body>.*)", re.MULTILINE | re.DOTALL)
_ABORT = re.compile(r"(?P<where>.+)\n\n(?P<message>.+?)(?:\n\n|\n?\Z)", re.DOTALL)
_WHERE = re.compile(
    r"(?:line (?P<line>\d+), col \d+ .* )?of module (?P<module>\w+)|In module (?P<in>\w+)"
)
_SEMANTIC_ERRORS = "*** Errors:"
_FAILED = ("***Parse Error***", "*** Abort messages:", "Fatal errors while parsing")

_COMMENTS = re.compile(r"\(\*.*?\*\)|\\\*[^\n]*", re.DOTALL)
_EXTENDS = re.compile(r"MODULE\s+\w+\s*-{4,}\s*EXTENDS\s+(?P<names>\w+(?:\s*,\s*\w+)*)")

TRACE_FILE = "trace.json"
"""The file a check asks TLC to write its counterexample to (`-dumpTrace json`), in the check's
own folder; a module's file always ends in `.tla`, so no module can take its name."""

_CONSTANT = "2"
_VARIABLE = "3"
_PRIME = "'"


def sany_problems(output: str, paths: Mapping[str, str]) -> tuple[SpecProblem, ...]:
    """The errors SANY printed, each at the path its module's file was given by (`paths`: module
    name to path; a module not among them, as a standard one, is `<module>.tla`). An output with
    no error has none. A failure SANY gives no place for is a problem at line 1 of the last file
    it parsed."""

    def path_of(module: str) -> str:
        return paths.get(module, f"{module}.tla")

    parsed = [
        PurePosixPath(found.group("path").strip()).stem for found in _PARSING.finditer(output)
    ]
    last = parsed[-1] if parsed else next(iter(paths), "")
    problems: list[SpecProblem] = []
    if _SEMANTIC_ERRORS in output:
        errors = output[output.index(_SEMANTIC_ERRORS) :]
        problems.extend(
            SpecProblem(
                path_of(found.group("module")),
                int(found.group("line")),
                _flat(found.group("message")),
            )
            for found in _SEMANTIC_ERROR.finditer(errors)
        )
    for found in _PARSE_ERROR.finditer(output):
        module = _module_parsing_at(output, found.start()) or last
        at = _PARSE_AT.search(found.group("message"))
        problems.append(
            SpecProblem(
                path_of(module), int(at.group("line")) if at else 1, _flat(found.group("message"))
            )
        )
    if not problems and any(sign in output for sign in _FAILED):
        problems.extend(_aborts(output, last, path_of))
    return tuple(problems)


def _module_parsing_at(output: str, position: int) -> str | None:
    before = list(_PARSING.finditer(output, 0, position))
    return PurePosixPath(before[-1].group("path").strip()).stem if before else None


def _aborts(output: str, last: str, path_of: Callable[[str], str]) -> list[SpecProblem]:
    found = _ABORTS.search(output)
    if found is None:
        return [SpecProblem(path_of(last), 1, _flat(output.strip().splitlines()[-1]))]
    problems: list[SpecProblem] = []
    for abort in _ABORT.finditer(found.group("body").strip("\n") + "\n\n"):
        where = _WHERE.search(abort.group("where"))
        module = (where.group("module") or where.group("in")) if where else last
        line = int(where.group("line")) if where and where.group("line") else 1
        problems.append(SpecProblem(path_of(module), line, _flat(abort.group("message"))))
    return problems


def _flat(text: str) -> str:
    return " ".join(line.strip() for line in text.strip().splitlines() if line.strip())


@dataclass(frozen=True)
class _Message:
    """One message of TLC's `-tool` output: its code, its class (1 is an error, 4 a state) and its
    text, with any message nested in it put in its place."""

    code: int
    kind: int
    text: str


_MARK = re.compile(r"@!@!@(?:STARTMSG (?P<code>\d+):(?P<kind>\d+)|ENDMSG \d+) @!@!@\n?")
_ERROR = 1
_HOLDS = 2193  # Model checking completed. No error has been found.
_PARSE_FAILED = 3002  # Parsing or semantic analysis failed.
_VIOLATED = {
    2107: "invariant",  # Invariant X is violated by the initial state:
    2110: "invariant",  # Invariant X is violated.
    2108: "temporal property",  # Property X is violated by the initial state:
    2112: "action property",  # Action property X is violated.
    2116: "temporal property",  # Temporal property X was violated. (or properties X and Y were)
}
_NAMED = re.compile(r"^(?:Invariant|Property|Action property) (?P<name>\S+) is violated")
_TEMPORAL_NAMED = re.compile(r"^Temporal propert(?:y|ies) (?P<names>.+?) (?:was|were) violated\.")
_NAMES_APART = re.compile(r",\s*(?:and\s+)?|\s+and\s+")
_COVERAGE_BEGINS, _ACTION_COVERAGE = 2201, 2772
_COVERED = re.compile(r"^<(?P<action>\S+) line .*>: (?P<distinct>\d+):(?P<total>\d+)$")
_TOTALS = 2199  # N states generated, M distinct states found, K states left on queue.
_PROGRESS = 2200  # Progress(D) at …: N states generated …, M distinct states found …
_DEPTH = 2194  # The depth of the complete state graph search is D.
_COUNTS = re.compile(r"(?P<states>[\d,]+) states generated.*?(?P<distinct>[\d,]+) distinct states")
_PROGRESS_DEPTH = re.compile(r"^Progress\((?P<depth>[\d,]+)\)")
_DEPTH_IS = re.compile(r"is (?P<depth>[\d,]+)\.")
_CONFIG_WORD = re.compile(r"\S+")
_PROPERTY_WORDS = ("PROPERTY", "PROPERTIES")
_TRACE_STATE = 2217
_TRACE_STUTTER = 2218
_TRACE_BACK_TO = 2122
_STATE_HEADER = re.compile(r"^\d+:\s*<(?P<label>[^>]+)>")
_BACK_HEADER = re.compile(r"^(?P<num>\d+):\s*Back to state:\s*<(?P<label>[^>]+)>")
_STUTTER_HEADER = re.compile(r"^\d+:\s*Stuttering\b")
_VAR_ASSIGN = re.compile(r"^(?:/\\\s*)?(?P<name>[A-Za-z_]\w*)\s*=\s*(?P<val>.*)$")


def parse_tool(
    output: str,
    config: SpecConfig,
    paths: Mapping[str, str],
    *,
    finished: bool,
    trace: str | None,
) -> SpecRun:
    """The run that TLC's `-tool` output and its trace file tell of. `finished` is False when the
    deadline stopped it: the run is then `incomplete`, with the counts and coverage TLC had
    printed so far, and `trace` is not read. `trace` is the text of the file `-dumpTrace json`
    wrote (`TRACE_FILE`), or None when there is none.

    The outcome comes from the end: `holds` on 2193, `violated` on the 2107/2108/2110/2112/2116
    family, `error` on any other error message (with the parser's problems at their paths for
    3002) or when TLC ended with neither. A broken temporal property (2116) is the one TLC names,
    or the ones, joined by ", "; where TLC names none, the configuration's `PROPERTY` names. The
    trace is read from the trace file alone (`json_trace`); a violated run whose file is missing
    or not whole is an `error` that says so. The coverage is the last coverage block's actions
    (2772), each with the times it was taken (the second figure of `distinct:total`).
    """
    messages = _messages(output)
    coverage = _coverage(messages)
    states, distinct, depth = _counts(messages)
    run = SpecRun(
        config=config.name,
        outcome="incomplete",
        violated=None,
        kind=None,
        trace=(),
        coverage=coverage,
        states=states,
        distinct=distinct,
        depth=depth,
        seconds=0.0,
        message="",
    )
    if not finished:
        return replace(run, message="stopped at the deadline")
    violation = next((m for m in messages if m.code in _VIOLATED), None)
    if violation is not None:
        said = _flat(violation.text.splitlines()[0])
        steps = json_trace(trace) if trace is not None else None
        if not steps:
            return replace(
                run,
                outcome="error",
                message=f"{said} But TLC left no whole counterexample in {TRACE_FILE}.",
                error_trace=_tool_trace(messages),
            )
        return replace(
            run,
            outcome="violated",
            violated=_violated_name(violation, config),
            kind=_VIOLATED[violation.code],
            trace=steps,
            depth=depth or len(steps),
            message=said,
        )
    errors = [m for m in messages if m.kind == _ERROR]
    if errors or not any(m.code == _HOLDS for m in messages):
        tool_steps = _tool_trace(messages)
        if not tool_steps and trace is not None:
            tool_steps = json_trace(trace)
        return replace(
            run,
            outcome="error",
            message=_error_message(output, errors, paths),
            error_trace=tool_steps,
        )
    return replace(run, outcome="holds")


def _messages(output: str) -> list[_Message]:
    """Every closed message, in the order they began; a message cut off by a kill is left out."""
    found: list[tuple[int, _Message]] = []
    opened: list[tuple[int, int, int, list[str]]] = []  # (order, code, kind, pieces of its text)
    position = 0
    for order, mark in enumerate(_MARK.finditer(output)):
        if opened:
            opened[-1][3].append(output[position : mark.start()])
        position = mark.end()
        if mark.group("code") is not None:
            opened.append((order, int(mark.group("code")), int(mark.group("kind")), []))
        elif opened:
            begun, code, kind, pieces = opened.pop()
            text = "".join(pieces)
            if opened:  # a nested message's text stays in the one around it
                opened[-1][3].append(text)
            found.append((begun, _Message(code, kind, text)))
    return [message for _, message in sorted(found, key=lambda pair: pair[0])]


def _coverage(messages: list[_Message]) -> dict[str, int]:
    coverage: dict[str, int] = {}
    for message in messages:
        if message.code == _COVERAGE_BEGINS:
            coverage = {}
        elif message.code == _ACTION_COVERAGE:
            covered = _COVERED.match(message.text.strip())
            if covered is not None:
                action = covered.group("action")
                coverage[action] = coverage.get(action, 0) + int(covered.group("total"))
    return coverage


def _counts(messages: list[_Message]) -> tuple[int, int, int]:
    states = distinct = depth = 0
    for message in messages:
        if message.code in (_TOTALS, _PROGRESS):
            counts = _COUNTS.search(message.text)
            if counts is not None:
                states, distinct = (
                    _number(counts.group("states")),
                    _number(counts.group("distinct")),
                )
            progress = _PROGRESS_DEPTH.match(message.text)
            if progress is not None:
                depth = _number(progress.group("depth"))
        elif message.code == _DEPTH:
            found = _DEPTH_IS.search(message.text)
            if found is not None:
                depth = _number(found.group("depth"))
    return states, distinct, depth


def _number(text: str) -> int:
    return int(text.replace(",", ""))


def json_trace(text: str) -> tuple[TraceStep, ...]:
    """The counterexample of the file `-dumpTrace json` wrote, or () when the text is not a whole
    one (a file cut short, or not of that shape).

    The first step is `Initial predicate` with the first state. Each edge of the counterexample
    (`[[i, state], action, [j, state]]`) is one more step, named by the action's bare name (its
    arguments are in the file's `context`, and left out) with the state it leads to; an edge from
    a state to itself is `Stuttering`, and an edge back to an earlier state (a behaviour that
    ends in a loop) has the action's name and that earlier state's values. Each value is TLC's
    JSON of it as compact text (`_value`)."""
    try:
        found: object = json.loads(text)
        counterexample = _field(found, "counterexample")
        states = _list(_field(counterexample, "state"))
        steps = [TraceStep("Initial predicate", _values(_numbered(states[0])[1]))]
        for edge in _list(_field(counterexample, "action")):
            source, action, target = _list(edge)
            name = _field(action, "name")
            if not isinstance(name, str):
                raise TypeError(name)
            (number, _), (back_to, state) = _numbered(source), _numbered(target)
            steps.append(TraceStep("Stuttering" if back_to == number else name, _values(state)))
    except KeyError, IndexError, TypeError, ValueError:  # json's errors are ValueErrors
        return ()
    return tuple(steps)


def _field(value: object, name: str) -> object:
    if not isinstance(value, dict):
        raise TypeError(value)
    return cast(dict[str, object], value)[name]


def _list(value: object) -> list[object]:
    if not isinstance(value, list):
        raise TypeError(value)
    return cast(list[object], value)


def _numbered(value: object) -> tuple[int, dict[str, object]]:
    number, state = _list(value)
    if not isinstance(number, int) or not isinstance(state, dict):
        raise TypeError(value)
    return number, cast(dict[str, object], state)


def _values(state: dict[str, object]) -> dict[str, str]:
    return {name: _value(value) for name, value in state.items()}


def _value(value: object) -> str:
    """TLC's JSON of a value, as compact text: `0`, `"a"`, `[1,2]`, `{"a1":1}`. What this loses is
    said on `TraceStep`."""
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def _violated_name(violation: _Message, config: SpecConfig) -> str:
    said = violation.text.strip()
    named = _NAMED.match(said)
    if named is not None:
        return named.group("name")
    temporal = _TEMPORAL_NAMED.match(said)
    if temporal is not None:
        return ", ".join(_NAMES_APART.split(temporal.group("names")))
    return ", ".join(_properties(config.text))


def _properties(text: str) -> list[str]:
    """The names a configuration lists under `PROPERTY` or `PROPERTIES`."""
    names: list[str] = []
    listing = False
    for word in _CONFIG_WORD.findall(_COMMENTS.sub(" ", text)):
        if word.isupper() and word.replace("_", "").isalpha():
            listing = word in _PROPERTY_WORDS
        elif listing:
            names.append(word)
    return names


def _error_message(output: str, errors: list[_Message], paths: Mapping[str, str]) -> str:
    lines: list[str] = []
    if any(m.code == _PARSE_FAILED for m in errors):
        lines.extend(f"{p.path}:{p.line}: {p.message}" for p in sany_problems(output, paths))
    lines.extend(_flat(m.text) for m in errors)
    if not lines:
        lines.append("TLC ended without saying whether the specification holds")
    return "\n".join(lines)


def _action_name(label: str) -> str:
    stripped = label.strip()
    if stripped == "Initial predicate":
        return stripped
    head = stripped.split(" line ", 1)[0].strip()
    if "(" in head:
        head = head.split("(", 1)[0].strip()
    return head or stripped


def _parse_state_vars(lines: Sequence[str]) -> dict[str, str]:
    state: dict[str, str] = {}
    current_name: str | None = None
    current_parts: list[str] = []
    for raw in lines:
        stripped = raw.strip()
        if not stripped:
            continue
        match = _VAR_ASSIGN.match(stripped)
        if match is not None and (stripped.startswith("/\\") or not raw.startswith(" ")):
            if current_name is not None:
                state[current_name] = " ".join(current_parts)
            current_name = match.group("name")
            val = match.group("val").strip()
            current_parts = [val] if val else []
        elif current_name is not None:
            current_parts.append(stripped)
    if current_name is not None:
        state[current_name] = " ".join(current_parts)
    return state


def _tool_trace(messages: list[_Message]) -> tuple[TraceStep, ...]:
    """Extract trace steps from TLC `-tool` state messages (`2217`, `2218`, `2122`)."""
    steps: list[TraceStep] = []
    for message in messages:
        if message.code == _TRACE_STATE:
            lines = message.text.strip().splitlines()
            if not lines:
                continue
            header = _STATE_HEADER.match(lines[0].strip())
            action = _action_name(header.group("label")) if header else lines[0].strip()
            steps.append(TraceStep(action, _parse_state_vars(lines[1:])))
        elif message.code == _TRACE_STUTTER:
            if _STUTTER_HEADER.match(message.text.strip()):
                prior = dict(steps[-1].state) if steps else {}
                steps.append(TraceStep("Stuttering", prior))
        elif message.code == _TRACE_BACK_TO:
            back = _BACK_HEADER.match(message.text.strip())
            if back is not None:
                index = int(back.group("num"))
                action = _action_name(back.group("label"))
                target_state = dict(steps[index - 1].state) if 1 <= index <= len(steps) else {}
                steps.append(TraceStep(action, target_state))
    return tuple(steps)


def read_xml(xml: str, text: str) -> SpecReading:
    """The module's own declarations from SANY's XML export of it (`text` is its source, for its
    `EXTENDS` clause).

    The module's own are those its module node lists that are written in its file: not an
    extended module's, not an instance's copies (`L!Step`), and not a `LET`'s definitions, whose
    bodies count as part of the operator that holds them. A variable under a prime is a write; a
    variable anywhere else (`UNCHANGED x`, the subscript of `[][Next]_x`) is a read. Variables of
    every module count; calls only of the module's own operators. An operator's level is SANY's
    own (its `level` element), which follows an instance's copy (`Leaf!P`) and what it calls.
    """
    root = ET.fromstring(xml)
    module = root.findtext("RootModule", "")
    entries = {entry.findtext("UID", ""): entry[1] for entry in root.iterfind("context/entry")}
    node = next(
        n for n in entries.values() if n.tag == "ModuleNode" and n.findtext("uniquename") == module
    )
    listed = [entries[ref.findtext("UID", "")] for ref in node if ref.tag.endswith("Ref")]
    own = [n for n in listed if n.findtext("location/filename") == module]
    operators = [
        n for n in own if n.tag == "UserDefinedOpKind" and "!" not in n.findtext("uniquename", "")
    ]
    names = {n.findtext("uniquename", "") for n in operators}
    walker = _Walker(entries, module, names)
    return SpecReading(
        module=module,
        extends=_extends(text),
        constants=_declared(own, _CONSTANT),
        variables=_declared(own, _VARIABLE),
        operators=tuple(
            sorted((walker.operator(n) for n in operators), key=lambda op: (op.line, op.name))
        ),
    )


def _declared(own: list[ET.Element], kind: str) -> tuple[str, ...]:
    return tuple(
        n.findtext("uniquename", "")
        for n in own
        if n.tag == "OpDeclNode" and n.findtext("kind") == kind
    )


def _extends(text: str) -> tuple[str, ...]:
    found = _EXTENDS.search(_COMMENTS.sub(" ", text))
    return tuple(re.split(r"\s*,\s*", found.group("names"))) if found else ()


class _Walker:
    """Reads an operator's body: the variables it reads and writes, and the operators it calls."""

    def __init__(self, entries: Mapping[str, ET.Element], module: str, own: set[str]) -> None:
        self.entries = entries
        self.module = module
        self.own = own

    def operator(self, node: ET.Element) -> SpecOperator:
        reads: set[str] = set()
        writes: set[str] = set()
        calls: set[str] = set()
        equals: set[tuple[str, str | None]] = set()
        flows: set[tuple[str, str]] = set()
        binds = 0
        elements: int | None = None
        body = node.find("body")
        if body is not None:
            self._walk(body, False, reads, writes, calls, set())
            self._values(body, equals, flows)
            binds = self._binds(body)
            elements = self._elements(body)
        return SpecOperator(
            name=node.findtext("uniquename", ""),
            arity=int(node.findtext("arity", "0")),
            line=int(node.findtext("location/line/begin", "0")),
            reads=frozenset(reads),
            writes=frozenset(writes),
            calls=frozenset(calls),
            level=int(node.findtext("level", "0")),
            equals=frozenset(equals),
            flows=frozenset(flows),
            binds=binds,
            elements=elements,
        )

    def _values(
        self, body: ET.Element, equals: set[tuple[str, str | None]], flows: set[tuple[str, str]]
    ) -> None:
        """What each `x = e` sets a variable to, and what each `x' = e` (or `x' \\in e`) reads."""
        for node in body.iter("OpApplNode"):
            operator = self._builtin(node)
            operands = node.find("operands")
            if operator not in ("=", "\\in") or operands is None or len(operands) != 2:
                continue
            target, value = operands[0], operands[1]
            written = self._primed_variable(target)
            if written is not None:
                read: set[str] = set()
                self._walk(value, False, read, set(), set(), set())
                flows.update((written, name) for name in read)
            elif operator == "=" and (variable := self._declared(target, _VARIABLE)) is not None:
                equals.add((variable, self._function_domain(value)))

    def _function_domain(self, value: ET.Element) -> str | None:
        """The constant a function constructor `[p \\in S |-> …]` ranges over, else None."""
        if self._builtin(value) != "$FcnConstructor":
            return None
        bound = value.find("boundSymbols/bound")
        if bound is None or len(bound) == 0:
            return None
        return self._declared(bound[len(bound) - 1], _CONSTANT)

    def _binds(self, element: ET.Element) -> int:
        """The most names bound at once along the deepest nesting under `element`."""
        here = 0
        symbols = element.find("boundSymbols") if element.tag == "OpApplNode" else None
        if symbols is not None:
            here = sum(1 for b in symbols for c in b if c.tag == "FormalParamNodeRef")
        return here + max((self._binds(child) for child in element), default=0)

    def _elements(self, body: ET.Element) -> int | None:
        top = body[0] if len(body) else None
        if top is None or self._builtin(top) != "$SetEnumerate":
            return None
        operands = top.find("operands")
        return 0 if operands is None else len(operands)

    def _builtin(self, node: ET.Element) -> str | None:
        """The built-in operator an `OpApplNode` applies (`=`, `'`, `$SetEnumerate`), if any."""
        if node.tag != "OpApplNode":
            return None
        ref = node.find("operator/BuiltInKindRef")
        return None if ref is None else self.entries[ref.findtext("UID", "")].findtext("uniquename")

    def _declared(self, node: ET.Element, kind: str) -> str | None:
        """The name of the variable or constant (by `kind`) an `OpApplNode` names, if it is one."""
        if node.tag != "OpApplNode":
            return None
        ref = node.find("operator/OpDeclNodeRef")
        if ref is None:
            return None
        declared = self.entries[ref.findtext("UID", "")]
        return declared.findtext("uniquename") if declared.findtext("kind") == kind else None

    def _primed_variable(self, node: ET.Element) -> str | None:
        if self._builtin(node) != _PRIME:
            return None
        operands = node.find("operands")
        if operands is None or len(operands) != 1:
            return None
        return self._declared(operands[0], _VARIABLE)

    def _walk(
        self,
        element: ET.Element,
        primed: bool,
        reads: set[str],
        writes: set[str],
        calls: set[str],
        entered: set[str],
    ) -> None:
        match element.tag:
            case "OpDeclNodeRef":
                declared = self.entries[element.findtext("UID", "")]
                if declared.findtext("kind") == _VARIABLE:
                    (writes if primed else reads).add(declared.findtext("uniquename", ""))
                return
            case "UserDefinedOpKindRef":
                uid = element.findtext("UID", "")
                target = self.entries[uid]
                name = target.findtext("uniquename", "")
                if name in self.own:
                    calls.add(name)
                elif self._is_let(target) and uid not in entered:
                    entered.add(uid)
                    body = target.find("body")
                    if body is not None:
                        self._walk(body, primed, reads, writes, calls, entered)
                return
            case "OpApplNode":
                operator = element.find("operator")
                primes = operator is not None and self._is_prime(operator)
                for child in element:
                    inner = primed or (primes and child.tag == "operands")
                    self._walk(child, inner, reads, writes, calls, entered)
                return
            case _:
                for child in element:
                    self._walk(child, primed, reads, writes, calls, entered)

    def _is_prime(self, operator: ET.Element) -> bool:
        ref = operator.find("BuiltInKindRef")
        return ref is not None and (
            self.entries[ref.findtext("UID", "")].findtext("uniquename") == _PRIME
        )

    def _is_let(self, target: ET.Element) -> bool:
        return target.findtext("location/filename") == self.module and "!" not in target.findtext(
            "uniquename", ""
        )


HOSTS_FILE = "hosts"
"""The hosts file each Java start resolves names from (`-Djdk.net.hosts.file`), written into its
own folder: this host's name and `localhost`, at the loopback address. TLC asks for the local
host, and where the system cannot resolve the host's name (one not in `/etc/hosts` on macOS)
Java's look-up stalls about 5 s every start (5.0 s measured here, 2026-11-30); from this file it
takes milliseconds. A module's file always ends in `.tla`, so no module can take its name."""

MAX_JVMS = 4
"""How many Java programs (SANY, its XML export, TLC) one checker runs at once; the engine holds
one checker, so this bounds the engine. Each JVM's heap is `heap_mb` (the engine's
`MAGE_TLA_HEAP_MB`, 2,048 MB by default): four are 8 GB of heap at most, within a 16 GB
machine beside the engine and its agents (36 GB here). Each TLC runs one worker
(`-workers 1`)."""


@dataclass(frozen=True)
class SpecRawLog:
    """Raw stdout/stderr captured from one TLC invocation."""

    module: str
    config: str
    stdout: str
    stderr: str
    finished: bool
    log_context: SpecLogContext | None = None


type SpecLogSink = Callable[[SpecRawLog], Awaitable[None] | None]


@dataclass(frozen=True)
class _Ran:
    """What a run of Java printed, and whether it ended before its deadline."""

    stdout: str
    stderr: str
    finished: bool


@dataclass(frozen=True)
class TlcSpecChecker:
    """The real `SpecChecker`: `java` is the Java program to run (an absolute path), `jar` the
    pinned `tla2tools.jar`, and `work` the folder each call makes its own folder in.

    `heap_mb` bounds each JVM's heap (`-Xmx`); `None` leaves Java's own default, a quarter of the
    machine's memory (8 GB on a 32 GB one). The deadline bounds a run's time, not its memory.
    `jvms` bounds how many of its Java programs run at once (`MAX_JVMS`); a call past the bound
    waits for one to end, and its deadline starts when its own Java starts."""

    java: Path
    jar: Path
    work: Path
    read_deadline_s: float = 120.0
    heap_mb: int | None = None
    jvms: int = MAX_JVMS
    _slots: asyncio.Semaphore = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_slots", asyncio.Semaphore(self.jvms))

    async def read(self, files: Sequence[SpecFile], module: str) -> SpecReading:
        async with self._slots:
            return await self._read(files, module)

    async def _read(self, files: Sequence[SpecFile], module: str) -> SpecReading:
        paths = _paths(files)
        if module not in paths:
            raise SpecInvalid(
                (SpecProblem(f"{module}.tla", 1, f"module {module} is not among the files"),)
            )
        async with self._folder(files, module) as folder:
            parsed = await self._run(
                folder, ("tla2sany.SANY", f"{module}.tla"), self.read_deadline_s
            )
            if not parsed.finished:
                raise SpecInvalid((self._late(paths[module], "SANY"),))
            problems = sany_problems(parsed.stdout + parsed.stderr, paths)
            if problems:
                raise SpecInvalid(problems)
            exported = await self._run(
                folder, ("tla2sany.xml.XMLExporter", "-o", f"{module}.tla"), self.read_deadline_s
            )
            if not exported.finished:
                raise SpecInvalid((self._late(paths[module], "SANY's XML export"),))
        text = next(f.text for f in files if PurePosixPath(f.path).stem == module)
        return read_xml(exported.stdout, text)

    async def check(
        self,
        files: Sequence[SpecFile],
        module: str,
        config: SpecConfig,
        *,
        deadline_s: float,
        log_context: SpecLogContext | None = None,
        log_sink: SpecLogSink | None = None,
    ) -> SpecRun:
        async with self._slots:  # its time, and its deadline, start once it has a slot
            return await self._check(
                files, module, config, deadline_s, log_context=log_context, log_sink=log_sink
            )

    async def _check(
        self,
        files: Sequence[SpecFile],
        module: str,
        config: SpecConfig,
        deadline_s: float,
        *,
        log_context: SpecLogContext | None = None,
        log_sink: SpecLogSink | None = None,
    ) -> SpecRun:
        paths = _paths(files)
        config_file = f"{config.name}.cfg"
        written = (*files, SysmlDocument(config_file, config.text))
        started = time.monotonic()
        async with self._folder(written, module) as folder:
            ran = await self._run(
                folder,
                (
                    "tlc2.TLC",
                    "-tool",
                    "-coverage",
                    "1",
                    "-workers",
                    "1",
                    "-deadlock",
                    "-metadir",
                    str(folder / "meta"),
                    "-config",
                    config_file,
                    "-dumpTrace",
                    "json",
                    TRACE_FILE,
                    "-noGenerateSpecTE",
                    f"{module}.tla",
                ),
                deadline_s,
            )
            if log_sink is not None:
                res = log_sink(
                    SpecRawLog(
                        module=module,
                        config=config.name,
                        stdout=ran.stdout,
                        stderr=ran.stderr,
                        finished=ran.finished,
                        log_context=log_context,
                    )
                )
                if inspect.isawaitable(res):
                    await res
            trace = await asyncio.to_thread(_trace_file, folder) if ran.finished else None
        run = parse_tool(ran.stdout, config, paths, finished=ran.finished, trace=trace)
        return replace(run, seconds=time.monotonic() - started)

    def _late(self, path: str, tool: str) -> SpecProblem:
        return SpecProblem(path, 1, f"{tool} did not finish within {self.read_deadline_s:g} s")

    @contextlib.asynccontextmanager
    async def _folder(self, files: Sequence[SpecFile], module: str) -> AsyncGenerator[Path]:
        folder = await asyncio.to_thread(_fresh_folder, self.work, module, files)
        try:
            yield folder
        finally:
            await asyncio.to_thread(shutil.rmtree, folder, ignore_errors=True)

    async def _run(self, folder: Path, arguments: Sequence[str], deadline_s: float) -> _Ran:
        process = await asyncio.create_subprocess_exec(
            str(self.java),
            *(() if self.heap_mb is None else (f"-Xmx{self.heap_mb}m",)),
            "-XX:+UseParallelGC",
            f"-Djava.io.tmpdir={folder}",
            f"-Djdk.net.hosts.file={folder / HOSTS_FILE}",
            "-cp",
            str(self.jar),
            *arguments,
            cwd=folder,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={"PATH": os.environ.get("PATH", ""), "HOME": str(Path.home())},
            start_new_session=True,
        )
        stdout: list[bytes] = []
        stderr: list[bytes] = []
        finished = False
        try:
            async with asyncio.timeout(deadline_s):
                await asyncio.gather(
                    _drain(process.stdout, stdout), _drain(process.stderr, stderr), process.wait()
                )
            finished = True
        except TimeoutError:
            pass
        finally:
            await stop_process_group(process)
        return _Ran(_text(stdout), _text(stderr), finished)


def _paths(files: Sequence[SpecFile]) -> dict[str, str]:
    """Each module's name (its file's stem) to the path its file was given by."""
    return {PurePosixPath(f.path).stem: f.path for f in files if f.path.endswith(".tla")}


def _fresh_folder(work: Path, module: str, files: Sequence[SpecFile]) -> Path:
    work.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix=f"{module}-", dir=work))
    (folder / HOSTS_FILE).write_text(
        f"127.0.0.1 localhost\n::1 localhost\n127.0.0.1 {socket.gethostname()}\n",
        encoding="utf-8",
    )
    written: dict[str, str] = {}
    for file in files:
        name = PurePosixPath(file.path).name
        if name in written and written[name] != file.path:
            shutil.rmtree(folder, ignore_errors=True)
            raise ValueError(f"two files are named {name}: {written[name]} and {file.path}")
        written[name] = file.path
        (folder / name).write_text(file.text, encoding="utf-8")
    return folder


def _trace_file(folder: Path) -> str | None:
    """The text of the trace file TLC wrote in the check's folder, or None when it wrote none."""
    try:
        return (folder / TRACE_FILE).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None


async def _drain(stream: asyncio.StreamReader | None, into: list[bytes]) -> None:
    if stream is None:
        return
    while chunk := await stream.read(1 << 16):
        into.append(chunk)


def _text(chunks: list[bytes]) -> str:
    return b"".join(chunks).decode("utf-8", errors="replace")
