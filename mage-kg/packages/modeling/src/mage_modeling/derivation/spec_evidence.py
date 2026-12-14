"""The evidence of a specification turn: the files code generates, the specification as it
stands, the ways into the part's code and their exits, and the shape of its code.
"""

import hashlib
import json
import posixpath
from collections.abc import Collection, Sequence
from pathlib import Path
from typing import Literal, cast

from mage_core.agents import CheckedVerdict
from mage_core.index.excerpt import FileReader
from mage_core.index.graph import CodeGraph
from mage_core.json import JsonValue
from mage_core.runfiles import NOT_USES, FrozenIndex, RunFiles
from mage_core.specs import SpecFile
from mage_core.sysml import ModelFacts, SysmlDocument, SysmlTool

from mage_modeling.cases import reach_groups
from mage_modeling.derivation.errors import read_verified_texts
from mage_modeling.derivation.model_files import declares, realized
from mage_modeling.derivation.names import SPEC_FILES, definition_of
from mage_modeling.derivation.part_graph import code_shape, reach_of_tests, ways_of_parts
from mage_modeling.derivation.plan import Generator
from mage_modeling.derivation.reads import read_model
from mage_modeling.derivation.spec_readings import Completed, SpecChecks, given_to_checker
from mage_modeling.evidence import (
    MAX_SPEC_CALLS,
    CalleePropertyVerdict,
    CalleeVerdictSummary,
    VerdictStatus,
    no_code,
    render_exits,
    render_generated,
    render_owed_exits,
    render_specification,
    undeclared,
    unreadable,
)
from mage_modeling.recipe import PartRef, Turn
from mage_modeling.specs import PartSpec
from mage_modeling.specs.checked import part_tags, spec_parts
from mage_modeling.specs.checked import spec_verdicts as part_spec_verdicts
from mage_modeling.specs.compose import leaves_under
from mage_modeling.specs.configs import configs
from mage_modeling.specs.context import spec_context
from mage_modeling.specs.exits import way_in_exits
from mage_modeling.specs.generate import left_out, not_specified
from mage_modeling.specs.layout import FILL, own_files, spec_folder
from mage_modeling.specs.opened import not_kept_specifications, open_obligations
from mage_modeling.specs.owed_exits import behavior_answered
from mage_modeling.specs.tags import read_tags
from mage_modeling.specs.verdicts import Verdict

CALLEE_VERDICT_SUFFIX = ".callee-verdict.json"
CALLEE_VERDICTS_DIR = "callee-verdicts"


async def generated_text(
    run_files: RunFiles,
    spec_checks: SpecChecks,
    generator: Generator,
    part: PartRef,
    facts: ModelFacts,
    checkout: Path,
    *,
    caps: dict[str, int] | None = None,
) -> str:
    """What MAGE generates for the Fill files of the turn at `part`, shown read-only to its
    agent and its review: every module and cfg beside each Fill in the part's folder, whole and
    as `_complete` gives them, which is what the exact checks give the checker, then each
    definition of the turn the generator writes nothing for, with why (`not_specified`)."""
    files = await run_files.texts(checkout, SPEC_FILES)
    completed = await spec_checks.complete(
        generator,
        part,
        facts,
        files,
        within=None if part.is_root else part.path,
        run=True,
    )
    fills = {file.path: file.text for file in completed.files if file.path.endswith(FILL)}
    reasons = not_specified(definition_of(part), facts, fills=fills)
    return render_generated(
        _beside(completed, facts, spec_folder(part.file)),
        [(found.where, found.reason) for found in reasons],
        left_out=[(found.where, found.reason) for found in left_out(definition_of(part), facts)],
        caps=caps,
    )


