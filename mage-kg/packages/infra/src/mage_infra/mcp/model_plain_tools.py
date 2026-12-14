"""Plain-text MCP model tools (`repositories`, `derive`, `run`, `cancel`, `model`, `views`,
`view`, `findings`, `touches`) and their argument schemas and renderers."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Literal

from mage_core import usecases
from mage_core.index.graph import LoadedGraph
from mage_core.index.model import IndexFailure
from mage_core.repositories import RepositoryNotFound, RepositoryNotIndexed
from mage_core.runs import DeriveRequest, DeriveScope, Run, RunNotCancellable, RunNotFound
from mage_core.sysml import RenderedView, ViewNotRendered
from mage_core.usecases import AppPorts, DeriveNoDrift, ModelView
from mage_modeling.findings import ModelFindingsReport, render_findings
from mage_modeling.touches import Touched, TouchesReport, touches, touches_with_callers
from pydantic import Field, model_validator

from mage_infra.mcp import trace_queries
from mage_infra.mcp.model_snapshots import (
    ANSWER_LIMIT,
    FINDING_LABELS,
    NO_REPOSITORY,
    NO_RUN,
    RepositoryArguments,
    compute_findings_report,
    frozen_loaded_graph,
    make_model_tool,
    pin_model,
)
from mage_infra.mcp.tools import Arguments, Caller, NoArguments, Tool

_NOT_TOLD = (
    "These are not told here, since they need the code graph (the relations of the test files "
    "and the code files read in place), which the published model does not hold: the parts no "
    "test file reaches, the ways in with one path out that no action is tied to, the cases "
    "backed by a reading, and the claims that rest on no observation."
)


class DeriveArguments(RepositoryArguments):
    until: Literal[
        "system",
        "structure",
        "behavior",
        "verification",
        "requirements",
        "specification",
        "verdicts",
        "views",
    ] = Field(
        default="views",
        description="Target pass to derive through (default: 'views', the full 8-pass run).",
    )
    include_views: bool = Field(
        default=True,
        description="Whether to compute model views (full `views` or interim projection).",
    )
    no_resume: bool = Field(
        default=False,
        description="When true, ignore verified checkpoints and derive from scratch.",
    )
    no_cache: bool = Field(
        default=False,
        description="When true, bypass cached stage outputs and recompute cold.",
    )
    scope: DeriveScope = Field(
        default="full",
        description=(
            "Derivation scope: 'full' (all parts, default) or 'drifted' "
            "(refresh impacted parts only against the latest full semantic baseline)."
        ),
    )
    parts: list[str] = Field(
        default_factory=list,
        description=(
            "Optional qualified part names to refresh alongside detected drift "
            "(valid only when `scope` is 'drifted')."
        ),
    )


class ModelArguments(RepositoryArguments):
    file: str | None = Field(
        default=None,
        description="One file of the model, by its path in the model; empty: the list of files "
        "and their text.",
    )
    first: int | None = Field(
        default=None, description="With `file`: the first line to show (from 1)."
    )
    last: int | None = Field(default=None, description="With `file`: the last line to show.")


class ViewArguments(RepositoryArguments):
    name: str = Field(description="A view's qualified name, as `views` lists it.")


class TouchesArguments(RepositoryArguments):
    paths: list[str] = Field(
        default_factory=list,
        description="Files of the repository, by their path in the repository.",
    )
    symbols: list[str] = Field(
        default_factory=list,
        description=(
            "Symbol targets (`<path>#<symbol>` or symbol name) to seed reverse-caller lookup."
        ),
    )
    include_callers: bool = Field(
        default=False,
        description="When true, also walk transitive reverse callers (`calls`, `indirect_call`) in "
        "the model's frozen code graph.",
    )
    depth: int = Field(
        default=2,
        ge=1,
        description="Maximum caller depth when `include_callers` is true (at least 1).",
    )

    @model_validator(mode="after")
    def _require_paths_or_symbols(self) -> TouchesArguments:
        if not self.paths and not self.symbols:
            raise ValueError("Provide at least one path in `paths` or symbol in `symbols`.")
        return self


class RunArguments(Arguments):
    run: str = Field(description="A run's id, as `derive` answered it.")


class _PlainModelTools:
    def __init__(self, ports: Callable[[], AppPorts], limit: int) -> None:
        self._ports = ports
        self._limit = limit

    async def repositories(self, _caller: Caller, _arguments: NoArguments) -> str:
        ports = self._ports()
        views = await usecases.list_repositories(ports)
        if not views:
            return "MAGE has no repositories yet."
        lines: list[str] = []
        for view in views:
            repository = view.repository
            published = await usecases.published_model(ports, repository.id)
            model = "no model yet" if published is None else _version(published)
            lines += [
                f"{repository.id}: {repository.name}",
                f"  index: {_index(view.index.status, view.index.failure)}",
                f"  model: {model}",
            ]
            if view.last_run is not None:
                lines.append(f"  last run: {view.last_run.id}, {view.last_run.status.value}")
        return "\n".join(lines)

    async def derive(
        self, _caller: Caller, arguments: RepositoryArguments | DeriveArguments
    ) -> str:
        ports = self._ports()
        repository = arguments.repository
        if await ports.repositories.get(repository) is None:
            return NO_REPOSITORY.format(repository)
        request = (
            DeriveRequest(
                until=arguments.until,
                include_views=arguments.include_views,
                no_resume=arguments.no_resume,
                no_cache=arguments.no_cache,
                scope=arguments.scope,
                parts=tuple(arguments.parts),
            )
            if isinstance(arguments, DeriveArguments)
            else DeriveRequest()
        )
        try:
            start = await usecases.start_derive_without_waiting(ports, repository, request)
        except RepositoryNotFound:
            return NO_REPOSITORY.format(repository)
        except RepositoryNotIndexed:
            return (
                f"Repository {repository} has no index yet. MAGE can derive its models once it "
                "has indexed the code: ask `repositories` again in a moment."
            )
        except DeriveNoDrift:
            return (
                f"Repository {repository} has no drifted parts against its baseline: nothing to "
                "refresh. Pass explicit `parts` with `scope='drifted'` to refresh specific parts, "
                "or `scope='full'` to re-derive everything."
            )
        if not start.started:
            return _running(start.run)
        run = start.run
        target = f" (until {run.request.until})" if run.request.until != "views" else ""
        if run.is_terminal:
            error = f" ({run.error.type}): {run.error.detail}" if run.error else ""
            return f"Run {run.id} of {repository} ended at once: {run.status.value}{error}"
        return (
            f"Started run {run.id} of {repository}{target}. It takes minutes: ask `run` for its "
            "state again and again."
        )

    async def run(self, _caller: Caller, arguments: RunArguments) -> str:
        run = await self._ports().runs.get(arguments.run)
        return NO_RUN.format(arguments.run) if run is None else _state(run)

    async def cancel(self, _caller: Caller, arguments: RunArguments) -> str:
        try:
            run = await usecases.cancel_run(self._ports(), arguments.run)
        except RunNotFound:
            return NO_RUN.format(arguments.run)
        except RunNotCancellable as error:
            return f"Run {arguments.run} has already ended: {error.status.value}."
        started = await self._started_in_its_place(run)
        return f"Run {run.id} is cancelled.{started}"

    async def _started_in_its_place(self, cancelled: Run) -> str:
        """What follows a cancel when a request made through the engine's API waited behind the
        run (`cancel_run` starts it): the run that started, else nothing."""
        active = await self._ports().runs.active()
        other = next(
            (
                r
                for r in active
                if r.repository_id == cancelled.repository_id and r.id != cancelled.id
            ),
            None,
        )
        if other is None:
            return ""
        return (
            f" Run {other.id} started in its place, for a request that waited for it: ask `run` "
            "for its state."
        )

    async def model(self, _caller: Caller, arguments: ModelArguments) -> str:
        pinned = await pin_model(self._ports(), arguments.repository)
        if isinstance(pinned, str):
            return pinned
        model = pinned.view
        everything = [*model.documents, *model.texts]
        paths = [file.path for file in everything]
        files = "\n".join(f"- {path}" for path in paths)
        hint = "The answer is cut here: ask for the rest one file at a time with `file=`."
        if arguments.file is not None:
            found = [f.text for f in everything if f.path == arguments.file]
            if not found:
                said = f"The model has no file {arguments.file}. Its files:"
                return f"{_version(model)}\n{said}\n{files}"
            return self._lines(model, arguments.file, found[0], arguments.first, arguments.last)
        unassigned = (
            [f"Code no part holds: {', '.join(model.unassigned)}"] if model.unassigned else []
        )
        texts = [f"== {f.path} ==\n{f.text}" for f in everything]
        head = [_version(model), *unassigned, f"Files ({len(paths)}):", files]
        return self._cut("\n".join([*head, "", *texts]), hint)

    async def views(self, _caller: Caller, arguments: RepositoryArguments) -> str:
        ports = self._ports()
        pinned = await pin_model(ports, arguments.repository)
        if isinstance(pinned, str):
            return pinned
        names = (
            await usecases.model_views(
                ports,
                arguments.repository,
                published=pinned.published,
                documents=pinned.published.documents,
            )
            or ()
        )
        listed_names = "\n".join(f"- {name}" for name in names) or "none"
        return f"{_version(pinned.view)}\nViews ({len(names)}):\n{listed_names}"

    async def view(self, _caller: Caller, arguments: ViewArguments) -> str:
        ports = self._ports()
        pinned = await pin_model(ports, arguments.repository)
        if isinstance(pinned, str):
            return pinned
        try:
            rendered = await usecases.model_view(
                ports,
                arguments.repository,
                arguments.name,
                published=pinned.published,
                documents=pinned.published.documents,
            )
        except ViewNotRendered:
            names = (
                await usecases.model_views(
                    ports,
                    arguments.repository,
                    published=pinned.published,
                    documents=pinned.published.documents,
                )
                or ()
            )
            listed_names = "\n".join(f"- {name}" for name in names)
            return (
                f"{_version(pinned.view)}\nThe model has no view {arguments.name}. "
                f"Its views:\n{listed_names}"
            )
        hint = "The answer is cut here: ask for a smaller view with `name=` (`views` lists them)."
        return self._cut(
            f"{_version(pinned.view)}\n{_view(rendered.view, rendered.realizations)}", hint
        )

    async def findings(self, _caller: Caller, arguments: RepositoryArguments) -> str:
        ports = self._ports()
        pinned = await pin_model(ports, arguments.repository)
        if isinstance(pinned, str):
            return pinned
        repo = await ports.repositories.get(arguments.repository)
        assert repo is not None
        frozen = await ports.runfiles.frozen(arguments.repository, pinned.published.version.run_id)
        report, _ = await compute_findings_report(
            ports, Path(repo.path), pinned.published, pinned.facts, frozen
        )
        lines = _render_computed_findings_lines(report)
        notice = _findings_notice(report)
        head = [_version(pinned.view), notice] if notice is not None else [_version(pinned.view)]
        return self._cut_by_list(head, _lists(lines))

    async def touches(self, _caller: Caller, arguments: TouchesArguments) -> str:
        ports = self._ports()
        pinned = await pin_model(ports, arguments.repository)
        if isinstance(pinned, str):
            return pinned
        model = pinned.view
        facts = pinned.facts
        if not arguments.include_callers and not arguments.symbols:
            found = touches(model.documents, facts, arguments.paths)
            return self._cut(
                "\n".join([_version(model), *(_touched(one) for one in found)]),
                "The answer is cut here: ask again with fewer `paths=`.",
            )

        frozen = await ports.runfiles.frozen(arguments.repository, pinned.published.version.run_id)
        frozen_graph = await frozen_loaded_graph(ports, frozen) if frozen is not None else None
        direct_paths = (
            arguments.paths
            if arguments.paths
            else _paths_from_symbols(arguments.symbols, frozen_graph)
        )
        report = touches_with_callers(
            model.documents,
            facts,
            direct_paths,
            symbols=arguments.symbols,
            graph=frozen_graph,
            depth=arguments.depth,
            include_callers=arguments.include_callers,
        )
        return self._cut(
            _render_touches_report(model, report, depth=arguments.depth),
            "The answer is cut here: ask again with fewer `paths=` or `symbols=`.",
        )

    def _lines(
        self, model: ModelView, path: str, text: str, first: int | None, last: int | None
    ) -> str:
        """The numbered lines `first` to `last` of one file (as the work tools' `read` shows
        them), as many as the limit allows; a part that stops short names the file's lines and
        the `first` that asks for the next part."""
        lines = text.splitlines()
        total = len(lines)
        head = _version(model)
        if not total:
            return f"{head}\n{path} is empty."
        start, end = max(first or 1, 1), min(last or total, total)
        if start > total:
            return f"{head}\n{path} has {total} lines: there is no line {start}."
        if end < start:
            return f"{head}\n{path} has {total} lines: `last` is before `first`."
        shown: list[str] = []
        size = len(head)
        for number in range(start, end + 1):
            row = f"{number}\t{lines[number - 1]}"
            if shown and size + len(row) + 1 > self._limit:
                break
            shown.append(row[: self._limit])
            size += len(row) + 1
            if len(row) > self._limit:  # one line over the limit cannot be read further
                shown.append(
                    f"(line {number} is {len(lines[number - 1])} characters long and was cut here.)"
                )
        stopped = start + len(shown) - 1
        body = [head, *shown]
        if stopped < end:
            body.append(
                f"{path} has {total} lines; this shows lines {start} to {stopped}: ask for the "
                f"next part with `file=` and `first={stopped + 1}`."
            )
        return "\n".join(body)

    def _cut_by_list(self, head: Sequence[str], lists: Sequence[Sequence[str]]) -> str:
        """`head`, then each list whole while the limit allows, else with the entries that fit and
        a line saying how many were left out: every list keeps its title, and the head (which
        says what is not told) is never cut."""
        size = sum(len(line) + 1 for line in head)
        out = list(head)
        for title, *entries in lists:
            out.append(title)
            size += len(title) + 1
            kept = 0
            for entry in entries:
                if size + len(entry) + 1 > self._limit:
                    break
                out.append(entry)
                size += len(entry) + 1
                kept += 1
            if kept < len(entries):
                out.append(f"{len(entries) - kept} entries left out: the answer is over its limit.")
        return "\n".join(out)

    def _cut(self, text: str, hint: str) -> str:
        if len(text) <= self._limit:
            return text
        kept = text[: self._limit].rsplit("\n", 1)[0]
        return f"{kept}\n{hint}"


def _findings_notice(report: ModelFindingsReport) -> str | None:
    uncomputed = [(key, label, report.status(key)) for key, label in FINDING_LABELS]
    missing = [(key, label, st) for key, label, st in uncomputed if st != "computed"]
    if not missing:
        return None
    if len(missing) == len(FINDING_LABELS) and all(st == "unavailable" for _, _, st in missing):
        return _NOT_TOLD
    parts = [f"{label} ({st})" for _, label, st in missing]
    return f"These are not told here, since their inputs could not be verified: {'; '.join(parts)}."


def _render_computed_findings_lines(report: ModelFindingsReport) -> list[str]:
    rendered = render_findings(report.findings).splitlines()
    if report.status("unreached") != "computed":
        return [line for line in rendered if not line.startswith("Parts no test file reaches")]
    return rendered


def _paths_from_symbols(symbols: Sequence[str], graph: LoadedGraph | None) -> list[str]:
    paths: list[str] = []
    seen: set[str] = set()
    if graph is not None:
        for start in symbols:
            for node_id in trace_queries.resolve_call_starts(graph, start):
                details = graph.node(node_id)
                if details is not None and details.node.file and details.node.file not in seen:
                    seen.add(details.node.file)
                    paths.append(details.node.file)
    for start in symbols:
        if "#" in start:
            path = start.split("#", 1)[0]
            if path and path not in seen:
                seen.add(path)
                paths.append(path)
    return paths


def _render_touches_report(model: ModelView, report: TouchesReport, *, depth: int) -> str:
    lines = [_version(model), "Direct:"]
    if report.direct:
        lines.extend(_touched(one) for one in report.direct)
    else:
        lines.append("- none.")
    lines.append(f"Transitive callers (depth <= {depth}):")
    if report.callers_status == "not_requested":
        lines.append("- not requested (pass include_callers=true).")
    elif report.callers_status == "unavailable":
        lines.append("- unavailable (no frozen code graph for this model run).")
    elif not report.transitive_callers:
        lines.append("- none.")
    else:
        for caller in report.transitive_callers:
            target = f"{caller.file}#{caller.label}" if caller.file else caller.label
            location = caller.witness.source_location or "none"
            confidence = caller.witness.confidence or "unknown"
            elements = (
                "; ".join(_touched(el) for el in caller.elements)
                if caller.elements
                else "no realizing element"
            )
            lines.append(
                f"- {target} (depth {caller.depth}, witness: {caller.witness.relation} "
                f"[{caller.witness.direction}], confidence: {confidence}, location: {location}); "
                f"{elements}"
            )
    return "\n".join(lines)


def _lists(lines: Sequence[str]) -> list[list[str]]:
    """The lines of the rendered findings as lists: a title, then its `- ` entries."""
    lists: list[list[str]] = []
    for line in lines:
        if line.startswith("- ") and lists:
            lists[-1].append(line)
        else:
            lists.append([line])
    return lists


def _version(model: ModelView) -> str:
    version = model.version
    standing = (
        "It is older than the code: the code has changed since."
        if model.stale
        else "It matches the code as indexed now."
    )
    return (
        f"Model version {version.id[:12]} (the {version.pass_name} pass of run {version.run_id}), "
        f"published {version.published_at:%Y-%m-%d %H:%M} UTC. {standing}"
    )


def _index(status: str, failure: IndexFailure | None) -> str:
    return f"{status}, failed: {failure.type}" if failure is not None else status


def _running(run: Run) -> str:
    target = (
        f" (until {run.request.until})"
        if run.request.until != "views" or not run.request.include_views
        else ""
    )
    return (
        f"A derivation of {run.repository_id} is running: run {run.id}, "
        f"{run.status.value}{target}. MAGE starts no second one: ask `run` for its state."
    )


def _state(run: Run) -> str:
    lines = [f"Run {run.id} of {run.repository_id}: {run.status.value}."]
    for step in run.steps:
        progress = f" ({step.done} of {step.total})" if step.done is not None and step.total else ""
        error = f", {step.error.type}: {step.error.detail}" if step.error is not None else ""
        lines.append(f"{step.name}: {step.status.value}{progress}{error}")
    if run.error is not None:
        lines.append(f"Error {run.error.type}: {run.error.detail}")
    return "\n".join(lines)


def _view(view: RenderedView, realizations: dict[str, tuple[str, ...]]) -> str:
    named = {node.id: node.qualified_name or node.name for node in view.nodes}
    lines = [f"View {view.name} ({view.kind})."]
    if view.nodes:
        lines.append(f"Nodes ({len(view.nodes)}):")
    for node in view.nodes:
        line = f"- {named[node.id]} [{node.kind}{f': {node.type}' if node.type else ''}]"
        if node.owner is not None:
            line += f" in {named.get(node.owner, node.owner)}"
        if node.ports:
            line += f"; ports: {', '.join(port.name for port in node.ports)}"
        patterns = realizations.get(node.qualified_name or "", ())
        if patterns:
            line += f"; realized by: {', '.join(patterns)}"
        lines.append(line)
    if view.edges:
        lines.append(f"Edges ({len(view.edges)}):")
    for edge in view.edges:
        label = f" {edge.label}" if edge.label else ""
        lines.append(
            f"- {named.get(edge.source, edge.source)} -{edge.kind}{label}-> "
            f"{named.get(edge.target, edge.target)}"
        )
    if view.columns:
        lines.append(" | ".join(view.columns))
    lines += [" | ".join(row) for row in view.rows]
    lines += [f"Notice: {notice}" for notice in view.notices]
    return "\n".join(lines)


def _touched(one: Touched) -> str:
    if one.element is None:
        return f"{one.path}: no element of the model realizes it."
    return (
        f"{one.path}: {one.element}; requirements: {_listed(one.requirements)}; "
        f"cases: {_listed(one.cases)}; specifications: {_listed(one.specifications)}"
    )


def _listed(names: Sequence[str]) -> str:
    return ", ".join(names) or "none"


def plain_model_tools(
    ports: Callable[[], AppPorts], *, limit: int = ANSWER_LIMIT
) -> tuple[Tool, ...]:
    """Build the 9 plain-text model tools for the user's coding agent."""
    tools = _PlainModelTools(ports, limit)
    return (
        make_model_tool(
            "repositories",
            NoArguments,
            "The repositories MAGE knows, each with its index and its published model.",
            tools.repositories,
        ),
        make_model_tool(
            "derive",
            DeriveArguments,
            "Start the work that writes or refreshes a model of a repository (optionally setting "
            "`scope` as 'full' or 'drifted', `parts`, `until`, `include_views`, `no_resume`, "
            "`no_cache`). Answers at once with the run's id (or reports no drift when "
            "`scope='drifted'` has nothing to refresh); ask `run` for its state. While one runs "
            "for the repository, it answers that run and starts no second.",
            tools.derive,
        ),
        make_model_tool(
            "run",
            RunArguments,
            "A run's state, pass by pass, and its error if it has one.",
            tools.run,
        ),
        make_model_tool("cancel", RunArguments, "Cancel a run that has not ended.", tools.cancel),
        make_model_tool(
            "model",
            ModelArguments,
            "A repository's published model: its files and their text, or with `file` one "
            "file's numbered lines, all or `first` to `last` (a long file is read in parts). "
            "Starts with the model's version and whether it is older than the code.",
            tools.model,
        ),
        make_model_tool(
            "views",
            RepositoryArguments,
            "The names of the views of a repository's published model.",
            tools.views,
        ),
        make_model_tool(
            "view",
            ViewArguments,
            "One view of the published model as data: its nodes, with the code each is "
            "realized by, its edges and its rows.",
            tools.view,
        ),
        make_model_tool(
            "findings",
            RepositoryArguments,
            "What the published model states as unmet, unverified or open, with the verdicts of "
            "its specifications and graph-backed reach/tie checks. The answer names, right after "
            "the model's version, any lists it cannot compute and why; a list over the answer's "
            "limit says how many entries it left out.",
            tools.findings,
        ),
        make_model_tool(
            "touches",
            TouchesArguments,
            "For repository files or symbols, the model elements that realize each, with the "
            "requirements they satisfy, the cases that verify those, the specifications attached, "
            "and optional reverse callers from the frozen code graph. A lookup over the model: "
            "it judges nothing.",
            tools.touches,
        ),
    )
