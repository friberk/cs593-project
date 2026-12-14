"""What a specification's runs say: what fails a turn, and what is only reported. A violated
property is a finding of the model, never a problem of the turn. No IO."""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from mage_core.specs import SpecRun, TraceStep

from mage_modeling.problems import Problem
from mage_modeling.specs import PartSpec
from mage_modeling.specs.configs import at_none, config_kind, is_instances, ran

HOLD = "AgentKeepsGenerated"  # the property that holds the agent to the generated files
MAX_ERROR_CHARS = 2500

_ACTION_IN_ERROR = re.compile(r"\bby action (?P<action>[A-Za-z_]\w*)\b")
_MODULE_LINE_IN_ERROR = re.compile(
    r"\b[Ll]ine (?P<line>\d+), col(?:umn)? \d+ .*?(?:of module|in) (?P<module>\w+)\b"
)
_OP_DECL = re.compile(r"^([A-Za-z_]\w*)\s*(?:\([^)]*\))?\s*==")
_TRAILING_BEHAVIOR = "The behavior up to this point is:"
_VIOLATION_CLAUSE = re.compile(
    r"(?:Invariant|Action property|Property) (?P<name>[A-Za-z_]\w*) is violated\.?"
    r"|Temporal propert(?:y|ies) (?P<temporal>.+?) (?:was|were) violated\.?"
)
_TEMPORAL_SPLIT = re.compile(r",\s*(?:and\s+)?|\s+and\s+")

COMPOSITION_DEADLINE_S = 300.0
"""How long one check of a part with pieces (a composition of its leaves) may run. Measured on the
toy (2026-11-29, g4.26: Payments and Bookshop, every cfg, five runs each): the slowest median was
8.1 s, of which about 5 s is Java's look-up of the host's name; ten times that is less than 300 s,
so it is 300 s."""


@dataclass(frozen=True)
class Verdict:
    """What one run said of one property."""

    part: str
    module: str
    config: str
    scenario: str
    assumptions: tuple[str, ...]  # the reasons of the scenario's `@assumption`; none for the base
    property: str
    result: Literal["holds", "violated", "unchecked"]
    states: int
    trace: tuple[TraceStep, ...]  # the counterexample; empty unless `violated`
    deadline: float | None = None  # what its run was given, in seconds; None: not known


def _module_path(spec: PartSpec) -> str:
    wanted = f"{spec.module}.tla"
    return next((f.path for f in spec.files if f.path.rsplit("/", 1)[-1] == wanted), wanted)


def run_problems(
    spec: PartSpec, models: Mapping[str, str], *, deadline_s: float, composition: bool = False
) -> list[Problem]:
    """What fails the turn. `models` is each element's `@model` (an action's name to the
    qualified name of its SysML step); `deadline_s` is what a check was given where
    `spec.deadlines` does not say (each cfg's own deadline, by its profile). For a
    `composition` (a part with pieces), a run past its deadline (the base's, a scenario's, a test
    outcome's or a premise's) is no problem: its agent cannot fix a state space the leaves' agents
    wrote, so the run is only unchecked (`verdicts` says so of each property). A leaf's stays
    `spec-check-incomplete`, since its agent owns the bounds."""
    path = _module_path(spec)
    lines = {op.name: op.line for op in (spec.reading.operators if spec.reading else ())}
    out: list[Problem] = [
        Problem("spec-invalid", f"{p.path}:{p.line}", p.message) for p in spec.problems
    ]
    for run in spec.runs:
        kind, name = config_kind(spec.module, run.config)
        if composition and run.outcome == "incomplete":
            continue
        if run.outcome == "incomplete" and kind != "base":
            # a check's own cfg past its deadline is that check's obligation (mtk-dq6.55)
            out.append(Problem("spec-check-unfinished", path, _unfinished(spec, run, deadline_s)))
        elif run.outcome == "incomplete":
            detail = f" ({run.message})" if run.message else ""
            out.append(
                Problem(
                    "spec-check-incomplete",
                    path,
                    f"the check of {run.config} did not finish within "
                    f"{spec.deadlines.get(run.config, deadline_s):g} seconds, having reached "
                    f"{run.states} states ({run.distinct} distinct, depth {run.depth})"
                    f"{detail}. Lower your bounds (Bound_, Scenario_ and TestBound_ constants) "
                    "so that it can finish.",
                )
            )
        elif run.outcome == "error":
            # an error of the tool is never "incomplete" (mtk-dq6.55): TLC's words and the cfg
            out.append(Problem("spec-check-error", path, _error_message(spec, run)))
        elif culprits(run) == (HOLD,):
            last = run.trace[-1].action if run.trace else "an unknown action"
            out.append(
                Problem(
                    "spec-hold-broken",
                    path,
                    f"{HOLD} is violated in the check of {run.config}: your actions changed a "
                    f"generated variable, the last action of the trace being {last}.",
                )
            )
        elif kind == "base" and run.outcome == "holds":
            out.extend(_unreached(spec, run, path, lines, models, composition=composition))
        elif kind == "test" and run.outcome == "holds":
            out.append(
                Problem(
                    "spec-test-outcome-not-admitted",
                    path,
                    f"the specification does not admit the test outcome {name!r}: the check "
                    f"{run.config} found no run that reaches it. Allow it in the actions, or "
                    f"correct the outcome's @test tag.",
                )
            )
        elif kind == "premise" and run.outcome == "holds":
            out.append(
                Problem(
                    "spec-premise-unreached",
                    path,
                    f"the premise of the property {name!r} is never true in any run, so the "
                    f"property holds for no reason. Make the premise reachable.",
                )
            )
    return out


