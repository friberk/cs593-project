"""The toy's frozen graph and the real specification checker, as the runner reads, writes and
checks the specifications: what the replay of the toy's script
(`packages/infra/tests/integration/test_toy_derivation.py`) and the acceptance tests of the
specifications share. Test support, like the rest of this package."""

from __future__ import annotations

import asyncio
import hashlib
import json
import posixpath
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Protocol

from mage_core.index.graph import CodeGraph
from mage_core.runfiles import FrozenIndex
from mage_core.specs import SpecConfig, SpecFile, SpecInvalid, SpecProblem, SpecReading, SpecRun
from mage_core.sysml import ModelFacts, SysmlDocument
from mage_indexing.graphify_adapter import is_test_path, read_graph
from mage_modeling.cases import cited_files, reach_groups, reach_needed
from mage_modeling.crossings import PartCrossings
from mage_modeling.derivation.part_graph import (
    part_crossings,
    part_pairs,
    part_separations,
    part_ways_of,
    reach_of_tests,
)
from mage_modeling.derivation.spec_readings import given_to_checker
from mage_modeling.owed_ways import PartWays
from mage_modeling.patterns import PatternError, matched
from mage_modeling.recipe import GenerateInput, PartRef
from mage_modeling.specs import PartSpec, SpecInputs
from mage_modeling.specs.checked import (
    deadline_s,
    merged_reading,
    part_tags,
    spec_parts,
)
from mage_modeling.specs.configs import configs
from mage_modeling.specs.layout import own_files, spec_folder
from mage_modeling.specs.settle import Check, settle
from mage_modeling.stages import RECIPE, STAGES
from mage_modeling.ties import PartPairs, Separations

from mage_infra.fs.reading import FsFileReader
from mage_infra.index.store import FsIndexStore
from mage_infra.runfiles.fs import FsRunFiles
from mage_infra.specs import LocatedSpecChecker, default_jar
from mage_infra.testing.toy_repo import ToyIndex

REPOSITORY = Path(__file__).resolve().parents[5]


class SpecDraft(Protocol):
    """What `Specs` needs of a model being built: its files by path, and the specification files
    among them."""

    files: dict[str, str]

    def spec_files(self) -> list[SpecFile]: ...


@dataclass(frozen=True)
class Graph:
    """The toy's frozen graph as the runner reads it: its code files and the real run files'
    relations between groups of them, and the repository whose kept files a requirement cites."""

    frozen: FrozenIndex
    files: FsRunFiles
    repository: Path
    work: Path

    @classmethod
    def of(cls, toy: ToyIndex, folder: Path) -> Graph:
        graphed = {node.file for node in read_graph(toy.graph_file).nodes}
        code = toy.kept & graphed
        frozen = FrozenIndex(
            version_label="toy",
            kept=toy.kept,
            code=code,
            graph_file=toy.graph_file,
            report_file=toy.report_file,
            manifest={},
            tests=frozenset(path for path in code if is_test_path(path)),
            digests=dict(toy.digests),
        )
        work = folder / "checker"
        work.mkdir(parents=True, exist_ok=True)

        async def repo_dir(_repository_id: str) -> Path:
            return toy.repository

        return cls(
            frozen,
            FsRunFiles(folder, FsIndexStore(repo_dir), repo_dir=repo_dir),
            toy.repository,
            work,
        )

    async def case_inputs(
        self, facts: ModelFacts, documents: list[SysmlDocument], held: frozenset[str]
    ) -> tuple[dict[str, dict[str, int]] | None, dict[str, str]]:
        """As the runner reads them for the checks: the reach of the test files, once a case or
        the duty asks for it (`reach_of_tests`, its one builder), and the text of each kept file
        a requirement cites, through the real file reader."""
        test_reach = None
        if reach_needed(facts, held):
            model_files = frozenset(document.path for document in documents)
            groups = reach_groups(facts, model_files, self.frozen.code, self.frozen.tests)
            test_reach = await reach_of_tests(self.files, self.frozen, groups)
        reader = FsFileReader()
        texts = {
            path: await reader.read_text(str(self.repository), path)
            for path in sorted(cited_files(facts, self.frozen.kept))
        }
        return test_reach, texts

    async def ways(
        self, facts: ModelFacts, held: frozenset[str], *, only: str | None
    ) -> tuple[PartWays, ...] | None:
        """As the runner gives them to the checks: `part_ways_of`, its one builder, the code read
        from the toy's repository through the real file reader."""
        return await part_ways_of(
            self.files, FsFileReader(), facts, self.frozen, held, str(self.repository), only=only
        )

    async def pairs(
        self, facts: ModelFacts, documents: list[SysmlDocument], *, only: str | None
    ) -> tuple[PartPairs, ...]:
        """As the runner gives them to the checks: `part_pairs`, its one builder."""
        return await part_pairs(
            self.files,
            facts,
            frozenset(document.path for document in documents),
            self.frozen,
            only=only,
        )

    async def crossings(
        self, facts: ModelFacts, documents: list[SysmlDocument], *, only: str | None
    ) -> tuple[PartCrossings, ...]:
        """As the runner gives them to the checks: `part_crossings`, its one builder."""
        return await part_crossings(
            self.files,
            facts,
            frozenset(document.path for document in documents),
            self.frozen,
            only=only,
        )

    async def separations(
        self, facts: ModelFacts, documents: list[SysmlDocument], *, only: str | None
    ) -> tuple[Separations, ...]:
        """As the runner gives them to the checks: `part_separations`, its one builder."""
        return await part_separations(
            self.files,
            facts,
            frozenset(document.path for document in documents),
            self.frozen,
            only=only,
        )


