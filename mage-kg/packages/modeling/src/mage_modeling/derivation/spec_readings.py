"""The specifications as the checker reads and runs them: what code writes of a turn's
specification files, the readings and runs of the checker, kept by the files they were
made from, and the specifications the checks are given.
"""

import asyncio
import hashlib
import json
import posixpath
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Literal

from mage_core.cache import LruCache
from mage_core.index.excerpt import FileReader
from mage_core.index.graph import CodeGraph
from mage_core.runfiles import FrozenIndex, RunFiles
from mage_core.specs import (
    SpecChecker,
    SpecConfig,
    SpecFile,
    SpecInvalid,
    SpecLogContext,
    SpecProblem,
    SpecReading,
    SpecRun,
)
from mage_core.sysml import ModelFacts

from mage_modeling.derivation.model_files import realized
from mage_modeling.derivation.names import part_ref
from mage_modeling.derivation.part_graph import reach_of_tests
from mage_modeling.derivation.plan import Generator
from mage_modeling.derivation.reads import cited_texts
from mage_modeling.recipe import GenerateInput, PartRef
from mage_modeling.specs import PartSpec, SpecInputs
from mage_modeling.specs.checked import (
    CheckDeadlines,
    deadline_s,
    is_composition,
    merged_reading,
    part_tags,
    spec_parts,
)
from mage_modeling.specs.configs import configs
from mage_modeling.specs.layout import own_files
from mage_modeling.specs.settle import settle
from mage_modeling.specs.verdicts import stops_the_others

SPEC_CACHE_SIZE = 512
"""How many readings, and how many runs, of the checker the runner keeps, the least recently used
dropped first: a turn's tool, its gate and its evidence then share one run of the same files."""

GENERATE_PASSES = 6
"""How many times at most the runner calls a turn's generator over one set of files: the stub and
the modules first, then what the readings of those allow (a composition, the configurations),
each call reading what the one before wrote. It stops at the first call that changes nothing."""


@dataclass(frozen=True)
class Completed:
    """A turn's specification files as code writes them: what `Turn.generates` gives, called
    again over what it wrote and what the checker then read, until it changes nothing."""

    files: tuple[SpecFile, ...]
    """Every specification file of the checkout, the generated ones as code writes them."""
    generated: Mapping[str, str]
    """The text of each generated file, the agent's stub and Fill left out."""
    written: tuple[SpecFile, ...]
    """The files whose text differs from what the checkout held: what code writes."""