def stops_the_others(base: SpecRun, *, composition: bool) -> bool:
    """Whether the base cfg's run fails the turn in a way the part's other cfgs would only repeat:
    an evaluation error, a broken hold, or (a leaf's) a check past its deadline. A violated
    property of the agent's own is a finding, and stops nothing."""
    if base.outcome == "error" or culprits(base) == (HOLD,):
        return True
    return base.outcome == "incomplete" and not composition


def _unfinished(spec: PartSpec, run: SpecRun, deadline_s: float) -> str:
    """What a scenario's, a test outcome's or a premise's own cfg past its deadline says: the
    states it reached, and the bounds of the Fill its cfg raises (`Scenario_<s>_`,
    `TestBound_<o>_`; a premise's runs on the base bounds)."""
    kind, label = config_kind(spec.module, run.config)
    prefix = {"scenario": f"Scenario_{label}_", "test": f"TestBound_{label}_"}.get(kind)
    names = (spec.reading.operators if spec.reading else ()) if prefix else ()
    raised = sorted(op.name for op in names if prefix and op.name.startswith(prefix))
    bounds = f", with the bounds it raises: {', '.join(raised)}" if raised else ""
    what = ran(spec.module, spec.reading, run.config) if spec.reading else ""
    it_ran = f" It ran {what}." if what else ""
    return (
        f"the check of {run.config} did not finish within "
        f"{spec.deadlines.get(run.config, deadline_s):g} seconds: deadline at {run.states} states "
        f"({run.distinct} distinct, depth {run.depth}){bounds}.{it_ran} Its properties are "
        "unchecked under it; give it smaller bounds of its own, or MAGE states it open when the "
        "work ends."
    )


def _error_message(spec: PartSpec, run: SpecRun) -> str:
    """Compact TLC diagnostic within `MAX_ERROR_CHARS`: TLC's diagnostic and Fill hook first,
    then verdict, state counts, one violation per property, initial state, last 5 states, and
    final state diff. Never suggests lowering bounds."""
    diagnostic = _dedupe_diagnostic(_clean_diagnostic(run.message))
    hook = _error_hook(spec, diagnostic)
    if hook is None:
        suffix = f"(TLC error in check of {run.config})."
    else:
        label = f"hook {hook}" if hook.endswith(("_Guard", "_Effect")) else hook
        suffix = f"(TLC error in check of {run.config}; check {label})."

    violations = _unique_violations(run, diagnostic)
    counts = f"Verdict: {run.outcome}; {run.states} states, {run.distinct} distinct."
    violations_line = f"Violations: {', '.join(violations)}." if violations else ""

    steps = run.trace or run.error_trace
    meta_lines = [counts]
    if violations_line:
        meta_lines.append(violations_line)
    meta_block = "\n".join(meta_lines)

    trace_block = _format_trace_summary(steps, budget=1300) if steps else ""
    budget = max(400, MAX_ERROR_CHARS - 2 * len(_module_path(spec)) - 30)
    overhead = len(suffix) + 1 + len(meta_block) + (len(trace_block) + 1 if trace_block else 0) + 1
    diag_budget = max(240, budget - overhead)
    compact_diag = _truncate(diagnostic, diag_budget)

    head = f"{compact_diag} {suffix}"
    parts = [head, meta_block]
    if trace_block:
        parts.append(trace_block)
    rendered = "\n".join(parts) if len(parts) > 2 or trace_block else f"{head} {meta_block}"
    if len(rendered) > budget:
        # Shrink trace step verbosity before truncating head/diff
        if steps:
            shrink = budget - len(head) - len(meta_block) - 2
            trace_block = _format_trace_summary(steps, budget=max(0, shrink))
            rendered = "\n".join([head, meta_block, *([trace_block] if trace_block else [])])
        if len(rendered) > budget:
            rendered = rendered[: budget - 3].rstrip() + "..."
    return rendered