async def specification_text(
    run_files: RunFiles,
    spec_checks: SpecChecks,
    turn: Turn,
    part: PartRef,
    documents: Sequence[SysmlDocument],
    facts: ModelFacts | None,
    frozen: FrozenIndex,
    checkout: Path,
    *,
    caps: dict[str, int] | None = None,
    max_calls: int | None = MAX_SPEC_CALLS,
) -> str:
    """What a specification turn starts from for the part: its code files and calls, its
    actions and ports as the model has them, the requirements its part or its system
    satisfies, its own test files and the verdicts so far (`spec_context`): those of the
    runs the checks made of the checkout's files as they are now, which the evidence never
    makes itself."""
    if facts is None:
        return unreadable("specification")
    definition = definition_of(part)
    if not declares(facts, definition, part.file):
        return undeclared("specification", definition, part.file)
    files = run_files
    model_files = frozenset(document.path for document in documents)
    groups = reach_groups(facts, model_files, frozen.code, frozen.tests)
    reach = await reach_of_tests(files, frozen, groups)
    graph = await files.code_graph(frozen)
    spec_files = await files.texts(checkout, SPEC_FILES)
    checked = await spec_checks.spec_inputs(
        spec_files,
        facts,
        frozen,
        "",
        generator=turn.generates,
        within=part.path,
        own_part=part if turn.generates is not None else None,
        run=False,
    )
    verdicts: tuple[Verdict, ...] = (
        ()
        if checked is None
        else tuple(v for spec in checked.parts for v in part_spec_verdicts(spec))
    )
    context = spec_context(definition, facts, graph, frozen.tests, reach, verdicts)
    callee_summaries = await _callee_verdict_summaries(
        files, definition, part.path, facts, frozen, graph, spec_files
    )
    return render_specification(context, callee_summaries, caps=caps, max_calls=max_calls)


async def spec_verdicts(
    run_files: RunFiles,
    sysml: SysmlTool,
    spec_checks: SpecChecks,
    turn: Turn,
    part: PartRef,
    frozen: FrozenIndex,
    checkout: Path,
) -> tuple[CheckedVerdict, ...]:
    """Checked specification verdicts for an accepted checkout image (read-only)."""
    documents = await run_files.model_files(checkout)
    _, facts = await read_model(sysml, documents)
    if facts is None:
        return ()
    texts = await run_files.texts(checkout, SPEC_FILES)
    checked = await spec_checks.spec_inputs(
        texts,
        facts,
        frozen,
        "",
        generator=turn.generates,
        within=part.path,
        own_part=part,
        run=False,
    )
    verdicts: tuple[Verdict, ...] = (
        ()
        if checked is None
        else tuple(v for spec in checked.parts for v in part_spec_verdicts(spec))
    )
    return tuple(CheckedVerdict(v.property, v.config, v.result) for v in verdicts)


async def exits_text(
    run_files: RunFiles,
    reader: FileReader,
    part: PartRef,
    facts: ModelFacts | None,
    frozen: FrozenIndex,
    folder: str,
    *,
    caps: dict[str, int] | None = None,
) -> str:
    """The ways into the part's code, test files left out, each with its exits as its file's
    text in the repository's `folder` gives them (`way_in_exits`), verified against
    `frozen.digests`."""
    if facts is None:
        return unreadable("exits")
    files = realized(facts, definition_of(part), frozen.code - frozen.tests)
    if not files:
        return no_code("exits")
    graph = await run_files.code_graph(frozen)
    texts = await read_verified_texts(reader, folder, files, frozen.digests)
    definition = definition_of(part)
    performed = {p.action for p in facts.performs if p.performer == definition and p.action}
    # what the behavior already answers is marked, and owes nothing here (mtk-dq6.55)
    answered = behavior_answered(facts, performed)
    return render_exits(way_in_exits(graph, frozenset(files), texts), answered, caps=caps)


async def owed_exits_text(
    run_files: RunFiles,
    reader: FileReader,
    part: PartRef,
    facts: ModelFacts | None,
    frozen: FrozenIndex,
    folder: str,
    *,
    caps: dict[str, int] | None = None,
) -> str:
    """The ways into the part's code its behavior owes, and their exits: what the checks hold
    it to (`ways_of_parts`, `render_owed_exits`)."""
    if facts is None:
        return unreadable("owed exits")
    found = await ways_of_parts(run_files, reader, facts, frozen, folder, (definition_of(part),))
    if not found:
        return no_code("owed exits")
    return render_owed_exits(found[0], caps=caps)


async def shape_text(
    run_files: RunFiles,
    part: PartRef,
    facts: ModelFacts | None,
    frozen: FrozenIndex,
    *,
    caps: dict[str, int] | None = None,
) -> str:
    """The shape of the code graph over the part's code files (all of them at the root), the
    test files left out (`code_shape`). Below the root the files come from the part's
    patterns, in the model."""
    code = frozen.code - frozen.tests
    if not part.is_root:
        if facts is None:
            return unreadable("shape")
        code = realized(facts, definition_of(part), code)
        if not code:
            return no_code("shape")
    return await code_shape(run_files, frozen, code, caps=caps)


def _beside(completed: Completed, facts: ModelFacts, folder: str) -> tuple[SpecFile, ...]:
    """The files code writes for each Fill in `folder` (a turn's: its part's and each piece's it
    models in place), by Fill and then by path: the module's run module, its state, a
    composition's system and the cfgs; never the Fill, which is the agent's."""
    return tuple(
        file
        for _, module, fill in spec_parts(completed.files, facts)
        if posixpath.dirname(fill) == folder
        for file in own_files(module, fill, completed.files)
        if file.path in completed.generated and file.path != fill
    )