# --- the specifications, as the runner reads, writes and checks them ----------------------------

type Generator = Callable[[GenerateInput], tuple[SpecFile, ...]]

GENERATE_PASSES = 6
"""How many times at most a turn's generator is called over one set of files, each call reading
what the one before wrote, as the runner calls it: it stops at the first call that changes
nothing."""

_READ: dict[str, SpecReading | tuple[SpecProblem, ...]] = {}
_RUN: dict[str, SpecRun] = {}
"""What the real checker read and ran, by what it was given: kept across this module's replays,
so that the same files are read and run once, as the runner keeps them."""


def java() -> Path:
    """The Java the real checker runs, as an absolute path (a mise shim fails outside the
    repository): `mise install` gives it once; the jar ships with `mage_infra`."""
    found = subprocess.run(
        ["mise", "which", "java"], cwd=REPOSITORY, capture_output=True, text=True, check=False
    )
    if found.returncode != 0 or not default_jar().is_file():
        raise AssertionError("Java for the TLA+ tools is missing: run `mise install` once")
    return Path(found.stdout.strip())


def _digest(*parts: str | Sequence[SpecFile]) -> str:
    shown = [
        part if isinstance(part, str) else [[file.path, file.text] for file in part]
        for part in parts
    ]
    return hashlib.sha256(json.dumps(shown).encode()).hexdigest()


def turn_part(definition: str, facts: ModelFacts) -> PartRef:
    """The part whose turn writes `definition`'s specification: the part of its model file."""
    (document,) = {e.document for e in facts.elements if e.qualified_name == definition}
    path = document.removesuffix(".sysml")
    return PartRef(path=path, file=document, is_root="/" not in path)


def realized(facts: ModelFacts, definition: str, files: frozenset[str]) -> frozenset[str]:
    """The files the realization patterns of `definition` match."""
    found = frozenset[str]()
    for element in facts.elements:
        if element.qualified_name == definition:
            for pattern in element.realizations:
                try:
                    found |= matched(pattern, files)
                except PatternError:
                    continue
    return found


def generator_of(pass_name: str) -> Generator | None:
    """What writes the specifications' generated files by the pass: the last turn that generates,
    of the stages of the passes up to it, its own included, as the runner's `_generator`."""
    found: Generator | None = None
    for one in RECIPE.passes:
        for name in one.stages:
            for turn in (STAGES[name].before, STAGES[name].after):
                if turn is not None and turn.generates is not None:
                    found = turn.generates
        if one.name == pass_name:
            return found
    raise AssertionError(f"no pass {pass_name} in the recipe")