def _clean_diagnostic(message: str) -> str:
    lines = [line.strip() for line in message.splitlines() if line.strip()]
    if lines and lines[-1] == _TRAILING_BEHAVIOR:
        lines.pop()
    return " ".join(lines) if lines else "TLC failed with an error"


def _dedupe_diagnostic(diagnostic: str) -> str:
    """Keep at most one violation sentence per property inside `diagnostic`."""
    seen_props: set[str] = set()
    kept: list[str] = []
    pos = 0
    for match in _VIOLATION_CLAUSE.finditer(diagnostic):
        kept.append(diagnostic[pos : match.start()])
        pos = match.end()
        names = (
            [match.group("name")]
            if match.group("name") is not None
            else [n.strip() for n in _TEMPORAL_SPLIT.split(match.group("temporal")) if n.strip()]
        )
        if any(name not in seen_props for name in names):
            seen_props.update(names)
            kept.append(match.group(0))
    kept.append(diagnostic[pos:])
    return re.sub(r"\s{2,}", " ", "".join(kept)).strip() or diagnostic


def _unique_violations(run: SpecRun, diagnostic: str) -> tuple[str, ...]:
    """Distinct property names reported as violated, preserving first-seen order."""
    seen: list[str] = []
    if run.violated:
        for name in (part.strip() for part in run.violated.split(",")):
            if name and name not in seen:
                seen.append(name)
    for match in _VIOLATION_CLAUSE.finditer(diagnostic):
        names = (
            [match.group("name")]
            if match.group("name") is not None
            else [n.strip() for n in _TEMPORAL_SPLIT.split(match.group("temporal")) if n.strip()]
        )
        for name in names:
            if name and name not in seen:
                seen.append(name)
    return tuple(seen)


def _truncate(text: str, limit: int) -> str:
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    if limit <= 3:
        return text[:limit]
    return text[: limit - 3].rstrip() + "..."


def _format_state_vars(state: Mapping[str, str], *, max_val_chars: int, max_line_chars: int) -> str:
    if not state:
        return "{}"
    entries = [f"{k}={_truncate(v, max_val_chars)}" for k, v in sorted(state.items())]
    joined = ", ".join(entries)
    return _truncate(joined, max_line_chars)


def _format_step(
    index: int, step: TraceStep, *, max_val_chars: int = 48, max_line_chars: int = 160
) -> str:
    vars_text = _format_state_vars(
        step.state, max_val_chars=max_val_chars, max_line_chars=max_line_chars
    )
    return f"{index}: <{step.action}> {vars_text}"


def _format_state_diff(
    prev_idx: int,
    prev: Mapping[str, str],
    curr_idx: int,
    curr: Mapping[str, str],
    *,
    max_val_chars: int = 48,
    max_line_chars: int = 220,
) -> str:
    changes: list[str] = []
    for key in sorted(prev.keys() | curr.keys()):
        if key not in prev:
            changes.append(f"+{key}={_truncate(curr[key], max_val_chars)}")
        elif key not in curr:
            changes.append(f"-{key}")
        elif prev[key] != curr[key]:
            changes.append(
                f"{key}: {_truncate(prev[key], max_val_chars)} -> "
                f"{_truncate(curr[key], max_val_chars)}"
            )
    body = "; ".join(changes) if changes else "(no state change)"
    return f"Diff ({prev_idx} -> {curr_idx}): {_truncate(body, max_line_chars)}"