def callee_verdict_path(module: str) -> str:
    """Relative path under `run_dir` where a merged callee module's verdict summary is stored."""
    return f"{CALLEE_VERDICTS_DIR}/{module}{CALLEE_VERDICT_SUFFIX}"


def callee_input_digest(module: str, fill_path: str, spec_files: Sequence[SpecFile]) -> str:
    """Deterministic SHA-256 digest of the merged checker inputs for `module`."""
    modules = [file for file in spec_files if file.path.endswith(".tla")]
    given = given_to_checker(module, fill_path, modules)
    cfgs = [file for file in own_files(module, fill_path, spec_files) if file.path.endswith(".cfg")]
    combined = sorted({file.path: file for file in (*given, *cfgs)}.values(), key=lambda f: f.path)
    payload = [[file.path, file.text] for file in combined]
    return hashlib.sha256(json.dumps(payload).encode("utf-8")).hexdigest()


def _fill_metadata(
    files: Sequence[SpecFile], fill_path: str
) -> tuple[tuple[str, ...], tuple[str, ...], str | None]:
    """Read open obligations, `@not-kept` reasons, and `@nothing` from `files` / `fill_path`."""
    open_items = open_obligations(files)
    not_kept = tuple(reason for _, reason in not_kept_specifications(files))
    fill_file = next((file for file in files if file.path == fill_path), None)
    nothing: str | None = None
    if fill_file is not None:
        raw_nothing = read_tags(fill_file.text, fill_file.path).nothing
        if raw_nothing is not None and raw_nothing.strip():
            nothing = raw_nothing.strip()
    return open_items, not_kept, nothing


def summarize_callee_spec(
    spec: PartSpec,
    fill_path: str,
    spec_files: Sequence[SpecFile],
    *,
    expected_cfgs: int | None = None,
) -> CalleeVerdictSummary:
    """Build a compact `CalleeVerdictSummary` from a cached `PartSpec` and merged `spec_files`."""
    digest = callee_input_digest(spec.module, fill_path, spec_files)
    open_items, not_kept, nothing = _fill_metadata(spec.files, fill_path)
    verdicts = part_spec_verdicts(spec)
    compact_verdicts = tuple(
        CalleePropertyVerdict(
            property=v.property,
            scenario=v.scenario,
            result=v.result,
            states=v.states,
            assumptions=v.assumptions,
            trace=tuple(step.action for step in v.trace),
            deadline=v.deadline,
        )
        for v in verdicts
    )
    cache_complete = (
        spec.reading is not None
        and len(spec.runs) > 0
        and (expected_cfgs is None or len(spec.runs) == expected_cfgs)
    )
    status: VerdictStatus
    if not_kept:
        status = "not_kept"
    elif not cache_complete:
        status = "unavailable"
    elif any(v.result == "violated" for v in verdicts):
        status = "violated"
    elif open_items:
        status = "open_obligations"
    elif any(v.result == "unchecked" for v in verdicts):
        status = "unchecked"
    else:
        status = "verified"
    return CalleeVerdictSummary(
        part=spec.part,
        module=spec.module,
        fill_path=fill_path,
        input_digest=digest,
        verdict_status=status,
        verdicts=compact_verdicts if cache_complete else (),
        open_obligations=open_items,
        not_kept=not_kept,
        nothing=nothing,
    )


def serialize_callee_summary(summary: CalleeVerdictSummary) -> str:
    """Serialize `CalleeVerdictSummary` to compact deterministic JSON."""
    payload: dict[str, JsonValue] = {
        "part": summary.part,
        "module": summary.module,
        "fill_path": summary.fill_path,
        "input_digest": summary.input_digest,
        "verdict_status": summary.verdict_status,
        "verdicts": [
            {
                "property": v.property,
                "scenario": v.scenario,
                "result": v.result,
                "states": v.states,
                "assumptions": list(v.assumptions),
                "trace": list(v.trace),
                "deadline": v.deadline,
            }
            for v in summary.verdicts
        ],
        "open_obligations": list(summary.open_obligations),
        "not_kept": list(summary.not_kept),
        "nothing": summary.nothing,
    }
    return json.dumps(payload, sort_keys=True, indent=2) + "\n"


_VALID_STATUSES = frozenset(
    {"verified", "violated", "unchecked", "open_obligations", "not_kept", "unavailable"}
)
_VALID_RESULTS = frozenset({"holds", "violated", "unchecked"})


