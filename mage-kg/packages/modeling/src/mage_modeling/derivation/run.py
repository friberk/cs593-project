"""The run and its passes (spec sections 9.1, 9.1b, 11.2, 11.4 and 11.5): a derivation is a
job whose body is a flow over the parts of the model.

The root flow walks the recipe's passes; a part flow runs each stage's turns at one part. The
runner learns what to do at a part from the recipe and the stages, and never names a stage.

Everything that is not deterministic happens inside a durable task (`FlowContext.task`), so a
flow run again after a restart makes the same calls in the same order and finds what it kept.
"""

import copy
import hashlib
import json
import logging
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from functools import partial

from mage_core.agents import AgentRunner, AgentUnavailable
from mage_core.errors import ToolFailed
from mage_core.ids import Ids
from mage_core.index.excerpt import FileReader, FileUnreadable
from mage_core.jobs import Flow, FlowContext
from mage_core.json import JsonValue
from mage_core.modelstore import (
    CheckpointMetadata,
    ModelStore,
    ModelVersionId,
    is_views_projection,
    select_drifted_baseline,
)
from mage_core.recorder import RunRecorder
from mage_core.repositories import RepositoryId, RepositoryStore
from mage_core.runfiles import (
    FrozenIndex,
    FrozenIndexMismatchError,
    NotesSnapshotNotFound,
    RunFiles,
)
from mage_core.runs import (
    WORKFLOW_REVISION,
    DeriveRequest,
    RunCancelled,
    RunError,
    RunFailure,
    RunId,
)
from mage_core.specs import SpecChecker
from mage_core.sysml import ModelFacts, SysmlDocument, SysmlTool

from mage_modeling.cases import cited_files
from mage_modeling.checks import NORMALIZED_REPEAT_LIMIT, LoopDetector
from mage_modeling.conformance import check_conformance
from mage_modeling.derivation.asking import Asker
from mage_modeling.derivation.checking import Checks, digest_of, message, normalized_digest_of
from mage_modeling.derivation.errors import agent_unavailable, tool_failed
from mage_modeling.derivation.gating import Gate
from mage_modeling.derivation.invalidation import plan_invalidation
from mage_modeling.derivation.model_files import realized, root_of
from mage_modeling.derivation.names import (
    PART_FLOW,
    ROOT_FLOW,
    SPEC_FILES,
    PartCall,
    RootCall,
    pulled_up,
    shown_part,
    text,
    texts,
)
from mage_modeling.derivation.parts import PartFlow
from mage_modeling.derivation.plan import Plan
from mage_modeling.derivation.reads import read_facts, read_model, repository_folder
from mage_modeling.derivation.spec_readings import SpecChecks
from mage_modeling.derivation.turn_evidence import Evidence
from mage_modeling.derivation.turns import TurnRunner
from mage_modeling.derivation.writing import Writable
from mage_modeling.documents import is_non_text_asset
from mage_modeling.library import MAGE_FILE, MAGE_SYSML
from mage_modeling.realizations import build_realizations
from mage_modeling.recipe import MAX_ROUNDS, Pass, Recipe, RecipeInvalid, Stage, check_recipe
from mage_modeling.specs.checked import FULL, CheckDeadlines
from mage_modeling.specs.published import published_verdicts

logger = logging.getLogger(__name__)