def _format_trace_summary(steps: Sequence[TraceStep], *, budget: int) -> str:
    """Format initial state, last 5 states, and final state diff within `budget` chars."""
    if not steps or budget <= 40:
        return ""
    total = len(steps)
    for max_val, max_line in ((48, 160), (24, 96), (12, 60)):
        lines = [f"Trace ({total} states):"]
        lines.append(_format_step(1, steps[0], max_val_chars=max_val, max_line_chars=max_line))
        if total > 6:
            lines.append(f"... ({total - 6} states omitted)")
            tail_start = total - 4
            tail_steps = steps[-5:]
        else:
            tail_start = 2
            tail_steps = steps[1:]
        for idx, step in enumerate(tail_steps, start=tail_start):
            lines.append(_format_step(idx, step, max_val_chars=max_val, max_line_chars=max_line))
        if total >= 2:
            lines.append(
                _format_state_diff(
                    total - 1,
                    steps[-2].state,
                    total,
                    steps[-1].state,
                    max_val_chars=max_val,
                    max_line_chars=max_line + 40,
                )
            )
        rendered = "\n".join(lines)
        if len(rendered) <= budget:
            return rendered
    return _truncate(rendered, budget)


def _error_hook(spec: PartSpec, diagnostic: str) -> str | None:
    """The Fill hook or action TLC's diagnostic points to: for an unassigned-variable error in a
    generated action `<A>`, its `<A>_Effect` hook if defined, else `<A>`; for an error at a line
    of `<N>Fill`, the operator enclosing that line."""
    defined = {op.name for op in (spec.reading.operators if spec.reading else ())}
    fill_ops = _fill_operators(spec)
    defined |= {name for _, name in fill_ops}
    found = _ACTION_IN_ERROR.search(diagnostic)
    if found is not None:
        action = found.group("action")
        effect = f"{action}_Effect"
        return effect if effect in defined else action
    fill_module = f"{spec.module}Fill"
    for match in _MODULE_LINE_IN_ERROR.finditer(diagnostic):
        if match.group("module") != fill_module:
            continue
        enclosing = _enclosing_operator(fill_ops, int(match.group("line")))
        if enclosing is not None:
            return enclosing
    return None


def _fill_operators(spec: PartSpec) -> tuple[tuple[int, str], ...]:
    wanted = f"{spec.module}Fill.tla"
    fill = next((f for f in spec.files if f.path.rsplit("/", 1)[-1] == wanted), None)
    if fill is None:
        return ()
    found: list[tuple[int, str]] = []
    for number, raw in enumerate(fill.text.splitlines(), start=1):
        match = _OP_DECL.match(raw)
        if match is not None:
            found.append((number, match.group(1)))
    return tuple(found)


def _enclosing_operator(operators: Sequence[tuple[int, str]], line: int) -> str | None:
    before = [name for start, name in operators if start <= line]
    return before[-1] if before else None


def culprits(run: SpecRun) -> tuple[str, ...]:
    """The properties one of which a violated run broke. TLC names a broken invariant or action
    property, the hold among them, and the temporal properties it found broken, joined by ", "
    when there are several; where it names none, the adapter gives every `PROPERTY` of the cfg,
    joined the same way. The hold is an action property, never one of a joined name's temporal
    properties, so it is left out of a joined name. Empty unless `violated`."""
    if run.outcome != "violated" or run.violated is None:
        return ()
    names = tuple(run.violated.split(", "))
    return names if len(names) == 1 else tuple(n for n in names if n != HOLD)


def _unreached(
    spec: PartSpec,
    base: SpecRun,
    path: str,
    lines: Mapping[str, int],
    models: Mapping[str, str],
    *,
    composition: bool,
) -> list[Problem]:
    """The actions the base run never takes. A step code generated from the model must be taken
    in the base run. An action the agent wrote (one its `AgentNext` takes) is reached when the
    base run or any scenario takes it: a fault the agent models as an assumption (a reply that can
    be lost) is taken only where the scenario allows it. A composition holds none of its leaves'
    agent actions: its `AgentNext` only wraps theirs, which each leaf's own check holds."""
    agent = _agent_actions(spec)
    taken_in_a_scenario = {
        action
        for run in spec.runs
        if config_kind(spec.module, run.config)[0] == "scenario"
        for action, count in run.coverage.items()
        if count > 0
    }
    out: list[Problem] = []
    for action, count in base.coverage.items():
        if count > 0 or action not in models:
            continue
        if action in agent and (composition or action in taken_in_a_scenario):
            continue
        where = "the base run or any scenario" if action in agent else "the base run"
        left = _left_at_none(spec, action) if action in agent else None
        remedy = left or "Loosen its guard or its predecessors' effects."
        out.append(
            Problem(
                "spec-step-unreached",
                f"{path}:{lines[action]}" if action in lines else path,
                f"the action {action} is never taken in {where}: its step "
                f"{models.get(action, action)} cannot be reached. {remedy}",
            )
        )
    return out