def parse_callee_summary(text: str) -> CalleeVerdictSummary | None:
    """Parse a persisted JSON callee verdict summary; returns `None` when malformed."""
    try:
        raw: object = json.loads(text)
    except ValueError:
        return None
    if not isinstance(raw, dict):
        return None
    data = cast(dict[str, object], raw)
    part = data.get("part")
    module = data.get("module")
    fill_path = data.get("fill_path")
    input_digest = data.get("input_digest")
    status = data.get("verdict_status")
    if (
        not isinstance(part, str)
        or not isinstance(module, str)
        or not isinstance(fill_path, str)
        or not isinstance(input_digest, str)
        or not isinstance(status, str)
        or status not in _VALID_STATUSES
    ):
        return None
    verdicts_raw = data.get("verdicts")
    if not isinstance(verdicts_raw, list):
        return None
    verdicts: list[CalleePropertyVerdict] = []
    for item in cast(list[object], verdicts_raw):
        parsed = _parse_property_verdict(item)
        if parsed is None:
            return None
        verdicts.append(parsed)
    open_items = _string_tuple(data.get("open_obligations"))
    not_kept = _string_tuple(data.get("not_kept"))
    nothing_raw = data.get("nothing")
    nothing = nothing_raw if isinstance(nothing_raw, str) else None
    if open_items is None or not_kept is None:
        return None
    return CalleeVerdictSummary(
        part=part,
        module=module,
        fill_path=fill_path,
        input_digest=input_digest,
        verdict_status=cast(VerdictStatus, status),
        verdicts=tuple(verdicts),
        open_obligations=open_items,
        not_kept=not_kept,
        nothing=nothing,
    )


def _parse_property_verdict(item: object) -> CalleePropertyVerdict | None:
    if not isinstance(item, dict):
        return None
    entry = cast(dict[str, object], item)
    prop = entry.get("property")
    scenario = entry.get("scenario")
    result = entry.get("result")
    states = entry.get("states", 0)
    assumptions = _string_tuple(entry.get("assumptions", []))
    trace = _string_tuple(entry.get("trace", []))
    deadline_raw = entry.get("deadline")
    if (
        not isinstance(prop, str)
        or not isinstance(scenario, str)
        or not isinstance(result, str)
        or result not in _VALID_RESULTS
        or not isinstance(states, int)
        or isinstance(states, bool)
        or assumptions is None
        or trace is None
    ):
        return None
    deadline = (
        float(deadline_raw)
        if isinstance(deadline_raw, int | float) and not isinstance(deadline_raw, bool)
        else None
    )
    return CalleePropertyVerdict(
        property=prop,
        scenario=scenario,
        result=cast(Literal["holds", "violated", "unchecked"], result),
        states=states,
        assumptions=assumptions,
        trace=trace,
        deadline=deadline,
    )


def _string_tuple(value: object) -> tuple[str, ...] | None:
    if not isinstance(value, list):
        return None
    items = cast(list[object], value)
    if not all(isinstance(entry, str) for entry in items):
        return None
    return tuple(cast(list[str], items))


async def persist_callee_verdicts(
    run_files: RunFiles,
    run_dir: Path,
    spec_checks: SpecChecks | None,
    spec_files: Sequence[SpecFile],
    facts: ModelFacts | None,
    frozen: FrozenIndex,
    generator: Generator | None,
    folders: Collection[str],
) -> tuple[str, ...]:
    """Compute and persist compact callee verdict summaries for merged parts under `folders`.

    Reads only cached checker results (`run=False`) so no checker execution happens at wave
    boundaries; when cached checker runs are absent (e.g. after a restart before persistence),
    records `verdict_status="unavailable"` (or `"not_kept"` when `@not-kept` is on the Fill).
    """
    if not folders:
        return ()
    target_folders = tuple(folders)
    found = [
        (part_name, module, fill)
        for part_name, module, fill in spec_parts(spec_files, facts)
        if _in_any_folder(posixpath.dirname(fill), target_folders)
    ]
    if not found:
        return ()
    documents: list[SysmlDocument] = []
    modules: list[str] = []
    for part_name, module, fill in found:
        folder = posixpath.dirname(fill)
        part_own_files = own_files(module, fill, spec_files)
        summary: CalleeVerdictSummary | None = None
        if spec_checks is not None and facts is not None:
            checked = await spec_checks.spec_inputs(
                spec_files,
                facts,
                frozen,
                "",
                generator=generator,
                within=folder,
                run=False,
            )
            matched_spec = (
                next(
                    (s for s in checked.parts if s.module == module and s.part == part_name),
                    None,
                )
                if checked is not None
                else None
            )
            if matched_spec is not None and matched_spec.reading is not None:
                expected = len(
                    configs(matched_spec.module, matched_spec.reading, part_tags(matched_spec))
                )
                summary = summarize_callee_spec(
                    matched_spec, fill, spec_files, expected_cfgs=expected
                )
        if summary is None:
            open_items, not_kept, nothing = _fill_metadata(part_own_files, fill)
            status: VerdictStatus = "not_kept" if not_kept else "unavailable"
            summary = CalleeVerdictSummary(
                part=part_name,
                module=module,
                fill_path=fill,
                input_digest=callee_input_digest(module, fill, spec_files),
                verdict_status=status,
                verdicts=(),
                open_obligations=open_items,
                not_kept=not_kept,
                nothing=nothing,
            )
        documents.append(
            SysmlDocument(callee_verdict_path(module), serialize_callee_summary(summary))
        )
        modules.append(module)
    await run_files.write_model_files(run_dir, documents)
    return tuple(modules)