@dataclass(frozen=True)
class Specs:
    """The real checker (found as the engine finds it), and the replay's use of it: the files
    code writes for a turn (`complete`), and what the exact checks are given of the
    specifications (`inputs`), as the runner builds them."""

    checker: LocatedSpecChecker
    graph: Graph

    @classmethod
    def of(cls, graph: Graph) -> Specs:
        return cls(LocatedSpecChecker(graph.work, java=java()), graph)

    async def read(
        self, given: Sequence[SpecFile], module: str
    ) -> SpecReading | tuple[SpecProblem, ...]:
        key = _digest("read", module, given)
        if key not in _READ:
            try:
                _READ[key] = await self.checker.read(given, module)
            except SpecInvalid as invalid:
                _READ[key] = invalid.problems
        return _READ[key]

    async def run(
        self, given: Sequence[SpecFile], module: str, config: SpecConfig, deadline: float
    ) -> SpecRun:
        key = _digest("check", module, given, config.name, config.text, str(deadline))
        if key not in _RUN:
            _RUN[key] = await self.checker.check(given, module, config, deadline_s=deadline)
        return _RUN[key]

    async def chain(
        self, given: Sequence[SpecFile], module: str
    ) -> tuple[dict[str, SpecReading], tuple[SpecProblem, ...]]:
        """What the checker reads of `module` and of each module it extends, and on, that
        `given` holds; or none and the problems it refused one with."""
        names = {PurePosixPath(f.path).stem for f in given}
        found: dict[str, SpecReading] = {}
        todo = [module]
        while todo:
            current = todo.pop(0)
            if current in found or current not in names:
                continue
            reading = await self.read(given, current)
            if not isinstance(reading, SpecReading):
                return {}, reading
            found[current] = reading
            todo.extend(reading.extends)
        return found, ()

    async def readings(
        self, files: Sequence[SpecFile], facts: ModelFacts
    ) -> dict[str, SpecReading]:
        """What the checker read of every module of every part with a specification."""
        found: dict[str, SpecReading] = {}
        modules = [file for file in files if file.path.endswith(".tla")]
        for _, module, fill in spec_parts(files, facts):
            chain, _ = await self.chain(given_to_checker(module, fill, modules), module)
            found.update(chain)
        return found

    async def complete(
        self, draft: SpecDraft, part: PartRef, facts: ModelFacts, generator: Generator
    ) -> None:
        """Writes into `draft` what `generator` writes for the turn of `part`, called again over
        what it wrote and what the checker then read until a call changes nothing: as the runner
        writes a turn's generated files before its round and after it."""
        for _ in range(GENERATE_PASSES):
            files = draft.spec_files()
            made = generator(
                GenerateInput(part, facts, tuple(files), await self.readings(files, facts))
            )
            changed = [f for f in made if draft.files.get(f.path) != f.text]
            draft.files.update((f.path, f.text) for f in changed)
            if not changed:
                return
        raise AssertionError(f"{part.path}: the generated files never settle")

    async def inputs(
        self,
        draft: SpecDraft,
        facts: ModelFacts,
        *,
        only: str | None,
        generator: Generator | None,
    ) -> SpecInputs | None:
        """What the exact checks hold of the draft's specifications: each part with a Fill (only
        those the turn of the part whose definition is `only` writes, when given), its chain of
        modules read and merged, its runs under the cfgs code writes for it, the frozen graph,
        the text of each kept file its tags cite, what `generator` writes for each generated
        path (what the turn of each checked part writes), and the test files' reach counted
        against every part that has a specification. With no part that has one, empty when there
        is a `generator` (a pass that specifies has run, or runs now), else None, as the
        runner's."""
        files = draft.spec_files()
        found = spec_parts(files, facts)
        modules = [file for file in files if file.path.endswith(".tla")]
        if not found:
            return None if generator is None else SpecInputs((), CodeGraph((), ()), {}, {})
        within = None if only is None else spec_folder(turn_part(only, facts).file)
        checked = [one for one in found if within is None or posixpath.dirname(one[2]) == within]
        readings = await self.readings(files, facts)
        generated: dict[str, str] = {}
        if generator is not None:
            for part in {turn_part(definition, facts) for definition, _, _ in checked}:
                made = generator(GenerateInput(part, facts, tuple(files), readings))
                generated.update((f.path, f.text) for f in made if not f.path.endswith("Fill.tla"))
        specs: list[PartSpec] = []
        for definition, module, fill in checked:
            given = given_to_checker(module, fill, modules)
            chain, problems = await self.chain(given, module)
            reading = merged_reading(module, chain) if module in chain else None
            spec = PartSpec(
                definition, module, own_files(module, fill, files), reading, problems, ()
            )
            if reading is not None:
                # every cfg at once, as the runner checks them, in the cfgs' order, each with
                # its deadline of the `full` profile, a violated one run again until every
                # property is settled (`settle`, ADR 0059)
                cfgs = configs(module, reading, part_tags(spec))
                given_s = {c.name: deadline_s(spec, c.name) for c in cfgs}

                def check(given: Sequence[SpecFile] = given, module: str = module) -> Check:
                    async def one(config: SpecConfig, seconds: float) -> SpecRun:
                        return await self.run(given, module, config, seconds)

                    return one

                sequences = await asyncio.gather(
                    *(settle(check(), c, given_s[c.name]) for c in cfgs)
                )
                spec = replace(
                    spec,
                    runs=tuple(runs[0] for runs in sequences),
                    again={runs[0].config: runs[1:] for runs in sequences if len(runs) > 1},
                    deadlines=given_s,
                )
            specs.append(spec)
        frozen = self.graph.frozen
        cited: set[str] = set()
        for spec in specs:
            tags = part_tags(spec)
            cited.update(tie.path for ties in tags.code.values() for tie in ties)
            cited.update(outcome.path for outcome in tags.tests)
        reader = FsFileReader()
        texts = {
            path: await reader.read_text(str(self.graph.repository), path)
            for path in sorted(cited & frozen.kept)
        }
        groups = {
            definition: realized(facts, definition, frozen.code - frozen.tests)
            for definition, _, _ in found
        }
        return SpecInputs(
            tuple(specs),
            await self.graph.files.code_graph(frozen),
            texts,
            generated,
            await reach_of_tests(self.graph.files, frozen, groups),
        )