class SpecChecks:
    """The checker's readings and runs of the specifications, each kept by the files it was made
    from (the least recently used dropped first, past `SPEC_CACHE_SIZE`), so that the same files
    are read and checked once whoever asks: one for a derivation, shared by both its flows."""

    def __init__(
        self, specs: SpecChecker, files: RunFiles, reader: FileReader, deadlines: CheckDeadlines
    ) -> None:
        self._specs = specs
        self._files = files
        self._reader = reader
        self._deadlines = deadlines
        self._readings: LruCache[str, SpecReading | tuple[SpecProblem, ...]] = LruCache(
            SPEC_CACHE_SIZE
        )
        self._runs: LruCache[str, SpecRun] = LruCache(SPEC_CACHE_SIZE)

    async def complete(
        self,
        generator: Generator,
        part: PartRef,
        facts: ModelFacts,
        files: Sequence[SpecFile],
        *,
        within: str | None,
        run: bool,
    ) -> Completed:
        """`files` with what `generator` writes for the turn at `part` put into them, in memory.
        It is given every specification file and what the checker read of the modules of the
        part and of what lies under it, and is called again over what it wrote until a call
        changes nothing (or `GENERATE_PASSES` calls were made): a composition and the
        configurations come only once the modules they follow have been read. With `run` false
        only the readings kept are used, as in the evidence."""
        current = {file.path: file for file in files}
        generated: dict[str, str] = {}
        for _ in range(GENERATE_PASSES):
            given = tuple(sorted(current.values(), key=lambda file: file.path))
            _, readings, _ = await self.read_chains(
                given, spec_parts(given, facts), within, run=run
            )
            made = generator(GenerateInput(part, facts, given, readings))
            generated = {file.path: file.text for file in made}
            changed = [file for file in made if current.get(file.path) != file]
            for file in changed:
                current[file.path] = file
            if not changed:
                break
        held = {file.path: file for file in files}
        written = tuple(file for path, file in sorted(current.items()) if held.get(path) != file)
        return Completed(tuple(current[path] for path in sorted(current)), generated, written)

    async def spec_inputs(
        self,
        files: Sequence[SpecFile],
        facts: ModelFacts | None,
        frozen: FrozenIndex,
        folder: str,
        *,
        generator: Generator | None,
        within: str | None,
        own_part: PartRef | None = None,
        run: bool = True,
        early: bool = False,
        tlc: bool | Literal["none"] = True,
        cached_tlc: bool = True,
        run_id: str | None = None,
        run_dir: Path | None = None,
        piece_slug: str | None = None,
    ) -> SpecInputs | None:
        """What the exact checks hold of the specifications among `files` (a checkout's or the
        draft's `.tla` and `.cfg` files): each part with a Fill (only the part whose definition is
        `only`, when given), with what the checker read of its whole chain of modules (or the
        problems it refused it with), its runs under the configurations code writes for it, the
        frozen graph, the text of each kept file its tags cite (read from the repository's
        `folder`), what `generator` would write for each generated path, and the test files'
        reach counted against every part that has a specification. With no part that has one,
        empty when there is a `generator` (a pass that specifies has run, or runs now), else
        None; None without the model's facts. In both, nothing is read or run.

        Every reading and run is kept by the files it was made from, so the same files are read
        and checked once whoever asks. With `run` false (the evidence) the checker is never
        called: a part has the reading and the runs kept for its files, or none. With `tlc`
        false (the checks after a write) the modules are read and never run: a part has the runs
        kept for its files when `cached_tlc` is true, or none when `cached_tlc` is false or
        `tlc == "none"`."""
        if facts is None:
            return None
        completed: Completed | None = None
        if generator is not None and own_part is not None:
            completed = await self.complete(
                generator, own_part, facts, files, within=within, run=run
            )
            files = completed.files  # the checks see the files as code will have written them
        found = spec_parts(files, facts)
        if not found:
            # from the first pass that specifies on, given and empty: no part has a Fill; before
            # it, none is given, so the rules over specifications do not run (rulings R34)
            return None if generator is None else SpecInputs((), CodeGraph((), ()), {}, {})
        modules = [file for file in files if file.path.endswith(".tla")]
        checked, readings, read = await self.read_chains(files, found, within, run=run)
        generated: dict[str, str] = {} if completed is None else dict(completed.generated)
        specs: list[PartSpec] = []
        if run and generator is not None:
            # the turn of each folder with a Fill writes what lies in it (a piece modelled in
            # place has its part's folder), as it does in its own round: the turn's own folder is
            # what `_complete` gave, and every other part the checks hold (all of them, at the
            # root and in the final checks) has the text its own turn would write
            own_folder = None if own_part is None else own_part.path
            others = {posixpath.dirname(fill) for _, _, fill in checked} - {own_folder}
            for folder_path in sorted(others):
                ref = part_ref(folder_path, is_root="/" not in folder_path)
                made = generator(GenerateInput(ref, facts, tuple(files), readings))
                generated.update((f.path, f.text) for f in made)
        for part, module, fill in checked:
            reading, problems = read[fill]
            specs.append(
                PartSpec(part, module, own_files(module, fill, files), reading, problems, ())
            )
        run_tlc = run and tlc is True
        use_run_cache = cached_tlc and tlc != "none"
        # every cfg of every part at once: the checker bounds how many run together, and each
        # part's runs keep its cfgs' order whichever ends first
        specs = list(
            await asyncio.gather(
                *(
                    self._part_runs(
                        spec,
                        given_to_checker(spec.module, fill, modules),
                        run=run_tlc,
                        early=early,
                        use_run_cache=use_run_cache,
                        log_context=_part_log_context(
                            run_id, run_dir, piece_slug, within, spec.module
                        ),
                    )
                    for spec, (_, _, fill) in zip(specs, checked, strict=True)
                )
            )
        )
        if not run:
            return SpecInputs(tuple(specs), CodeGraph((), ()), {}, {})
        groups = {part: realized(facts, part, frozen.code - frozen.tests) for part, _, _ in found}
        return SpecInputs(
            tuple(specs),
            await self._files.code_graph(frozen),
            await cited_texts(self._reader, specs, frozen, folder),
            generated,
            await reach_of_tests(self._files, frozen, groups),
        )

    async def read_chains(
        self,
        files: Sequence[SpecFile],
        found: tuple[tuple[str, str, str], ...],
        within: str | None,
        *,
        run: bool,
    ) -> tuple[
        tuple[tuple[str, str, str], ...],
        dict[str, SpecReading],
        dict[str, tuple[SpecReading | None, tuple[SpecProblem, ...]]],
    ]:
        """The parts of `found` to check (those whose Fill lies in the folder `within`, when
        given: the parts its turn specifies, a piece modelled in place among them), what the
        checker read of each module of theirs and of what lies under their folders (`_spec_reading`
        along each `EXTENDS` chain), by module, and the merged reading of each module of `found`
        that was read, with the problems it was refused with, by its Fill's path: a part with
        pieces that performs has two modules, its own actions' (`<N>Own`) and its composition
        (`<N>`), and each is checked under the cfgs of its own reading (`mtk-r1u.60`)."""
        modules = [file for file in files if file.path.endswith(".tla")]
        checked = (
            found
            if within is None
            else tuple(one for one in found if posixpath.dirname(one[2]) == within)
        )
        folders = tuple(f"{posixpath.dirname(one[2])}/" for one in checked)
        readings: dict[str, SpecReading] = {}
        read: dict[str, tuple[SpecReading | None, tuple[SpecProblem, ...]]] = {}
        for part, module, fill in found:
            if not (part in {one[0] for one in checked} or fill.startswith(folders)):
                continue  # neither checked nor under a part that is: its reading is not needed
            given = given_to_checker(module, fill, modules)
            chain, problems = await self._spec_reading(given, module, run=run)
            readings.update(chain)
            merged = merged_reading(module, chain) if module in chain else None
            read[fill] = (merged, problems)
        return checked, readings, read

    async def _spec_reading(
        self, given: Sequence[SpecFile], module: str, *, run: bool
    ) -> tuple[dict[str, SpecReading], tuple[SpecProblem, ...]]:
        """What the checker reads of `module` and of each module it extends, and on, that
        `given` holds, by module; or none and the problems it refused one with. Without `run`,
        only what was kept: a module not read yet gives none."""
        names = {PurePosixPath(file.path).name for file in given}
        chain: dict[str, SpecReading] = {}
        todo = [module]
        while todo:
            current = todo.pop(0)
            if current in chain or f"{current}.tla" not in names:
                continue
            key = _digest("read", current, given)
            found = self._readings.get(key)
            if found is None:
                if not run:
                    return {}, ()
                try:
                    found = await self._specs.read(given, current)
                except SpecInvalid as invalid:
                    found = invalid.problems
                self._readings.put(key, found)
            if not isinstance(found, SpecReading):
                return {}, found
            chain[current] = found
            todo.extend(found.extends)
        return chain, ()

    async def _part_runs(
        self,
        spec: PartSpec,
        given: Sequence[SpecFile],
        *,
        run: bool,
        early: bool,
        use_run_cache: bool = True,
        log_context: SpecLogContext | None = None,
    ) -> PartSpec:
        """The part with its runs under each of its cfgs, checked at once, in the cfgs' order
        (`configs`); none for a part whose module was not read. A cfg whose run is violated runs
        again without what it broke, within its one deadline (`settle`, ADR 0059): `runs` keeps
        each cfg's first run and `again` the rest. With `early` (a turn's own checks, never its
        gate's), a base cfg that does not hold (`stops_the_others`) stops the others: their
        checks are cancelled, and they are `unchecked`."""
        if spec.reading is None:
            return spec
        cfgs = configs(spec.module, spec.reading, part_tags(spec))
        given_s = {c.name: deadline_s(spec, c.name, self._deadlines) for c in cfgs}
        spec = replace(spec, deadlines=given_s)
        checks = [
            asyncio.ensure_future(
                self._cfg_runs(
                    given,
                    spec.module,
                    c,
                    given_s[c.name],
                    run=run,
                    use_run_cache=use_run_cache,
                    log_context=log_context,
                )
            )
            for c in cfgs
        ]
        try:
            base = await checks[0]
            composition = is_composition(spec)
            if early and base and stops_the_others(base[0], composition=composition):
                return replace(spec, runs=(base[0],), unchecked=tuple(c.name for c in cfgs[1:]))
            found = [runs for runs in await asyncio.gather(*checks) if runs]
            return replace(
                spec,
                runs=tuple(runs[0] for runs in found),
                again={runs[0].config: runs[1:] for runs in found if len(runs) > 1},
            )
        finally:  # whatever ends this (a stop, an error, a cancellation), no check outlives it
            for check in checks:
                check.cancel()
            await asyncio.gather(*checks, return_exceptions=True)

    async def _cfg_runs(
        self,
        given: Sequence[SpecFile],
        module: str,
        config: SpecConfig,
        deadline: float,
        *,
        run: bool,
        use_run_cache: bool = True,
        log_context: SpecLogContext | None = None,
    ) -> tuple[SpecRun, ...]:
        """The runs of `module` under `config` until every property is settled (`settle`), each
        kept as `_spec_run` keeps it; without `run`, those kept, up to the first that is not."""
        got: list[SpecRun] = []

        async def check(cfg: SpecConfig, seconds: float) -> SpecRun:
            found = await self._spec_run(
                given,
                module,
                cfg,
                seconds,
                run=run,
                use_run_cache=use_run_cache,
                log_context=log_context,
            )
            if found is None:
                raise _NotKept
            got.append(found)
            return found

        try:
            return await settle(check, config, deadline)
        except _NotKept:
            return tuple(got)

    async def _spec_run(
        self,
        given: Sequence[SpecFile],
        module: str,
        config: SpecConfig,
        deadline: float,
        *,
        run: bool,
        use_run_cache: bool = True,
        log_context: SpecLogContext | None = None,
    ) -> SpecRun | None:
        """The checker's run of `module` under `config`, kept by the files and the configuration
        it was made from; without `run`, only one kept when `use_run_cache` is true, or None
        immediately without consulting `self._runs` when `use_run_cache` is false."""
        if not run and not use_run_cache:
            return None
        key = _digest("check", module, given, config.name, config.text, str(deadline))
        found = self._runs.get(key) if use_run_cache else None
        if found is None and run:
            found = await self._specs.check(
                given, module, config, deadline_s=deadline, log_context=log_context
            )
            self._runs.put(key, found)
        return found