def derive_flows(
    ports: DerivePorts,
    stages: Mapping[str, Stage],
    recipe: Recipe,
    *,
    on_finished: Callable[[RepositoryId], Awaitable[None]] | None = None,
    skills: Collection[str] = frozenset(),
    deadlines: CheckDeadlines = FULL,
    workflow_revision: int = WORKFLOW_REVISION,
    effective_policies: Mapping[str, JsonValue] | None = None,
) -> tuple[Flow, Flow]:
    """The root flow (argument `{"repository_id": …, "request": …}`) and the part flow of a
    derivation. `skills` names the canonical packaged skill folders injected from the composition
    root, which no turn may list a skill outside; `deadlines` is the profile of the specification
    checks' deadlines (`checked.PROFILES`); `workflow_revision` and `effective_policies` record
    and enforce strict checkpoint compatibility across resumable runs."""
    plan = Plan(stages, recipe, skills)
    spec_checks = SpecChecks(ports.specs, ports.files, ports.reader, deadlines)
    writable = Writable(ports.files, ports.sysml, spec_checks)
    evidence = Evidence(ports.files, ports.reader, ports.sysml, spec_checks)
    checks = Checks(
        ports.models,
        ports.files,
        ports.sysml,
        ports.repositories,
        ports.reader,
        plan,
        spec_checks,
        writable,
    )
    gate = Gate(
        ports.models, ports.files, ports.sysml, ports.repositories, checks, writable, evidence
    )
    asker = Asker(
        ports.agents,
        ports.models,
        ports.files,
        ports.sysml,
        ports.repositories,
        spec_checks,
        writable,
        evidence,
        gate,
    )
    turns = TurnRunner(ports.models, ports.files, ports.sysml, asker, gate)
    policies = _build_effective_policies(deadlines, skills, effective_policies)
    root = RootFlow(
        ports,
        plan,
        spec_checks,
        checks,
        on_finished,
        workflow_revision=workflow_revision,
        effective_policies=policies,
    )
    part = PartFlow(ports.models, ports.files, ports.sysml, plan, turns)
    return Flow(ROOT_FLOW, root.root), Flow(PART_FLOW, part.part)


def _build_effective_policies(
    deadlines: CheckDeadlines,
    skills: Collection[str],
    extra: Mapping[str, JsonValue] | None,
) -> dict[str, JsonValue]:
    sorted_skills: list[JsonValue] = list(sorted(skills))
    policies: dict[str, JsonValue] = {
        "spec_checks": deadlines.name,
        "skills": sorted_skills,
    }
    if extra is not None:
        policies.update(copy.deepcopy(dict(extra)))
    return policies