def _in_any_folder(folder: str, targets: tuple[str, ...]) -> bool:
    return any(folder == target or folder.startswith(f"{target}/") for target in targets)


def _run_dir_from_frozen(frozen: FrozenIndex) -> Path:
    parent = frozen.graph_file.parent
    return parent.parent if parent.name == "index" else parent


async def _callee_verdict_summaries(
    run_files: RunFiles,
    definition: str,
    part_path: str,
    facts: ModelFacts,
    frozen: FrozenIndex,
    graph: CodeGraph,
    spec_files: Sequence[SpecFile],
) -> tuple[CalleeVerdictSummary, ...]:
    """Load persisted callee verdict summaries for merged callee parts used by `definition`."""
    candidates = [
        (part_name, module, fill)
        for part_name, module, fill in spec_parts(spec_files, facts)
        if part_name != definition and posixpath.dirname(fill) != part_path
    ]
    if not candidates:
        return ()

    untested = frozen.code - frozen.tests
    own_code = realized(facts, definition, untested)
    groups: dict[str, frozenset[str]] = {definition: own_code}
    for callee_part, _, _ in candidates:
        if callee_part not in groups:
            groups[callee_part] = realized(facts, callee_part, untested)

    used_parts: set[str] = {
        used
        for user, used in await run_files.uses(frozen, groups)
        if user == definition and used != definition
    }
    file_by_id = {node.id: node.file for node in graph.nodes if node.file is not None}
    for relation in graph.relations:
        if relation.relation in NOT_USES:
            continue
        source_file = file_by_id.get(relation.source)
        target_file = file_by_id.get(relation.target)
        if source_file is None or target_file is None or source_file not in own_code:
            continue
        for callee_part, callee_files in groups.items():
            if callee_part != definition and target_file in callee_files:
                used_parts.add(callee_part)

    leaves: set[str]
    try:
        leaves = set(leaves_under(definition, facts))
    except ValueError:
        leaves = set()
    used_parts.update(
        callee_part
        for callee_part, _, _ in candidates
        if callee_part in leaves and callee_part != definition
    )

    used_candidates = [item for item in candidates if item[0] in used_parts]
    if not used_candidates:
        return ()

    persisted_files = await run_files.texts(_run_dir_from_frozen(frozen), (CALLEE_VERDICT_SUFFIX,))
    by_module: dict[str, CalleeVerdictSummary] = {}
    for file in persisted_files:
        parsed = parse_callee_summary(file.text)
        if parsed is not None:
            by_module[parsed.module] = parsed

    summaries: list[CalleeVerdictSummary] = []
    for callee_part, module, fill in sorted(used_candidates):
        expected_digest = callee_input_digest(module, fill, spec_files)
        persisted = by_module.get(module)
        if (
            persisted is not None
            and persisted.part == callee_part
            and persisted.fill_path == fill
            and persisted.input_digest == expected_digest
        ):
            summaries.append(persisted)
        else:
            part_own_files = own_files(module, fill, spec_files)
            open_items, not_kept, nothing = _fill_metadata(part_own_files, fill)
            summaries.append(
                CalleeVerdictSummary(
                    part=callee_part,
                    module=module,
                    fill_path=fill,
                    input_digest=expected_digest,
                    verdict_status="unavailable",
                    verdicts=(),
                    open_obligations=open_items,
                    not_kept=not_kept,
                    nothing=nothing,
                )
            )
    return tuple(summaries)