def _part_log_context(
    run_id: str | None,
    run_dir: Path | None,
    piece_slug: str | None,
    within: str | None,
    module: str,
) -> SpecLogContext | None:
    if run_id is None:
        return None
    if piece_slug is None:
        slug = module
    elif within is not None and piece_slug.endswith(module):
        slug = piece_slug
    else:
        slug = f"{piece_slug}__{module}"
    return SpecLogContext(run_id=run_id, piece_slug=slug, run_dir=run_dir)


class _NotKept(Exception):
    """A run asked for without `run` that none was kept for: the sequence stops there."""


def given_to_checker(module: str, fill: str, modules: Sequence[SpecFile]) -> tuple[SpecFile, ...]:
    """The modules a check of `module` is given, the one function the runner and the toy's replay
    both call: `modules` are every `.tla` file of the checkout, `fill` the part's Fill path; it
    gives the part's own modules and every module in the Fill's folder and the folders below it,
    where the pieces modelled in place and the leaves a composition instances lie."""
    below = f"{posixpath.dirname(fill)}/"
    own = {file.path for file in own_files(module, fill, modules)}
    return tuple(
        sorted(
            (file for file in modules if file.path in own or file.path.startswith(below)),
            key=lambda file: file.path,
        )
    )


def _digest(*parts: str | Sequence[SpecFile]) -> str:
    """One key for a reading or a run: what it is, and every file it was made from."""
    shown = [
        part if isinstance(part, str) else [[file.path, file.text] for file in part]
        for part in parts
    ]
    return hashlib.sha256(json.dumps(shown).encode()).hexdigest()