def _canonical_digests_sha256(frozen: FrozenIndex) -> str | None:
    if frozen.digests is None or not frozen.graph_sha256:
        return None
    if not (frozen.kept <= frozen.digests.keys()):
        return None
    payload = json.dumps(
        {path: frozen.digests[path] for path in sorted(frozen.digests)},
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _policies_compatible(
    saved: Mapping[str, JsonValue],
    current: Mapping[str, JsonValue],
    inherited_stages: Sequence[str],
) -> bool:
    for key in (saved.keys() | current.keys()) - {"stage_effort"}:
        if saved.get(key) != current.get(key):
            return False
    saved_effort = saved.get("stage_effort")
    current_effort = current.get("stage_effort")
    if saved_effort is None and current_effort is None:
        return True
    saved_map = {} if saved_effort is None else saved_effort
    current_map = {} if current_effort is None else current_effort
    if not isinstance(saved_map, dict) or not isinstance(current_map, dict):
        return False
    return all(saved_map.get(stage) == current_map.get(stage) for stage in inherited_stages)


@dataclass(frozen=True)
class DerivePorts:
    repositories: RepositoryStore
    agents: AgentRunner
    models: ModelStore
    sysml: SysmlTool
    files: RunFiles
    reader: FileReader  # the repository's kept files that a requirement cites, for its quote
    recorder: RunRecorder
    ids: Ids
    specs: SpecChecker  # TLA+: the specification and verdicts passes only; no other pass calls it


class RootFlow:
    """The root flow: the run and its passes, over the derivation's ports, as the plan decides,
    with the specifications' checks and the exact checks; the part flow runs each part."""

    def __init__(
        self,
        ports: DerivePorts,
        plan: Plan,
        spec_checks: SpecChecks,
        checks: Checks,
        on_finished: Callable[[RepositoryId], Awaitable[None]] | None,
        *,
        workflow_revision: int = WORKFLOW_REVISION,
        effective_policies: Mapping[str, JsonValue] | None = None,
    ) -> None:
        self._ports = ports
        self._plan = plan
        self._spec_checks = spec_checks
        self._checks = checks
        self._on_finished = on_finished
        self._workflow_revision = workflow_revision
        self._effective_policies: dict[str, JsonValue] = (
            {} if effective_policies is None else copy.deepcopy(dict(effective_policies))
        )

    async def root(self, context: FlowContext, argument: JsonValue) -> JsonValue:
        call = RootCall.from_json(argument)
        repository_id = call.repository_id
        try:
            await self._derive(context, call)
        except RunCancelled:
            raise  # whoever cancelled the run says that it ended
        except Exception as error:
            await context.task("finished", partial(self._finished, repository_id))
            if isinstance(error, ToolFailed):  # raised by a task outside every turn
                raise RunFailure(tool_failed(error)) from error
            raise
        await context.task("finished", partial(self._finished, repository_id))
        return None

    async def _finished(self, repository_id: RepositoryId) -> JsonValue:
        """Says that the run ended. That cannot fail the run: its work is done either way."""
        if self._on_finished is not None:
            try:
                await self._on_finished(repository_id)
            except Exception:
                logger.exception("the derivation of %s ended, and saying so failed", repository_id)
        return None

    async def _derive(self, context: FlowContext, call: RootCall) -> None:
        repository_id = call.repository_id
        request = call.request
        try:
            plan = self._plan.for_request(request)
            check_recipe(plan.recipe, plan.stages, plan.skills)
        except RecipeInvalid as refused:
            raise RunFailure(RunError("recipe-invalid", str(refused))) from refused
        checks = self._checks.for_request(request)
        run_id = context.run_id
        await context.task("ready", self._ready)
        await context.task("freeze", partial(self._freeze, repository_id, run_id))
        seed_state = await context.task(
            "notes", partial(self._notes_and_seed, repository_id, run_id, request, plan)
        )
        assert isinstance(seed_state, dict)
        raw_seed = seed_state.get("seed_version")
        seed_version: ModelVersionId | None = (
            None if raw_seed is None else ModelVersionId(text(raw_seed))
        )
        raw_inherited = seed_state.get("inherited")
        assert isinstance(raw_inherited, list)
        inherited = tuple(text(name) for name in raw_inherited)
        invalidated = _decode_invalidated(seed_state.get("invalidated"))
        raw_seed_parts = seed_state.get("seed_parts", [])
        assert isinstance(raw_seed_parts, list)
        seed_parts = tuple(text(name) for name in raw_seed_parts)
        raw_test_only = seed_state.get("test_only_parts", [])
        assert isinstance(raw_test_only, list)
        test_only_parts = tuple(text(name) for name in raw_test_only)
        empty_cone = bool(seed_state.get("empty_cone", False))
        is_drifted = invalidated is not None
        await context.task("begin", partial(self._begin, repository_id, run_id, seed_version))
        if seed_version is not None:
            for step_name in inherited:
                await context.task(
                    f"{step_name}/inherit",
                    partial(self._inherit_step, run_id, step_name, seed_version),
                )
        inherited_set = set(inherited)
        completed_set = set(inherited_set)
        published_any = False
        for one in plan.recipe.passes:
            if one.name in inherited_set:
                continue
            await context.step_started(one.name)
            pass_checks = checks.with_invalidated(invalidated, test_only_parts=test_only_parts)
            if plan.computed(one):
                await self._computed_pass(
                    context,
                    repository_id,
                    one,
                    plan=plan,
                    checks=pass_checks,
                    seed_version=seed_version,
                )
            else:
                pulled = await self._agent_pass(
                    context,
                    repository_id,
                    one,
                    request=request,
                    checks=pass_checks,
                    seed_version=seed_version,
                    invalidated=invalidated,
                    seed_parts=seed_parts,
                    test_only_parts=test_only_parts,
                )
                if pulled and invalidated is not None:
                    _merge_invalidated(invalidated, pulled)
            await context.task(
                f"{one.name}/ids", partial(self._add_ids, repository_id, run_id, one)
            )
            if not is_views_projection(one.name):
                completed_set.add(one.name)
            completed_semantic = tuple(
                p.name
                for p in plan.recipe.passes
                if not is_views_projection(p.name) and p.name in completed_set
            )
            record_checkpoint = (
                (one.name == "verdicts") if is_drifted else not is_views_projection(one.name)
            )
            await context.task(
                f"{one.name}/publish",
                partial(
                    self._publish,
                    repository_id,
                    run_id,
                    one,
                    completed_semantic,
                    record_checkpoint=record_checkpoint,
                ),
            )
            published_any = True
            await context.step_finished(one.name)
        if not published_any and not empty_cone and seed_version is not None and plan.recipe.passes:
            last_pass = plan.recipe.passes[-1]
            completed_semantic = tuple(
                p.name
                for p in plan.recipe.passes
                if not is_views_projection(p.name) and p.name in completed_set
            )
            await context.task(
                f"{last_pass.name}/publish",
                partial(
                    self._publish,
                    repository_id,
                    run_id,
                    last_pass,
                    completed_semantic,
                    record_checkpoint=(not is_drifted) and not is_views_projection(last_pass.name),
                ),
            )

    async def _agent_pass(
        self,
        context: FlowContext,
        repository_id: RepositoryId,
        one: Pass,
        *,
        request: DeriveRequest,
        checks: Checks,
        seed_version: ModelVersionId | None,
        invalidated: dict[str, tuple[str, ...]] | None = None,
        seed_parts: tuple[str, ...] = (),
        test_only_parts: tuple[str, ...] = (),
    ) -> dict[str, tuple[str, ...]]:
        """One root child, then the final checks, with one more root child for their problems
        until none is left, or until a root run again leaves the final checks with exactly the
        problems they had after an earlier round (ruling R42), or until the root has been run again
        `MAX_ROUNDS` times; each of the last two fails the run with the problems left."""
        run_id = context.run_id
        active_invalidated = (
            None if invalidated is None else {k: tuple(v) for k, v in invalidated.items()}
        )
        root = text(
            await context.task(f"{one.name}/root", partial(self._root_path, repository_id, run_id))
        )
        instance = f"{one.name}/{shown_part(root)}"
        call = PartCall(
            repository_id,
            one.name,
            instance,
            None,
            "",
            "0",
            request=request,
            seed_version=seed_version,
            invalidated=active_invalidated,
            seed_parts=seed_parts,
            filter_parts=True,
            test_only_parts=test_only_parts,
        )
        results = await context.children(PART_FLOW, [(instance, call.to_json())])
        for child_result in results:
            child_pulled = pulled_up(child_result)
            if child_pulled and active_invalidated is not None:
                _merge_invalidated(active_invalidated, child_pulled)
        active_checks = checks.with_invalidated(active_invalidated, test_only_parts=test_only_parts)
        redo = 0
        detector = LoopDetector[str]()  # exact any-earlier and bounded normalized repeat tracker
        while problems := message(
            checked := await context.task(
                f"{one.name}/checks.{redo}",
                partial(
                    active_checks.final_checks,
                    repository_id,
                    run_id,
                    one,
                    seed_version=seed_version,
                ),
            )
        ):
            # back to the root's agent, in its own conversation, until none is left
            reason = detector.observe(digest_of(checked), normalized_digest_of(checked))
            if reason == "exact":
                raise RunFailure(
                    RunError(
                        "derive-final-checks-stuck",
                        f"The final checks of the {one.name} pass found exactly what they found "
                        f"after an earlier round (round {redo}), so the run made no "
                        "progress and stopped (ruling R42): no work of that round cleared any "
                        f"of them. What they found:\n\n{problems}",
                    )
                )
            if reason == "normalized":
                raise RunFailure(
                    RunError(
                        "derive-final-checks-stuck",
                        f"The final checks of the {one.name} pass found the same "
                        f"coordinate-normalized problems {NORMALIZED_REPEAT_LIMIT} consecutive "
                        f"times (round {redo}), so the run made no progress and stopped "
                        "(ruling R42): no work of that round cleared any of them. What they found:"
                        f"\n\n{problems}",
                    )
                )
            if redo == MAX_ROUNDS:
                raise RunFailure(
                    RunError(
                        "derive-final-checks-stuck",
                        f"The final checks of the {one.name} pass still found problems after "
                        f"its root was run again {MAX_ROUNDS} times, so the run stopped: no work "
                        f"cleared them. What they found last:\n\n{problems}",
                    )
                )
            redo += 1
            root = text(
                await context.task(
                    f"{one.name}/root.{redo}", partial(self._root_path, repository_id, run_id)
                )
            )
            instance = f"{one.name}/{shown_part(root)}#again{redo}"
            call = PartCall(
                repository_id,
                one.name,
                instance,
                None,
                _checks_found(problems),
                str(redo),
                request=request,
                seed_version=seed_version,
                invalidated=active_invalidated,
                seed_parts=seed_parts,
                filter_parts=False,
                test_only_parts=test_only_parts,
            )
            round_results = await context.children(PART_FLOW, [(instance, call.to_json())])
            for child_result in round_results:
                child_pulled = pulled_up(child_result)
                if child_pulled and active_invalidated is not None:
                    _merge_invalidated(active_invalidated, child_pulled)
            active_checks = checks.with_invalidated(
                active_invalidated, test_only_parts=test_only_parts
            )
        return {} if active_invalidated is None else active_invalidated

    async def _computed_pass(
        self,
        context: FlowContext,
        repository_id: RepositoryId,
        one: Pass,
        *,
        plan: Plan,
        checks: Checks,
        seed_version: ModelVersionId | None,
    ) -> None:
        """One task that writes what the stages compute, then the final checks. There is no agent
        to send a problem back to, so a problem fails the run."""
        run_id = context.run_id
        await context.task(
            f"{one.name}/compute", partial(self._compute, repository_id, run_id, one, plan=plan)
        )
        checked = await context.task(
            f"{one.name}/checks.0",
            partial(checks.final_checks, repository_id, run_id, one, seed_version=seed_version),
        )
        if problems := message(checked):
            raise RunFailure(RunError("derive-computed-invalid", problems))

    async def _compute(
        self, repository_id: RepositoryId, run_id: RunId, one: Pass, *, plan: Plan
    ) -> JsonValue:
        """Writes to the draft what the pass's stages compute, each from the model as the one
        before left it, and gives the paths written. Once the model's facts cannot be read, no
        stage computes more: the final checks report the model's errors. Each stage is given the
        specifications of the draft as the final checks hold them (`_spec_inputs`, its readings
        and runs kept by their files, so none is made twice), or None when it has none."""
        draft = {d.path: d for d in await self._ports.models.documents(repository_id, run_id)}
        model = dict(draft)
        for name in one.stages:
            compute = plan.stages[name].compute
            assert compute is not None, "a computed pass has computed stages only"
            documents = tuple(model[path] for path in sorted(model) if path.endswith(".sysml"))
            facts = await read_facts(self._ports.sysml, documents)
            if facts is None:
                break
            run_dir = await self._ports.files.run_dir(repository_id, run_id)
            specs = await self._spec_checks.spec_inputs(
                await self._ports.models.texts(repository_id, run_id, suffixes=SPEC_FILES),
                facts,
                await self._ports.files.freeze(repository_id, run_id),
                await repository_folder(self._ports.repositories, repository_id, run_id),
                generator=plan.generator(one),
                within=None,
                run_id=run_id,
                run_dir=run_dir,
                piece_slug=f"compute-{one.name}",
            )
            model.update((document.path, document) for document in compute(facts, documents, specs))
        changed = [model[path] for path in sorted(model) if model[path] != draft.get(path)]
        if changed:
            await self._ports.models.write(
                repository_id, run_id, changed, message=f"Compute the {one.name} pass"
            )
        return [document.path for document in changed]

    async def _ready(self) -> JsonValue:
        """Whether the agent can be used, asked once before any pass: an agent that cannot fails
        the run with its reason before anything is frozen or written."""
        try:
            await self._ports.agents.ready()
        except AgentUnavailable as unavailable:
            raise RunFailure(agent_unavailable(unavailable)) from unavailable
        return None

    async def _freeze(self, repository_id: RepositoryId, run_id: RunId) -> JsonValue:
        frozen = await self._ports.files.freeze(repository_id, run_id)
        return frozen.version_label

    async def _select_checkpoint(
        self, repository_id: RepositoryId, run_id: RunId, plan: Plan
    ) -> tuple[ModelVersionId | None, tuple[str, ...]]:
        """Select the newest semantic publication whose verified checkpoint cleanly prefixes
        `plan`."""
        target_semantic = tuple(
            one.name for one in plan.recipe.passes if not is_views_projection(one.name)
        )
        if not target_semantic:
            return None, ()
        frozen = await self._ports.files.freeze(repository_id, run_id)
        digests_sha = _canonical_digests_sha256(frozen)
        if digests_sha is None or not frozen.graph_sha256:
            return None, ()
        versions = await self._ports.models.list_versions(repository_id, include_projections=False)
        for version in versions:
            cp = version.checkpoint
            if cp is None:
                continue
            if (
                cp.digests_sha256 != digests_sha
                or cp.graph_sha256 != frozen.graph_sha256
                or cp.code_version != frozen.version_label
                or cp.workflow_revision != self._workflow_revision
            ):
                continue
            completed = cp.completed_stages
            if (
                not completed
                or len(completed) > len(target_semantic)
                or target_semantic[: len(completed)] != completed
                or cp.last_semantic_stage != completed[-1]
            ):
                continue
            if not _policies_compatible(cp.effective_policies, self._effective_policies, completed):
                continue
            return version.id, completed
        return None, ()

    async def _notes_and_seed(
        self, repository_id: RepositoryId, run_id: RunId, request: DeriveRequest, plan: Plan
    ) -> JsonValue:
        if (
            request.scope == "drifted"
            and not request.no_resume
            and request.until == "views"
            and request.include_views
        ):
            planned = await self._plan_drifted(repository_id, run_id, request, plan)
            if planned is not None:
                return planned
        seed_version: ModelVersionId | None = None
        inherited: tuple[str, ...] = ()
        if not request.no_resume and request.scope != "drifted":
            seed_version, inherited = await self._select_checkpoint(repository_id, run_id, plan)
            if seed_version is not None and inherited:
                try:
                    await self._ports.files.seed_notes(repository_id, run_id, seed_version)
                    return {
                        "seed_version": seed_version,
                        "inherited": list(inherited),
                        "invalidated": None,
                        "empty_cone": False,
                        "seed_parts": [],
                    }
                except NotesSnapshotNotFound:
                    logger.warning(
                        "notes snapshot missing for checkpoint %s of %s; falling back to cold run",
                        seed_version,
                        repository_id,
                    )
        await self._ports.files.fresh_notes(repository_id, run_id)
        return {
            "seed_version": None,
            "inherited": [],
            "invalidated": None,
            "empty_cone": False,
            "seed_parts": [],
        }

    async def _plan_drifted(
        self, repository_id: RepositoryId, run_id: RunId, request: DeriveRequest, plan: Plan
    ) -> JsonValue | None:
        versions = await self._ports.models.list_versions(repository_id, include_projections=False)
        baseline = select_drifted_baseline(versions)
        if baseline is None:
            return None
        published = await self._ports.models.published(repository_id, baseline.id)
        if published is None:
            return None
        errors, facts = await read_model(self._ports.sysml, published.documents)
        if facts is None or errors:
            return None
        run_frozen = await self._ports.files.freeze(repository_id, run_id)
        baseline_frozen = await _safe_frozen(
            self._ports.files, repository_id, published.version.run_id
        )
        folder = await repository_folder(self._ports.repositories, repository_id, run_id)
        live_graph = await self._ports.files.code_graph(run_frozen)
        frozen_graph = (
            None if baseline_frozen is None else await self._ports.files.code_graph(baseline_frozen)
        )
        run_digests = {} if run_frozen.digests is None else dict(run_frozen.digests)
        changed_files = _changed_between(baseline_frozen, run_frozen)
        texts_map = await _collect_conformance_texts(
            self._ports.reader, folder, facts, run_frozen, run_digests
        )
        report = await check_conformance(
            self._ports.files,
            published,
            facts=facts,
            changed_files=changed_files,
            texts=texts_map,
            live_index=run_frozen,
            live_graph=live_graph,
            frozen_graph=frozen_graph,
            frozen_index=baseline_frozen,
            working_digests=run_digests,
            sysml_errors=errors,
            plan=plan,
        )
        if report.summary_status == "incomplete":
            return None
        uses_pairs = await _part_uses(self._ports.files, run_frozen, facts)
        inv_plan = plan_invalidation(
            facts,
            report=report,
            request_parts=request.parts,
            code=run_frozen.code,
            tests=run_frozen.tests,
            kept=run_frozen.kept,
            uses=uses_pairs,
            graph=live_graph,
            model_files=frozenset(d.path for d in published.documents),
        )
        if inv_plan.fallback_to_full:
            return None
        try:
            await self._ports.files.seed_notes(repository_id, run_id, baseline.id)
        except NotesSnapshotNotFound:
            logger.warning(
                "notes snapshot missing for drifted baseline %s of %s; falling back to cold run",
                baseline.id,
                repository_id,
            )
            return None
        seed_parts = sorted(
            {element.qualified_name for element in facts.elements if element.kind == "part def"}
        )
        seed_parts_json: list[JsonValue] = list(seed_parts)
        if inv_plan.is_empty and not report.findings:
            empty_inherited: list[JsonValue] = [one.name for one in plan.recipe.passes]
            empty_invalidated: dict[str, JsonValue] = {}
            return {
                "seed_version": baseline.id,
                "inherited": empty_inherited,
                "invalidated": empty_invalidated,
                "empty_cone": True,
                "seed_parts": seed_parts_json,
                "test_only_parts": [],
            }
        if inv_plan.is_empty and report.findings:
            req_inherited: list[JsonValue] = [
                "system",
                "structure",
                "behavior",
                "verification",
                "specification",
            ]
            req_invalidated: dict[str, JsonValue] = {
                k: list[JsonValue](v) for k, v in inv_plan.invalidated.items()
            }
            return {
                "seed_version": baseline.id,
                "inherited": req_inherited,
                "invalidated": req_invalidated,
                "empty_cone": False,
                "seed_parts": seed_parts_json,
                "test_only_parts": [],
            }
        payload = inv_plan.to_json(seed_version=baseline.id)
        payload["empty_cone"] = False
        payload["seed_parts"] = seed_parts_json
        return payload

    async def _begin(
        self, repository_id: RepositoryId, run_id: RunId, seed_version: ModelVersionId | None
    ) -> JsonValue:
        if seed_version is not None:
            await self._ports.models.begin_run_from(repository_id, run_id, seed_version)
            return None
        seed = SysmlDocument(MAGE_FILE, MAGE_SYSML)
        await self._ports.models.begin_run(repository_id, run_id, seed=[seed])
        return None

    async def _inherit_step(
        self, run_id: RunId, step_name: str, seed_version: ModelVersionId
    ) -> JsonValue:
        await self._ports.recorder.step_inherited(run_id, step_name, seed_version=seed_version)
        return seed_version

    async def _root_path(self, repository_id: RepositoryId, run_id: RunId) -> JsonValue:
        return root_of(await self._ports.models.documents(repository_id, run_id))

    async def _add_ids(self, repository_id: RepositoryId, run_id: RunId, one: Pass) -> JsonValue:
        """MAGE's ids on the elements that have none: one `ProjectRef` per package (the
        repository's id, stable across runs and passes) and a new `ElementId` per element."""
        ports = self._ports
        documents = await ports.models.documents(repository_id, run_id)
        identified = await ports.sysml.add_ids(
            documents, project_id=repository_id, new_id=partial(ports.ids.new, "el")
        )
        changed = [new for old, new in zip(documents, identified, strict=True) if new != old]
        if changed:
            await ports.models.write(
                repository_id, run_id, changed, message=f"Add ids after the {one.name} pass"
            )
        return None

    async def _publish(
        self,
        repository_id: RepositoryId,
        run_id: RunId,
        one: Pass,
        completed_semantic: tuple[str, ...],
        *,
        record_checkpoint: bool = True,
    ) -> JsonValue:
        frozen = await self._ports.files.freeze(repository_id, run_id)
        draft_docs = await self._ports.models.documents(repository_id, run_id)
        facts = await read_facts(self._ports.sysml, draft_docs)
        realizations = (
            build_realizations(facts, verdicts=published_verdicts(draft_docs, ()))
            if facts is not None
            else None
        )
        checkpoint: CheckpointMetadata | None = None
        if record_checkpoint and not is_views_projection(one.name) and completed_semantic:
            digests_sha = _canonical_digests_sha256(frozen)
            checkpoint = CheckpointMetadata(
                last_semantic_stage=completed_semantic[-1],
                completed_stages=completed_semantic,
                code_version=frozen.version_label,
                digests_sha256=digests_sha or "",
                graph_sha256=frozen.graph_sha256 or "",
                workflow_revision=self._workflow_revision,
                effective_policies=dict(self._effective_policies),
            )
        version = await self._ports.models.publish(
            repository_id,
            run_id,
            one.name,
            code_version=frozen.version_label,
            checkpoint=checkpoint,
            realizations=realizations,
        )
        if checkpoint is not None:
            await self._ports.files.snapshot_notes(repository_id, run_id, version.id)
        await self._ports.recorder.model_changed(repository_id, version.id)
        return version.id


def _checks_found(problems: str) -> str:
    return (
        "MAGE's exact checks over the whole model found these problems once every part had "
        "finished. Fix each of them: in the files you may write, or, where the file is another "
        f"agent's, by naming its piece to do again with an instruction.\n\n{problems}"
    )


def _decode_invalidated(raw: JsonValue) -> dict[str, tuple[str, ...]] | None:
    if raw is None:
        return None
    assert isinstance(raw, dict), f"expected an object for invalidated, got {raw!r}"
    return {key: texts(items) for key, items in raw.items()}


def _merge_invalidated(
    target: dict[str, tuple[str, ...]], addition: Mapping[str, tuple[str, ...]]
) -> None:
    for pass_name, part_names in addition.items():
        if not part_names:
            continue
        existing = list(target.get(pass_name, ()))
        seen = set(existing)
        for name in part_names:
            if name not in seen:
                existing.append(name)
                seen.add(name)
        target[pass_name] = tuple(existing)


async def _safe_frozen(
    files: RunFiles, repository_id: RepositoryId, run_id: RunId
) -> FrozenIndex | None:
    try:
        return await files.frozen(repository_id, run_id)
    except FrozenIndexMismatchError, OSError:
        return None


def _changed_between(baseline: FrozenIndex | None, current: FrozenIndex) -> tuple[str, ...]:
    if baseline is None or baseline.digests is None or current.digests is None:
        return ()
    return tuple(
        sorted(
            path
            for path in (baseline.kept | current.kept)
            if path not in baseline.kept
            or path not in current.kept
            or baseline.digests.get(path) != current.digests.get(path)
        )
    )


async def _collect_conformance_texts(
    reader: FileReader,
    folder: str,
    facts: ModelFacts,
    frozen: FrozenIndex,
    digests: Mapping[str, str],
) -> dict[str, str]:
    candidates = (frozen.kept | cited_files(facts, frozen.kept)) - frozenset()
    collected: dict[str, str] = {}
    for path in sorted(candidates):
        if path not in frozen.kept or is_non_text_asset(path):
            continue
        verified = await reader.read_verified(folder, path, digests)
        if verified.status == "ok" and verified.text is not None:
            collected[path] = verified.text
            continue
        try:
            collected[path] = await reader.read_text(folder, path)
        except FileUnreadable:
            continue
    return collected


async def _part_uses(
    files: RunFiles, frozen: FrozenIndex, facts: ModelFacts
) -> frozenset[tuple[str, str]]:
    untested = frozen.code - frozen.tests
    groups = {
        element.qualified_name: realized(facts, element.qualified_name, untested)
        for element in facts.elements
        if element.kind == "part def" and element.realizations
    }
    return await files.uses(frozen, groups) if groups else frozenset()