def _left_at_none(spec: PartSpec, action: str) -> str | None:
    """Why an agent's own action no run takes may be left out by the scenarios, and the remedy:
    when every scenario that sets instances runs the action it belongs to (`<A>Inst`, by its
    name `<A>_…`) at none, and at least one does (ADR 0059). None otherwise."""
    reading = spec.reading
    if reading is None:
        return None
    owners = [
        c.removesuffix("Inst")
        for c in reading.constants
        if is_instances(c) and action.startswith(c.removesuffix("Inst") + "_")
    ]
    if not owners:
        return None
    owner = max(owners, key=len)
    instances = f"{owner}Inst"
    defined = {o.name for o in reading.operators}
    scenarios = [
        (label, run.config)
        for run in spec.runs
        for kind, label in [config_kind(spec.module, run.config)]
        if kind == "scenario"
    ]
    if any(f"Scenario_{label}_{instances}" in defined for label, _ in scenarios):
        return None  # a scenario ran it with instances of its own: the guard is the reason
    zeroed = sorted(
        label for label, config in scenarios if instances in at_none(spec.module, reading, config)
    )
    if not zeroed:
        return None
    named = zeroed[0] if len(zeroed) == 1 else ", ".join(zeroed[:-1]) + " and " + zeroed[-1]
    return (
        f"A scenario runs only the actions whose Inst it sets, and {named} set none of "
        f"{owner} ({instances} = {{}}): the scenario meant to reach {action} must set "
        f"Scenario_<s>_{instances} too."
    )


def _agent_actions(spec: PartSpec) -> frozenset[str]:
    """The actions the module's `AgentNext` takes: the agent's own (a composition's wrap its
    leaves')."""
    for op in spec.reading.operators if spec.reading is not None else ():
        if op.name == "AgentNext":
            return op.calls
    return frozenset()


def verdicts(
    spec: PartSpec, properties: Sequence[str], assumptions: Mapping[str, str]
) -> tuple[Verdict, ...]:
    """What each scenario's runs (the base's included) said of each property, each from the run
    that settled it. TLC stops at the first violation, so a violated cfg ran again without what it
    broke (`spec.again`, ADR 0059): a property is `violated` with the trace of the run that broke
    it, `holds` by the run that held, and `unchecked` when the sequence ended before either (cut
    by its deadline, or on an error); so is each of a temporal violation TLC could not name among
    several properties. `assumptions` is each scenario's `@assumption` reason."""
    out: list[Verdict] = []
    for first in spec.runs:
        kind, name = config_kind(spec.module, first.config)
        if kind not in ("base", "scenario"):
            continue
        reasons = (assumptions[name],) if name in assumptions else ()
        sequence = (first, *spec.again.get(first.config, ()))
        for prop in properties:
            result, run = _settled(prop, sequence)
            out.append(
                Verdict(
                    spec.part,
                    spec.module,
                    first.config,
                    name,
                    reasons,
                    prop,
                    result,
                    run.states,
                    run.trace if result == "violated" else (),
                    spec.deadlines.get(first.config),
                )
            )
    return tuple(out)


def _settled(
    prop: str, sequence: Sequence[SpecRun]
) -> tuple[Literal["holds", "violated", "unchecked"], SpecRun]:
    """What a cfg's runs say of `prop`, and the run that says it: the run whose one culprit it
    is, the first that holds while it is still checked, else `unchecked` by the last run. A
    property among several TLC named together is taken out with them, and stays unchecked."""
    for run in sequence:
        found = culprits(run)
        if found == (prop,):
            return "violated", run
        if prop in found:
            break
        if run.outcome == "holds":
            return "holds", run
    return "unchecked", sequence[-1]
